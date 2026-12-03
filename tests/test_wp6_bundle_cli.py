"""WP-6: base-tier bundle, offline --analyze-only, and the --flat / --door / --ec-window options.

Every test here runs with the network blocked; a stray portal call fails the test.
"""
from __future__ import annotations

import json
import socket
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run_scrutiny_pipeline as CLI
from engines.engine_c import analyze_only as AO
from engines.engine_c import offline_guard as OG
from engines.engine_c import scrutiny_bundle as SB
from engines.engine_c.title_scrutiny_engine import TitleScrutinyEngine

from test_scrutiny_rules_v1 import BOUNDS_26, _make_entry, _write_run


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("WP-6 tests must make zero network calls")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


def _with_query_plan(run: str) -> str:
    """The recorded search window Engine B reconciles against (a current run always has one)."""
    plan = {"queries": [{"query_id": "Q1", "sro_name": "Test SRO", "windows": [
        {"date_start": "01-Jan-1975", "date_end": "31-Dec-2026", "status": "MATCHED",
         "search_count": 2, "pdf_record_count": 2}]}]}
    (Path(run) / "ec_query_plan.json").write_text(json.dumps(plan), encoding="utf-8")
    return run


def _run(tmp_path, **kw):
    p = _make_entry("10/1990", "Sale", ["A"], ["B"], date="01-Jan-1990", survey="173/2H", plot="26", extent_raw="1 Ground")
    t = _make_entry("20/2021", "Sale", ["B"], ["C"], date="05-Apr-2021", survey="173/2H", plot="26",
                    sqft=2430.0, pr_docs=["10/1990"], bounds=BOUNDS_26)
    return _with_query_plan(_write_run(tmp_path, [t, p], [p, t], **kw))


def _break_tree_verification_in_cli_engine(monkeypatch):
    """``analyze_only`` imports the engine by its top-level name, so patch that module object."""
    import sys as _sys
    from engines.engine_c import title_tree_builder as TB
    eng = _sys.modules[AO.TitleScrutinyEngine.__module__]
    original = eng.build_title_tree

    def wrapper(report_data, **kw):
        tree = original(report_data, **kw)
        tree["chain_top"]["root_declared"] = True
        tree["verification"] = TB.verify_title_tree(tree)
        return tree

    monkeypatch.setattr(eng, "build_title_tree", wrapper)


def _analyze(run, **kw):
    return AO.run_analyze_only(run, plot="26", log_callback=lambda *_: None, **kw)


def _manifest(run):
    return json.loads((Path(run) / "FINAL_OUTPUT" / SB.MANIFEST_NAME).read_text(encoding="utf-8"))


def _cli(monkeypatch, capsys, *argv):
    monkeypatch.setattr(sys, "argv", ["run_scrutiny_pipeline.py", *argv])
    with pytest.raises(SystemExit) as ei:
        CLI.main()
    out = capsys.readouterr()
    return ei.value.code, out.out + out.err


# --------------------------------------------------------------------------------------- guard
def test_offline_guard_blocks_connect_and_dns_records_attempts_and_restores():
    original = (socket.socket.connect, socket.getaddrinfo, socket.create_connection)
    with OG.blocked_network() as blocked:
        with pytest.raises(OG.OfflineViolation):
            socket.getaddrinfo("example.com", 443)
        with pytest.raises(OG.OfflineViolation):
            socket.create_connection(("127.0.0.1", 9))
        s = socket.socket()
        try:
            with pytest.raises(OG.OfflineViolation):
                s.connect(("127.0.0.1", 9))
        finally:
            s.close()
    assert len(blocked) >= 3
    assert (socket.socket.connect, socket.getaddrinfo, socket.create_connection) == original


# --------------------------------------------------------------------------------------- bundle
def test_analyze_only_produces_the_full_base_bundle_with_manifest_hashes(tmp_path):
    run = _run(tmp_path)
    out = _analyze(run)
    assert out["network_attempts_blocked"] == []
    final = Path(run) / "FINAL_OUTPUT"
    for name in SB.REQUIRED_FILES:
        assert (final / name).stat().st_size > 0, name
    m = _manifest(run)
    assert m["bundle_tier"] == "BASE_199"
    assert m["missing_files"] == []
    assert m["title_tree_verification_passed"] is True
    assert m["records_displayed_without_chain_basis"]["count"] == 0
    assert {f["file"] for f in m["files"]} == set(SB.REQUIRED_FILES)
    import hashlib
    for f in m["files"]:
        assert f["sha256"] == hashlib.sha256((final / f["file"]).read_bytes()).hexdigest()
    readme = (final / "README.txt").read_text(encoding="utf-8")
    assert readme.count(SB.README_MARKER) == 1


def test_publishing_twice_is_idempotent_for_readme_and_hashes(tmp_path):
    run = _run(tmp_path)
    _analyze(run)
    first = _manifest(run)["files"]
    SB.publish_scrutiny_bundle(run, lambda *_: None)
    assert _manifest(run)["files"] == first
    assert (Path(run) / "FINAL_OUTPUT" / "README.txt").read_text(encoding="utf-8").count(SB.README_MARKER) == 1


def test_bundle_is_never_silently_partial_when_a_file_is_missing(tmp_path):
    run = _run(tmp_path)
    _analyze(run)
    (Path(run) / "ec_elimination_log.json").unlink()
    (Path(run) / "FINAL_OUTPUT" / "ec_elimination_log.json").unlink()
    res = SB.publish_scrutiny_bundle(run, lambda *_: None)
    m = res["manifest"]
    assert res["success"] is False and m["complete"] is False
    assert "ec_elimination_log.json" in m["missing_files"]
    assert any("ec_elimination_log.json" in p for p in m["problems"])
    assert {"file": "ec_elimination_log.json", "present": False} in m["files"]


def test_ledger_count_mismatch_is_reported_as_a_problem(tmp_path):
    run = _run(tmp_path)
    _analyze(run)
    ledger = Path(run) / "FINAL_OUTPUT" / SB.LEDGER_NAME
    data = json.loads(ledger.read_text(encoding="utf-8"))
    data["transactions"] = data["transactions"][:-1]
    ledger.write_text(json.dumps(data), encoding="utf-8")
    res = SB.publish_scrutiny_bundle(run, lambda *_: None)
    assert res["success"] is False
    assert res["manifest"]["ledger_consistency"]["match"] is False
    assert any("entries" in p for p in res["manifest"]["problems"])


def test_coverage_disagreement_between_report_and_reconciliation_blocks_completeness(tmp_path):
    run = _run(tmp_path)
    _analyze(run)
    recon = Path(run) / "FINAL_OUTPUT" / SB.RECON_NAME
    data = json.loads(recon.read_text(encoding="utf-8"))
    data["coverage"] = "COMPLETE"
    recon.write_text(json.dumps(data), encoding="utf-8")
    res = SB.publish_scrutiny_bundle(run, lambda *_: None)
    assert res["manifest"]["ec_coverage_agreement"]["agree"] is True
    assert res["success"] is True, res["manifest"]["problems"]

    data["coverage"] = "INCOMPLETE"
    recon.write_text(json.dumps(data), encoding="utf-8")
    res = SB.publish_scrutiny_bundle(run, lambda *_: None)
    assert res["manifest"]["ec_coverage_agreement"]["agree"] is False
    assert res["success"] is False
    assert any("disagree" in p for p in res["manifest"]["problems"])


def test_a_failed_tree_gate_is_carried_into_the_manifest(tmp_path, monkeypatch):
    run = _run(tmp_path)
    _break_tree_verification_in_cli_engine(monkeypatch)
    _analyze(run)
    m = _manifest(run)
    assert m["title_tree_verification_passed"] is False
    assert m["overall_title_risk"] == "INCONCLUSIVE_TREE_VERIFICATION_FAILED"
    assert m["title_tree_gate"]["risk_after_gate"] == "INCONCLUSIVE_TREE_VERIFICATION_FAILED"


# --------------------------------------------------------------------------------------- unit overrides
def _unit_run(tmp_path):
    p = _make_entry("10/1990", "Sale", ["A"], ["B"], date="01-Jan-1990", survey="173/2H", plot="26", extent_raw="1 Ground")
    t = _make_entry("20/2021", "Sale", ["B"], ["C"], date="05-Apr-2021", survey="173/2H", plot="26",
                    sqft=2430.0, pr_docs=["10/1990"], bounds=BOUNDS_26)
    t["schedules"][0]["flat_no"] = "F2"
    t["schedules"][0]["door_no"] = "12"
    return _with_query_plan(_write_run(tmp_path, [t, p], [p, t]))


def test_apply_unit_overrides_records_source_and_contradictions():
    fp = {"flat": "F2", "doors": ["12"]}
    info = TitleScrutinyEngine._apply_unit_overrides(fp, target_flat="F9", target_door=None)
    assert fp["flat"] == "F9"
    assert info["flat"]["source"] == "USER_OVERRIDE"
    assert info["flat"]["from_deed"] == "F2"
    assert info["doors"]["source"] == "TARGET_DEED"
    assert len(info["overrides_contradicting_deed"]) == 1


def test_no_override_leaves_the_deed_values_and_adds_no_condition():
    fp = {"flat": "F2", "doors": ["12"]}
    info = TitleScrutinyEngine._apply_unit_overrides(fp, target_flat=None, target_door=None)
    assert fp == {"flat": "F2", "doors": ["12"]}
    assert info["overrides_contradicting_deed"] == []


def test_flat_override_contradicting_the_deed_becomes_a_report_condition(tmp_path):
    run = _unit_run(tmp_path)
    out = _analyze(run, flat="F9")
    audit = out["report"]["title_scrutiny_audit"]
    unit = audit["target_property"]["unit_identity"]
    assert unit["flat"]["used"] == "F9" and unit["flat"]["source"] == "USER_OVERRIDE"
    assert unit["overrides_contradicting_deed"]
    assert any("confirm which unit is being scrutinised" in c for c in audit["opinion_basis"]["conditions"])


def test_matching_override_is_not_flagged(tmp_path):
    run = _unit_run(tmp_path)
    audit = _analyze(run, flat="F2")["report"]["title_scrutiny_audit"]
    assert audit["target_property"]["unit_identity"]["overrides_contradicting_deed"] == []
    assert not any("confirm which unit" in c for c in audit["opinion_basis"]["conditions"])


# --------------------------------------------------------------------------------------- ec-window parser
def test_parse_ec_window_accepts_four_fields_and_rejects_the_rest():
    w = AO.parse_ec_window(r"C:\x\ec.pdf|01-Jan-1990|31-Dec-2000|42")
    assert w == {"pdf": r"C:\x\ec.pdf", "date_start": "01-Jan-1990", "date_end": "31-Dec-2000", "phase1_count": "42"}
    for bad in ("a|b|c", "a|b|c|d|e", "a||c|d", ""):
        with pytest.raises(ValueError):
            AO.parse_ec_window(bad)


# --------------------------------------------------------------------------------------- CLI wiring
def test_cli_analyze_only_needs_no_doc_year_or_sro_and_succeeds_offline(tmp_path, monkeypatch, capsys):
    run = _run(tmp_path)
    code, out = _cli(monkeypatch, capsys, "--analyze-only", "--resume_run", run, "--plot", "26", "--no_browser")
    assert code == 0, out
    assert (Path(run) / "FINAL_OUTPUT" / "Title_Tree.html").is_file()
    assert "Title tree self-check" in out


def test_cli_analyze_only_requires_resume_run(monkeypatch, capsys):
    code, out = _cli(monkeypatch, capsys, "--analyze-only", "--no_browser")
    assert code == 2


def test_cli_analyze_only_rejects_final_output_only_combination(tmp_path, monkeypatch, capsys):
    code, _ = _cli(monkeypatch, capsys, "--analyze-only", "--final-output-only", "--resume_run", str(tmp_path))
    assert code == 2


def test_cli_ec_window_without_analyze_only_is_rejected(monkeypatch, capsys):
    code, _ = _cli(monkeypatch, capsys, "--doc", "1", "--year", "2021", "--sro", "X", "--ec-window", "a|b|c|1")
    assert code == 2


def test_cli_missing_run_folder_exits_1(tmp_path, monkeypatch, capsys):
    code, _ = _cli(monkeypatch, capsys, "--analyze-only", "--resume_run", str(tmp_path / "nope"), "--no_browser")
    assert code == 1


def test_cli_exits_1_when_the_bundle_is_incomplete(tmp_path, monkeypatch, capsys):
    run = _run(tmp_path)
    cli_bundle = sys.modules[CLI.publish_scrutiny_bundle.__module__]
    monkeypatch.setattr(cli_bundle, "REQUIRED_FILES", cli_bundle.REQUIRED_FILES + ("Not_A_Real_File.json",))
    code, out = _cli(monkeypatch, capsys, "--analyze-only", "--resume_run", run, "--plot", "26", "--no_browser")
    assert code == 1
    assert "INCOMPLETE" in out.upper()
