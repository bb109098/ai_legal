"""Regression tests for bugs caught during the live 1579/2021 local end-to-end run."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from engines.engine_b import ec_final_output
from engines.engine_b.ec_rest_footer import parse_search_period_from_text
import ec_engine_orchestrator as orch_mod
from ec_engine_orchestrator import ECEngineOrchestrator
from engines.engine_a.recursive_pr_engine import RecursivePREngine
from engines.engine_a.engine_a_core import EngineACore


def test_webapp_show_only_scrolls_on_view_change_and_devlog_respects_scroll():
    """Polling viewProgress every 1.5s must not snap window scroll back to top or jump the log."""
    js = Path(__file__).resolve().parents[1] / "webapp" / "static" / "app.js"
    text = js.read_text(encoding="utf-8")
    assert "state.view !== name" in text
    assert "state.view = name" in text
    assert "atBottom" in text


def test_rest_footer_parses_official_sro_from_to_header_period():
    """Official TNREGINET REST PDFs print 'Sub Registrar Office: From <d1> To <d2>'."""
    header = (
        "Certificate of Encumbrance on Property\n"
        "Data Availability Period for Village: K-Abishekapuram\n"
        "Trichy Joint 1 Sub Registrar Office: From 18-Dec-2000 To 03-Dec-2026\n"
        "Data Availability Period for Village: Ward -AG (K.Abishekapuram)\n"
        "Trichy Joint 1 Sub Registrar Office: From 18-Dec-2000 To 03-Dec-2026\n"
    )
    assert parse_search_period_from_text(header) == ("18-Dec-2000", "03-Dec-2026")
    # Disagreeing periods must not guess
    conflict = (
        "Trichy Joint 1 Sub Registrar Office: From 18-Dec-2000 To 03-Dec-2026\n"
        "Trichy Joint 1 Sub Registrar Office: From 01-Jan-1975 To 17-Dec-2000\n"
    )
    assert parse_search_period_from_text(conflict) is None


def test_reconciliation_matches_rest_windows_when_ledger_uses_merged_master(tmp_path, monkeypatch):
    """REST windows reconciled against a Master_Property_EC ledger must fall back to date counts
    and compare against PDF entry count (not inflated multi-schedule row count)."""
    run_dir = tmp_path / "run_20261204_Doc_1579_2021_Trichy_Joint_1"
    trace_dir = run_dir / "_debug" / "ec_engine_full_trace"
    dl_dir = run_dir / "_debug" / "downloaded_ec_pdfs"
    trace_dir.mkdir(parents=True)
    dl_dir.mkdir(parents=True)

    pdf1 = dl_dir / "ec_rest_UQ_01_Trichy_Joint_1_01Jan1975_to_17Dec2000.pdf"
    pdf2 = dl_dir / "ec_rest_UQ_01_Trichy_Joint_1_18Dec2000_to_03Dec2026.pdf"
    pdf1.write_bytes(b"%PDF-1.4\n" + b"0" * 1500)
    pdf2.write_bytes(b"%PDF-1.4\n" + b"0" * 1500)

    matrix_plan = {
        "ec_route": "rest",
        "rest_ec": {
            "status": "ok",
            "queries": [
                {
                    "query_id": "UQ_01_Trichy_Joint_1",
                    "sro_name": "Trichy Joint 1",
                    "sro_id": "20445",
                    "status": "ok",
                    "windows": [
                        {
                            "date_start": "18-Dec-2000",
                            "date_end": "03-Dec-2026",
                            "count": 2,
                            "status": "ok",
                            "pdf_saved": str(pdf2),
                        },
                        {
                            "date_start": "01-Jan-1975",
                            "date_end": "17-Dec-2000",
                            "count": 1,
                            "status": "ok",
                            "pdf_saved": str(pdf1),
                        },
                    ],
                }
            ],
        },
    }
    (trace_dir / "01_ec_search_matrix_plan.json").write_text(json.dumps(matrix_plan), encoding="utf-8")

    # Ledger compiled from Master_Property_EC_1975_2026.pdf (no individual ec_rest_* source names)
    ledger = {
        "transactions": [
            {
                "document_id": "10/1983",
                "_source_pdf": "Master_Property_EC_1975_2026.pdf",
                "source_pdfs": ["Master_Property_EC_1975_2026.pdf"],
                "registration_particulars": {"dates": {"registration_date": "27-Apr-1983"}},
            },
            {
                "document_id": "1579/2021",
                "_source_pdf": "Master_Property_EC_1975_2026.pdf",
                "source_pdfs": ["Master_Property_EC_1975_2026.pdf"],
                "registration_particulars": {"dates": {"registration_date": "11-Mar-2021"}},
            },
            {
                "document_id": "1583/2021",
                "_source_pdf": "Master_Property_EC_1975_2026.pdf",
                "source_pdfs": ["Master_Property_EC_1975_2026.pdf"],
                "registration_particulars": {"dates": {"registration_date": "12-Mar-2021"}},
            },
        ],
        "total_unique_transactions": 3,
        "duplicates_removed": 0,
        "doc_less_entries_kept": 0,
    }

    # Simulate pdf2 having 3 schedule rows across 2 entries (mirroring 123 rows vs 120 entries)
    import ec_count_first

    def fake_count_pdf_records(p: str):
        if os.path.basename(p) == pdf2.name:
            return {"unique": 2, "rows": 3, "entries": 2}
        return {"unique": 1, "rows": 1, "entries": 1}

    monkeypatch.setattr(ec_count_first, "count_pdf_records", fake_count_pdf_records)
    monkeypatch.setattr(ec_final_output, "_authentic_survey_ec", lambda p: True)

    res = ec_final_output.write_final_output(str(run_dir), ledger=ledger, log_callback=lambda *_: None)
    assert res["coverage"] == "COMPLETE"
    rec = json.loads((Path(res["output_dir"]) / "EC_Coverage_Reconciliation.json").read_text(encoding="utf-8"))
    assert rec["coverage"] == "COMPLETE"
    assert all(w["status"] == "MATCHED" for w in rec["windows"])
    counts = {(w["date_start"], w["date_end"]): (w["portal_countNoRecords"], w["pdf_serial_count"], w["json_entry_count"]) for w in rec["windows"]}
    assert counts[("18-Dec-2000", "03-Dec-2026")] == (2, 2, 2)
    assert counts[("01-Jan-1975", "17-Dec-2000")] == (1, 1, 1)


def test_recursive_pr_reuses_prefetched_root_without_duplicate_portal_call(tmp_path, monkeypatch):
    """When the root deed was already fetched for confirmation, PR BFS must reuse it without
    calling EngineACore.fetch_portal_document again (and skip jitter before the first PR fetch)."""
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    root_pdf = run_dir / "Deed_1579_2021.pdf"
    root_pdf.write_bytes(b"%PDF-1.4\nroot\n")

    prefetched_portal = {
        "success": True,
        "total_records_found": 1,
        "sro_id": "20445:1",
        "sro_name": "Trichy Joint 1",
        "official_pdf_saved": str(root_pdf),
        "villages": ["K-Abishekapuram"],
        "survey_numbers": ["173/2H"],
    }
    prefetched_pdf_res = {
        "success": True,
        "entries": [
            {
                "registration_particulars": {
                    "document_number": "1579",
                    "registration_year": "2021",
                    "document_id": "1579/2021",
                    "sro_name": "Trichy Joint 1",
                    "dates": {"registration_date": "11-Mar-2021"},
                },
                "nature_of_deed": "Sale deed",
                "parties": {"executants": [{"name": "Seller A"}], "claimants": [{"name": "Buyer B"}]},
                "pr_lineage": {
                    "pr_raw": "2776/1983",
                    "pr_documents": [{"doc_no": "2776", "year": "1983", "formatted": "2776/1983"}],
                },
                "schedules": [{"village": "K-Abishekapuram", "survey_no": "173/2H"}],
            }
        ],
    }

    fetch_calls = []
    sleeps = []

    def fake_fetch(sro_id, sro_name, doc_no, year, book_no="1", run_folder="", log_callback=None, **kw):
        fetch_calls.append(f"{doc_no}/{year}")
        return {"success": False, "total_records_found": 0, "error": "NO_RECORDS_FOUND"}

    import engines.engine_a.recursive_pr_engine as rpe_mod
    monkeypatch.setattr(
        rpe_mod.EngineACore,
        "fetch_portal_document",
        classmethod(lambda cls, *a, **k: fake_fetch(*a, **k)),
    )
    monkeypatch.setattr(rpe_mod.time, "sleep", lambda s: sleeps.append(s))

    res = RecursivePREngine.execute_lineage_discovery(
        root_doc_no="1579",
        root_year="2021",
        root_sro_id="20445:1",
        root_sro_name="Trichy Joint 1",
        run_folder=str(run_dir),
        log_callback=lambda *_: None,
        prefetched_root_portal=prefetched_portal,
        prefetched_root_pdf_res=prefetched_pdf_res,
    )

    assert "1579/2021" not in fetch_calls
    assert "2776/1983" in fetch_calls
    assert sleeps == [], f"Unexpected jitter sleep before first PR portal call: {sleeps}"
    assert (run_dir / "deeds" / "01_Root_Doc_1579_2021" / "Deed_1579_2021.pdf").is_file()
    assert res["total_deeds_discovered"] >= 1


def test_ward_block_job_opens_single_captcha_session_for_village_and_search(tmp_path, monkeypatch):
    """A WARD_BLOCK_WISE job must reuse the village-match session for its depth=0 search (1 captcha, not 2)."""
    monkeypatch.setenv("AI_LEGAL_ENABLE_WARD_BLOCK_EC", "1")
    run = tmp_path / "run"
    (run / "deeds" / "01_Root_Doc_1579_2021").mkdir(parents=True)
    (run / "deeds" / "01_Root_Doc_1579_2021" / "02_pdf_detailed_extraction.json").write_text(
        json.dumps({"entries": []}), encoding="utf-8"
    )
    plan = {
        "harvested_envelope": {},
        "total_search_jobs": 1,
        "search_jobs": [
            {
                "job_id": "JOB_01_TSLR_WAG_B0014_TS13",
                "track": "URBAN_TSLR",
                "sro_name": "Trichy Joint 1",
                "village_name": "Ward -AG (K.Abishekapuram)",
                "search_mode": "WARD_BLOCK_WISE",
                "ward_no": "AG",
                "block_no": "0014",
                "survey_no": "13",
                "subdivision_no": "",
                "date_start": "01-Jan-1975",
                "date_end": "04-Dec-2026",
            }
        ],
        "union_queries": [],
    }
    init_calls = []
    search_sessions = []

    def fake_create_session(cls):
        return {"sid": len(init_calls) + 1}

    def fake_init_session(cls, sess, log_callback=None):
        init_calls.append(sess)
        return {"auth_token": "a", "csrf_token": "c", "captcha_code": "X"}

    def fake_match(cls, session, csrf_token, sro_id, deed_villages, log_callback=None):
        return {"matched_villages": [("999", "Ward -AG (K.Abishekapuram)")], "unresolved_villages": []}

    def fake_search(cls, **kw):
        search_sessions.append(kw.get("session"))
        return {
            "success": True,
            "nil": True,
            "records": [],
            "pdf_saved": None,
            "count_field_present": True,
            "portal_record_count": 0,
        }

    monkeypatch.setattr(orch_mod.ECMatrixPlanner, "plan_from_engine_a_run", classmethod(lambda cls, d: json.loads(json.dumps(plan))))
    monkeypatch.setattr(orch_mod.ECPortalClient, "create_session", classmethod(fake_create_session))
    monkeypatch.setattr(orch_mod.ECPortalClient, "init_ec_session", classmethod(fake_init_session))
    monkeypatch.setattr(orch_mod.ECPortalClient, "match_villages_with_dual_registry", classmethod(fake_match))
    monkeypatch.setattr(orch_mod.ECPortalClient, "execute_ec_search", classmethod(fake_search))
    monkeypatch.setattr(
        orch_mod.ECEngineOrchestrator,
        "resolve_search_sro",
        classmethod(lambda cls, name, log=None: ({"sro_id": "20445:1", "sro_name": "Trichy Joint 1", "district_id": "20034", "zone_id": "6"}, 1.0, [], None)),
    )

    ECEngineOrchestrator.run_for_engine_a_output(
        engine_a_run_dir=str(run),
        log_callback=lambda *_: None,
        ec_count_first=False,
        ec_route="website",
    )

    assert len(init_calls) == 1, f"Expected 1 captcha session init, got {len(init_calls)}"
    assert len(search_sessions) == 1
    assert search_sessions[0] is init_calls[0]


def test_ward_label_code_extraction_covers_all_tnreginet_formats():
    from engines.engine_b.ec_portal_client import ECPortalClient

    cases = {
        "AG K. ABISHEKAPURAM (P)": "AG",
        "A.L.Ward PIRATIYUR EAST (P)": "AL",
        "A.M WARD PIRATIYUR WEST": "AM",
        "A.A WARD KO. ABISHEKAPURAM (P)": "AA",
        "L.WARD PUTHUR (P)": "L",
        "Y Ward PUTHUR (P)": "Y",
        "X K. ABISHEKAPURAM (P)": "X",
        "Ward - AG": "AG",
    }
    for label, expected in cases.items():
        assert ECPortalClient._extract_ward_code_from_label(label) == expected, label


def test_ward_block_cascade_resolves_real_town_id_ward_code_and_block_code(tmp_path):
    """WARD_BLOCK_WISE must load openBlockWardWiseSearch and resolve townId/wardCode/blockCode
    via TNREGINET's cascading dropdown endpoints rather than posting raw 'AG' / village_id."""
    from engines.engine_b.ec_portal_client import ECPortalClient

    class FakeResp:
        def __init__(self, text, status_code=200):
            self.text = text
            self.status_code = status_code

    captured_posts = []

    class FakeSession:
        def post(self, url, data=None, headers=None, verify=False, timeout=20):
            captured_posts.append((url, data))
            if "actionVal=openBlockWardWiseSearch" in url:
                return FakeResp(
                    '<input type="hidden" name="isWardBlockWise" value="true">'
                    '<input type="hidden" name="isPlotFlatWise" value="false">'
                    '<input type="hidden" name="selectedTownId" value="">'
                )
            if "actionVal=loadMappedRevenueVillageThorughGuidelineVillage" in url:
                return FakeResp("<?xml version='1.0'?><#>false")
            if "actionVal=getTownDetails" in url:
                return FakeResp(
                    "<?xml version='1.0'?><select id='cmb_reg_town_revenue'>"
                    "<option value='-1'>- Select -</option>"
                    "<option value='001' townId='10126'>City Corp Zone A</option>"
                    "<option value='002' townId='10125'>City Corp Zone B</option>"
                    "</select>"
                )
            if "actionVal=checkTalukAndRevDistBasedTown" in url:
                return FakeResp(
                    "<?xml version='1.0'?><select id='cmb_revenue_dist'><option value='15' selected>Trichy</option></select>"
                    "<#><select id='cmb_taluk' mappingloadedcase='2'><option value='1126' selected>Trichy West</option></select>"
                )
            if "actionVal=getRevWardDetails" in url and "townId=10126" in url:
                return FakeResp(
                    "<?xml version='1.0'?><select id='cmb_ward_no_revenue'>"
                    "<option value='005'>A.A WARD EXAMPLE</option>"
                    "</select>##{\"districtCode\":\"15\",\"talukCode\":\"01\",\"townId\":\"10126\"}##"
                )
            if "actionVal=getRevWardDetails" in url and "townId=10125" in url:
                return FakeResp(
                    "<?xml version='1.0'?><select id='cmb_ward_no_revenue'>"
                    "<option value='017'>AG K. ABISHEKAPURAM (P)</option>"
                    "</select>##{\"districtCode\":\"15\",\"talukCode\":\"01\",\"townId\":\"10125\"}##"
                )
            if "actionVal=getRevBlockDetails" in url and "wardCode=017" in url:
                return FakeResp(
                    "<?xml version='1.0'?><select id='cmb_block_revenue'>"
                    "<option value='-1'>- Select -</option>"
                    "<option value='0014'>0014</option>"
                    "</select>"
                )
            if "actionVal=getVillageDetails" in url:
                return FakeResp("")
            if "actionVal=searchWardBlockDetails" in url:
                return FakeResp(
                    '<input type="hidden" name="appTransId" value="677068875">'
                    '<input type="hidden" name="countNoRecords" value="0">'
                    '<input type="hidden" name="isNilEC" value="1">'
                    '<table id="multiAddSurveyReadOnly"><tbody><tr><td>K-Abishekapuram</td><td>13</td></tr></tbody></table>'
                    '<input type="hidden" name="jsonString" value=\'{"searchedECSurveyDtlBeanArr":[{"surveyNo":13}],"townNoList":["10125"],"wardNoList":["017"],"blockNoList":["0014"],"isWardBlock":true,"isNilEC":1}\'>'
                    'Nil Encumbrance - No records found'
                )
            raise AssertionError(f"Unexpected POST url: {url}")

    sess = FakeSession()
    res = ECPortalClient.execute_ec_search(
        session=sess,
        auth_token="tok",
        csrf_token="csrf123",
        captcha_code="ABCDE",
        sro_info={"sro_id": "20445:1", "sro_name": "Trichy Joint 1", "district_id": "20034", "zone_id": "6"},
        survey_items=[{"village_id": "700545855", "survey_no": "13", "subdivision_no": ""}],
        start_date="01-Jan-1975",
        end_date="04-Dec-2026",
        output_pdf_path=str(tmp_path / "wb.pdf"),
        is_ward_block=True,
        ward_no="AG",
        block_no="14",  # unpadded input must still resolve to portal's '0014'
        count_only=True,
        log_callback=lambda *_: None,
    )
    assert res["success"] is True
    assert res["nil"] is True

    search_urls = [u for u, _ in captured_posts if "actionVal=searchWardBlockDetails" in u]
    assert len(search_urls) == 1
    su = search_urls[0]
    assert "multi_cmb_Town=10125" in su
    assert "multi_ward=017" in su
    assert "multi_block=0014" in su
    assert "multi_cmb_Village=700545855" in su
    assert "multi_SurveyNo=13" in su
    assert "selectedTownId=10125" in su
    assert "multi_ward=AG" not in su
    assert "multi_cmb_Town=700545855" not in su


def test_ward_block_search_fails_loud_when_ward_absent_from_portal_dropdowns(tmp_path):
    """If the requested Ward cannot be resolved from TNREGINET dropdowns, execute_ec_search
    must return ward_block_unresolved=True and nil=False (never submit bogus text and treat as Nil)."""
    from engines.engine_b.ec_portal_client import ECPortalClient

    class FakeResp:
        def __init__(self, text):
            self.text = text
            self.status_code = 200

    class FakeSession:
        def post(self, url, data=None, headers=None, verify=False, timeout=20):
            if "actionVal=openBlockWardWiseSearch" in url:
                return FakeResp('<input type="hidden" name="isWardBlockWise" value="true">')
            if "actionVal=loadMappedRevenueVillageThorughGuidelineVillage" in url:
                return FakeResp("<#>false")
            if "actionVal=getTownDetails" in url:
                return FakeResp("<select><option value='-1'>- Select -</option></select>")
            raise AssertionError(f"Should not post search when town/ward unresolved: {url}")

    res = ECPortalClient.execute_ec_search(
        session=FakeSession(),
        auth_token="tok",
        csrf_token="csrf123",
        captcha_code="ABCDE",
        sro_info={"sro_id": "20445:1", "sro_name": "Trichy Joint 1", "district_id": "20034", "zone_id": "6"},
        survey_items=[{"village_id": "700545855", "survey_no": "13", "subdivision_no": ""}],
        start_date="01-Jan-1975",
        end_date="04-Dec-2026",
        output_pdf_path=str(tmp_path / "wb.pdf"),
        is_ward_block=True,
        ward_no="ZZ",
        block_no="0099",
        count_only=True,
        log_callback=lambda *_: None,
    )
    assert res["success"] is False
    assert res["nil"] is False
    assert res["ward_block_unresolved"] is True
    assert "NO_TOWNS_FOR_VILLAGE" in res["error"]

