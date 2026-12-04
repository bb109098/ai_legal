"""Urban TSLR PDF reader. Synthetic tables only; a real PDF is used only if one exists locally."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
for p in (REPO, REPO / "engines" / "engine_r"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from engines.engine_r.nilam_tslr_parse import (  # noqa: E402
    MISMATCH,
    VERIFIED,
    VERIFIED_WITHOUT_WARD_NAME,
    parse_nilam_tslr_pdf,
    parse_tslr_tables,
    verify_tslr_header,
)

HEADER_ROW = ["District: Chennai", "Taluk: Egmore\nNorth", "Town:Chennai City\nCorp. -Test Zone",
              "Ward: AB EXAMPLE NAGAR (P)", "Block: 0007"]


def _row(survey="21", sub="0", old="55-1B", owners="1.Alpha Kumar\nson of Beta\n2.Gamma Devi", ha="0", are="3", sqm="12.5"):
    return ["1", "Test Street", survey, sub, old, "9", "Ryotwari", "Dry", "", "-", "8-4", "18", "Rs 0.30",
            ha, are, sqm, "-", "0.00", "", owners, "House", "TR.NO/2020/\n0001"]


TABLES = [[HEADER_ROW], [["", None], _row()], [["Certified that the above is a true extract"]]]
TEXT = ("DIGITAL SIGNATURE : 01-02-2024 at 10:00\nDesignation : Settlement Tahsildar\n"
        "The certificate was printed on 04-12-2026 at 13:51:22 hrs.")
NAMES = {"district": "Chennai", "taluk": "Egmore North", "town": "Chennai City Corp. -Test Zone"}
CODES = {"block": "0007", "surveyno": "21", "subdivno": "0"}


def test_header_row_and_certificate_meta_are_read():
    out = parse_tslr_tables(TABLES, TEXT)
    assert out["ok"]
    assert out["header"] == {"district": "Chennai", "taluk": "Egmore North", "town": "Chennai City Corp. -Test Zone",
                             "ward": "AB EXAMPLE NAGAR (P)", "block": "0007"}
    assert out["certificate"] == {"digital_signature_date": "01-02-2024", "signed_by_designation": "Settlement Tahsildar",
                                  "printed_on": "04-12-2026 at 13:51:22"}


def test_record_has_owners_old_survey_and_summed_extent():
    rec = parse_tslr_tables(TABLES, TEXT)["records"][0]
    assert rec["record_type"] == "TSLR_EXTRACT" and rec["tenure_regime"] == "URBAN_TSLR"
    assert rec["source_channel"] == "NILAM_TSLR_PDF"
    assert rec["pattadars"] == ["Alpha Kumar son of Beta", "Gamma Devi"]
    assert rec["old_survey_numbers"] == ["55/1B"]
    assert rec["urban_tslr"]["block"] == "0007" and rec["urban_tslr"]["ts_no"] == "21"
    assert rec["extent"]["total_sq_meters"] == pytest.approx(312.5)
    assert rec["extent"]["extent_sqft"] == pytest.approx(312.5 * 10.763910416709722, abs=0.01)
    assert rec["patta_no"] is None, "the door number column is not a patta number"
    assert rec["record_found"] is True


def test_unexpected_column_count_is_reported_not_guessed():
    bad = [[HEADER_ROW], [_row()[:-1]]]
    out = parse_tslr_tables(bad, TEXT)
    assert not out["ok"] and out["reason"] == "UNEXPECTED_COLUMN_COUNT" and out["records"] == []


def test_no_table_means_not_a_tslr():
    out = parse_tslr_tables([[["nothing"]]], "")
    assert not out["ok"] and out["reason"] == "NOT_A_TSLR_TABLE"


def test_verify_header_statuses():
    parsed = parse_tslr_tables(TABLES, TEXT)
    assert verify_tslr_header(parsed, names=NAMES, codes=CODES)["status"] == VERIFIED_WITHOUT_WARD_NAME
    assert verify_tslr_header(parsed, names=dict(NAMES, ward="AB Example Nagar"), codes=CODES)["status"] == VERIFIED
    wrong_block = verify_tslr_header(parsed, names=NAMES, codes=dict(CODES, block="0008"))
    assert wrong_block["status"] == MISMATCH and "block" in wrong_block["mismatches"][0]
    wrong_survey = verify_tslr_header(parsed, names=NAMES, codes=dict(CODES, surveyno="22"))
    assert wrong_survey["status"] == MISMATCH
    wrong_taluk = verify_tslr_header(parsed, names=dict(NAMES, taluk="Somewhere Else"), codes=CODES)
    assert wrong_taluk["status"] == MISMATCH
    assert verify_tslr_header({"ok": False, "reason": "X"})["status"] == MISMATCH


def test_verify_treats_unset_subdivision_as_zero_and_survey_as_numbers():
    parsed = parse_tslr_tables([[HEADER_ROW], [_row(survey="021")]], TEXT)
    assert verify_tslr_header(parsed, names=NAMES, codes=CODES)["status"] == VERIFIED_WITHOUT_WARD_NAME


LOCAL_SAMPLE = os.environ.get(
    "AI_LEGAL_TSLR_SAMPLE_PDF",
    r"D:\ai_legal_clean\output\nilam_tslr_probe_20261204_135122\TslrExtractMobile_15_01_002_017_0014_13_0.pdf",
)


@pytest.mark.skipif(not os.path.isfile(LOCAL_SAMPLE), reason="local real sample PDF not present (it is never committed)")
def test_real_sample_if_present_locally():
    out = parse_nilam_tslr_pdf(LOCAL_SAMPLE)
    assert out["ok"] and len(out["records"]) == 1
    rec = out["records"][0]
    assert rec["urban_tslr"]["block"] == "0014" and rec["urban_tslr"]["ts_no"] == "13"
    assert rec["old_survey_numbers"] == ["173/2H"]
    assert rec["extent"]["total_sq_meters"] == pytest.approx(225.0)
    assert rec["pattadars"], "owner names were read"
    names = {"district": "Tiruchirappalli", "taluk": "Tiruchirappalli West", "town": "Tiruchirappalli City Corp. -Ponmalai Zone",
             "ward": "AG K. ABISHEKAPURAM (P)"}
    codes = {"block": "0014", "surveyno": "13", "subdivno": "0"}
    assert verify_tslr_header(out, names=names, codes=codes)["status"] == VERIFIED


def test_synthetic_pdf_with_ruled_tables_is_read(tmp_path):
    reportlab = pytest.importorskip("reportlab")
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import landscape, A3
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
    from reportlab.lib.styles import getSampleStyleSheet

    pdf = tmp_path / "synthetic.pdf"
    style = TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black), ("FONTSIZE", (0, 0), (-1, -1), 6)])
    head = Table([["District: Chennai", "Taluk: Egmore North", "Town: Chennai City Corp", "Ward: AB EXAMPLE NAGAR (P)", "Block: 0007"]], style=style)
    row = [c.replace("\n", " ") for c in _row()]
    data = Table([row], style=style)
    sty = getSampleStyleSheet()
    SimpleDocTemplate(str(pdf), pagesize=landscape(A3)).build([
        Paragraph("EXTRACT FROM THE TOWN SURVEY LAND REGISTER", sty["Title"]), head, Spacer(1, 12), data, Spacer(1, 12),
        Paragraph("The certificate was printed on 04-12-2026 at 13:51:22 hrs.", sty["Normal"]),
    ])
    out = parse_nilam_tslr_pdf(str(pdf))
    assert out["ok"], out
    assert out["header"]["block"] == "0007" and out["header"]["ward"] == "AB EXAMPLE NAGAR (P)"
    assert out["rows"][0]["survey_field"] == "21" and out["rows"][0]["old_survey"] == "55-1B"
    assert out["records"][0]["extent"]["total_sq_meters"] == pytest.approx(312.5)
    assert out["certificate"]["printed_on"] == "04-12-2026 at 13:51:22"


def test_parsed_record_runs_through_the_crosscheck_engine():
    from engines.engine_r import RevenueCrosscheckEngine, RevenueIdentityResolver

    header = ["District: Tiruchirappalli", "Taluk: Tiruchirappalli\nWest", "Town:Tiruchirappalli City\nCorp. -Ponmalai Zone",
              "Ward: AG K. ABISHEKAPURAM (P)", "Block: 0014"]
    tables = [[header], [_row(survey="13", old="173-2H", owners="1.Alpha Kumar\n2.Gamma Devi", are="2", sqm="25.0")]]
    rec = parse_tslr_tables(tables, TEXT)["records"][0]
    prof = RevenueIdentityResolver.resolve(
        target_property={"district": "Tiruchirappalli", "taluk": "Tiruchirappalli West", "survey_number": "173/2H",
                         "identity_fingerprint": {"surveys": [["173", "2H"]]}},
        root_entry={"schedules": [{"village": "K.Abishekapuram"}]},
    )
    res = RevenueCrosscheckEngine.verify(
        identity_profile=prof, revenue_records=[rec], deed_extent_sqft=2421.0, deed_extent_kind="LAND",
        current_owner_names=["Alpha Kumar"], prior_chain_parties=[],
    )
    assert res["records_confirmed_count"] == 1
    assert res["overall_identity_gate"] in ("CONFIRMED_EXACT", "CONFIRMED_PARENT_SURVEY")
    assert res["primary_evaluation"]["extent_check"]["status"] in ("EXTENT_MATCHED", "EXTENT_WITHIN_ROUNDING_TOLERANCE")


def test_revenue_file_entry_point_uses_the_table_reader(monkeypatch, tmp_path):
    import engines.engine_r.patta_document_parser as pdp
    import nilam_tslr_parse as ntp

    monkeypatch.setattr(ntp, "parse_nilam_tslr_pdf", lambda path: parse_tslr_tables(TABLES, TEXT, source_file="x.pdf"))
    pdf = tmp_path / "x.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    recs = pdp.parse_revenue_file(str(pdf))
    assert recs[0]["source_channel"] == "NILAM_TSLR_PDF" and recs[0]["source_file_sha256"]
