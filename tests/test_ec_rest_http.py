"""REST response classification and header redaction (no network)."""

from __future__ import annotations

import base64
import json
from pathlib import Path

from engines.engine_b.ec_rest_http import (
    ENDPOINT_DOC_SEARCH,
    ENDPOINT_GET_DOCUMENT,
    KIND_DAILY_LIMIT,
    KIND_DOC_LIST,
    KIND_EMPTY_200,
    KIND_ERROR,
    KIND_NIL,
    KIND_OVERFLOW,
    KIND_PDF,
    KIND_UNREACHABLE,
    RestEcClient,
    classify_response,
    redact_headers,
    rest_headers,
)

FIXTURE_PDF = Path(__file__).resolve().parent / "fixtures" / "ec_rest" / "footer_count_42.pdf"
OFFICIAL_CTYPE = "application/json;char=utf-8; charset=UTF-8"


def test_empty_200_is_overflow_without_count():
    got = classify_response(200, OFFICIAL_CTYPE, b"")
    assert got.kind == KIND_EMPTY_200
    assert got.pdf_bytes is None


def test_base64_json_is_pdf():
    raw = FIXTURE_PDF.read_bytes()
    body = json.dumps({"base64String": base64.b64encode(raw).decode("ascii")}).encode()
    got = classify_response(200, OFFICIAL_CTYPE, body)
    assert got.kind == KIND_PDF
    assert got.pdf_bytes.startswith(b"%PDF")
    assert got.pdf_bytes == raw


def test_raw_pdf_bytes():
    raw = FIXTURE_PDF.read_bytes()
    got = classify_response(200, "application/pdf", raw)
    assert got.kind == KIND_PDF
    assert got.pdf_bytes == raw


def test_codes():
    assert classify_response(200, OFFICIAL_CTYPE, json.dumps({"errorcode": 1015}).encode()).kind == KIND_DAILY_LIMIT
    assert classify_response(200, OFFICIAL_CTYPE, json.dumps({"serviceStatus": 1000002}).encode()).kind == KIND_OVERFLOW
    assert classify_response(200, OFFICIAL_CTYPE, json.dumps({"errorcode": 1000001}).encode()).kind == KIND_NIL
    assert classify_response(200, OFFICIAL_CTYPE, json.dumps({"errorcode": 1002}).encode()).kind == KIND_NIL
    assert classify_response(None, "", b"").kind == KIND_UNREACHABLE
    assert classify_response(503, "text/plain", b"unavailable").kind == KIND_UNREACHABLE


def test_device_uuid_is_redacted_from_headers():
    headers = rest_headers("11111111-2222-4333-8444-555555555555")
    assert headers["deviceUUID"].startswith("11111111")
    safe = redact_headers(headers)
    assert safe["deviceUUID"] == "[redacted]"
    assert "11111111" not in json.dumps(safe)


def test_doc_search_list_response_is_classified_as_doc_list():
    payload = [
        {
            "docIndexId": "101",
            "RegDocNo": "1579/2021",
            "regSroId": "20445",
            "regVillageName": "Ward -AG (K.Abishekapuram)",
            "surveyNos": "173/2H",
        }
    ]
    got = classify_response(200, OFFICIAL_CTYPE, json.dumps(payload).encode("utf-8"))
    assert got.kind == KIND_DOC_LIST
    assert got.doc_list == tuple(payload)

    empty = classify_response(200, OFFICIAL_CTYPE, b"[]")
    assert empty.kind == KIND_DOC_LIST
    assert empty.doc_list == ()

    bad = classify_response(200, OFFICIAL_CTYPE, json.dumps(["not-a-dict"]).encode("utf-8"))
    assert bad.kind == KIND_ERROR


def test_client_get_document_and_get_doc_search_use_expected_endpoints():
    raw = FIXTURE_PDF.read_bytes()
    seen = []

    def fake_transport(url, body, headers):
        seen.append((url, body, headers))
        if url.endswith(ENDPOINT_GET_DOCUMENT):
            payload = {"base64String": base64.b64encode(raw).decode("ascii")}
            return 200, {"Content-Type": OFFICIAL_CTYPE}, json.dumps(payload).encode("utf-8")
        if url.endswith(ENDPOINT_DOC_SEARCH):
            payload = [{"RegDocNo": "1579/2021", "regSroId": "20445"}]
            return 200, {"Content-Type": OFFICIAL_CTYPE}, json.dumps(payload).encode("utf-8")
        raise AssertionError(f"unexpected endpoint: {url}")

    client = RestEcClient(
        device_uuid="11111111-2222-4333-8444-555555555555",
        transport=fake_transport,
    )
    req_body = {
        "sroId": "20445",
        "docNO": "1579",
        "regYear": "2021",
        "docTypeId": "1",
        "langId": 1,
        "isPrDocWise": False,
    }

    doc_resp = client.get_document(req_body)
    assert doc_resp.kind == KIND_PDF
    assert doc_resp.pdf_bytes == raw

    list_resp = client.get_doc_search(req_body)
    assert list_resp.kind == KIND_DOC_LIST
    assert len(list_resp.doc_list) == 1
    assert list_resp.doc_list[0]["RegDocNo"] == "1579/2021"

    assert len(seen) == 2
    assert seen[0][0].endswith("/portal/rest/" + ENDPOINT_GET_DOCUMENT)
    assert seen[1][0].endswith("/portal/rest/" + ENDPOINT_DOC_SEARCH)
    assert seen[0][2]["deviceUUID"] == "11111111-2222-4333-8444-555555555555"
