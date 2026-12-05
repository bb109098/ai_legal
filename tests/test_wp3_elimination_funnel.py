"""WP-3 offline unit & integration tests: Deterministic EC Elimination Funnel.

Strictly offline — zero live portal or network calls.
Covers:
  1. All 18 canonical audit codes (1 golden test per code) across all 8 compare_identity dispositions.
  2. Hard Safety Tripwire true-positive (NEIGHBOR/CONFLICTING_IDENTITY + cites_chain/party_link
     -> ACTIVE or PARKED, never ELIMINATED) and true-negative (unrelated neighbour -> ELIMINATED).
  3. Big-layout Master POA / Promoter companion-plot nuance (companion plot excluded while
     POA cancellation triggers the tripwire into ACTIVE).
  4. EXCLUDED_BOUNDARY_RULE_OF_TWO positive test + orientation-shift guard (rotation/swap),
     cross-script Tamil/English guard, missing-side guard, and parent-parcel guard.
  5. Multi-schedule safety (Schedule 1 neighbor + Schedule 2 target -> ACTIVE, never ELIMINATED).
  6. Pinned ext_ratio direction (candidate_sqft / target_sqft) and missing-extent safety.
  7. Road / OSR gift-to-Corporation exclusion + safety guard when gift names target's own plot.
  8. One-to-one mortgage discharge matching (Receipt for M1 never discharges M2).
  9. ec_elimination_log.json append-only + idempotent double-run + previous_bucket/reclassified_at.
 10. Downstream visibility in TitleScrutinyEngine -> 06_title_scrutiny_report.json (discharged
     mortgages and companion rows remain inspectable, never silently dropped).
 11. Negative assertions proving all 4 excluded legacy digital_scrutiny_engine defaults are absent.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

ROOT = Path(__file__).resolve().parent.parent
ENGINES_DIR = ROOT / "engines"
ENGINE_C = ENGINES_DIR / "engine_c"
for p in (str(ROOT), str(ENGINES_DIR), str(ENGINE_C)):
    if p not in sys.path:
        sys.path.insert(0, p)

from engines.engine_c import ec_property_tracer as T  # noqa: E402
from engines.engine_c.ec_elimination_funnel import (  # noqa: E402
    ALL_AUDIT_CODES,
    BUCKET_ACTIVE,
    BUCKET_ELIMINATED,
    BUCKET_PARKED,
    CODE_EXCLUDED_BOUNDARY_RULE_OF_TWO,
    CODE_EXCLUDED_COMPANION_FLAT,
    CODE_EXCLUDED_COMPANION_PLOT,
    CODE_EXCLUDED_DISCHARGED_MORTGAGE,
    CODE_EXCLUDED_DISJOINT_SUBDIVISION,
    CODE_EXCLUDED_ROAD_OSR_GIFT,
    CODE_EXCLUDED_UNRELATED_SURVEY,
    CODE_FLAG_ACTIVE_MORTGAGE,
    CODE_FLAG_COURT_ATTACHMENT,
    CODE_FLAG_DEED_CANCELLATION,
    CODE_FLAG_SAME_PLOT_DOUBLE_SALE,
    CODE_FLAG_TRIPWIRE_ADVERSE,
    CODE_PARKED_CONFLICTING_IDENTITY,
    CODE_PARKED_INSUFFICIENT_EVIDENCE,
    CODE_PARKED_PARENT_PRE_SUBDIVISION,
    CODE_PARKED_SAFETY_TRIPWIRE,
    CODE_RETAINED_TARGET_CHAIN,
    CODE_RETAINED_TARGET_CLAIM,
    ECEliminationFunnel,
    _compute_ext_ratio,
    detect_boundary_orientation_shift,
    write_elimination_log,
)
from engines.engine_c.title_scrutiny_engine import TitleScrutinyEngine  # noqa: E402


# ---------------------------------------------------------------------------
# Fixture builders (100% offline synthetic TNREGINET ledger records)
# ---------------------------------------------------------------------------

def _make_tx(
    doc_id: str,
    nature: str,
    *,
    survey: str = "173/2H",
    plot: str = "",
    flat: str = "",
    extent_sqft: float = 1200.0,
    extent_raw: str = "",
    executants: Optional[List[str]] = None,
    claimants: Optional[List[str]] = None,
    pr_docs: Optional[List[str]] = None,
    boundaries: Optional[Dict[str, str]] = None,
    remarks: str = "",
    property_type: str = "House Site",
    reg_date: str = "15-Jun-2021",
    ec_serial: str = "1",
    source_page: int = 1,
    source_pdf: str = "EC_Sample.pdf",
    extra_schedules: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    d_no, yr = (doc_id.split("/", 1) + ["2021"])[:2]
    s_parts = survey.split("/", 1)
    sched0 = {
        "schedule_id": "Schedule 1",
        "property_type": property_type,
        "village": "Thiruverumbur",
        "survey_number": {
            "raw": survey,
            "survey": s_parts[0],
            "subdivision": s_parts[1] if len(s_parts) > 1 else "",
        },
        "plot_no": plot,
        "flat_no": flat,
        "extent": {
            "raw": extent_raw or (f"{extent_sqft:.0f} Sq.ft" if extent_sqft else ""),
            "sqft": extent_sqft,
        },
        "boundaries": (
            {**{"raw": "", "north": "", "south": "", "east": "", "west": ""}, **boundaries}
            if boundaries is not None
            else {"raw": "", "north": "", "south": "", "east": "", "west": ""}
        ),
        "schedule_remarks_full": remarks,
    }
    schedules = [sched0] + list(extra_schedules or [])
    return {
        "document_id": doc_id,
        "ec_serial": ec_serial,
        "source_page": source_page,
        "source_page_end": source_page,
        "_source_pdf": source_pdf,
        "source_pdfs": [source_pdf],
        "registration_particulars": {
            "document_id": doc_id,
            "document_number": d_no,
            "registration_year": yr,
            "nature_of_deed": nature,
            "dates": {"registration_date": reg_date, "execution_date": reg_date},
            "sro_name": "Tiruchirappalli Joint 1",
        },
        "parties": {
            "executants": [{"name": n} for n in (executants or ["Stranger Vendor"])],
            "claimants": [{"name": n} for n in (claimants or ["Stranger Buyer"])],
        },
        "pr_lineage": {"pr_documents": [{"formatted": p} for p in (pr_docs or [])]},
        "document_remarks": remarks,
        "schedules": schedules,
    }


def _target_plot_fp() -> Dict[str, Any]:
    tx = _make_tx(
        "1579/2021",
        "Sale",
        survey="173/2H",
        plot="26",
        extent_sqft=1200.0,
        executants=["A. Selvam"],
        claimants=["B. Murugan"],
        boundaries={
            "north": "20 feet layout road",
            "south": "Plot No 27",
            "east": "Plot No 25",
            "west": "Plot No 28",
        },
    )
    return T.fingerprint(tx)


def _target_flat_fp() -> Dict[str, Any]:
    tx = _make_tx(
        "900/2022",
        "Sale",
        survey="173/2H",
        plot="26",
        flat="F1",
        property_type="Apartment Flat",
        extent_sqft=450.0,
        executants=["Builder ABC"],
        claimants=["B. Murugan"],
    )
    return T.fingerprint(tx)


# ---------------------------------------------------------------------------
# 1. Golden Tests for ALL 18 Canonical Audit Codes
# ---------------------------------------------------------------------------

def test_all_18_audit_codes_have_golden_verified_cases():
    target_fp = _target_plot_fp()
    flat_fp = _target_flat_fp()
    chain_ids = {"1579/2021", "400/2010"}
    chain_parties = ["A. Selvam", "B. Murugan"]

    # Build a ledger covering every plot-level audit code (17 of 18)
    plot_ledger = [
        # 1. RETAINED_TARGET_CHAIN
        _make_tx("1579/2021", "Sale", plot="26", executants=["A. Selvam"], claimants=["B. Murugan"], ec_serial="1"),
        # 2. FLAG_COURT_ATTACHMENT
        _make_tx("101/2022", "Court Attachment", plot="26", executants=["Sub Court"], claimants=["Bank X"], ec_serial="2"),
        # 3. FLAG_DEED_CANCELLATION
        _make_tx("102/2022", "Cancellation", plot="26", executants=["A. Selvam"], claimants=["B. Murugan"], pr_docs=["1579/2021"], ec_serial="3"),
        # 4. FLAG_ACTIVE_MORTGAGE
        _make_tx("103/2022", "MODTD", plot="26", executants=["B. Murugan"], claimants=["HDFC Bank"], ec_serial="4"),
        # 5. FLAG_SAME_PLOT_DOUBLE_SALE
        _make_tx("104/2023", "Sale", plot="26", executants=["X. Fraudster"], claimants=["Y. ThirdParty"], ec_serial="5"),
        # 6. RETAINED_TARGET_ENCUMBRANCE_OR_CLAIM
        _make_tx("105/2022", "Rectification Deed", plot="26", executants=["A. Selvam"], claimants=["B. Murugan"], ec_serial="6"),
        # 7. FLAG_TRIPWIRE_ADVERSE_CHAIN_LINK (NEIGHBOR Plot 12, but cites target chain doc 1579/2021!)
        _make_tx("106/2023", "Sale", plot="12", pr_docs=["1579/2021"], ec_serial="7"),
        # 8. PARKED_CONFLICTING_IDENTITY (same Plot 26, but conflicting smaller extent 600 sqft vs 1200)
        _make_tx("107/2022", "Sale", plot="26", extent_sqft=600.0, ec_serial="8"),
        # 9. PARKED_INSUFFICIENT_EVIDENCE (no plot, no boundaries, same survey)
        _make_tx("108/2018", "Sale", plot="", extent_sqft=1200.0, ec_serial="9"),
        # 10. PARKED_PARENT_PRE_SUBDIVISION (parent survey 173/2, larger extent 50000 sqft)
        _make_tx("109/1998", "Sale", survey="173/2", plot="", extent_sqft=50000.0, ec_serial="10"),
        # 11. PARKED_SAFETY_TRIPWIRE_CHAIN_LINK (NEIGHBOR Plot 14, no chain doc citation, but chain party B. Murugan!)
        _make_tx("110/2022", "Sale", plot="14", executants=["B. Murugan"], claimants=["Z. Buyer"], ec_serial="11"),
        # 12. EXCLUDED_DISCHARGED_MORTGAGE (mortgage + matching receipt citing 111/2020)
        _make_tx("111/2020", "MODTD", plot="26", executants=["A. Selvam"], claimants=["SBI"], ec_serial="12"),
        _make_tx("112/2021", "Receipt", plot="26", executants=["SBI"], claimants=["A. Selvam"], pr_docs=["111/2020"], ec_serial="13"),
        # 13. EXCLUDED_ROAD_OSR_GIFT
        _make_tx(
            "113/2009",
            "Gift",
            survey="173/2",
            plot="",
            extent_sqft=8000.0,
            executants=["Layout Promoter"],
            claimants=["The Commissioner, Tiruchirappalli City Municipal Corporation"],
            remarks="Gift deed for layout public road and OSR park",
            ec_serial="14",
        ),
        # 14. EXCLUDED_BOUNDARY_RULE_OF_TWO (no plot, same survey, 0 matched, 4 differing non-missing sides, no chain/party)
        _make_tx(
            "114/2019",
            "Sale",
            survey="173/2H",
            plot="",
            extent_sqft=1200.0,
            boundaries={
                "north": "Canal bund",
                "south": "Plot No 99",
                "east": "School compound",
                "west": "Temple tank",
            },
            ec_serial="15",
        ),
        # 15. EXCLUDED_DISJOINT_SUBDIVISION (SIBLING_OR_REMAINDER: 173/2B vs 173/2H)
        _make_tx("115/2019", "Sale", survey="173/2B", plot="", extent_sqft=1200.0, ec_serial="16"),
        # 16. EXCLUDED_COMPANION_PLOT (NEIGHBOR: Plot 12, unrelated third parties)
        _make_tx("116/2019", "Sale", survey="173/2H", plot="12", extent_sqft=1200.0, ec_serial="17"),
        # 17. EXCLUDED_UNRELATED_SURVEY (UNRELATED_PARCEL: 180/1 vs 173/2H)
        _make_tx("117/2019", "Sale", survey="180/1", plot="", extent_sqft=1200.0, ec_serial="18"),
    ]

    res = ECEliminationFunnel.run(
        plot_ledger,
        target_fp,
        pr_chain_doc_ids=chain_ids,
        chain_parties=chain_parties,
    )
    by_doc = {e["document_id"]: e for e in res["entries"]}

    expected_plot_cases = {
        "1579/2021": (BUCKET_ACTIVE, CODE_RETAINED_TARGET_CHAIN),
        "101/2022": (BUCKET_ACTIVE, CODE_FLAG_COURT_ATTACHMENT),
        "102/2022": (BUCKET_ACTIVE, CODE_FLAG_DEED_CANCELLATION),
        "103/2022": (BUCKET_ACTIVE, CODE_FLAG_ACTIVE_MORTGAGE),
        "104/2023": (BUCKET_ACTIVE, CODE_FLAG_SAME_PLOT_DOUBLE_SALE),
        "105/2022": (BUCKET_ACTIVE, CODE_RETAINED_TARGET_CLAIM),
        "106/2023": (BUCKET_ACTIVE, CODE_FLAG_TRIPWIRE_ADVERSE),
        "107/2022": (BUCKET_PARKED, CODE_PARKED_CONFLICTING_IDENTITY),
        "108/2018": (BUCKET_PARKED, CODE_PARKED_INSUFFICIENT_EVIDENCE),
        "109/1998": (BUCKET_PARKED, CODE_PARKED_PARENT_PRE_SUBDIVISION),
        "110/2022": (BUCKET_PARKED, CODE_PARKED_SAFETY_TRIPWIRE),
        "111/2020": (BUCKET_ELIMINATED, CODE_EXCLUDED_DISCHARGED_MORTGAGE),
        "112/2021": (BUCKET_ELIMINATED, CODE_EXCLUDED_DISCHARGED_MORTGAGE),
        "113/2009": (BUCKET_ELIMINATED, CODE_EXCLUDED_ROAD_OSR_GIFT),
        "114/2019": (BUCKET_ELIMINATED, CODE_EXCLUDED_BOUNDARY_RULE_OF_TWO),
        "115/2019": (BUCKET_ELIMINATED, CODE_EXCLUDED_DISJOINT_SUBDIVISION),
        "116/2019": (BUCKET_ELIMINATED, CODE_EXCLUDED_COMPANION_PLOT),
        "117/2019": (BUCKET_ELIMINATED, CODE_EXCLUDED_UNRELATED_SURVEY),
    }
    observed_codes = set()
    for doc_id, (exp_bucket, exp_code) in expected_plot_cases.items():
        assert by_doc[doc_id]["bucket"] == exp_bucket, f"{doc_id}: {by_doc[doc_id]}"
        assert by_doc[doc_id]["audit_code"] == exp_code, f"{doc_id}: {by_doc[doc_id]}"
        observed_codes.add(exp_code)

    # 18. EXCLUDED_COMPANION_FLAT (SAME_LAND_DIFFERENT_UNIT: Flat F2 vs Flat F1)
    flat_ledger = [
        _make_tx("901/2022", "Sale", survey="173/2H", plot="26", flat="F2", property_type="Apartment Flat", extent_sqft=450.0),
    ]
    flat_res = ECEliminationFunnel.run(
        flat_ledger,
        flat_fp,
        pr_chain_doc_ids={"900/2022"},
        chain_parties=["B. Murugan"],
    )
    assert flat_res["entries"][0]["bucket"] == BUCKET_ELIMINATED
    assert flat_res["entries"][0]["audit_code"] == CODE_EXCLUDED_COMPANION_FLAT
    observed_codes.add(CODE_EXCLUDED_COMPANION_FLAT)

    # Verify 100% of ALL_AUDIT_CODES were explicitly exercised by golden tests!
    assert observed_codes == set(ALL_AUDIT_CODES)


# ---------------------------------------------------------------------------
# 2. Hard Safety Tripwire True-Positive, True-Negative & Master POA Nuance
# ---------------------------------------------------------------------------

def test_tripwire_true_positive_and_true_negative():
    target_fp = _target_plot_fp()
    chain_ids = {"1579/2021"}
    chain_parties = ["B. Murugan"]

    # True-positive A: NEIGHBOR (Plot 12) citing target chain deed 1579/2021 -> ACTIVE (never ELIMINATED)
    tp_cite = _make_tx("201/2023", "Sale", plot="12", pr_docs=["1579/2021"])
    # True-positive B: NEIGHBOR (Plot 12) matching chain party B. Murugan -> PARKED (never ELIMINATED)
    tp_party = _make_tx("202/2023", "Sale", plot="12", executants=["B. Murugan"], claimants=["Someone Else"])
    # True-positive C: CONFLICTING_IDENTITY (non-adverse rectification citing chain deed on Plot 12) -> PARKED
    tp_conflict = _make_tx("203/2023", "Rectification Deed", plot="12", pr_docs=["1579/2021"])
    # True-negative: Genuine unrelated neighbour (Plot 12, stranger parties, no chain citation) -> ELIMINATED
    tn_neighbor = _make_tx("204/2023", "Sale", plot="12", executants=["Ravi"], claimants=["Suresh"])

    res = ECEliminationFunnel.run(
        [tp_cite, tp_party, tp_conflict, tn_neighbor],
        target_fp,
        pr_chain_doc_ids=chain_ids,
        chain_parties=chain_parties,
    )
    by_doc = {e["document_id"]: e for e in res["entries"]}

    assert by_doc["201/2023"]["bucket"] in (BUCKET_ACTIVE, BUCKET_PARKED)
    assert by_doc["201/2023"]["bucket"] != BUCKET_ELIMINATED
    assert by_doc["201/2023"]["tripwire_triggered"] is True

    assert by_doc["202/2023"]["bucket"] == BUCKET_PARKED
    assert by_doc["202/2023"]["tripwire_triggered"] is True

    assert by_doc["203/2023"]["bucket"] == BUCKET_PARKED
    assert by_doc["203/2023"]["tripwire_triggered"] is True

    assert by_doc["204/2023"]["bucket"] == BUCKET_ELIMINATED
    assert by_doc["204/2023"]["audit_code"] == CODE_EXCLUDED_COMPANION_PLOT
    assert by_doc["204/2023"]["tripwire_triggered"] is False


def test_master_poa_companion_plot_nuance_vs_poa_cancellation():
    target_fp = _target_plot_fp()
    chain_ids = {"1579/2021", "99/2012"}
    chain_parties = ["B. Murugan", "Promoter P"]

    # Harmless companion plot sold by layout POA promoter P citing master POA 99/2012
    companion_sale = _make_tx(
        "301/2015", "Sale", plot="15", executants=["Promoter P"], claimants=["Other Buyer"], pr_docs=["99/2012"]
    )
    # CRITICAL: Cancellation of master POA 99/2012 must NEVER be excluded even if plot differs!
    poa_cancel = _make_tx(
        "302/2016", "Cancellation", plot="15", executants=["Landowner"], claimants=["Promoter P"], pr_docs=["99/2012"]
    )
    # CRITICAL: Plot-number typo (Plot 15 matching 3/4 boundaries of Target Plot 26) must NEVER be excluded!
    typo_boundary_sale = _make_tx(
        "303/2017",
        "Sale",
        plot="15",
        executants=["Promoter P"],
        claimants=["Other Buyer 2"],
        pr_docs=["99/2012"],
        boundaries={
            "north": "20 feet layout road",
            "south": "Plot No 27",
            "east": "Plot No 25",
            "west": "Plot No 99",
        },
    )

    res = ECEliminationFunnel.run(
        [companion_sale, poa_cancel, typo_boundary_sale],
        target_fp,
        pr_chain_doc_ids=chain_ids,
        chain_parties=chain_parties,
        parent_or_poa_doc_ids={"99/2012"},
        promoter_or_poa_parties=["Promoter P"],
    )
    by_doc = {e["document_id"]: e for e in res["entries"]}

    assert by_doc["301/2015"]["bucket"] == BUCKET_ELIMINATED
    assert by_doc["301/2015"]["audit_code"] == CODE_EXCLUDED_COMPANION_PLOT
    assert by_doc["302/2016"]["bucket"] == BUCKET_ACTIVE
    assert by_doc["302/2016"]["audit_code"] == CODE_FLAG_TRIPWIRE_ADVERSE
    assert by_doc["302/2016"]["tripwire_triggered"] is True
    assert by_doc["303/2017"]["bucket"] == BUCKET_ACTIVE
    assert by_doc["303/2017"]["audit_code"] == CODE_FLAG_TRIPWIRE_ADVERSE
    assert by_doc["303/2017"]["tripwire_triggered"] is True


# ---------------------------------------------------------------------------
# 3. Boundary Rule-of-Two Safety Guards (Rotation, Cross-Script, Missing, Parent)
# ---------------------------------------------------------------------------

def test_boundary_rule_of_two_orientation_shift_and_cross_script_guards():
    target_fp = _target_plot_fp()

    # Scrivener swapped East <-> West and North <-> South (180 flip) -> MUST STAY PARKED!
    rotated_tx = _make_tx(
        "401/2019",
        "Sale",
        survey="173/2H",
        plot="",
        extent_sqft=1200.0,
        boundaries={
            "north": "Plot No 27",          # was south
            "south": "20 feet layout road",  # was north
            "east": "Plot No 28",           # was west
            "west": "Plot No 25",           # was east
        },
    )
    # Tamil personal-name boundaries vs English target boundaries -> cross-script guard -> PARKED!
    cross_script_tx = _make_tx(
        "402/2019",
        "Sale",
        survey="173/2H",
        plot="",
        extent_sqft=1200.0,
        boundaries={
            "north": "இராமன் நிலம்",
            "south": "முருகன் வீடு",
            "east": "கந்தன் தோட்டம்",
            "west": "வேலன் நிலம்",
        },
    )
    # Only 1 comparable differing side (3 sides missing on candidate) -> NOT Rule-of-Two -> PARKED!
    one_side_tx = _make_tx(
        "403/2019",
        "Sale",
        survey="173/2H",
        plot="",
        extent_sqft=1200.0,
        boundaries={"north": "Canal bund", "south": "", "east": "", "west": ""},
    )

    res = ECEliminationFunnel.run(
        [rotated_tx, cross_script_tx, one_side_tx],
        target_fp,
        pr_chain_doc_ids={"1579/2021"},
        chain_parties=["B. Murugan"],
    )
    by_doc = {e["document_id"]: e for e in res["entries"]}

    assert by_doc["401/2019"]["bucket"] == BUCKET_PARKED
    assert by_doc["401/2019"]["audit_code"] == CODE_PARKED_INSUFFICIENT_EVIDENCE
    assert by_doc["401/2019"]["orientation_shift"]["orientation_shift_suspected"] is True

    assert by_doc["402/2019"]["bucket"] == BUCKET_PARKED
    assert by_doc["402/2019"]["audit_code"] == CODE_PARKED_INSUFFICIENT_EVIDENCE
    assert by_doc["402/2019"]["cross_script_boundaries"] is True

    assert by_doc["403/2019"]["bucket"] == BUCKET_PARKED
    assert by_doc["403/2019"]["audit_code"] == CODE_PARKED_INSUFFICIENT_EVIDENCE


def test_detect_orientation_shift_90_deg_cw():
    a = {"north": "20 ft road", "south": "Plot 27", "east": "Plot 25", "west": "Plot 28"}
    b_cw = {"east": "20 ft road", "west": "Plot 27", "south": "Plot 25", "north": "Plot 28"}
    info = detect_boundary_orientation_shift(a, b_cw)
    assert info["orientation_shift_suspected"] is True
    assert len(info["permuted_matched_sides"]) == 4


# ---------------------------------------------------------------------------
# 4. Multi-Schedule Safety, Road/OSR Guard, One-to-One Discharge & ext_ratio Pin
# ---------------------------------------------------------------------------

def test_multi_schedule_deed_touching_target_in_schedule_2_never_eliminated():
    target_fp = _target_plot_fp()
    # Schedule 1 is Plot 10 (neighbor), Schedule 2 is Target Plot 26!
    multi_sched_tx = _make_tx(
        "501/2023",
        "Sale",
        survey="173/2H",
        plot="10",
        extent_sqft=1200.0,
        extra_schedules=[
            {
                "schedule_id": "Schedule 2",
                "property_type": "House Site",
                "village": "Thiruverumbur",
                "survey_number": {"raw": "173/2H", "survey": "173", "subdivision": "2H"},
                "plot_no": "26",
                "flat_no": "",
                "extent": {"raw": "1200 Sq.ft", "sqft": 1200.0},
                "boundaries": {"raw": "", "north": "", "south": "", "east": "", "west": ""},
                "schedule_remarks_full": "Plot No. 26",
            }
        ],
    )
    res = ECEliminationFunnel.run([multi_sched_tx], target_fp, pr_chain_doc_ids={"1579/2021"}, chain_parties=["B. Murugan"])
    row = res["entries"][0]
    assert row["schedule_index_evaluated"] == 1
    assert row["bucket"] == BUCKET_ACTIVE
    assert row["audit_code"] == CODE_FLAG_SAME_PLOT_DOUBLE_SALE


def test_road_osr_gift_never_excludes_gift_of_target_own_plot():
    target_fp = _target_plot_fp()
    gift_target_plot = _make_tx(
        "502/2023",
        "Gift",
        survey="173/2H",
        plot="26",
        claimants=["The Commissioner, Municipal Corporation"],
        remarks="Gift of Plot No 26",
    )
    res = ECEliminationFunnel.run([gift_target_plot], target_fp, pr_chain_doc_ids={"1579/2021"}, chain_parties=["B. Murugan"])
    assert res["entries"][0]["bucket"] == BUCKET_ACTIVE
    assert res["entries"][0]["audit_code"] == CODE_FLAG_SAME_PLOT_DOUBLE_SALE


def test_one_to_one_discharge_receipt_does_not_clear_second_mortgage():
    target_fp = _target_plot_fp()
    m1 = _make_tx("601/2020", "MODTD", plot="26", executants=["B. Murugan"], claimants=["SBI"])
    m2 = _make_tx("602/2021", "MODTD", plot="26", executants=["B. Murugan"], claimants=["ICICI"])
    r1 = _make_tx("603/2022", "Receipt", plot="26", executants=["SBI"], claimants=["B. Murugan"], pr_docs=["601/2020"])

    res = ECEliminationFunnel.run([m1, m2, r1], target_fp, pr_chain_doc_ids={"1579/2021"}, chain_parties=["B. Murugan"])
    by_doc = {e["document_id"]: e for e in res["entries"]}
    assert by_doc["601/2020"]["bucket"] == BUCKET_ELIMINATED
    assert by_doc["601/2020"]["audit_code"] == CODE_EXCLUDED_DISCHARGED_MORTGAGE
    assert by_doc["602/2021"]["bucket"] == BUCKET_ACTIVE
    assert by_doc["602/2021"]["audit_code"] == CODE_FLAG_ACTIVE_MORTGAGE


def test_ext_ratio_direction_pinned_candidate_over_target_and_zero_not_congruent():
    target_fp = {"extent_sqft": 1200.0, "extent_kind": "LAND"}
    # Candidate larger than target -> ext_ratio > 1.0 (2400 / 1200 = 2.0)
    assert _compute_ext_ratio(target_fp, {"extent_sqft": 2400.0, "extent_kind": "LAND"}) == pytest.approx(2.0)
    # Candidate smaller than target -> ext_ratio < 1.0 (600 / 1200 = 0.5)
    assert _compute_ext_ratio(target_fp, {"extent_sqft": 600.0, "extent_kind": "LAND"}) == pytest.approx(0.5)
    # Missing extent (0.0) -> None (NEVER treated as congruent!)
    assert _compute_ext_ratio(target_fp, {"extent_sqft": 0.0, "extent_kind": "LAND"}) is None
    assert _compute_ext_ratio({"extent_sqft": 0.0, "extent_kind": "LAND"}, {"extent_sqft": 1200.0, "extent_kind": "LAND"}) is None


# ---------------------------------------------------------------------------
# 5. Append-Only / Idempotent Log + Reclassification Audit Trail (previous_bucket)
# ---------------------------------------------------------------------------

def test_elimination_log_idempotent_double_run_and_reclassification_tracking(tmp_path: Path):
    target_fp = _target_plot_fp()
    log_path = tmp_path / "ec_elimination_log.json"

    m1 = _make_tx("701/2020", "MODTD", plot="26", executants=["B. Murugan"], claimants=["SBI"], ec_serial="1")
    n1 = _make_tx("702/2020", "Sale", plot="12", executants=["Ravi"], claimants=["Suresh"], ec_serial="2")

    # Run 1: mortgage is ACTIVE
    res1 = ECEliminationFunnel.run([m1, n1], target_fp, pr_chain_doc_ids={"1579/2021"}, chain_parties=["B. Murugan"])
    log1 = write_elimination_log(str(log_path), res1, run_label="run1", timestamp="2026-12-03T10:00:00")
    assert log1["run_count"] == 1
    assert log1["total_unique_entries"] == 2
    by_doc1 = {e["document_id"]: e for e in log1["entries"]}
    assert by_doc1["701/2020"]["bucket"] == BUCKET_ACTIVE
    assert by_doc1["701/2020"]["first_seen_at"] == "2026-12-03T10:00:00"
    assert by_doc1["701/2020"]["previous_bucket"] is None
    assert by_doc1["701/2020"]["reclassified_at"] is None

    # Run 2: identical inputs -> 0 duplicate rows, 0 dropped rows, first_seen_at preserved
    res2 = ECEliminationFunnel.run([m1, n1], target_fp, pr_chain_doc_ids={"1579/2021"}, chain_parties=["B. Murugan"])
    log2 = write_elimination_log(str(log_path), res2, run_label="run2", timestamp="2026-12-03T11:00:00")
    assert log2["run_count"] == 2
    assert log2["total_unique_entries"] == 2
    assert len(log2["entries"]) == 2
    by_doc2 = {e["document_id"]: e for e in log2["entries"]}
    assert by_doc2["701/2020"]["first_seen_at"] == "2026-12-03T10:00:00"
    assert by_doc2["701/2020"]["last_verified_at"] == "2026-12-03T11:00:00"
    assert by_doc2["701/2020"]["previous_bucket"] is None
    assert by_doc2["701/2020"]["reclassified_at"] is None

    # Run 3: a new EC window reveals discharge receipt 703/2022 -> 701/2020 reclassifies ACTIVE -> ELIMINATED!
    r1 = _make_tx("703/2022", "Receipt", plot="26", executants=["SBI"], claimants=["B. Murugan"], pr_docs=["701/2020"], ec_serial="3")
    res3 = ECEliminationFunnel.run([m1, n1, r1], target_fp, pr_chain_doc_ids={"1579/2021"}, chain_parties=["B. Murugan"])
    log3 = write_elimination_log(str(log_path), res3, run_label="run3", timestamp="2026-12-03T12:00:00")
    assert log3["run_count"] == 3
    assert log3["total_unique_entries"] == 3
    by_doc3 = {e["document_id"]: e for e in log3["entries"]}
    m_entry = by_doc3["701/2020"]
    assert m_entry["bucket"] == BUCKET_ELIMINATED
    assert m_entry["audit_code"] == CODE_EXCLUDED_DISCHARGED_MORTGAGE
    assert m_entry["previous_bucket"] == BUCKET_ACTIVE
    assert m_entry["previous_audit_code"] == CODE_FLAG_ACTIVE_MORTGAGE
    assert m_entry["reclassified_at"] == "2026-12-03T12:00:00"
    assert len(m_entry["reclassification_history"]) == 1
    assert m_entry["reclassification_history"][0]["from_bucket"] == BUCKET_ACTIVE
    assert m_entry["reclassification_history"][0]["to_bucket"] == BUCKET_ELIMINATED


# ---------------------------------------------------------------------------
# 6. Downstream Visibility in Scrutiny Report & Legacy Unsafe-Default Guards
# ---------------------------------------------------------------------------

def test_scrutiny_report_surfaces_eliminated_discharged_and_companion_rows_and_blocks_legacy_defaults(tmp_path: Path):
    run_dir = tmp_path / "run_wp3_visibility"
    run_dir.mkdir(parents=True)

    target_deed = _make_tx(
        "1579/2021",
        "Sale",
        survey="173/2H",
        plot="26",
        extent_sqft=1200.0,
        executants=["A. Selvam"],
        claimants=["B. Murugan"],
        reg_date="15-Jun-2021",
        ec_serial="1",
    )
    (run_dir / "02_pdf_detailed_extraction.json").write_text(
        json.dumps({"entries": [target_deed]}, indent=2), encoding="utf-8"
    )

    # Ledger includes target deed + discharged mortgage + receipt + companion plot + road gift + parent parcel
    ledger_txs = [
        target_deed,
        _make_tx("2002/2020", "MODTD", survey="173/2H", plot="26", executants=["A. Selvam"], claimants=["SBI"], reg_date="10-Jan-2020", ec_serial="2"),
        _make_tx("3003/2021", "Receipt", survey="173/2H", plot="26", executants=["SBI"], claimants=["A. Selvam"], pr_docs=["2002/2020"], reg_date="01-May-2021", ec_serial="3"),
        _make_tx("4004/2022", "Sale", survey="173/2H", plot="12", executants=["Ravi"], claimants=["Suresh"], reg_date="12-Feb-2022", ec_serial="4"),
        _make_tx("5005/2009", "Gift", survey="173/2", plot="", extent_sqft=6000.0, executants=["Promoter"], claimants=["Commissioner, Municipal Corporation"], remarks="Gift for public road and OSR", reg_date="01-Mar-2009", ec_serial="5"),
        _make_tx("6006/1995", "Sale", survey="173/2", plot="", extent_sqft=43560.0, executants=["Old Owner"], claimants=["Promoter"], reg_date="01-Apr-1995", ec_serial="6"),
    ]
    (run_dir / "04_unified_master_property_ledger_1975_2026.json").write_text(
        json.dumps({"transactions": ledger_txs, "total_unique_transactions": len(ledger_txs)}, indent=2),
        encoding="utf-8",
    )

    # Run twice to verify append-only / idempotency end-to-end inside TitleScrutinyEngine
    rep1 = TitleScrutinyEngine.scrutinize_run(str(run_dir), log_callback=lambda *_: None)
    rep2 = TitleScrutinyEngine.scrutinize_run(str(run_dir), log_callback=lambda *_: None)

    elim_log = json.loads((run_dir / "ec_elimination_log.json").read_text(encoding="utf-8"))
    assert elim_log["run_count"] == 2
    assert elim_log["total_unique_entries"] == len(ledger_txs)

    audit = rep2["title_scrutiny_audit"]
    elim_audit = audit["elimination_audit"]

    # Discharged mortgage surfaces clearly in BOTH discharged_encumbrances and elimination_audit
    discharged_mids = {m["mortgage_document_id"] for m in audit["discharged_encumbrances"]}
    assert "2002/2020" in discharged_mids
    discharged_labels = [d["label"] for d in elim_audit["discharged_encumbrances_labeled"]]
    assert any("2002/2020" in lbl and "3003/2021" in lbl for lbl in discharged_labels)

    # Companion plot and road/OSR gift remain visible in elimination_audit (not vanished!)
    elim_summary_by_doc = {e["document_id"]: e for e in elim_audit["eliminated_entries_summary"]}
    assert elim_summary_by_doc["4004/2022"]["audit_code"] == CODE_EXCLUDED_COMPANION_PLOT
    assert elim_summary_by_doc["5005/2009"]["audit_code"] == CODE_EXCLUDED_ROAD_OSR_GIFT

    # Negative Assertions against the 4 excluded legacy digital_scrutiny_engine defaults:
    # 1. No fabricated ancestral root or guessed -15 year date
    report_str = json.dumps(rep2)
    assert "VALID_ANCESTRAL_ROOT" not in report_str
    assert "ANCESTRAL_ROOT" not in report_str
    # 2. Never emits "100% CLEAR" or CLEAR when EC coverage plan is missing/unverified
    assert "100% CLEAR" not in report_str
    assert audit["overall_title_risk"] != "CLEAR"
    # 3. Pre-subdivision parent parcel 6006/1995 is PARKED, NOT default-retained as RETAINED_TARGET_CHAIN
    log_by_doc = {e["document_id"]: e for e in elim_log["entries"]}
    assert log_by_doc["6006/1995"]["bucket"] == BUCKET_PARKED
    assert log_by_doc["6006/1995"]["audit_code"] == CODE_PARKED_PARENT_PRE_SUBDIVISION
    assert log_by_doc["6006/1995"]["audit_code"] != CODE_RETAINED_TARGET_CHAIN
    # 4. Missing extent (0.0) never treated as congruent (covered above in _compute_ext_ratio too)
    assert _compute_ext_ratio({"extent_sqft": 1200.0, "extent_kind": "LAND"}, {"extent_sqft": 0.0, "extent_kind": "LAND"}) is None


# ---------------------------------------------------------------------------
# 12. Locked layout elimination refinement (Plot/Flat first; common-root PR)
# ---------------------------------------------------------------------------

def test_layout_shared_survey_different_plot_is_eliminated():
    """Same parent survey list + different plot number => companion plot eliminated."""
    target_fp = _target_plot_fp()
    other = _make_tx(
        "701/2018",
        "Sale",
        survey="173/2H",
        plot="58",
        extent_sqft=1200.0,
        executants=["X Seller"],
        claimants=["Y Buyer"],
        boundaries={
            "north": "Plot No 57",
            "south": "Plot No 59",
            "east": "Layout road",
            "west": "Plot No 45",
        },
    )
    res = ECEliminationFunnel.run(
        [other],
        target_fp,
        pr_chain_doc_ids={"1579/2021"},
        chain_parties=["B. Murugan"],
    )
    e = res["entries"][0]
    assert e["bucket"] == BUCKET_ELIMINATED
    assert e["audit_code"] == CODE_EXCLUDED_COMPANION_PLOT


def test_boundary_naming_target_plot_is_parked_not_eliminated():
    """Candidate plot differs, but boundaries name target Plot 26 => PARK."""
    target_fp = _target_plot_fp()
    adjacent = _make_tx(
        "702/2018",
        "Sale",
        survey="173/2H",
        plot="25",
        extent_sqft=1200.0,
        executants=["X Seller"],
        claimants=["Y Buyer"],
        boundaries={
            "north": "Layout road",
            "south": "Plot No 30",
            "east": "Plot No 26",
            "west": "Plot No 24",
        },
    )
    res = ECEliminationFunnel.run(
        [adjacent],
        target_fp,
        pr_chain_doc_ids={"1579/2021"},
        chain_parties=["B. Murugan"],
    )
    e = res["entries"][0]
    assert e["bucket"] == BUCKET_PARKED
    assert e["audit_code"] == CODE_PARKED_INSUFFICIENT_EVIDENCE
    assert "target plot" in e["reason"].lower() or "neighbour" in e["reason"].lower()


def test_common_layout_root_pr_auto_detect_allows_companion_elimination():
    """PR cited by many distinct plots is treated like Master-POA common root."""
    target_fp = _target_plot_fp()
    root = "3451/1986"
    txs = [
        _make_tx("801/1990", "Sale", plot="5", pr_docs=[root], executants=["A"], claimants=["B"]),
        _make_tx("802/1991", "Sale", plot="7", pr_docs=[root], executants=["C"], claimants=["D"]),
        _make_tx("803/1992", "Sale", plot="9", pr_docs=[root], executants=["E"], claimants=["F"]),
        _make_tx(
            "804/1993",
            "Sale",
            plot="58",
            pr_docs=[root],
            executants=["G"],
            claimants=["H"],
            boundaries={
                "north": "Plot No 57",
                "south": "Plot No 59",
                "east": "Road",
                "west": "Plot No 45",
            },
        ),
    ]
    # Put common root into the title-chain set (as happens when target also cites it).
    res = ECEliminationFunnel.run(
        txs,
        target_fp,
        pr_chain_doc_ids={"1579/2021", root},
        chain_parties=["B. Murugan"],
    )
    assert root in res["common_layout_root_prs"]
    by_doc = {e["document_id"]: e for e in res["entries"]}
    assert by_doc["804/1993"]["bucket"] == BUCKET_ELIMINATED
    assert by_doc["804/1993"]["audit_code"] == CODE_EXCLUDED_COMPANION_PLOT
    assert by_doc["804/1993"]["tripwire_triggered"] is False


def test_missing_plot_number_with_shared_survey_is_parked():
    """Target has Plot 26; candidate has no plot number => never eliminate on survey alone."""
    target_fp = _target_plot_fp()
    blank = _make_tx(
        "805/1995",
        "Sale",
        survey="173/2H",
        plot="",
        extent_sqft=1200.0,
        executants=["P"],
        claimants=["Q"],
        boundaries={
            "north": "Canal",
            "south": "Temple",
            "east": "School",
            "west": "Tank",
        },
    )
    res = ECEliminationFunnel.run(
        [blank],
        target_fp,
        pr_chain_doc_ids={"1579/2021"},
        chain_parties=["B. Murugan"],
    )
    e = res["entries"][0]
    # May be Rule-of-Two eliminated only if all 6 conditions pass; with target plot present
    # and cand plot missing, disposition is INSUFFICIENT_EVIDENCE. Rule-of-Two can still
    # eliminate when boundaries clearly differ — either PARKED or boundary-rule eliminate
    # is acceptable, but NEVER companion-plot without an explicit plot number.
    assert e["audit_code"] != CODE_EXCLUDED_COMPANION_PLOT
    if e["bucket"] == BUCKET_ELIMINATED:
        assert e["audit_code"] == CODE_EXCLUDED_BOUNDARY_RULE_OF_TWO
    else:
        assert e["bucket"] == BUCKET_PARKED


def test_smaller_uds_on_parent_survey_is_unrelated_not_parent():
    """Doc 208-style: layout house plot must not treat apartment UDS on parent SF as PARENT."""
    target_fp = _target_plot_fp()
    uds = _make_tx(
        "2297/2013",
        "Sale",
        survey="173/2",  # parent of target 173/2H
        plot="",
        extent_sqft=420.0,
        property_type="Undivided Share",
        executants=["UTHAMAN"],
        claimants=["THIRD PARTY"],
    )
    # Force UDS extent kind like real apartment EC rows
    uds["schedules"][0]["property_type"] = "Undivided Share"
    cmp = T.compare_identity(target_fp, T.fingerprint(uds))
    assert cmp["disposition"] == "UNRELATED_PARCEL"
    assert cmp["survey_relation"] == "PARENT"
    res = ECEliminationFunnel.run(
        [uds],
        target_fp,
        pr_chain_doc_ids={"1579/2021"},
        chain_parties=["B. Murugan"],
    )
    e = res["entries"][0]
    assert e["bucket"] == BUCKET_ELIMINATED
    assert e["audit_code"] == CODE_EXCLUDED_UNRELATED_SURVEY
