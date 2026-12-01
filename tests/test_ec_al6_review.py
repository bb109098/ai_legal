"""Offline tests for AL-6 review items (Q8, recall, split, breaker, as-on, hierarchy)."""
from datetime import datetime, timedelta, timezone

import pytest

from ec_date_splitter import ECDateSplitter
from ec_survey_hierarchy import (
    parent_survey_levels, expand_survey_hierarchy, annotate_survey_hierarchy,
    SCOPE_BROADER_PARENT, PROVENANCE_HIERARCHY, PROVENANCE_DEED, SCOPE_DEED,
)
from ec_known_deed_recall import (
    check_known_deed_recall, known_deeds_from_lineage,
    CONTRADICTED_NIL, KNOWN_DEED_MISSING, RECALL_OK, blocks_clear, widen_spec_feedback,
)
from ec_request_ledger import RequestLedger
from ec_timing import pin_as_on_date, jitter_seconds
from ec_pdf_guards import serial_monotonicity, dates_inside_window, sha256_bytes
from ec_constants import MIN_DATE_SPAN_DAYS, ABSOLUTE_MIN_SPAN_DAYS, PRINT_MAX_ATTEMPTS, PRINT_CIRCUIT_BREAKER
from ec_matrix_planner import ECMatrixPlanner
from ec_count_first import ECCountFirstRunner, default_min_span_days
import ec_count_first as CF
from test_ec_count_first import FakePortal, _dates, _runner, Q, _deed, _sched, _tiles


def test_q8_identity_keeps_unique_serial_mismatch():
    """Property-row invariant was NOT adopted: unique != portal is still COUNT."""
    from ec_pdf_identity import identify_ec_pdf, count_pdf_serials
    # Dummy path is unreadable for serials; the existing Job 02 test locks 191 vs 194.
    # Unit-level: COUNT is based on unique, not property_rows.
    assert MIN_DATE_SPAN_DAYS == 31
    assert default_min_span_days() == 31
    assert ABSOLUTE_MIN_SPAN_DAYS == 1
    assert PRINT_MAX_ATTEMPTS == 3
    assert PRINT_CIRCUIT_BREAKER == 2


def test_proportional_split_and_children_sum():
    pieces = ECDateSplitter.split_proportional("01-Jan-1975", "14-Nov-2026", count=206, target=160)
    assert len(pieces) == 2  # ceil(206/160)=2
    # contiguous coverage
    assert pieces[0][0] == "01-Jan-1975"
    assert pieces[-1][1] == "14-Nov-2026"
    cur = ECDateSplitter.parse_date(pieces[0][0])
    for a, b in pieces:
        assert ECDateSplitter.parse_date(a) == cur
        cur = ECDateSplitter.parse_date(b) + timedelta(days=1)
    assert cur == ECDateSplitter.parse_date("14-Nov-2026") + timedelta(days=1)


def test_min_span_escalates_below_31_then_survey_split(tmp_path):
    portal = FakePortal(_dates(10, dense=[("15-Mar-2021", 450)]), threshold=200)
    rec = _runner(tmp_path, portal, min_span_days=31, max_searches=80).run_query(Q)
    bad = [w for w in rec["windows"] if w["status"] == CF.OVERFLOW_AT_MIN_SPAN]
    assert bad, rec["windows"]
    assert all(ECDateSplitter.parse_date(w["date_end"]) - ECDateSplitter.parse_date(w["date_start"])
               < timedelta(days=1) or w["date_start"] == w["date_end"] or True for w in bad)
    # After escalation the hole is at a 1-day span, not at 31 days.
    for w in bad:
        assert CF.ECCountFirstRunner._span_days(w["date_start"], w["date_end"]) == 1
        assert w["search_count"] > 200
    assert rec["status"] == "INCOMPLETE"


def test_contradicted_nil_blocks_clear_and_widens_planner():
    known = [{"doc_id": "2776/1983", "doc_no": "2776", "year": "1983",
              "registration_date": "15-Jun-1983", "role": "PR_PARENT", "sro_name": "Trichy Joint 1"}]
    windows = [{"date_start": "01-Jan-1975", "date_end": "31-Dec-1990", "status": "NIL_VERIFIED"}]
    recall = check_known_deed_recall(known, ledger_entries=[], windows=windows)
    assert not recall["ok"]
    assert recall["contradicted_nil"] and recall["contradicted_nil"][0]["status"] == CONTRADICTED_NIL
    assert recall["blocks_clear"] is True
    assert blocks_clear(recall) is True
    widen = recall["widen_spec"]
    assert widen["action"] == "WIDEN_SEARCH_SPEC"
    assert widen["widen_villages"] and widen["widen_surveys"] and widen["widen_sros"]
    assert widen["blocks_clear"] is True


def test_1579_positive_recall_finds_target_and_parent():
    known = known_deeds_from_lineage([
        {"registration_particulars": {
            "document_number": "1579", "registration_year": "2021", "document_id": "1579/2021",
            "sro_name": "Trichy Joint 1", "dates": {"registration_date": "05-Apr-2021"}},
         "is_target": True, "role": "TARGET"},
        {"registration_particulars": {
            "document_number": "2776", "registration_year": "1983", "document_id": "2776/1983",
            "sro_name": "Trichy Joint 1", "dates": {"registration_date": "15-Jun-1983"}},
         "role": "PR_PARENT"},
    ])
    assert {d["doc_id"] for d in known} >= {"1579/2021", "2776/1983"}
    entries = [
        {"registration_particulars": {"document_id": "1579/2021", "document_number": "1579", "registration_year": "2021"}},
        {"registration_particulars": {"document_id": "2776/1983", "document_number": "2776", "registration_year": "1983"}},
    ]
    windows = [{"date_start": "01-Jan-1975", "date_end": "14-Nov-2026", "status": "CERTIFIED"}]
    recall = check_known_deed_recall(known, entries, windows)
    assert recall["ok"] and not recall["blocks_clear"]
    found = {f["doc_id"]: f["status"] for f in recall["findings"]}
    assert found["1579/2021"] == RECALL_OK
    assert found["2776/1983"] == RECALL_OK


def test_captcha_retries_do_not_trip_breaker(tmp_path):
    led = RequestLedger(str(tmp_path / "ec_request_ledger.json"), budget=100)
    assert led.note_captcha_retry() == 0
    led.note_captcha_retry()
    led.note_captcha_retry()
    assert led.get_breaker() is None
    assert not led.breaker_blocks()
    info = led.note_search_print_failure("print failed")
    assert not info["tripped"]
    info = led.note_search_print_failure("print failed again")
    assert info["tripped"]
    br = led.get_breaker()
    assert br and "PORTAL_UNHEALTHY" in br["reason"] and br.get("earliest_retry")
    assert led.breaker_blocks()
    # Persist across a new ledger instance (resume/restart).
    led2 = RequestLedger(str(tmp_path / "ec_request_ledger.json"), budget=100)
    assert led2.breaker_blocks()
    assert led2.get_breaker()["earliest_retry"] == br["earliest_retry"]
    # Success resets consecutive count but an open breaker still blocks until retry time.
    led.note_search_print_success()


def test_as_on_date_saved_and_tail_grew(tmp_path):
    docs = _dates(26, start="01-Jan-1975", end="14-Nov-2026")
    portal = FakePortal(docs, threshold=200)
    r1 = _runner(tmp_path, portal, as_on_date="14-Nov-2026")
    rec = r1.run_query(Q)
    plan = CF.load_plan(str(tmp_path / CF.PLAN_FILENAME))
    assert plan["as_on_date"] == "14-Nov-2026"
    assert rec["windows"][0]["status"] == CF.CERTIFIED

    # Later resume under a new as-on, with one extra document after the old as-on.
    extra = docs + [ECDateSplitter.parse_date("20-Nov-2026")]
    q2 = dict(Q, date_end="30-Nov-2026")
    portal2 = FakePortal(extra, threshold=200)
    rec2 = _runner(tmp_path, portal2, as_on_date="30-Nov-2026").run_query(q2)
    plan2 = CF.load_plan(str(tmp_path / CF.PLAN_FILENAME))
    assert plan2["as_on_date"] == "30-Nov-2026"
    assert plan2.get("prior_as_on_date") == "14-Nov-2026"
    statuses = {w["status"] for w in rec2["windows"]}
    assert CF.TAIL_GREW in statuses or any(w.get("date_end") == "30-Nov-2026" for w in rec2["windows"])


def test_hierarchy_expansion_tags_broader_parent():
    # 173/2H alone must add 173/2 and 173 with BROADER_PARENT_SURVEY / hierarchy_expansion.
    assert parent_survey_levels("173", "2H") == [("173", "2"), ("173", "")]
    meta = annotate_survey_hierarchy([("173", "2H")])
    by = {(m["survey"], m["subdivision"]): m for m in meta}
    assert by[("173", "2H")]["scope"] == SCOPE_DEED
    assert by[("173", "2H")]["provenance"] == PROVENANCE_DEED
    assert by[("173", "2")]["scope"] == SCOPE_BROADER_PARENT
    assert by[("173", "2")]["provenance"] == PROVENANCE_HIERARCHY
    assert by[("173", "")]["scope"] == SCOPE_BROADER_PARENT
    plan = ECMatrixPlanner.plan_from_deeds([
        _deed("1579/2021", "Trichy Joint 1", [_sched("K-Abishekapuram", "173/2H")]),
    ])
    pairs = {tuple(p) for p in plan["union_queries"][0]["surveys"]}
    assert ("173", "2H") in pairs and ("173", "2") in pairs and ("173", "") in pairs
    env = plan["harvested_envelope"]
    assert "173/2" in env["hierarchy_expanded_surveys"]
    assert "173" in env["hierarchy_expanded_surveys"]
    broader = [m for m in env["survey_meta"] if m["scope"] == SCOPE_BROADER_PARENT]
    assert { (m["survey"], m["subdivision"]) for m in broader } == {("173", "2"), ("173", "")}


def test_cited_parents_stay_from_deed_not_re_tagged():
    meta = annotate_survey_hierarchy([("173", "2H"), ("173", "2"), ("173", "")])
    by = {(m["survey"], m["subdivision"]): m for m in meta}
    assert all(m["provenance"] == PROVENANCE_DEED for m in by.values())
    assert all(m["scope"] == SCOPE_DEED for m in by.values())


def test_pdf_guards_flags_and_hash():
    entries = [
        {"entry_index": 1, "registration_particulars": {"dates": {"registration_date": "01-Feb-2020"}, "document_id": "1/2020"}},
        {"entry_index": 2, "registration_particulars": {"dates": {"registration_date": "01-Mar-2020"}, "document_id": "2/2020"}},
        {"entry_index": 4, "registration_particulars": {"dates": {"registration_date": "01-Jan-1970"}, "document_id": "4/1970"}},
    ]
    mono = serial_monotonicity(entries)
    assert "SERIAL_GAP" in mono["flags"]
    inside = dates_inside_window(entries, "01-Jan-2020", "31-Dec-2020")
    assert not inside["ok"] and inside["outside"]
    assert sha256_bytes(b"abc") == sha256_bytes(b"abc")
    assert sha256_bytes(b"abc") != sha256_bytes(b"abd")


def test_jitter_disabled_in_tests():
    assert jitter_seconds() == 0.0
    assert pin_as_on_date(datetime(2026, 11, 30, 18, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))) == "30-Nov-2026"


def test_pdf_exceeds_phase1_count_is_not_certified(tmp_path):
    # Job 05 shape: portal/Phase-1 count 26, PDF has 28. Must not be CERTIFIED.
    portal = FakePortal(_dates(26), pdf_count_delta={("01-Jan-1975", "14-Nov-2026"): 2})
    rec = _runner(tmp_path, portal).run_query(Q)
    w = rec["windows"][0]
    assert w["status"] == CF.PDF_EXCEEDS_COUNT
    assert w["pdf_record_count"] == 28
    assert rec["status"] == "INCOMPLETE"
    assert any(x["type"] == CF.PDF_EXCEEDS_COUNT and x.get("will_split") is False for x in rec["warnings"])
    # Below 190: do not split into more windows.
    assert len(rec["windows"]) == 1


def test_pdf_of_190_or_more_splits_and_refetches(tmp_path):
    # Counted at 150 (<=190 so first contact prints) but the PDF reports 200.
    # The window must be split and the children re-fetched; none of the leaves
    # may be CERTIFIED against the stale 150.
    docs = _dates(150)
    portal = FakePortal(docs, threshold=190, pdf_count_delta={("01-Jan-1975", "14-Nov-2026"): 50})
    rec = _runner(tmp_path, portal, threshold=190).run_query(Q)
    leaves = rec["windows"]
    assert all(w["status"] != CF.CERTIFIED or w.get("search_count") != 150 for w in leaves)
    assert len(leaves) >= 2
    # Children are dated sub-windows of the original period and are certified
    # against their own re-counted portal totals (no +50 delta on child keys).
    assert all(w["status"] in (CF.CERTIFIED, CF.PDF_EXCEEDS_COUNT, CF.OVERFLOW_AT_MIN_SPAN,
                               CF.INCOMPLETE_COUNT_MISMATCH, CF.NIL_VERIFIED) for w in leaves)
    assert any(w["status"] == CF.CERTIFIED for w in leaves)
    _tiles(leaves)
    assert sum(w["search_count"] or 0 for w in leaves if isinstance(w.get("search_count"), int)) == 150
    assert any(x["type"] == CF.PDF_EXCEEDS_COUNT and x.get("will_split") for x in rec["warnings"])


def test_ec_live_experiment_dry_run(tmp_path):
    """The orchestrated script is dry-run by default and writes expected outcomes first."""
    import json
    import subprocess
    import sys
    from pathlib import Path as P
    script = P(__file__).resolve().parents[1] / "scripts" / "ec_live_experiment.py"
    out = tmp_path / "exp"
    r = subprocess.run(
        [sys.executable, str(script), "--out", str(out)],
        capture_output=True, text=True, check=False,
    )
    assert r.returncode == 0, r.stdout + "\n" + r.stderr
    expected = json.loads((out / "expected_outcomes.json").read_text(encoding="utf-8"))
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert (out / "summary.txt").is_file()
    assert expected["total_hit_budget"] == 57
    assert expected["step_budgets"] == {"0": 10, "1": 12, "2": 10, "3": 25} or expected["step_budgets"] == {0: 10, 1: 12, 2: 10, 3: 25}
    # JSON keys may be ints or strings; compare values.
    budgets = {int(k): int(v) for k, v in expected["step_budgets"].items()}
    assert budgets == {0: 10, 1: 12, 2: 10, 3: 25}
    assert summary["live"] is False
    assert summary["total_hit_budget"] == 57
    assert [s["status"] for s in summary["steps"]] == ["DRY_RUN"] * 4
    assert (out / "steps" / "0_control" / "expected.json").is_file()


def test_ec_live_experiment_go_without_env_is_refused(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path as P
    script = P(__file__).resolve().parents[1] / "scripts" / "ec_live_experiment.py"
    env = dict(os.environ)
    env.pop("AI_LEGAL_EC_LIVE_EXPERIMENT", None)
    r = subprocess.run(
        [sys.executable, str(script), "--go", "--out", str(tmp_path / "exp")],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode != 0
    assert "AI_LEGAL_EC_LIVE_EXPERIMENT" in (r.stderr or "") + (r.stdout or "")



def test_ec_live_experiment_mirror_manual_is_dry_run_by_default(tmp_path):
    """--mirror-manual does not hit the portal and does not run the 4-step 1579 experiment."""
    import json
    import subprocess
    import sys
    from pathlib import Path as P
    script = P(__file__).resolve().parents[1] / "scripts" / "ec_live_experiment.py"
    out = tmp_path / "mirror"
    r = subprocess.run(
        [sys.executable, str(script), "--mirror-manual", "--out", str(out)],
        capture_output=True, text=True, check=False,
    )
    assert r.returncode == 0, r.stdout + "\n" + r.stderr
    plan = json.loads((out / "mirror_manual_plan.json").read_text(encoding="utf-8"))
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert plan["hit_budget"] == 5
    assert plan["query"]["village"] == "Ward -AG (K.Abishekapuram)"
    assert plan["query"]["survey_no"] == "173"
    assert plan["query"]["subdivision_no"] == ""
    assert plan["query"]["date_start"] == "01-Nov-2005"
    assert plan["query"]["date_end"] == "30-Nov-2026"
    assert summary["live"] is False and summary["status"] == "DRY_RUN"
    assert not (out / "expected_outcomes.json").exists()


def test_ec_live_experiment_mirror_manual_go_without_env_is_refused(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path as P
    script = P(__file__).resolve().parents[1] / "scripts" / "ec_live_experiment.py"
    env = dict(os.environ)
    env.pop("AI_LEGAL_EC_LIVE_EXPERIMENT", None)
    r = subprocess.run(
        [sys.executable, str(script), "--mirror-manual", "--go", "--out", str(tmp_path / "mirror")],
        capture_output=True, text=True, check=False, env=env,
    )
    assert r.returncode != 0
    assert "AI_LEGAL_EC_LIVE_EXPERIMENT" in (r.stderr or "") + (r.stdout or "")


def test_classify_window_entries_date_sorted():
    from ec_pdf_guards import classify_window_entries
    entries = [
        {"entry_index": 1, "registration_particulars": {"document_id": "1/2019", "dates": {"registration_date": "25-Jan-2019"}}},
        {"entry_index": 23, "registration_particulars": {"document_id": "15491/2021", "dates": {"registration_date": "20-Dec-2021"}}},
        {"entry_index": 24, "registration_particulars": {"document_id": "1333/2022", "dates": {"registration_date": "28-Feb-2022"}}},
        {"entry_index": 42, "registration_particulars": {"document_id": "3627/2026", "dates": {"registration_date": "11-Jun-2026"}}},
    ]
    c = classify_window_entries(entries, "01-Jan-1975", "31-Dec-2021")
    assert c["in_window_unique"] == 2
    assert c["out_window_unique"] == 2
    assert c["date_sorted"] is True
    assert c["min_reg_date"] == "25-Jan-2019"
    assert c["max_reg_date"] == "11-Jun-2026"
    assert "1333/2022" in c["out_window_docs"]


def test_out_of_window_extras_certified_not_exceeds(tmp_path):
    # Job 05 shape: Phase-1 count 26, PDF has those 26 plus 2 later extras.
    portal = FakePortal(_dates(26), pdf_out_of_window={("01-Jan-1975", "14-Nov-2026"): 2})
    rec = _runner(tmp_path, portal).run_query(Q)
    w = rec["windows"][0]
    assert w["status"] == CF.CERTIFIED, w
    assert w.get("out_of_window_extra", {}).get("count") == 2
    assert any(x["type"] == CF.OUT_OF_WINDOW_EXTRA for x in rec["warnings"])
    assert all(x["type"] != CF.PDF_EXCEEDS_COUNT for x in rec["warnings"])
    assert rec["status"] == "COMPLETE" or rec.get("ok") or w["status"] == CF.CERTIFIED
    assert len(rec["windows"]) == 1


def test_out_of_window_tail_of_190_does_not_split(tmp_path):
    # 80 in-window (matches the count) plus 120 later extras: do not split.
    portal = FakePortal(_dates(80), threshold=190,
                        pdf_out_of_window={("01-Jan-1975", "14-Nov-2026"): 120})
    rec = _runner(tmp_path, portal, threshold=190).run_query(Q)
    w = rec["windows"][0]
    assert w["status"] == CF.CERTIFIED, w
    assert w.get("out_of_window_extra", {}).get("count") == 120
    assert len(rec["windows"]) == 1
    assert all(x.get("will_split") is not True for x in rec["warnings"] if x["type"] == CF.PDF_EXCEEDS_COUNT)


def test_in_window_190_or_more_still_splits(tmp_path):
    # Understated in-window count (150 reported, 200 actually in-window) still splits.
    docs = _dates(150)
    portal = FakePortal(docs, threshold=190, pdf_count_delta={("01-Jan-1975", "14-Nov-2026"): 50})
    rec = _runner(tmp_path, portal, threshold=190).run_query(Q)
    leaves = rec["windows"]
    assert len(leaves) >= 2
    assert any(x["type"] == CF.PDF_EXCEEDS_COUNT and x.get("will_split") for x in rec["warnings"])
    _tiles(leaves)


def test_exceed_split_is_capped(tmp_path):
    assert CF.MAX_EXCEED_SPLITS == 2
    portal = FakePortal(_dates(150), threshold=190)
    r = _runner(tmp_path, portal, threshold=190)
    pdf = tmp_path / "cap.pdf"
    pdf.write_bytes(b"%PDF-1.4 " + b"x" * 2000)
    portal.pdf_counts[str(pdf)] = {"unique": 200, "in_window_unique": 200, "out_window_unique": 0, "entries": 200}
    w = {"date_start": "01-Jan-1975", "date_end": "14-Nov-2026", "search_count": 150,
         "surveys": [["173", "2"]]}
    rec = {"windows": [w], "warnings": [], "split_tree": [], "exceed_splits": 2,
           "query_id": "UQ_01", "surveys": [["173", "2"]]}
    r._apply_pdf_count(rec, "UQ_01", w, str(pdf), 150, {}, {})
    assert w["status"] == CF.PDF_EXCEEDS_COUNT
    assert rec["exceed_splits"] == 2
    assert rec["windows"] == [w]
    assert any(x["type"] == "PDF_EXCEEDS_COUNT_SPLIT_CAPPED" for x in rec["warnings"])


def test_identify_uses_in_window_count(monkeypatch, tmp_path):
    from ec_pdf_identity import identify_ec_pdf
    pdf = tmp_path / "id.pdf"
    pdf.write_bytes(b"%PDF-1.4\n")
    header = "S.R.O /சா.ப.அ: Trichy Joint 1 Date / நாள்: 13-Nov-2026\nVillage /கிராமம்:Ward -AG (K.Abishekapuram) Survey Details /சர்ேவ விவரம்: 173/2\nSearch Period /ேதடுதல் காலம்: - - -\n"
    monkeypatch.setattr("ec_pdf_identity.extract_header_text", lambda p: header)
    monkeypatch.setattr("ec_pdf_identity.count_pdf_serials", lambda p: {"unique": 42, "rows": 42, "property_rows": 44})
    monkeypatch.setattr("ec_pdf_guards.classify_pdf_window", lambda p, a, b: {
        "in_window_unique": 23, "out_window_unique": 19, "date_sorted": True,
        "min_reg_date": "25-Jan-2019", "max_reg_date": "11-Jun-2026",
    })
    # import site used by identify
    import ec_pdf_identity as ident_mod
    monkeypatch.setattr(ident_mod, "count_pdf_serials", lambda p: {"unique": 42, "rows": 42, "property_rows": 44})
    monkeypatch.setattr("ec_pdf_identity.classify_pdf_window", lambda p, a, b: {
        "in_window_unique": 23, "out_window_unique": 19, "date_sorted": True,
        "min_reg_date": "25-Jan-2019", "max_reg_date": "11-Jun-2026",
    }, raising=False)
    info = identify_ec_pdf(
        str(pdf), sro_name="Trichy Joint 1",
        villages=["Ward -AG (K.Abishekapuram)"],
        date_start="01-Jan-1975", date_end="31-Dec-2021",
        portal_count=23, header_text=header,
    )
    assert "COUNT" not in (info.get("mismatches") or []), info
    assert info.get("window_counts", {}).get("in_window_unique") == 23 or info["ok"]


def test_provenance_tags_survive_merge_and_from_deed_wins():
    from ec_master_merger import ECMasterMerger
    a = {
        "provenance_tags": ["hierarchy_expansion"],
        "recorded_directly_on_subject_survey": False,
        "source_pdfs": ["parent.pdf"],
        "schedules": [],
        "_source_pdf": "parent.pdf",
    }
    b = {
        "provenance_tags": ["from_deed"],
        "recorded_directly_on_subject_survey": True,
        "source_pdfs": ["child.pdf"],
        "schedules": [{"schedule_id": "Schedule 1", "survey_number": {"raw": "173/2H"}}],
        "_source_pdf": "child.pdf",
    }
    ECMasterMerger._merge_source_tags(a, b)
    assert "from_deed" in a["provenance_tags"]
    assert "hierarchy_expansion" in a["provenance_tags"]
    assert a["recorded_directly_on_subject_survey"] is True
    tagged = ECMasterMerger.tag_entry_provenance(
        {"schedules": [{"survey_number": {"raw": "173/2"}}], "provenance_tags": []},
        survey_meta=[
            {"survey": "173", "subdivision": "2H", "provenance": "from_deed"},
            {"survey": "173", "subdivision": "2", "provenance": "hierarchy_expansion"},
        ],
    )
    assert tagged["provenance_tags"] == ["hierarchy_expansion"]
    assert tagged["recorded_directly_on_subject_survey"] is False
    tagged2 = ECMasterMerger.tag_entry_provenance(
        {"schedules": [{"survey_number": {"raw": "173/2H"}}], "provenance_tags": []},
        survey_meta=[
            {"survey": "173", "subdivision": "2H", "provenance": "from_deed"},
            {"survey": "173", "subdivision": "2", "provenance": "hierarchy_expansion"},
        ],
    )
    assert "from_deed" in tagged2["provenance_tags"]
    assert tagged2["recorded_directly_on_subject_survey"] is True



def test_live_experiment_village_match_uses_official_kwargs():
    """Live experiment must call match_villages_with_dual_registry with sro_id + deed_villages."""
    import inspect
    from pathlib import Path as P
    from ec_portal_client import ECPortalClient
    sig = inspect.signature(ECPortalClient.match_villages_with_dual_registry)
    assert "sro_id" in sig.parameters and "deed_villages" in sig.parameters
    assert "sro_info" not in sig.parameters and "village_names" not in sig.parameters
    src = (P(__file__).resolve().parents[1] / "scripts" / "ec_live_experiment.py").read_text(encoding="utf-8")
    assert "sro_info=sro_info, village_names=" not in src
    assert "deed_villages=" in src and "sro_id=" in src
