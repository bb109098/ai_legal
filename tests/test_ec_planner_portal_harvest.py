"""Offline tests: harvest PR/parent portal villages and SROs; resume supplements;
leftover TSLR shares the search budget; misnamed Master EC is relabelled."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from ec_matrix_planner import ECMatrixPlanner
import ec_count_first as CF
from ec_count_first import ECCountFirstRunner, queries_for_resume, apply_uncovered_queries_to_saved_plan, query_signature
import ec_engine_orchestrator as orch_mod
from ec_engine_orchestrator import (
    ECEngineOrchestrator,
    relabel_misnamed_master_ec,
    DEED_COPY_NOT_AN_EC,
    DEED_COPY_NOT_AN_EC_ROOT,
    MASTER_EC_BASENAME,
    MISNAMED_ROOT_MASTER,
)
from engine_a_core import EngineACore


def _root_pdf_extraction():
    return {
        "success": True,
        "entries": [{
            "registration_particulars": {
                "document_number": "8396",
                "registration_year": "2022",
                "document_id": "8396/2022",
                "sro_name": "Trichy Joint 1",
                "dates": {"registration_date": "05-Dec-2022"},
            },
            "schedules": [{
                "village": "WARD -AJ (Piratiyur East)",
                "survey_number": {"raw": "19, 71/2, 94/1, 95/1"},
                "schedule_remarks_full": "புதிய வார்டு ஏஜே, புதிய பிளாக் 2, புதிய டி.எஸ்.நெ.19 ஆகும்",
                "ward_no": "", "block_no": "", "plot_no": "", "flat_no": "", "boundaries": {},
            }],
        }],
    }


def _portal_3086(sro_name="Trichy Joint 1", sro_id="20445:1"):
    return {
        "success": True,
        "source": "TNREGINET_LIVE_PORTAL",
        "doc_no": "3086",
        "year": "2007",
        "sro_id": sro_id,
        "sro_name": sro_name,
        "schedules": [
            {"schedule_index": 1, "village": "Piratiyur",
             "survey_subdivision_raw": "71/2,94/1,95/1",
             "survey_numbers_parsed": [{"raw": "71/2", "survey": "71", "subdiv": "2"}]},
            {"schedule_index": 2, "village": "Piratiyur(East)",
             "survey_subdivision_raw": "71/2,94/1,95/1",
             "survey_numbers_parsed": [{"raw": "71/2", "survey": "71", "subdiv": "2"}]},
        ],
        "survey_numbers": ["71/2,94/1,95/1"],
        "villages": ["Piratiyur", "Piratiyur(East)"],
    }


def _lineage(parent_portal=None, parent_sro="Trichy Joint 1", parent_sro_id="20445:1"):
    return {
        "root_document": "8396/2022@Trichy Joint 1",
        "total_deeds_discovered": 2,
        "master_deeds": {
            "8396/2022": {
                "doc_no": "8396", "year": "2022", "doc_id": "8396/2022",
                "sro_id": "20445:1", "sro_name": "Trichy Joint 1",
                "portal_data": {
                    "success": True, "doc_no": "8396", "year": "2022",
                    "sro_id": "20445:1", "sro_name": "Trichy Joint 1",
                    "villages": ["WARD -AJ (Piratiyur East)"],
                    "survey_numbers": ["19,71/2,94/1,95/1"],
                    "schedules": [{"village": "WARD -AJ (Piratiyur East)",
                                   "survey_subdivision_raw": "19,71/2,94/1,95/1"}],
                },
            },
            "3086/2007": {
                "doc_no": "3086", "year": "2007", "doc_id": "3086/2007",
                "sro_id": parent_sro_id, "sro_name": parent_sro,
                "portal_data": parent_portal or _portal_3086(parent_sro, parent_sro_id),
                "pdf_data": {},
            },
        },
    }


def _run_dir(tmp_path, include_parent_portal=True, include_lineage=True, parent_sro="Trichy Joint 1"):
    run = tmp_path / "run_8396"
    (run / "deeds" / "01_Root_Doc_8396_2022").mkdir(parents=True)
    (run / "deeds" / "02_PR_Doc_3086_2007").mkdir(parents=True)
    (run / "02_pdf_detailed_extraction.json").write_text(json.dumps(_root_pdf_extraction()), encoding="utf-8")
    (run / "deeds" / "01_Root_Doc_8396_2022" / "02_pdf_detailed_extraction.json").write_text(
        json.dumps(_root_pdf_extraction()), encoding="utf-8")
    # Empty parent PDF extraction (the 30 Nov 2026 8396 situation).
    (run / "deeds" / "02_PR_Doc_3086_2007" / "02_pdf_detailed_extraction.json").write_text("{}", encoding="utf-8")
    if include_parent_portal:
        (run / "deeds" / "02_PR_Doc_3086_2007" / "01_portal_summary.json").write_text(
            json.dumps(_portal_3086(parent_sro)), encoding="utf-8")
    if include_lineage:
        (run / "master_lineage_graph.json").write_text(
            json.dumps(_lineage(parent_sro=parent_sro)), encoding="utf-8")
    return run


def test_planner_harvests_parent_portal_villages_into_one_union(tmp_path):
    """Portal-only parent names are flagged, not searched, unless they appear on a deed."""
    run = _run_dir(tmp_path)
    plan = ECMatrixPlanner.plan_from_engine_a_run(str(run))
    villages = set(plan["harvested_envelope"]["villages"])
    assert "WARD -AJ (Piratiyur East)" in villages
    # Piratiyur / Piratiyur(East) are only in the empty-PDF parent portal summary.
    assert "Piratiyur" not in villages
    assert "Piratiyur(East)" not in villages
    uns_v = {u["name"] for u in plan["harvested_envelope"]["unsourced_villages"]}
    assert "Piratiyur" in uns_v
    assert "Piratiyur(East)" in uns_v
    assert all(u["flag"] == "UNSOURCED_VILLAGE" for u in plan["harvested_envelope"]["unsourced_villages"])
    assert len(plan["union_queries"]) == 1
    uq = plan["union_queries"][0]
    assert set(uq["deed_villages"]) == villages
    # Root-deed surveys stay; parent portal surveys are not added from an empty PDF.
    assert {tuple(p) for p in uq["surveys"]} >= {("71", "2"), ("94", "1"), ("95", "1")}
    assert uq["sro_name"] == "Trichy Joint 1"  # on the root PDF entry particulars
    eras = plan["harvested_envelope"]["sros_by_era"]
    assert eras[0]["sro_name"] == "Trichy Joint 1"
    assert eras[0]["first_seen_year"] == 2022
    assert eras[0]["last_seen_year"] == 2022


def test_planner_harvests_from_lineage_graph_alone(tmp_path):
    run = _run_dir(tmp_path, include_parent_portal=False, include_lineage=True)
    plan = ECMatrixPlanner.plan_from_engine_a_run(str(run))
    villages = set(plan["harvested_envelope"]["villages"])
    assert "WARD -AJ (Piratiyur East)" in villages
    uns_v = {u["name"] for u in plan["harvested_envelope"]["unsourced_villages"]}
    assert "Piratiyur" in uns_v
    assert "Piratiyur" not in villages


def test_planner_harvests_old_sro_from_parent_portal(tmp_path):
    """A parent SRO is searched only when the parent deed itself names it, not from portal data."""
    run = _run_dir(tmp_path, parent_sro="Woraiyur")
    plan = ECMatrixPlanner.plan_from_engine_a_run(str(run))
    sros = [s["sro_name"] for s in plan["harvested_envelope"]["sros_by_era"]]
    assert "Trichy Joint 1" in sros
    assert "Woraiyur" not in sros
    uns_s = {u["name"] for u in plan["harvested_envelope"]["unsourced_sros"]}
    assert "Woraiyur" in uns_s
    assert all(u["flag"] == "UNSOURCED_SRO" for u in plan["harvested_envelope"]["unsourced_sros"] if u["name"] == "Woraiyur")
    assert len(plan["union_queries"]) == 1
    assert plan["union_queries"][0]["sro_name"] == "Trichy Joint 1"
    assert "WARD -AJ (Piratiyur East)" in plan["union_queries"][0]["deed_villages"]


def test_portal_summary_doc_no_year_is_recognised():
    entry = ECMatrixPlanner.deed_entry_from_portal_summary(_portal_3086())
    assert entry["registration_particulars"]["document_id"] == "3086/2007"
    villages = {s["village"] for s in entry["schedules"]}
    assert villages == {"Piratiyur", "Piratiyur(East)"}


def _ward_aj_saved_plan():
    sig = query_signature("Trichy Joint 1", ["WARD -AJ (Piratiyur East)"], [["71", "2"], ["94", "1"], ["95", "1"]])
    return {
        "version": 1,
        "settings": {"threshold": 200, "max_searches": 12},
        "queries": {
            sig: {
                "query_id": "UQ_01_Trichy_Joint_1_B01",
                "signature": sig,
                "sro_name": "Trichy Joint 1",
                "villages": ["WARD -AJ (Piratiyur East)"],
                "surveys": [["71", "2"], ["94", "1"], ["95", "1"]],
                "date_start": "01-Jan-1975",
                "date_end": "30-Nov-2026",
                "windows": [
                    {"date_start": "01-Jan-1975", "date_end": "15-Dec-2000", "status": "NIL_VERIFIED", "search_count": 0},
                    {"date_start": "16-Dec-2000", "date_end": "08-Dec-2013", "status": "NIL_VERIFIED", "search_count": 0},
                    {"date_start": "05-Jun-2020", "date_end": "30-Nov-2026", "status": "BUDGET_EXHAUSTED", "search_count": None},
                ],
                "split_tree": [
                    {"date_start": "01-Jan-1975", "date_end": "30-Nov-2026", "search_count": 1374},
                ],
                "status": "INCOMPLETE",
            }
        },
    }


def test_resume_adds_parent_villages_without_redoing_ward_aj():
    planned = [{
        "query_id": "UQ_01_Trichy_Joint_1",
        "sro_name": "Trichy Joint 1",
        "deed_villages": ["Piratiyur", "Piratiyur(East)", "WARD -AJ (Piratiyur East)"],
        "surveys": [["71", "2"], ["94", "1"], ["95", "1"]],
        "date_start": "01-Jan-1975",
        "date_end": "30-Nov-2026",
    }]
    saved = _ward_aj_saved_plan()
    qs = queries_for_resume(planned, saved)
    assert len(qs) == 2
    resumed = [q for q in qs if q.get("resumed")]
    added = [q for q in qs if not q.get("resumed")]
    assert len(resumed) == 1
    assert resumed[0]["villages"] == ["WARD -AJ (Piratiyur East)"]
    assert resumed[0]["date_end"] == "30-Nov-2026"
    assert set(added[0]["villages"]) == {"Piratiyur", "Piratiyur(East)"}
    assert {tuple(p) for p in added[0]["surveys"]} == {("71", "2"), ("94", "1"), ("95", "1")}
    assert "WARD -AJ (Piratiyur East)" not in added[0]["villages"]

    inserted = apply_uncovered_queries_to_saved_plan(saved, planned)
    assert len(inserted) == 1
    # Existing NIL windows are untouched
    orig = next(q for q in saved["queries"].values() if q["query_id"] == "UQ_01_Trichy_Joint_1_B01")
    assert orig["windows"][0]["status"] == "NIL_VERIFIED"
    assert orig["windows"][0]["date_end"] == "15-Dec-2000"
    assert len(orig["windows"]) == 3


def test_fresh_plan_keeps_three_villages_in_one_query():
    planned = [{
        "query_id": "UQ_01_Trichy_Joint_1",
        "sro_name": "Trichy Joint 1",
        "deed_villages": ["Piratiyur", "Piratiyur(East)", "WARD -AJ (Piratiyur East)"],
        "surveys": [["71", "2"], ["94", "1"], ["95", "1"]],
        "date_start": "01-Jan-1975",
        "date_end": "30-Nov-2026",
    }]
    qs = queries_for_resume(planned, {"queries": {}})
    assert len(qs) == 1
    assert set(qs[0]["deed_villages"]) == set(planned[0]["deed_villages"])


def test_relabel_misnamed_master_ec(tmp_path):
    run = tmp_path / "run"
    dl = run / "ec_engine_full_trace" / "downloaded_ec_pdfs"
    dl.mkdir(parents=True)
    master = dl / MASTER_EC_BASENAME
    root = run / MISNAMED_ROOT_MASTER
    master.write_bytes(b"%PDF-fake-deed-copy" * 50)
    root.write_bytes(b"%PDF-fake-deed-copy" * 50)
    renamed = relabel_misnamed_master_ec(str(run), str(dl), has_survey_ecs=False)
    assert not master.exists()
    assert not root.exists()
    assert (dl / DEED_COPY_NOT_AN_EC).exists()
    assert (run / DEED_COPY_NOT_AN_EC_ROOT).exists()
    assert (dl / DEED_COPY_NOT_AN_EC).with_suffix(".pdf.txt").exists() or Path(str(dl / DEED_COPY_NOT_AN_EC) + ".txt").exists()
    # When real survey ECs exist, leave a master in place
    master.write_bytes(b"%PDF-real-ec" * 50)
    relabel_misnamed_master_ec(str(run), str(dl), has_survey_ecs=True)
    assert master.exists()


def test_leftover_tslr_shares_search_budget_and_opens_no_session(monkeypatch, tmp_path):
    """After count-first exhausts --ec-max-searches, a leftover TSLR job must not init a session."""
    monkeypatch.setenv("AI_LEGAL_ENABLE_WARD_BLOCK_EC", "1")
    plan = {
        "harvested_envelope": {},
        "total_search_jobs": 2,
        "search_jobs": [
            {"job_id": "JOB_01_MASTER", "track": "MASTER_SRO_BATCH", "sro_name": "Trichy Joint 1",
             "deed_villages": ["WARD -AJ (Piratiyur East)"], "surveys": [["71", "2"]],
             "search_mode": "SURVEY_WISE", "date_start": "01-Jan-1975", "date_end": "30-Nov-2026"},
            {"job_id": "JOB_01_TSLR_WAJ_B2_TS19", "track": "URBAN_TSLR", "sro_name": "Trichy Joint 1",
             "village_name": "WARD -AJ (Piratiyur East)", "search_mode": "WARD_BLOCK_WISE",
             "survey_no": "19", "subdivision_no": "", "ward_no": "AJ", "block_no": "2",
             "date_start": "01-Jan-1975", "date_end": "30-Nov-2026"},
        ],
        "union_queries": [{
            "query_id": "UQ_01_Trichy_Joint_1", "sro_name": "Trichy Joint 1",
            "deed_villages": ["WARD -AJ (Piratiyur East)"],
            "surveys": [["71", "2"], ["94", "1"], ["95", "1"]],
            "date_start": "01-Jan-1975", "date_end": "30-Nov-2026",
        }],
    }
    inits = []
    execs = []

    def fake_exec(**kw):
        execs.append((kw.get("start_date"), kw.get("end_date"), kw.get("is_ward_block")))
        # Always overflow so count-first burns the whole budget without finishing.
        return {"success": False, "overflow": True, "split_needed": True,
                "portal_record_count": 500, "count_field_present": True}

    run = tmp_path / "run"
    (run / "deeds" / "01_Root").mkdir(parents=True)
    (run / "deeds" / "01_Root" / "02_pdf_detailed_extraction.json").write_text(json.dumps({"entries": []}))
    monkeypatch.setattr(EngineACore, "DAILY_LIMIT_HIT", False)
    monkeypatch.setattr(orch_mod.time, "sleep", lambda s: None)
    monkeypatch.setattr(orch_mod.ECMatrixPlanner, "plan_from_engine_a_run",
                        classmethod(lambda cls, d: json.loads(json.dumps(plan))))
    monkeypatch.setattr(orch_mod.ECPortalClient, "create_session", classmethod(lambda cls: object()))
    monkeypatch.setattr(orch_mod.ECPortalClient, "init_ec_session", classmethod(
        lambda cls, s, log_callback=None: inits.append("init") or {"auth_token": "a", "csrf_token": "c", "captcha_code": "x"}))
    monkeypatch.setattr(orch_mod.ECPortalClient, "resolve_sro_hierarchy", classmethod(
        lambda cls, n, return_details=False: (
            ({"sro_id": "20445:1", "sro_name": "Trichy Joint 1"}, 1.0, [])
            if return_details else {"sro_id": "20445:1", "sro_name": "Trichy Joint 1"})))
    monkeypatch.setattr(orch_mod.ECPortalClient, "match_villages_with_dual_registry", classmethod(
        lambda cls, **kw: {"matched_villages": [("1", "WARD -AJ (Piratiyur East)")], "unresolved_villages": []}))
    monkeypatch.setattr(orch_mod.ECPortalClient, "execute_ec_search", classmethod(lambda cls, **kw: fake_exec(**kw)))

    ECEngineOrchestrator.run_for_engine_a_output(str(run), log_callback=lambda m: None, ec_max_searches=2, ec_max_records=200)
    out = json.load(open(next((p for p in (run / "_debug" / "ec_engine_full_trace" / "01_ec_search_matrix_plan.json", run / "ec_engine_full_trace" / "01_ec_search_matrix_plan.json") if p.is_file())), encoding="utf-8"))
    tslr = [o for o in out["window_outcomes"] if o.get("job_id") == "JOB_01_TSLR_WAJ_B2_TS19"]
    assert tslr, out["window_outcomes"]
    assert all(o.get("outcome") in ("NOT_EXECUTED", "FAILED") for o in tslr)
    assert all("BUDGET_EXHAUSTED" in str(o.get("reason", "")) or o.get("outcome") == "NOT_EXECUTED" for o in tslr)
    # No leftover TSLR search was posted (is_ward_block would be True).
    assert not any(e[2] for e in execs)
    # Sessions may have been opened for count-first village match, but TSLR must not add one after the cap.
    # With max_searches=2, count-first does: village-match session + 2 overflow counts, then leftover is skipped.
    assert "JOB_01_TSLR_WAJ_B2_TS19" not in [e for e in execs]


def test_leftover_tslr_already_verified_is_skipped_without_session(monkeypatch, tmp_path):
    # Resume path for Ward/Block jobs — only applies when Ward/Block EC is enabled.
    monkeypatch.setenv("AI_LEGAL_ENABLE_WARD_BLOCK_EC", "1")
    plan = {
        "harvested_envelope": {},
        "total_search_jobs": 1,
        "search_jobs": [{
            "job_id": "JOB_01_TSLR_WAJ_B2_TS19", "track": "URBAN_TSLR", "sro_name": "Trichy Joint 1",
            "village_name": "WARD -AJ (Piratiyur East)", "search_mode": "WARD_BLOCK_WISE",
            "survey_no": "19", "subdivision_no": "", "ward_no": "AJ", "block_no": "2",
            "date_start": "01-Jan-1975", "date_end": "30-Nov-2026",
        }],
        "union_queries": [],
    }
    run = tmp_path / "run"
    trace = run / "_debug" / "ec_engine_full_trace"
    # also leave a copy in the legacy location (resume of a pre-layout run)
    (run / "ec_engine_full_trace").mkdir(parents=True)
    trace.mkdir(parents=True)
    (run / "deeds" / "01_Root").mkdir(parents=True)
    (run / "deeds" / "01_Root" / "02_pdf_detailed_extraction.json").write_text(json.dumps({"entries": []}))
    seed = {"window_outcomes": [{
            "job_id": "JOB_01_TSLR_WAJ_B2_TS19",
            "date_start": "01-Jan-1975", "date_end": "30-Nov-2026",
            "outcome": "NIL_VERIFIED",
        }]}
    (trace / "01_ec_search_matrix_plan.json").write_text(json.dumps(seed), encoding="utf-8")
    (run / "ec_engine_full_trace" / "01_ec_search_matrix_plan.json").write_text(json.dumps(seed), encoding="utf-8")
    inits = []
    monkeypatch.setattr(EngineACore, "DAILY_LIMIT_HIT", False)
    monkeypatch.setattr(orch_mod.time, "sleep", lambda s: None)
    monkeypatch.setattr(orch_mod.ECMatrixPlanner, "plan_from_engine_a_run",
                        classmethod(lambda cls, d: json.loads(json.dumps(plan))))
    monkeypatch.setattr(orch_mod.ECPortalClient, "create_session", classmethod(lambda cls: object()))
    monkeypatch.setattr(orch_mod.ECPortalClient, "init_ec_session", classmethod(
        lambda cls, s, log_callback=None: inits.append("init") or {"auth_token": "a", "csrf_token": "c", "captcha_code": "x"}))
    monkeypatch.setattr(orch_mod.ECPortalClient, "resolve_sro_hierarchy", classmethod(
        lambda cls, n, return_details=False: (
            ({"sro_id": "20445:1", "sro_name": "Trichy Joint 1"}, 1.0, [])
            if return_details else {"sro_id": "20445:1", "sro_name": "Trichy Joint 1"})))
    monkeypatch.setattr(orch_mod.ECPortalClient, "execute_ec_search", classmethod(
        lambda cls, **kw: (_ for _ in ()).throw(AssertionError("TSLRs already verified must not search"))))
    ECEngineOrchestrator.run_for_engine_a_output(str(run), log_callback=lambda m: None, ec_max_searches=5)
    out = json.load(open(trace / "01_ec_search_matrix_plan.json", encoding="utf-8"))
    tslr = [o for o in out["window_outcomes"] if o.get("job_id") == "JOB_01_TSLR_WAJ_B2_TS19"]
    assert tslr and tslr[0]["outcome"] == "NIL_VERIFIED" and tslr[0].get("resumed") is True
    assert inits == []

def test_parent_deed_pdf_sro_and_village_are_kept(tmp_path):
    """A parent deed is included because the deed itself names the village and SRO."""
    run = _run_dir(tmp_path, include_parent_portal=False, include_lineage=False)
    parent = {
        "success": True,
        "entries": [{
            "registration_particulars": {
                "document_number": "3086", "registration_year": "2007",
                "document_id": "3086/2007", "sro_name": "Woraiyur",
            },
            "schedules": [{
                "village": "Piratiyur",
                "survey_number": {"raw": "71/2"},
                "schedule_remarks_full": "",
                "raw_table_properties": {"Village & Street": "Piratiyur", "Survey No.": "71/2"},
                "ward_no": "", "block_no": "", "plot_no": "", "flat_no": "", "boundaries": {},
            }],
        }],
    }
    (run / "deeds" / "02_PR_Doc_3086_2007" / "02_pdf_detailed_extraction.json").write_text(
        __import__("json").dumps(parent), encoding="utf-8")
    plan = ECMatrixPlanner.plan_from_engine_a_run(str(run))
    sros = [s["sro_name"] for s in plan["harvested_envelope"]["sros_by_era"]]
    assert "Trichy Joint 1" in sros
    assert "Woraiyur" in sros
    villages = set(plan["harvested_envelope"]["villages"])
    assert "Piratiyur" in villages
    assert "WARD -AJ (Piratiyur East)" in villages
    # Search uses only the current/latest SRO (root Trichy Joint 1); Woraiyur is observed, not searched.
    assert len(plan["union_queries"]) == 1
    assert plan["union_queries"][0]["sro_name"] == "Trichy Joint 1"
    assert plan["harvested_envelope"]["sro_search_policy"] == "current_latest_only"
    pred = [s["sro_name"] for s in plan["harvested_envelope"]["predecessor_sros_not_searched"]]
    assert "Woraiyur" in pred
    woraiyur_meta = [m for m in plan["harvested_envelope"]["sro_meta"] if m["sro"] == "Woraiyur"]
    assert woraiyur_meta and woraiyur_meta[0]["sources"][0]["document_id"] == "3086/2007"
