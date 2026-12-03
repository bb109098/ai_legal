"""Offline tests for:
1. Blocking Tamil vowel-sign reordering defect in PDFDeterministicExtractor
   (geometric x0 clamp + normalize_tamil_unicode repair for legacy extracted text).
2. Official full Tamil Nadu SRO & District name resolution (engines/sro_official_names.py).
3. Two-output separation:
   - Customer-facing Preliminary Title Scrutiny Report (FINAL_OUTPUT/Scrutiny_Report.html):
     narrative prose, plain English opinion, full official SRO names, clean Tamil,
     plain customer flow chart, ZERO internal/audit/QA/enum/filename leakage.
   - Internal Technical Audit Trail (FINAL_OUTPUT/Title_Tree.html):
     clearly marked internal-only, retains verification/provenance/matching details.
"""
from __future__ import annotations

import copy
import re
import socket
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engines.pdf_deterministic_extractor import PDFDeterministicExtractor as P
from engines.sro_official_names import (
    official_district_name,
    official_sro_full,
    official_sro_short,
)
from engines.engine_c.title_scrutiny_engine import TitleScrutinyEngine

from test_scrutiny_rules_v1 import _base_chain, _make_entry, _write_run


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("zero network calls allowed")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


# --------------------------------------------------------------------------------------- 1. Tamil glyph fix
@pytest.mark.parametrize("broken, fixed", [
    ("கதவு எண் 40 உள்ள வடுீ", "கதவு எண் 40 உள்ள வீடு"),
    ("ஏட்வேட் வடுீ , மேற்கு - வள்ளிம்மை வடுீ", "ஏட்வேட் வீடு , மேற்கு - வள்ளிம்மை வீடு"),
    ("விஸ்தர்ீணம்", "விஸ்தீர்ணம்"),
    ("வட்ீடுமனை", "வீட்டுமனை"),
    ("உள்ளடுீ", "உள்ளீடு"),
    ("ேமற்கு - 20 அடி ேராடு, ெதற்கு - பாைத", "மேற்கு - 20 அடி ரோடு, தெற்கு - பாதை"),
    # Valid logical Unicode Tamil MUST remain untouched (strict idempotency!)
    ("கதவு எண் 40 உள்ள வீடு", "கதவு எண் 40 உள்ள வீடு"),
    ("கீழ்த்தள ஆர் சி சி கெட்டி மெத்தை வீடு", "கீழ்த்தள ஆர் சி சி கெட்டி மெத்தை வீடு"),
    ("பேங்க் ஆப் பேராடா", "பேங்க் ஆப் பேராடா"),
    ("கே,ஆர்.வள்ளியம்மை அவர்களின் கதவு எண் 42 உள்ள வீடு", "கே,ஆர்.வள்ளியம்மை அவர்களின் கதவு எண் 42 உள்ள வீடு"),
])
def test_repair_displaced_tamil_marks_is_idempotent_and_fixes_veedu_without_breaking_valid_tamil(broken, fixed):
    once = P.repair_displaced_tamil_marks(broken)
    assert once == fixed
    assert P.repair_displaced_tamil_marks(once) == fixed


def test_normalize_tamil_unicode_handles_raw_visual_order_pdf_text():
    assert P.normalize_tamil_unicode("ேமற்கு - 20 அடி ேராடு, ெதற்கு - மைன, வடுீ") == "மேற்கு - 20 அடி ரோடு, தெற்கு - மனை, வீடு"


def test_fix_tamil_combining_glyph_coords_restores_x0_order_for_veedu_and_veera():
    # Exact coordinate geometry observed in TNREGINET EC PDFs where U+0BC0 ('ீ') has x0 past 'டு'/'ர'
    chars = [
        {"text": "வ", "x0": 326.56, "x1": 334.94, "top": 118.55},
        {"text": "\u0bc0", "x0": 336.71, "x1": 336.71, "top": 118.55},
        {"text": "டு", "x0": 334.94, "x1": 342.70, "top": 118.55},
        {"text": " ", "x0": 342.70, "x1": 347.03, "top": 118.55},
        {"text": "வ", "x0": 400.00, "x1": 408.00, "top": 118.55},
        {"text": "\u0bc0", "x0": 409.50, "x1": 409.50, "top": 118.55},
        {"text": "ர", "x0": 408.00, "x1": 415.00, "top": 118.55},
    ]
    # Before fix, sorting by x0 produces garbled "வடுீ வரீ"
    before = "".join(c["text"] for c in sorted(chars, key=lambda c: c["x0"]))
    assert before == "வடுீ வரீ"

    fake_page = SimpleNamespace(objects={"char": chars})
    P._fix_tamil_combining_glyph_coords(fake_page)
    after = "".join(c["text"] for c in sorted(chars, key=lambda c: c["x0"]))
    assert after == "வீடு வீர"


def test_fix_tamil_combining_glyph_coords_preserves_spacing_vowel_sign_aa_advance():
    """Positive-width spacing signs like 'ா' (U+0BBE) must NOT have their x1 shrunk,
    otherwise pdfplumber opens a false horizontal gap ('பா லமுருகன்' / 'பேரா டா')."""
    chars = [
        {"text": "ப", "x0": 100.0, "x1": 108.0, "top": 50.0},
        {"text": "\u0bbe", "x0": 108.0, "x1": 114.0, "top": 50.0},
        {"text": "ல", "x0": 114.0, "x1": 122.0, "top": 50.0},
    ]
    fake_page = SimpleNamespace(objects={"char": chars})
    P._fix_tamil_combining_glyph_coords(fake_page)
    assert chars[1]["x0"] == 108.0
    assert chars[1]["x1"] == 114.0


# --------------------------------------------------------------------------------------- 2. Official SRO names
@pytest.mark.parametrize("raw, expected_short, expected_full", [
    ("Trichy Joint 1", "Tiruchirappalli Joint I", "Sub-Registrar's Office, Tiruchirappalli Joint I"),
    ("Trichi Joint III", "Tiruchirappalli Joint III", "Sub-Registrar's Office, Tiruchirappalli Joint III"),
    ("Chengleput Joint I", "Chengalpattu Joint I", "Sub-Registrar's Office, Chengalpattu Joint I"),
    ("Tuticorin Joint I", "Thoothukudi Joint I", "Sub-Registrar's Office, Thoothukudi Joint I"),
    ("Tambaram Joint 1", "Tambaram Joint I", "Sub-Registrar's Office, Tambaram Joint I"),
    ("Srirangam", "Srirangam", "Sub-Registrar's Office, Srirangam"),
])
def test_official_sro_name_expansion_uses_master_and_official_spellings(raw, expected_short, expected_full):
    assert official_sro_short(raw) == expected_short
    assert official_sro_full(raw) == expected_full


def test_official_sro_lookup_by_id_and_district():
    assert official_sro_short("", sro_id="20445:1") == "Tiruchirappalli Joint I"
    assert official_district_name("Trichy") == "Tiruchirappalli"
    assert official_district_name("Tanjore") == "Thanjavur"


# --------------------------------------------------------------------------------------- 3. Customer report hygiene
CUSTOMER_FORBIDDEN_PATTERNS = [
    r"\b(?:kind|type|status|severity|scope)\s*:",
    r"CONDITIONAL_CLEAR",
    r"UNPARSEABLE_LABEL_ONLY",
    r"SURVEY_LABEL_REJECTED",
    r"ACTIVE_HIGH_ALERT",
    r"NO_DISCHARGE_ON_RECORD",
    r"POST_TARGET_MORTGAGE_ACTIVE",
    r"PROVENANCE_NOT_ON_RECORD",
    r"PROVENANCE_PAGE_NOT_ON_RECORD",
    r"CITED_NOT_ON_RECORD",
    r"NEIGHBORING_PARCEL",
    r"TARGET_PROPERTY",
    r"Tree verification",
    r"13/13 checks",
    r"record\(s\)",
    r"link\(s\)",
    r"Attached because",
    r"Cites chain deed",
    r"PR citation",
    r"Cited,\s*not on record",
    r"EC serial",
    r"source_page",
    r"Master_Property_EC",
    r"\.pdf\b",
    r"Provenance",
    r"Trichy Joint 1",
    r"\bWard\s+esa\b",
    r"வடுீ",
    r"வட்ீ",
    r"விஸ்தர்ீ",
    r"புல எண்",
    r"https?://",
    r"<script",
]


def test_customer_report_is_narrative_clean_and_contains_zero_internal_or_audit_leakage(tmp_path):
    parent, target = _base_chain()
    parent = copy.deepcopy(parent)
    parent["registration_particulars"].update({"sro_name": "Trichy Joint 1", "book_no": "1"})
    parent["financials"] = {"consideration_value_raw": "Rs. 82,000/-", "consideration_value_num": 82000.0}
    parent["schedules"][0]["boundaries"] = {"north": "", "south": "", "east": "", "west": ""}

    target = copy.deepcopy(target)
    target["registration_particulars"].update({"sro_name": "Trichy Joint 1", "book_no": "1"})
    target["financials"] = {"consideration_value_raw": "Rs. 64,00,000/-", "consideration_value_num": 6400000.0}
    target["schedules"][0].update({
        "village": "K.Abishekapuram",
        "street": "Indian Bank Colony",
        "district": "Trichy",
        "property_type": "Plot With Building",
        # Deliberately feed corrupted legacy Tamil 'வடுீ' alongside valid pre-vowel Tamil
        # ('ஏட்வேட்', 'கெட்டி மெத்தை') to verify customer output heals 'வடுீ' without
        # ever corrupting valid logical Unicode Tamil
        "boundaries": {
            "north": "20 அடி அகல ரோடு, கெட்டி மெத்தை வீடு",
            "south": "மனை எண் 39 ஏட்வேட் வடுீ",
            "east": "கதவு எண் 40 உள்ள வடுீ",
            "west": "",
        },
    })

    mort1 = _make_entry(
        "1583/2021", "Deposit Of Title Deeds", ["B. Murugan"], ["பேங்க் ஆப் பேராடா"],
        date="11-Mar-2021", survey="173/2H", plot="26", pr_docs=["1579/2021"], ec_serial=171, source_page=84,
        source_pdf="Master_Property_EC_1975_2026.pdf",
    )
    mort1["registration_particulars"]["sro_name"] = "Trichy Joint 1"
    mort1["financials"] = {"consideration_value_raw": "-", "market_value_raw": "Rs. 61,33,000/-", "market_value_num": 6133000.0}

    mort2 = _make_entry(
        "83/2024", "Deposit Of Title Deeds", ["B. Murugan"], ["Bank of Baroda"],
        date="04-Jan-2024", survey="புல எண்", plot="26", pr_docs=["1579/2021"], ec_serial=180, source_page=89,
        source_pdf="Master_Property_EC_1975_2026.pdf",
    )
    mort2["registration_particulars"]["sro_name"] = "Trichy Joint 1"
    mort2["financials"] = {"consideration_value_raw": "-", "market_value_raw": "Rs. 10,92,000/-", "market_value_num": 1092000.0}

    run = _write_run(tmp_path, [target, parent], [parent, target, mort1, mort2])
    TitleScrutinyEngine.scrutinize_run(run, target_plot="26", log_callback=lambda *_: None)

    customer_html = (Path(run) / "06_title_scrutiny_dossier.html").read_text(encoding="utf-8")
    audit_html = (Path(run) / "FINAL_OUTPUT" / "Title_Tree.html").read_text(encoding="utf-8")

    # Zero internal / QA / enum / filename / garbled-Tamil leakage in customer report
    hits = [pat for pat in CUSTOMER_FORBIDDEN_PATTERNS if re.search(pat, customer_html, re.I)]
    assert hits == [], f"Forbidden internal/audit tokens leaked into customer report: {hits}"

    # Required 9-section customer structure & advocate prose
    for expected in (
        "Preliminary Title Scrutiny Report",
        "Reference:</strong> PTSR/1579-2021",
        "Tiruchirappalli Joint I",
        "Sub-Registrar&#x27;s Office, Tiruchirappalli Joint I",
        "1. Opinion Summary",
        "Conditionally Clear",
        "The title is conditionally clear, subject to the conditions below.",
        "2. Property Description",
        "கதவு எண் 40 உள்ள வீடு",
        "ஏட்வேட் வீடு",
        "கெட்டி மெத்தை வீடு",
        "பேங்க் ஆப் பேராடா",
        "Not stated in deed",
        "3. Chain of Title",
        "registered Sale Deed No. 2776 of 1983",
        "at the same office",
        "registered Sale Deed No. 1579 of 2021",
        "4. Current Encumbrances",
        "mortgage by deposit of title deeds (equitable mortgage)",
        "Rs. 61,33,000/-",
        "Document No. 1583 of 2021",
        "remains outstanding and undischarged",
        "5. Observations",
        "requires manual confirmation",
        "6. Recommendations &amp; Requisitions",
        "7. Title &amp; Encumbrance Flow Chart",
        "<svg ",
        "8. Disclaimer:",
        "Advocates Act, 1961",
    ):
        assert expected in customer_html, f"Missing expected customer content: {expected}"

    # Technical audit trail (Title_Tree.html) is clearly separated and keeps verification/provenance
    assert "Internal Technical Audit Trail" in audit_html
    assert "Tree verification: passed" in audit_html
    assert "Master_Property_EC_1975_2026.pdf" in audit_html
    assert "கதவு எண் 40 உள்ள வீடு" in audit_html
    assert "வடுீ" not in audit_html


def test_ward_tamil_initialism_never_becomes_esa_and_not_duplicated_in_address(tmp_path):
    """Regression: Tamil 'வார்டு ஏஜி' must decode to ward 'AG' (never phonetic 'esa'),
    and when village already says 'Ward -AG (K.Abishekapuram)', customer address must not
    repeat 'Ward AG' or emit 'Ward esa'."""
    from engines.engine_c import ec_property_tracer as T

    parent, target = _base_chain()
    target = copy.deepcopy(target)
    target["schedules"][0].update({
        "village": "Ward -AG (K.Abishekapuram)",
        "street": "INDIAN BANK COLONY (INCLUDING DAVID COLONY)",
        "district": "Trichy",
        "ward_no": "",
        "block_no": "14",
        "schedule_remarks_full": "திருச்சி மாநகராட்சி வார்டு ஏஜி பிளாக் 14 டி.எஸ்.எண் 13 மனை எண் 26",
    })

    fp = T.fingerprint(target)
    assert fp["ward"] == "AG"
    assert fp["ward"].lower() != "esa"

    # Also verify remarks-only Tamil ward without village prefix
    target_remarks_only = copy.deepcopy(target)
    target_remarks_only["schedules"][0]["village"] = "K.Abishekapuram"
    assert T.fingerprint(target_remarks_only)["ward"] == "AG"

    run = _write_run(tmp_path, [target, parent], [parent, target])
    TitleScrutinyEngine.scrutinize_run(run, target_plot="26", log_callback=lambda *_: None)
    customer_html = (Path(run) / "06_title_scrutiny_dossier.html").read_text(encoding="utf-8")
    assert "Ward esa" not in customer_html
    assert "Ward -AG" not in customer_html
    assert "Ward AG (K.Abishekapuram), Block 14" in customer_html
    assert "Ward AG (K.Abishekapuram), Ward AG" not in customer_html

