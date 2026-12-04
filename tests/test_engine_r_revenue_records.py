"""Comprehensive offline tests for Engine R (TN Revenue Records & Cadastral Verification).

PROVISIONAL FIXTURE NOTE (Amendment #7):
All test fixtures below carry ``fixture_provenance = "PROVISIONAL_HAND_BUILT_PRE_PHASE2"``.
Phase 1 completion is provisional until Phase 2's sanitized live portal responses
calibrate and re-verify ``patta_document_parser.py`` before Phase 3 begins.

Zero network calls are allowed (enforced by socket monkeypatch + blocked_network).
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

from engines.engine_r import (
    ClassificationRiskStatus,
    ExtentCheckStatus,
    IdentityGateStatus,
    ParcelScopeExpectation,
    PattadarMatchStatus,
    RecordType,
    RevenueCacheAndBudget,
    RevenueCrosscheckEngine,
    RevenueIdentityResolver,
    TNGIS_CAPTCHA_POLICY,
    TNGIS_PORTAL_LIMIT_STATUS,
    TenureRegime,
    compute_extent_sqft_and_precision,
    normalize_revenue_record,
    parse_revenue_text,
    registration_to_revenue_district,
    render_cadastral_visual,
    write_revenue_verification_log,
)
from engines.engine_c.analyze_only import run_analyze_only
from engines.engine_c.title_scrutiny_engine import TitleRiskStatus, TitleScrutinyEngine

from test_scrutiny_rules_v1 import _base_chain, _make_entry, _write_run
from test_customer_report_and_tamil_fix import CUSTOMER_FORBIDDEN_PATTERNS

PROVISIONAL = "PROVISIONAL_HAND_BUILT_PRE_PHASE2"


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("zero network calls allowed in Phase 1 Engine R tests")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


# --------------------------------------------------------------------------- 1. Location & 4 Regimes
@pytest.mark.parametrize("reg_dist, sro, expected", [
    ("Chennai South", "Saidapet Joint I", "Chennai"),
    ("Tambaram", "Tambaram", "Chengalpattu"),
    ("Palayamkottai", "Palayamkottai Joint I", "Tirunelveli"),
    ("Karaikudi", "Karaikudi Joint I", "Sivagangai"),
    ("Trichy", "Trichy Joint 1", "Tiruchirappalli"),
    ("திருச்சிராப்பள்ளி", "", "Tiruchirappalli"),
    ("Unknown Imaginary Zone", "", None),
])
def test_registration_to_revenue_district_mapping(reg_dist, sro, expected):
    assert registration_to_revenue_district(reg_dist, sro) == expected


def test_identity_resolver_classifies_all_four_tn_tenure_regimes():
    # 1. Urban TSLR (golden 1579/2021 shape)
    urban_prof = RevenueIdentityResolver.resolve(
        target_property={
            "district": "Trichy",
            "taluk": "Tiruchirappalli West",
            "sro_name": "Trichy Joint 1",
            "survey_number": "173/2H",
            "identity_fingerprint": {"plot": "26", "property_class": "LAYOUT_PLOT", "surveys": [["173", "2H"]]},
        },
        root_entry={
            "schedules": [{
                "village": "Ward -AG (K.Abishekapuram)",
                "raw_text": "Ward AG, Block 14, T.S.No 13, Old S.F.No 173/2H, Plot No. 26",
            }],
        },
    )
    assert urban_prof["tenure_regime"] == TenureRegime.URBAN_TSLR
    assert urban_prof["parcel_scope_expectation"] == ParcelScopeExpectation.LAYOUT_PLOT_PARENT_SURVEY
    assert urban_prof["location"]["revenue_district"] == "Tiruchirappalli"
    assert urban_prof["location"]["revenue_village_or_town"] == "K.Abishekapuram"
    assert urban_prof["urban_tslr"]["ward"] == "AG"
    assert urban_prof["urban_tslr"]["block"] == "14"
    assert urban_prof["urban_tslr"]["ts_no"] == "13"
    assert urban_prof["lookup_ready"] is True

    # 2. Rural Ryotwari
    rural_prof = RevenueIdentityResolver.resolve(
        target_property={
            "district": "Thanjavur",
            "taluk": "Orathanadu",
            "survey_number": "45/2B",
            "identity_fingerprint": {"property_class": "LAND_PARCEL", "surveys": [["45", "2B"]]},
        },
        root_entry={
            "schedules": [{
                "village": "Pappanadu Village",
                "raw_text": "S.F.No. 45/2B, Patta No. 812, Punjai land",
            }],
        },
    )
    assert rural_prof["tenure_regime"] == TenureRegime.RURAL_RYOTWARI
    assert rural_prof["parcel_scope_expectation"] == ParcelScopeExpectation.INDIVIDUAL_PARCEL
    assert rural_prof["rural_or_natham"]["survey_no"] == "45"
    assert rural_prof["rural_or_natham"]["subdivision_no"] == "2B"
    assert "812" in rural_prof["deed_cited_patta_numbers"]
    assert rural_prof["lookup_ready"] is True

    # 3. Grama Natham
    natham_prof = RevenueIdentityResolver.resolve(
        target_property={
            "district": "Madurai",
            "taluk": "Melur",
            "survey_number": "112/4",
            "identity_fingerprint": {"property_class": "HOUSE_SITE", "surveys": [["112", "4"]]},
        },
        root_entry={
            "schedules": [{
                "village": "Keelavalavu",
                "raw_text": "கிராம நத்தம் சர்வே எண் 112/4, பழைய நத்தம் பட்டா எண் 305",
            }],
        },
    )
    assert natham_prof["tenure_regime"] == TenureRegime.GRAMA_NATHAM
    assert "305" in natham_prof["deed_cited_patta_numbers"]

    # 4. Transitional Semi-Urban (Ward present, T.S.No missing, rural S.F.No present)
    trans_prof = RevenueIdentityResolver.resolve(
        target_property={
            "district": "Tiruchirappalli",
            "taluk": "Srirangam",
            "survey_number": "210/3A",
            "identity_fingerprint": {"surveys": [["210", "3A"]]},
        },
        root_entry={
            "schedules": [{
                "village": "Ward -B (Srirangam)",
                "raw_text": "Ward B, S.F.No. 210/3A (annexed corporation area)",
            }],
        },
    )
    assert trans_prof["tenure_regime"] == TenureRegime.TRANSITIONAL_SEMI_URBAN


# --------------------------------------------------------------------------- 2. Amendment #1: Rounding-Aware Extent Tolerance
def test_rural_half_are_rounding_does_not_false_alarm_on_2340_sqft_parcel():
    # Rural Chitta 0 Ha - 2.00 Are = 2,152.78 sq.ft; precision unit = 0.5 Are (538.20 sq.ft)
    ext_2a = compute_extent_sqft_and_precision(hectares=0, ares=2.0, record_type=RecordType.PATTA_CHITTA)
    assert ext_2a["precision_unit_sqft"] == pytest.approx(538.1955, abs=0.05)

    # Case A: 2,340 sq.ft deed vs 2,152.78 sq.ft (8.7% <= 10%) -> EXTENT_MATCHED
    rec_2a = normalize_revenue_record({
        "record_type": RecordType.PATTA_CHITTA, "hectares": 0, "ares": 2.0,
        "fixture_provenance": PROVISIONAL,
    })
    res_a = RevenueCrosscheckEngine.evaluate_extent(
        gate_status=IdentityGateStatus.CONFIRMED_EXACT,
        parcel_scope=ParcelScopeExpectation.INDIVIDUAL_PARCEL,
        deed_extent_sqft=2340.0,
        deed_extent_kind="LAND",
        record=rec_2a,
    )
    assert res_a["status"] == ExtentCheckStatus.EXTENT_MATCHED

    # Case B (THE BUG CAUGHT BY REVIEW): 2,340 sq.ft deed vs rural Chitta 2.50 Are (2,690.98 sq.ft)
    # Diff is -350.98 sq.ft (-13.0% > 10%), but WITHIN 0.5 Are (538.20 sq.ft) rounding unit!
    rec_25a = normalize_revenue_record({
        "record_type": RecordType.PATTA_CHITTA, "hectares": 0, "ares": 2.5,
        "fixture_provenance": PROVISIONAL,
    })
    res_b = RevenueCrosscheckEngine.evaluate_extent(
        gate_status=IdentityGateStatus.CONFIRMED_EXACT,
        parcel_scope=ParcelScopeExpectation.INDIVIDUAL_PARCEL,
        deed_extent_sqft=2340.0,
        deed_extent_kind="LAND",
        record=rec_25a,
    )
    assert res_b["status"] == ExtentCheckStatus.EXTENT_WITHIN_ROUNDING_TOLERANCE

    # Case C: 2,600 sq.ft deed vs 2.00 Are (2,152.78 sq.ft): +20.8% > 10%, still <= 538.20 sq.ft -> ROUNDING, NOT HIGH ALERT!
    res_c = RevenueCrosscheckEngine.evaluate_extent(
        gate_status=IdentityGateStatus.CONFIRMED_EXACT,
        parcel_scope=ParcelScopeExpectation.INDIVIDUAL_PARCEL,
        deed_extent_sqft=2600.0,
        deed_extent_kind="LAND",
        record=rec_2a,
    )
    assert res_c["status"] == ExtentCheckStatus.EXTENT_WITHIN_ROUNDING_TOLERANCE

    # Case D: 3,000 sq.ft deed vs 2.00 Are (2,152.78 sq.ft): +847.22 sq.ft > max(10%, 538.20) -> EXTENT_DEFICIT_HIGH_ALERT!
    res_d = RevenueCrosscheckEngine.evaluate_extent(
        gate_status=IdentityGateStatus.CONFIRMED_EXACT,
        parcel_scope=ParcelScopeExpectation.INDIVIDUAL_PARCEL,
        deed_extent_sqft=3000.0,
        deed_extent_kind="LAND",
        record=rec_2a,
    )
    assert res_d["status"] == ExtentCheckStatus.EXTENT_DEFICIT_HIGH_ALERT

    # Case E: Urban TSLR (1 sq.m = 10.76 sq.ft precision): 2,650 vs 2,340 sq.ft (+13.2%) -> EXTENT_DEFICIT_HIGH_ALERT!
    rec_tslr = normalize_revenue_record({
        "record_type": RecordType.TSLR_EXTRACT, "hectares": 0, "ares": 2, "sq_meters": 17.4,
        "fixture_provenance": PROVISIONAL,
    })
    res_e = RevenueCrosscheckEngine.evaluate_extent(
        gate_status=IdentityGateStatus.CONFIRMED_EXACT,
        parcel_scope=ParcelScopeExpectation.INDIVIDUAL_PARCEL,
        deed_extent_sqft=2650.0,
        deed_extent_kind="LAND",
        record=rec_tslr,
    )
    assert res_e["status"] == ExtentCheckStatus.EXTENT_DEFICIT_HIGH_ALERT


def test_layout_plot_parent_containment_and_apartment_uds_rules():
    # Golden 1579/2021 layout plot: 2,340 sq.ft plot inside 17 Are (18,298.65 sq.ft) mother TSLR
    rec_mother = normalize_revenue_record({
        "record_type": RecordType.TSLR_EXTRACT, "hectares": 0, "ares": 17, "sq_meters": 0,
        "fixture_provenance": PROVISIONAL,
    })
    res_plot = RevenueCrosscheckEngine.evaluate_extent(
        gate_status=IdentityGateStatus.CONFIRMED_PARENT_SURVEY,
        parcel_scope=ParcelScopeExpectation.LAYOUT_PLOT_PARENT_SURVEY,
        deed_extent_sqft=2340.0,
        deed_extent_kind="LAND",
        record=rec_mother,
        parent_deed_extent_sqft=18295.0,
    )
    assert res_plot["status"] == ExtentCheckStatus.CONTAINED_IN_PARENT_SURVEY
    assert res_plot["parent_deed_corroboration"]["within_tolerance"] is True

    # Apartment UDS vs built-up area guard
    rec_apt = normalize_revenue_record({
        "record_type": RecordType.TSLR_EXTRACT, "extent_sqft": 4800.0,
        "fixture_provenance": PROVISIONAL,
    })
    res_uds_ok = RevenueCrosscheckEngine.evaluate_extent(
        gate_status=IdentityGateStatus.CONFIRMED_PARENT_SURVEY,
        parcel_scope=ParcelScopeExpectation.APARTMENT_UDS_JOINT_PATTA,
        deed_extent_sqft=450.0,
        deed_extent_kind="UDS",
        record=rec_apt,
    )
    assert res_uds_ok["status"] == ExtentCheckStatus.UDS_CONTAINED_IN_JOINT_PATTA

    # Never compare built-up area against land extent!
    res_builtup = RevenueCrosscheckEngine.evaluate_extent(
        gate_status=IdentityGateStatus.CONFIRMED_PARENT_SURVEY,
        parcel_scope=ParcelScopeExpectation.APARTMENT_UDS_JOINT_PATTA,
        deed_extent_sqft=1450.0,
        deed_extent_kind="BUILT_UP",
        record=rec_apt,
    )
    assert res_builtup["status"] == ExtentCheckStatus.UDS_NOT_ON_RECORD


# --------------------------------------------------------------------------- 3. Amendment #2A: Uniform Identity Gate
def test_uniform_identity_gate_blocks_poramboke_alert_on_wrong_village_or_taluk():
    """CRITICAL (Amendment #2A): Even a Government Poramboke record MUST NOT fire
    GOVT_OR_RESTRICTED_HOLDING_ALERT or escalate risk if the Identity Gate fails
    (e.g. namesake village in a different taluk or wrong sub-division)."""
    prof = RevenueIdentityResolver.resolve(
        target_property={
            "district": "Tiruchirappalli",
            "taluk": "Tiruchirappalli West",
            "survey_number": "173/2H",
            "identity_fingerprint": {"surveys": [["173", "2H"]]},
        },
        root_entry={"schedules": [{"village": "K.Abishekapuram"}]},
    )
    wrong_taluk_poramboke = normalize_revenue_record({
        "record_type": RecordType.A_REGISTER,
        "district": "Tiruchirappalli",
        "taluk": "Lalgudi",  # DIFFERENT TALUK!
        "village_or_town": "K.Abishekapuram",
        "survey_no": "173",
        "subdivision_no": "2H",
        "land_classification": "அரசு புறம்போக்கு (ஏரி)",
        "poramboke_status": "Government Poramboke",
        "pattadars": ["அரசு புறம்போக்கு"],
        "fixture_provenance": PROVISIONAL,
    })
    res = RevenueCrosscheckEngine.verify(
        identity_profile=prof,
        revenue_records=[wrong_taluk_poramboke],
        deed_extent_sqft=2340.0,
        deed_extent_kind="LAND",
        current_owner_names=["B. Murugan"],
        prior_chain_parties=[],
    )
    assert res["overall_identity_gate"] == IdentityGateStatus.UNRESOLVED_LOCATION
    assert res["customer_display_allowed"] is False
    assert res["recommended_risk_floor"] == "CLEAR"
    assert res["high_risk_findings"] == []
    ev = res["evaluations"][0]
    assert ev["extent_check"]["status"] == ExtentCheckStatus.GATED_OUT
    assert ev["classification_check"]["status"] == ClassificationRiskStatus.GATED_OUT
    assert ev["pattadar_check"]["status"] == PattadarMatchStatus.GATED_OUT
    assert ev["cadastral_visual"]["render_allowed"] is False


# --------------------------------------------------------------------------- 4. Amendment #2B: Conservative Pattadar Precedence
def _rural_profile():
    return RevenueIdentityResolver.resolve(
        target_property={
            "district": "Thanjavur",
            "taluk": "Orathanadu",
            "survey_number": "45/2B",
            "identity_fingerprint": {"property_class": "LAND_PARCEL", "surveys": [["45", "2B"]]},
        },
        root_entry={"schedules": [{"village": "Pappanadu"}]},
    )


def _rural_record(pattadars, land_class="புன்செய் (Ryotwari Dry)", poramboke="Private"):
    return normalize_revenue_record({
        "record_type": RecordType.PATTA_CHITTA,
        "district": "Thanjavur",
        "taluk": "Orathanadu",
        "village_or_town": "Pappanadu",
        "survey_no": "45",
        "subdivision_no": "2B",
        "patta_no": "812",
        "hectares": 0,
        "ares": 2.0,
        "pattadars": pattadars,
        "land_classification": land_class,
        "poramboke_status": poramboke,
        "fixture_provenance": PROVISIONAL,
    })


def test_pattadar_precedence_joint_patta_stranger_on_exact_vs_parent_survey():
    prof_exact = _rural_profile()
    prior = [{"name": "ஆர். கணேசன்", "document_id": "2776/1983", "role": "claimant"}]

    # 1. Exact current owner -> MATCHES_CURRENT_OWNER
    r1 = RevenueCrosscheckEngine.verify(
        identity_profile=prof_exact,
        revenue_records=[_rural_record(["பி. முருகன்"])],
        deed_extent_sqft=2150.0, deed_extent_kind="LAND",
        current_owner_names=["B. Murugan"], prior_chain_parties=prior,
    )
    assert r1["primary_evaluation"]["pattadar_check"]["status"] == PattadarMatchStatus.MATCHES_CURRENT_OWNER
    assert r1["recommended_risk_floor"] == "CLEAR"

    # 2. Joint Patta on CONFIRMED_EXACT with current owner + UNEXPLAINED STRANGER -> conservative alert!
    r2 = RevenueCrosscheckEngine.verify(
        identity_profile=prof_exact,
        revenue_records=[_rural_record(["பி. முருகன்", "கே. செல்லதுரை"])],
        deed_extent_sqft=2150.0, deed_extent_kind="LAND",
        current_owner_names=["B. Murugan"], prior_chain_parties=prior,
    )
    assert r2["primary_evaluation"]["pattadar_check"]["status"] == (
        PattadarMatchStatus.MATCHES_CURRENT_OWNER_JOINT_WITH_UNEXPLAINED_COPATTADAR
    )
    assert r2["recommended_risk_floor"] == "CONDITIONAL_CLEAR"

    # 3. Joint Patta on CONFIRMED_PARENT_SURVEY (layout plot) with other plot co-owners -> MATCHES_CURRENT_OWNER_JOINT
    prof_plot = copy.deepcopy(prof_exact)
    prof_plot["parcel_scope_expectation"] = ParcelScopeExpectation.LAYOUT_PLOT_PARENT_SURVEY
    r3 = RevenueCrosscheckEngine.verify(
        identity_profile=prof_plot,
        revenue_records=[_rural_record(["பி. முருகன்", "கே. செல்லதுரை"])],
        deed_extent_sqft=1200.0, deed_extent_kind="LAND",
        current_owner_names=["B. Murugan"], prior_chain_parties=prior,
    )
    assert r3["overall_identity_gate"] == IdentityGateStatus.CONFIRMED_PARENT_SURVEY
    assert r3["primary_evaluation"]["pattadar_check"]["status"] == PattadarMatchStatus.MATCHES_CURRENT_OWNER_JOINT
    assert r3["recommended_risk_floor"] == "CLEAR"

    # 4. Prior chain owner only -> MATCHES_PRIOR_CHAIN_OWNER (cites exact PR doc)
    r4 = RevenueCrosscheckEngine.verify(
        identity_profile=prof_exact,
        revenue_records=[_rural_record(["ஆர். கணேசன்"])],
        deed_extent_sqft=2150.0, deed_extent_kind="LAND",
        current_owner_names=["B. Murugan"], prior_chain_parties=prior,
    )
    assert r4["primary_evaluation"]["pattadar_check"]["status"] == PattadarMatchStatus.MATCHES_PRIOR_CHAIN_OWNER
    assert "2776/1983" in r4["primary_evaluation"]["pattadar_check"]["matched_prior_doc_ids"]

    # 5. Stranger only -> STRANGER_NAME_MISMATCH_ALERT
    r5 = RevenueCrosscheckEngine.verify(
        identity_profile=prof_exact,
        revenue_records=[_rural_record(["கே. செல்லதுரை"])],
        deed_extent_sqft=2150.0, deed_extent_kind="LAND",
        current_owner_names=["B. Murugan"], prior_chain_parties=prior,
    )
    assert r5["primary_evaluation"]["pattadar_check"]["status"] == PattadarMatchStatus.STRANGER_NAME_MISMATCH_ALERT
    assert r5["recommended_risk_floor"] == "CONDITIONAL_CLEAR"

    # 6. Govt / Poramboke / Waterbody overrides private name -> GOVT_OR_RESTRICTED_HOLDING_ALERT + HIGH_RISK_DEFECT
    r6 = RevenueCrosscheckEngine.verify(
        identity_profile=prof_exact,
        revenue_records=[_rural_record(["பி. முருகன்"], land_class="அரசு புறம்போக்கு (ஓடை)", poramboke="Government Poramboke")],
        deed_extent_sqft=2150.0, deed_extent_kind="LAND",
        current_owner_names=["B. Murugan"], prior_chain_parties=prior,
    )
    assert r6["primary_evaluation"]["pattadar_check"]["status"] == PattadarMatchStatus.GOVT_OR_RESTRICTED_HOLDING_ALERT
    assert r6["recommended_risk_floor"] == "HIGH_RISK_DEFECT"


# --------------------------------------------------------------------------- 5. Amendments #3, #4, #5
def test_cache_budget_and_governance_constants(tmp_path):
    assert TNGIS_CAPTCHA_POLICY == "ONE_TIME_MANUAL_SESSION_LOGIN_ONLY"
    assert TNGIS_PORTAL_LIMIT_STATUS == "REPORTED_UNVERIFIED_UNKNOWN_UNTIL_MEASURED"

    cb = RevenueCacheAndBudget(cache_dir=str(tmp_path / "cache"), hourly_cap=2, daily_cap=5)
    cb.put_cached("k1", {"hello": "world"}, now=1000.0)
    assert cb.get_cached("k1", now=1100.0) == {"hello": "world"}

    ok1, _ = cb.can_make_live_request("tngis_gi", now=1000.0)
    assert ok1 is True
    cb.record_live_request("tngis_gi", endpoint="patta", now=1001.0)
    cb.record_live_request("tngis_gi", endpoint="patta", now=1002.0)
    ok3, msg3 = cb.can_make_live_request("tngis_gi", now=1003.0)
    assert ok3 is False
    assert "REPORTED_UNVERIFIED_UNKNOWN_UNTIL_MEASURED" in msg3


def test_cadastral_renderer_enforces_g1_basemap_gate_and_vector_svg(tmp_path):
    dummy_png = tmp_path / "bhuvan_tile.png"
    dummy_png.write_bytes(b"\x89PNG\r\n\x1a\nFAKE")

    rec = normalize_revenue_record({
        "record_type": RecordType.TSLR_EXTRACT,
        "district": "Tiruchirappalli",
        "taluk": "Tiruchirappalli West",
        "village_or_town": "K.Abishekapuram",
        "ward": "AG", "block": "14", "ts_no": "13",
        "hectares": 0, "ares": 17, "sq_meters": 0,
        "geometry": {"type": "Polygon", "coordinates": [[[78.680, 10.790], [78.681, 10.790], [78.681, 10.791], [78.680, 10.791], [78.680, 10.790]]]},
        "basemap_raster_path": str(dummy_png),
        "fixture_provenance": PROVISIONAL,
    })

    # Default allow_commercial_basemap_embed=False blocks raster tile, falls back cleanly to vector SVG
    vis = render_cadastral_visual(gate_status=IdentityGateStatus.CONFIRMED_PARENT_SURVEY, record=rec)
    assert vis["basemap_embed_status"] == "BLOCKED_PENDING_G1_CLEARANCE"
    assert vis["visual_mode"] == "VECTOR_POLYGON_SVG"
    assert vis["render_allowed"] is True
    assert "<svg " in vis["svg_markup"]
    assert not re.search(r"https?://", vis["svg_markup"])
    assert "official Field Measurement Book" in vis["svg_markup"]


# --------------------------------------------------------------------------- 6. Amendment #6 & #8 & End-to-End Customer Report
def test_monotonic_verdict_never_softens_and_audit_log_tracks_reclassification(tmp_path):
    parent, target = _base_chain()
    parent = copy.deepcopy(parent)
    target = copy.deepcopy(target)
    target["registration_particulars"]["sro_name"] = "Trichy Joint 1"
    target["schedules"][0].update({
        "district": "Trichy",
        "taluk": "Tiruchirappalli West",
        "village": "Ward -AG (K.Abishekapuram)",
        "raw_text": "Ward AG, Block 14, T.S.No 13, Old S.F.No 173/2H, Plot No. 26",
    })
    # Active undischarged mortgage -> Engine C verdict is CONDITIONAL_CLEAR
    mort = _make_entry(
        "1583/2021", "Deposit Of Title Deeds", ["B. Murugan"], ["பேங்க் ஆப் பேராடா"],
        date="11-Mar-2021", survey="173/2H", plot="26", pr_docs=["1579/2021"],
    )
    run = _write_run(tmp_path, [target, parent], [parent, target, mort])
    # Provide a valid certified ec_query_plan.json so Engine B certifies coverage COMPLETE
    (Path(run) / "ec_query_plan.json").write_text(
        json.dumps({
            "queries": [{
                "query_id": "Q1",
                "sro_name": "Woriyur",
                "windows": [{
                    "date_start": "01-Jan-1975",
                    "date_end": "03-Dec-2026",
                    "status": "MATCHED",
                    "search_count": 3,
                    "pdf_record_count": 3,
                }],
            }],
        }),
        encoding="utf-8",
    )

    # Run 1: Provisional TSLR Extract standing in prior chain owner's name (mutation pending)
    rev_file = tmp_path / "tslr_1579.json"
    tslr_payload = {
        "fixture_provenance": PROVISIONAL,
        "record_type": RecordType.TSLR_EXTRACT,
        "district": "Tiruchirappalli",
        "taluk": "Tiruchirappalli West",
        "village_or_town": "K.Abishekapuram",
        "ward": "AG", "block": "14", "ts_no": "13",
        "old_survey_numbers": ["173/2H"],
        "patta_no": "4412",
        "hectares": 0, "ares": 17, "sq_meters": 0,
        "pattadars": ["R. Ganesan"],
        "land_classification": "Residential House Site (மனை)",
        "poramboke_status": "Private",
        "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [40, 0], [40, 60], [0, 60], [0, 0]]]},
    }
    rev_file.write_text(json.dumps(tslr_payload, ensure_ascii=False), encoding="utf-8")

    out1 = run_analyze_only(run, plot="26", revenue_files=[(str(rev_file), "TSLR_EXTRACT")], log_callback=lambda *_: None)
    assert out1["network_attempts_blocked"] == []
    assert out1["bundle"]["manifest"]["complete"] is True
    assert (Path(run) / "FINAL_OUTPUT" / "Revenue_Verification.json").is_file()

    audit1 = out1["report"]["title_scrutiny_audit"]
    assert audit1["overall_title_risk"] == TitleRiskStatus.CONDITIONAL_CLEAR
    assert audit1["revenue_verification"]["overall_identity_gate"] == IdentityGateStatus.CONFIRMED_PARENT_SURVEY
    assert audit1["revenue_verification"]["customer_display_allowed"] is True

    # Customer HTML hygiene check: ZERO forbidden tokens, includes Revenue section & SVG!
    customer_html = (Path(run) / "FINAL_OUTPUT" / "Scrutiny_Report.html").read_text(encoding="utf-8")
    hits = [pat for pat in CUSTOMER_FORBIDDEN_PATTERNS if re.search(pat, customer_html, re.I)]
    assert hits == [], f"Forbidden tokens leaked into customer report: {hits}"
    assert "5. Revenue &amp; Cadastral Records Verification" in customer_html
    assert "Mother / Parent Survey Record" in customer_html
    assert "4412" in customer_html
    assert "Indicative Cadastral Boundary Diagram" in customer_html

    # Run 2: Mutation completed to current owner B. Murugan — verdict MUST STAY CONDITIONAL_CLEAR (monotonic, never softens mortgage!)
    # AND append-only revenue_verification_log.json MUST record reclassification!
    tslr_payload["pattadars"] = ["பி. முருகன்"]
    # Keep same sha-independent key or test via write_revenue_verification_log directly + re-run
    rev_file.write_text(json.dumps(tslr_payload, ensure_ascii=False), encoding="utf-8")
    out2 = run_analyze_only(run, plot="26", revenue_files=[(str(rev_file), "TSLR_EXTRACT")], log_callback=lambda *_: None)
    audit2 = out2["report"]["title_scrutiny_audit"]
    assert audit2["overall_title_risk"] == TitleRiskStatus.CONDITIONAL_CLEAR  # Never softened to CLEAR!
    assert audit2["revenue_verification"]["verdict_escalation"]["escalated"] is False

    log_data = json.loads((Path(run) / "revenue_verification_log.json").read_text(encoding="utf-8"))
    assert log_data["run_count"] == 2
    assert len(log_data["runs"]) == 2
    # Prior file hash key is retained with absent_in_latest_run=True (zero silent deletion!)
    assert any(r.get("absent_in_latest_run") is True for r in log_data["records"])


def test_parse_revenue_text_handles_tamil_extract_and_repairs_legacy_marks():
    raw_txt = (
        "தமிழ்நாடு அரசு - பட்டா / சிட்டா விவரம்\n"
        "மாவட்டம்: திருச்சிராப்பள்ளி\n"
        "வட்டம்: திருச்சிராப்பள்ளி மேற்கு\n"
        "கிராமம்: கே.அபிஷேகபுரம்\n"
        "புல எண்: 173/2H\n"
        "பட்டா எண்: 4412\n"
        "வகைப்பாடு: புன்செய்\n"
        "விஸ்தர்ீணம்: 0 - 02.50\n"
        "உரிமையாளர் பெயர்: 1. பி. முருகன்\n"
    )
    rec = parse_revenue_text(raw_txt, record_type_hint=RecordType.PATTA_CHITTA)
    assert rec["location"]["revenue_district"] == "Tiruchirappalli"
    assert rec["rural_or_natham"]["survey_no"] == "173"
    assert rec["rural_or_natham"]["subdivision_no"] == "2H"
    assert rec["patta_no"] == "4412"
    assert rec["pattadars"] == ["பி. முருகன்"]
    assert rec["extent"]["extent_sqft"] == pytest.approx(2690.98, abs=0.5)
    assert rec["extent"]["precision_unit_sqft"] == pytest.approx(538.20, abs=0.1)


def test_write_revenue_verification_log_records_reclassification_on_same_key(tmp_path):
    log_path = str(tmp_path / "revenue_verification_log.json")
    rec_base = _rural_record(["ஆர். கணேசன்"])
    rec_base["source_file_sha256"] = "abc1234567890def"
    prof = _rural_profile()

    r1 = RevenueCrosscheckEngine.verify(
        identity_profile=prof, revenue_records=[rec_base],
        deed_extent_sqft=2150.0, deed_extent_kind="LAND",
        current_owner_names=["B. Murugan"],
        prior_chain_parties=[{"name": "ஆர். கணேசன்", "document_id": "2776/1983", "role": "claimant"}],
    )
    p1 = write_revenue_verification_log(log_path, r1, run_label="run1", timestamp="2026-12-03T18:00:00")
    assert p1["run_count"] == 1
    assert len(p1["records"]) == 1
    assert p1["records"][0]["pattadar_status"] == PattadarMatchStatus.MATCHES_PRIOR_CHAIN_OWNER

    # Same key re-evaluated after mutation / updated owner list
    r2 = RevenueCrosscheckEngine.verify(
        identity_profile=prof, revenue_records=[rec_base],
        deed_extent_sqft=2150.0, deed_extent_kind="LAND",
        current_owner_names=["ஆர். கணேசன்"],
        prior_chain_parties=[],
    )
    p2 = write_revenue_verification_log(log_path, r2, run_label="run2", timestamp="2026-12-03T18:05:00")
    assert p2["run_count"] == 2
    assert len(p2["records"]) == 1  # Idempotent: no duplicate row
    row = p2["records"][0]
    assert row["first_seen_at"] == "2026-12-03T18:00:00"
    assert row["last_verified_at"] == "2026-12-03T18:05:00"
    assert row["previous_pattadar_status"] == PattadarMatchStatus.MATCHES_PRIOR_CHAIN_OWNER
    assert row["pattadar_status"] == PattadarMatchStatus.MATCHES_CURRENT_OWNER
    assert len(row["reclassification_history"]) == 1


def test_confirmed_poramboke_escalates_clear_to_high_risk_and_unresolved_never_leaks_facts(tmp_path):
    parent, target = _base_chain()
    parent = copy.deepcopy(parent)
    target = copy.deepcopy(target)
    target["registration_particulars"]["sro_name"] = "Trichy Joint 1"
    target["schedules"][0].update({
        "district": "Thanjavur",
        "taluk": "Orathanadu",
        "village": "Pappanadu",
        "survey_number": {"raw": "45/2B"},
        "raw_text": "S.F.No. 45/2B",
    })
    parent["schedules"][0]["survey_number"] = {"raw": "45/2B"}

    # Clean run (no mortgage) -> baseline verdict CLEAR
    run_a = _write_run(tmp_path / "poramboke_case", [target, parent], [parent, target])
    (Path(run_a) / "FINAL_OUTPUT").mkdir(parents=True, exist_ok=True)
    (Path(run_a) / "FINAL_OUTPUT" / "EC_Coverage_Reconciliation.json").write_text(
        json.dumps({"coverage": "COMPLETE", "audit_status": "CERTIFIED_EXHAUSTIVE", "blockers": [], "certified_windows": []}),
        encoding="utf-8",
    )
    poramboke_json = tmp_path / "poramboke.json"
    poramboke_json.write_text(json.dumps({
        "fixture_provenance": PROVISIONAL,
        "record_type": RecordType.A_REGISTER,
        "district": "Thanjavur",
        "taluk": "Orathanadu",
        "village_or_town": "Pappanadu",
        "survey_no": "45",
        "subdivision_no": "2B",
        "hectares": 0, "ares": 2.0,
        "pattadars": ["அரசு புறம்போக்கு"],
        "land_classification": "அரசு புறம்போக்கு (ஏரி)",
        "poramboke_status": "Government Poramboke",
    }, ensure_ascii=False), encoding="utf-8")

    out_a = run_analyze_only(run_a, plot="26", revenue_files=[(str(poramboke_json), "A_REGISTER")], log_callback=lambda *_: None)
    assert out_a["report"]["title_scrutiny_audit"]["overall_title_risk"] == TitleRiskStatus.HIGH_RISK_DEFECT
    html_a = (Path(run_a) / "FINAL_OUTPUT" / "Scrutiny_Report.html").read_text(encoding="utf-8")
    assert [p for p in CUSTOMER_FORBIDDEN_PATTERNS if re.search(p, html_a, re.I)] == []
    assert "Critical Revenue Alert" in html_a

    # Unresolved location (wrong taluk) -> MUST NOT leak unconfirmed pattadar name into Scrutiny_Report.html
    run_b = _write_run(tmp_path / "unresolved_case", [target, parent], [parent, target])
    (Path(run_b) / "FINAL_OUTPUT").mkdir(parents=True, exist_ok=True)
    (Path(run_b) / "FINAL_OUTPUT" / "EC_Coverage_Reconciliation.json").write_text(
        json.dumps({"coverage": "COMPLETE", "audit_status": "CERTIFIED_EXHAUSTIVE", "blockers": [], "certified_windows": []}),
        encoding="utf-8",
    )
    wrong_taluk_json = tmp_path / "wrong_taluk.json"
    wrong_taluk_json.write_text(json.dumps({
        "fixture_provenance": PROVISIONAL,
        "record_type": RecordType.PATTA_CHITTA,
        "district": "Thanjavur",
        "taluk": "Pattukkottai",  # WRONG TALUK!
        "village_or_town": "Pappanadu",
        "survey_no": "45",
        "subdivision_no": "2B",
        "pattadars": ["UNCONFIRMED_SECRET_NAME_DO_NOT_LEAK"],
        "land_classification": "அரசு புறம்போக்கு",
    }, ensure_ascii=False), encoding="utf-8")

    out_b = run_analyze_only(run_b, plot="26", revenue_files=[(str(wrong_taluk_json), "PATTA_CHITTA")], log_callback=lambda *_: None)
    assert out_b["report"]["title_scrutiny_audit"]["overall_title_risk"] == TitleRiskStatus.CLEAR
    html_b = (Path(run_b) / "FINAL_OUTPUT" / "Scrutiny_Report.html").read_text(encoding="utf-8")
    assert [p for p in CUSTOMER_FORBIDDEN_PATTERNS if re.search(p, html_b, re.I)] == []
    assert "UNCONFIRMED_SECRET_NAME_DO_NOT_LEAK" not in html_b
    assert "could not be conclusively confirmed" in html_b


# ---------------------------------------------------------------------------
# 10. Phase 2 Live-Schema Calibration Tests (Official 38-district master,
#     real TNGIS ward labels, & exact production Rural/Urban JSON envelopes)
# ---------------------------------------------------------------------------
def test_phase2_official_38_district_master_and_tngis_codes():
    from engines.engine_r import (
        load_tngis_district_master,
        revenue_district_to_tngis_code,
    )
    rows = load_tngis_district_master()
    assert len(rows) == 38
    assert revenue_district_to_tngis_code("Tiruchirappalli") == "15"
    assert revenue_district_to_tngis_code("Trichy", sro_name="Trichy Joint 1") == "15"
    assert revenue_district_to_tngis_code("Chennai South", sro_name="Saidapet Joint I") == "02"
    assert revenue_district_to_tngis_code("Tambaram") == "35"
    assert revenue_district_to_tngis_code("திருச்சிராப்பள்ளி") == "15"


@pytest.mark.parametrize(
    "raw_ward,exp_letters,exp_village",
    [
        ("AG K. ABISHEKAPURAM (P)", "AG", "K.Abishekapuram"),
        ("A.A WARD KO. ABISHEKAPURAM (P)", "AA", "K.Abishekapuram"),
        ("A.L.Ward PIRATIYUR EAST (P)", "AL", "PIRATIYUR EAST"),
        ("L.WARD PUTHUR (P)", "L", "PUTHUR"),
        ("a.w. KOTTAPATTU (P)", "AW", "KOTTAPATTU"),
        ("u VARAGANERI (P)", "U", "VARAGANERI"),
    ],
)
def test_phase2_live_tngis_ward_label_parser(raw_ward, exp_letters, exp_village):
    from engines.engine_r import extract_tngis_ward_letters, extract_tngis_ward_village
    assert extract_tngis_ward_letters(raw_ward) == exp_letters
    assert extract_tngis_ward_village(raw_ward) == exp_village


def test_phase2_tngis_live_rural_and_urban_json_envelopes_parse_and_verify(tmp_path):
    from engines.engine_r import parse_revenue_file

    # 1. Exact TNGIS Rural /land/ownership-details envelope (scripts.js populateInfoPanel)
    rural_raw = {
        "success": 1,
        "data": {
            "land_detail": {
                "districtCode": "15",
                "districtName": "Tiruchirappalli",
                "talukCode": "02",
                "talukName": "Lalgudi",
                "villCode": "742",
                "villageName": "Neikuppai (S)",
                "surveyNo": "100",
                "subdivNo": "2A",
                "osurveyNo": "100/2",
                "pattaNo": "1142",
                "govtPriEng": "Ryotwari - Private",
                "govtPriTamil": "ரயத்துவாரி - தனியார்",
                "hectare": "0",
                "are": "2.00",
            },
            "ownership_detail": [
                {"Owner": "S. Karthikeyan", "Relative": "Subramanian", "Relation": "S/o"},
            ],
        },
    }
    rf = tmp_path / "tngis_rural_envelope.json"
    rf.write_text(json.dumps(rural_raw, ensure_ascii=False), encoding="utf-8")
    parsed_rural = parse_revenue_file(str(rf))
    assert len(parsed_rural) == 1
    rec_r = parsed_rural[0]
    assert rec_r["source_channel"] == "TNGIS_GI_VIEWER"
    assert rec_r["location"]["revenue_district"] == "Tiruchirappalli"
    assert rec_r["rural_or_natham"] == {"survey_no": "100", "subdivision_no": "2A"}
    assert rec_r["patta_no"] == "1142"
    assert rec_r["pattadars"] == ["S. Karthikeyan"]
    assert rec_r["extent"]["precision_unit_sqft"] == pytest.approx(538.19552, rel=1e-3)

    # 2. Exact TNGIS Urban /land/urban-ownership-details envelope (UaregData + UchittaNatham.owner)
    urban_raw = {
        "success": 1,
        "data": {
            "UaregData": {
                "District": "Tiruchirappalli",
                "Taluk": "Tiruchirappalli West",
                "Town": "Tiruchirappalli City Corp. -Ponmalai Zone",
                "Ward": "AG K. ABISHEKAPURAM (P)",
                "Block": "0014",
                "SurveyNo": "13",
                "SubDivNo": "",
                "OldSurveyNo": "173/2H",
                "govtPriEng": "Private",
                "govtPriTamil": "தனியார்",
                "Hectare": "0",
                "Ares": "17",
                "SqMeter": "0",
            },
            "UchittaNatham": {
                "owner": "[R. Ganesan, K. Meenakshi]",
            },
        },
    }
    uf = tmp_path / "tngis_urban_envelope.json"
    uf.write_text(json.dumps(urban_raw, ensure_ascii=False), encoding="utf-8")
    parsed_urban = parse_revenue_file(str(uf))
    assert len(parsed_urban) == 1
    rec_u = parsed_urban[0]
    assert rec_u["record_type"] == RecordType.TSLR_EXTRACT
    assert rec_u["urban_tslr"] == {"ward": "AG", "block": "14", "ts_no": "13", "ts_subdivision": None}
    assert rec_u["location"]["village_or_town"] == "K.Abishekapuram"
    assert rec_u["pattadars"] == ["R. Ganesan", "K. Meenakshi"]
    assert rec_u["old_survey_numbers"] == ["173/2H"]
    assert rec_u["extent"]["precision_unit_sqft"] == pytest.approx(10.76391, rel=1e-3)

    # 3. Rate-limited & Land Detail Not Found responses map cleanly to PORTAL_UNAVAILABLE / RECORD_NOT_FOUND
    rl_rec = normalize_revenue_record({"success": 0, "rate_limited": True, "message": "Hourly cap hit"})
    assert rl_rec["record_found"] is False
    assert "RATE_LIMITED" in (rl_rec["portal_error"] or "")

    nf_rec = normalize_revenue_record({"success": 1, "data": "Land Detail is Not Found"})
    assert nf_rec["record_found"] is False

    # 4. Captured live Phase 2 public master fixture integrity check
    probe_path = ROOT / "tests" / "fixtures" / "engine_r" / "phase2_tngis_master_probe.json"
    assert probe_path.is_file()
    probe = json.loads(probe_path.read_text(encoding="utf-8"))
    assert probe["district_count"] == 38
    assert probe["urban_golden_case_1579"]["ward"]["ward_code"] == "017"
    assert probe["urban_golden_case_1579"]["block"]["block_code"] == "0014"
    assert probe["unauth_secure_api_status"] in (401, 403)




# ---------------------------------------------------------------------------
# 11. Post-Phase-2 hardening: govtPri not used for alerts, names never false-fire,
#     auth artifacts never persisted
# ---------------------------------------------------------------------------
def test_govt_pri_coded_field_is_logged_but_never_drives_alert_and_arumugam_is_not_govt():
    from engines.engine_r import normalize_revenue_record
    from engines.engine_r.revenue_crosscheck_engine import evaluate_classification_and_hazards

    rec = normalize_revenue_record({
        "success": 1,
        "data": {
            "land_detail": {
                "surveyNo": "100", "subdivNo": "2A", "pattaNo": "1142",
                "districtName": "Tiruchirappalli", "talukName": "Lalgudi", "villageName": "Neikuppai (S)",
                "govtPriEng": "Government", "govtPriTamil": "அரசு",
            },
            "ownership_detail": [{"Owner": "ஆறுமுகம்", "Relative": "-", "Relation": "-"}],
        },
    })
    assert rec["poramboke_status"] is None
    assert rec["govt_pri_raw"] == {"govtPriEng": "Government", "govtPriTamil": "அரசு"}
    assert rec["govt_pri_mapping_status"] == "UNVERIFIED_MEANING_NOT_USED_FOR_ALERTS"
    res = evaluate_classification_and_hazards(gate_status="CONFIRMED_EXACT", record=rec)
    assert res["is_govt_or_restricted"] is False


def test_auth_artifacts_are_refused_by_cache_and_never_persisted(tmp_path):
    import pytest as _pt
    from engines.engine_r.revenue_cache_and_budget import (
        AUTH_ARTIFACTS_NEVER_PERSISTED, AuthArtifactLeakError, RevenueCacheAndBudget,
    )
    assert AUTH_ARTIFACTS_NEVER_PERSISTED is True
    c = RevenueCacheAndBudget(cache_dir=str(tmp_path))
    c.put_cached("ok", {"data": {"land_detail": {"surveyNo": "1"}}})
    for bad in ({"access_token": "x"}, {"headers": {"X-CSRF-Token": "x"}}, {"a": [{"sessionKey": "k"}]}):
        with _pt.raises(AuthArtifactLeakError):
            c.put_cached("bad", bad)
    assert not (tmp_path / "records" / "bad.json").exists()


def test_acre_cent_extents_big_joint_layout_patta_and_govt_spellings():
    from engines.engine_r.patta_document_parser import compute_extent_sqft_and_precision
    from engines.engine_r.revenue_crosscheck_engine import evaluate_classification_and_hazards

    assert compute_extent_sqft_and_precision(extent_raw="2 acres 50 cents")["extent_sqft"] == 108900.0
    assert compute_extent_sqft_and_precision(extent_raw="2-50 ஏக்கர்-சென்ட்")["extent_sqft"] == 108900.0
    assert compute_extent_sqft_and_precision(extent_raw="45 cents")["extent_sqft"] == 19602.0

    rec = normalize_revenue_record({
        "record_type": RecordType.PATTA_CHITTA, "extent_raw": "2 acres 50 cents",
        "pattadars": ["Ravi S/o Kumar", "Murugan"] + [f"Person{i} S/o X" for i in range(38)] + ["ஆறுமுகம்"],
        "fixture_provenance": PROVISIONAL,
    })
    ext = RevenueCrosscheckEngine.evaluate_extent(
        gate_status=IdentityGateStatus.CONFIRMED_PARENT_SURVEY,
        parcel_scope=ParcelScopeExpectation.LAYOUT_PLOT_PARENT_SURVEY,
        deed_extent_sqft=1200.0, deed_extent_kind="LAND", record=rec,
    )
    assert ext["status"] == ExtentCheckStatus.CONTAINED_IN_PARENT_SURVEY
    cl = evaluate_classification_and_hazards(gate_status=IdentityGateStatus.CONFIRMED_PARENT_SURVEY, record=rec)
    assert cl["is_govt_or_restricted"] is False
    pm = RevenueCrosscheckEngine.evaluate_pattadar(
        gate_status=IdentityGateStatus.CONFIRMED_PARENT_SURVEY, record=rec, classification_result=cl,
        current_owner_names=["Ravi S/o Kumar"], prior_chain_parties=[{"name": "Murugan", "role": "SELLER"}],
    )
    assert pm["status"] == "MATCHES_CURRENT_OWNER_JOINT"

    for term in ("அரசு புறம்போக்கு", "Sarkar Poramboke", "Anadheenam", "Anaadheenam", "Anadhinam", "அனாதீனம்"):
        r = normalize_revenue_record({"record_type": RecordType.PATTA_CHITTA, "land_classification": term})
        out = evaluate_classification_and_hazards(gate_status=IdentityGateStatus.CONFIRMED_EXACT, record=r)
        assert out["is_govt_or_restricted"] is True, term


# ---------------------------------------------------------------------------
# 12. Public code resolution + ViewChitta fill plan (offline, fake fetcher)
# ---------------------------------------------------------------------------
def _fake_public_fetch(extra_subdivs=None, urban_surveys=None):
    def _f(path, params):
        if path == "/v2/admin_master_taluk":
            return {"success": 1, "data": [
                {"taluk_code": "02", "taluk_english_name": "Lalgudi"},
                {"taluk_code": "03", "taluk_english_name": "Manapparai"}]}
        if path == "/v2/admin_master_village":
            return {"success": 1, "data": [
                {"village_code": "742", "village_english_name": "Neikuppai (S)"},
                {"village_code": "743", "village_english_name": "Neikuppai (N)"}]}
        if path == "/v1/check_Areg":
            subs = extra_subdivs if extra_subdivs is not None else ["1A", "1B", "2"]
            return {"success": 2, "data": [{"subdiv_no": x} for x in subs]}
        if path == "/v2/admin_master_revenue_town":
            return {"success": 1, "data": [{"town_code": "002", "town_english_name": "Tiruchirappalli City Corp. -Ponmalai Zone"}]}
        if path == "/v2/admin_master_revenue_ward":
            return {"success": 1, "data": [
                {"ward_code": "017", "ward_english_name": "AG K. ABISHEKAPURAM (P)"},
                {"ward_code": "018", "ward_english_name": "AH K. ABISHEKAPURAM (P)"}]}
        if path == "/v2/admin_master_revenue_block":
            return {"success": 1, "data": [{"block_code": "0014"}, {"block_code": "0015"}]}
        if path == "/v2/admin_master_survey_number":
            rows = [{"survey_number": x} for x in (urban_surveys or [])]
            return {"success": 1 if rows else 2, "data": rows}
        return {"success": 0, "data": []}
    return _f


def test_rural_codes_resolve_and_subdivision_is_never_guessed():
    from engines.engine_r.tngis_public_codes import resolve_rural_case, build_viewchitta_fill_plan

    ok = resolve_rural_case(_fake_public_fetch(), district="Tiruchirappalli", taluk="Lalgudi",
                            village="Neikuppai (S)", survey="100", subdivision="1A")
    assert ok["overall"] == "READY_FOR_VIEWCHITTA"
    assert ok["village"]["code"] == "742"
    plan = build_viewchitta_fill_plan(ok, form_type="Chitta")
    assert {"field": "subdvnno", "text": "1A"} in plan["steps"]
    assert "captEntr" in plan["human_must_enter"] and "otp" in plan["human_must_enter"]
    assert all(s["field"] not in plan["human_must_enter"] for s in plan["steps"])

    none = resolve_rural_case(_fake_public_fetch(), district="Tiruchirappalli", taluk="Lalgudi",
                              village="Neikuppai (S)", survey="100", subdivision=None)
    assert none["overall"] == "NEEDS_HUMAN_CHOICE"
    assert none["deed_subdivision_check"]["choose_from"] == ["1A", "1B", "2"]
    plan2 = build_viewchitta_fill_plan(none, form_type="Chitta")
    assert all(s["field"] != "subdvnno" for s in plan2["steps"])

    wrong = resolve_rural_case(_fake_public_fetch(), district="Tiruchirappalli", taluk="Lalgudi",
                               village="Neikuppai (S)", survey="100", subdivision="9Z")
    assert wrong["deed_subdivision_check"]["status"] == "SUBDIVISION_NOT_IN_OFFICIAL_LIST"


def test_ambiguous_village_is_reported_not_guessed():
    from engines.engine_r.tngis_public_codes import resolve_rural_case
    r = resolve_rural_case(_fake_public_fetch(), district="Tiruchirappalli", taluk="Lalgudi",
                           village="Neikuppai", survey="100")
    assert r["overall"] == "STOPPED_AT_VILLAGE" and r["village"]["status"] == "AMBIGUOUS"
    assert len(r["village"]["candidates"]) == 2


def test_urban_empty_survey_list_is_not_treated_as_absent():
    from engines.engine_r.tngis_public_codes import resolve_urban_case
    r = resolve_urban_case(_fake_public_fetch(), district="Tiruchirappalli", taluk="01",
                           town="Tiruchirappalli City Corp. -Ponmalai Zone",
                           ward_label="AG K. ABISHEKAPURAM (P)", block="14", survey="13")
    assert r["ward"]["code"] == "017" and r["block"]["code"] == "0014"
    assert r["survey_list"]["status"] == "URBAN_SURVEY_LIST_EMPTY"
    assert r["overall"] == "NEEDS_GI_VIEWER_SESSION"
    listed = resolve_urban_case(_fake_public_fetch(urban_surveys=["13", "14"]), district="Tiruchirappalli", taluk="01",
                                town="Tiruchirappalli City Corp. -Ponmalai Zone",
                                ward_label="AG K. ABISHEKAPURAM (P)", block="14", survey="13")
    assert listed["overall"] == "READY_FOR_VIEWCHITTA"


def test_viewchitta_filler_js_never_touches_human_fields_and_make_plan_needs_live_flag():
    import os
    import shutil
    import subprocess
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    r = subprocess.run([sys.executable, os.path.join(root, "tools", "viewchitta_filler", "make_plan.py"),
                        "--district", "X", "--taluk", "Y", "--survey", "1"], capture_output=True, text=True)
    assert r.returncode == 2 and "--live" in r.stderr
    fx = json.load(open(os.path.join(root, "tests", "fixtures", "engine_r", "phase3a_rural_public_resolve.json"), encoding="utf-8"))
    assert fx["official_subdivisions"] == ["1", "2", "3", "4", "5", "6"]
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    n = subprocess.run([node, os.path.join(root, "tools", "viewchitta_filler", "filler_test.js")], capture_output=True, text=True)
    assert n.returncode == 0, n.stderr


def test_revenue_input_dir_env_files_are_ingested_with_type_hint(tmp_path, monkeypatch):
    parent, target = _base_chain()
    parent = copy.deepcopy(parent)
    target = copy.deepcopy(target)
    target["registration_particulars"]["sro_name"] = "Trichy Joint 1"
    target["schedules"][0].update({
        "district": "Trichy", "taluk": "Tiruchirappalli West", "village": "Ward -AG (K.Abishekapuram)",
        "raw_text": "Ward AG, Block 14, T.S.No 13, Old S.F.No 173/2H, Plot No. 26",
    })
    mort = _make_entry(
        "1583/2021", "Deposit Of Title Deeds", ["B. Murugan"], ["Test Bank"],
        date="11-Mar-2021", survey="173/2H", plot="26", pr_docs=["1579/2021"],
    )
    run = _write_run(tmp_path, [target, parent], [parent, target, mort])
    (Path(run) / "ec_query_plan.json").write_text(json.dumps({"queries": [{"query_id": "Q1", "sro_name": "Woriyur", "windows": [{
        "date_start": "01-Jan-1975", "date_end": "03-Dec-2026", "status": "MATCHED", "search_count": 3, "pdf_record_count": 3}]}]}),
        encoding="utf-8")

    inbox = tmp_path / "revenue_inputs"
    inbox.mkdir()
    (inbox / "TSLR_EXTRACT__01_extract.json").write_text(json.dumps({
        "fixture_provenance": PROVISIONAL, "district": "Tiruchirappalli", "taluk": "Tiruchirappalli West",
        "village_or_town": "K.Abishekapuram", "ward": "AG", "block": "14", "ts_no": "13",
        "old_survey_numbers": ["173/2H"], "hectares": 0, "ares": 17, "sq_meters": 0,
        "pattadars": ["R. Ganesan"], "land_classification": "Residential House Site", "poramboke_status": "Private",
    }), encoding="utf-8")
    monkeypatch.setenv("AI_LEGAL_REVENUE_INPUT_DIR", str(inbox))

    out = run_analyze_only(run, plot="26", log_callback=lambda *_: None)
    rv = out["report"]["title_scrutiny_audit"]["revenue_verification"]
    assert rv["records_evaluated_count"] == 1 and rv["records_confirmed_count"] == 1
