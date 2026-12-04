"""Urban TSLR (TN Nilam mobile API): query helpers and the generate-and-download client. Fake transport only."""
from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from engines.engine_r.nilam_tslr_http import (  # noqa: E402
    BROWSER_UA,
    NilamCaptchaRequiredError,
    NilamPdfError,
    NilamTslrClient,
    tslr_route,
)
from engines.engine_r.nilam_tslr_query import (  # noqa: E402
    NilamNameError,
    NilamWardUnresolvedError,
    cascade_body,
    match_code_or_name,
    normalize_name,
    parse_urban_xml,
    resolve_codes,
    split_survey,
)

BASE = "https://urbantamilnilam.tn.gov.in/mobileurbantamilnilam/"
PDF_URL = "https://urbantamilnilam.tn.gov.in/Urban/pdf/TslrExtractMobile_15_01_002_017_0014_13_0.pdf"


def _xml(title, rows):
    body = "".join("<response %s name='%s' value='%s' />" % (extra, code, name) for code, name, extra in rows)
    return "<urban><response name='Title' value='--Select %s--'/>%s</urban>" % (title, body)


COMBO = {
    "getDistrict": _xml("District", [("15", "Tiruchirappalli", ""), ("01", "Chennai", "")]),
    "getTaluk": _xml("Taluk", [("01", "Tiruchirappalli  West", "district_code='15'"), ("03", "Manapparai", "district_code='15'")]),
    "getTown": _xml("Town", [("002", "Tiruchirappalli City Corp. -Ponmalai Zone", "taluk_code='01'")]),
    "getWard": _xml("Ward", [("006", "A.M Ward Piratiyur West", ""), ("014", "Ao Panjappur (P)", ""), ("019", "An Panjappur (P)", "")]),
    "getBlock": _xml("Block", [("0014", "0014", ""), ("0015", "0015", "")]),
    "getSurveyNo": _xml("Survey", [("13", "13", ""), ("14", "14", "")]),
    "getSubDivNo": _xml("SubDiv", [("0", "0", ""), ("1", "1", "")]),
}


def _loader(log=None):
    def load(path, body):
        if log is not None:
            log.append((path, dict(body)))
        return COMBO[path]
    return load


TRICHY = {
    "district": "Tiruchirappalli", "taluk": "Tiruchirappalli West",
    "town": "Tiruchirappalli City Corp. -Ponmalai Zone", "ward_code": "17", "block": "0014", "surveyno": "13/0",
}
TRICHY_CODES = {"district": "15", "taluk": "01", "town": "002", "ward": "017", "block": "0014",
                "surveyno": "13", "subdivno": "0"}


def test_cascade_body_uses_short_keys_and_keeps_subdiv_zero():
    body = cascade_body(district="15", taluk="01", town="002", ward="017", block="0014", surveyno="13", subdivno="0")
    assert body == TRICHY_CODES
    assert not any(k.endswith("_code") for k in body)
    assert cascade_body(district="15") == {"district": "15"}


def test_parse_xml_drops_title_and_collapses_names():
    rows = parse_urban_xml(COMBO["getTaluk"])
    assert [r["code"] for r in rows] == ["01", "03"] and rows[0]["name"] == "Tiruchirappalli West"
    assert rows[0]["attrs"]["district_code"] == "15"
    assert parse_urban_xml("") == [] and parse_urban_xml("<not xml") == []


def test_split_survey_forms():
    assert split_survey("13/0", None) == ("13", "0")
    assert split_survey("013", "0") == ("13", "0")
    assert split_survey("13", "") == ("13", "")
    assert split_survey("13/2A", None) == ("13", "2A")


def test_normalize_name_ignores_case_punctuation_and_trailing_p():
    assert normalize_name("AG K. ABISHEKAPURAM (P)") == normalize_name("ag k abishekapuram")


def test_exact_name_and_code_matching():
    rows = parse_urban_xml(COMBO["getTaluk"])
    assert match_code_or_name(rows, name="tiruchirappalli west", kind="taluk")["code"] == "01"
    assert match_code_or_name(rows, code="03", name="Tiruchirappalli West", kind="taluk")["code"] == "03", "a code wins"


def test_ward_missing_from_the_incomplete_list_fails_loud_and_never_guesses():
    rows = parse_urban_xml(COMBO["getWard"])
    with pytest.raises(NilamWardUnresolvedError) as err:
        match_code_or_name(rows, name="AG K. ABISHEKAPURAM (P)", kind="ward")
    assert ("006", "A.M Ward Piratiyur West") in err.value.candidates


def test_ambiguous_name_fails_loud():
    rows = [
        {"code": "015", "name": "X K. ABISHEKAPURAM (P)", "attrs": {}},
        {"code": "017", "name": "AG K. ABISHEKAPURAM (P)", "attrs": {}},
    ]
    with pytest.raises(NilamNameError) as err:
        match_code_or_name(rows, name="K. ABISHEKAPURAM", kind="ward")
    assert len(err.value.candidates) == 2


def test_resolve_codes_walks_the_cascade_with_parents_and_trusts_a_given_ward_code():
    log = []
    out = resolve_codes(TRICHY, load_combo=_loader(log))
    assert out["codes"] == TRICHY_CODES
    assert out["names"]["taluk"] == "Tiruchirappalli West"
    assert [p for p, _ in log] == ["getDistrict", "getTaluk", "getTown", "getBlock", "getSurveyNo", "getSubDivNo"]
    assert log[-1][1] == {"district": "15", "taluk": "01", "town": "002", "ward": "017", "block": "0014", "surveyno": "13"}
    assert any("ward code 017" in w for w in out["warnings"])


def test_resolve_codes_rejects_ward_name_that_is_not_listed_and_missing_subdiv():
    bad = dict(TRICHY)
    bad.pop("ward_code")
    bad["ward"] = "AG K. ABISHEKAPURAM (P)"
    with pytest.raises(NilamWardUnresolvedError):
        resolve_codes(bad, load_combo=_loader())
    no_sub = dict(TRICHY, surveyno="13")
    with pytest.raises(NilamNameError, match="sub-division is required"):
        resolve_codes(no_sub, load_combo=_loader())


def test_resolve_codes_requires_the_block_survey_and_subdiv_to_be_listed():
    with pytest.raises(NilamNameError, match="survey 99"):
        resolve_codes(dict(TRICHY, surveyno="99/0"), load_combo=_loader())
    with pytest.raises(NilamNameError, match="sub-division 7"):
        resolve_codes(dict(TRICHY, surveyno="13/7"), load_combo=_loader())


class FakeTransport:
    def __init__(self, generate_xml=None, pdf=b"%PDF-1.4\nsynthetic", get_status=200):
        self.posts, self.gets = [], []
        self.generate_xml = generate_xml if generate_xml is not None else (
            "<urban><response name='Title' value='Pdf Generate'/>"
            "<response name='Fileurlpath' value='%s' /></urban>" % PDF_URL)
        self.pdf, self.get_status = pdf, get_status

    def post(self, url, data, headers):
        self.posts.append((url, dict(data), dict(headers)))
        path = url[len(BASE):]
        text = self.generate_xml if path == "getTSLRExtractPdf" else COMBO[path]
        return SimpleNamespace(status_code=200, text=text, content=text.encode(), headers={})

    def get(self, url, headers):
        self.gets.append((url, dict(headers)))
        return SimpleNamespace(status_code=self.get_status, text="", content=self.pdf, headers={})


def _client(transport):
    return NilamTslrClient(transport, pause_s=0, sleep=lambda s: None)


def test_generate_then_download_saves_the_pdf(tmp_path):
    t = FakeTransport()
    out = _client(t).fetch_tslr_pdf(TRICHY_CODES, dest_dir=str(tmp_path / "nilam"))
    assert t.posts[0][0] == BASE + "getTSLRExtractPdf" and t.posts[0][1] == TRICHY_CODES
    assert t.gets[0][0] == PDF_URL
    assert t.posts[0][2]["User-Agent"] == BROWSER_UA and "python-requests" not in t.posts[0][2]["User-Agent"]
    assert Path(out["pdf_path"]).name == "TslrExtractMobile_15_01_002_017_0014_13_0.pdf"
    assert Path(out["pdf_path"]).read_bytes().startswith(b"%PDF") and out["byte_size"] == len(t.pdf)
    assert out["generated_at"].endswith("+05:30") and out["codes"] == TRICHY_CODES


def test_generate_and_download_from_names(tmp_path):
    t = FakeTransport()
    out = _client(t).generate_and_download(TRICHY, dest_dir=str(tmp_path))
    assert out["codes"] == TRICHY_CODES and out["names"]["district"] == "Tiruchirappalli"
    assert [u[len(BASE):] for u, _, _ in t.posts][-1] == "getTSLRExtractPdf"
    assert len(t.gets) == 1


def test_incomplete_codes_make_no_call(tmp_path):
    t = FakeTransport()
    with pytest.raises(NilamPdfError, match="subdivno"):
        _client(t).fetch_tslr_pdf({k: v for k, v in TRICHY_CODES.items() if k != "subdivno"}, dest_dir=str(tmp_path))
    assert not t.posts and not t.gets


@pytest.mark.parametrize("url", [
    "http://urbantamilnilam.tn.gov.in/Urban/pdf/a.pdf",
    "https://evil.example/Urban/pdf/a.pdf",
    "https://urbantamilnilam.tn.gov.in/other/a.pdf",
    "https://urbantamilnilam.tn.gov.in/Urban/pdf/../a.pdf",
])
def test_a_file_address_outside_the_official_folder_is_never_fetched(tmp_path, url):
    t = FakeTransport(generate_xml="<urban><response name='Fileurlpath' value='%s' /></urban>" % url)
    with pytest.raises(NilamPdfError, match="official"):
        _client(t).fetch_tslr_pdf(TRICHY_CODES, dest_dir=str(tmp_path))
    assert not t.gets


def test_missing_address_non_pdf_and_failed_download_fail_loud(tmp_path):
    with pytest.raises(NilamPdfError, match="Fileurlpath"):
        _client(FakeTransport(generate_xml="<urban/>")).fetch_tslr_pdf(TRICHY_CODES, dest_dir=str(tmp_path))
    with pytest.raises(NilamPdfError, match="not a PDF"):
        _client(FakeTransport(pdf=b"<html>")).fetch_tslr_pdf(TRICHY_CODES, dest_dir=str(tmp_path))
    with pytest.raises(NilamPdfError, match="HTTP 404"):
        _client(FakeTransport(get_status=404)).fetch_tslr_pdf(TRICHY_CODES, dest_dir=str(tmp_path))
    assert not list(Path(tmp_path).iterdir())


def test_captcha_is_never_used_here(tmp_path):
    t = FakeTransport(generate_xml="<landrecords><captcha><response name='Captcha' value='false'/></captcha></landrecords>")
    with pytest.raises(NilamCaptchaRequiredError):
        _client(t).fetch_tslr_pdf(TRICHY_CODES, dest_dir=str(tmp_path))
    with pytest.raises(NilamCaptchaRequiredError, match="owner go"):
        _client(t).fetch_with_captcha()


def test_route_flag_defaults_to_off(monkeypatch):
    monkeypatch.delenv("AI_LEGAL_TSLR_ROUTE", raising=False)
    assert tslr_route() == "off"
    monkeypatch.setenv("AI_LEGAL_TSLR_ROUTE", "NILAM_PDF")
    assert tslr_route() == "nilam_pdf"
    monkeypatch.setenv("AI_LEGAL_TSLR_ROUTE", "banana")
    assert tslr_route() == "off"


def test_only_the_pipeline_flag_gate_uses_the_helper():
    for rel in ("engines/engine_b/ec_engine_orchestrator.py", "engines/engine_a/engine_a_core.py",
                "engines/engine_c/title_scrutiny_engine.py"):
        assert "nilam_tslr" not in (REPO / rel).read_text(encoding="utf-8")
    pipeline = (REPO / "run_scrutiny_pipeline.py").read_text(encoding="utf-8")
    assert "if tslr_route() == ROUTE_NILAM_PDF:" in pipeline
