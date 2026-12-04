"""Guards for unrendered EC search pages, genuine nil pages, and visible-only captcha errors.

A missing or failed search is never a negative (nil) result. A genuine nil is
recorded only when the portal executed the search and reported countNoRecords=0
with evidence (echoed surveys in #multiAddSurveyReadOnly, or a header-only
DocPropertyDesc table).

On 30 Nov 2026 a live search of 173/2H in K-Abishekapuram for 30-Jul-2019 to
20-May-2020 returned count 0, no DocPropertyDesc, and multiAddSurveyReadOnly
listing 173/2H. The user checked the same query manually and found no
registered documents, so that page is a genuine nil — not UNRENDERED_SEARCH.
The 13 Nov HTML count of 98 was a different query (8396 MASTER, surveys
71/2+94/1+95/1, village WARD -AJ / Piratiyur East, same dates). A validation
search of that known-positive window on 30 Nov 2026 returned count 98 and a
results table, confirming the client.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ENGINE_B = Path(__file__).resolve().parents[1] / "engines" / "engine_b"
sys.path.insert(0, str(ENGINE_B))

from ec_portal_client import ECPortalClient  # noqa: E402
from ec_engine_orchestrator import ECEngineOrchestrator  # noqa: E402


# JS source always contains this phrase; it is not a server error by itself.
_JS_CAPTCHA = (
    "<script>if(captche==null || captche==\"\") { "
    "document.getElementById(\"incCaptcha\").innerHTML ='Please Enter Valid Captcha'; "
    "$(\"#incCaptcha\").show(); flag=false; }</script>"
)

BLANK_FORM_HTML = f"""
<html><title>Personal Details</title>
{_JS_CAPTCHA}
<form id="feedBackForm" name="feedBackForm" action="web?" method="post">
  <input type="hidden" name="appTransId" id="appTransId" value="671137197"/>
  <input type="hidden" name="surveyNos" value=""/>
  <input type="hidden" name="sroName" id="sroName" value=""/>
  <input type="hidden" name="txt_PeriodStartDt" id="txt_PeriodStartDt" value=""/>
  <input type="hidden" name="txt_PeriodEndDt" id="txt_PeriodEndDt" value=""/>
  <input type="hidden" name="txt_SurveyNo" id="txt_SurveyNo" value=""/>
  <input type="hidden" name="countNoRecords" id="countNoRecords" value="0"/>
  <input type="hidden" name="isECValid" id="isECValid" value="N"/>
  <input type="hidden" name="txt_Captcha" id="txt_Captcha" value=""/>
  <span id="incCaptcha" class="alertmsg"></span>
</form>
<table id="multiAddSurvey"><tr><th>Village</th><th>Survey No.</th></tr></table>
</html>
"""

RESULTS_HTML = f"""
<html><title>Personal Details</title>
{_JS_CAPTCHA}
<form id="feedBackForm" name="feedBackForm" action="web?" method="post">
  <input type="hidden" name="appTransId" id="appTransId" value="651894481"/>
  <input type="hidden" name="surveyNos" value=""/>
  <input type="hidden" name="sroName" id="sroName" value=""/>
  <input type="hidden" name="txt_PeriodStartDt" id="txt_PeriodStartDt" value=""/>
  <input type="hidden" name="txt_PeriodEndDt" id="txt_PeriodEndDt" value=""/>
  <input type="hidden" name="txt_SurveyNo" id="txt_SurveyNo" value=""/>
  <input type="hidden" name="countNoRecords" id="countNoRecords" value="98"/>
  <input type="hidden" name="isECValid" id="isECValid" value="N"/>
  <span id="incCaptcha" class="alertmsg"></span>
</form>
<span class="pagebanner">No items found.</span>
<span class="pagelinks"><strong>1</strong></span>
<table id="DocPropertyDesc">
  <tr><th>Document No.</th><th>Sub Registrar Office</th></tr>
  <tr><td>1234/2019</td><td>Trichy Joint 1</td></tr>
</table>
<input type="button" name="btn_ApplyEC" value="Apply Online"/>
</html>
"""

EMPTY_TABLE_NIL_HTML = """
<html>
<input type="hidden" name="countNoRecords" id="countNoRecords" value="0"/>
<span class="pagebanner">No items found.</span>
<table id="DocPropertyDesc">
  <tr><th>Document No.</th><th>Sub Registrar Office</th></tr>
</table>
</html>
"""

# Shape of the 30 Nov 2026 live 173/2H K-Abishekapuram nil page (tokens omitted).
GENUINE_NIL_HTML = f"""
<html><title>Personal Details</title>
{_JS_CAPTCHA}
<form id="feedBackForm" name="feedBackForm" action="web?" method="post">
  <input type="hidden" name="appTransId" id="appTransId" value="671137197"/>
  <input type="hidden" name="surveyNos" value=""/>
  <input type="hidden" name="sroName" id="sroName" value=""/>
  <input type="hidden" name="txt_PeriodStartDt" id="txt_PeriodStartDt" value=""/>
  <input type="hidden" name="txt_PeriodEndDt" id="txt_PeriodEndDt" value=""/>
  <input type="hidden" name="txt_SurveyNo" id="txt_SurveyNo" value=""/>
  <input type="hidden" name="countNoRecords" id="countNoRecords" value="0"/>
  <input type="hidden" name="isECValid" id="isECValid" value="N"/>
  <input type="hidden" name="validVillage" id="validVillage" value="1"/>
  <span id="incCaptcha" class="alertmsg"></span>
</form>
<table id="multiAddSurveyReadOnly">
  <tr><th>Survey No.</th><th>Subdivision No.</th></tr>
  <tr><td>173</td><td>2H</td></tr>
</table>
</html>
"""

CAPTCHA_ON_NIL_SHAPED_HTML = """
<html>
<input type="hidden" name="countNoRecords" id="countNoRecords" value="0"/>
<input type="hidden" name="sroName" value=""/>
<span id="incCaptcha" class="alertmsg">Please Enter Valid Captcha</span>
<table id="multiAddSurveyReadOnly">
  <tr><th>Survey No.</th><th>Subdivision No.</th></tr>
  <tr><td>173</td><td>2H</td></tr>
</table>
</html>
"""

MISSING_COUNT_WITH_ECHOED_SURVEYS_HTML = """
<html>
<input type="hidden" name="sroName" value=""/>
<table id="multiAddSurveyReadOnly">
  <tr><th>Survey No.</th><th>Subdivision No.</th></tr>
  <tr><td>173</td><td>2H</td></tr>
</table>
</html>
"""

VISIBLE_CAPTCHA_HTML = f"""
<html>
{_JS_CAPTCHA}
<input type="hidden" name="countNoRecords" id="countNoRecords" value="0"/>
<input type="hidden" name="sroName" value=""/>
<input type="hidden" name="txt_PeriodStartDt" value=""/>
<input type="hidden" name="txt_PeriodEndDt" value=""/>
<input type="hidden" name="txt_SurveyNo" value=""/>
<span id="incCaptcha" class="alertmsg">Please Enter Valid Captcha</span>
</html>
"""

_KW = dict(
    auth_token="t",
    csrf_token="c",
    captcha_code="x",
    sro_info={"sro_id": "20445:1", "sro_name": "Trichy Joint 1", "district_id": "20034", "zone_id": "6"},
    survey_items=[{"village_id": "17908", "survey_no": "173", "subdivision_no": "2H"}],
    start_date="30-Jul-2019",
    end_date="20-May-2020",
    base_form_fields=[("x", "y")],
    log_callback=lambda m: None,
)


class _Resp:
    def __init__(self, text=""):
        self.text = text
        self.content = text.encode()
        self.status_code = 200


class _CaptureSession:
    def __init__(self, html):
        self.html = html
        self.posts = []

    def post(self, url, data=None, **kw):
        self.posts.append({"url": url, "data": data, "headers": kw.get("headers") or {}})
        return _Resp(self.html)

    def get(self, url, **kw):
        return _Resp("<html></html>")


def test_js_captcha_string_is_not_a_visible_error():
    assert ECPortalClient.visible_captcha_error(BLANK_FORM_HTML) is None
    assert ECPortalClient.visible_captcha_error(RESULTS_HTML) is None


def test_visible_incaptcha_is_a_server_error():
    assert ECPortalClient.visible_captcha_error(VISIBLE_CAPTCHA_HTML) == "Please Enter Valid Captcha"


def test_blank_form_is_unrendered_not_results():
    assert ECPortalClient.is_unrendered_search_response(BLANK_FORM_HTML) is True
    assert ECPortalClient.is_unrendered_search_response(RESULTS_HTML) is False
    assert ECPortalClient.is_unrendered_search_response(EMPTY_TABLE_NIL_HTML) is False


def test_execute_blank_form_is_not_nil():
    sess = _CaptureSession(BLANK_FORM_HTML)
    res = ECPortalClient.execute_ec_search(session=sess, **_KW)
    assert res["success"] is False
    assert res["nil"] is False
    assert res["unrendered"] is True
    assert res["pdf_status"] == "UNRENDERED_SEARCH"
    assert res["portal_record_count"] is None
    assert ECEngineOrchestrator.classify_window_result(res)["outcome"] == "FAILED"
    assert ECEngineOrchestrator.classify_window_result(res)["ok"] is False


def test_execute_blank_form_count_only_is_not_nil():
    res = ECPortalClient.execute_ec_search(session=_CaptureSession(BLANK_FORM_HTML), count_only=True, **_KW)
    assert res["nil"] is False and res["pdf_status"] == "UNRENDERED_SEARCH"


def test_execute_visible_captcha_is_session_rejected():
    res = ECPortalClient.execute_ec_search(session=_CaptureSession(VISIBLE_CAPTCHA_HTML), **_KW)
    assert res["session_rejected"] is True
    assert res["nil"] is False
    assert res["pdf_status"] == "SESSION_REJECTED"
    # JS-only captcha string on a blank form is unrendered, not captcha-rejected
    res2 = ECPortalClient.execute_ec_search(session=_CaptureSession(BLANK_FORM_HTML), **_KW)
    assert not res2.get("session_rejected")
    assert res2["pdf_status"] == "UNRENDERED_SEARCH"


def test_execute_results_page_is_not_unrendered():
    # count 98 with a results table must not be treated as a failed or nil search
    # (count_only short-circuits before PDF download)
    res = ECPortalClient.execute_ec_search(session=_CaptureSession(RESULTS_HTML), count_only=True, **_KW)
    assert res["success"] is True
    assert res["nil"] is False
    assert not res.get("unrendered")
    assert res["portal_record_count"] == 98
    assert res["pdf_status"] == "COUNT_ONLY"


def test_empty_results_table_with_count_zero_may_be_nil():
    res = ECPortalClient.execute_ec_search(session=_CaptureSession(EMPTY_TABLE_NIL_HTML), count_only=True, **_KW)
    assert res["success"] is True and res["nil"] is True
    assert not res.get("unrendered")
    assert res["portal_record_count"] == 0
    v = ECEngineOrchestrator.classify_window_result(res)
    assert v["ok"] is True and v["outcome"] == "NIL_VERIFIED"


def test_genuine_nil_is_not_unrendered():
    assert ECPortalClient.is_verified_nil_search_response(GENUINE_NIL_HTML) is True
    assert ECPortalClient.is_unrendered_search_response(GENUINE_NIL_HTML) is False
    assert ECPortalClient.is_verified_nil_search_response(BLANK_FORM_HTML) is False
    assert ECPortalClient.is_verified_nil_search_response(RESULTS_HTML) is False
    ev = ECPortalClient.nil_search_evidence(GENUINE_NIL_HTML)
    assert ev["count_field_present"] is True
    assert ev["portal_record_count"] == 0
    assert ev["surveys_echoed"] == [["173", "2H"]]
    assert ev["has_results_table"] is False


def test_execute_genuine_nil_is_nil_verified():
    res = ECPortalClient.execute_ec_search(session=_CaptureSession(GENUINE_NIL_HTML), **_KW)
    assert res["success"] is True
    assert res["nil"] is True
    assert not res.get("unrendered")
    assert res["pdf_status"] == "NIL"
    assert res["portal_record_count"] == 0
    assert res["count_field_present"] is True
    assert res["nil_evidence"]["surveys_echoed"] == [["173", "2H"]]
    v = ECEngineOrchestrator.classify_window_result(res)
    assert v["ok"] is True and v["outcome"] == "NIL_VERIFIED"


def test_execute_genuine_nil_count_only_is_nil_verified():
    res = ECPortalClient.execute_ec_search(session=_CaptureSession(GENUINE_NIL_HTML), count_only=True, **_KW)
    assert res["success"] is True and res["nil"] is True
    assert not res.get("unrendered")
    assert res["portal_record_count"] == 0
    v = ECEngineOrchestrator.classify_window_result(res)
    assert v["ok"] is True and v["outcome"] == "NIL_VERIFIED"


def test_captcha_on_nil_shaped_page_is_not_nil():
    assert ECPortalClient.is_verified_nil_search_response(CAPTCHA_ON_NIL_SHAPED_HTML) is False
    res = ECPortalClient.execute_ec_search(session=_CaptureSession(CAPTCHA_ON_NIL_SHAPED_HTML), **_KW)
    assert res["nil"] is False
    assert res.get("session_rejected") is True
    assert res["pdf_status"] == "SESSION_REJECTED"
    assert ECEngineOrchestrator.classify_window_result(res)["outcome"] == "FAILED"


def test_missing_count_is_never_nil_even_if_surveys_echoed():
    assert ECPortalClient.is_verified_nil_search_response(MISSING_COUNT_WITH_ECHOED_SURVEYS_HTML) is False
    # No count field and no results table: still a failed / unrendered search, never a nil.
    assert ECPortalClient.is_unrendered_search_response(MISSING_COUNT_WITH_ECHOED_SURVEYS_HTML) is True
    res = ECPortalClient.execute_ec_search(session=_CaptureSession(MISSING_COUNT_WITH_ECHOED_SURVEYS_HTML), **_KW)
    assert res["nil"] is False
    assert res["success"] is False
    assert res["pdf_status"] == "UNRENDERED_SEARCH"
    assert ECEngineOrchestrator.classify_window_result(res)["outcome"] == "FAILED"


def test_live_get_village_details_availability_body_allows_search():
    html = (
        "<?xml version=\"1.0\" encoding='UTF-8' standalone='yes'?>"
        "<#>Data Availability Period for Village WARD -AJ (Piratiyur East)<br/> "
        "Trichy Joint 1 Sub Registrar Office: From 30-Jul-2019 To 20-May-2020 "
        "<br/> <br/> <br/>"
    )
    parsed = ECPortalClient.parse_village_details_response(html)
    assert parsed["allowed"] is True and parsed["valid_village"] == "2"


def test_search_post_puts_fields_on_query_string_with_empty_body():
    sess = _CaptureSession(RESULTS_HTML)
    ECPortalClient.execute_ec_search(session=sess, count_only=True, **_KW)
    vd_posts = [p for p in sess.posts if "actionVal=getVillageDetails" in p["url"]]
    search_posts = [p for p in sess.posts if "actionVal=searchDocYearWise" in p["url"]]
    assert len(vd_posts) == 1 and len(search_posts) == 1
    assert vd_posts[0]["data"] == b"" and search_posts[0]["data"] == b""
    vd = vd_posts[0]["url"]
    assert "villageList=17908" in vd
    assert "sroId=20445:1" in vd or "sroId=20445%3A1" in vd
    assert "usrStartDt=30-Jul-2019" in vd
    assert "usrEndDt=20-May-2020" in vd
    assert "isRevenueVillage=false" in vd
    assert "surveyNumber=0" in vd and "subDivisionNumber=0" in vd
    post = search_posts[0]
    url = post["url"]
    assert "txt_PeriodStartDt=30-Jul-2019" in url
    assert "txt_PeriodEndDt=20-May-2020" in url
    assert "multi_SurveyNo=173" in url
    assert "multi_SubDivisionNo=2H" in url
    assert "multi_cmb_Village=17908" in url
    assert "sroName=Trichy+Joint+1" in url or "sroName=Trichy%20Joint%201" in url
    assert post["headers"].get("Referer") == ECPortalClient.EC_SEARCH_URL
    # The official JS also sends captcha on the query string; do not print it.
    assert "txt_Captcha=" in url


def test_get_village_details_empty_payload_allows_search():
    parsed = ECPortalClient.parse_village_details_response("")
    assert parsed["allowed"] is True and parsed["valid_village"] == "1"
    parsed = ECPortalClient.parse_village_details_response("<#>")
    assert parsed["allowed"] is True and parsed["valid_village"] == "1"


def test_get_village_details_availability_notice_allows_search():
    html = "Note<#>Data Availability Period for Village K-Abishekapuram is 01-Jan-1989 to 30-Nov-2026"
    parsed = ECPortalClient.parse_village_details_response(html)
    assert parsed["allowed"] is True and parsed["valid_village"] == "2"


def test_get_village_details_other_warning_is_not_nil():
    html = "Error<#>Village not available for this SRO"
    parsed = ECPortalClient.parse_village_details_response(html)
    assert parsed["allowed"] is False
    sess = _CaptureSession(html)
    res = ECPortalClient.execute_ec_search(session=sess, count_only=True, **_KW)
    assert res["success"] is False and res["nil"] is False
    assert res["pdf_status"] == "VILLAGE_DETAILS_REJECTED"
    # Only the prelude was posted; the search itself must not run.
    assert sum("searchDocYearWise" in p["url"] for p in sess.posts) == 0
    assert ECEngineOrchestrator.classify_window_result(res)["outcome"] == "FAILED"
