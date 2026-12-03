"""WP-6 review fixes: a field label is never a survey number; audit blockers survive re-analysis.

Zero network calls.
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

import ec_final_output as EFO
import ec_ingest
from engines.engine_c import analyze_only as AO
from engines.engine_c import ec_property_tracer as T
from engines.engine_c import title_tree_builder as TB
from engines.engine_c.title_scrutiny_engine import TitleScrutinyEngine

from test_scrutiny_rules_v1 import BOUNDS_26, _make_entry, _write_run
from test_wp6_bundle_cli import _with_query_plan

LABEL = "புல எண்"


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("zero network calls allowed")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


def _entries(target_survey="173/2H", parent_survey="173/2H"):
    p = _make_entry("10/1990", "Sale", ["A"], ["B"], date="01-Jan-1990", survey=parent_survey, plot="26", extent_raw="1 Ground")
    t = _make_entry("20/2021", "Sale", ["B"], ["C"], date="05-Apr-2021", survey=target_survey, plot="26",
                    sqft=2430.0, pr_docs=["10/1990"], bounds=BOUNDS_26)
    return p, t


def _scrutinize(run):
    return TitleScrutinyEngine.scrutinize_run(run, target_plot="26", log_callback=lambda *_: None)


def _audit(run):
    return json.loads((Path(run) / "06_title_scrutiny_report.json").read_text(encoding="utf-8"))["title_scrutiny_audit"]


def _tree(run):
    return json.loads((Path(run) / "07_title_tree.json").read_text(encoding="utf-8"))


# --------------------------------------------------------------------------------------- validator
@pytest.mark.parametrize("raw, value, status", [
    (LABEL, "", T.SURVEY_LABEL_REJECTED),
    ("Survey No.", "", T.SURVEY_LABEL_REJECTED),
    ("Survey No./" + LABEL, "", T.SURVEY_LABEL_REJECTED),
    ("சர்வே எண்", "", T.SURVEY_LABEL_REJECTED),
    ("Extent", "", T.SURVEY_LABEL_REJECTED),
    ("", "", T.SURVEY_NOT_ON_RECORD),
    ("-", "", T.SURVEY_NOT_ON_RECORD),
    (None, "", T.SURVEY_NOT_ON_RECORD),
    ("173/2", "173/2", T.SURVEY_OK),
    ("13, 173/2H", "13, 173/2H", T.SURVEY_OK),
    ("173/2PART", "173/2PART", T.SURVEY_OK),
    ("163/2/11, 166/1/4, 173, 273/5", "163/2/11, 166/1/4, 173, 273/5", T.SURVEY_OK),
    (LABEL + " : 173/2", "173/2", T.SURVEY_OK),
    ("Survey No. 173/2", "173/2", T.SURVEY_OK),
])
def test_clean_survey_raw_never_returns_a_label_as_a_value(raw, value, status):
    assert T.clean_survey_raw(raw) == (value, status)


@pytest.mark.parametrize("label", [
    "புல எண்", "புல நம்பர்", "சர்வே எண்", "சர்வே நம்பர்", "கணக்கு எண்", "நில எண்", "மனை எண்",
    "field no", "field number", "survey no", "Survey Number", "s.no", "s no", "sy no", "sy.no",
    "plot no", "plot number",
])
def test_every_known_bare_label_is_rejected(label):
    assert T.clean_survey_raw(label) == ("", T.SURVEY_LABEL_REJECTED)


@pytest.mark.parametrize("raw, value", [
    ("173/2A", "173/2A"), ("39", "39"), ("2776/1983", "2776/1983"),
    ("Survey No. 173/2H", "173/2H"), (LABEL + ": 173/2H", "173/2H"),
    ("S.F.No 13, 173/2H", "13, 173/2H"), ("plot no 39", "39"),
])
def test_real_values_beside_a_label_are_kept(raw, value):
    assert T.clean_survey_raw(raw) == (value, T.SURVEY_OK)


def test_floor_ward_block_label_prefixes_are_stripped():
    assert T.strip_field_label("தள எண்: First Floor") == "First Floor"
    assert T.strip_field_label("வார்டு எண்: AG") == "AG"
    assert T.strip_field_label("SECOND FLOOR") == "SECOND FLOOR"


def test_fingerprint_drops_a_label_survey_and_records_why():
    _, t = _entries(target_survey=LABEL)
    fp = T.fingerprint(t)
    assert fp["survey_raw"] == "" and fp["surveys"] == []
    assert fp["survey_status"] == T.SURVEY_LABEL_REJECTED
    assert fp["survey_rejected_raw"] == LABEL


def test_a_label_survey_never_creates_or_breaks_a_survey_relation():
    p, t = _entries(target_survey=LABEL)
    rel = T.survey_relation(T.fingerprint(p)["surveys"], T.fingerprint(t)["surveys"])
    assert rel == "UNKNOWN"


# --------------------------------------------------------------------------------------- engine + tree
def test_target_deed_with_a_label_survey_is_not_on_record_flagged_and_blocks_clear(tmp_path):
    p, t = _entries(target_survey=LABEL)
    run = _write_run(tmp_path, [t, p], [p, t])
    report = _scrutinize(run)
    audit = report["title_scrutiny_audit"]
    tp = audit["target_property"]
    assert tp["survey_number"] == "NOT_ON_RECORD" and tp["survey_number_status"] == T.SURVEY_LABEL_REJECTED
    info = audit["extraction_integrity"]["survey_number_label_rejected"]
    assert info["target_deed_affected"] is True and "20/2021" in info["documents"] and LABEL in info["rejected_values"]
    assert any("target deed could not be read" in c for c in audit["opinion_basis"]["conditions"])
    assert any("survey number of the target property" in r for r in audit["requisitions"])
    assert audit["overall_title_risk"] != "CLEAR"
    assert LABEL not in {tp["survey_number"], audit["target_property"]["identity_fingerprint"]["survey_raw"]}

    tree = _tree(run)
    node = next(n for n in tree["nodes"] if n["document_id"] == "20/2021")
    assert node["survey_number"] is None and "SURVEY_LABEL_REJECTED" in node["flags"]
    assert tree["verification"]["passed"] is True
    html = (Path(run) / "FINAL_OUTPUT" / "Title_Tree.html").read_text(encoding="utf-8")
    assert LABEL not in html
    assert "Survey number not read" in html


def test_label_survey_on_a_non_target_record_is_counted_and_surfaced(tmp_path):
    p, t = _entries(parent_survey=LABEL)
    run = _write_run(tmp_path, [t, p], [p, t])
    audit = _scrutinize(run)["title_scrutiny_audit"]
    info = audit["extraction_integrity"]["survey_number_label_rejected"]
    assert info["count"] == 1 and info["documents"] == ["10/1990"] and info["target_deed_affected"] is False
    assert any("1 EC record(s) carry a field label" in c for c in audit["opinion_basis"]["conditions"])
    assert audit["overall_title_risk"] != "CLEAR"
    node = next(n for n in _tree(run)["nodes"] if n["document_id"] == "10/1990")
    assert node["survey_number"] is None and "SURVEY_LABEL_REJECTED" in node["flags"]


def test_healthy_run_records_a_visible_zero(tmp_path):
    p, t = _entries()
    run = _write_run(tmp_path, [t, p], [p, t])
    audit = _scrutinize(run)["title_scrutiny_audit"]
    info = audit["extraction_integrity"]["survey_number_label_rejected"]
    assert info["count"] == 0 and info["documents"] == [] and audit["extraction_integrity"]["schedules_checked"] >= 2
    assert not any("field label" in c for c in audit["opinion_basis"]["conditions"])


def test_tree_verifier_rejects_a_label_in_a_survey_field(tmp_path):
    p, t = _entries()
    run = _write_run(tmp_path, [t, p], [p, t])
    _scrutinize(run)
    tree = copy.deepcopy(_tree(run))
    next(n for n in tree["nodes"] if n["document_id"] == "20/2021")["survey_number"] = LABEL
    failed = {c["check_id"] for c in TB.verify_title_tree(tree)["checks"] if not c["passed"]}
    assert "SURVEY_NUMBER_IS_A_VALUE" in failed


# --------------------------------------------------------------------------------------- blockers survive
BLOCKER = {"type": "PARCEL_UNRESOLVED", "reason": "survey 173/3 was never searched"}


def _run_with_ledger_blocker(tmp_path):
    p, t = _entries()
    run = _with_query_plan(_write_run(tmp_path, [t, p], [p, t]))
    root = Path(run) / "04_unified_master_property_ledger_1975_2026.json"
    ledger = json.loads(root.read_text(encoding="utf-8"))
    ledger.update(audit_status="INCOMPLETE_UNRESOLVED_PARCEL", audit_blockers=[BLOCKER])
    root.write_text(json.dumps(ledger), encoding="utf-8")
    trace = Path(run) / "ec_engine_full_trace"
    trace.mkdir(exist_ok=True)
    (trace / "unified_master_property_ledger_1975_2026.json").write_text(json.dumps(ledger), encoding="utf-8")
    return run


def _blockers_everywhere(run):
    out = {}
    for rel in ("04_unified_master_property_ledger_1975_2026.json",
                "ec_engine_full_trace/unified_master_property_ledger_1975_2026.json",
                "FINAL_OUTPUT/Final_EC_Ledger.json"):
        d = json.loads((Path(run) / rel).read_text(encoding="utf-8"))
        out[rel] = d.get("audit_blockers")
    return out


def test_analyze_only_keeps_a_ledger_blocker_in_every_copy_and_in_the_verdict(tmp_path):
    run = _run_with_ledger_blocker(tmp_path)
    out = AO.run_analyze_only(run, plot="26", log_callback=lambda *_: None)
    cov = out["report"]["title_scrutiny_audit"]["coverage_assessment"]
    assert cov["coverage_verdict"] == "INCOMPLETE" and cov["blocker_count"] >= 1
    assert all(v == [BLOCKER] for v in _blockers_everywhere(run).values()), _blockers_everywhere(run)
    assert out["bundle"]["manifest"]["ec_coverage_verdict"] == "INCOMPLETE"


def test_analyze_only_keeps_a_plan_level_blocker(tmp_path):
    p, t = _entries()
    run = _write_run(tmp_path, [t, p], [p, t], coverage_complete=False)
    out = AO.run_analyze_only(run, plot="26", log_callback=lambda *_: None)
    cov = out["report"]["title_scrutiny_audit"]["coverage_assessment"]
    assert cov["coverage_verdict"] == "INCOMPLETE"
    assert out["bundle"]["manifest"]["ec_coverage_verdict"] == "INCOMPLETE"


def _stub_ingest(run_dir, windows, sro_name="", log_callback=None):
    """What ingest_client_windows does after certifying: write_final_output(run_dir), which recompiles
    the ledger from the run directory. (The certification half needs a real PDF and is not under test.)"""
    return {"success": True, "final_output": EFO.write_final_output(run_dir, log_callback=lambda *_: None)}


def test_ec_window_ingest_recompile_does_not_erase_a_ledger_blocker(tmp_path, monkeypatch):
    run = _run_with_ledger_blocker(tmp_path)
    monkeypatch.setattr(ec_ingest, "ingest_client_windows", _stub_ingest)
    out = AO.run_analyze_only(
        run, plot="26", ec_windows=[{"pdf": "x.pdf", "date_start": "01-Jan-1990", "date_end": "31-Dec-1999", "phase1_count": "1"}],
        log_callback=lambda *_: None)
    cov = out["report"]["title_scrutiny_audit"]["coverage_assessment"]
    assert cov["coverage_verdict"] == "INCOMPLETE"
    assert all(v == [BLOCKER] for v in _blockers_everywhere(run).values()), _blockers_everywhere(run)


def test_negative_control_without_carry_forward_the_recompile_does_erase_it(tmp_path, monkeypatch):
    """Documents the defect this fixes: compile_from_run_directory defaults to VERIFIED_EXHAUSTIVE / []."""
    run = _run_with_ledger_blocker(tmp_path)
    monkeypatch.setattr(EFO, "_prior_audit_state", lambda _run: ("VERIFIED_EXHAUSTIVE", []))
    EFO.write_final_output(run, log_callback=lambda *_: None)
    final = json.loads((Path(run) / "FINAL_OUTPUT" / "Final_EC_Ledger.json").read_text(encoding="utf-8"))
    assert final["audit_blockers"] == [] and final["audit_status"] == "VERIFIED_EXHAUSTIVE"


def test_prior_audit_state_merges_trace_and_root_without_duplicates(tmp_path):
    run = _run_with_ledger_blocker(tmp_path)
    extra = {"type": "EC_WINDOW_NOT_CERTIFIED", "reason": "window 2"}
    root = Path(run) / "04_unified_master_property_ledger_1975_2026.json"
    d = json.loads(root.read_text(encoding="utf-8"))
    d["audit_blockers"] = [BLOCKER, extra]
    root.write_text(json.dumps(d), encoding="utf-8")
    status, blockers = EFO._prior_audit_state(run)
    assert blockers == [BLOCKER, extra]
    assert status == "VERIFIED_EXHAUSTIVE" or status.startswith("INCOMPLETE")
