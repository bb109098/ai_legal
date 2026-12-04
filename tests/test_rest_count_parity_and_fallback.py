"""Regression tests for REST bilingual header parsing, remarks survey/boundary hygiene,
website-to-REST village ID parity, and preventing captcha-spam fallback loops.
"""

from __future__ import annotations

import io
import json
import os
from datetime import date
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import patch

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

import engines.engine_b.ec_engine_orchestrator as orch_mod
from engines.engine_b.ec_engine_orchestrator import ECEngineOrchestrator
from engines.engine_b.ec_rest_footer import (
    parse_data_availability_from_text,
    parse_search_period_from_text,
)
from engines.engine_b.ec_rest_http import ClassifiedRestResponse, KIND_DOC_LIST, KIND_PDF
from engines.engine_b.ec_rest_runner import STATUS_FAILED, STATUS_OK, run_rest_union_queries
from engines.engine_b.ec_website_counter import WebsiteCountSource
from engines.remarks_intelligence import RemarksIntelligence


def _make_pdf_bytes(lines: List[str]) -> bytes:
    buf = io.BytesIO()
    pdf = canvas.Canvas(buf, pagesize=A4)
    y = 780
    for line in lines:
        pdf.drawString(40, y, line)
        y -= 18
    pdf.showPage()
    pdf.save()
    return buf.getvalue()


class _FakeRestClient:
    def __init__(self, villages: List[Dict[str, Any]], pdf_fn):
        self._villages = villages
        self._pdf_fn = pdf_fn
        self.calls: List[Dict[str, Any]] = []

    def load_village(self, body: Any) -> ClassifiedRestResponse:
        return ClassifiedRestResponse(kind=KIND_DOC_LIST, status_code=200, doc_list=list(self._villages))

    def survey_wise(self, body: Dict[str, Any]) -> ClassifiedRestResponse:
        self.calls.append(dict(body))
        return self._pdf_fn(body)


class _DummyLedger:
    def can_afford(self, n: int = 1) -> bool:
        return True

    def record(self, kind: str, n: int = 1) -> None:
        return None

    def remaining(self) -> int:
        return 100

    def breaker_blocks(self) -> bool:
        return False


def test_bilingual_search_period_beats_data_availability_period() -> None:
    text = (
        "Certificate of Encumbrance on Property\n"
        "Data Availability Period for Village: Piratiyur Sub Registrar Office: Trichy Joint 1 "
        "From 12-Dec-2013 To 03-Nov-2026\n"
        "Search Period /ேதடுதல் காலம்: 12-Dec-2013 - 04-Dec-2026\n"
        "Number of Entries / பதிவுகளின் எண்ணிக்கை: 12\n"
    )
    assert parse_search_period_from_text(text) == ("12-Dec-2013", "04-Dec-2026")
    assert parse_data_availability_from_text(text) == ("12-Dec-2013", "03-Nov-2026")


def test_blank_search_period_does_not_misread_data_availability() -> None:
    text = (
        "Data Availability Period for Village: K-Abishekapuram Sub Registrar Office: Trichy Joint 1 "
        "From 01-Jan-1975 To 03-Nov-2026\n"
        "Search Period /ேதடுதல் காலம்: - - -\n"
        "Number of Entries / பதிவுகளின் எண்ணிக்கை: 13\n"
    )
    assert parse_search_period_from_text(text) is None
    assert parse_data_availability_from_text(text) == ("01-Jan-1975", "03-Nov-2026")


def test_rest_runner_accepts_bilingual_pdf_when_data_availability_ends_earlier(tmp_path: Path) -> None:
    pdf = _make_pdf_bytes([
        "Certificate of Encumbrance on Property",
        "Data Availability Period for Village: Piratiyur Sub Registrar Office: Trichy Joint 1 From 12-Dec-2013 To 03-Nov-2026",
        "Search Period / Search: 12-Dec-2013 - 04-Dec-2026",
        "Number of Entries: 12",
    ])
    client = _FakeRestClient(
        villages=[{"optionValue": "700545999", "optionText": "Piratiyur"}],
        pdf_fn=lambda body: ClassifiedRestResponse(kind=KIND_PDF, status_code=200, pdf_bytes=pdf),
    )
    union = {
        "query_id": "UQ_01_Trichy_Joint_1",
        "sro_name": "Trichy Joint 1",
        "sro_id": "20445:1",
        "deed_villages": ["Piratiyur"],
        "surveys": [("274", "1A3A"), ("274", "1A3B1")],
        "date_start": "12-Dec-2013",
        "date_end": "04-Dec-2026",
    }
    captured_unions: List[Dict[str, Any]] = []

    def fake_count_source(u: Dict[str, Any]):
        captured_unions.append(dict(u))
        from engines.engine_b.ec_rest_split import CountResult
        return lambda s, e: CountResult.of(12)

    summary = run_rest_union_queries(
        [union],
        downloads_dir=str(tmp_path / "dl"),
        client=client,
        village_ids={},
        today=date(2026, 12, 5),
        count_source=fake_count_source,
    )
    assert summary["status"] == STATUS_OK
    assert len(summary["pdf_paths"]) == 1
    assert os.path.exists(summary["pdf_paths"][0])
    win = summary["queries"][0]["windows"][0]
    assert win["verification"] == "header period matches"
    assert win["data_availability"] == {"start": "12-Dec-2013", "end": "03-Nov-2026"}
    assert captured_unions[0]["official_villages"] == [("700545999", "Piratiyur")]


def test_rest_runner_saves_rejected_pdf_on_real_window_mismatch(tmp_path: Path) -> None:
    pdf = _make_pdf_bytes([
        "Certificate of Encumbrance on Property",
        "Search Period / Search: 01-Jan-1975 - 04-Dec-2026",
        "Number of Entries: 12",
    ])
    client = _FakeRestClient(
        villages=[{"optionValue": "700545999", "optionText": "Piratiyur"}],
        pdf_fn=lambda body: ClassifiedRestResponse(kind=KIND_PDF, status_code=200, pdf_bytes=pdf),
    )
    union = {
        "query_id": "UQ_01_Trichy_Joint_1",
        "sro_name": "Trichy Joint 1",
        "sro_id": "20445:1",
        "deed_villages": ["Piratiyur"],
        "surveys": [("274", "1A3A")],
        "date_start": "12-Dec-2013",
        "date_end": "04-Dec-2026",
    }
    dl_dir = tmp_path / "dl"
    summary = run_rest_union_queries(
        [union],
        downloads_dir=str(dl_dir),
        client=client,
        village_ids={},
        today=date(2026, 12, 5),
    )
    assert summary["status"] == STATUS_FAILED
    assert summary["reason"] == "WINDOW_MISMATCH"
    rej_files = list((dl_dir / "rejected_rest").glob("rejected_*WINDOW_MISMATCH*.pdf"))
    assert len(rej_files) == 1
    assert rej_files[0].read_bytes() == pdf


def test_remarks_intelligence_no_phantom_survey_and_no_neighbor_plot() -> None:
    remarks = (
        "Schedule 1 Details: Village & Street: Piratiyur(East), Survey No.: 274/1A3A, 274/1A3B1, "
        "Extent: 2100 Sq.ft. "
        "Boundary Details: தெற்கில் பிளாட் நம்பர் 18,, கிழக்கில் பிளாட் நம்பர் 20,, "
        "வடக்கில் 23 அடி அகல ரோடு,, மேற்கில் பிளாட் நம்பர் 17 "
        "Schedule Remarks/சொத்து விவரம் தொடர்பான குறிப்புரை: பிளாட் நம்பர் 19 அமைந்துள்ள வீட்டுமனை"
    )
    parsed = RemarksIntelligence.extract_from_text(remarks)
    surveys = {(s["survey"], s["subdivision"]) for s in parsed["surveys"]}
    assert ("274", "1A3A") in surveys
    assert ("274", "1A3B1") in surveys
    assert ("274", "1") not in surveys
    assert parsed["identity"].get("plot") == "19"


def test_website_counter_locks_to_official_rest_village_ids() -> None:
    class _FakePortal:
        def __init__(self) -> None:
            self.dual_called = False
            self.seen_items: List[List[Dict[str, str]]] = []

        def take_primed_session(self):
            return {"session": object(), "ss": {"auth_token": "a", "csrf_token": "c", "captcha_code": "12345"}}

        def match_villages_with_dual_registry(self, **kwargs):
            self.dual_called = True
            return {"matched_villages": [("111", "Piratiyur"), ("222", "PIRATIYURWEST)")]}

        def execute_ec_search(self, **kwargs):
            self.seen_items.append(list(kwargs.get("survey_items") or []))
            return {"success": True, "portal_record_count": 42, "count_field_present": True, "nil": False}

    portal = _FakePortal()
    counter = WebsiteCountSource(
        portal=portal,
        ledger=_DummyLedger(),
        resolve_sro=lambda name: ({"sro_id": "20445:1", "sro_name": "Trichy Joint 1"}, 1.0, [], None),
    )
    probe = counter.for_union({
        "sro_name": "Trichy Joint 1",
        "deed_villages": ["Piratiyur"],
        "official_villages": [("700545999", "Piratiyur")],
        "surveys": [("274", "1A3A"), ("274", "1A3B1")],
    })
    res = probe("01-Jan-1975", "04-Dec-2026")
    assert portal.dual_called is False
    assert res.count == 42
    assert portal.seen_items == [[
        {"village_id": "700545999", "survey_no": "274", "subdivision_no": "1A3A"},
        {"village_id": "700545999", "survey_no": "274", "subdivision_no": "1A3B1"},
    ]]


_SAMPLE_PLAN = {
    "harvested_envelope": {"primary_surveys": ["274/1A3A", "274/1A3B1"]},
    "total_search_jobs": 3,
    "search_jobs": [
        {
            "job_id": "JOB_01_MASTER",
            "track": "MASTER_SRO_BATCH",
            "sro_name": "Trichy Joint 1",
            "deed_villages": ["Piratiyur"],
            "surveys": [["274", "1A3A"], ["274", "1A3B1"]],
            "search_mode": "SURVEY_WISE",
            "date_start": "01-Jan-1975",
            "date_end": "04-Dec-2026",
        },
        {
            "job_id": "JOB_02_PRIMARY_SF_274_1A3A",
            "track": "PRIMARY_SURVEY",
            "sro_name": "Trichy Joint 1",
            "village_name": "Piratiyur",
            "search_mode": "SURVEY_WISE",
            "survey_no": "274",
            "subdivision_no": "1A3A",
            "date_start": "01-Jan-1975",
            "date_end": "04-Dec-2026",
        },
        {
            "job_id": "JOB_03_PRIMARY_SF_274_1A3B1",
            "track": "PRIMARY_SURVEY",
            "sro_name": "Trichy Joint 1",
            "village_name": "Piratiyur",
            "search_mode": "SURVEY_WISE",
            "survey_no": "274",
            "subdivision_no": "1A3B1",
            "date_start": "01-Jan-1975",
            "date_end": "04-Dec-2026",
        },
    ],
    "union_queries": [
        {
            "query_id": "UQ_01_Trichy_Joint_1",
            "sro_name": "Trichy Joint 1",
            "sro_id": "20445:1",
            "deed_villages": ["Piratiyur"],
            "surveys": [["274", "1A3A"], ["274", "1A3B1"]],
            "date_start": "01-Jan-1975",
            "date_end": "04-Dec-2026",
        }
    ],
}


def test_orchestrator_rest_failed_does_not_fall_through_to_legacy_stage_2b(tmp_path: Path, monkeypatch) -> None:
    run_dir = tmp_path / "run_rest_fail"
    run_dir.mkdir(parents=True, exist_ok=True)
    bad_pdf = _make_pdf_bytes([
        "Certificate of Encumbrance on Property",
        "Search Period / Search: 01-Jan-1980 - 01-Jan-1990",
        "Number of Entries: 5",
    ])
    fake_rest = _FakeRestClient(
        villages=[{"optionValue": "700545999", "optionText": "Piratiyur"}],
        pdf_fn=lambda body: ClassifiedRestResponse(kind=KIND_PDF, status_code=200, pdf_bytes=bad_pdf),
    )
    monkeypatch.setenv("AI_LEGAL_LEDGER_PATH", str(tmp_path / "ledger.json"))
    monkeypatch.setattr(orch_mod.ECMatrixPlanner, "plan_from_engine_a_run", classmethod(lambda cls, *a, **k: json.loads(json.dumps(_SAMPLE_PLAN))))
    monkeypatch.setattr(orch_mod.ECPortalClient, "health_get", classmethod(lambda cls, *a, **k: {"ok": True, "status_code": 200, "skipped": True}))

    with patch("engines.engine_b.ec_engine_orchestrator.ECPortalClient.execute_ec_search") as mock_site:
        result = ECEngineOrchestrator.run_for_engine_a_output(
            str(run_dir),
            simulate_live_portal=False,
            rest_client=fake_rest,
            ec_route="rest",
            log_callback=lambda m: None,
        )

    assert mock_site.call_count == 0
    blockers = result.get("audit_blockers") or []
    assert any(b.get("type") == "REST_EC_FAILED" and b.get("reason") == "WINDOW_MISMATCH" for b in blockers)


def test_legacy_stage_2b_caps_consecutive_ack_count_mismatch(tmp_path: Path, monkeypatch) -> None:
    run_dir = tmp_path / "run_legacy_cap"
    run_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("AI_LEGAL_LEDGER_PATH", str(tmp_path / "ledger.json"))
    monkeypatch.setattr(orch_mod.ECMatrixPlanner, "plan_from_engine_a_run", classmethod(lambda cls, *a, **k: json.loads(json.dumps(_SAMPLE_PLAN))))
    monkeypatch.setattr(orch_mod.ECPortalClient, "health_get", classmethod(lambda cls, *a, **k: {"ok": True, "status_code": 200, "skipped": True}))
    monkeypatch.setattr(
        orch_mod.ECPortalClient,
        "resolve_sro_hierarchy",
        classmethod(lambda cls, n, return_details=False: ({"sro_id": "20445:1", "sro_name": "Trichy Joint 1"}, 1.0, []) if return_details else {"sro_id": "20445:1", "sro_name": "Trichy Joint 1"}),
    )

    with (
        patch("engines.engine_b.ec_engine_orchestrator.ECPortalClient.create_session", return_value=object()),
        patch(
            "engines.engine_b.ec_engine_orchestrator.ECPortalClient.init_ec_session",
            return_value={"auth_token": "a", "csrf_token": "c", "captcha_code": "12345", "base_form_fields": {}},
        ),
        patch(
            "engines.engine_b.ec_engine_orchestrator.ECPortalClient.match_villages_with_dual_registry",
            return_value={"matched_villages": [("700545999", "Piratiyur")], "unresolved_villages": []},
        ),
        patch(
            "engines.engine_b.ec_engine_orchestrator.ECPortalClient.execute_ec_search",
            return_value={"success": False, "pdf_status": "ACK_COUNT_MISMATCH", "error": "portal returned 283"},
        ) as mock_exec,
    ):
        result = ECEngineOrchestrator.run_for_engine_a_output(
            str(run_dir),
            simulate_live_portal=False,
            ec_count_first=False,
            ec_route="website",
            log_callback=lambda m: None,
        )

    assert mock_exec.call_count <= 2
    blockers = result.get("audit_blockers") or []
    assert any(b.get("type") == "WEBSITE_PRINT_SCOPE_BLOCKED" for b in blockers)
