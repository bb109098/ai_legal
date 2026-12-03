"""WP-4 Offline Unit Tests: Core Conveyancing Rule Hardening & Frozen LLM Handoff Contract.

Covers (with 0 network/portal calls):
  1. CANCELLATION escalation -> HIGH_RISK_DEFECT (chain-citing + SAME_PARCEL + conflicting plot)
  2. RECTIFICATION escalation -> explicit condition + requisition + alterations
  3. Post-target adverse sweep (`post_target_events`) across owner transfer, double sale,
     active/discharged mortgage, court order, cancellation, POA, and chain-owner PARENT_PARCEL
  4. Extent relation codes (`WHOLE_PARCEL_TRANSFER`, `PARTIAL_SUBDIVISION_SALE`,
     `OVER_CONVEYANCE_DEFECT`, `EXTENT_NOT_ON_RECORD`) with composite units and
     over-conveyance override (at/before target -> HIGH_RISK_DEFECT; after target -> CONDITIONAL_CLEAR)
  5. Boundary orientation-shift advisory diagnostic in `ec_property_tracer.boundary_similarity`
     (never relaxes matching or exclusion criteria)
  6. Zero-fake-certainty invariants (incomplete EC, missing EC, missing 0.0 extent)
  7. Frozen `llm_handoff_candidates` schema (all 5 reason codes, exact keys, provenance pointers,
     zero raw PII / raw PDF content)
  8. Single-source-of-truth docstring check for WP-3 Row 18c and all 18 literal audit codes
"""

import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engines.engine_c import ec_elimination_funnel as F
from engines.engine_c import ec_property_tracer as T
from engines.engine_c.title_scrutiny_engine import (
    ALL_LLM_HANDOFF_REASON_CODES,
    LLM_HANDOFF_REQUIRED_KEYS,
    LLM_HANDOFF_SCHEMA_VERSION,
    LLM_HANDOFF_SUMMARY_FACTS_KEYS,
    ChainContinuityStatus,
    ExtentRelationCode,
    LLMHandoffReasonCode,
    PostTargetEventType,
    TitleRiskStatus,
    TitleScrutinyEngine,
)

BOUNDS_26 = {
    "north": "20 feet layout road",
    "south": "Plot No 27",
    "east": "Plot No 25",
    "west": "Plot No 28",
}


def _make_entry(
    doc_id: str,
    nature: str,
    executants,
    claimants,
    *,
    date: str = "05-Apr-2021",
    survey: str = "173/2H",
    plot: str = "26",
    extent_raw: str = "",
    sqft: float = 1200.0,
    pr_docs=None,
    bounds=None,
    remarks: str = "",
    ec_serial: int = 1,
    source_pdf: str = "Master_EC_173_2H.pdf",
    source_page: int = 2,
    source_page_end: int = 2,
):
    d_no, yr = doc_id.split("/")
    sub = survey.split("/", 1)[1] if "/" in survey else ""
    base = survey.split("/", 1)[0] if survey else ""
    if extent_raw:
        ext_obj = {"raw": extent_raw}
    elif sqft > 0:
        ext_obj = {"value": sqft, "unit": "Sq.Ft", "raw": f"{sqft} Sq.Ft"}
    else:
        ext_obj = {"raw": ""}

    return {
        "document_id": doc_id,
        "ec_serial": ec_serial,
        "source_pdf": source_pdf,
        "source_page": source_page,
        "source_page_end": source_page_end,
        "registration_particulars": {
            "document_id": doc_id,
            "document_number": d_no,
            "registration_year": yr,
            "serial_no": ec_serial,
            "nature_of_deed": nature,
            "dates": {"registration_date": date, "execution_date": date},
        },
        "parties": {
            "executants": [{"name": n} for n in executants],
            "claimants": [{"name": n} for n in claimants],
        },
        "pr_lineage": {
            "pr_documents": [
                {"doc_no": p.split("/")[0], "year": p.split("/")[1], "formatted": p}
                for p in (pr_docs or [])
            ],
            "pr_raw": ", ".join(pr_docs or []),
        },
        "document_remarks": remarks,
        "schedules": [
            {
                "schedule_id": "Schedule 1",
                "property_type": "House Site",
                "village": "Thiruverumbur",
                "survey_number": {"raw": survey, "survey": base, "subdivision": sub},
                "plot_no": plot,
                "flat_no": "",
                "extent": ext_obj,
                "boundaries": bounds or {},
                "schedule_remarks_full": remarks,
            }
        ],
    }


def _write_run(tmp_path: Path, deeds, transactions, *, coverage_complete: bool = True) -> str:
    run_dir = tmp_path / "run_wp4"
    run_dir.mkdir(parents=True, exist_ok=True)
    with open(run_dir / "02_pdf_detailed_extraction.json", "w", encoding="utf-8") as fp:
        json.dump({"entries": [deeds[0]]}, fp)
    deeds_dir = run_dir / "deeds"
    for idx, d in enumerate(deeds, 1):
        sub = deeds_dir / f"{idx:02d}_{d['document_id'].replace('/', '_')}"
        sub.mkdir(parents=True, exist_ok=True)
        with open(sub / "02_pdf_detailed_extraction.json", "w", encoding="utf-8") as fp:
            json.dump({"entries": [d]}, fp)
    with open(run_dir / "04_unified_master_property_ledger_1975_2026.json", "w", encoding="utf-8") as fp:
        json.dump({"transactions": transactions}, fp)
    with open(run_dir / "01_ec_search_matrix_plan.json", "w", encoding="utf-8") as fp:
        json.dump(
            {
                "audit_status": "VERIFIED_EXHAUSTIVE" if coverage_complete else "INCOMPLETE_BLOCKERS",
                "audit_blockers": [] if coverage_complete else [{"job_id": "J1", "reason": "Window W1 failed"}],
                "window_outcomes": [
                    {
                        "job_id": "J1",
                        "window_id": "W1",
                        "date_start": "1975-01-01",
                        "date_end": "2026-12-31",
                        "status": "DOWNLOADED_PDF" if coverage_complete else "FAILED",
                    }
                ],
            },
            fp,
        )
    return str(run_dir)


def _base_chain():
    parent = _make_entry(
        "2776/1983",
        "Sale",
        ["Raman"],
        ["Venkatraman"],
        date="10-Mar-1983",
        survey="173/2",
        plot="",
        sqft=4800.0,
        ec_serial=1,
        source_page=1,
        source_page_end=1,
    )
    target = _make_entry(
        "1579/2021",
        "Sale",
        ["Venkatraman"],
        ["B. Murugan"],
        date="05-Apr-2021",
        survey="173/2H",
        plot="26",
        sqft=1200.0,
        pr_docs=["2776/1983"],
        bounds=BOUNDS_26,
        ec_serial=2,
        source_page=2,
        source_page_end=2,
    )
    return parent, target


# ---------------------------------------------------------------------------
# 1. CANCELLATION -> HIGH_RISK_DEFECT & RECTIFICATION -> condition + requisition
# ---------------------------------------------------------------------------

def test_cancellation_citing_chain_or_same_parcel_escalates_to_high_risk_defect(tmp_path):
    parent, target = _base_chain()
    # Case A: Cancellation citing chain deed 1579/2021 even with a conflicting plot typo (Plot 12)
    cancel_chain = _make_entry(
        "901/2023",
        "Cancellation Deed",
        ["Venkatraman"],
        ["B. Murugan"],
        date="10-Jun-2023",
        survey="173/2H",
        plot="12",
        pr_docs=["1579/2021"],
        ec_serial=10,
        source_page=5,
        source_page_end=5,
    )
    run_a = _write_run(tmp_path / "case_a", [target, parent], [parent, target, cancel_chain])
    audit_a = TitleScrutinyEngine.scrutinize_run(run_a, target_plot="26")["title_scrutiny_audit"]

    assert audit_a["overall_title_risk"] == TitleRiskStatus.HIGH_RISK_DEFECT
    assert any("901/2023" in r for r in audit_a["opinion_basis"]["high_risk_findings"])
    assert any("901/2023" in r for r in audit_a["requisitions"])
    assert any(
        a["type"] == "CANCELLATION" and a["document"] == "901/2023" and a["severity"] == "HIGH_RISK_DEFECT"
        for a in audit_a["alterations"]
    )
    assert any(
        ev["document_id"] == "901/2023" and ev["event_type"] == PostTargetEventType.CANCELLATION
        for ev in audit_a["post_target_events"]
    )

    # Case B: SAME_PARCEL cancellation without explicit PR citation -> STILL HIGH_RISK_DEFECT
    cancel_same = _make_entry(
        "902/2023",
        "Cancellation",
        ["Venkatraman"],
        ["B. Murugan"],
        date="12-Jun-2023",
        survey="173/2H",
        plot="26",
        bounds=BOUNDS_26,
        ec_serial=11,
        source_page=6,
    )
    run_b = _write_run(tmp_path / "case_b", [target, parent], [parent, target, cancel_same])
    audit_b = TitleScrutinyEngine.scrutinize_run(run_b, target_plot="26")["title_scrutiny_audit"]

    assert audit_b["overall_title_risk"] == TitleRiskStatus.HIGH_RISK_DEFECT
    assert any("902/2023" in r for r in audit_b["opinion_basis"]["high_risk_findings"])
    assert any("902/2023" in r for r in audit_b["requisitions"])


def test_rectification_citing_chain_surfaces_condition_and_requisition(tmp_path):
    parent, target = _base_chain()
    rect = _make_entry(
        "910/2022",
        "Rectification Deed",
        ["Venkatraman"],
        ["B. Murugan"],
        date="15-Aug-2022",
        survey="173/2H",
        plot="12",  # conflicting plot typo, but cites chain deed 1579/2021
        pr_docs=["1579/2021"],
        ec_serial=12,
        source_page=4,
    )
    run = _write_run(tmp_path, [target, parent], [parent, target, rect])
    audit = TitleScrutinyEngine.scrutinize_run(run, target_plot="26")["title_scrutiny_audit"]

    assert audit["overall_title_risk"] == TitleRiskStatus.CONDITIONAL_CLEAR
    assert any("910/2022" in c for c in audit["opinion_basis"]["conditions"])
    assert any("910/2022" in r for r in audit["requisitions"])
    assert any(
        a["type"] == "RECTIFICATION" and a["document"] == "910/2022" and "1579/2021" in a["rectifies_chain_docs"]
        for a in audit["alterations"]
    )
    assert any(
        ev["document_id"] == "910/2022" and ev["event_type"] == PostTargetEventType.RECTIFICATION
        for ev in audit["post_target_events"]
    )


# ---------------------------------------------------------------------------
# 2. Post-Target Adverse Sweep (`post_target_events`)
# ---------------------------------------------------------------------------

def test_post_target_events_sweep_captures_same_parcel_and_parent_parcel_events_chronologically(tmp_path):
    parent, target = _base_chain()
    pre_target = _make_entry(
        "100/2018",
        "Power of Attorney",
        ["Venkatraman"],
        ["Agent X"],
        date="01-Jan-2018",
        survey="173/2H",
        plot="26",
        ec_serial=3,
        source_page=2,
    )
    owner_sale = _make_entry(
        "2001/2022",
        "Sale",
        ["B. Murugan"],
        ["Subsequent Buyer"],
        date="10-Jan-2022",
        survey="173/2H",
        plot="26",
        pr_docs=["1579/2021"],
        ec_serial=4,
        source_page=3,
    )
    fresh_mort = _make_entry(
        "2002/2022",
        "MODTD",
        ["B. Murugan"],
        ["State Bank of India"],
        date="15-Mar-2022",
        survey="173/2H",
        plot="26",
        pr_docs=["1579/2021"],
        ec_serial=5,
        source_page=4,
    )
    post_poa = _make_entry(
        "2003/2023",
        "Power of Attorney",
        ["B. Murugan"],
        ["Agent Y"],
        date="20-Feb-2023",
        survey="173/2H",
        plot="26",
        pr_docs=["1579/2021"],
        ec_serial=6,
        source_page=5,
    )
    parent_post_sale = _make_entry(
        "2004/2023",
        "Sale",
        ["Venkatraman"],
        ["Parent Buyer"],
        date="01-Jun-2023",
        survey="173/2",
        plot="",
        sqft=3000.0,
        ec_serial=7,
        source_page=6,
    )
    double_sale = _make_entry(
        "2005/2024",
        "Sale",
        ["Stranger Seller"],
        ["Stranger Buyer"],
        date="01-Jan-2024",
        survey="173/2H",
        plot="26",
        bounds=BOUNDS_26,
        ec_serial=8,
        source_page=7,
        source_page_end=8,
    )
    court_attach = _make_entry(
        "2006/2024",
        "Court Attachment Order",
        ["Civil Court"],
        ["Creditor"],
        date="05-May-2024",
        survey="173/2H",
        plot="26",
        ec_serial=9,
        source_page=9,
    )

    run = _write_run(
        tmp_path,
        [target, parent],
        [parent, pre_target, target, court_attach, double_sale, owner_sale, parent_post_sale, post_poa, fresh_mort],
    )
    audit = TitleScrutinyEngine.scrutinize_run(run, target_plot="26")["title_scrutiny_audit"]
    events = audit["post_target_events"]
    ids_in_order = [e["document_id"] for e in events]

    # Pre-target deed must NEVER appear in post_target_events
    assert "100/2018" not in ids_in_order
    assert "2776/1983" not in ids_in_order
    assert "1579/2021" not in ids_in_order

    # Strict chronological ordering
    assert ids_in_order == [
        "2001/2022",
        "2002/2022",
        "2003/2023",
        "2004/2023",
        "2005/2024",
        "2006/2024",
    ]
    by_id = {e["document_id"]: e for e in events}
    assert by_id["2001/2022"]["event_type"] == PostTargetEventType.OWNER_TRANSFER
    assert by_id["2001/2022"]["executed_by_target_owner"] is True
    assert by_id["2002/2022"]["event_type"] == PostTargetEventType.MORTGAGE_ACTIVE
    assert by_id["2003/2023"]["event_type"] == PostTargetEventType.POWER_OF_ATTORNEY
    assert by_id["2004/2023"]["event_type"] == PostTargetEventType.PARENT_PARCEL_EVENT
    assert by_id["2004/2023"]["scope"] == "PARENT_PARCEL_CHAIN_OWNER"
    assert by_id["2005/2024"]["event_type"] == PostTargetEventType.ADVERSE_CONVEYANCE
    assert by_id["2005/2024"]["severity"] == "HIGH_RISK_DEFECT"
    assert by_id["2005/2024"]["source_page"] == 7
    assert by_id["2005/2024"]["source_page_end"] == 8
    assert by_id["2006/2024"]["event_type"] == PostTargetEventType.COURT_ORDER
    assert audit["overall_title_risk"] == TitleRiskStatus.HIGH_RISK_DEFECT


# ---------------------------------------------------------------------------
# 3. Extent Relation Codes & Over-Conveyance Override (including composite units)
# ---------------------------------------------------------------------------

def test_extent_relation_codes_whole_partial_missing_and_over_conveyance_override(tmp_path):
    # Direct helper checks
    assert TitleScrutinyEngine.classify_extent_relation(2400.0, 2430.0) == ExtentRelationCode.WHOLE_PARCEL_TRANSFER
    assert TitleScrutinyEngine.classify_extent_relation(2400.0, 2360.0) == ExtentRelationCode.WHOLE_PARCEL_TRANSFER
    assert TitleScrutinyEngine.classify_extent_relation(52272.0, 1200.0) == ExtentRelationCode.PARTIAL_SUBDIVISION_SALE
    assert TitleScrutinyEngine.classify_extent_relation(2400.0, 2460.0) == ExtentRelationCode.OVER_CONVEYANCE_DEFECT
    assert TitleScrutinyEngine.classify_extent_relation(0.0, 1200.0) == ExtentRelationCode.EXTENT_NOT_ON_RECORD
    assert TitleScrutinyEngine.classify_extent_relation(2400.0, 0.0) == ExtentRelationCode.EXTENT_NOT_ON_RECORD

    # Case A: WHOLE_PARCEL_TRANSFER within 2% tolerance -> CLEAR
    p_whole = _make_entry("10/1990", "Sale", ["A"], ["B"], date="01-Jan-1990", survey="173/2H", plot="26", extent_raw="1 Ground")
    t_whole = _make_entry(
        "20/2021", "Sale", ["B"], ["C"], date="05-Apr-2021", survey="173/2H", plot="26", sqft=2430.0, pr_docs=["10/1990"], bounds=BOUNDS_26
    )
    audit_whole = TitleScrutinyEngine.scrutinize_run(
        _write_run(tmp_path / "whole", [t_whole, p_whole], [p_whole, t_whole]), target_plot="26"
    )["title_scrutiny_audit"]
    assert audit_whole["remaining_extent_ledger"]["extent_relation_code"] == ExtentRelationCode.WHOLE_PARCEL_TRANSFER
    assert audit_whole["split_containment_analysis"][0]["extent_relation_code"] == ExtentRelationCode.WHOLE_PARCEL_TRANSFER
    assert audit_whole["overall_title_risk"] == TitleRiskStatus.CLEAR

    # Case B: Composite parent "1 Acre 20 Cents" (52272 sqft) -> PARTIAL_SUBDIVISION_SALE
    p_comp = _make_entry("11/1990", "Sale", ["A"], ["B"], date="01-Jan-1990", survey="173/2", plot="", extent_raw="1 Acre 20 Cents")
    t_comp = _make_entry(
        "21/2021", "Sale", ["B"], ["C"], date="05-Apr-2021", survey="173/2H", plot="26", sqft=1200.0, pr_docs=["11/1990"], bounds=BOUNDS_26
    )
    audit_part = TitleScrutinyEngine.scrutinize_run(
        _write_run(tmp_path / "partial", [t_comp, p_comp], [p_comp, t_comp]), target_plot="26"
    )["title_scrutiny_audit"]
    assert audit_part["remaining_extent_ledger"]["extent_relation_code"] == ExtentRelationCode.PARTIAL_SUBDIVISION_SALE
    assert audit_part["remaining_extent_ledger"]["remaining_sqft"] == pytest.approx(52272.0 - 1200.0, abs=0.1)

    # Case C: Over-conveyance AFTER target -> overrides CLEAR to CONDITIONAL_CLEAR with alert
    p_after = _make_entry("12/1990", "Sale", ["A"], ["B"], date="01-Jan-1990", survey="173/2", plot="", sqft=3000.0)
    t_after = _make_entry(
        "22/2021", "Sale", ["B"], ["C"], date="05-Apr-2021", survey="173/2H", plot="26", sqft=1200.0, pr_docs=["12/1990"], bounds=BOUNDS_26
    )
    later_sib = _make_entry(
        "23/2023", "Sale", ["B"], ["D"], date="10-Jul-2023", survey="173/2H", plot="27", sqft=2200.0, pr_docs=["12/1990"]
    )
    audit_after = TitleScrutinyEngine.scrutinize_run(
        _write_run(tmp_path / "ov_after", [t_after, p_after], [p_after, t_after, later_sib]), target_plot="26"
    )["title_scrutiny_audit"]
    assert audit_after["remaining_extent_ledger"]["extent_relation_code"] == ExtentRelationCode.OVER_CONVEYANCE_DEFECT
    assert audit_after["remaining_extent_ledger"]["overflow_at_document"] == "23/2023"
    assert audit_after["remaining_extent_ledger"]["alert"] == "HIGH_ALERT"
    assert audit_after["overall_title_risk"] == TitleRiskStatus.CONDITIONAL_CLEAR
    assert any("OVER_CONVEYANCE_DEFECT" in c for c in audit_after["opinion_basis"]["conditions"])

    # Case D: Over-conveyance AT target -> overrides CLEAR to HIGH_RISK_DEFECT
    p_at = _make_entry("13/1990", "Sale", ["A"], ["B"], date="01-Jan-1990", survey="173/2", plot="", extent_raw="1 Ground 600 Sq.ft")
    prior_sib = _make_entry("14/2019", "Sale", ["B"], ["X"], date="01-Jan-2019", survey="173/2H", plot="25", sqft=2000.0, pr_docs=["13/1990"])
    t_at = _make_entry(
        "24/2021", "Sale", ["B"], ["C"], date="05-Apr-2021", survey="173/2H", plot="26", sqft=1200.0, pr_docs=["13/1990"], bounds=BOUNDS_26
    )
    audit_at = TitleScrutinyEngine.scrutinize_run(
        _write_run(tmp_path / "ov_at", [t_at, p_at], [p_at, prior_sib, t_at]), target_plot="26"
    )["title_scrutiny_audit"]
    assert audit_at["remaining_extent_ledger"]["extent_relation_code"] == ExtentRelationCode.OVER_CONVEYANCE_DEFECT
    assert audit_at["overall_title_risk"] == TitleRiskStatus.HIGH_RISK_DEFECT

    # Case E: Missing parent extent -> EXTENT_NOT_ON_RECORD (never congruent)
    p_miss = _make_entry("15/1990", "Sale", ["A"], ["B"], date="01-Jan-1990", survey="173/2", plot="", sqft=0.0)
    t_miss = _make_entry(
        "25/2021", "Sale", ["B"], ["C"], date="05-Apr-2021", survey="173/2H", plot="26", sqft=1200.0, pr_docs=["15/1990"], bounds=BOUNDS_26
    )
    audit_miss = TitleScrutinyEngine.scrutinize_run(
        _write_run(tmp_path / "missing_ext", [t_miss, p_miss], [p_miss, t_miss]), target_plot="26"
    )["title_scrutiny_audit"]
    assert audit_miss["remaining_extent_ledger"]["extent_relation_code"] == ExtentRelationCode.EXTENT_NOT_ON_RECORD
    assert audit_miss["split_containment_analysis"][0]["area_inequality_holds"] is None
    assert audit_miss["split_containment_analysis"][0]["extent_relation_code"] == ExtentRelationCode.EXTENT_NOT_ON_RECORD


# ---------------------------------------------------------------------------
# 4. Boundary Orientation-Shift Diagnostic (Advisory-Only)
# ---------------------------------------------------------------------------

def test_boundary_similarity_orientation_shift_is_advisory_only():
    b_rot_180 = {
        "north": "Plot No 27",
        "south": "20 feet layout road",
        "east": "Plot No 28",
        "west": "Plot No 25",
    }
    sim = T.boundary_similarity(BOUNDS_26, b_rot_180)
    # Direct comparison is strictly preserved (0 matched, 4 differing)
    assert sim["matched_sides"] == []
    assert len(sim["differing_sides"]) == 4
    # Advisory orientation-shift metadata detects the 180-deg flip
    assert sim["orientation_shifted"] is True
    assert sim["orientation_shift_type"] == "ROTATED_180"
    assert len(sim["orientation_permuted_matched_sides"]) == 4

    # Confirm compare_identity does NOT relax matching into SAME_PARCEL based on rotated bounds
    tgt = T.fingerprint(_make_entry("1/2021", "Sale", ["A"], ["B"], plot="", bounds=BOUNDS_26))
    cand = T.fingerprint(_make_entry("2/2022", "Sale", ["C"], ["D"], plot="", bounds=b_rot_180))
    cmp = T.compare_identity(tgt, cand)
    assert cmp["disposition"] == "INSUFFICIENT_EVIDENCE"


# ---------------------------------------------------------------------------
# 5. Zero-Fake-Certainty Invariants
# ---------------------------------------------------------------------------

def test_zero_fake_certainty_invariants_incomplete_and_missing_ec(tmp_path):
    parent, target = _base_chain()

    # Incomplete EC coverage with otherwise clean chain -> NEVER CLEAR
    run_inc = _write_run(tmp_path / "inc", [target, parent], [parent, target], coverage_complete=False)
    audit_inc = TitleScrutinyEngine.scrutinize_run(run_inc, target_plot="26")["title_scrutiny_audit"]
    assert audit_inc["overall_title_risk"] == TitleRiskStatus.INCOMPLETE_EC_COVERAGE

    # Missing EC (0 ledger transactions, incomplete coverage) -> INCONCLUSIVE_EC_MISSING
    run_miss = _write_run(tmp_path / "miss", [target, parent], [], coverage_complete=False)
    audit_miss = TitleScrutinyEngine.scrutinize_run(run_miss, target_plot="26")["title_scrutiny_audit"]
    assert audit_miss["overall_title_risk"] == TitleRiskStatus.INCONCLUSIVE_EC_MISSING
    assert audit_miss["chain_continuity_status"] == ChainContinuityStatus.INCONCLUSIVE_EC_MISSING


# ---------------------------------------------------------------------------
# 6. Frozen `llm_handoff_candidates` Contract (All 5 Reason Codes + PII Guard)
# ---------------------------------------------------------------------------

def test_llm_handoff_candidates_frozen_schema_all_5_reason_codes_and_zero_pii(tmp_path):
    # Chain has missing grandparent 100/1978 AND broken owner link 2776/1983 -> 1579/2021
    parent = _make_entry(
        "2776/1983",
        "Sale",
        ["Raman"],
        ["Venkatraman"],
        date="10-Mar-1983",
        survey="173/2",
        plot="",
        sqft=4800.0,
        pr_docs=["100/1978"],  # missing from evidence set -> HANDOFF_MISSING_PR_DEED
        ec_serial=1,
        source_page=1,
    )
    target = _make_entry(
        "1579/2021",
        "Sale",
        ["Unrelated Seller SecretName"],  # does not match Venkatraman -> HANDOFF_CHAIN_BREAK_OR_GAP
        ["B. Murugan"],
        date="05-Apr-2021",
        survey="173/2H",
        plot="26",
        sqft=1200.0,
        pr_docs=["2776/1983"],
        bounds=BOUNDS_26,
        ec_serial=2,
        source_page=2,
    )
    # PARKED row (ambiguous missing plot/bounds) -> HANDOFF_PARKED_FUNNEL_ROW
    parked_row = _make_entry(
        "301/2020",
        "Sale",
        ["Alpha"],
        ["Beta"],
        date="01-May-2020",
        survey="173/2H",
        plot="",
        sqft=0.0,
        ec_serial=3,
        source_page=3,
    )
    # Tripwire adverse escalation (Plot 12 Sale citing target 1579/2021) -> HANDOFF_TRIPWIRE_ADVERSE_ESCALATION
    tripwire_adv = _make_entry(
        "302/2023",
        "Sale",
        ["Gamma"],
        ["Delta"],
        date="01-Jun-2023",
        survey="173/2H",
        plot="12",
        pr_docs=["1579/2021"],
        ec_serial=4,
        source_page=4,
    )
    # Mortgage + unverified discharge receipt (cites mortgage but executed by wrong party) -> HANDOFF_UNVERIFIED_DISCHARGE_RECEIPT
    mort = _make_entry(
        "303/2022",
        "MODTD",
        ["B. Murugan"],
        ["State Bank of India"],
        date="10-Jan-2022",
        survey="173/2H",
        plot="26",
        pr_docs=["1579/2021"],
        ec_serial=5,
        source_page=5,
    )
    bad_receipt = _make_entry(
        "304/2023",
        "Receipt",
        ["Wrong Bank Ltd"],  # fails executed_by_mortgagee check
        ["B. Murugan"],
        date="10-Feb-2023",
        survey="173/2H",
        plot="26",
        pr_docs=["303/2022"],
        ec_serial=6,
        source_page=6,
    )

    run = _write_run(
        tmp_path,
        [target, parent],
        [parent, target, parked_row, tripwire_adv, mort, bad_receipt],
    )
    audit = TitleScrutinyEngine.scrutinize_run(run, target_plot="26")["title_scrutiny_audit"]

    assert audit["llm_handoff_schema_version"] == LLM_HANDOFF_SCHEMA_VERSION
    cands = audit["llm_handoff_candidates"]
    assert len(cands) >= 5

    # Exact frozen key set, frozen per-reason summary_facts schema & sequential candidate_id
    emitted_reasons = set()
    for idx, c in enumerate(cands, 1):
        assert tuple(c.keys()) == LLM_HANDOFF_REQUIRED_KEYS
        assert c["candidate_id"] == f"HND-{idx:03d}"
        assert c["schema_version"] == "1.0"
        assert c["reason_code"] in ALL_LLM_HANDOFF_REASON_CODES
        assert tuple(c["summary_facts"].keys()) == LLM_HANDOFF_SUMMARY_FACTS_KEYS[c["reason_code"]]
        emitted_reasons.add(c["reason_code"])
        # PII guard: raw executant personal name must never leak into summary_facts
        facts_json = json.dumps(c["summary_facts"])
        assert "Unrelated Seller SecretName" not in facts_json
        assert "B. Murugan" not in facts_json
        if c["reason_code"] in (
            LLMHandoffReasonCode.PARKED_FUNNEL_ROW,
            LLMHandoffReasonCode.TRIPWIRE_ADVERSE_ESCALATION,
        ):
            assert c["summary_facts"]["funnel_audit_code"] in F.ALL_AUDIT_CODES

    assert emitted_reasons == set(ALL_LLM_HANDOFF_REASON_CODES)

    # Order-independence stability check: reversing ledger input order produces identical HND-001.. IDs
    run_rev = _write_run(
        tmp_path / "reversed_order",
        [target, parent],
        list(reversed([parent, target, parked_row, tripwire_adv, mort, bad_receipt])),
    )
    audit_rev = TitleScrutinyEngine.scrutinize_run(run_rev, target_plot="26")["title_scrutiny_audit"]
    assert audit_rev["llm_handoff_candidates"] == cands


# ---------------------------------------------------------------------------
# 7. Single-Source-of-Truth Docstring Check (WP-3 Row 18c + 18 Literal Codes)
# ---------------------------------------------------------------------------

def test_elimination_funnel_docstring_documents_row_18c_and_all_18_codes():
    doc = F.__doc__ or ""
    assert "ROW 18c" in doc
    for code in F.ALL_AUDIT_CODES:
        assert code in doc, f"Missing literal audit code {code} in ec_elimination_funnel.__doc__"
