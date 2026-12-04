"""Ledger, HAR sanitizer, browser selectors, and run-folder layout (all offline)."""
import json
from pathlib import Path

from ec_browser_fetch import SELECTORS, option_values_from_html, pick_option_by_value_or_code
from ec_har_sanitize import REDACTED, sanitize_har_file, sanitize_har_obj
from ec_request_ledger import RequestLedger
from ec_run_layout import deed_pdf_filename, ensure_run_layout, find_deed_pdf, LEGACY_DEED_PDF_NAME

FIXTURE = Path(__file__).parent / "fixtures" / "ec_search_result_count98_fields.html"


def test_request_ledger_counts_categories_and_stops_at_budget(tmp_path):
    path = tmp_path / "ec_request_ledger.json"
    led = RequestLedger(str(path), budget=5)
    led.record("session")
    led.record("getVillageDetails")
    led.record("search")
    led.record("print")
    snap = led.record("download")
    assert snap["total"] == 5
    assert snap["remaining"] == 0
    assert led.can_afford(1) is False
    assert snap["session"] == 1 and snap["print"] == 1
    assert "days" in json.loads(path.read_text(encoding="utf-8"))


def test_har_sanitizer_strips_cookies_csrf_and_captcha(tmp_path):
    raw = {
        "log": {
            "entries": [
                {
                    "request": {
                        "url": "https://tnreginet.gov.in/portal/webHP?actionVal=directPrintDwnLoad&_csrf=SECRET123",
                        "headers": [
                            {"name": "Cookie", "value": "JSESSIONID=abc; other=1"},
                            {"name": "Referer", "value": "https://tnreginet.gov.in/portal/webHP?actionVal=openEncumbranceCertSearch"},
                        ],
                        "cookies": [{"name": "JSESSIONID", "value": "abc"}],
                        "queryString": [{"name": "_csrf", "value": "SECRET123"}, {"name": "actionVal", "value": "directPrintDwnLoad"}],
                        "postData": {"text": "txt_Captcha=ABC9&appTransId=651894481&actionVal=directPrintDwnLoad"},
                    },
                    "response": {
                        "headers": [{"name": "Set-Cookie", "value": "JSESSIONID=abc; Path=/"}],
                    },
                }
            ]
        }
    }
    src = tmp_path / "raw.har"
    src.write_text(json.dumps(raw), encoding="utf-8")
    dest = tmp_path / "sanitized" / "raw.har"
    dest.parent.mkdir()
    info = sanitize_har_file(str(src), str(dest))
    cleaned = json.loads(dest.read_text(encoding="utf-8"))
    entry = cleaned["log"]["entries"][0]
    assert "SECRET123" not in json.dumps(cleaned)
    assert "JSESSIONID=abc" not in json.dumps(cleaned)
    assert "ABC9" not in json.dumps(cleaned)
    assert "SECRET123" not in entry["request"]["url"]
    assert "REDACTED" in entry["request"]["url"]
    assert entry["request"]["headers"][0]["value"] == REDACTED
    assert entry["request"]["cookies"][0]["value"] == REDACTED
    assert "appTransId=651894481" in entry["request"]["postData"]["text"]
    assert "directPrintDwnLoad" in entry["request"]["postData"]["text"]
    assert info["redactions"] >= 1
    # original raw still on disk for the user, but we never commit it
    assert "SECRET123" in src.read_text(encoding="utf-8")


def test_dropdown_options_are_selected_by_value_never_invented():
    html = FIXTURE.read_text(encoding="utf-8")
    # The fixture may include a stub <select id=cmb_SroName> before the real form.
    form_html = html[html.find("<form"):] if "<form" in html else html
    sro_opts = option_values_from_html(form_html, "cmb_SroName")
    village_opts = option_values_from_html(form_html, "cmb_Village")
    assert pick_option_by_value_or_code(sro_opts, "20445:1") == "20445:1"
    assert pick_option_by_value_or_code(sro_opts, "Trichy Joint 1") == "20445:1"
    assert pick_option_by_value_or_code(sro_opts, "No Such SRO") is None
    assert pick_option_by_value_or_code(village_opts, "33045") == "33045"
    for key in ("zone", "district", "sro", "village", "search", "generate_pdf", "count", "add_survey"):
        assert SELECTORS[key].startswith("#") or "[" in SELECTORS[key]


def test_run_layout_and_deed_names(tmp_path):
    run = tmp_path / "run_x"
    run.mkdir()
    paths = ensure_run_layout(str(run))
    assert (run / "_debug").is_dir()
    assert Path(paths["downloads"]).is_dir()
    assert Path(paths["rejected_prints"]).is_dir()
    name = deed_pdf_filename("1579", "2021")
    assert name == "Deed_1579_2021.pdf"
    assert name != LEGACY_DEED_PDF_NAME
    target = Path(paths["debug"]) / name
    target.write_bytes(b"%PDF-1.4 " + b"x" * 200)
    assert find_deed_pdf(str(paths["debug"]), "1579", "2021").endswith(name)
    # legacy alias still found for old runs
    legacy = Path(paths["debug"]) / LEGACY_DEED_PDF_NAME
    (Path(paths["debug"]) / name).unlink()
    legacy.write_bytes(b"%PDF-1.4 " + b"y" * 200)
    assert find_deed_pdf(str(paths["debug"]), "1579", "2021").endswith(LEGACY_DEED_PDF_NAME)
