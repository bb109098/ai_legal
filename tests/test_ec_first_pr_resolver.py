"""Tests for EC-first lazy PR resolution, 30-year 3-transfer pruning, layout fan-out
first-sale vs subsequent-sale handling, full remarks consumption, Delta EC, and report output.
All synthetic fixtures use placeholder non-PII labels only.
"""
from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (
    ROOT,
    os.path.join(ROOT, "engines"),
    os.path.join(ROOT, "engines", "engine_a"),
    os.path.join(ROOT, "engines", "engine_b"),
    os.path.join(ROOT, "engines", "engine_c"),
):
    if p not in sys.path:
        sys.path.insert(0, p)

from remarks_intelligence import RemarksIntelligence
from ec_first_pr_resolver import (
    ECFirstPRResolver,
    KEEP_PR_DEED_WITHOUT_DELTA_EC,
    SKIP_30YR_TRANSFER_CUTOFF,
    classify_layout_multi_pr,
    compute_layout_parent_extents,
    is_title_transfer_deed,
    should_run_delta_ec_for_fetched_pr,
    should_skip_30yr_transfer_cutoff,
)
from ec_matrix_planner import ECMatrixPlanner
from ec_engine_orchestrator import ECEngineOrchestrator
from title_scrutiny_engine import TitleScrutinyEngine, LLMHandoffReasonCode
from customer_report_builder import render_customer_scrutiny_report_html
from title_tree_builder import build_title_tree


def _make_entry(
    doc_no: str,
    year: str,
    *,
    nature: str = "Sale deed",
    sro: str = "Trichy Joint 1",
    village: str = "K-Abishekapuram",
    survey_raw: str = "173/2H",
    extent_raw: str = "2400.0 SQUARE FEET",
    extent_sqft: float = 2400.0,
    pr_docs=None,
    doc_remarks: str = "",
    sched_remarks: str = "",
    executants=None,
    claimants=None,
    plot_no: str = "26",
):
    pr_docs = pr_docs or []
    parts = survey_raw.split("/", 1)
    s_no = parts[0]
    sub_no = parts[1] if len(parts) > 1 else ""
    return {
        "registration_particulars": {
            "document_number": doc_no,
            "registration_year": year,
            "nature_of_deed": nature,
            "sro_name": sro,
            "dates": {
                "execution_date": f"10-Jan-{year}",
                "registration_date": f"10-Jan-{year}",
            },
        },
        "parties": {
            "executants": [{"raw": n} for n in (executants or ["Party Seller"])],
            "claimants": [{"raw": n} for n in (claimants or ["Party Buyer"])],
        },
        "pr_lineage": {
            "pr_raw": ", ".join(f"{d}/{y}" for d, y in pr_docs),
            "pr_documents": [{"doc_no": d, "year": y, "formatted": f"{d}/{y}"} for d, y in pr_docs],
        },
        "document_remarks": doc_remarks,
        "schedules": [
            {
                "schedule_id": "1",
                "village": village,
                "plot_no": plot_no,
                "survey_number": {"raw": survey_raw, "survey": s_no, "subdivision": sub_no},
                "extent": {"raw": extent_raw, "sqft": extent_sqft, "sq_meters": round(extent_sqft / 10.7639, 2)},
                "schedule_remarks_full": sched_remarks,
                "boundaries": {"north": "Road", "south": "Plot 25", "east": "Plot 27", "west": "Plot 24"},
            }
        ],
    }


def _make_pdf_res(entry, sro="Trichy Joint 1"):
    reg = entry["registration_particulars"]
    return {
        "success": True,
        "document_metadata": {
            "sro_name": sro,
            "document_number": reg["document_number"],
            "registration_year": reg["registration_year"],
        },
        "entries": [entry],
    }


def _make_portal_res(entry, sro="Trichy Joint 1", sro_id="20445:1"):
    reg = entry["registration_particulars"]
    return {
        "success": True,
        "sro_name": sro,
        "sro_id": sro_id,
        "doc_no": reg["document_number"],
        "year": reg["registration_year"],
        "total_records_found": 1,
        "pdf_extraction": _make_pdf_res(entry, sro=sro),
    }


# ---------------------------------------------------------------------------
# 1. RemarksIntelligence full remarks consumption
# ---------------------------------------------------------------------------
def test_remarks_intelligence_consumes_full_english_and_tamil_remarks():
    ent = _make_entry(
        "1579", "2021",
        doc_remarks="DTCP No. 45/2018 approved layout. Road gift deed No. 112/2018 executed. R/Trichy Joint 1/Book 1/777/2008.",
        sched_remarks=(
            "Old S.F.No. 173/2, பழைய புல எண் 45/1A, T.S.No. 13, Ward AG Block 14, "
            "ஆவண எண் 2776/1983, Total layout extent 2.50 acres. சாலை தான பத்திரம் 112/2018."
        ),
    )
    intel = RemarksIntelligence.extract_from_entry(ent)
    assert intel["full_remarks_consumed_chars"] > 120
    survey_raws = [s["raw"] for s in intel["surveys"]]
    assert "173/2" in survey_raws
    assert "45/1A" in survey_raws
    # Must never misclassify doc years or T.S. numbers as rural surveys
    assert all(not r.endswith("/2018") and not r.endswith("/1983") for r in survey_raws)
    pr_fmts = [p["formatted"] for p in intel["pr_documents"]]
    assert "777/2008" in pr_fmts
    assert "2776/1983" in pr_fmts
    assert any("DTCP" in a.upper() for a in intel["layout_approvals"])
    assert len(intel["road_gift_refs"]) >= 1
    assert any(abs(e["acres"] - 2.5) < 0.01 for e in intel["extents"])
    assert "Trichy Joint 1" in intel["sro_mentions"]
    assert intel["is_layout_indicator"] is True


def test_matrix_planner_harvests_surveys_from_full_remarks(tmp_path):
    root_ent = _make_entry(
        "1579", "2021",
        survey_raw="173/2H",
        sched_remarks="Previously Old S.F.No. 173/2 before subdivision.",
    )
    deed_dir = tmp_path / "deeds" / "01_Root_Doc_1579_2021"
    deed_dir.mkdir(parents=True)
    with open(deed_dir / "02_pdf_detailed_extraction.json", "w", encoding="utf-8") as fp:
        json.dump(_make_pdf_res(root_ent), fp)
    plan = ECMatrixPlanner.plan_from_engine_a_run(str(tmp_path))
    env = plan["harvested_envelope"]
    assert "173/2H" in env["primary_surveys"]
    assert "173/2" in env["remarks_surveys"]
    assert ["173", "2"] in plan["union_queries"][0]["surveys"]
    meta_173_2 = [m for m in env["survey_meta"] if m["survey"] == "173" and m["subdivision"] == "2"]
    assert meta_173_2 and any(s["source_field"] == "remarks_full" for s in meta_173_2[0]["sources"])


# ---------------------------------------------------------------------------
# 2. Rule A: 3+ title transfers within 30 years (excluding MOD / release)
# ---------------------------------------------------------------------------
def test_title_transfer_classifier_excludes_mod_mortgage_discharge_and_release():
    assert is_title_transfer_deed(_make_entry("1", "2024", nature="Sale deed")) is True
    assert is_title_transfer_deed(_make_entry("2", "2020", nature="Settlement deed")) is True
    assert is_title_transfer_deed(_make_entry("3", "2018", nature="Partition deed")) is True
    assert is_title_transfer_deed(_make_entry("4", "2022", nature="Deposit of Title Deeds (MODTD)")) is False
    assert is_title_transfer_deed(_make_entry("5", "2023", nature="Receipt / Mortgage Discharge")) is False
    assert is_title_transfer_deed(_make_entry("6", "2021", nature="Release deed")) is False
    assert is_title_transfer_deed(_make_entry("7", "2019", nature="General Power of Attorney")) is False


def test_30yr_cutoff_skips_when_3_conveyances_within_30y_and_pr_older_than_30y():
    chain = [
        _make_entry("500", "2024", nature="Sale deed"),
        _make_entry("300", "2015", nature="Settlement deed"),
        _make_entry("120", "2002", nature="Sale deed"),
    ]
    skip, info = should_skip_30yr_transfer_cutoff(1990, chain, reference_year=2026)
    assert skip is True
    assert info["conveyance_transfers_within_30y"] == 3
    assert info["pr_age_years"] == 36

    # PR not older than 30 years (1998 -> 28 years) must NOT be skipped
    skip_recent, _ = should_skip_30yr_transfer_cutoff(1998, chain, reference_year=2026)
    assert skip_recent is False


def test_30yr_cutoff_ignores_mod_and_release_in_transfer_count():
    chain = [
        _make_entry("500", "2024", nature="Sale deed"),
        _make_entry("400", "2022", nature="Deposit of Title Deeds (MOD)"),
        _make_entry("401", "2023", nature="Receipt"),
        _make_entry("350", "2020", nature="Release deed"),
        _make_entry("200", "2012", nature="Sale deed"),
    ]
    # Only 2 genuine title transfers within 30 years -> must NOT skip 1990 PR
    skip, info = should_skip_30yr_transfer_cutoff(1990, chain, reference_year=2026)
    assert skip is False
    assert info["conveyance_transfers_within_30y"] == 2


# ---------------------------------------------------------------------------
# 3. Rule B: Layout multi-PR fan-out (subsequent resale vs direct first sale)
# ---------------------------------------------------------------------------
def test_layout_fanout_subsequent_resale_vs_direct_first_sale():
    cites_5 = [{"formatted": f"{i}/2010", "doc_no": str(i), "year": "2010"} for i in range(10, 15)]

    # Depth 0: Target deed itself cites 5 layout PRs -> direct first sale
    target_ent = _make_entry("901", "2024", extent_sqft=2400.0)
    cls0 = classify_layout_multi_pr(target_ent, 0, cites_5, target_extent_sqft=2400.0)
    assert cls0["mode"] == "DIRECT_LAYOUT_FIRST_SALE"
    assert cls0["is_direct_layout_first_sale"] is True

    # Depth 1: Promoter POA / larger layout deed (2 acres) -> direct first sale
    poa_ent = _make_entry("500", "2020", nature="General Power of Attorney", extent_raw="2.00 acre", extent_sqft=87120.0)
    cls1_layout = classify_layout_multi_pr(poa_ent, 1, cites_5, target_extent_sqft=2400.0)
    assert cls1_layout["mode"] == "DIRECT_LAYOUT_FIRST_SALE"
    assert cls1_layout["is_direct_layout_first_sale"] is True

    # Depth 1: Prior individual plot sale (2400 sq.ft) -> subsequent resale!
    prev_plot_sale = _make_entry("600", "2018", nature="Sale deed", extent_raw="2400 sq.ft", extent_sqft=2400.0)
    cls1_resale = classify_layout_multi_pr(prev_plot_sale, 1, cites_5, target_extent_sqft=2400.0)
    assert cls1_resale["mode"] == "SUBSEQUENT_SALE_LAYOUT_FANOUT"
    assert cls1_resale["is_direct_layout_first_sale"] is False


# ---------------------------------------------------------------------------
# 4. Full EC-First Orchestration Tests (0-hit EC chain, Delta EC, Pruning, First Sale)
# ---------------------------------------------------------------------------
def test_ec_first_resolves_all_prs_from_ec_with_zero_extra_portal_hits(tmp_path):
    root = _make_entry("500", "2024", pr_docs=[("300", "2018")])
    pr1 = _make_entry("300", "2018", pr_docs=[("100", "2010")])
    pr2 = _make_entry("100", "2010", pr_docs=[])

    ec_calls = []
    doc_calls = []

    def fake_ec_runner(engine_a_run_dir, delta_filter=None):
        ec_calls.append(delta_filter)
        plan = ECMatrixPlanner.plan_from_engine_a_run(engine_a_run_dir)
        return {
            "success": True,
            "audit_status": "VERIFIED_EXHAUSTIVE",
            "audit_blockers": [],
            "plan": plan,
            "master_ledger": {"transactions": [root, pr1, pr2]},
        }

    def fake_doc_fetcher(**kwargs):
        doc_calls.append((kwargs["doc_no"], kwargs["year"]))
        return {"success": False, "error": "SHOULD_NOT_BE_CALLED"}

    lineage, _ = ECFirstPRResolver.run_ec_first_pipeline(
        root_doc_no="500",
        root_year="2024",
        root_sro_id="20445:1",
        root_sro_name="Trichy Joint 1",
        district_id="20034",
        run_folder=str(tmp_path),
        prefetched_root_portal=_make_portal_res(root),
        prefetched_root_pdf_res=_make_pdf_res(root),
        ec_runner=fake_ec_runner,
        doc_fetcher=fake_doc_fetcher,
        reference_year=2026,
    )

    assert len(ec_calls) == 1 and ec_calls[0] is None
    assert doc_calls == []
    assert lineage["portal_hit_savings"]["resolved_from_ec_count"] == 2
    assert lineage["portal_hit_savings"]["fetched_via_portal_count"] == 0
    assert lineage["portal_hit_savings"]["delta_ec_passes"] == 0
    assert "300/2018" in lineage["master_deeds"]
    assert "100/2010" in lineage["master_deeds"]


def test_ec_first_fetches_missing_pr_and_triggers_delta_ec_for_new_parent_survey(tmp_path):
    root = _make_entry("1579", "2021", village="Ward -AG (K.Abishekapuram)", survey_raw="173/2H", pr_docs=[("2776", "1983")])
    missing_pr = _make_entry("2776", "1983", village="K-Abishekapuram", survey_raw="173/2", extent_raw="0.42 acre", extent_sqft=18295.2)

    ec_calls = []
    doc_calls = []

    def fake_ec_runner(engine_a_run_dir, delta_filter=None):
        ec_calls.append(delta_filter)
        plan = ECMatrixPlanner.plan_from_engine_a_run(engine_a_run_dir)
        txns = [root] if delta_filter is None else [root, missing_pr]
        return {
            "success": True,
            "audit_status": "VERIFIED_EXHAUSTIVE",
            "audit_blockers": [],
            "plan": plan,
            "master_ledger": {"transactions": txns},
        }

    def fake_doc_fetcher(**kwargs):
        doc_calls.append((kwargs["doc_no"], kwargs["year"]))
        if kwargs["doc_no"] == "2776" and kwargs["year"] == "1983":
            return _make_portal_res(missing_pr)
        return {"success": False, "error": "NO_RECORDS_FOUND"}

    lineage, _ = ECFirstPRResolver.run_ec_first_pipeline(
        root_doc_no="1579",
        root_year="2021",
        root_sro_id="20445:1",
        root_sro_name="Trichy Joint 1",
        district_id="20034",
        run_folder=str(tmp_path),
        prefetched_root_portal=_make_portal_res(root),
        prefetched_root_pdf_res=_make_pdf_res(root),
        ec_runner=fake_ec_runner,
        doc_fetcher=fake_doc_fetcher,
        reference_year=2026,
    )

    assert doc_calls == [("2776", "1983")]
    assert len(ec_calls) == 2
    assert ec_calls[0] is None
    assert isinstance(ec_calls[1], dict) and ec_calls[1]["pass_no"] == 2
    assert lineage["portal_hit_savings"]["fetched_via_portal_count"] == 1
    assert lineage["portal_hit_savings"]["delta_ec_passes"] == 1

    # Verify delta filter narrows strictly to the newly discovered survey 173/2
    full_plan = ECMatrixPlanner.plan_from_engine_a_run(str(tmp_path))
    d_unions, _d_jobs, has_new = ECEngineOrchestrator._filter_plan_for_delta(full_plan, ec_calls[1])
    assert has_new is True
    delta_surveys = [tuple(sv) for u in d_unions for sv in u["surveys"]]
    assert ("173", "2") in delta_surveys
    assert ("173", "2H") not in delta_surveys


def test_ec_first_fetches_old_pr_but_skips_delta_when_3_transfers_within_30y(tmp_path):
    # Chain: 500/2024 -> 300/2016 (EC) -> 120/2004 (EC) -> 88/1990 (missing, >30y, new village)
    # Blueprint: ALWAYS fetch 88/1990; keep deed; do NOT Delta-EC its older geography.
    # Layout missing PRs 11/2008 & 12/2008 are also fetched (no silent skip).
    root = _make_entry("500", "2024", nature="Sale deed", extent_sqft=2400.0, pr_docs=[("300", "2016")])
    pr1 = _make_entry("300", "2016", nature="Sale deed", extent_sqft=2400.0, pr_docs=[("120", "2004"), ("10", "2008"), ("11", "2008"), ("12", "2008")])
    pr2 = _make_entry("120", "2004", nature="Sale deed", extent_sqft=2400.0, pr_docs=[("88", "1990")])
    pr_ec_layout = _make_entry("10", "2008", nature="Sale deed", extent_sqft=21780.0, pr_docs=[])
    missing_old = _make_entry("88", "1990", village="OldPiratiyur", survey_raw="100/1", extent_sqft=2400.0, pr_docs=[])
    missing_l11 = _make_entry("11", "2008", village="K-Abishekapuram", survey_raw="173/2H", extent_sqft=21780.0, pr_docs=[])
    missing_l12 = _make_entry("12", "2008", village="K-Abishekapuram", survey_raw="173/2H", extent_sqft=21780.0, pr_docs=[])

    doc_calls = []
    ec_calls = []

    def fake_ec_runner(engine_a_run_dir, delta_filter=None):
        ec_calls.append(delta_filter)
        plan = ECMatrixPlanner.plan_from_engine_a_run(engine_a_run_dir)
        return {
            "success": True,
            "audit_status": "VERIFIED_EXHAUSTIVE",
            "audit_blockers": [],
            "plan": plan,
            "master_ledger": {"transactions": [root, pr1, pr2, pr_ec_layout]},
        }

    def fake_doc_fetcher(**kwargs):
        doc_calls.append((kwargs["doc_no"], kwargs["year"]))
        by = {("88", "1990"): missing_old, ("11", "2008"): missing_l11, ("12", "2008"): missing_l12}
        ent = by.get((kwargs["doc_no"], kwargs["year"]))
        return _make_portal_res(ent) if ent else {"success": False, "error": "NO_RECORDS_FOUND"}

    lineage, _ = ECFirstPRResolver.run_ec_first_pipeline(
        root_doc_no="500",
        root_year="2024",
        root_sro_id="20445:1",
        root_sro_name="Trichy Joint 1",
        district_id="20034",
        run_folder=str(tmp_path),
        prefetched_root_portal=_make_portal_res(root),
        prefetched_root_pdf_res=_make_pdf_res(root),
        ec_runner=fake_ec_runner,
        doc_fetcher=fake_doc_fetcher,
        reference_year=2026,
    )

    assert ("88", "1990") in doc_calls
    assert ("11", "2008") in doc_calls
    assert ("12", "2008") in doc_calls
    assert "88/1990" in lineage["master_deeds"]
    assert "10/2008" in lineage["master_deeds"]
    codes_by_doc = {p["doc_id"]: p["reason_code"] for p in lineage["pruned_pr_deeds"]}
    assert codes_by_doc["88/1990"] == KEEP_PR_DEED_WITHOUT_DELTA_EC
    assert lineage["master_deeds"]["88/1990"]["delta_ec_eligible"] is False
    # OldPiratiyur from 88/1990 must NOT trigger Delta EC under the 3-transfer / >30y rule.
    assert all(c is None or not isinstance(c, dict) for c in ec_calls) or lineage["portal_hit_savings"]["delta_ec_passes"] == 0


def test_immediate_old_pr_with_new_survey_still_runs_delta_ec(tmp_path):
    # Root cites only one PR from 1985 (>30y) with a different survey — still Delta EC (immediate PR).
    root = _make_entry("208", "2005", village="Piratiyur", survey_raw="274/1A3A", pr_docs=[("3292", "1985")])
    missing_pr = _make_entry("3292", "1985", village="OldPiratiyur", survey_raw="50/1", extent_sqft=3205.0, pr_docs=[])
    ec_calls = []
    doc_calls = []

    def fake_ec_runner(engine_a_run_dir, delta_filter=None):
        ec_calls.append(delta_filter)
        plan = ECMatrixPlanner.plan_from_engine_a_run(engine_a_run_dir)
        txns = [root] if delta_filter is None else [root, missing_pr]
        return {
            "success": True,
            "audit_status": "VERIFIED_EXHAUSTIVE",
            "audit_blockers": [],
            "plan": plan,
            "master_ledger": {"transactions": txns},
        }

    def fake_doc_fetcher(**kwargs):
        doc_calls.append((kwargs["doc_no"], kwargs["year"]))
        if kwargs["doc_no"] == "3292":
            return _make_portal_res(missing_pr)
        return {"success": False}

    lineage, _ = ECFirstPRResolver.run_ec_first_pipeline(
        root_doc_no="208",
        root_year="2005",
        root_sro_id="20445:1",
        root_sro_name="Trichy Joint 1",
        district_id="20034",
        run_folder=str(tmp_path),
        prefetched_root_portal=_make_portal_res(root),
        prefetched_root_pdf_res=_make_pdf_res(root),
        ec_runner=fake_ec_runner,
        doc_fetcher=fake_doc_fetcher,
        reference_year=2026,
    )

    assert doc_calls == [("3292", "1985")]
    assert lineage["portal_hit_savings"]["delta_ec_passes"] == 1
    assert lineage["master_deeds"]["3292/1985"]["delta_ec_eligible"] is True
    assert isinstance(ec_calls[1], dict) and ec_calls[1]["pass_no"] == 2


def test_unfetchable_missing_pr_is_named_gap_not_silent(tmp_path):
    root = _make_entry("208", "2005", pr_docs=[("3292", "1991")])
    doc_calls = []

    def fake_ec_runner(engine_a_run_dir, delta_filter=None):
        plan = ECMatrixPlanner.plan_from_engine_a_run(engine_a_run_dir)
        return {
            "success": True,
            "audit_status": "VERIFIED_EXHAUSTIVE",
            "audit_blockers": [],
            "plan": plan,
            "master_ledger": {"transactions": [root]},
        }

    def fake_doc_fetcher(**kwargs):
        doc_calls.append((kwargs["doc_no"], kwargs["year"]))
        return {"success": False, "error": "NO_RECORDS_FOUND"}

    lineage, _ = ECFirstPRResolver.run_ec_first_pipeline(
        root_doc_no="208",
        root_year="2005",
        root_sro_id="20445:1",
        root_sro_name="Trichy Joint 1",
        district_id="20034",
        run_folder=str(tmp_path),
        prefetched_root_portal=_make_portal_res(root),
        prefetched_root_pdf_res=_make_pdf_res(root),
        ec_runner=fake_ec_runner,
        doc_fetcher=fake_doc_fetcher,
        reference_year=2026,
    )

    assert doc_calls == [("3292", "1991")]
    gaps = {m["doc_id"]: m for m in lineage["missing_pr_deeds"]}
    assert "3292/1991" in gaps
    assert gaps["3292/1991"]["reason"] == "NOT_FOUND_ON_PORTAL"
    assert "manual check required" in gaps["3292/1991"]["report_gap"].lower()
    assert "3292/1991" not in lineage["master_deeds"]


def test_should_run_delta_ec_immediate_overrides_30yr_cutoff():
    chain = [
        _make_entry("500", "2024"),
        _make_entry("300", "2016"),
        _make_entry("120", "2004"),
    ]
    run, info = should_run_delta_ec_for_fetched_pr(1990, chain, is_immediate_pr=True, reference_year=2026)
    assert run is True
    assert info["delta_decision"] == "RUN_DELTA_IMMEDIATE_PR"
    skip, _ = should_skip_30yr_transfer_cutoff(1990, chain, reference_year=2026)
    assert skip is True  # cutoff fires, but immediate PR still runs Delta
    run2, info2 = should_run_delta_ec_for_fetched_pr(1990, chain, is_immediate_pr=False, reference_year=2026)
    assert run2 is False
    assert info2["delta_decision"] == KEEP_PR_DEED_WITHOUT_DELTA_EC


def test_direct_layout_first_sale_checks_all_prs_and_reports_combined_extent(tmp_path):
    root = _make_entry(
        "901", "2024",
        nature="Sale deed",
        extent_raw="2400.0 SQUARE FEET",
        extent_sqft=2400.0,
        pr_docs=[("21", "2015"), ("22", "2015"), ("23", "2015")],
        doc_remarks="DTCP No. 88/2023 approved layout plot sale.",
        executants=["Layout Promoter Co"],
        claimants=["First Plot Buyer"],
    )
    p21 = _make_entry("21", "2015", extent_raw="0.50 acre", extent_sqft=21780.0, executants=["Orig Owner 1"], claimants=["Layout Promoter Co"])
    p22 = _make_entry("22", "2015", extent_raw="0.75 acre", extent_sqft=32670.0, executants=["Orig Owner 2"], claimants=["Layout Promoter Co"])
    p23 = _make_entry("23", "2015", extent_raw="50 cents", extent_sqft=21780.0, executants=["Orig Owner 3"], claimants=["Layout Promoter Co"])

    doc_calls = []

    def fake_ec_runner(engine_a_run_dir, delta_filter=None):
        plan = ECMatrixPlanner.plan_from_engine_a_run(engine_a_run_dir)
        # Only 21/2015 is in Pass-1 EC; 22/2015 and 23/2015 must be fetched!
        return {
            "success": True,
            "audit_status": "VERIFIED_EXHAUSTIVE",
            "audit_blockers": [],
            "plan": plan,
            "master_ledger": {"transactions": [root, p21]},
        }

    def fake_doc_fetcher(**kwargs):
        doc_calls.append((kwargs["doc_no"], kwargs["year"]))
        by_no = {"22": p22, "23": p23}
        ent = by_no.get(kwargs["doc_no"])
        return _make_portal_res(ent) if ent else {"success": False}

    lineage, _ = ECFirstPRResolver.run_ec_first_pipeline(
        root_doc_no="901",
        root_year="2024",
        root_sro_id="20445:1",
        root_sro_name="Trichy Joint 1",
        district_id="20034",
        run_folder=str(tmp_path),
        prefetched_root_portal=_make_portal_res(root),
        prefetched_root_pdf_res=_make_pdf_res(root),
        ec_runner=fake_ec_runner,
        doc_fetcher=fake_doc_fetcher,
        reference_year=2026,
    )

    assert sorted(doc_calls) == [("22", "2015"), ("23", "2015")]
    lpe = lineage["layout_parent_extents"]
    assert lpe["applicable"] is True
    assert lpe["is_direct_layout_first_sale"] is True
    assert lpe["parent_deeds_total"] == 3
    assert lpe["parent_deeds_with_extent"] == 3
    # 21780 + 32670 + 21780 = 76230 sq.ft = 1.75 acres = 175 cents
    assert abs(lpe["combined_parent_extent_sqft"] - 76230.0) < 0.01
    assert abs(lpe["combined_parent_extent_acres"] - 1.75) < 0.001
    assert abs(lpe["combined_parent_extent_cents"] - 175.0) < 0.01
    assert lpe["target_within_combined_parent"] is True

    # Now run Engine C + Customer Report HTML on this run folder
    with open(tmp_path / "02_pdf_detailed_extraction.json", "w", encoding="utf-8") as fp:
        json.dump(_make_pdf_res(root), fp)
    with open(tmp_path / "04_unified_master_property_ledger_1975_2026.json", "w", encoding="utf-8") as fp:
        json.dump({"audit_status": "VERIFIED_EXHAUSTIVE", "audit_blockers": [], "transactions": [root, p21, p22, p23]}, fp)

    report = TitleScrutinyEngine.scrutinize_run(run_dir=str(tmp_path), target_plot="26")
    audit = report["title_scrutiny_audit"]
    assert audit["layout_parent_extent_summary"]["applicable"] is True
    assert abs(audit["layout_parent_extent_summary"]["combined_parent_extent_sqft"] - 76230.0) < 0.01
    assert any("DTCP" in a.upper() for a in audit["remarks_intelligence_summary"]["layout_approvals"])

    with open(tmp_path / "07_title_tree.json", "r", encoding="utf-8") as fp:
        tree = json.load(fp)
    html = render_customer_scrutiny_report_html(report, tree)
    assert "Layout Parent Prior Deeds" in html
    assert "76,230.00 sq.ft" in html
    assert "1.7500 acres" in html
    assert "DTCP No. 88/2023" in html


def test_engine_c_does_not_flag_kept_without_delta_pr_as_missing_handoff(tmp_path):
    root = _make_entry("500", "2024", nature="Sale deed", pr_docs=[("300", "2016")], executants=["Owner B"], claimants=["Owner C"])
    pr1 = _make_entry("300", "2016", nature="Sale deed", pr_docs=[("120", "2004")], executants=["Owner A"], claimants=["Owner B"])
    pr2 = _make_entry("120", "2004", nature="Sale deed", pr_docs=[("88", "1990")], executants=["Orig Owner"], claimants=["Owner A"])
    pr_old = _make_entry("88", "1990", nature="Sale deed", pr_docs=[], executants=["Earlier"], claimants=["Orig Owner"])

    with open(tmp_path / "02_pdf_detailed_extraction.json", "w", encoding="utf-8") as fp:
        json.dump(_make_pdf_res(root), fp)
    with open(tmp_path / "04_unified_master_property_ledger_1975_2026.json", "w", encoding="utf-8") as fp:
        json.dump({"audit_status": "VERIFIED_EXHAUSTIVE", "audit_blockers": [], "transactions": [root, pr1, pr2, pr_old]}, fp)
    with open(tmp_path / "master_lineage_graph.json", "w", encoding="utf-8") as fp:
        json.dump({
            "resolution_mode": "EC_FIRST_LAZY_PR",
            "pruned_pr_deeds": [
                {
                    "doc_id": "88/1990",
                    "cited_by": "120/2004",
                    "reason_code": KEEP_PR_DEED_WITHOUT_DELTA_EC,
                    "legacy_reason_code": SKIP_30YR_TRANSFER_CUTOFF,
                    "pr_age_years": 36,
                    "conveyance_transfers_within_30y": 3,
                    "fetched": True,
                }
            ],
            "missing_pr_deeds": [],
            "portal_hit_savings": {"resolved_from_ec_count": 2, "fetched_via_portal_count": 1, "pruned_count": 1, "delta_ec_passes": 0},
        }, fp)

    report = TitleScrutinyEngine.scrutinize_run(run_dir=str(tmp_path), target_plot="26")
    audit = report["title_scrutiny_audit"]
    missing_handoffs = [
        h for h in audit["llm_handoff_candidates"]
        if h.get("reason_code") == LLMHandoffReasonCode.MISSING_PR_DEED and h.get("document_id") == "88/1990"
    ]
    assert missing_handoffs == []
    assert audit["pr_pruning_summary"]["pruned_count"] == 1

    with open(tmp_path / "07_title_tree.json", "r", encoding="utf-8") as fp:
        tree = json.load(fp)
    html = render_customer_scrutiny_report_html(report, tree)
    assert "older than 30 years" in html
    assert "fetched and kept" in html
