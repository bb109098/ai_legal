"""
EC raw PDF -> JSON field fidelity (Engine B survey-EC path + shared helpers).

Fixture: tests/fixtures/ec_1579_job02_sampled_rows.json holds the pdfplumber table rows of 11
sampled entries of the 22:25 run's Job 02 EC (Trichy Joint 1, survey 173/2H, 96 pages), with the
original page splits. Strings are the certificate's own legacy-order Tamil text.
"""
import os
import sys
import json
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "engines", "engine_a"))
from pdf_deterministic_extractor import PDFDeterministicExtractor as X  # noqa: E402

FIX = json.load(open(os.path.join(HERE, "fixtures", "ec_1579_job02_sampled_rows.json"), encoding="utf-8"))
SIDES = ("north", "south", "east", "west")


@pytest.fixture(scope="module")
def ledger():
    import pdfplumber

    class _Page:
        def __init__(self, rows): self.rows = rows
        def extract_tables(self): return [self.rows]

    class _Pdf:
        pages = [_Page(p) for p in FIX["pages"]]
        def __enter__(self): return self
        def __exit__(self, *a): return False

    orig = pdfplumber.open
    pdfplumber.open = lambda p: _Pdf()
    try:
        entries = X._extract_survey_ec_entries("fake.pdf", "Trichy Joint 1")
    finally:
        pdfplumber.open = orig
    return {e["registration_particulars"]["document_id"]: e for e in entries}


def _b(e, i=0):
    return e["schedules"][i]["boundaries"]


# ------------------------------------------------------------------ boundaries: layout families
def test_all_sampled_entries_extracted(ledger):
    assert len(ledger) == 11


def test_suffix_tamil_same_landmark_all_sides_with_wrap(ledger):
    b = _b(ledger["4761/1975"])  # "30 அடி\nரோட்டுக்கு தெற்கு" wraps mid-phrase
    assert b["layout_family"] == "TAMIL_SUFFIX_RELATIVE"
    assert all(b[s] == "30 அடி ரோட்டுக்கு" for s in SIDES)


def test_suffix_tamil_landmark_goes_to_opposite_side(ledger):
    # "10அடி அகலமுள்ள பாதைக்கு வடக்கு" = property lies NORTH of the path -> path is the SOUTH side
    b = _b(ledger["358/1976"])
    assert b["south"] == "10அடி அகலமுள்ள பாதைக்கு"
    assert b["north"] == "74 வது மனைக்கு"
    assert b["east"] == "ராமானுஜம் மனைக்கு"
    assert b["west"] == "மீட்டர் பாக்டரி ரோட்டுக்கு"
    words = [a["direction_word"] for a in b["as_written"]]
    assert words == ["வடக்கு", "தெற்கு", "மேற்கு", "கிழக்கு"]


def test_suffix_landmark_without_dative_in_dative_list(ledger):
    b = _b(ledger["627/1977"])  # "... பிளாட் நீ 51 மேற்கு" (no -க்கு) inside a dative list
    assert all(b[s] for s in SIDES)
    assert b["east"] == "பிளாட் நீ 51"


def test_boundary_continued_on_next_page_is_stitched(ledger):
    b = _b(ledger["995/1983"])  # last two sides are on the next page as an unlabelled row
    assert all(b[s] for s in SIDES)
    assert b["north"] == "ரெங்கநாதன் நிலத்திற்கு"
    assert b["east"] == "சாவித்திரி நிலத்திற்கு"
    assert ledger["995/1983"]["schedules"][0]["schedule_remarks_full"] in ("", "-")


def test_tamil_conjunction_um_shares_landmark_and_matches_english_twin(ledger):
    """Plot 72 appears twice: Tamil 1405/2010 ("ரோட்டுக்கும் தெற்கும், மேற்கும்") and English
    2528/2015 ("SOUTH AND WEST OF 30 FEET WIDE ROAD"). Both must give the same four sides."""
    t, en = _b(ledger["1405/2010"]), _b(ledger["2528/2015"])
    assert t["north"].startswith("30அடி அகலமுள்ள ரோட்டு") and t["east"] == t["north"]
    assert t["south"].startswith("பிளாட் எண்.77") and t["west"].startswith("பிளாட் எண்.73")
    assert en["north"] == en["east"] == "30 FEET WIDE ROAD"
    assert en["south"] == "PLOT NO 77" and en["west"] == "PLOT NO 73"
    assert en.get("direction_convention") == "ENGLISH_OF_RELATIVE"


def test_english_by_prefix(ledger):
    b = _b(ledger["1754/2013"])
    assert b["layout_family"] == "PREFIX_LABEL"
    assert (b["east"], b["west"]) == ("PLOT NO 25", "PLOT NO 23")
    assert b["north"] and b["south"]


def test_dash_boundaries_are_not_invented(ledger):
    b = _b(ledger["4503/1980"])  # "-, -, -, -"
    assert b["layout_family"] == "EMPTY_ON_CERTIFICATE"
    assert not any(b[s] for s in SIDES)


@pytest.mark.parametrize("raw,expect", [
    ("East: பிளாட்நெ45, West: 30 அடி\nரோடு, North: X, South: -", {"east": "பிளாட்நெ45", "west": "30 அடி ரோடு", "north": "X", "south": ""}),
    ("East:, West:, North:, South:", {"east": "", "west": "", "north": "", "south": ""}),
    # 2482/2002 as printed (legacy glyph order; "வடக்கில", broken "ேமறகல்")
    ("\u0bb5\u0b9f\u0b95\u0bcd\u0b95\u0bbf\u0bb2-P.S \u0bae\u0bc1\u0ba4\u0bcd\u0ba4\u0bc1 \u0bc6\u0b9a\u0bbe\u0ba8\u0bcd\u0ba4\u0bae\u0bbe\u0ba9 \u0bae\u0bc8\u0ba9, \u0bc6\u0ba4\u0bb1\u0bcd\u0b95\u0bbf\u0bb2\u0bcd-30\u0b85\u0b9f\u0bbf\n\u0b85\u0b95\u0bb2\u0b95\u0bbf\u0bc7\u0bae \u0bc7\u0bb0\u0bbe\u0b9f\u0bc1, \u0b95\u0bbf\u0bb4\u0b95\u0bcd\u0b95\u0bbf\u0bb2\u0bcd-\u0ba8\u0bbe\u0b95\u0bae\u0bcd\u0bae\u0bbe\u0bb3\u0bcd \u0b95\u0bbe\u0bb2\u0bbf\u0bae\u0bc8\u0ba9, \u0bc7\u0bae\u0bb1\u0b95\u0bb2\u0bcd-\n\u0bc6\u0baa\u0bbe\u0ba9\u0bcd\u0ba9\u0bae\u0bcd\u0bae\u0bbe\u0bb3\u0bcd \u0bc6\u0b9a\u0bbe\u0ba8\u0bcd\u0ba4\u0bae\u0bbe\u0ba9 \u0b95\u0bbe\u0bb2\u0bbf\u0bae\u0bc8\u0ba9",
     {"north": "P.S முத்து சொந்தமான மனை", "south": "30அடி அகலகிமே ரோடு", "east": "நாகம்மாள் காலிமனை", "west": "பொன்னம்மாள் சொந்தமான காலிமனை"}),
    ("(வ) ரோடு (தெ) மனை (கி) வீடு (மே) தோட்டம்", {"north": "ரோடு", "south": "மனை", "east": "வீடு", "west": "தோட்டம்"}),
])
def test_parse_boundaries_prefix_variants(raw, expect):
    b = X._parse_boundaries(raw)
    assert {s: b[s] for s in SIDES} == expect


def test_mid_text_tamil_prefix_with_village_preamble_parses_four_sides():
    """Doc 208/2005 style: village name then தெற்கில் X,, கிழக்கில் Y,, … (was UNPARSED)."""
    raw = (
        "கிருஷ்ணாபுரம் ெதற்கில் பிளாட் நம்பர் 18,, கிழக்கில் பிளாட் நம்பர் 20,, "
        "ேமற்கில் 30அடி ேலஅவுட் ேராடு,, வடக்கில் 30அடி ேலஅவுட் ேராடு,"
    )
    b = X._parse_boundaries(raw)
    assert b["layout_family"] == "PREFIX_LABEL"
    assert b["south"] == "பிளாட் நம்பர் 18"
    assert b["east"] == "பிளாட் நம்பர் 20"
    assert "ரோடு" in b["west"] and "ரோடு" in b["north"]
    # Idempotent on already-logical Unicode (JSON re-parse must not corrupt)
    b2 = X._parse_boundaries(
        "கிருஷ்ணாபுரம் தெற்கில் பிளாட் நம்பர் 18,, கிழக்கில் பிளாட் நம்பர் 20,, "
        "மேற்கில் 30அடி லேஅவுட் ரோடு,, வடக்கில் 30அடி லேஅவுட் ரோடு,"
    )
    assert b2["layout_family"] == "PREFIX_LABEL" and all(b2[s] for s in SIDES)


def test_trailing_paren_shorthand_parses_four_sides():
    """Doc 124/1987 style: landmark (கி), landmark (மே), …"""
    raw = (
        "சர்வே 142/3A நிர் ஸ்தலத்துக்கும் (கி), ஆருளப்பிள்ளை நிலத்துக்கும் "
        "சுப்பு போயன் நிலத்துக்கும் (மே), தென்வடல் ரோட்டுக்கும் (வ), "
        "பெரியகுளம் கண்மாய் நீர் பிடிப்புக்கும் எம் அகரமுத்து நிலத்துக்கும் (தெ)"
    )
    b = X._parse_boundaries(raw)
    assert b["layout_family"] == "SHORTHAND_TRAILING"
    assert all(b[s] for s in SIDES)
    assert "142/3A" in b["east"]
    assert "தென்வடல்" in b["north"]


@pytest.mark.parametrize("raw,expect", [
    # OCR typos: மேற்க்கில் / தெற்க்கில் (Doc 1198/1991 style)
    (
        "கிழக்கில் பிளாட் நெ 44, மேற்க்கில் பிளாட் நெ 46, தெற்க்கில் லே அவுட் ரோடு, வடக்கில் பிளாட் நெ 29",
        {"east": "பிளாட் நெ 44", "west": "பிளாட் நெ 46", "south": "லே அவுட் ரோடு", "north": "பிளாட் நெ 29"},
    ),
    # OCR typos: தெறகில் / வடககில் (Doc 4150/2011 style)
    (
        "கிழக்கில் பிளாட் நெம்பர் 63, மேற்கில் 30அடி லே அவுட் ரோடு,, தெறகில் 30அடி லே அவுட் ரோடு,, வடககில் பிளாட் நெம்பர் 61",
        {"east": "பிளாட் நெம்பர் 63", "west": "30அடி லே அவுட் ரோடு", "south": "30அடி லே அவுட் ரோடு", "north": "பிளாட் நெம்பர் 61"},
    ),
    # OCR typo கிழககில் (Doc 1575/2011 style)
    (
        "வடக்கில் 32 அடி அகலமுள்ள பொது பாதை, தெற்கில் நாயுடு வைகயறா மனை, கிழககில் பிளாட் எண்.24, மேற்கில் காலி மனை",
        {"north": "32 அடி அகலமுள்ள பொது பாதை", "south": "நாயுடு வைகயறா மனை", "east": "பிளாட் எண்.24", "west": "காலி மனை"},
    ),
    # English NORTH OF / SOUTH OF — EAST inside "EAST WEST ROAD" must not be a false label
    (
        "NORTH OF PLOT NO 74, SOUTH OF EAST WEST LAYOUT ROAD, EAST OF PLOT NO 49, WEST OF COMMON PATHWAY",
        {"south": "PLOT NO 74", "north": "EAST WEST LAYOUT ROAD", "west": "PLOT NO 49", "east": "COMMON PATHWAY"},
    ),
    # Unlabeled English preamble becomes the missing North (Doc 4010/2015 style)
    (
        "NEW T.S.NO 156/1A1B PRIVATE PROPERTY, SOUTH BY T.S.NO 156/1A3A PRIVATE PROPERTY, "
        "EAST BY T.S.NO 154 AND, WEST BY T.S.NO 157 TRICHY MADURAI MAIN ROAD",
        {
            "north": "NEW T.S.NO 156/1A1B PRIVATE PROPERTY",
            "south": "T.S.NO 156/1A3A PRIVATE PROPERTY",
            "east": "T.S.NO 154 AND",
            "west": "T.S.NO 157 TRICHY MADURAI MAIN ROAD",
        },
    ),
])
def test_parse_boundaries_ocr_typos_and_english_of_relative(raw, expect):
    b = X._parse_boundaries(raw)
    assert all(b[s] for s in SIDES)
    assert {s: b[s] for s in SIDES} == expect


def test_blank_south_on_certificate_is_not_invented():
    b = X._parse_boundaries("East: மனைஎண்64, West: மனைஎண்66, North: லேஅவுட்டு, South:")
    assert b["east"] and b["west"] and b["north"]
    assert not b["south"]


def test_on_the_east_english_prefix_four_sides():
    b = X._parse_boundaries(
        "On the East 30 feet layout road, On the west Plot No 17, "
        "On the South Plot No 24, On the North Plot No 22"
    )
    assert b["layout_family"] == "PREFIX_LABEL"
    assert b["east"] == "30 feet layout road"
    assert b["west"] == "Plot No 17"
    assert b["south"] == "Plot No 24"
    assert b["north"] == "Plot No 22"
    # "On the" must not leak into landmark text
    assert "On the" not in b["east"] and "On the" not in b["south"]


def test_clause_initial_english_cardinals_without_by_of():
    b = X._parse_boundaries(
        "NORTH LAYOUT ROAD, SOUTH PLOT NO 69, EAST PLOT NO 52, WEST PLOT NO 54"
    )
    assert all(b[s] for s in SIDES)
    assert b["north"] == "LAYOUT ROAD" and b["east"] == "PLOT NO 52"


def test_glued_direction_word_and_aforesaid_is_not_west():
    # 2436/2004 as printed: "...நிலத்திற்குவடக்கு" glued to the dative ending
    b = X._parse_boundaries("\u0b8e.\u0bc6\u0b95\u0bbe\u0b9f\u0bc1\u0baa\u0bcd\u0baa\u0bb5\u0bb0\u0bcd \u0ba8\u0bbf\u0bb2\u0ba4\u0bcd\u0ba4\u0bbf\u0bb1\u0bcd\u0b95\u0bc1\u0bb5\u0b9f\u0b95\u0bcd\u0b95\u0bc1, \u0bae\u0bc0\u0ba9\u0bbe\u0b9f\u0bcd\u0b9a\u0bbf \u0ba8\u0bbf\u0bb2\u0ba4\u0bcd\u0ba4\u0bbf\u0bb1\u0bcd\u0b95\u0bc1 \u0bc6\u0ba4\u0bb1\u0bcd\u0b95\u0bc1,\n\u0bc6\u0baa\u0bbe\u0ba4\u0bc1\u0baa\u0bbe\u0bc8\u0ba4\u0b95\u0bcd\u0b95\u0bc1 \u0bc7\u0bae\u0bb1\u0bcd\u0b95\u0bc1, \u0b9a\u0bbf\u0ba4\u0bae\u0bcd\u0baa\u0bb0\u0bae\u0bcd \u0ba8\u0bbf\u0bb2\u0ba4\u0bcd\u0ba4\u0bbf\u0bb1\u0bcd\u0b95\u0bc1 \u0b95\u0bbf\u0bb4\u0b95\u0bcd\u0b95\u0bc1")
    assert all(b[s] for s in SIDES)
    assert b["south"] == "எ.கொடுப்பவர் நிலத்திற்கு"
    # "மேற்படி" (aforesaid) is never a direction word (legacy order as printed)
    b2 = X._parse_boundaries("\u0bc7\u0bae\u0bb1\u0bcd\u0baa\u0b9f\u0bbf \u0bae\u0bc8\u0ba9\u0b95\u0bcd\u0b95\u0bc1 \u0bb5\u0b9f\u0b95\u0bcd\u0b95\u0bc1")
    assert b2["south"] == "மேற்படி மனைக்கு" and not b2["west"]


# ------------------------------------------------------------------ page-break split main rows
def test_registration_date_on_next_page_is_not_copied_from_execution(ledger):
    d = ledger["178/1997"]["registration_particulars"]["dates"]
    assert d == {"execution_date": "22-Jan-1997", "presentation_date": "22-Jan-1997", "registration_date": "24-Jan-1997"}


def test_parties_continued_on_next_page(ledger):
    e = ledger["5201/2003"]
    assert len(e["parties"]["claimants"]) == 5
    e2 = ledger["5604/2008"]
    assert len(e2["parties"]["executants"]) == 6 and len(e2["parties"]["claimants"]) == 6


def test_wrapped_organisation_name_is_one_party(ledger):
    ex = ledger["5201/2003"]["parties"]["executants"]
    assert len(ex) == 1 and "லிமிடெட்" in ex[0]["name"] and ex[0]["party_type"] == "ORGANIZATION"


def test_party_reference_suffix_and_unicode_order(ledger):
    p = ledger["4761/1975"]["parties"]["executants"][0]
    assert not p["name"][-1].isdigit() and p.get("party_ref") == "1"
    c = ledger["358/1976"]["parties"]["claimants"][0]
    assert c["name"] == "வெங்கடாசலம்"  # legacy "ெவங்கடாசலம் 1" -> standard order, ref stripped
    assert c["raw"].endswith("1")      # raw kept verbatim


# ------------------------------------------------------------------ registration particulars
def test_volume_and_page_split(ledger):
    r = ledger["4503/1980"]["registration_particulars"]
    assert (r["volume_no"], r["page_no"], r["vol_page_raw"]) == ("2729", "141", "2729, 141")
    assert ledger["5201/2003"]["registration_particulars"]["volume_no"] is None  # '-' on certificate


def test_document_remarks_captured(ledger):
    assert ledger["4503/1980"]["document_remarks"] == "volumeno:2415 pageno:105 5076/1974"


# ------------------------------------------------------------------ schedule identity
def test_street_and_door_split_across_rows(ledger):
    s = ledger["178/1997"]["schedules"][0]
    assert s["street"] == "INDIAN BANK COLONY(INCLUDING DAVID COLONY)"
    assert s["new_door_no"] == "27" and s["door_no"] == "27"


def test_field_labels_never_leak_into_values(ledger):
    s = ledger["5201/2003"]["schedules"][0]
    assert s["flat_no"] == "0" and s["new_door_no"] == "0" and s["old_door_no"] == "0"
    assert s["plot_no"] == "64"


def test_lettered_schedule_and_no_phantom_schedule(ledger):
    sch = ledger["5604/2008"]["schedules"]
    assert [x["schedule_id"] for x in sch] == ["Schedule B"]
    # boundary text names neighbour plots 74/76: never used as this schedule's plot number
    assert sch[0]["plot_no"] == ""


def test_multi_survey_list(ledger):
    sn = ledger["4503/1980"]["schedules"][0]["survey_number"]
    assert sn["subdivision"] == "2"
    assert sn["survey_list"] == [{"survey": "173", "subdivision": "2"}, {"survey": "173", "subdivision": "2T"}]
    assert X._parse_survey_dict("173/2, 7")["subdivision"] == "2, 7"  # unchanged legacy reading


# ------------------------------------------------------------------ PR citations
@pytest.mark.parametrize("raw,own,expect", [
    ("1873/ 78", "5201/2003", ["1873/1978"]),
    ("2209/ 5, 2978/ 71, 3580/ 4", "4201/2013", ["2209/2005", "2978/1971", "3580/2004"]),
    ("1151/ 15, 1405/ 10", "2528/2015", ["1151/2015", "1405/2010"]),
    ("5593/68/", "93/2018", ["5593/1968"]),
    ("0/ 1900", "561/1997", []),
    ("0/ 0", "1723/2001", []),
    ("5351/ 1973", "5154/1988", ["5351/1973"]),
])
def test_pr_abbreviated_years_and_placeholders(raw, own, expect):
    got = X._parse_pr_string(raw, exclude_doc_id=own)
    assert [d["formatted"] for d in got] == expect


def test_pr_short_year_from_page_split_row(ledger):
    assert [d["formatted"] for d in ledger["5201/2003"]["pr_lineage"]["pr_documents"]] == ["1873/1978"]
    assert ledger["5201/2003"]["pr_lineage"]["pr_documents"][0]["year_as_printed"] == "78"


# ------------------------------------------------------------------ helpers
@pytest.mark.parametrize("cell,expect", [
    ("1. ராமன்\n2. கிருஷ்ணன்", ["ராமன்", "கிருஷ்ணன்"]),
    ("1. ... கூட்டுறவு சங்கம்\nலிமிெடட்", ["... கூட்டுறவு சங்கம் லிமிெடட்"]),
    ("Kamalam", ["Kamalam"]),
    ("-", []),
])
def test_split_party_cell(cell, expect):
    assert X._split_party_cell(cell) == expect


def test_continuation_row_detection():
    assert X._is_continuation_row(["", "", "24-Jan-1997", "", "", "", ""])
    assert not X._is_continuation_row(["", "New Door No./புதிய கதவு எண்: 27", "", "", "", "", ""])
    assert not X._is_continuation_row(["கட்டணமில்லா ெதாைலேபசி எண்", "1800 102 5174"])


def test_property_type_keeps_wrapped_individual_house_subtype():
    """PDF wraps subtype onto the next line inside the same cell."""
    import pdfplumber

    page1 = [
        ["1", "9999/2024", "Sale", "01-Jan-2024\n01-Jan-2024\n01-Jan-2024",
         "1. Seller", "1. Buyer", "-"],
        ["Consideration Value/கைமாற்றுத் தொகை: -\nMarket Value/சந்தை மதிப்பு: Rs. 1,00,000/-",
         "", "", "", "", "", ""],
        [
            "Schedule 1 Details:\nProperty Type/சொத்தின் வகைப்பாடு: Plot with Building\n(Individual House)",
            "Village & Street/கிராமம் மற்றும் தெரு: Ward K, TEST ROAD",
            "Survey No-Extent/புல எண்-விஸ்தீர்ணம்: 7 - 1900.0 SQUARE FEET",
            "", "", "", "",
        ],
        [
            "Boundary Details: கிழக்கு : A\nமேற்கு : B\nவடக்கு : C\nதெற்கு : D",
            "Schedule Remarks/சொத்து விவரம் தொடர்பான குறிப்புரை: test remarks",
            "", "", "", "", "",
        ],
    ]

    class _Page:
        def __init__(self, rows):
            self.rows = rows

        def extract_tables(self):
            return [self.rows]

    class _Pdf:
        pages = [_Page(page1)]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    orig = pdfplumber.open
    pdfplumber.open = lambda p: _Pdf()
    try:
        entries = X._extract_survey_ec_entries("fake_pt.pdf", "Trichy Joint 1")
    finally:
        pdfplumber.open = orig

    assert len(entries) == 1
    pt = entries[0]["schedules"][0]["property_type"]
    assert "Plot with Building" in pt
    assert "(Individual House)" in pt


@pytest.mark.parametrize("raw,expect", [
    ("எச் டி எப் சி ேபங்க் லிமிெடட்", "எச் டி எப் சி பேங்க் லிமிடெட்"),
    ("ெரங்கநாதன்", "ரெங்கநாதன்"),
    ("குரு ேஹாட்டல்(முத.) ெரங்கநாதன்(முக.)", "குரு ஹோட்டல்(முத.) ரெங்கநாதன்(முக.)"),
])
def test_party_raw_and_name_normalize_tamil_garble(raw, expect):
    """Party raw must not keep orphaned vowel-sign garble (HTML uses raw||name)."""
    entry = X._format_party_entry(raw)
    assert entry["name"] == expect
    assert entry["raw"] == expect
    # Finalize re-normalizes even if repair_party_list kept a dirty raw.
    # Role tags like (முத.)/(முக.) may be stripped from name by repair_party_list — that is OK;
    # orphan vowel signs must be gone from both raw and name.
    finalized = X._finalize_entry({
        "ec_serial": "1",
        "registration_particulars": {"document_id": "1/2020", "dates": {}, "nature_of_deed": "Sale"},
        "parties": {"executants": [{"raw": raw, "name": raw}], "claimants": [{"raw": "Test", "name": "Test"}]},
        "schedules": [],
        "financials": {},
        "pr_lineage": {},
    })
    got_raw = finalized["parties"]["executants"][0]["raw"]
    got_name = finalized["parties"]["executants"][0]["name"]
    assert "ேப" not in got_raw and "ெர" not in got_raw and "ேஹ" not in got_raw
    assert "ேப" not in got_name and "ெர" not in got_name and "ேஹ" not in got_name
    assert "பேங்க்" in got_raw or "ரெங்கநாதன்" in got_raw or "ஹோட்டல்" in got_raw
    assert X.normalize_tamil_unicode(got_raw) == got_raw


def test_schedule_remarks_page_split_stitches_and_keeps_flat_door():
    """Synthetic two-page split mid-Schedule-Remarks: one contiguous field + identity enrich."""
    import pdfplumber

    page1 = [
        ["1", "8605/2022", "Sale", "01-Dec-2022\n01-Dec-2022\n01-Dec-2022",
         "1. Seller", "1. Buyer", "-"],
        ["Consideration Value/கைமாற்றுத் தொகை: -\nMarket Value/சந்தை மதிப்பு: Rs. 4,50,00,000/-",
         "", "", "", "", "", ""],
        ["Schedule 1 Details:", "Property Type/சொத்தின் வகைப்பாடு: Flats",
         "Village & Street/கிராமம் மற்றும் தெரு: Ward K, ALEXANDRIA ROAD",
         "Survey No-Extent/புல எண்-விஸ்தீர்ணம்: 7/3 - 380.0 SQUARE FEET", "", "", ""],
        ["Boundary Details: கிழக்கு : Path\nமேற்கு : Path\nவடக்கு : Road\nதெற்கு : Hotel",
         "Schedule Remarks/சொத்து விவரம் தொடர்பான குறிப்புரை: In which owner property in North block Sinthu Bairavi in which Flat No.4 at Ground Floor with share",
         "", "", "", "", ""],
    ]
    # Page 2: unlabelled continuation of the remarks cell (no new Entry / no new Schedule Remarks label)
    page2 = [
        ["and Door No.6A/10, UDS with easement rights. The property lies in Ward K.",
         "", "", "", "", "", ""],
    ]

    class _Page:
        def __init__(self, rows):
            self.rows = rows

        def extract_tables(self):
            return [self.rows]

    class _Pdf:
        def __init__(self):
            self.pages = [_Page(page1), _Page(page2)]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    orig = pdfplumber.open
    pdfplumber.open = lambda p: _Pdf()
    try:
        entries = X._extract_survey_ec_entries("fake_split.pdf", "Trichy Joint 1")
    finally:
        pdfplumber.open = orig

    assert len(entries) == 1
    e = entries[0]
    assert e["registration_particulars"]["document_id"] == "8605/2022"
    assert e["financials"]["market_value_raw"] == "Rs. 4,50,00,000/-"
    rem = e["schedules"][0]["schedule_remarks_full"]
    assert "Sinthu Bairavi" in rem
    assert "Flat No.4" in rem
    assert "Door No.6A/10" in rem
    assert rem.count("Schedule Remarks") == 0  # label not duplicated into body
    s = e["schedules"][0]
    assert s.get("flat_no") == "4"
    assert s.get("floor_no") == "G"
    assert s.get("door_no") == "6A/10" or s.get("new_door_no") == "6A/10"
    assert "Sinthu Bairavi" in (s.get("apartment_name") or "")
    assert e.get("source_page_end") == 2
