"""Identify a certified EC PDF against the window that was requested."""
from pathlib import Path

import pytest

from ec_pdf_identity import identify_ec_pdf, parse_ec_header

HEADER = """
GOVERNMENT OF TAMILNADU
REGISTRATION DEPARTMENT
Certificate of Encumbrance on Property
S.R.O /சா.ப.அ: Trichy Joint 1 Date / நாள்: 12-Nov-2026
Village /கிராமம்:Ward -AG (K.Abishekapuram),K-Abishekapuram Survey Details /சர்ேவ விவரம்: 173/2H
Data Availability Period for Village: K-Abishekapuram
Trichy Joint 1 Sub Registrar Office: From 01-Jan-1975 To 12-Nov-2026
Search Period /ேதடுதல் காலம்: - - -
Zone: Trichy District: Trichy S.R.O: Trichy Joint 1
4761/1975
Survey No./புல எண் : 173/2
"""

JOB02 = Path(
    "/workspace/uploads/run_1579_2021_221335/run_20261112_221335_Doc_1579_2021_Trichy_Joint_1"
    "/ec_engine_full_trace/downloaded_ec_pdfs"
    "/EC_JOB_02_MASTER_SRO_PRIMARY_Trichy_Joint_1_B01_Trichy_Joint_1_01-Jan-1975_to_12-Nov-2026.pdf"
)


def test_parse_header_fields():
    h = parse_ec_header(HEADER)
    assert "Trichy Joint 1" in h["sro"]
    assert any("Abishekapuram" in v for v in h["villages"])
    assert "173/2h" in h["surveys_header"] or "173/2H".lower() in [s.lower() for s in h["surveys_header"]]
    assert h["search_period"] is None  # blank "- - -" is not a date mismatch


def test_identity_accepts_matching_header_and_rejects_wrong_sro(tmp_path):
    # header_text only: skip serial count by omitting portal_count
    pdf = tmp_path / "dummy.pdf"
    pdf.write_bytes(b"%PDF-1.4 x")
    ok = identify_ec_pdf(
        str(pdf),
        sro_name="Trichy Joint 1",
        villages=["K-Abishekapuram", "Ward -AG (K.Abishekapuram)"],
        surveys=["173/2", "173/2H"],
        date_start="01-Jan-1975",
        date_end="12-Nov-2026",
        header_text=HEADER,
    )
    assert "SRO" not in ok["mismatches"]
    assert "VILLAGE" not in ok["mismatches"]
    assert "SURVEY" not in ok["mismatches"]
    assert "DATE_RANGE" not in ok["mismatches"]

    bad = identify_ec_pdf(
        str(pdf),
        sro_name="Chennai South",
        villages=["K-Abishekapuram"],
        surveys=["173/2H"],
        header_text=HEADER,
    )
    assert bad["ok"] is False
    assert "SRO" in bad["mismatches"]


@pytest.mark.skipif(not JOB02.is_file(), reason="1579 Job 02 certificate is not on this machine")
def test_real_job02_certificate_matches_the_1579_window():
    info = identify_ec_pdf(
        str(JOB02),
        sro_name="Trichy Joint 1",
        villages=["K-Abishekapuram", "Ward -AG (K.Abishekapuram)"],
        surveys=["173/2", "173/2H"],
        date_start="01-Jan-1975",
        date_end="12-Nov-2026",
        portal_count=191,  # unique serials on this certificate (HTML count was 194)
    )
    # Header must match; serial count 191 vs a forced 191 is OK.
    assert "SRO" not in info["mismatches"]
    assert "VILLAGE" not in info["mismatches"]
    assert "SURVEY" not in info["mismatches"]
    assert info["serials"] is not None
    assert info["serials"]["unique"] == 191
    # A count that matches neither unique serials nor property rows is still a mismatch:
    mismatch = identify_ec_pdf(
        str(JOB02),
        sro_name="Trichy Joint 1",
        villages=["K-Abishekapuram"],
        surveys=["173/2"],
        portal_count=200,
    )
    assert "COUNT" in mismatch["mismatches"]
    # Portal count equal to unique serials still certifies (rows-OR-unique rule).
    by_unique = identify_ec_pdf(
        str(JOB02),
        sro_name="Trichy Joint 1",
        villages=["K-Abishekapuram"],
        surveys=["173/2"],
        portal_count=191,
    )
    assert "COUNT" not in by_unique["mismatches"]


def test_count_passes_when_portal_matches_property_rows_or_unique(monkeypatch, tmp_path):
    """A deed listed once per survey row: 134 property rows, 101 unique, portal 134."""
    pdf = tmp_path / "mirror.pdf"
    pdf.write_bytes(b"%PDF-1.4 x")

    def fake_serials(_path):
        return {"unique": 101, "rows": 101, "property_rows": 134}

    monkeypatch.setattr("ec_pdf_identity.count_pdf_serials", fake_serials)

    info = identify_ec_pdf(
        str(pdf),
        sro_name="Trichy Joint 1",
        villages=["K-Abishekapuram", "Ward -AG (K.Abishekapuram)"],
        surveys=["173/2", "173/2H"],
        date_start="01-Nov-2005",
        date_end="30-Nov-2026",
        portal_count=134,
        header_text=HEADER,
    )
    assert "COUNT" not in info["mismatches"], info
    assert info["serials"]["property_rows"] == 134
    assert info["serials"]["unique"] == 101

    miss = identify_ec_pdf(
        str(pdf),
        portal_count=200,
        header_text=HEADER,
    )
    assert "COUNT" in miss["mismatches"]
