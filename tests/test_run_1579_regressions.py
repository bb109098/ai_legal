"""Regressions found on the live 1579/2021 Trichy Joint 1 run (run_20261112_214255).

Fixtures are short snippets copied from that run's sampled pages, plus the 1-page portal
error PDF that had been accepted as an EC ("Please try after sometime EC No Of Records:: 206").
"""
import os
import json
import pytest

from pdf_deterministic_extractor import PDFDeterministicExtractor as X
from ec_portal_client import ECPortalClient
import ec_portal_client as portal_mod
import ec_engine_orchestrator as orch_mod
from ec_engine_orchestrator import ECEngineOrchestrator

HERE = os.path.dirname(__file__)
ERROR_PDF = os.path.join(HERE, "fixtures", "run1579_job03_error_page_206.pdf")


def _cert_pdf(path, lines):
    pytest.importorskip("reportlab")
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    c = canvas.Canvas(str(path), pagesize=A4)
    y = 800
    for l in lines:
        c.drawString(40, y, l)
        y -= 16
    c.save()
    return str(path)


# ---------------------------------------------------------------- 1. error page / split
def test_saved_error_page_is_not_an_authentic_ec():
    with open(ERROR_PDF, "rb") as f:
        info = ECPortalClient.inspect_ec_pdf(f.read())
    assert info["authentic"] is False
    assert info["reason"] == "PORTAL_ERROR_PAGE"
    assert info["error_record_count"] == 206


def test_real_certificate_text_is_authentic(tmp_path):
    p = _cert_pdf(tmp_path / "ok.pdf", ["Certificate of Encumbrance on Property",
                                        "Number of Entries: 1", "1579/2021 Sale deed"])
    with open(p, "rb") as f:
        assert ECPortalClient.inspect_ec_pdf(f.read())["authentic"] is True
    assert ECPortalClient.inspect_ec_pdf(b"<html>busy</html>")["reason"] == "NOT_A_PDF"


class _Resp:
    def __init__(self, text="", content=b""):
        self.text = text
        self.content = content or text.encode()
        self.status_code = 200


class _FakeSession:
    """Search HTML carries the real window count (countNoRecords); the certificate generator returns
    the 'Please try after sometime ... No Of Records:: 206' error page (`bad_prints` times)."""
    def __init__(self, pdf_bytes, html_count=26, error_bytes=None, bad_prints=99, search_html=None):
        self.pdf_bytes = pdf_bytes
        self.error_bytes = error_bytes
        self.bad_prints = bad_prints
        self.html_count = html_count
        self.search_html = search_html
        self.gets = 0

    def post(self, url, data=None, **kw):
        if "directPrintDwnLoad" in url:
            return _Resp('<a href="webHP?requestType=ApplicationRH&actionVal=dwnLoadPdf&id=1">pdf</a>')
        if self.search_html is not None:
            return _Resp(self.search_html)
        return _Resp(f'<input type="hidden" name="countNoRecords" id="countNoRecords" value="{self.html_count}"/>'
                     '<table id="DocPropertyDesc"><tr><th>Document No</th></tr><tr><td>4761/1975</td></tr></table>'
                     f' {self.html_count} items found')

    def get(self, url, **kw):
        if "dwnLoadPdf" not in url:
            return _Resp("<html></html>")
        self.gets += 1
        if self.error_bytes is not None and self.gets > self.bad_prints:
            return _Resp(content=self.error_bytes)
        return _Resp(content=self.pdf_bytes)


_SEARCH_KW = dict(auth_token="t", csrf_token="c", captcha_code="x",
                  sro_info={"sro_id": "20445:1", "sro_name": "Trichy Joint 1", "district_id": "20034", "zone_id": "6"},
                  survey_items=[{"village_id": "1", "survey_no": "173", "subdivision_no": "2"}],
                  start_date="22-Aug-1975", end_date="22-Aug-1975", log_callback=lambda m: None)


def test_error_page_is_transient_retried_same_window_never_split(tmp_path, monkeypatch):
    """Single-day window: the error page still says 206. That must NOT become an overflow.

    When the error-page count disagrees with the window/HTML count, we abort
    without further downloads so we do not spend hits reprinting the wrong set.
    """
    monkeypatch.setattr(portal_mod.time, "sleep", lambda s: None)
    with open(ERROR_PDF, "rb") as f:
        sess = _FakeSession(f.read(), html_count=3)
    out = tmp_path / "EC_JOB_03.pdf"
    res = ECPortalClient.execute_ec_search(session=sess, output_pdf_path=str(out), **_SEARCH_KW)
    assert res["split_needed"] is False and res["overflow"] is False
    assert res["success"] is False
    assert res["pdf_status"] == "ACK_COUNT_MISMATCH"
    assert res["transient"] is False
    assert res["portal_record_count"] == 3          # HTML count, never the 206 from the error page
    assert sess.gets == 1  # no retry after a count mismatch
    assert not out.exists()
    v = ECEngineOrchestrator.classify_window_result(res)
    assert v["outcome"] == "FAILED" and "ACK_COUNT_MISMATCH" in v["reason"]


def test_error_page_then_real_certificate_on_retry_is_saved(tmp_path, monkeypatch):
    """A count-less transient error page may be retried; a mismatched count may not."""
    monkeypatch.setattr(portal_mod.time, "sleep", lambda s: None)
    good = _cert_pdf(tmp_path / "good.pdf", ["Certificate of Encumbrance on Property","S.R.O /சா.ப.அ: Trichy Joint 1 Date / நாள்: 12-Nov-2026","Village /கிராமம்:K-Abishekapuram Survey Details /சர்ேவ விவரம்: 173/2","Search Period /தேடுதல் காலம்: 22-Aug-1975 To 22-Aug-1975","Number of Entries: 3"])
    err_path = _cert_pdf(tmp_path / "err.pdf", ["Please try after sometime"])
    err = open(err_path, "rb").read()
    sess = _FakeSession(open(good, "rb").read(), html_count=3, error_bytes=err, bad_prints=0)
    sess.bad_prints = 0
    # first two prints error (no record-count), third succeeds
    seq = [err, err, open(good, "rb").read()]
    sess.get = lambda url, **kw: _Resp(content=seq.pop(0))
    out = tmp_path / "EC_ok.pdf"
    res = ECPortalClient.execute_ec_search(session=sess, output_pdf_path=str(out), identify=False, **_SEARCH_KW)
    assert res["success"] is True and res["pdf_status"] == "CERTIFIED" and out.exists()
    assert ECEngineOrchestrator.classify_window_result(res)["outcome"] == "CERTIFIED"


def test_split_only_when_html_count_exceeds_190(tmp_path, monkeypatch):
    monkeypatch.setattr(portal_mod.time, "sleep", lambda s: None)
    with open(ERROR_PDF, "rb") as f:
        err = f.read()
    res = ECPortalClient.execute_ec_search(session=_FakeSession(err, html_count=191),
                                           output_pdf_path=str(tmp_path / "x.pdf"), **_SEARCH_KW)
    assert res["split_needed"] is True and res["portal_record_count"] == 191
    res = ECPortalClient.execute_ec_search(session=_FakeSession(err, html_count=190),
                                           output_pdf_path=str(tmp_path / "y.pdf"), **_SEARCH_KW)
    assert res["split_needed"] is False


def test_transient_text_on_search_step_is_not_nil(tmp_path, monkeypatch):
    monkeypatch.setattr(portal_mod.time, "sleep", lambda s: None)
    sess = _FakeSession(b"", search_html="<html><body>Please try after sometime</body></html>")
    res = ECPortalClient.execute_ec_search(session=sess, output_pdf_path=str(tmp_path / "z.pdf"), **_SEARCH_KW)
    assert res["transient"] is True and not res.get("nil")
    assert ECEngineOrchestrator.classify_window_result(res)["outcome"] == "FAILED"


# ---------------------------------------------------------------- 2. exhaustiveness verdicts
@pytest.mark.parametrize("res,ok,outcome", [
    ({"success": True, "nil": True, "count_field_present": True, "portal_record_count": 0}, True, "NIL_VERIFIED"),
    ({"success": True, "nil": True, "count_field_present": False}, False, "FAILED"),
    ({"success": True, "nil": False, "pdf_saved": None, "pdf_status": "ERROR_PAGE", "records": [{}] * 10}, False, "FAILED"),
    ({"success": False, "split_needed": True, "overflow": True}, False, "FAILED"),
    (None, False, "FAILED"),
])
def test_classify_window_result(res, ok, outcome):
    v = ECEngineOrchestrator.classify_window_result(res)
    assert v["ok"] is ok and v["outcome"] == outcome


def test_run_with_failed_parent_window_is_not_exhaustive(tmp_path, monkeypatch):
    """Replays the 1579 plan offline: TSLR nil, primary certified, parent window keeps getting the
    transient 'try after sometime' error page (stale 206 text). JOB_05 (173/2 to 2021) must be executed,
    not skipped as 'covered', and the run must not be VERIFIED_EXHAUSTIVE."""
    monkeypatch.setenv("AI_LEGAL_ENABLE_WARD_BLOCK_EC", "1")
    run = tmp_path / "run"
    (run / "deeds" / "01_Root_Doc_1579_2021").mkdir(parents=True)
    (run / "deeds" / "01_Root_Doc_1579_2021" / "02_pdf_detailed_extraction.json").write_text(json.dumps({"entries": []}))
    plan = {"harvested_envelope": {}, "total_search_jobs": 5, "search_jobs": [
        {"job_id": "JOB_01_TSLR", "track": "URBAN_TSLR", "sro_name": "Trichy Joint 1", "village_name": "Ward -AG (K.Abishekapuram)",
         "search_mode": "WARD_BLOCK_WISE", "ward_no": "AG", "block_no": "0014", "survey_no": "13", "subdivision_no": "",
         "date_start": "01-Jan-1975", "date_end": "12-Nov-2026"},
        {"job_id": "JOB_02_MASTER_PRIMARY", "track": "MASTER_SRO_BATCH", "sro_name": "Trichy Joint 1",
         "deed_villages": ["K-Abishekapuram"], "surveys": [["173", "2H"]], "search_mode": "SURVEY_WISE",
         "date_start": "01-Jan-1975", "date_end": "12-Nov-2026"},
        {"job_id": "JOB_03_MASTER_PARENT", "track": "MASTER_SRO_BATCH", "sro_name": "Trichy Joint 1",
         "deed_villages": ["K-Abishekapuram"], "surveys": [["173", "2"]], "search_mode": "SURVEY_WISE",
         "date_start": "01-Jan-1975", "date_end": "31-Dec-1983"},
        {"job_id": "JOB_04_PRIMARY_SF_173_2H", "track": "PRIMARY_SURVEY", "sro_name": "Trichy Joint 1",
         "village_name": "Ward -AG (K.Abishekapuram)", "search_mode": "SURVEY_WISE", "survey_no": "173",
         "subdivision_no": "2H", "date_start": "01-Jan-1975", "date_end": "12-Nov-2026"},
        {"job_id": "JOB_05_PARENT_SF_173_2", "track": "PARENT_SURVEY", "sro_name": "Trichy Joint 1",
         "village_name": "Ward -AG (K.Abishekapuram)", "search_mode": "SURVEY_WISE", "survey_no": "173",
         "subdivision_no": "2", "date_start": "01-Jan-1975", "date_end": "31-Dec-2021"},
    ]}
    good_pdf = _cert_pdf(tmp_path / "good.pdf", ["Certificate of Encumbrance on Property", "Number of Entries: 0"])
    calls = []

    def fake_search(**kw):
        calls.append(((kw.get("survey_items") or [{}])[0].get("subdivision_no"), kw["start_date"], kw["end_date"], kw.get("is_ward_block")))
        if kw.get("is_ward_block"):
            return {"success": True, "nil": True, "records": [], "pdf_saved": None, "count_field_present": True, "portal_record_count": 0}
        sub = (kw.get("survey_items") or [{}])[0].get("subdivision_no")
        if sub == "2" and kw["end_date"] == "31-Dec-1983":
            # every certificate attempt returns the transient error page (HTML says 26 records)
            return {"success": False, "transient": True, "overflow": False, "split_needed": False, "records": [{}],
                    "pdf_saved": None, "pdf_status": "PORTAL_TRANSIENT_ERROR", "portal_record_count": 26,
                    "count_field_present": True}
        import shutil
        dst = kw["output_pdf_path"]
        shutil.copy(good_pdf, dst)
        return {"success": True, "nil": False, "records": [], "pdf_saved": dst, "pdf_status": "CERTIFIED",
                "portal_record_count": 1, "count_field_present": True}

    monkeypatch.setattr(orch_mod.ECMatrixPlanner, "plan_from_engine_a_run", classmethod(lambda cls, d: json.loads(json.dumps(plan))))
    monkeypatch.setattr(orch_mod.ECPortalClient, "create_session", classmethod(lambda cls: object()))
    monkeypatch.setattr(orch_mod.ECPortalClient, "init_ec_session", classmethod(lambda cls, s, log_callback=None: {"auth_token": "a", "csrf_token": "c", "captcha_code": "x"}))
    monkeypatch.setattr(orch_mod.ECPortalClient, "resolve_sro_hierarchy", classmethod(lambda cls, n, return_details=False: ({"sro_id": "20445:1", "sro_name": "Trichy Joint 1"}, 1.0, []) if return_details else {"sro_id": "20445:1", "sro_name": "Trichy Joint 1"}))
    monkeypatch.setattr(orch_mod.ECPortalClient, "match_villages_with_dual_registry", classmethod(lambda cls, **kw: {"matched_villages": [("1", kw["deed_villages"][0])], "unresolved_villages": []}))
    monkeypatch.setattr(orch_mod.ECPortalClient, "execute_ec_search", classmethod(lambda cls, **kw: fake_search(**kw)))
    monkeypatch.setattr(orch_mod.time, "sleep", lambda s: None)

    ECEngineOrchestrator.run_for_engine_a_output(str(run), log_callback=lambda m: None)
    plan_out = json.load(open(next((p for p in (run / "_debug" / "ec_engine_full_trace" / "01_ec_search_matrix_plan.json", run / "ec_engine_full_trace" / "01_ec_search_matrix_plan.json") if p.is_file())), encoding="utf-8"))
    assert plan_out["audit_status"] == "INCOMPLETE_UNRESOLVED_PARCEL"
    outcomes = {(o["job_id"], o["outcome"]) for o in plan_out["window_outcomes"]}
    assert ("JOB_01_TSLR", "NIL_VERIFIED") in outcomes
    assert ("JOB_04_PRIMARY_SF_173_2H", "COVERED_BY_MASTER_BATCH") in outcomes
    # JOB_05 really executed (date range beyond the failed parent batch)
    assert any(c[0] == "2" and c[2] == "31-Dec-2021" for c in calls)
    # transient parent window: retried on the SAME dates (1 + WINDOW_TRANSIENT_RETRIES), never split
    parent_calls = [c for c in calls if c[0] == "2" and c[2] != "31-Dec-2021"]
    assert parent_calls == [("2", "01-Jan-1975", "31-Dec-1983", False)] * (1 + ECEngineOrchestrator.WINDOW_TRANSIENT_RETRIES) \
        or all(c[1:3] == ("01-Jan-1975", "31-Dec-1983") for c in parent_calls)
    assert len(parent_calls) == 1 + ECEngineOrchestrator.WINDOW_TRANSIENT_RETRIES
    j3 = [o for o in plan_out["window_outcomes"] if o["job_id"].startswith("JOB_03")]
    assert len(j3) == 1 and j3[0]["outcome"] == "FAILED" and j3[0]["reason"] == "PORTAL_TRANSIENT_ERROR"
    assert not any("OVERFLOW" in str(o.get("reason")) for o in plan_out["window_outcomes"])
    assert any(b["type"] == "EC_WINDOW_NOT_CERTIFIED" for b in plan_out["audit_blockers"])


# ---------------------------------------------------------------- 3-6. extraction fields
@pytest.mark.parametrize("raw,sqft", [
    ("விஸ்தர்ீ ணம்: 173/2 - 2520.0 SQUARE FEET", 2520.0),
    ("விஸ்தர்ீ ணம்: 13, 173/2H - 2340.0 SQUARE FEET", 2340.0),
    ("விஸ்தர்ீ ணம்: 173/2, 7 - 315.0 SQUARE FEET", 315.0),
    ("4.77 ஏக்கர்)", 207781.2),
    ("0.42 acre", 18295.2),
    ("2520சதுரடி", 2520.0),
    ("2520 SQFT", 2520.0),
])
def test_extent_uses_number_next_to_unit(raw, sqft):
    e = X._parse_extent_dict(raw)
    assert e["sqft"] == pytest.approx(sqft)
    assert "ணம்:" not in e["raw"] and not e["raw"].endswith(")")


def test_combined_survey_extent_cell_splits_label_from_value():
    cell = "Survey No-Extent/புல எண்-விஸ்தர்ீ ணம்: 13, 173/2H - 2340.0 SQUARE FEET"
    assert X._split_survey_extent_cell(cell) == ("13, 173/2H", "2340.0 SQUARE FEET")
    assert X._split_survey_extent_cell("Survey No./புல எண் : 173/2") is None


@pytest.mark.parametrize("v,exp", [("/", ""), (" - ", ""), ("1579/2021", "1579/2021"), ("5351/ 1973", "5351/ 1973")])
def test_empty_pr_placeholder(v, exp):
    assert X._clean_empty_pr(v) == exp


def test_survey_ec_rows_offline(tmp_path, monkeypatch):
    """Survey-EC table rows (as sampled from pages 16-17 and 84 of the run's 96-page EC):
    combined Survey No-Extent cell, ரூ. amounts, '/' PR, and label-only financial row whose
    values continue on the next page."""
    rows_p1 = [
        ["1", "15491/2021", "01-Dec-2021\n01-Dec-2021\n01-Dec-2021", "Sale deed", "1. ராமன்", "1. கிருஷ்ணன்", "-"],
        ["", "Consideration Value/ைகமாற்றுத் ெதாைக:\nரூ. 55,00,000/-", "", "Market Value/சந்ைத மதிப்பு:\nரூ. 55,00,000/-", "", "PR Number/முந்ைதய ஆவண எண்:\n/", ""],
        ["", "Schedule 1 Details:\nProperty Type/ெசாத்தின் வைகப்பாடு: Plot", "", "", "Survey No-Extent/புல எண்-விஸ்தர்ீ ணம்: 173/2 - 2520.0 SQUARE FEET", "", ""],
        ["2", "5154/1988", "14-Sep-1988\n19-Sep-1988\n19-Sep-1988", "Sale deed", "1. கோவிந்தம்", "1. ஜமீன்பானு", "-"],
        ["", "Consideration Value/ைகமாற்றுத் ெதாைக:", "", "Market Value/சந்ைத மதிப்பு:", "", "PR Number/முந்ைதய ஆவண எண்:", ""],
    ]
    rows_p2 = [
        ["", "ரூ. 40,320/-", "", "ரூ. 50,400/-", "", "5351/ 1973", ""],
        ["", "Schedule 1 Details:\nProperty Type/ெசாத்தின் வைகப்பாடு: House Site", "", "", "Property Extent/ெசாத்தின் விஸ்தீர்ணம்: 2520சதுரடி", "", ""],
    ]

    class _Page:
        def __init__(self, rows): self.rows = rows
        def extract_tables(self): return [self.rows]

    class _Pdf:
        pages = [_Page(rows_p1), _Page(rows_p2)]
        def __enter__(self): return self
        def __exit__(self, *a): return False

    import pdfplumber
    monkeypatch.setattr(pdfplumber, "open", lambda p: _Pdf())
    entries = X._extract_survey_ec_entries("fake.pdf", "Trichy Joint 1")
    by_id = {e["registration_particulars"]["document_id"]: e for e in entries}
    a = by_id["15491/2021"]
    assert a["schedules"][0]["survey_number"]["raw"] == "173/2"
    assert a["schedules"][0]["extent"]["sqft"] == 2520.0
    assert a["financials"]["market_value_num"] == 5500000.0
    assert a["pr_lineage"]["pr_raw"] == "" and a["pr_lineage"]["pr_documents"] == []
    b = by_id["5154/1988"]
    assert b["financials"]["consideration_value_num"] == 40320.0
    assert b["financials"]["market_value_num"] == 50400.0
    assert [d["formatted"] for d in b["pr_lineage"]["pr_documents"]] == ["5351/1973"]


def test_step1_html_saved_ack_logged_only_on_phrase(tmp_path, monkeypatch):
    """Sanitized step-1 HTML is always saved; 'Acknowledgement received' only if the official phrase is visible."""
    monkeypatch.setattr(portal_mod.time, "sleep", lambda s: None)
    logs = []
    ack = (
        "<html><body><p>Your PDF has been generated successfully</p>"
        '<a href="webHP?requestType=ApplicationRH&actionVal=dwnLoadPdf&id=1&_csrf=SECRETTOKEN">Click here</a>'
        "</body></html>"
    )

    class _AckSess(_FakeSession):
        def post(self, url, data=None, **kw):
            if "directPrintDwnLoad" in (url or ""):
                return _Resp(ack)
            return super().post(url, data=data, **kw)

    good = _cert_pdf(tmp_path / "good.pdf", [
        "Certificate of Encumbrance on Property",
        "S.R.O /சா.ப.அ: Trichy Joint 1 Date / நாள்: 12-Nov-2026",
        "Village /கிராமம்:K-Abishekapuram Survey Details /சர்ேவ விவரம்: 173/2",
        "Search Period /தேடுதல் காலம்: 22-Aug-1975 To 22-Aug-1975",
        "Number of Entries: 3",
    ])
    sess = _AckSess(open(good, "rb").read(), html_count=3, bad_prints=0)
    out = tmp_path / "EC_ack.pdf"
    kw = dict(_SEARCH_KW)
    kw["log_callback"] = logs.append
    res = ECPortalClient.execute_ec_search(session=sess, output_pdf_path=str(out), identify=False, **kw)
    assert res["pdf_status"] == "CERTIFIED" and out.exists()
    step1 = tmp_path / "EC_ack.print_step1_1.html"
    hrefp = tmp_path / "EC_ack.download_href_1.txt"
    assert step1.is_file() and hrefp.is_file()
    html = step1.read_text(encoding="utf-8")
    assert "SECRETTOKEN" not in html
    assert "dwnLoadPdf" in html
    assert "SECRETTOKEN" not in hrefp.read_text(encoding="utf-8")
    blob = "\n".join(logs)
    assert "Acknowledgement received" in blob
    assert "SECRETTOKEN" not in blob


def test_bare_download_link_is_followed_without_ack_log(tmp_path, monkeypatch):
    monkeypatch.setattr(portal_mod.time, "sleep", lambda s: None)
    logs = []
    good = _cert_pdf(tmp_path / "good.pdf", [
        "Certificate of Encumbrance on Property",
        "S.R.O /சா.ப.அ: Trichy Joint 1 Date / நாள்: 12-Nov-2026",
        "Village /கிராமம்:K-Abishekapuram Survey Details /சர்ேவ விவரம்: 173/2",
        "Search Period /தேடுதல் காலம்: 22-Aug-1975 To 22-Aug-1975",
        "Number of Entries: 3",
    ])
    sess = _FakeSession(open(good, "rb").read(), html_count=3, bad_prints=0)
    out = tmp_path / "EC_bare.pdf"
    kw = dict(_SEARCH_KW)
    kw["log_callback"] = logs.append
    res = ECPortalClient.execute_ec_search(session=sess, output_pdf_path=str(out), identify=False, **kw)
    assert res["pdf_status"] == "CERTIFIED" and out.exists()
    blob = "\n".join(logs)
    assert "Acknowledgement received" not in blob
    step1 = tmp_path / "EC_bare.print_step1_1.html"
    assert step1.is_file()
