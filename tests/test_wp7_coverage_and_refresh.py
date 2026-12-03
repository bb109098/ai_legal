"""WP-7: Unified EC coverage & search period, unified funnel provenance, --refresh-ledger,
blocker re-evaluation, root 04_ ledger sync, stale extent repair, and Ward -AG cleanup.

All tests run strictly offline (zero network calls).
"""
from __future__ import annotations

import copy
import json
import socket
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run_scrutiny_pipeline as CLI
from engines.engine_b import ec_final_output as EFO
from engines.engine_b import ec_ingest as EING
from engines.engine_c import analyze_only as AO
from engines.engine_c import ec_elimination_funnel as FUNNEL
from engines.engine_c import ec_property_tracer as T
from engines.engine_c import scrutiny_bundle as SB
from engines.engine_c.title_scrutiny_engine import TitleScrutinyEngine

from test_scrutiny_rules_v1 import BOUNDS_26, _make_entry, _write_run


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("WP-7 tests must make zero network calls")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


def _cli(monkeypatch, capsys, *argv):
    monkeypatch.setattr(sys, "argv", ["run_scrutiny_pipeline.py", *argv])
    with pytest.raises(SystemExit) as ei:
        CLI.main()
    out = capsys.readouterr()
    return ei.value.code, out.out + out.err


def _base_pair():
    p = _make_entry(
        "10/1990", "Sale", ["A"], ["B"],
        date="01-Jan-1990", survey="173/2H", plot="26", extent_raw="1 Ground",
    )
    t = _make_entry(
        "20/2021", "Sale", ["B"], ["C"],
        date="05-Apr-2021", survey="173/2H", plot="26",
        sqft=2430.0, pr_docs=["10/1990"], bounds=BOUNDS_26,
    )
    return p, t


# ---------------------------------------------------------------------------
# 1. Single source of truth for EC coverage + EC search period disclosure
# ---------------------------------------------------------------------------
def test_coverage_single_source_of_truth_on_legacy_run_without_query_plan(tmp_path):
    """Legacy runs lack ec_query_plan.json. Engine B writes INCOMPLETE in
    EC_Coverage_Reconciliation.json; Engine C reads it and agrees so the bundle
    manifest never reports a false coverage disagreement."""
    p, t = _base_pair()
    run = _write_run(tmp_path, [t, p], [p, t])
    # Add matrix plan with a real search span (no ec_query_plan.json)
    matrix_path = Path(run) / "ec_engine_full_trace" / "01_ec_search_matrix_plan.json"
    matrix_path.parent.mkdir(parents=True, exist_ok=True)
    matrix_path.write_text(json.dumps({
        "audit_status": "VERIFIED_EXHAUSTIVE",
        "window_outcomes": [
            {"job_id": "J1", "date_start": "01-Jan-1975", "date_end": "30-Nov-2026", "outcome": "SUCCESS"},
        ],
    }), encoding="utf-8")

    out = AO.run_analyze_only(run, plot="26", log_callback=lambda *_: None)
    manifest = out["bundle"]["manifest"]
    assert manifest["ec_coverage_agreement"]["agree"] is True
    assert manifest["ec_coverage_agreement"]["scrutiny_report"] == "INCOMPLETE"
    assert manifest["ec_coverage_agreement"]["reconciliation"] == "INCOMPLETE"

    # Real EC search period was extracted and disclosed in Scrutiny_Report.html
    cov = out["report"]["title_scrutiny_audit"]["coverage_assessment"]
    assert cov["search_period"]["start"] == "01-Jan-1975"
    assert cov["search_period"]["end"] == "30-Nov-2026"

    html = (Path(run) / "FINAL_OUTPUT" / "Scrutiny_Report.html").read_text(encoding="utf-8")
    assert "Encumbrance Certificate Period" in html
    assert "01-01-1975 to 30-11-2026" in html
    assert "examined for the period 01-01-1975 to 30-11-2026" in html
    assert "for the period covered" not in html


def test_ec_search_period_from_query_plan_and_no_invention_when_missing(tmp_path):
    """When query_plan has windows, Scrutiny_Report.html shows exact DD-MM-YYYY span.
    When no window dates exist anywhere, no span is invented and disclaimer falls back cleanly."""
    p, t = _base_pair()
    run_with = _write_run(tmp_path / "with_span", [t, p], [p, t])
    (Path(run_with) / "ec_query_plan.json").write_text(json.dumps({
        "queries": [{
            "query_id": "Q1", "sro_name": "Test SRO",
            "windows": [
                {"date_start": "01-Jan-1975", "date_end": "31-Dec-2000", "status": "MATCHED",
                 "search_count": 1, "pdf_record_count": 1},
                {"date_start": "01-Jan-2001", "date_end": "02-Dec-2026", "status": "MATCHED",
                 "search_count": 1, "pdf_record_count": 1},
            ],
        }],
    }), encoding="utf-8")
    out_with = AO.run_analyze_only(run_with, plot="26", log_callback=lambda *_: None)
    assert out_with["bundle"]["success"] is True
    assert out_with["bundle"]["manifest"]["ec_coverage_agreement"]["agree"] is True
    html_with = (Path(run_with) / "FINAL_OUTPUT" / "Scrutiny_Report.html").read_text(encoding="utf-8")
    assert "01-01-1975 to 02-12-2026" in html_with

    run_without = _write_run(tmp_path / "no_span", [t, p], [p, t])
    for mp in (
        Path(run_without) / "ec_engine_full_trace" / "01_ec_search_matrix_plan.json",
        Path(run_without) / "01_ec_search_matrix_plan.json",
    ):
        if mp.exists():
            mp.unlink()
    out_without = AO.run_analyze_only(run_without, plot="26", log_callback=lambda *_: None)
    assert out_without["report"]["title_scrutiny_audit"]["coverage_assessment"]["search_period"] is None
    html_without = (Path(run_without) / "FINAL_OUTPUT" / "Scrutiny_Report.html").read_text(encoding="utf-8")
    assert "Encumbrance Certificate Period" not in html_without
    assert "for the period covered" in html_without


# ---------------------------------------------------------------------------
# 2. Unified funnel provenance (ec_elimination_funnel delegates to tx_provenance)
# ---------------------------------------------------------------------------
def test_funnel_provenance_matches_tx_provenance_including_source_metadata_and_entry_index():
    """Funnel rows must pull source_pdf / source_page / ec_serial through tx_provenance,
    including source_metadata fallbacks and entry_index fallback."""
    tx = _make_entry("10/1990", "Sale", ["A"], ["B"], date="01-Jan-1990", survey="173/2H", plot="26")
    for k in ("ec_serial", "source_pdf", "_source_pdf", "source_pdfs", "source_page", "source_page_end"):
        tx.pop(k, None)
    tx.get("registration_particulars", {}).pop("serial_no", None)
    tx["entry_index"] = 7
    tx["source_metadata"] = {
        "source_pdf": "/tmp/nested/EC_01-Jan-1975_to_31-Dec-2000.pdf",
        "source_page": 4,
        "source_page_end": 5,
    }
    prov = T.tx_provenance(tx)
    assert prov == {
        "ec_serial": 7,
        "source_pdf": "EC_01-Jan-1975_to_31-Dec-2000.pdf",
        "source_page": 4,
        "source_page_end": 5,
    }

    target = _make_entry("20/2021", "Sale", ["B"], ["C"], date="05-Apr-2021", survey="173/2H", plot="26",
                         sqft=2430.0, pr_docs=["10/1990"], bounds=BOUNDS_26)
    row = FUNNEL.ECEliminationFunnel.classify_entry(
        tx,
        T.fingerprint(target),
        pr_chain_doc_ids={"20/2021", "10/1990"},
        chain_parties={"A", "B", "C"},
        mortgage_to_receipt={},
        receipt_to_mortgages={},
    )
    assert row["ec_serial"] == 7
    assert row["source_pdf"] == "EC_01-Jan-1975_to_31-Dec-2000.pdf"
    assert row["source_page"] == 4
    assert row["source_page_end"] == 5


# ---------------------------------------------------------------------------
# 3. --refresh-ledger CLI contract + offline recompile
# ---------------------------------------------------------------------------
def test_cli_rejects_refresh_ledger_without_analyze_only(monkeypatch, capsys):
    code, out = _cli(monkeypatch, capsys, "--doc", "1", "--year", "2021", "--sro", "X", "--refresh-ledger")
    assert code == 2
    assert "--refresh-ledger" in out


def test_analyze_only_refresh_ledger_recompiles_offline_and_syncs_root_ledger(tmp_path, monkeypatch, capsys):
    """--refresh-ledger invokes write_final_output(ledger=None, sync_root_ledger=True)
    inside blocked_network() before Engine C runs, refreshing both root 04_ and FINAL_OUTPUT ledgers."""
    p, t = _base_pair()
    # Seed a stale saved ledger with only 1 tx and a corrupted extent on 83/2024
    stale_doc = copy.deepcopy(t)
    stale_doc["schedules"][0]["extent"] = {
        "raw": "விஸ்தர்ீ ணம்: 13, 173/2H - 2340.0 SQUARE FEET",
        "sqft": 13.0,
        "sq_meters": 1.21,
    }
    run = _write_run(tmp_path, [t, p], [stale_doc])
    (Path(run) / "ec_query_plan.json").write_text(json.dumps({
        "queries": [{
            "query_id": "Q1", "sro_name": "Test SRO",
            "windows": [{"date_start": "01-Jan-1975", "date_end": "31-Dec-2026",
                         "status": "MATCHED", "search_count": 2, "pdf_record_count": 2}],
        }],
    }), encoding="utf-8")

    # Stub ECMasterMerger.compile_from_run_directory on both package & bare import paths
    import ec_master_merger as EMM_bare
    from engines.engine_b import ec_master_merger as EMM_pkg

    called = {"count": 0}

    def fake_compile(run_dir, audit_status=None, audit_blockers=None, log_callback=None):
        called["count"] += 1
        return {
            "audit_status": audit_status or "VERIFIED_EXHAUSTIVE",
            "audit_blockers": list(audit_blockers or []),
            "transactions": [p, stale_doc],
            "total_unique_transactions": 2,
            "duplicates_removed": 0,
            "doc_less_entries_kept": 0,
        }

    monkeypatch.setattr(EMM_bare.ECMasterMerger, "compile_from_run_directory", staticmethod(fake_compile))
    monkeypatch.setattr(EMM_pkg.ECMasterMerger, "compile_from_run_directory", staticmethod(fake_compile))

    code, _ = _cli(
        monkeypatch, capsys,
        "--analyze-only", "--resume_run", run, "--plot", "26", "--refresh-ledger", "--no_browser",
    )
    assert code == 0
    assert called["count"] == 1

    root_ledger = json.loads((Path(run) / "04_unified_master_property_ledger_1975_2026.json").read_text(encoding="utf-8"))
    final_ledger = json.loads((Path(run) / "FINAL_OUTPUT" / "Final_EC_Ledger.json").read_text(encoding="utf-8"))
    assert len(root_ledger["transactions"]) == 2
    assert len(final_ledger["transactions"]) == 2
    # Stale 13.0 sqft extent was repaired to 2340.0 sqft in BOTH root and FINAL_OUTPUT ledgers
    repaired_tx = next(x for x in root_ledger["transactions"] if FUNNEL._tx_doc_id(x) == "20/2021")
    assert repaired_tx["schedules"][0]["extent"]["sqft"] == pytest.approx(2340.0, abs=0.5)


# ---------------------------------------------------------------------------
# 4. Blocker re-evaluation after verified windows (and PARCEL_UNRESOLVED survival)
# ---------------------------------------------------------------------------
def test_date_window_blocker_cleared_when_covered_but_parcel_blocker_preserved(tmp_path):
    """Covered EC_WINDOW_NOT_CERTIFIED blockers are cleared by contiguous MATCHED/NIL_VERIFIED
    windows, while PARCEL_UNRESOLVED blockers are NEVER cleared."""
    p, t = _base_pair()
    run = _write_run(tmp_path, [t, p], [p, t])
    root_path = Path(run) / "04_unified_master_property_ledger_1975_2026.json"
    led = json.loads(root_path.read_text(encoding="utf-8"))
    led["audit_status"] = "INCOMPLETE_MISSING_WINDOWS"
    led["audit_blockers"] = [
        {"type": "EC_WINDOW_NOT_CERTIFIED", "date_start": "01-Jan-1990", "date_end": "31-Dec-1999",
         "reason": "PORTAL_DAILY_LIMIT"},
    ]
    root_path.write_text(json.dumps(led), encoding="utf-8")

    # Contiguous certified windows covering 1975..2026
    (Path(run) / "ec_query_plan.json").write_text(json.dumps({
        "queries": [{
            "query_id": "Q1", "sro_name": "Test SRO",
            "windows": [
                {"date_start": "01-Jan-1975", "date_end": "31-Dec-1994", "status": "MATCHED",
                 "search_count": 1, "pdf_record_count": 1},
                {"date_start": "01-Jan-1995", "date_end": "31-Dec-2026", "status": "MATCHED",
                 "search_count": 1, "pdf_record_count": 1},
            ],
        }],
    }), encoding="utf-8")

    res = EFO.write_final_output(run, ledger=led, log_callback=lambda *_: None, sync_root_ledger=True)
    recon = json.loads((Path(run) / "FINAL_OUTPUT" / "EC_Coverage_Reconciliation.json").read_text(encoding="utf-8"))
    assert recon["coverage"] == "COMPLETE"
    assert recon["open_blockers"] == []
    assert len(recon["cleared_blockers"]) == 1

    final_led = json.loads((Path(run) / "FINAL_OUTPUT" / "Final_EC_Ledger.json").read_text(encoding="utf-8"))
    assert final_led["audit_blockers"] == []
    assert final_led["audit_status"] == "VERIFIED_EXHAUSTIVE"

    # Now add a non-window PARCEL_UNRESOLVED blocker: must NEVER be cleared and forces INCOMPLETE
    led2 = copy.deepcopy(final_led)
    led2["audit_status"] = "INCOMPLETE_UNRESOLVED_PARCEL"
    led2["audit_blockers"] = [
        {"type": "PARCEL_UNRESOLVED", "reason": "Village not mapped in TNREGINET"},
    ]
    EFO.write_final_output(run, ledger=led2, log_callback=lambda *_: None)
    recon2 = json.loads((Path(run) / "FINAL_OUTPUT" / "EC_Coverage_Reconciliation.json").read_text(encoding="utf-8"))
    assert recon2["coverage"] == "INCOMPLETE"
    assert len(recon2["open_blockers"]) == 1
    assert recon2["open_blockers"][0]["type"] == "PARCEL_UNRESOLVED"
    assert recon2["cleared_blockers"] == []

    # Engine C also reads INCOMPLETE -> agreement stays True
    cov = T.load_coverage(run, led2)
    assert cov["coverage_verdict"] == "INCOMPLETE"


# ---------------------------------------------------------------------------
# 5. Stale extent repair (83/2024 13.0 -> 2340.0 sqft) + ingest_client_windows root sync
# ---------------------------------------------------------------------------
def test_repair_stale_schedule_extents_fixes_83_2024_pattern_and_preserves_valid():
    ledger = {
        "transactions": [
            {
                "registration_particulars": {"doc_no_year": "83/2024"},
                "schedules": [{
                    "extent": {
                        "raw": "விஸ்தர்ீ ணம்: 13, 173/2H - 2340.0 SQUARE FEET",
                        "sqft": 13.0,
                        "sq_meters": 1.21,
                    },
                }],
            },
            {
                "registration_particulars": {"doc_no_year": "1579/2021"},
                "schedules": [{
                    "extent": {
                        "raw": "2430.0 SQUARE FEET",
                        "sqft": 2430.0,
                        "sq_meters": 225.75,
                    },
                }],
            },
        ],
    }
    n = EFO._repair_stale_schedule_extents(ledger)
    assert n == 1
    assert ledger["transactions"][0]["schedules"][0]["extent"]["sqft"] == pytest.approx(2340.0, abs=0.5)
    assert ledger["transactions"][1]["schedules"][0]["extent"]["sqft"] == pytest.approx(2430.0, abs=0.1)


def test_ingest_client_windows_passes_sync_root_ledger_true(tmp_path, monkeypatch):
    """Direct callers of ingest_client_windows must also refresh root 04_ ledger."""
    pdf = tmp_path / "dummy.pdf"
    pdf.write_bytes(b"%PDF-1.4\n" + b"0" * 1500)
    run = tmp_path / "run"
    run.mkdir()

    seen_kwargs = {}

    def fake_wfo(run_dir, ledger=None, log_callback=None, **kw):
        seen_kwargs.update(kw)
        return {"success": True, "coverage": "COMPLETE", "headline": "ok"}

    monkeypatch.setattr(EING, "write_final_output", fake_wfo)

    res = EING.ingest_client_windows(
        run_dir=str(run),
        windows=[{"pdf": str(pdf), "date_start": "01-Jan-1975", "date_end": "31-Dec-2026", "phase1_count": 2}],
        sro_name="Test SRO",
        log_callback=lambda *_: None,
        count_pdf_fn=lambda p: {"unique": 2, "in_window_unique": 2, "out_window_unique": 0, "entries": 2},
    )
    assert res["certified_windows"] == 1
    assert seen_kwargs.get("sync_root_ledger") is True
