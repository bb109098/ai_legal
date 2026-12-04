"""Offline: our printEC payload must match the browser form + result-state fields."""
from pathlib import Path

from ec_constants import EC_OVERFLOW_THRESHOLD, PRINT_TEMPLATE_ID
from ec_print_payload import (
    app_trans_id_is_usable,
    build_print_payload,
    build_print_url,
    harvest_result_state,
    print_ajax_headers,
)

FIXTURE = Path(__file__).parent / "fixtures" / "ec_search_result_count98_fields.html"


def test_overflow_threshold_is_190():
    assert EC_OVERFLOW_THRESHOLD == 190


def test_harvest_app_trans_id_and_count_from_result_html():
    html = FIXTURE.read_text(encoding="utf-8")
    state = harvest_result_state(html)
    assert state["appTransId"] == "651894481"
    assert state["countNoRecords"] == "98"
    assert state["loggedInGuest"] == "true"
    assert app_trans_id_is_usable(state["appTransId"])
    assert not app_trans_id_is_usable("0")
    assert not app_trans_id_is_usable("")


def test_print_payload_overlays_app_trans_id_and_keeps_search_dates():
    html = FIXTURE.read_text(encoding="utf-8")
    search = [
        ("requestType", "ApplicationRH"),
        ("actionVal", "searchDocYearWise"),
        ("screenId", "8400001"),
        ("appTransId", "0"),
        ("countNoRecords", "0"),
        ("txt_PeriodStartDt", "01-Jan-1975"),
        ("txt_PeriodEndDt", "15-Dec-2000"),
        ("txt_SurveyNo", "173"),
        ("cmb_SroName", "20445:1"),
        ("_csrf", "TEST_TOKEN"),
    ]
    payload, meta = build_print_payload(search, html)
    got = dict(payload)
    assert got["appTransId"] == "651894481"
    assert got["countNoRecords"] == "98"
    assert got["txt_PeriodStartDt"] == "01-Jan-1975"
    assert got["txt_PeriodEndDt"] == "15-Dec-2000"
    assert got["txt_SurveyNo"] == "173"
    assert got["cmb_SroName"] == "20445:1"
    assert got["actionVal"] == "directPrintDwnLoad"
    assert got["screenId"] == "700786"
    assert got["tmpltMstID"] == PRINT_TEMPLATE_ID == "8400004"
    assert "openEncumbranceCertSearch" in got["backUrl"]
    assert "SearchDocYearWise" in got["backUrl"]
    assert meta["missing_app_trans_id"] is False
    assert "appTransId" in meta["overlaid_fields"]
    assert meta["txt_PeriodStartDt"] == "01-Jan-1975"
    assert meta["txt_PeriodEndDt"] == "15-Dec-2000"


def test_print_url_and_headers_match_printEC():
    url = build_print_url("https://tnreginet.gov.in/portal/webHP", "TOKEN")
    assert "actionVal=directPrintDwnLoad" in url
    assert "screenId=700786" in url
    assert url.startswith("https://tnreginet.gov.in/portal/webHP?")
    # fields stay in the body; only action + csrf belong on the query string
    assert "appTransId" not in url
    headers = print_ajax_headers(
        "https://tnreginet.gov.in/portal/webHP?requestType=ApplicationRH&actionVal=openEncumbranceCertSearch&screenId=8400001&scenarioId=2&menuCode=8400010&auditUSFlag=true&UserLocaleID=en"
    )
    assert headers["X-Requested-With"] == "XMLHttpRequest"
    assert headers["Origin"] == "https://tnreginet.gov.in"
    assert "openEncumbranceCertSearch" in headers["Referer"]
    assert "application/x-www-form-urlencoded" in headers["Content-Type"]
