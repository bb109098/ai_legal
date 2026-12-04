"""Offline tests for two-step print/download helpers and village-name variants."""
from pathlib import Path

from ec_print_download import (
    ACK_MISSING,
    ACK_PHRASE,
    PORTAL_ERROR_AT_DOWNLOAD,
    PORTAL_ERROR_AT_GENERATE,
    build_download_url,
    classify_step1_html,
    expand_village_name_variants,
    is_acknowledgement_html,
    is_portal_error_html,
    parse_download_link,
    sanitize_href_pattern,
    sanitize_html,
    save_download_href_pattern,
    save_sanitized_html,
    step1_debug_paths,
    visible_text,
    parse_generated_record_count,
    counts_disagree,
    ACK_COUNT_MISMATCH,
)


ACK_HTML = """
<html><head><title>Acknowledgement</title></head><body>
<h1>Acknowledgement</h1>
<p>Your PDF has been generated successfully! Click here to download PDF</p>
<a href="webHP?requestType=ApplicationRH&amp;actionVal=dwnLoadPdf&amp;screenId=700786&amp;_csrf=SECRETTOKEN"
   style="color:red">Click here</a>
<input type="hidden" name="_csrf" value="SECRETTOKEN">
<button>OK</button>
</body></html>
"""

ERROR_HTML = """
<html><head><title>Error Page</title></head><body>
Error Page Sorry! An error has occurred We are unable to process your request
due to some error Please retry after some time
<a href="index.jsp?_csrf=SECRETTOKEN">Back to Home</a>
</body></html>
"""

BARE_LINK_HTML = '<a href="webHP?requestType=ApplicationRH&actionVal=dwnLoadPdf&id=1">pdf</a>'


def test_ack_phrase_required_for_acknowledgement():
    assert is_acknowledgement_html(ACK_HTML) is True
    assert ACK_PHRASE.lower() in visible_text(ACK_HTML).lower()
    assert is_acknowledgement_html(BARE_LINK_HTML) is False
    assert is_acknowledgement_html(ERROR_HTML) is False
    assert classify_step1_html(ACK_HTML) == "ACKNOWLEDGEMENT"
    assert classify_step1_html(ERROR_HTML) == PORTAL_ERROR_AT_GENERATE
    assert classify_step1_html(BARE_LINK_HTML) == "LINK_WITHOUT_ACK_PHRASE"
    assert classify_step1_html("<html><body>nothing</body></html>") == ACK_MISSING


def test_error_html_is_not_acknowledgement():
    assert is_portal_error_html(ERROR_HTML) is True
    vis = visible_text(ERROR_HTML)
    assert "Error Page" in vis
    assert "Please retry after some time" in vis
    assert "Your PDF has been generated" not in vis


def test_sanitize_html_strips_csrf_and_tokens():
    cleaned = sanitize_html(ACK_HTML)
    assert "SECRETTOKEN" not in cleaned
    assert "<redacted>" in cleaned
    assert "dwnLoadPdf" in cleaned
    assert "actionVal=dwnLoadPdf" in cleaned


def test_build_download_url_joins_without_doubling_portal():
    base = "https://tnreginet.gov.in/portal/webHP"
    rel = "webHP?requestType=ApplicationRH&actionVal=dwnLoadPdf&id=1"
    assert build_download_url(rel, base) == (
        "https://tnreginet.gov.in/portal/webHP?requestType=ApplicationRH&actionVal=dwnLoadPdf&id=1"
    )
    amp = "webHP?requestType=ApplicationRH&amp;actionVal=dwnLoadPdf&amp;id=1"
    assert "actionVal=dwnLoadPdf" in build_download_url(amp, base)
    assert "&amp;" not in build_download_url(amp, base)
    rooted = "/portal/webHP?requestType=ApplicationRH&actionVal=dwnLoadPdf&id=1"
    joined = build_download_url(rooted, base)
    assert joined == "https://tnreginet.gov.in/portal/webHP?requestType=ApplicationRH&actionVal=dwnLoadPdf&id=1"
    assert "/portal/portal/" not in joined
    absu = "https://tnreginet.gov.in/portal/webHP?actionVal=dwnLoadPdf&id=9"
    assert build_download_url(absu, base) == absu


def test_sanitize_href_pattern_keeps_action_redacts_csrf():
    url = ("https://tnreginet.gov.in/portal/webHP?requestType=ApplicationRH"
           "&actionVal=dwnLoadPdf&screenId=700786&_csrf=SECRETTOKEN")
    pat = sanitize_href_pattern(url)
    assert "SECRETTOKEN" not in pat
    assert "actionVal=dwnLoadPdf" in pat
    assert "requestType=ApplicationRH" in pat
    assert "_csrf=<redacted>" in pat


def test_parse_download_link_href_onclick_and_form():
    href = parse_download_link(ACK_HTML)
    assert href and href["source"] == "href" and href["method"] == "GET"
    assert "actionVal=dwnLoadPdf" in href["href"]
    assert "&amp;" not in href["href"]

    onclick = parse_download_link(
        "<a onclick=\"window.location='webHP?actionVal=dwnLoadPdf&amp;id=2'\">go</a>"
    )
    assert onclick and onclick["source"] == "onclick"
    assert onclick["href"].endswith("id=2")

    form = parse_download_link(
        '<form method="post" action="webHP?requestType=ApplicationRH&actionVal=dwnLoadPdf&id=3">'
        '<input type="submit" value="Click here"></form>'
    )
    assert form and form["source"] == "form" and form["method"] == "POST"
    assert "id=3" in form["href"]
    assert parse_download_link(ERROR_HTML) is None
    assert PORTAL_ERROR_AT_DOWNLOAD  # exported for callers / classification


def test_save_sanitized_step1_artefacts(tmp_path):
    pdf = tmp_path / "EC_window.pdf"
    paths = step1_debug_paths(str(pdf), attempt=1)
    save_sanitized_html(paths["html"], ACK_HTML)
    link = parse_download_link(ACK_HTML)
    resolved = build_download_url(link["href"], "https://tnreginet.gov.in/portal/webHP")
    save_download_href_pattern(paths["href"], link, resolved)
    html = Path(paths["html"]).read_text(encoding="utf-8")
    assert "SECRETTOKEN" not in html
    href_json = Path(paths["href"]).read_text(encoding="utf-8")
    assert "SECRETTOKEN" not in href_json
    assert "dwnLoadPdf" in href_json


def test_expand_village_variants_restores_parenthetical_and_hyphen():
    got = expand_village_name_variants(["Ward -AG (K.Abishekapuram)"])
    assert "Ward -AG (K.Abishekapuram)" in got
    assert "K.Abishekapuram" in got
    assert "K-Abishekapuram" in got
    bare = expand_village_name_variants(["K-Abishekapuram"])
    assert "K-Abishekapuram" in bare
    assert "K.Abishekapuram" in bare
    assert not any("Ward" in v for v in bare)
    # Qualifiers in a bare name must not become their own village.
    east = expand_village_name_variants(["Piratiyur(East)", "WARD -AJ (Piratiyur East)"])
    assert "Piratiyur(East)" in east
    assert "WARD -AJ (Piratiyur East)" in east
    assert "Piratiyur East" in east
    assert "East" not in east
    assert not any(v.startswith("WARD .") or v.startswith("Ward .") for v in east)



def test_parse_generated_record_count_and_disagree():
    hidden = '<input type="hidden" name="countNoRecords" value="606">'
    assert parse_generated_record_count(hidden) == 606
    phrase = "Please try after sometime EC No Of Records:: 90"
    assert parse_generated_record_count(phrase) == 90
    assert parse_generated_record_count(ACK_HTML) is None
    assert counts_disagree(606, 90) is True
    assert counts_disagree(None, 90) is False
    assert ACK_COUNT_MISMATCH == "ACK_COUNT_MISMATCH"
