"""Offline unit tests for Engine A REST document-wise route (REST default, website fallback).

Zero live portal calls. Uses injected fake transports and synthetic PDF bytes.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

from engines.engine_a.engine_a_core import EngineACore
from engines.engine_b.ec_constants import (
    DOC_ROUTE_DEFAULT,
    DOC_ROUTE_REST,
    DOC_ROUTE_WEBSITE,
    EC_ROUTE_DEFAULT,
    EC_ROUTE_REST,
    normalize_doc_route,
    normalize_ec_route,
)
from engines.engine_b.ec_rest_http import (
    ENDPOINT_GET_DOCUMENT,
    RequestsTransport,
    RestEcClient,
)

FIXTURE_PDF = Path(__file__).resolve().parent / "fixtures" / "ec_rest" / "footer_count_42.pdf"
OFFICIAL_CTYPE = "application/json;char=utf-8; charset=UTF-8"
FAKE_UUID = "11111111-2222-4333-8444-555555555555"


@pytest.fixture(autouse=True)
def _reset_daily_limit_and_block_live_network(monkeypatch):
    prev = EngineACore.DAILY_LIMIT_HIT
    EngineACore.DAILY_LIMIT_HIT = False

    def _forbid_web(cls):
        raise AssertionError("live website portal call is forbidden in unit tests")

    def _forbid_rest(self, *args, **kwargs):
        raise AssertionError("live REST portal call is forbidden in unit tests")

    monkeypatch.setattr(EngineACore, "create_session", classmethod(_forbid_web))
    monkeypatch.setattr(RequestsTransport, "__call__", _forbid_rest)
    try:
        yield
    finally:
        EngineACore.DAILY_LIMIT_HIT = prev


def _fake_extracted_1579():
    return {
        "success": True,
        "document_metadata": {
            "sro_name": "Trichy Joint 1",
            "district": "Trichy",
        },
        "entries": [
            {
                "entry_index": 1,
                "pr_lineage": {
                    "pr_raw": "2776/1983",
                    "pr_documents": [{"doc_no": "2776", "year": "1983", "formatted": "2776/1983"}],
                },
                "schedules": [
                    {
                        "village": "Ward -AG (K.Abishekapuram)",
                        "survey_number": {"raw": "173/2H"},
                        "property_type": "Plot With Building",
                        "plot_no": "26",
                    }
                ],
            }
        ],
    }


def test_normalize_doc_route_defaults_to_rest_and_honors_flags(monkeypatch):
    monkeypatch.delenv("AI_LEGAL_DOC_ROUTE", raising=False)
    monkeypatch.delenv("AI_LEGAL_REST_DOCWISE", raising=False)
    assert normalize_doc_route(None) == DOC_ROUTE_REST
    assert normalize_doc_route("auto") == DOC_ROUTE_REST
    assert normalize_doc_route("rest") == DOC_ROUTE_REST
    assert normalize_doc_route("website") == DOC_ROUTE_WEBSITE
    assert normalize_doc_route("garbage") == DOC_ROUTE_REST

    monkeypatch.setenv("AI_LEGAL_DOC_ROUTE", "website")
    assert normalize_doc_route(None) == DOC_ROUTE_WEBSITE
    assert normalize_doc_route("rest") == DOC_ROUTE_REST
    monkeypatch.setenv("AI_LEGAL_DOC_ROUTE", "rest")
    assert normalize_doc_route(None) == DOC_ROUTE_REST


def test_rest_docwise_happy_path_saves_pdf_and_builds_portal_summary(tmp_path):
    raw_pdf = FIXTURE_PDF.read_bytes()
    calls = []

    def fake_transport(url, body, headers):
        calls.append((url, body, headers))
        payload = {"base64String": base64.b64encode(raw_pdf).decode("ascii")}
        return 200, {"Content-Type": OFFICIAL_CTYPE}, json.dumps(payload).encode("utf-8")

    client = RestEcClient(device_uuid=FAKE_UUID, transport=fake_transport)
    res = EngineACore.fetch_portal_document(
        sro_id="20445:1",
        sro_name="Trichy Joint 1",
        doc_no="1579",
        year="2021",
        book_no="1",
        run_folder=str(tmp_path),
        log_callback=lambda m: None,
        doc_route="rest",
        rest_client=client,
        pdf_extractor=lambda path: _fake_extracted_1579(),
    )

    assert res["success"] is True
    assert res["source"] == "TNREGINET_REST_DOCWISE"
    assert res["total_records_found"] == 1
    assert res["villages"] == ["Ward -AG (K.Abishekapuram)"]
    assert res["survey_numbers"] == ["173/2H"]
    assert len(res["schedules"]) == 1
    assert res["schedules"][0]["plot_no"] == "26"
    assert res["schedules"][0]["survey_numbers_parsed"] == [{"raw": "173/2H", "survey": "173", "subdiv": "2H"}]

    saved = Path(res["official_pdf_saved"])
    assert saved.is_file()
    assert saved.name == "Deed_1579_2021.pdf"
    assert saved.read_bytes() == raw_pdf

    assert len(calls) == 1
    url, body, _ = calls[0]
    assert url.endswith("/portal/rest/" + ENDPOINT_GET_DOCUMENT)
    assert body == {
        "sroId": "20445",
        "docNO": "1579",
        "regYear": "2021",
        "docTypeId": "1",
        "langId": 1,
        "isPrDocWise": False,
    }


def test_rest_docwise_refuses_non_book1_without_calling_portal(monkeypatch, tmp_path):
    calls = []

    def fake_transport(url, body, headers):
        calls.append((url, body))
        raise AssertionError("must not call REST for non-Book-1")

    website_called = []
    monkeypatch.setattr(
        EngineACore,
        "create_session",
        classmethod(lambda cls: website_called.append(1) or (None, "")),
    )

    client = RestEcClient(device_uuid=FAKE_UUID, transport=fake_transport)
    res = EngineACore.fetch_portal_document(
        sro_id="20445:1",
        sro_name="Trichy Joint 1",
        doc_no="100",
        year="2021",
        book_no="4",
        run_folder=str(tmp_path),
        log_callback=lambda m: None,
        doc_route="rest",
        rest_client=client,
    )

    assert res["success"] is False
    assert res["error"] == "REST_BOOK1_ONLY"
    assert calls == []
    assert website_called == []


def test_rest_docwise_nil_does_not_probe_book4_or_fallback_to_website(monkeypatch, tmp_path):
    calls = []

    def fake_transport(url, body, headers):
        calls.append(body)
        return 200, {"Content-Type": OFFICIAL_CTYPE}, json.dumps({"errorcode": 1002}).encode("utf-8")

    website_called = []
    monkeypatch.setattr(
        EngineACore,
        "create_session",
        classmethod(lambda cls: website_called.append(1) or (None, "")),
    )

    client = RestEcClient(device_uuid=FAKE_UUID, transport=fake_transport)
    res = EngineACore.fetch_portal_document(
        sro_id="20445:1",
        sro_name="Trichy Joint 1",
        doc_no="99999",
        year="2021",
        book_no="1",
        run_folder=str(tmp_path),
        log_callback=lambda m: None,
        doc_route="rest",
        rest_client=client,
    )

    assert res["success"] is False
    assert res["error"] == "NO_RECORDS_FOUND"
    assert len(calls) == 1
    assert calls[0]["docTypeId"] == "1"
    assert website_called == []


def test_rest_docwise_1015_sets_daily_limit_and_never_falls_back(monkeypatch, tmp_path):
    calls = []

    def fake_transport(url, body, headers):
        calls.append(body)
        return 200, {"Content-Type": OFFICIAL_CTYPE}, json.dumps({"errorcode": 1015}).encode("utf-8")

    website_called = []
    monkeypatch.setattr(
        EngineACore,
        "create_session",
        classmethod(lambda cls: website_called.append(1) or (None, "")),
    )

    client = RestEcClient(device_uuid=FAKE_UUID, transport=fake_transport)
    res = EngineACore.fetch_portal_document(
        sro_id="20445:1",
        sro_name="Trichy Joint 1",
        doc_no="1579",
        year="2021",
        book_no="1",
        run_folder=str(tmp_path),
        log_callback=lambda m: None,
        doc_route="rest",
        rest_client=client,
    )

    assert res["success"] is False
    assert res["daily_limit"] is True
    assert res["error"] == "PORTAL_DAILY_LIMIT"
    assert EngineACore.DAILY_LIMIT_HIT is True
    assert website_called == []
    assert len(calls) == 1

    # Subsequent call must be blocked immediately with 0 HTTP calls.
    res2 = EngineACore.fetch_portal_document(
        sro_id="20445:1",
        sro_name="Trichy Joint 1",
        doc_no="2776",
        year="1983",
        book_no="1",
        run_folder=str(tmp_path),
        log_callback=lambda m: None,
        doc_route="rest",
        rest_client=client,
    )
    assert res2["error"] == "PORTAL_DAILY_LIMIT"
    assert len(calls) == 1
    assert website_called == []


def test_rest_docwise_unreachable_falls_back_to_website_only_when_enabled(monkeypatch, tmp_path):
    def fake_transport(url, body, headers):
        return 503, {"Content-Type": "text/plain"}, b"Service Unavailable"

    website_called = []
    monkeypatch.setattr(
        EngineACore,
        "create_session",
        classmethod(lambda cls: (website_called.append(1), (None, ""))[1]),
    )

    client = RestEcClient(device_uuid=FAKE_UUID, transport=fake_transport)

    # fallback disabled -> stays on REST error, never touches website
    res_no_fb = EngineACore.fetch_portal_document(
        sro_id="20445:1",
        sro_name="Trichy Joint 1",
        doc_no="1579",
        year="2021",
        run_folder=str(tmp_path),
        log_callback=lambda m: None,
        doc_route="rest",
        rest_client=client,
        fallback_to_website=False,
    )
    assert res_no_fb["success"] is False
    assert res_no_fb["error"] == "REST_UNREACHABLE"
    assert website_called == []

    # fallback enabled -> invokes website create_session
    res_fb = EngineACore.fetch_portal_document(
        sro_id="20445:1",
        sro_name="Trichy Joint 1",
        doc_no="1579",
        year="2021",
        run_folder=str(tmp_path),
        log_callback=lambda m: None,
        doc_route="rest",
        rest_client=client,
        fallback_to_website=True,
    )
    assert res_fb["success"] is False
    assert len(website_called) == 1


def test_rest_docwise_empty_pdf_entries_fails_loud_and_does_not_save_file(tmp_path):
    raw_pdf = FIXTURE_PDF.read_bytes()

    def fake_transport(url, body, headers):
        payload = {"base64String": base64.b64encode(raw_pdf).decode("ascii")}
        return 200, {"Content-Type": OFFICIAL_CTYPE}, json.dumps(payload).encode("utf-8")

    client = RestEcClient(device_uuid=FAKE_UUID, transport=fake_transport)
    res = EngineACore.fetch_portal_document(
        sro_id="20445:1",
        sro_name="Trichy Joint 1",
        doc_no="1579",
        year="2021",
        run_folder=str(tmp_path),
        log_callback=lambda m: None,
        doc_route="rest",
        rest_client=client,
        fallback_to_website=False,
        pdf_extractor=lambda path: {"success": True, "entries": []},
    )

    assert res["success"] is False
    assert res["error"] == "REST_PDF_NO_ENTRIES"
    assert not (tmp_path / "Deed_1579_2021.pdf").exists()


def test_rest_docwise_respects_request_ledger_budget(tmp_path):
    class ExhaustedLedger:
        def record(self, kind, detail=""):
            raise RuntimeError("daily budget exhausted")

    calls = []
    client = RestEcClient(
        device_uuid=FAKE_UUID,
        transport=lambda u, b, h: calls.append(u) or (200, {}, b""),
    )
    res = EngineACore.fetch_portal_document_rest(
        sro_id="20445:1",
        sro_name="Trichy Joint 1",
        doc_no="1579",
        year="2021",
        run_folder=str(tmp_path),
        log_callback=lambda m: None,
        rest_client=client,
        request_ledger=ExhaustedLedger(),
    )
    assert res["success"] is False
    assert res["daily_limit"] is True
    assert res["error"] == "PORTAL_DAILY_LIMIT"
    assert calls == []


def test_engine_a_and_engine_b_core_copies_stay_in_sync():
    root = Path(__file__).resolve().parent.parent
    a = (root / "engines" / "engine_a" / "engine_a_core.py").read_bytes()
    b = (root / "engines" / "engine_b" / "engine_a_core.py").read_bytes()
    assert a == b


def _pdf_transport(sequence):
    raw_pdf = FIXTURE_PDF.read_bytes()
    calls = []

    def fake_transport(url, body, headers):
        calls.append(body)
        status = sequence[min(len(calls) - 1, len(sequence) - 1)]
        if status == 200:
            payload = {"base64String": base64.b64encode(raw_pdf).decode("ascii")}
            return 200, {"Content-Type": OFFICIAL_CTYPE}, json.dumps(payload).encode("utf-8")
        return status, {"Content-Type": "text/html"}, b"<html>error</html>"

    return fake_transport, calls


def test_rest_docwise_retries_once_after_cooling_when_portal_is_unreachable(tmp_path):
    transport, calls = _pdf_transport([500, 200])
    res = EngineACore.fetch_portal_document(
        sro_id="20445:1", sro_name="Trichy Joint 1", doc_no="1579", year="2021",
        run_folder=str(tmp_path), log_callback=lambda m: None, doc_route="rest",
        rest_client=RestEcClient(device_uuid=FAKE_UUID, transport=transport), fallback_to_website=False,
        pdf_extractor=lambda path: _fake_extracted_1579(),
    )
    assert res["success"] is True and len(calls) == 2


def test_rest_docwise_retry_is_counted_on_the_daily_ledger_and_stops_at_the_limit(tmp_path):
    transport, calls = _pdf_transport([500, 200])

    class Ledger:
        def __init__(self):
            self.n = 0

        def record(self, kind, label):
            self.n += 1
            if self.n > 1:
                raise RuntimeError("budget exhausted")

    res = EngineACore.fetch_portal_document(
        sro_id="20445:1", sro_name="Trichy Joint 1", doc_no="1579", year="2021",
        run_folder=str(tmp_path), log_callback=lambda m: None, doc_route="rest",
        rest_client=RestEcClient(device_uuid=FAKE_UUID, transport=transport), request_ledger=Ledger(),
    )
    assert res["error"] == "PORTAL_DAILY_LIMIT" and len(calls) == 1
    EngineACore.DAILY_LIMIT_HIT = False


def test_rest_docwise_retry_can_be_switched_off(monkeypatch, tmp_path):
    monkeypatch.setenv("AI_LEGAL_DOC_REST_RETRIES", "0")
    transport, calls = _pdf_transport([500, 200])
    res = EngineACore.fetch_portal_document(
        sro_id="20445:1", sro_name="Trichy Joint 1", doc_no="1579", year="2021",
        run_folder=str(tmp_path), log_callback=lambda m: None, doc_route="rest",
        rest_client=RestEcClient(device_uuid=FAKE_UUID, transport=transport), fallback_to_website=False,
    )
    assert res["error"] == "REST_UNREACHABLE" and len(calls) == 1


def test_rest_docwise_spaces_consecutive_calls_with_a_cooldown(monkeypatch, tmp_path):
    import time as _time

    monkeypatch.setenv("AI_LEGAL_DOC_REST_COOLDOWN_S", "5")
    monkeypatch.setenv("AI_LEGAL_DOC_REST_JITTER_S", "0")
    slept = []
    monkeypatch.setattr(_time, "sleep", lambda s: slept.append(s))
    monkeypatch.setattr(EngineACore, "_LAST_REST_CALL", _time.time())
    transport, calls = _pdf_transport([200])
    res = EngineACore.fetch_portal_document(
        sro_id="20445:1", sro_name="Trichy Joint 1", doc_no="1579", year="2021",
        run_folder=str(tmp_path), log_callback=lambda m: None, doc_route="rest",
        rest_client=RestEcClient(device_uuid=FAKE_UUID, transport=transport),
        pdf_extractor=lambda path: _fake_extracted_1579(),
    )
    assert res["success"] is True
    assert slept and 4.0 < slept[0] <= 5.0


def test_route_defaults_and_docs_stay_in_sync(monkeypatch):
    """Guard against code/doc drift on REST-default + website-fallback policy."""
    monkeypatch.delenv("AI_LEGAL_DOC_ROUTE", raising=False)
    monkeypatch.delenv("AI_LEGAL_REST_DOCWISE", raising=False)
    monkeypatch.delenv("AI_LEGAL_EC_ROUTE", raising=False)

    assert DOC_ROUTE_DEFAULT == DOC_ROUTE_REST == "rest"
    assert EC_ROUTE_DEFAULT == EC_ROUTE_REST == "rest"
    assert normalize_doc_route(None) == DOC_ROUTE_REST
    assert normalize_ec_route(None) == EC_ROUTE_REST

    repo_root = Path(__file__).resolve().parent.parent
    rest_doc = (repo_root / "docs" / "CURSOR_REST_DOCUMENT_DOWNLOAD.md").read_text(encoding="utf-8")
    assert 'DOC_ROUTE_DEFAULT = "rest"' in rest_doc
    assert 'EC_ROUTE_DEFAULT = "rest"' in rest_doc
    assert "website+captcha" in rest_doc.lower()
    for stale_phrase in (
        "Production Engine A/B is not wired",
        "Do not** point Engine A's `fetch_portal_document` at `getDocument`",
        "AI_LEGAL_REST_DOCWISE=1` (default off",
    ):
        assert stale_phrase not in rest_doc

    webapp_doc = (repo_root / "docs" / "WEB_APP.md").read_text(encoding="utf-8")
    assert 'DOC_ROUTE_DEFAULT = "rest"' in webapp_doc
    assert 'EC_ROUTE_DEFAULT = "rest"' in webapp_doc
    assert "website" in webapp_doc.lower() and "fallback" in webapp_doc.lower()

