"""WP-6.5 Offline Unit Tests: Title_Tree.html content, layout, SVG flow chart, and provenance.

Zero network calls. Covers every requirement of the WP-6.5 gate:
  1. Plain-language badges/findings: zero raw developer tokens (kind:/type:/status:/severity:/scope:)
     anywhere in Title_Tree.html, including fallback findings.
  2. Four boundaries (North/South/East/West) rendered on every ON_RECORD card, with
     "Not stated in deed" for missing sides (never omitted); placeholders carry no facts.
  3. Mortgage/loan amount on every encumbrance card (including TNREGINET MODTD market-value
     pattern and "Not stated in deed" when absent) + consideration value on deeds.
  4. Expanded record details: Village/Taluk/District, SRO name, Book/Volume/Page, consideration
     and market values, full party lists (all joint executants & claimants), and collapsible
     <details> full-particulars section.
  5. Deterministic inline SVG flow-chart diagram (additive to cards, zero JS/CDN/http URLs),
     provably built from the exact same nodes and edges as 07_title_tree.json.
  6. Survey-number label rejection ("புல எண்") surfaced cleanly in Title_Tree.html.
  7. Provenance resolution for ECMasterMerger records (_source_pdf / source_pdfs + WP-1
     source_page / ec_serial vs pre-WP-1 missing page/serial).
"""
from __future__ import annotations

import copy
import json
import re
import socket
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engines.engine_c import ec_property_tracer as T
from engines.engine_c import title_tree_builder as TB
from engines.engine_c.title_scrutiny_engine import TitleScrutinyEngine

from test_scrutiny_rules_v1 import BOUNDS_26, _base_chain, _make_entry, _write_run
from test_wp5_title_tree import _failed, _node, _rich_scenario, _scrutinize


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("WP-6.5 tests must make zero network calls")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


RAW_TOKEN_RE = re.compile(r"\b(?:kind|type|status|severity|scope)\s*:", re.I)


def _html(run: str) -> str:
    return (Path(run) / "FINAL_OUTPUT" / "Title_Tree.html").read_text(encoding="utf-8")


# --------------------------------------------------------------------------------------- 1. Plain language
def test_title_tree_html_has_zero_raw_developer_tokens_across_all_finding_kinds(tmp_path):
    parent, target, ledger = _rich_scenario()
    # Add an extra alteration + unknown finding on a copy to also test the fallback path
    run = _write_run(tmp_path, [target, parent], ledger)
    _, tree = _scrutinize(run)
    html_text = _html(run)

    assert RAW_TOKEN_RE.findall(html_text) == []
    assert "ACTIVE_HIGH_ALERT" not in html_text
    assert "executed by target owner:" not in html_text.lower()
    assert "Active — no discharge on record" in html_text
    assert "Discharged on record" in html_text
    assert "Cancels chain document(s): 1579/2021" in html_text

    # Fallback path: even an unknown finding kind must never emit kind:/type:/status:/severity:/scope:
    tampered = copy.deepcopy(tree)
    tampered["nodes"][0]["findings"].append({
        "kind": "CUSTOM_UNSEEN_CHECK",
        "type": "MY_CODE",
        "status": "OPEN_FLAG",
        "severity": "MEDIUM",
        "scope": "SAME_PARCEL",
    })
    fallback_html = TB.render_title_tree_html(tampered)
    assert RAW_TOKEN_RE.findall(fallback_html) == []


# --------------------------------------------------------------------------------------- 2. Boundaries
def test_four_boundaries_always_shown_on_every_record_card_and_never_omitted(tmp_path):
    parent, target = _base_chain()
    parent = copy.deepcopy(parent)
    # Parent has only North & East; South & West missing -> must still show all 4 rows
    parent["schedules"][0]["boundaries"] = {
        "north": "20 Feet Road",
        "south": "",
        "east": "Plot 25",
        "west": "-",
    }
    target = copy.deepcopy(target)
    target["schedules"][0]["boundaries"] = {
        "north": "20 அடி அகல ரோடு",
        "south": "மனை எண் 39",
        "east": "கதவு எண் 40 வீடு",
        "west": "கதவு எண் 42 வீடு",
    }
    run = _write_run(tmp_path, [target, parent], [parent, target])
    _, tree = _scrutinize(run)

    p_node = _node(tree, "2776/1983")
    t_node = _node(tree, "1579/2021")
    assert p_node["boundaries"] == {"north": "20 Feet Road", "south": None, "east": "Plot 25", "west": None}
    assert t_node["boundaries"]["north"] == "20 அடி அகல ரோடு"
    assert t_node["boundaries"]["west"] == "கதவு எண் 42 வீடு"

    html_text = _html(run)
    assert html_text.count("<dt>North</dt>") == 2
    assert html_text.count("<dt>South</dt>") == 2
    assert html_text.count("<dt>East</dt>") == 2
    assert html_text.count("<dt>West</dt>") == 2
    assert "20 Feet Road" in html_text
    assert "20 அடி அகல ரோடு" in html_text
    assert "Not stated in deed" in html_text


def test_placeholder_node_carries_no_boundaries_financials_location_or_registration(tmp_path):
    _, target = _base_chain()
    run = _write_run(tmp_path, [target], [target])
    _, tree = _scrutinize(run)
    ghost = _node(tree, "2776/1983")
    for field in ("boundaries", "financials", "location", "registration", "schedule_remarks"):
        assert ghost[field] is None

    for field, val in (
        ("boundaries", {"north": "Road"}),
        ("financials", {"consideration_value_raw": "Rs. 100/-"}),
        ("location", {"village": "X"}),
        ("registration", {"sro_name": "Y"}),
    ):
        t = copy.deepcopy(tree)
        next(n for n in t["nodes"] if n["document_id"] == "2776/1983")[field] = val
        assert "PLACEHOLDER_HAS_NO_FACTS" in _failed(TB.verify_title_tree(t))


# --------------------------------------------------------------------------------------- 3. Mortgage & Consideration
def test_mortgage_cards_show_loan_amount_including_market_value_and_missing_fallback(tmp_path):
    parent, target = _base_chain()
    parent = copy.deepcopy(parent)
    parent["financials"] = {
        "consideration_value_raw": "Rs. 82,000/-",
        "consideration_value_num": 82000.0,
        "market_value_raw": "Rs. 82,000/-",
        "market_value_num": 82000.0,
        "currency": "INR",
    }
    target = copy.deepcopy(target)
    target["financials"] = {
        "consideration_value_raw": "Rs. 64,00,000/-",
        "consideration_value_num": 6400000.0,
        "market_value_raw": "Rs. 64,00,000/-",
        "market_value_num": 6400000.0,
        "currency": "INR",
    }
    # Mortgage 1: TNREGINET MODTD pattern — consideration is "-", loan is in market_value
    mort_mkt = _make_entry(
        "1583/2021", "Deposit Of Title Deeds", ["B. Murugan"], ["Bank of Baroda"],
        date="11-Mar-2021", survey="173/2H", plot="26", pr_docs=["1579/2021"], ec_serial=3, source_page=3,
    )
    mort_mkt["financials"] = {
        "consideration_value_raw": "-",
        "consideration_value_num": 0.0,
        "market_value_raw": "Rs. 61,33,000/-",
        "market_value_num": 6133000.0,
        "currency": "INR",
    }
    # Mortgage 2: consideration value directly present
    mort_con = _make_entry(
        "1600/2022", "Mortgage", ["B. Murugan"], ["HDFC Bank"],
        date="15-Jun-2022", survey="173/2H", plot="26", pr_docs=["1579/2021"], ec_serial=4, source_page=4,
    )
    mort_con["financials"] = {
        "consideration_value_raw": "Rs. 12,50,000/-",
        "consideration_value_num": 1250000.0,
        "market_value_raw": "-",
        "market_value_num": 0.0,
        "currency": "INR",
    }
    # Mortgage 3: neither amount recorded
    mort_none = _make_entry(
        "1700/2023", "Deposit Of Title Deeds", ["B. Murugan"], ["SBI"],
        date="10-Jan-2023", survey="173/2H", plot="26", pr_docs=["1579/2021"], ec_serial=5, source_page=5,
    )
    mort_none["financials"] = {
        "consideration_value_raw": "-",
        "consideration_value_num": 0.0,
        "market_value_raw": "-",
        "market_value_num": 0.0,
        "currency": "INR",
    }

    run = _write_run(tmp_path, [target, parent], [parent, target, mort_mkt, mort_con, mort_none])
    _, tree = _scrutinize(run)
    html_text = _html(run)

    assert "Rs. 64,00,000/-" in html_text
    assert "Rs. 82,000/-" in html_text
    assert "Rs. 61,33,000/-" in html_text
    assert "Rs. 12,50,000/-" in html_text
    assert "Amount: Not stated in deed" in html_text
    assert _node(tree, "1583/2021")["financials"]["market_value_raw"] == "Rs. 61,33,000/-"
    assert _node(tree, "1600/2022")["financials"]["consideration_value_raw"] == "Rs. 12,50,000/-"
    assert _node(tree, "1700/2023")["financials"]["consideration_value_raw"] is None
    assert _node(tree, "1700/2023")["financials"]["market_value_raw"] is None


# --------------------------------------------------------------------------------------- 4. Full details & parties
def test_expanded_record_details_and_all_joint_parties_are_rendered(tmp_path):
    parent, target = _base_chain()
    target = copy.deepcopy(target)
    target["parties"] = {
        "executants": [{"name": "Venkatraman"}, {"name": "Lakshmi Narayanan"}, {"name": "Meenakshi Sundaram"}],
        "claimants": [{"name": "B. Murugan"}, {"name": "K. Anitha"}, {"name": "S. Karthik"}],
    }
    target["registration_particulars"].update({
        "sro_name": "Trichy Joint 1",
        "book_no": "1",
        "volume_no": "412",
        "page_no": "88",
        "dates": {
            "execution_date": "10-Mar-2021",
            "presentation_date": "11-Mar-2021",
            "registration_date": "11-Mar-2021",
        },
    })
    target["schedules"][0].update({
        "village": "K.Abishekapuram",
        "street": "Indian Bank Colony",
        "taluk": "Tiruchirappalli West",
        "district": "Trichy",
        "property_type": "Plot With Building",
        "schedule_remarks_full": "TSLR Survey 13, Plot No. 26 with RCC building",
    })
    run = _write_run(tmp_path, [target, parent], [parent, target])
    _, tree = _scrutinize(run)
    html_text = _html(run)

    t_node = _node(tree, "1579/2021")
    assert t_node["executants"] == ["Venkatraman", "Lakshmi Narayanan", "Meenakshi Sundaram"]
    assert t_node["claimants"] == ["B. Murugan", "K. Anitha", "S. Karthik"]
    assert t_node["registration"]["sro_name"] == "Trichy Joint 1"
    assert t_node["registration"]["volume_no"] == "412"
    assert t_node["registration"]["page_no"] == "88"
    assert t_node["location"]["taluk"] == "Tiruchirappalli West"
    assert t_node["location"]["district"] == "Trichy"

    for expected in (
        "Venkatraman", "Lakshmi Narayanan", "Meenakshi Sundaram",
        "B. Murugan", "K. Anitha", "S. Karthik",
        "Sub-Registrar&#x27;s Office, Tiruchirappalli Joint I", "Book 1 · Vol 412 · Page 88",
        "K.Abishekapuram", "Tiruchirappalli West", "Tiruchirappalli",
        "TSLR Survey 13, Plot No. 26 with RCC building",
        "<details class='more'>",
    ):
        assert expected in html_text, expected


# --------------------------------------------------------------------------------------- 5. Inline SVG Flow Chart
def test_inline_svg_flowchart_is_deterministic_offline_and_matches_json_graph_exactly(tmp_path):
    parent, target, ledger = _rich_scenario()
    run_a = _write_run(tmp_path / "a", [target, parent], ledger)
    run_b = _write_run(tmp_path / "b", [target, parent], list(reversed(ledger)))
    _, tree_a = _scrutinize(run_a)
    _, tree_b = _scrutinize(run_b)

    html_a = _html(run_a)
    html_b = _html(run_b)
    assert html_a == html_b
    assert "<svg " in html_a
    assert "<script" not in html_a.lower()
    assert "http://" not in html_a and "https://" not in html_a

    # Every JSON node appears in the SVG AND has a matching detail card anchor
    svg_node_ids = re.findall(r"class='svg-node' data-doc-id='([^']+)'", html_a)
    json_node_ids = [n["document_id"] for n in tree_a["nodes"]]
    assert svg_node_ids == json_node_ids
    for did in json_node_ids:
        anchor = TB._doc_anchor_id(did)
        assert f"href='#{anchor}'" in html_a
        assert f"id='{anchor}'" in html_a

    # Every JSON edge appears in the SVG with exact (edge_type, from, to, basis)
    svg_edges = re.findall(
        r"class='svg-edge' data-edge-type='([^']+)' data-from='([^']+)' data-to='([^']+)' data-basis='([^']+)'",
        html_a,
    )
    json_edges = [(e["edge_type"], e["from"], e["to"], e["basis"]) for e in tree_a["edges"]]
    assert svg_edges == json_edges


# --------------------------------------------------------------------------------------- 6. Survey label in HTML
def test_survey_label_rejected_is_explicitly_shown_without_displaying_the_tamil_label(tmp_path):
    parent, target = _base_chain()
    mort = _make_entry(
        "83/2024", "Deposit Of Title Deeds", ["B. Murugan"], ["Bank of Baroda"],
        date="04-Jan-2024", survey="புல எண்", plot="26", pr_docs=["1579/2021"], ec_serial=9, source_page=9,
    )
    run = _write_run(tmp_path, [target, parent], [parent, target, mort])
    _, tree = _scrutinize(run)
    html_text = _html(run)

    m_node = _node(tree, "83/2024")
    assert m_node["survey_number"] is None
    assert m_node["survey_number_status"] == T.SURVEY_LABEL_REJECTED
    assert "SURVEY_LABEL_REJECTED" in m_node["flags"]
    assert tree["verification"]["passed"] is True
    assert "புல எண்" not in html_text
    assert "source captured a field label instead of a survey code" in html_text


# --------------------------------------------------------------------------------------- 7. Provenance resolution
def test_provenance_reads_merger_source_pdf_and_distinguishes_pre_wp1_from_full_wp1(tmp_path):
    # Pre-WP-1 merger record: has _source_pdf & source_pdfs, missing source_page & ec_serial
    legacy_tx = {
        "_source_pdf": "Master_Property_EC_1975_2026.pdf",
        "source_pdfs": ["Master_Property_EC_1975_2026.pdf"],
    }
    p_leg = T.tx_provenance(legacy_tx)
    assert p_leg["source_pdf"] == "Master_Property_EC_1975_2026.pdf"
    assert p_leg["source_page"] is None and p_leg["ec_serial"] is None

    # WP-1 merger record: has _source_pdf + source_page + source_page_end + ec_serial
    wp1_tx = {
        "_source_pdf": "/tmp/run/Master_Property_EC_1975_2026.pdf",
        "source_pdfs": ["Master_Property_EC_1975_2026.pdf"],
        "ec_serial": "170",
        "source_page": 83,
        "source_page_end": 84,
    }
    p_wp1 = T.tx_provenance(wp1_tx)
    assert p_wp1 == {
        "ec_serial": "170",
        "source_pdf": "Master_Property_EC_1975_2026.pdf",
        "source_page": 83,
        "source_page_end": 84,
    }

    # Verify tree flags: WP-1 gets zero provenance warning; legacy gets PROVENANCE_PAGE_NOT_ON_RECORD;
    # missing PDF gets PROVENANCE_NOT_ON_RECORD
    parent, target = _base_chain()
    parent = copy.deepcopy(parent)
    parent.pop("source_pdf", None)
    parent.pop("source_metadata", None)
    parent["source_page"] = None
    parent["source_page_end"] = None
    parent["ec_serial"] = None
    parent["registration_particulars"]["serial_no"] = None
    parent["_source_pdf"] = "Master_Property_EC_1975_2026.pdf"
    parent["source_pdfs"] = ["Master_Property_EC_1975_2026.pdf"]

    target = copy.deepcopy(target)
    target.pop("source_pdf", None)
    target.pop("source_metadata", None)
    target["_source_pdf"] = "Master_Property_EC_1975_2026.pdf"
    target["ec_serial"] = "170"
    target["source_page"] = 83
    target["source_page_end"] = 84

    mort_no_prov = _make_entry(
        "1583/2021", "Deposit Of Title Deeds", ["B. Murugan"], ["Bank of Baroda"],
        date="11-Mar-2021", survey="173/2H", plot="26", pr_docs=["1579/2021"],
    )
    mort_no_prov.pop("source_pdf", None)
    mort_no_prov.pop("source_metadata", None)
    mort_no_prov["source_page"] = None
    mort_no_prov["source_page_end"] = None
    mort_no_prov["ec_serial"] = None
    mort_no_prov["registration_particulars"]["serial_no"] = None

    run = _write_run(tmp_path, [target, parent], [parent, target, mort_no_prov])
    _, tree = _scrutinize(run)
    p_node = _node(tree, "2776/1983")
    t_node = _node(tree, "1579/2021")
    m_node = _node(tree, "1583/2021")
    assert "PROVENANCE_PAGE_NOT_ON_RECORD" in p_node["flags"]
    assert "PROVENANCE_NOT_ON_RECORD" not in p_node["flags"]
    assert "PROVENANCE_NOT_ON_RECORD" not in t_node["flags"]
    assert "PROVENANCE_PAGE_NOT_ON_RECORD" not in t_node["flags"]
    assert "PROVENANCE_NOT_ON_RECORD" in m_node["flags"]
    html_text = _html(run)
    assert "Master_Property_EC_1975_2026.pdf, pages 83-84, EC serial 170" in html_text
