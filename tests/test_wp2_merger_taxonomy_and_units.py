"""WP-2 unit tests: unified deed-nature taxonomy, ledger provenance, composite extent
parsing with shared TN Land Lens constants, and Engine B REST / fullwidth PDF audit.

Strictly offline — zero live portal or network calls.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import List

import pytest

ROOT = Path(__file__).resolve().parent.parent
ENGINES_DIR = ROOT / "engines"
ENGINE_B = ENGINES_DIR / "engine_b"
ENGINE_C = ENGINES_DIR / "engine_c"
for p in (str(ROOT), str(ENGINES_DIR), str(ENGINE_B), str(ENGINE_C)):
    if p not in sys.path:
        sys.path.insert(0, p)

from engines.pdf_deterministic_extractor import PDFDeterministicExtractor  # noqa: E402
from engines.engine_b.ec_master_merger import ECMasterMerger, AdverseRiskLevel  # noqa: E402
from engines.engine_b import ec_final_output  # noqa: E402
from engines.engine_c import ec_property_tracer as T  # noqa: E402
from engines.engine_c.title_scrutiny_engine import TitleScrutinyEngine  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers: synthetic multi-page authentic-looking survey EC PDF (offline)
# ---------------------------------------------------------------------------

def _sample_two_page_survey_ec(dest: Path) -> Path:
    """Create a 2-page TNREGINET-shaped Survey EC PDF where entry 2 spans page 1 -> page 2."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.platypus import PageBreak, SimpleDocTemplate, Table, TableStyle

    dest.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(
        str(dest),
        pagesize=landscape(A4),
        leftMargin=20,
        rightMargin=20,
        topMargin=20,
        bottomMargin=20,
    )

    def _tbl(rows):
        t = Table(rows, colWidths=[35, 75, 110, 95, 145, 145, 75])
        t.setStyle(
            TableStyle(
                [
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.black),
                    ("FONTSIZE", (0, 0), (-1, -1), 7),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ]
            )
        )
        return t

    meta_table = Table(
        [
            ["S.R.O : Tiruchirappalli Joint 1", "Survey Details : 173/2"],
            ["Village : Thiruverumbur", "Search Period : 01-Jan-2010 - 31-Dec-2025"],
        ],
        colWidths=[340, 340],
    )
    meta_table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black), ("FONTSIZE", (0, 0), (-1, -1), 8)]))

    header_row = [
        "Sr. No./",
        "Document No.& Year",
        "Date of Execution & Date of Presentation",
        "Nature",
        "Name of Executant(s)",
        "Name of Claimant(s)",
        "Vol.No & Page.No",
    ]

    page1_rows = [
        header_row,
        [
            "1",
            "1001/2015",
            "10-Mar-2015\n10-Mar-2015\n10-Mar-2015",
            "Sale",
            "1. A. Kumar",
            "1. B. Raja",
            "100, 12",
        ],
        [
            "",
            "Consideration Value: Rs. 5,00,000/-",
            "Market Value: Rs. 5,00,000/-",
            "PR Number: 100/2005",
            "Schedule 1 Details:\nProperty Type: House Site\nProperty Extent: 1 Acre 20 Cents",
            "Village & Street: Thiruverumbur\nSurvey No: 173/2\nPlot No: 26",
            "",
        ],
        [
            "2",
            "2002/2020",
            "15-Jun-2020\n15-Jun-2020\n15-Jun-2020",
            "MODTD",
            "1. B. Raja",
            "1. State Bank",
            "205, 44",
        ],
    ]

    page2_rows = [
        header_row,
        [
            "",
            "Consideration Value: Rs. 3,00,000/-",
            "Market Value: Rs. 3,00,000/-",
            "PR Number: 1001/2015",
            "Schedule 1 Details:\nProperty Type: House Site\nProperty Extent: 2 Ground 400 Sq.ft",
            "Village & Street: Thiruverumbur\nSurvey No: 173/2\nPlot No: 26",
            "",
        ],
        [
            "3",
            "3003/2022",
            "20-Aug-2022\n20-Aug-2022\n20-Aug-2022",
            "Receipt",
            "1. State Bank",
            "1. B. Raja",
            "310, 88",
        ],
        [
            "",
            "Consideration Value: Rs. 3,00,000/-",
            "Market Value: Rs. 3,00,000/-",
            "PR Number: 2002/2020",
            "Schedule 1 Details:\nProperty Type: House Site\nProperty Extent: 2 Ground 400 Sq.ft",
            "Village & Street: Thiruverumbur\nSurvey No: 173/2\nPlot No: 26",
            "",
        ],
    ]

    doc.build([meta_table, _tbl(page1_rows), PageBreak(), _tbl(page2_rows)])
    return dest


# ---------------------------------------------------------------------------
# 1. Unified Deed-Nature Taxonomy (Engine B Merger == Engine C Tracer)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "nature_text,expected_cat",
    [
        ("Sale", "SALE"),
        ("Conveyance", "SALE"),
        ("கிரையம்", "SALE"),
        ("கிரய ஆவணம்", "SALE"),
        ("MODTD", "MORTGAGE"),
        ("Deposit of Title Deeds", "MORTGAGE"),
        ("அடமானம்", "MORTGAGE"),
        ("உரிமை ஆவண ஒப்படைப்பு", "MORTGAGE"),
        ("Receipt", "MORTGAGE_DISCHARGE"),
        ("Satisfaction of Mortgage", "MORTGAGE_DISCHARGE"),
        ("ரசீது", "MORTGAGE_DISCHARGE"),
        ("Court Attachment", "COURT_ORDER"),
        ("ஜப்தி உத்தரவு", "COURT_ORDER"),
        ("வில்லங்கக் குறிப்பு", "COURT_ORDER"),
        ("General Power of Attorney", "POWER_OF_ATTORNEY"),
        ("பொது அதிகாரம்", "POWER_OF_ATTORNEY"),
        ("Cancellation", "CANCELLATION"),
        ("ரத்து ஆவணம்", "CANCELLATION"),
        ("Rectification Deed", "RECTIFICATION"),
        ("பிழைத்திருத்த ஆவணம்", "RECTIFICATION"),
        ("Agreement of Sale", "AGREEMENT"),
        ("Release Deed", "RELEASE"),
    ],
)
def test_unified_nature_taxonomy_engine_b_and_c_agree(nature_text: str, expected_cat: str):
    assert T.classify_nature(nature_text) == expected_cat


def test_merger_uses_unified_taxonomy_and_exports_provenance(tmp_path: Path):
    pdf_path = _sample_two_page_survey_ec(tmp_path / "EC_Survey_173_2_01-Jan-2010_to_31-Dec-2025.pdf")
    ledger = ECMasterMerger.compile_from_pdf_list(
        pdf_paths=[str(pdf_path)],
        pr_lineage_deeds=[
            {
                "registration_particulars": {"document_id": "1001/2015"},
                "schedules": [{"plot_no": "26", "schedule_remarks_full": "Plot No. 26"}],
                "parties": {"executants": [{"name": "A. Kumar"}], "claimants": [{"name": "B. Raja"}]},
            }
        ],
        target_plot="26",
    )
    txns = {t["document_id"]: t for t in ledger["transactions"]}
    assert set(txns.keys()) == {"1001/2015", "2002/2020", "3003/2022"}

    # Nature taxonomy agreement between Engine B merger and Engine C tracer
    for doc_id, expected_cat in [
        ("1001/2015", "SALE"),
        ("2002/2020", "MORTGAGE"),
        ("3003/2022", "MORTGAGE_DISCHARGE"),
    ]:
        row = txns[doc_id]
        assert row["nature_category"] == expected_cat
        assert row["nature_category"] == T.classify_nature(
            row["registration_particulars"].get("nature_of_deed", ""),
            row.get("document_remarks", ""),
        )

    # Provenance propagation (ec_serial, source_page, source_page_end)
    assert str(txns["1001/2015"]["ec_serial"]) == "1"
    assert txns["1001/2015"]["source_page"] == 1
    assert txns["1001/2015"]["source_page_end"] == 1

    assert str(txns["2002/2020"]["ec_serial"]) == "2"
    assert txns["2002/2020"]["source_page"] == 1
    assert txns["2002/2020"]["source_page_end"] == 2

    assert str(txns["3003/2022"]["ec_serial"]) == "3"
    assert txns["3003/2022"]["source_page"] == 2
    assert txns["3003/2022"]["source_page_end"] == 2

    # Mortgage 2002/2020 discharged by 3003/2022 (PR Number 2002/2020)
    assert txns["2002/2020"]["disposition"] == "ENCUMBRANCE_MORTGAGE"
    assert txns["2002/2020"]["risk_level"] == AdverseRiskLevel.CLEAR
    assert txns["3003/2022"]["disposition"] == "STATUTORY_DISCHARGE_RECEIPT"
    assert ledger["unsatisfied_mortgages_count"] == 0


# ---------------------------------------------------------------------------
# 2. Shared Real-World Unit Constants & Composite Extent Parsing
# ---------------------------------------------------------------------------

def test_shared_unit_constants_match_tn_land_lens():
    assert T.SQM_PER_ACRE == pytest.approx(4046.8564224)
    assert T.SQFT_PER_ACRE == pytest.approx(43560.0)
    assert T.ACRES_PER_HECTARE == pytest.approx(2.4710538)
    assert T.SQFT_PER_CENT == pytest.approx(435.6)
    assert T.SQFT_PER_GROUND == pytest.approx(2400.0)
    assert T.SQFT_PER_KUZHI == pytest.approx(144.0)
    assert T.SQFT_PER_HECTARE == pytest.approx(43560.0 * 2.4710538)
    assert T.SQFT_PER_ARE == pytest.approx((43560.0 * 2.4710538) / 100.0)
    assert T.SQFT_PER_SQM == pytest.approx(43560.0 / 4046.8564224)

    # TitleScrutinyEngine shares exact constants from ec_property_tracer
    assert TitleScrutinyEngine.ACRE_TO_SQFT == T.SQFT_PER_ACRE
    assert TitleScrutinyEngine.CENT_TO_SQFT == T.SQFT_PER_CENT
    assert TitleScrutinyEngine.SQM_TO_SQFT == T.SQFT_PER_SQM
    assert TitleScrutinyEngine.KUZHI_TO_SQFT == T.SQFT_PER_KUZHI
    assert TitleScrutinyEngine.GROUND_TO_SQFT == T.SQFT_PER_GROUND
    assert TitleScrutinyEngine.HECTARE_TO_SQFT == T.SQFT_PER_HECTARE
    assert TitleScrutinyEngine.ARE_TO_SQFT == T.SQFT_PER_ARE


@pytest.mark.parametrize(
    "raw_extent,expected_sqft",
    [
        ("1 Acre 20 Cents", 43560.0 + 20 * 435.6),
        ("1 ஏக்கர் 20 சென்ட்", 43560.0 + 20 * 435.6),
        ("2 Ground 400 Sq.ft", 2 * 2400.0 + 400.0),
        ("0.45 Hectare", round(0.45 * T.SQFT_PER_HECTARE, 2)),
        ("0 Hectare 45 Are", round(45 * T.SQFT_PER_ARE, 2)),
        ("12 Ares", round(12 * T.SQFT_PER_ARE, 2)),
        ("12 ஏர்ஸ்", round(12 * T.SQFT_PER_ARE, 2)),
        ("3,205 Sq.ft", 3205.0),
        ("173/2 - 2520.0 SQUARE FEET", 2520.0),
        ("0.42 / ஏக்கர்", round(0.42 * 43560.0, 2)),
        ("100 Sq.m", round(100 * T.SQFT_PER_SQM, 2)),
        ("", 0.0),
        ("Nil", 0.0),
    ],
)
def test_composite_extent_parsing_across_tracer_scrutiny_and_extractor(raw_extent: str, expected_sqft: float):
    assert T.extent_sqft(raw_extent) == pytest.approx(expected_sqft, abs=0.05)
    assert TitleScrutinyEngine.normalize_extent_to_sqft(raw_extent) == pytest.approx(expected_sqft, abs=0.05)

    ext_dict = PDFDeterministicExtractor._parse_extent_dict(raw_extent)
    if expected_sqft == 0.0:
        assert ext_dict["sqft"] == 0.0
    else:
        assert ext_dict["sqft"] == pytest.approx(expected_sqft, abs=0.05)


def test_extent_sqft_repairs_stale_single_unit_dict_with_composite_raw():
    # Simulates an older cached JSON dict where sqft captured only "1 Acre"
    stale_dict = {"raw": "1 Acre 20 Cents", "sqft": 43560.0}
    assert T.extent_sqft(stale_dict) == pytest.approx(52272.0, abs=0.05)
    assert TitleScrutinyEngine.normalize_extent_to_sqft(stale_dict) == pytest.approx(52272.0, abs=0.05)


# ---------------------------------------------------------------------------
# 3. Engine B REST Audit & _fullwidth.pdf Guard in Merger + FINAL_OUTPUT
# ---------------------------------------------------------------------------

def test_merger_and_final_output_skip_fullwidth_and_reconcile_rest_windows(tmp_path: Path, monkeypatch):
    from ec_run_layout import ensure_run_layout

    run_dir = tmp_path / "run_20261203_120000_Doc_1579_2021_Trichy_Joint_1"
    layout = ensure_run_layout(str(run_dir))
    downloads = Path(layout["downloads"])
    trace_dir = Path(layout["trace"])

    official_pdf = _sample_two_page_survey_ec(
        downloads / "EC_REST_SRO1_01-Jan-2010_to_31-Dec-2025.pdf"
    )
    # Create a companion _fullwidth.pdf copy — must NOT be double-extracted or merged into Master PDF.
    fullwidth_pdf = _sample_two_page_survey_ec(
        downloads / "EC_REST_SRO1_01-Jan-2010_to_31-Dec-2025_fullwidth.pdf"
    )

    # Save 01_ec_search_matrix_plan.json with rest_ec (typical REST-only run without ec_query_plan.json)
    matrix_plan = {
        "ec_route": "rest",
        "as_on_date": "02-Dec-2026",
        "rest_ec": {
            "status": "OK",
            "reason": "",
            "skipped_villages": ["Thiruverumbur (Alias Spell)"],
            "fullwidth_paths": [str(fullwidth_pdf)],
            "queries": [
                {
                    "query_id": "UNION_SRO1",
                    "sro_name": "Tiruchirappalli Joint 1",
                    "sro_id": "20401",
                    "skipped_villages": ["Thiruverumbur (Alias Spell)"],
                    "status": "OK",
                    "reason": "",
                    "windows": [
                        {
                            "date_start": "01-Jan-1975",
                            "date_end": "31-Dec-2009",
                            "count": 0,
                            "status": "nil",
                            "pdf_saved": None,
                            "fullwidth_pdf": None,
                        },
                        {
                            "date_start": "01-Jan-2010",
                            "date_end": "31-Dec-2025",
                            "count": 3,
                            "status": "ok",
                            "pdf_saved": str(official_pdf),
                            "fullwidth_pdf": str(fullwidth_pdf),
                        },
                    ],
                }
            ],
        },
    }
    (trace_dir / "01_ec_search_matrix_plan.json").write_text(
        json.dumps(matrix_plan, indent=2), encoding="utf-8"
    )

    # Treat synthetic reportlab PDFs as authentic survey ECs for offline test
    monkeypatch.setattr(ec_final_output, "_authentic_survey_ec", lambda p: os.path.isfile(p))
    monkeypatch.setattr(ec_final_output, "_count_pdf_serials", lambda p: 3)

    certified = ec_final_output._list_certified_pdfs(str(run_dir))
    assert [os.path.basename(p) for p in certified] == [official_pdf.name]

    res = ec_final_output.write_final_output(str(run_dir), log_callback=lambda *_: None)
    assert res["success"] is True
    assert res["coverage"] == "COMPLETE"

    out_dir = Path(res["output_dir"])
    ledger_json = json.loads((out_dir / ec_final_output.LEDGER_JSON_NAME).read_text(encoding="utf-8"))
    recon_json = json.loads((out_dir / ec_final_output.RECON_JSON_NAME).read_text(encoding="utf-8"))

    # Merger skipped _fullwidth.pdf -> 3 unique entries, 0 duplicates removed
    assert ledger_json["total_unique_transactions"] == 3
    assert ledger_json["duplicates_removed"] == 0
    for tx in ledger_json["transactions"]:
        assert tx["nature_category"] in ("SALE", "MORTGAGE", "MORTGAGE_DISCHARGE")
        assert str(tx["ec_serial"]) in ("1", "2", "3")
        assert tx["source_page"] in (1, 2)
        assert tx["source_page_end"] in (1, 2)
        assert all(not s.endswith("_fullwidth.pdf") for s in (tx.get("source_pdfs") or []))

    # Reconciliation picked up REST windows + provenance
    assert recon_json["ec_route"] == "rest"
    assert recon_json["coverage"] == "COMPLETE"
    assert recon_json["totals"]["windows"] == 2
    assert recon_json["totals"]["certified_pdfs_merged"] == 1
    assert recon_json["rest_ec_summary"]["status"] == "OK"
    assert recon_json["rest_ec_summary"]["skipped_villages"] == ["Thiruverumbur (Alias Spell)"]
    assert recon_json["rest_ec_summary"]["fullwidth_pdfs"] == [fullwidth_pdf.name]

    win_by_start = {w["date_start"]: w for w in recon_json["windows"]}
    assert win_by_start["01-Jan-1975"]["status"] == "NIL_VERIFIED"
    assert win_by_start["01-Jan-2010"]["status"] == "MATCHED"
    assert win_by_start["01-Jan-2010"]["fullwidth_pdf"] == fullwidth_pdf.name
    assert win_by_start["01-Jan-2010"]["skipped_villages"] == ["Thiruverumbur (Alias Spell)"]
