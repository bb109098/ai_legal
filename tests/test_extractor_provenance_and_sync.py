"""WP-1 offline tests: single shared PDFDeterministicExtractor + page/serial provenance.

Zero network calls. Verifies:
1. engine_a, engine_b, engine_c shims re-export the exact same canonical class
   from ``engines/pdf_deterministic_extractor.py`` (no 3-copy drift).
2. Survey-EC extraction stamps ``ec_serial``, ``source_page``, and
   ``source_page_end`` accurately across single-page and page-break entries.
3. Document-wise EC extraction stamps ``ec_serial``, ``source_page``, and
   ``source_page_end``.
"""
from __future__ import annotations

import hashlib
import importlib
import os

import pytest
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Table, TableStyle
from reportlab.lib.styles import getSampleStyleSheet

from conftest import ROOT


def _build_table(rows):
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


def _make_multipage_survey_ec_pdf(path: str) -> None:
    """Create a 2-page Survey EC PDF where entry 2 spans page 1 -> page 2."""
    styles = getSampleStyleSheet()
    doc = SimpleDocTemplate(path, pagesize=landscape(A4), leftMargin=20, rightMargin=20, topMargin=20, bottomMargin=20)

    meta_table = Table(
        [
            ["S.R.O : Trichy Joint 1", "Survey Details : 173/2H"],
            ["Village : K.Abishekapuram", "Search Period : 01-Jan-1975 - 01-Dec-2026"],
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
        # Entry 1: fully on page 1
        [
            "1",
            "100/2010",
            "01-Jan-2010\n01-Jan-2010\n02-Jan-2010",
            "Conveyance",
            "1. A. Kumar",
            "1. B. Devi",
            "100, 12",
        ],
        [
            "",
            "Consideration Value: Rs. 5,00,000/-",
            "Market Value: Rs. 5,00,000/-",
            "PR Number: 50/1995",
            "Schedule 1 Details:\nProperty Type: Plot\nProperty Extent: 1200 Sq.ft",
            "Village & Street: K.Abishekapuram, Main Rd\nSurvey No: 173/2H\nPlot No: 26",
            "",
        ],
        # Entry 2: starts on page 1, schedule continues on page 2
        [
            "2",
            "205/2015",
            "10-May-2015\n10-May-2015\n11-May-2015",
            "Deposit of Title Deeds",
            "1. B. Devi",
            "1. State Bank of India",
            "205, 44",
        ],
    ]

    page2_rows = [
        header_row,
        # Continuation of Entry 2 on page 2
        [
            "",
            "Consideration Value: Rs. 10,00,000/-",
            "Market Value: Rs. 10,00,000/-",
            "PR Number: 100/2010",
            "Schedule 1 Details:\nProperty Type: Plot\nProperty Extent: 1200 Sq.ft",
            "Village & Street: K.Abishekapuram, Main Rd\nSurvey No: 173/2H\nPlot No: 26",
            "",
        ],
        # Entry 3: fully on page 2
        [
            "3",
            "310/2021",
            "20-Jun-2021\n20-Jun-2021\n21-Jun-2021",
            "Receipt",
            "1. State Bank of India",
            "1. B. Devi",
            "310, 99",
        ],
        [
            "",
            "Consideration Value: Rs. 10,00,000/-",
            "Market Value: -",
            "PR Number: 205/2015",
            "Schedule 1 Details:\nProperty Type: Plot\nProperty Extent: 1200 Sq.ft",
            "Village & Street: K.Abishekapuram, Main Rd\nSurvey No: 173/2H\nPlot No: 26",
            "",
        ],
    ]

    story = [
        Paragraph("Certificate of Encumbrance on Property", styles["Heading4"]),
        meta_table,
        _build_table(page1_rows),
        PageBreak(),
        _build_table(page2_rows),
    ]
    doc.build(story)


def _make_docwise_ec_pdf(path: str) -> None:
    """Create a 2-page standalone document-wise EC PDF."""
    styles = getSampleStyleSheet()
    doc = SimpleDocTemplate(path, pagesize=landscape(A4), leftMargin=20, rightMargin=20, topMargin=20, bottomMargin=20)
    header_row = [
        "Sr. No.",
        "Document No.& Year",
        "Date of Execution & Date of Presentation",
        "Nature",
        "Name of Executant(s)",
        "Name of Claimant(s)",
        "Vol.No & Page.No",
    ]
    t = _build_table(
        [
            header_row,
            [
                "1",
                "1579/2021",
                "15-Mar-2021\n15-Mar-2021\n16-Mar-2021",
                "Conveyance",
                "1. S. Raman",
                "1. R. Karthik",
                "512, 88",
            ],
        ]
    )
    story = [
        Paragraph("Certificate of Encumbrance on Property", styles["Heading4"]),
        Paragraph("Document No.& Year: 1579/2021", styles["Normal"]),
        t,
        Paragraph("Consideration Value: Rs. 15,00,000/-", styles["Normal"]),
        Paragraph("PR Number: 2776/1983", styles["Normal"]),
        PageBreak(),
        Paragraph("Schedule 1 Details:", styles["Normal"]),
        Paragraph("Property Type: Plot", styles["Normal"]),
        Paragraph("Property Extent: 2400 Sq.ft", styles["Normal"]),
        Paragraph("Village & Street: K.Abishekapuram, 2nd Cross", styles["Normal"]),
        Paragraph("Survey No: 173/2H", styles["Normal"]),
        Paragraph("Plot No: 26", styles["Normal"]),
    ]
    doc.build(story)


def test_single_shared_extractor_import_identity_and_shims():
    canonical_mod = importlib.import_module("engines.pdf_deterministic_extractor")
    mod_a = importlib.import_module("engines.engine_a.pdf_deterministic_extractor")
    mod_b = importlib.import_module("engines.engine_b.pdf_deterministic_extractor")
    mod_c = importlib.import_module("engines.engine_c.pdf_deterministic_extractor")
    bare_mod = importlib.import_module("pdf_deterministic_extractor")

    cls_canonical = canonical_mod.PDFDeterministicExtractor
    assert mod_a.PDFDeterministicExtractor is cls_canonical
    assert mod_b.PDFDeterministicExtractor is cls_canonical
    assert mod_c.PDFDeterministicExtractor is cls_canonical
    assert bare_mod.PDFDeterministicExtractor is cls_canonical

    shim_paths = [
        os.path.join(ROOT, "engines", e, "pdf_deterministic_extractor.py")
        for e in ("engine_a", "engine_b", "engine_c")
    ]
    digests = set()
    for p in shim_paths:
        raw = open(p, "rb").read()
        assert len(raw) < 2048, f"Expected thin shim at {p}, got {len(raw)} bytes"
        digests.add(hashlib.sha256(raw).hexdigest())
    assert len(digests) == 1


def test_survey_ec_stamps_ec_serial_and_source_page_span(tmp_path):
    from engines.pdf_deterministic_extractor import PDFDeterministicExtractor

    pdf_path = str(tmp_path / "survey_ec_2pages.pdf")
    _make_multipage_survey_ec_pdf(pdf_path)

    res = PDFDeterministicExtractor.extract_from_pdf(pdf_path, fallback_sro="Trichy Joint 1")
    assert res["success"], res.get("error")
    entries = res["entries"]
    assert len(entries) == 3

    by_id = {e["registration_particulars"]["document_id"]: e for e in entries}

    e1 = by_id["100/2010"]
    assert e1["ec_serial"] == "1"
    assert e1["registration_particulars"]["serial_no"] == "1"
    assert e1["source_page"] == 1
    assert e1["source_page_end"] == 1

    e2 = by_id["205/2015"]
    assert e2["ec_serial"] == "2"
    assert e2["registration_particulars"]["serial_no"] == "2"
    assert e2["source_page"] == 1
    assert e2["source_page_end"] == 2

    e3 = by_id["310/2021"]
    assert e3["ec_serial"] == "3"
    assert e3["registration_particulars"]["serial_no"] == "3"
    assert e3["source_page"] == 2
    assert e3["source_page_end"] == 2


def test_docwise_ec_stamps_ec_serial_and_source_page_span(tmp_path):
    from engines.pdf_deterministic_extractor import PDFDeterministicExtractor

    pdf_path = str(tmp_path / "docwise_1579_2021.pdf")
    _make_docwise_ec_pdf(pdf_path)

    res = PDFDeterministicExtractor.extract_from_pdf(pdf_path, "1579", "2021", "Trichy Joint 1")
    assert res["success"], res.get("error")
    assert len(res["entries"]) == 1
    ent = res["entries"][0]
    assert ent["ec_serial"] == "1"
    assert ent["registration_particulars"]["serial_no"] == "1"
    assert ent["source_page"] == 1
    assert ent["source_page_end"] == 2
