"""REST response classification and header redaction (no network)."""

from __future__ import annotations

import base64
import json
from pathlib import Path

from engines.engine_b.ec_rest_http import (
    KIND_DAILY_LIMIT,
    KIND_EMPTY_200,
    KIND_NIL,
    KIND_OVERFLOW,
    KIND_PDF,
    KIND_UNREACHABLE,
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
