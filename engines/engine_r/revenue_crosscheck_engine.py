"""Deterministic Tamil Nadu Revenue & Cadastral Cross-Check Engine (Engine R — Phase 1C).

Implements all frozen formal specifications and review amendments:

1. HARD IDENTITY GATE PRECEDENCE (strictest failure wins; uniform across ALL checks 1-5):
     PORTAL_UNAVAILABLE > UNRESOLVED_LOCATION > AMBIGUOUS_SURVEY >
     OLD_NEW_UNCORRELATED > RECORD_NOT_FOUND >
     CONFIRMED_PARENT_SURVEY > CONFIRMED_EXACT
   Checks 1 (Extent), 2 (Pattadar Name), 3 (Patta No & Old-Survey Correlation),
   4 (Land Classification / Govt / Poramboke / Spatial Hazard), and 5 (Cadastral Map)
   run ONLY when the Identity Gate passes (``CONFIRMED_EXACT`` or
   ``CONFIRMED_PARENT_SURVEY``). An unconfirmed record NEVER enters asserted customer
   facts and NEVER escalates ``overall_title_risk``.

2. ROUNDING-AWARE EXTENT TOLERANCE FORMULA:
     pct_tol = 0.10 * patta_sqft
     eff_tol = max(pct_tol, precision_unit_sqft)
   - Individual parcel (``CONFIRMED_EXACT``):
       abs_diff <= pct_tol                  -> EXTENT_MATCHED
       pct_tol < abs_diff <= eff_tol        -> EXTENT_WITHIN_ROUNDING_TOLERANCE
       abs_diff > eff_tol & deed > patta    -> EXTENT_DEFICIT_HIGH_ALERT
       abs_diff > eff_tol & patta > deed    -> EXTENT_LARGER_THAN_DEED
   - Layout plot (``CONFIRMED_PARENT_SURVEY``):
       deed <= patta + eff_tol              -> CONTAINED_IN_PARENT_SURVEY
       deed > patta + eff_tol               -> EXCEEDS_PARENT_SURVEY_HIGH_ALERT
   - Apartment / Flat UDS:
       Compare UDS sq.ft ONLY (never built-up area) against patta + eff_tol ->
       UDS_CONTAINED_IN_JOINT_PATTA / UDS_EXCEEDS_PATTA_HIGH_ALERT / UDS_NOT_ON_RECORD.

3. CONSERVATIVE PATTADAR MATCH PRECEDENCE (Joint-Patta Safe):
     1. GOVT_OR_RESTRICTED_HOLDING_ALERT (overrides all private matches)
     2. PATTADAR_NOT_RECORDED (empty pattadar list)
     3. MATCHES_CURRENT_OWNER (all pattadars match target claimant(s))
     4. MATCHES_CURRENT_OWNER_JOINT (current owner + prior chain co-owner(s), OR
        current owner + co-owners on CONFIRMED_PARENT_SURVEY mother survey)
     5. MATCHES_CURRENT_OWNER_JOINT_WITH_UNEXPLAINED_COPATTADAR (current owner +
        unexplained non-chain stranger on individual CONFIRMED_EXACT parcel)
     6. MATCHES_PRIOR_CHAIN_OWNER (prior chain owner + zero strangers, OR mother survey)
     7. PRIOR_OWNER_JOINT_WITH_UNEXPLAINED_COPATTADAR (prior chain owner + stranger
        on individual CONFIRMED_EXACT parcel)
     8. STRANGER_NAME_MISMATCH_ALERT (zero current / prior chain owners; all strangers)

4. MONOTONIC VERDICT PRECEDENCE (Mirrors WP-5):
   Revenue findings can ONLY escalate (worsen) or preserve ``overall_title_risk``,
   NEVER soften an earlier deed-chain defect, encumbrance, or EC coverage gap.

5. APPEND-ONLY / IDEMPOTENT AUDIT LOG (``revenue_verification_log.json``):
   Mirrors ``ec_elimination_log.json`` (append-only ``runs[]``, canonical key
   deduplication, ``first_seen_at`` / ``last_verified_at``, ``reclassification_history``,
   and ``absent_in_latest_run = True`` with zero silent deletion).
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple

_HERE = os.path.dirname(os.path.abspath(__file__))
_ENGINES = os.path.dirname(_HERE)
for _p in (_HERE, _ENGINES, os.path.join(_ENGINES, "engine_c"), os.path.join(_ENGINES, "engine_b")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import ec_property_tracer as T  # noqa: E402
from ec_survey_hierarchy import parent_survey_levels  # noqa: E402
from revenue_identity_resolver import ParcelScopeExpectation, TenureRegime  # noqa: E402
from cadastral_map_renderer import render_cadastral_visual  # noqa: E402


# ---------------------------------------------------------------------------
# Frozen Status Enums & Precedence Tables
# ---------------------------------------------------------------------------

class IdentityGateStatus:
    CONFIRMED_EXACT = "CONFIRMED_EXACT"
    CONFIRMED_PARENT_SURVEY = "CONFIRMED_PARENT_SURVEY"
    RECORD_NOT_FOUND = "RECORD_NOT_FOUND"
    OLD_NEW_UNCORRELATED = "OLD_NEW_UNCORRELATED"
    AMBIGUOUS_SURVEY = "AMBIGUOUS_SURVEY"
    UNRESOLVED_LOCATION = "UNRESOLVED_LOCATION"
    PORTAL_UNAVAILABLE = "PORTAL_UNAVAILABLE"

    CONFIRMED_SET = frozenset({CONFIRMED_EXACT, CONFIRMED_PARENT_SURVEY})


# Higher rank = stricter failure; used when combining multiple candidate records or diagnostics.
IDENTITY_GATE_FAILURE_PRECEDENCE: Dict[str, int] = {
    IdentityGateStatus.PORTAL_UNAVAILABLE: 70,
    IdentityGateStatus.UNRESOLVED_LOCATION: 60,
    IdentityGateStatus.AMBIGUOUS_SURVEY: 50,
    IdentityGateStatus.OLD_NEW_UNCORRELATED: 40,
    IdentityGateStatus.RECORD_NOT_FOUND: 30,
    IdentityGateStatus.CONFIRMED_PARENT_SURVEY: 20,
    IdentityGateStatus.CONFIRMED_EXACT: 10,
}


class ExtentCheckStatus:
    EXTENT_MATCHED = "EXTENT_MATCHED"
    EXTENT_WITHIN_ROUNDING_TOLERANCE = "EXTENT_WITHIN_ROUNDING_TOLERANCE"
    EXTENT_LARGER_THAN_DEED = "EXTENT_LARGER_THAN_DEED"
    EXTENT_DEFICIT_HIGH_ALERT = "EXTENT_DEFICIT_HIGH_ALERT"
    CONTAINED_IN_PARENT_SURVEY = "CONTAINED_IN_PARENT_SURVEY"
    EXCEEDS_PARENT_SURVEY_HIGH_ALERT = "EXCEEDS_PARENT_SURVEY_HIGH_ALERT"
    UDS_CONTAINED_IN_JOINT_PATTA = "UDS_CONTAINED_IN_JOINT_PATTA"
    UDS_EXCEEDS_PATTA_HIGH_ALERT = "UDS_EXCEEDS_PATTA_HIGH_ALERT"
    UDS_NOT_ON_RECORD = "UDS_NOT_ON_RECORD"
    EXTENT_NOT_ON_RECORD = "EXTENT_NOT_ON_RECORD"
    GATED_OUT = "GATED_OUT"


class PattadarMatchStatus:
    GOVT_OR_RESTRICTED_HOLDING_ALERT = "GOVT_OR_RESTRICTED_HOLDING_ALERT"
    PATTADAR_NOT_RECORDED = "PATTADAR_NOT_RECORDED"
    MATCHES_CURRENT_OWNER = "MATCHES_CURRENT_OWNER"
    MATCHES_CURRENT_OWNER_JOINT = "MATCHES_CURRENT_OWNER_JOINT"
    MATCHES_CURRENT_OWNER_JOINT_WITH_UNEXPLAINED_COPATTADAR = "MATCHES_CURRENT_OWNER_JOINT_WITH_UNEXPLAINED_COPATTADAR"
    MATCHES_PRIOR_CHAIN_OWNER = "MATCHES_PRIOR_CHAIN_OWNER"
    PRIOR_OWNER_JOINT_WITH_UNEXPLAINED_COPATTADAR = "PRIOR_OWNER_JOINT_WITH_UNEXPLAINED_COPATTADAR"
    STRANGER_NAME_MISMATCH_ALERT = "STRANGER_NAME_MISMATCH_ALERT"
    GATED_OUT = "GATED_OUT"


class ClassificationRiskStatus:
    PRIVATE_RYOTWARI = "PRIVATE_RYOTWARI"
    PRIVATE_NATHAM_HOUSE_SITE = "PRIVATE_NATHAM_HOUSE_SITE"
    PRIVATE_URBAN_HOUSE_SITE = "PRIVATE_URBAN_HOUSE_SITE"
    GOVT_OR_PORAMBOKE_ALERT = "GOVT_OR_PORAMBOKE_ALERT"
    RESTRICTED_TENURE_ALERT = "RESTRICTED_TENURE_ALERT"
    SPATIAL_HAZARD_REVIEW = "SPATIAL_HAZARD_REVIEW"
    UNCLASSIFIED = "UNCLASSIFIED"
    GATED_OUT = "GATED_OUT"


# Monotonic TitleRiskStatus severity ordering (must mirror Engine C's TitleRiskStatus).
# Engine R can ONLY move a verdict upward in this rank, NEVER downward.
VERDICT_SEVERITY_RANK: Dict[str, int] = {
    "CLEAR": 0,
    "CONDITIONAL_CLEAR": 1,
    "INCOMPLETE_EC_COVERAGE": 2,
    "INCONCLUSIVE_EC_MISSING": 3,
    "INCONCLUSIVE_TREE_VERIFICATION_FAILED": 4,
    "HIGH_RISK_DEFECT": 5,
}

# Tamil + English Government, Poramboke, Waterbody, Road/OSR, HR&CE, Wakf, Panchami/DC patterns
_GOVT_PORAMBOKE_RE = re.compile(
    r"(?:poramboke|sarkar|sircar|government\s*(?:land|poramboke|dry|wet|manai)?|govt\.?\s*(?:land|poramboke)?|"
    r"anadeenam|anaadheenam|assessed\s*waste|unassessed\s*waste|"
    r"water\s*body|watercourse|eri\b|kulam\b|odai\b|vaikkal|river\b|tank\b|canal\b|lake\b|bund\b|"
    r"cart\s*track|pathway|public\s*road|highway|national\s*highway|state\s*highway|\bosr\b|open\s*space\s*reservation|park\s*site|"
    r"reserve\s*forest|forest\s*land|burial\s*ground|cremation|grazing\s*ground|meikkal|kalam\b|"
    r"புறம்போக்கு|சர்க்கார்|அரசு\s*(?:புறம்போக்கு|நிலம்|மனை|தரிசு)?|அனாதீனம்|"
    r"நீர்நிலை|ஏரி|குளம்|குட்டை|ஓடை|வாய்க்கால்|ஆறு|கால்வாய்|கண்மாய்|"
    r"சாலை|பாட்டை|வண்டிப்பாதை|நடைபாதை|பொதுப்பாதை|பூங்கா|திறந்தவெளி|"
    r"காடு|வனநிலம்|மயானம்|சுடுகாடு|மேய்க்கால்|களம்)",
    re.I,
)

_RESTRICTED_TENURE_RE = re.compile(
    r"(?:hr\s*&?\s*ce|hindu\s*religious|temple\s*land|devadayam|inam\s*land|wakf|waqf|"
    r"bhoodan|bhoodhan|panchami|depressed\s*class|\bdc\s*land\b|conditional\s*patta|assigned\s*land|d[\s-]*card|"
    r"land\s*acquisition|urban\s*land\s*ceiling|\bulc\b|section\s*4\(1\)|acquired\s*by\s*govt|"
    r"கோவில்|கோயில்|திருக்கோவில்|தேவதாயம்|இனாம்|வக்ஃப்|வக்பு|பூமிதானம்|பஞ்சமி|"
    r"நிபந்தனைப்?\s*பட்டா|ஒப்படை|நில\s*எடுப்பு|கையகப்படுத்த)",
    re.I,
)

# Narrow patterns for PERSON/ENTITY names in the pattadar column. The broad land-feature
# patterns above (e.g. "ஆறு" river) would false-fire on common personal names such as
# ஆறுமுகம் (Arumugam), so names are only matched against institutional-holder wording.
_GOVT_ENTITY_NAME_RE = re.compile(
    r"(?:government\s+of|govt\.?\s+of|state\s+government|central\s+government|tahsildar|tehsildar|"
    r"collector|\bpwd\b|\bhr\s*&?\s*ce\b|hindu\s+religious|wakf\s+board|waqf\s+board|"
    r"panchayat\s+union|municipality|corporation\s+of|"
    r"தமிழ்நாடு\s*அரசு|இந்திய\s*அரசு|அரசு\s*புறம்போக்கு|சர்க்கார்|வட்டாட்சியர்|ஆட்சியர்|"
    r"இந்து\s*சமய\s*அறநிலைய|வக்பு\s*வாரியம்|வக்ஃப்\s*வாரியம்|ஊராட்சி\s*ஒன்றியம்|நகராட்சி|மாநகராட்சி)",
    re.I,
)

_PRIVATE_NATHAM_RE = re.compile(r"(?:natham|நத்தம்)", re.I)
_PRIVATE_RYOTWARI_RE = re.compile(
    r"(?:ryotwari|rayatwari|patta\s*land|private|punja|punjai|nanja|nanjai|manavari|dry\b|wet\b|"
    r"ரயத்துவாரி|தனியார்|பட்டா\s*நிலம்|புன்செய்|நன்செய்|மானாவாரி)",
    re.I,
)
_PRIVATE_URBAN_RE = re.compile(
    r"(?:house\s*site|residential|commercial|manai|plot|town\s*site|மனை|வீட்டுமனை|குடியிருப்பு)",
    re.I,
)


def _norm_place(s: Optional[str]) -> str:
    return re.sub(r"[^a-z0-9\u0B80-\u0BFF]+", "", str(s or "").lower())


def _norm_code(s: Optional[str]) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(s or "").upper())


def _norm_survey_str(survey_no: Optional[str], subdiv_no: Optional[str] = None) -> Tuple[str, str]:
    s = str(survey_no or "").strip().upper()
    sb = str(subdiv_no or "").strip().upper()
    if "/" in s and not sb:
        s, sb = [x.strip() for x in s.split("/", 1)]
    if sb in ("-", "0", "NIL", "NONE"):
        sb = ""
    return s, sb


# ---------------------------------------------------------------------------
# 1. Hard Survey & Subdivision Identity Gate
# ---------------------------------------------------------------------------

def evaluate_identity_gate(
    identity_profile: Dict[str, Any],
    record: Dict[str, Any],
) -> Dict[str, Any]:
    """Deterministically evaluate whether ``record`` is proved to be the target parcel.

    Returns ``{status, is_confirmed, match_basis, mismatch_reasons, correlation_evidence}``.
    """
    if not record or record.get("portal_error"):
        return {
            "status": IdentityGateStatus.PORTAL_UNAVAILABLE,
            "is_confirmed": False,
            "match_basis": [],
            "mismatch_reasons": [str(record.get("portal_error") or "No revenue record payload supplied")],
            "correlation_evidence": [],
        }

    if not record.get("record_found", True):
        return {
            "status": IdentityGateStatus.RECORD_NOT_FOUND,
            "is_confirmed": False,
            "match_basis": [],
            "mismatch_reasons": ["Official lookup returned no record for the queried survey/TS key"],
            "correlation_evidence": [],
        }

    if identity_profile.get("survey_number_status") == "LABEL_REJECTED":
        return {
            "status": IdentityGateStatus.AMBIGUOUS_SURVEY,
            "is_confirmed": False,
            "match_basis": [],
            "mismatch_reasons": ["Target deed survey number failed extraction integrity (label rejected)"],
            "correlation_evidence": [],
        }

    # Step 1: Location verification (District, Taluk, Village/Town)
    exp_loc = identity_profile.get("location") or {}
    rec_loc = record.get("location") or {}

    exp_dist = _norm_place(exp_loc.get("revenue_district"))
    rec_dist = _norm_place(rec_loc.get("revenue_district"))
    exp_taluk = _norm_place(exp_loc.get("taluk"))
    rec_taluk = _norm_place(rec_loc.get("taluk"))
    exp_vil = _norm_place(exp_loc.get("revenue_village_or_town"))
    rec_vil = _norm_place(rec_loc.get("village_or_town"))

    loc_mismatches: List[str] = []
    match_basis: List[str] = []

    if not exp_dist or not rec_dist:
        loc_mismatches.append("Missing revenue district on deed or revenue record")
    elif exp_dist != rec_dist:
        loc_mismatches.append(
            f"District mismatch (deed={exp_loc.get('revenue_district')}, record={rec_loc.get('revenue_district')})"
        )
    else:
        match_basis.append(f"district={rec_loc.get('revenue_district')}")

    if not exp_taluk or not rec_taluk:
        loc_mismatches.append("Missing taluk on deed or revenue record (refusing namesake-village guess)")
    elif exp_taluk != rec_taluk:
        loc_mismatches.append(
            f"Taluk mismatch (deed={exp_loc.get('taluk')}, record={rec_loc.get('taluk')})"
        )
    else:
        match_basis.append(f"taluk={rec_loc.get('taluk')}")

    if not exp_vil or not rec_vil:
        loc_mismatches.append("Missing revenue village/town on deed or revenue record")
    elif exp_vil != rec_vil:
        loc_mismatches.append(
            f"Village/Town mismatch (deed={exp_loc.get('revenue_village_or_town')}, record={rec_loc.get('village_or_town')})"
        )
    else:
        match_basis.append(f"village_or_town={rec_loc.get('village_or_town')}")

    if loc_mismatches:
        return {
            "status": IdentityGateStatus.UNRESOLVED_LOCATION,
            "is_confirmed": False,
            "match_basis": match_basis,
            "mismatch_reasons": loc_mismatches,
            "correlation_evidence": [],
        }

    # Step 2: Survey / TSLR key matching
    exp_tslr = identity_profile.get("urban_tslr") or {}
    rec_tslr = record.get("urban_tslr") or {}
    exp_rural = identity_profile.get("rural_or_natham") or {}
    rec_rural = record.get("rural_or_natham") or {}
    parcel_scope = identity_profile.get("parcel_scope_expectation") or ParcelScopeExpectation.INDIVIDUAL_PARCEL
    rec_regime = record.get("tenure_regime") or TenureRegime.UNKNOWN
    exp_regime = identity_profile.get("tenure_regime") or TenureRegime.UNKNOWN

    # Collect all expected rural/old survey pairs from deed
    deed_rural_pairs: List[Tuple[str, str]] = []
    for item in (exp_rural.get("all_survey_pairs") or []):
        p = _norm_survey_str(item.get("survey_no"), item.get("subdivision_no"))
        if p[0] and p not in deed_rural_pairs:
            deed_rural_pairs.append(p)
    for item in (identity_profile.get("old_survey_numbers") or []):
        p = _norm_survey_str(item.get("survey_no"), item.get("subdivision_no"))
        if p[0] and p not in deed_rural_pairs:
            deed_rural_pairs.append(p)

    rec_old_pairs: List[Tuple[str, str]] = []
    for raw_old in (record.get("old_survey_numbers") or []):
        p = _norm_survey_str(raw_old)
        if p[0] and p not in rec_old_pairs:
            rec_old_pairs.append(p)

    # Check old-survey correlation overlap
    correlation_evidence: List[str] = []
    for rp in rec_old_pairs:
        if rp in deed_rural_pairs:
            label = f"{rp[0]}/{rp[1]}" if rp[1] else rp[0]
            correlation_evidence.append(f"old_survey_correlated={label}")

    # Patta No reinforcement
    deed_pattas = {str(p).strip() for p in (identity_profile.get("deed_cited_patta_numbers") or []) if str(p).strip()}
    rec_patta = str(record.get("patta_no") or "").strip()
    if rec_patta and rec_patta in deed_pattas:
        correlation_evidence.append(f"patta_no_matched={rec_patta}")

    # Case A: Urban TSLR record
    if rec_regime == TenureRegime.URBAN_TSLR or (rec_tslr.get("ward") and rec_tslr.get("ts_no")):
        e_ward = _norm_code(exp_tslr.get("ward"))
        r_ward = _norm_code(rec_tslr.get("ward"))
        e_block = _norm_code(exp_tslr.get("block"))
        r_block = _norm_code(rec_tslr.get("block"))
        e_ts, e_ts_sub = _norm_survey_str(exp_tslr.get("ts_no"), exp_tslr.get("ts_subdivision"))
        r_ts, r_ts_sub = _norm_survey_str(rec_tslr.get("ts_no"), rec_tslr.get("ts_subdivision"))

        if not (e_ward and e_block and e_ts):
            # Deed only had rural S.F.No; allow confirmation ONLY if TSLR's official
            # Old Survey column correlates cleanly with the deed's S.F.No.
            if correlation_evidence and any(ev.startswith("old_survey_correlated=") for ev in correlation_evidence):
                match_basis.extend([f"TSLR Ward {r_ward}/Block {r_block}/TS {r_ts}" + (f"/{r_ts_sub}" if r_ts_sub else ""), *correlation_evidence])
                status = (
                    IdentityGateStatus.CONFIRMED_PARENT_SURVEY
                    if parcel_scope in (ParcelScopeExpectation.LAYOUT_PLOT_PARENT_SURVEY, ParcelScopeExpectation.APARTMENT_UDS_JOINT_PATTA)
                    else IdentityGateStatus.CONFIRMED_EXACT
                )
                return {
                    "status": status,
                    "is_confirmed": True,
                    "match_basis": match_basis,
                    "mismatch_reasons": [],
                    "correlation_evidence": correlation_evidence,
                }
            return {
                "status": IdentityGateStatus.OLD_NEW_UNCORRELATED,
                "is_confirmed": False,
                "match_basis": match_basis,
                "mismatch_reasons": [
                    "Record is an Urban TSLR extract but deed lacks matching Ward/Block/T.S.No and TSLR lacks a verified Old-Survey correlation"
                ],
                "correlation_evidence": correlation_evidence,
            }

        ward_variants = {_norm_code(v) for v in (exp_tslr.get("ward_variants") or []) if v}
        ward_variants.add(e_ward)
        if r_ward not in ward_variants:
            return {
                "status": IdentityGateStatus.AMBIGUOUS_SURVEY,
                "is_confirmed": False,
                "match_basis": match_basis,
                "mismatch_reasons": [f"Ward mismatch (deed={e_ward}, record={r_ward})"],
                "correlation_evidence": correlation_evidence,
            }
        if r_block != e_block:
            return {
                "status": IdentityGateStatus.AMBIGUOUS_SURVEY,
                "is_confirmed": False,
                "match_basis": match_basis,
                "mismatch_reasons": [f"Block mismatch (deed={e_block}, record={r_block})"],
                "correlation_evidence": correlation_evidence,
            }
        if r_ts != e_ts:
            return {
                "status": IdentityGateStatus.AMBIGUOUS_SURVEY,
                "is_confirmed": False,
                "match_basis": match_basis,
                "mismatch_reasons": [f"T.S.No mismatch (deed={e_ts}, record={r_ts})"],
                "correlation_evidence": correlation_evidence,
            }
        if e_ts_sub and r_ts_sub and e_ts_sub != r_ts_sub:
            return {
                "status": IdentityGateStatus.AMBIGUOUS_SURVEY,
                "is_confirmed": False,
                "match_basis": match_basis,
                "mismatch_reasons": [f"T.S. subdivision mismatch (deed={e_ts}/{e_ts_sub}, record={r_ts}/{r_ts_sub})"],
                "correlation_evidence": correlation_evidence,
            }

        match_basis.append(f"Ward {r_ward} / Block {r_block} / T.S.No {r_ts}" + (f"/{r_ts_sub}" if r_ts_sub else ""))
        match_basis.extend(correlation_evidence)
        # If deed is a sub-divided TS or a layout plot/apartment under a mother TS number
        is_parent_scope = (
            (bool(e_ts_sub) and not r_ts_sub)
            or parcel_scope in (ParcelScopeExpectation.LAYOUT_PLOT_PARENT_SURVEY, ParcelScopeExpectation.APARTMENT_UDS_JOINT_PATTA)
        )
        status = IdentityGateStatus.CONFIRMED_PARENT_SURVEY if is_parent_scope else IdentityGateStatus.CONFIRMED_EXACT
        return {
            "status": status,
            "is_confirmed": True,
            "match_basis": match_basis,
            "mismatch_reasons": [],
            "correlation_evidence": correlation_evidence,
        }

    # Case B: Rural Ryotwari / Grama Natham record
    r_s, r_sub = _norm_survey_str(rec_rural.get("survey_no"), rec_rural.get("subdivision_no"))
    if not r_s:
        return {
            "status": IdentityGateStatus.AMBIGUOUS_SURVEY,
            "is_confirmed": False,
            "match_basis": match_basis,
            "mismatch_reasons": ["Revenue record contains no survey number"],
            "correlation_evidence": correlation_evidence,
        }

    if not deed_rural_pairs:
        if exp_regime == TenureRegime.URBAN_TSLR:
            return {
                "status": IdentityGateStatus.OLD_NEW_UNCORRELATED,
                "is_confirmed": False,
                "match_basis": match_basis,
                "mismatch_reasons": [
                    "Deed specifies Urban TSLR coordinates without a rural S.F.No; rural record cannot be correlated"
                ],
                "correlation_evidence": correlation_evidence,
            }
        return {
            "status": IdentityGateStatus.AMBIGUOUS_SURVEY,
            "is_confirmed": False,
            "match_basis": match_basis,
            "mismatch_reasons": ["Target deed has no extracted survey number"],
            "correlation_evidence": correlation_evidence,
        }

    # Exact survey + subdivision match against deed's rural survey pair
    if (r_s, r_sub) in deed_rural_pairs:
        label = f"{r_s}/{r_sub}" if r_sub else r_s
        match_basis.append(f"S.F.No {label}")
        match_basis.extend(correlation_evidence)
        status = (
            IdentityGateStatus.CONFIRMED_PARENT_SURVEY
            if parcel_scope in (ParcelScopeExpectation.LAYOUT_PLOT_PARENT_SURVEY, ParcelScopeExpectation.APARTMENT_UDS_JOINT_PATTA)
            else IdentityGateStatus.CONFIRMED_EXACT
        )
        return {
            "status": status,
            "is_confirmed": True,
            "match_basis": match_basis,
            "mismatch_reasons": [],
            "correlation_evidence": correlation_evidence,
        }

    # Check if record is an ancestor / parent survey of the deed's subdivision (e.g. deed 173/2H, record 173/2 or 173)
    for ds, dsub in deed_rural_pairs:
        ancestors = parent_survey_levels(ds, dsub)
        if (r_s, r_sub) in ancestors:
            label = f"{r_s}/{r_sub}" if r_sub else r_s
            deed_lbl = f"{ds}/{dsub}" if dsub else ds
            match_basis.append(f"Parent S.F.No {label} of deed S.F.No {deed_lbl}")
            match_basis.extend(correlation_evidence)
            return {
                "status": IdentityGateStatus.CONFIRMED_PARENT_SURVEY,
                "is_confirmed": True,
                "match_basis": match_basis,
                "mismatch_reasons": [],
                "correlation_evidence": correlation_evidence,
            }

    # Check if record's Old Survey column matches deed's survey (UDR/Resurvey correlation)
    if correlation_evidence and any(ev.startswith("old_survey_correlated=") for ev in correlation_evidence):
        label = f"{r_s}/{r_sub}" if r_sub else r_s
        match_basis.extend([f"New S.F.No {label}", *correlation_evidence])
        status = (
            IdentityGateStatus.CONFIRMED_PARENT_SURVEY
            if parcel_scope in (ParcelScopeExpectation.LAYOUT_PLOT_PARENT_SURVEY, ParcelScopeExpectation.APARTMENT_UDS_JOINT_PATTA)
            else IdentityGateStatus.CONFIRMED_EXACT
        )
        return {
            "status": status,
            "is_confirmed": True,
            "match_basis": match_basis,
            "mismatch_reasons": [],
            "correlation_evidence": correlation_evidence,
        }

    deed_str = ", ".join(f"{a}/{b}" if b else a for a, b in deed_rural_pairs)
    rec_str = f"{r_s}/{r_sub}" if r_sub else r_s
    return {
        "status": IdentityGateStatus.AMBIGUOUS_SURVEY,
        "is_confirmed": False,
        "match_basis": match_basis,
        "mismatch_reasons": [f"Survey/sub-division mismatch (deed={deed_str}, record={rec_str})"],
        "correlation_evidence": correlation_evidence,
    }


# ---------------------------------------------------------------------------
# 2. Check 1 — Rounding-Aware Extent Cross-Check (Amendment #1)
# ---------------------------------------------------------------------------

def evaluate_extent_crosscheck(
    *,
    gate_status: str,
    parcel_scope: str,
    deed_extent_sqft: Optional[float],
    deed_extent_kind: str,
    record: Dict[str, Any],
    parent_deed_extent_sqft: Optional[float] = None,
) -> Dict[str, Any]:
    """Rounding-aware ±10% / parent-containment / UDS extent cross-check."""
    if gate_status not in IdentityGateStatus.CONFIRMED_SET:
        return {
            "status": ExtentCheckStatus.GATED_OUT,
            "gated_out_reason": f"Identity gate did not pass ({gate_status})",
        }

    ext = record.get("extent") or {}
    patta_sqft = ext.get("extent_sqft")
    precision_sqft = float(ext.get("precision_unit_sqft") or 10.7639)
    precision_label = str(ext.get("precision_label") or "1 sq.m")

    if patta_sqft is None or patta_sqft <= 0:
        return {
            "status": ExtentCheckStatus.EXTENT_NOT_ON_RECORD,
            "deed_extent_sqft": deed_extent_sqft,
            "revenue_extent_sqft": None,
            "precision_unit_sqft": precision_sqft,
            "precision_label": precision_label,
            "explanation": "Revenue record does not contain a parseable land extent.",
        }

    # Apartment / Flat UDS branch — NEVER compare built-up area against land extent!
    if parcel_scope == ParcelScopeExpectation.APARTMENT_UDS_JOINT_PATTA:
        if str(deed_extent_kind or "").upper() != "UDS" or not deed_extent_sqft or deed_extent_sqft <= 0:
            return {
                "status": ExtentCheckStatus.UDS_NOT_ON_RECORD,
                "deed_extent_sqft": deed_extent_sqft,
                "deed_extent_kind": deed_extent_kind,
                "revenue_extent_sqft": round(float(patta_sqft), 2),
                "precision_unit_sqft": precision_sqft,
                "precision_label": precision_label,
                "explanation": (
                    "Target property is an apartment unit without a verified UDS land extent; "
                    "built-up area is not compared against joint Patta land extent."
                ),
            }
        eff_tol = max(0.10 * patta_sqft, precision_sqft)
        if deed_extent_sqft <= patta_sqft + eff_tol:
            return {
                "status": ExtentCheckStatus.UDS_CONTAINED_IN_JOINT_PATTA,
                "deed_extent_sqft": round(float(deed_extent_sqft), 2),
                "revenue_extent_sqft": round(float(patta_sqft), 2),
                "share_pct": round((deed_extent_sqft / patta_sqft) * 100.0, 2),
                "precision_unit_sqft": precision_sqft,
                "precision_label": precision_label,
                "explanation": (
                    f"Undivided share ({deed_extent_sqft:,.2f} sq.ft) is properly contained within the "
                    f"joint Patta/TSLR total land extent ({patta_sqft:,.2f} sq.ft)."
                ),
            }
        return {
            "status": ExtentCheckStatus.UDS_EXCEEDS_PATTA_HIGH_ALERT,
            "deed_extent_sqft": round(float(deed_extent_sqft), 2),
            "revenue_extent_sqft": round(float(patta_sqft), 2),
            "variance_sqft": round(deed_extent_sqft - patta_sqft, 2),
            "precision_unit_sqft": precision_sqft,
            "precision_label": precision_label,
            "explanation": (
                f"Undivided share ({deed_extent_sqft:,.2f} sq.ft) exceeds the revenue record land extent "
                f"({patta_sqft:,.2f} sq.ft) beyond tolerance."
            ),
        }

    if deed_extent_sqft is None or deed_extent_sqft <= 0:
        return {
            "status": ExtentCheckStatus.EXTENT_NOT_ON_RECORD,
            "deed_extent_sqft": None,
            "revenue_extent_sqft": round(float(patta_sqft), 2),
            "precision_unit_sqft": precision_sqft,
            "precision_label": precision_label,
            "explanation": "Target deed extent is not on record for numeric comparison.",
        }

    pct_tol = 0.10 * patta_sqft
    eff_tol = max(pct_tol, precision_sqft)
    diff = deed_extent_sqft - patta_sqft
    abs_diff = abs(diff)
    variance_pct = round((diff / patta_sqft) * 100.0, 2)

    # Layout plot / mother-survey containment branch
    if gate_status == IdentityGateStatus.CONFIRMED_PARENT_SURVEY:
        parent_corroboration = None
        if parent_deed_extent_sqft and parent_deed_extent_sqft > 0:
            p_diff = abs(parent_deed_extent_sqft - patta_sqft)
            parent_corroboration = {
                "parent_deed_extent_sqft": round(float(parent_deed_extent_sqft), 2),
                "within_tolerance": bool(p_diff <= eff_tol),
                "variance_pct": round(((parent_deed_extent_sqft - patta_sqft) / patta_sqft) * 100.0, 2),
            }
        if deed_extent_sqft <= patta_sqft + eff_tol:
            return {
                "status": ExtentCheckStatus.CONTAINED_IN_PARENT_SURVEY,
                "deed_extent_sqft": round(float(deed_extent_sqft), 2),
                "revenue_extent_sqft": round(float(patta_sqft), 2),
                "variance_sqft": round(diff, 2),
                "variance_pct": variance_pct,
                "pct_tolerance_sqft": round(pct_tol, 2),
                "effective_tolerance_sqft": round(eff_tol, 2),
                "precision_unit_sqft": precision_sqft,
                "precision_label": precision_label,
                "parent_deed_corroboration": parent_corroboration,
                "explanation": (
                    f"Target parcel ({deed_extent_sqft:,.2f} sq.ft) is contained within the mother/parent "
                    f"survey revenue extent ({patta_sqft:,.2f} sq.ft). Individual sub-division Patta/TSLR "
                    f"has not yet been issued for this plot."
                ),
            }
        return {
            "status": ExtentCheckStatus.EXCEEDS_PARENT_SURVEY_HIGH_ALERT,
            "deed_extent_sqft": round(float(deed_extent_sqft), 2),
            "revenue_extent_sqft": round(float(patta_sqft), 2),
            "variance_sqft": round(diff, 2),
            "variance_pct": variance_pct,
            "pct_tolerance_sqft": round(pct_tol, 2),
            "effective_tolerance_sqft": round(eff_tol, 2),
            "precision_unit_sqft": precision_sqft,
            "precision_label": precision_label,
            "parent_deed_corroboration": parent_corroboration,
            "explanation": (
                f"Target deed extent ({deed_extent_sqft:,.2f} sq.ft) exceeds even the mother/parent "
                f"survey revenue extent ({patta_sqft:,.2f} sq.ft) by {diff:,.2f} sq.ft ({variance_pct:+.1f}%)."
            ),
        }

    # Individual sub-divided parcel (CONFIRMED_EXACT)
    if abs_diff <= pct_tol:
        status = ExtentCheckStatus.EXTENT_MATCHED
        expl = (
            f"Deed extent ({deed_extent_sqft:,.2f} sq.ft) matches the revenue record extent "
            f"({patta_sqft:,.2f} sq.ft) within ±10% tolerance ({variance_pct:+.1f}%)."
        )
    elif abs_diff <= eff_tol:
        status = ExtentCheckStatus.EXTENT_WITHIN_ROUNDING_TOLERANCE
        expl = (
            f"Deed extent ({deed_extent_sqft:,.2f} sq.ft) differs from the revenue record extent "
            f"({patta_sqft:,.2f} sq.ft) by {abs_diff:,.2f} sq.ft ({variance_pct:+.1f}%), which is "
            f"attributable to the revenue register's rounding unit ({precision_label}) rather than an extent defect."
        )
    elif diff > 0:
        status = ExtentCheckStatus.EXTENT_DEFICIT_HIGH_ALERT
        expl = (
            f"Deed extent ({deed_extent_sqft:,.2f} sq.ft) exceeds the revenue record extent "
            f"({patta_sqft:,.2f} sq.ft) by {diff:,.2f} sq.ft ({variance_pct:+.1f}%), beyond both ±10% "
            f"and the register rounding unit ({precision_label})."
        )
    else:
        status = ExtentCheckStatus.EXTENT_LARGER_THAN_DEED
        expl = (
            f"Revenue record extent ({patta_sqft:,.2f} sq.ft) is larger than the deed extent "
            f"({deed_extent_sqft:,.2f} sq.ft) by {abs_diff:,.2f} sq.ft ({variance_pct:+.1f}%), "
            f"indicating an un-subdivided holding or partial share in this survey sub-division."
        )

    return {
        "status": status,
        "deed_extent_sqft": round(float(deed_extent_sqft), 2),
        "revenue_extent_sqft": round(float(patta_sqft), 2),
        "variance_sqft": round(diff, 2),
        "variance_pct": variance_pct,
        "pct_tolerance_sqft": round(pct_tol, 2),
        "effective_tolerance_sqft": round(eff_tol, 2),
        "precision_unit_sqft": precision_sqft,
        "precision_label": precision_label,
        "explanation": expl,
    }


# ---------------------------------------------------------------------------
# 3. Check 4 — Land Classification, Govt/Poramboke & Spatial Hazard Check
# ---------------------------------------------------------------------------

def evaluate_classification_and_hazards(
    *,
    gate_status: str,
    record: Dict[str, Any],
) -> Dict[str, Any]:
    """Uniformly gated Check 4: never fires when Identity Gate did not pass."""
    if gate_status not in IdentityGateStatus.CONFIRMED_SET:
        return {
            "status": ClassificationRiskStatus.GATED_OUT,
            "is_govt_or_restricted": False,
            "hazard_flags": [],
            "gated_out_reason": f"Identity gate did not pass ({gate_status})",
        }

    land_class = str(record.get("land_classification") or "")
    poramboke = str(record.get("poramboke_status") or "")
    remarks = str(record.get("remarks") or "")
    pattadar_blob = " ; ".join(record.get("pattadars") or [])
    combined = " | ".join(x for x in (land_class, poramboke, remarks) if x)
    has_entity_pattadar = bool(_GOVT_ENTITY_NAME_RE.search(pattadar_blob))

    hazard_flags: List[str] = []
    # Note: "Grama Natham" alone (without waterbody/road/govt poramboke) is a valid residential house-site tenure;
    # "Natham Poramboke" / "Sarkar Poramboke" / "Waterbody" / "Road" IS flagged.
    is_govt_poramboke = bool(_GOVT_PORAMBOKE_RE.search(combined)) or has_entity_pattadar
    if re.search(r"(?:poramboke|government|govt)", poramboke, re.I) and not re.search(r"\bprivate\b|தனியார்", poramboke, re.I):
        is_govt_poramboke = True
    is_restricted = bool(_RESTRICTED_TENURE_RE.search(combined))

    if is_govt_poramboke:
        hazard_flags.append("GOVERNMENT_OR_PORAMBOKE_LAND")
    if is_restricted:
        hazard_flags.append("RESTRICTED_TENURE_OR_ENDOWMENT_OR_ACQUISITION")

    # Optional spatial overlay flags from TNGIS WMS (waterbody, forest, highway widening)
    spatial = record.get("spatial_overlays") or {}
    spatial_hits: List[str] = []
    if isinstance(spatial, dict):
        for layer_key, label in (
            ("waterbody_overlap", "TNGIS Waterbody/Tank/River overlay"),
            ("forest_overlap", "TNGIS Reserve Forest / Eco-Sensitive Zone overlay"),
            ("road_widening_overlap", "TNGIS Highway / Road alignment overlay"),
        ):
            if spatial.get(layer_key):
                spatial_hits.append(label)
                hazard_flags.append(layer_key.upper())

    if is_govt_poramboke:
        status = ClassificationRiskStatus.GOVT_OR_PORAMBOKE_ALERT
    elif is_restricted:
        status = ClassificationRiskStatus.RESTRICTED_TENURE_ALERT
    elif spatial_hits:
        status = ClassificationRiskStatus.SPATIAL_HAZARD_REVIEW
    elif _PRIVATE_NATHAM_RE.search(land_class):
        status = ClassificationRiskStatus.PRIVATE_NATHAM_HOUSE_SITE
    elif _PRIVATE_URBAN_RE.search(land_class) or record.get("tenure_regime") == TenureRegime.URBAN_TSLR:
        status = ClassificationRiskStatus.PRIVATE_URBAN_HOUSE_SITE
    elif _PRIVATE_RYOTWARI_RE.search(land_class) or re.search(r"\bprivate\b|தனியார்", poramboke, re.I):
        status = ClassificationRiskStatus.PRIVATE_RYOTWARI
    else:
        status = ClassificationRiskStatus.UNCLASSIFIED

    return {
        "status": status,
        "is_govt_or_restricted": bool(is_govt_poramboke or is_restricted),
        "land_classification": land_class or None,
        "poramboke_status": poramboke or None,
        "remarks": remarks or None,
        "spatial_hits": spatial_hits,
        "hazard_flags": hazard_flags,
    }


# ---------------------------------------------------------------------------
# 4. Check 2 — Conservative Pattadar Name Reconciliation (Amendment #2B)
# ---------------------------------------------------------------------------

def evaluate_pattadar_match(
    *,
    gate_status: str,
    record: Dict[str, Any],
    classification_result: Dict[str, Any],
    current_owner_names: Iterable[str],
    prior_chain_parties: Iterable[Dict[str, str]],
) -> Dict[str, Any]:
    """Classify every pattadar individually, then apply strict conservative precedence.

    ``prior_chain_parties`` items: ``{"name": ..., "document_id": ..., "role": ...}``.
    Reuses ``ec_property_tracer.parties_match`` directly.
    """
    if gate_status not in IdentityGateStatus.CONFIRMED_SET:
        return {
            "status": PattadarMatchStatus.GATED_OUT,
            "pattadar_breakdown": [],
            "gated_out_reason": f"Identity gate did not pass ({gate_status})",
        }

    pattadars = list(record.get("pattadars") or [])
    cur_list = [str(n).strip() for n in (current_owner_names or []) if str(n).strip()]
    prior_list = [p for p in (prior_chain_parties or []) if str(p.get("name") or "").strip()]

    breakdown: List[Dict[str, Any]] = []
    has_govt_pattadar = False

    for p_name in pattadars:
        if _GOVT_ENTITY_NAME_RE.search(p_name) or _RESTRICTED_TENURE_RE.search(p_name):
            has_govt_pattadar = True
            breakdown.append({
                "pattadar_name": p_name,
                "classification": "GOVT_OR_RESTRICTED",
                "matched_party": None,
                "matched_document_id": None,
            })
            continue

        matched_cur_pair = next(
            ((c, T.parties_match(p_name, c)[1]) for c in cur_list if T.parties_match(p_name, c)[0]),
            None,
        )
        if matched_cur_pair:
            breakdown.append({
                "pattadar_name": p_name,
                "classification": "CURRENT_OWNER",
                "matched_party": matched_cur_pair[0],
                "match_reason": matched_cur_pair[1],
                "matched_document_id": "TARGET_DEED",
            })
            continue

        matched_prior_pair = next(
            ((pr, T.parties_match(p_name, pr["name"])[1]) for pr in prior_list if T.parties_match(p_name, pr["name"])[0]),
            None,
        )
        if matched_prior_pair:
            matched_prior, m_reason = matched_prior_pair
            breakdown.append({
                "pattadar_name": p_name,
                "classification": "PRIOR_CHAIN_OWNER",
                "matched_party": matched_prior["name"],
                "match_reason": m_reason,
                "matched_document_id": matched_prior.get("document_id"),
                "matched_role": matched_prior.get("role"),
            })
            continue

        breakdown.append({
            "pattadar_name": p_name,
            "classification": "STRANGER",
            "matched_party": None,
            "matched_document_id": None,
        })

    # Priority 1: Government / Poramboke / Restricted Holding overrides all private matches
    if classification_result.get("is_govt_or_restricted") or has_govt_pattadar:
        return {
            "status": PattadarMatchStatus.GOVT_OR_RESTRICTED_HOLDING_ALERT,
            "pattadars_verbatim": pattadars,
            "pattadar_breakdown": breakdown,
            "is_joint_patta": len(pattadars) > 1,
            "matched_prior_doc_ids": [],
            "unexplained_copattadars": [],
        }

    # Priority 2: Empty pattadar list
    if not pattadars:
        return {
            "status": PattadarMatchStatus.PATTADAR_NOT_RECORDED,
            "pattadars_verbatim": [],
            "pattadar_breakdown": [],
            "is_joint_patta": False,
            "matched_prior_doc_ids": [],
            "unexplained_copattadars": [],
        }

    cur_hits = [b for b in breakdown if b["classification"] == "CURRENT_OWNER"]
    prior_hits = [b for b in breakdown if b["classification"] == "PRIOR_CHAIN_OWNER"]
    stranger_hits = [b for b in breakdown if b["classification"] == "STRANGER"]
    is_parent_survey = (gate_status == IdentityGateStatus.CONFIRMED_PARENT_SURVEY)
    is_joint = len(pattadars) > 1

    matched_prior_docs = sorted({
        str(b["matched_document_id"])
        for b in prior_hits
        if b.get("matched_document_id")
    })
    unexplained_names = [b["pattadar_name"] for b in stranger_hits]

    # Priority 3-8: Conservative precedence table
    if cur_hits and not prior_hits and not stranger_hits:
        status = PattadarMatchStatus.MATCHES_CURRENT_OWNER
    elif cur_hits and not stranger_hits:
        status = PattadarMatchStatus.MATCHES_CURRENT_OWNER_JOINT
    elif cur_hits and stranger_hits:
        if is_parent_survey:
            status = PattadarMatchStatus.MATCHES_CURRENT_OWNER_JOINT
        else:
            status = PattadarMatchStatus.MATCHES_CURRENT_OWNER_JOINT_WITH_UNEXPLAINED_COPATTADAR
    elif prior_hits and not stranger_hits:
        status = PattadarMatchStatus.MATCHES_PRIOR_CHAIN_OWNER
    elif prior_hits and stranger_hits:
        if is_parent_survey:
            status = PattadarMatchStatus.MATCHES_PRIOR_CHAIN_OWNER
        else:
            status = PattadarMatchStatus.PRIOR_OWNER_JOINT_WITH_UNEXPLAINED_COPATTADAR
    else:
        status = PattadarMatchStatus.STRANGER_NAME_MISMATCH_ALERT

    return {
        "status": status,
        "pattadars_verbatim": pattadars,
        "pattadar_breakdown": breakdown,
        "is_joint_patta": is_joint,
        "is_parent_survey_joint": bool(is_joint and is_parent_survey),
        "matched_prior_doc_ids": matched_prior_docs,
        "unexplained_copattadars": unexplained_names if not is_parent_survey else [],
    }


# ---------------------------------------------------------------------------
# 5. Check 3 — Patta Number & Old-Survey Correlation Check
# ---------------------------------------------------------------------------

def evaluate_patta_and_old_survey(
    *,
    gate_status: str,
    identity_profile: Dict[str, Any],
    record: Dict[str, Any],
    gate_result: Dict[str, Any],
) -> Dict[str, Any]:
    if gate_status not in IdentityGateStatus.CONFIRMED_SET:
        return {
            "status": "GATED_OUT",
            "patta_no_check": "GATED_OUT",
            "old_survey_correlation": [],
        }

    deed_pattas = list(identity_profile.get("deed_cited_patta_numbers") or [])
    rec_patta = record.get("patta_no")
    if deed_pattas and rec_patta:
        patta_status = "MATCHED" if str(rec_patta) in {str(x) for x in deed_pattas} else "CHANGED_SINCE_DEED"
    elif rec_patta:
        patta_status = "RECORD_ONLY_NOT_CITED_IN_DEED"
    else:
        patta_status = "NOT_ON_RECORD"

    return {
        "status": "VERIFIED",
        "deed_cited_patta_numbers": deed_pattas,
        "revenue_patta_no": rec_patta,
        "patta_no_check": patta_status,
        "record_old_survey_numbers": list(record.get("old_survey_numbers") or []),
        "correlation_evidence": list(gate_result.get("correlation_evidence") or []),
    }


# ---------------------------------------------------------------------------
# 6. Full Orchestrator + Risk/Condition/Requisition Builder
# ---------------------------------------------------------------------------

def _pick_primary_record(evaluated: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Select the single most authoritative record for customer summary.

    Confirmed exact records beat parent-survey records; among confirmed records,
    TSLR / Patta-Chitta / Natham Patta beat A-Register / Poramboke / FMB.
    If none passed the gate, picks the record with the lowest failure rank
    (closest to confirmed) for diagnostic reporting.
    """
    if not evaluated:
        return None
    type_priority = {
        "TSLR_EXTRACT": 1,
        "PATTA_CHITTA": 2,
        "NATHAM_PATTA": 3,
        "A_REGISTER": 4,
        "PORAMBOKE_CHECK": 5,
        "FMB_SKETCH": 6,
        "UNKNOWN": 9,
    }
    return sorted(
        evaluated,
        key=lambda item: (
            IDENTITY_GATE_FAILURE_PRECEDENCE.get(item["identity_gate"]["status"], 99),
            type_priority.get(item["record"].get("record_type", "UNKNOWN"), 9),
        ),
    )[0]


def verify_revenue_records(
    *,
    identity_profile: Dict[str, Any],
    revenue_records: List[Dict[str, Any]],
    deed_extent_sqft: Optional[float],
    deed_extent_kind: str,
    current_owner_names: Iterable[str],
    prior_chain_parties: Iterable[Dict[str, str]],
    parent_deed_extent_sqft: Optional[float] = None,
    allow_commercial_basemap_embed: bool = False,
) -> Dict[str, Any]:
    """Run the full Engine R deterministic verification suite over 0..N revenue records."""
    parcel_scope = identity_profile.get("parcel_scope_expectation") or ParcelScopeExpectation.INDIVIDUAL_PARCEL
    evaluated_records: List[Dict[str, Any]] = []

    for rec in (revenue_records or []):
        gate = evaluate_identity_gate(identity_profile, rec)
        g_status = gate["status"]

        extent_chk = evaluate_extent_crosscheck(
            gate_status=g_status,
            parcel_scope=parcel_scope,
            deed_extent_sqft=deed_extent_sqft,
            deed_extent_kind=deed_extent_kind,
            record=rec,
            parent_deed_extent_sqft=parent_deed_extent_sqft,
        )
        class_chk = evaluate_classification_and_hazards(
            gate_status=g_status,
            record=rec,
        )
        pattadar_chk = evaluate_pattadar_match(
            gate_status=g_status,
            record=rec,
            classification_result=class_chk,
            current_owner_names=current_owner_names,
            prior_chain_parties=prior_chain_parties,
        )
        corr_chk = evaluate_patta_and_old_survey(
            gate_status=g_status,
            identity_profile=identity_profile,
            record=rec,
            gate_result=gate,
        )
        visual_chk = render_cadastral_visual(
            gate_status=g_status,
            record=rec,
            allow_commercial_basemap_embed=allow_commercial_basemap_embed,
        )

        evaluated_records.append({
            "record": rec,
            "identity_gate": gate,
            "extent_check": extent_chk,
            "classification_check": class_chk,
            "pattadar_check": pattadar_chk,
            "correlation_check": corr_chk,
            "cadastral_visual": visual_chk,
        })

    # Aggregate across all confirmed records (conservative: any confirmed Govt/Poramboke
    # record — e.g. from eServices no-OTP Poramboke check or A-Register — escalates!)
    confirmed = [e for e in evaluated_records if e["identity_gate"]["is_confirmed"]]
    primary = _pick_primary_record(evaluated_records)

    high_risk_findings: List[str] = []
    conditions: List[str] = []
    requisitions: List[str] = []
    recommended_risk_floor = "CLEAR"

    def _raise_floor(target_risk: str) -> None:
        nonlocal recommended_risk_floor
        if VERDICT_SEVERITY_RANK.get(target_risk, 0) > VERDICT_SEVERITY_RANK.get(recommended_risk_floor, 0):
            recommended_risk_floor = target_risk

    if not revenue_records:
        overall_gate = IdentityGateStatus.PORTAL_UNAVAILABLE
        customer_display_allowed = False
        requisitions.append(
            "Verify current Patta / Chitta / TSLR Extract and A-Register at the jurisdictional "
            "Taluk Office or Tamil Nilam portal to confirm revenue title, land classification, and mutation status."
        )
    elif not confirmed:
        overall_gate = primary["identity_gate"]["status"] if primary else IdentityGateStatus.RECORD_NOT_FOUND
        customer_display_allowed = False
        requisitions.append(
            "Automated revenue-record identity verification was inconclusive; manually verify the "
            "correct Village/Town, Survey/T.S. number, sub-division, Patta/TSLR Extract, and A-Register "
            "at the jurisdictional Taluk Office or Tamil Nilam portal."
        )
    else:
        overall_gate = primary["identity_gate"]["status"]
        customer_display_allowed = True

        # Check ALL confirmed records for Government / Poramboke / Restricted tenure (conservative)
        govt_hits = [
            e for e in confirmed
            if e["classification_check"].get("is_govt_or_restricted")
            or e["pattadar_check"].get("status") == PattadarMatchStatus.GOVT_OR_RESTRICTED_HOLDING_ALERT
        ]
        if govt_hits:
            _raise_floor("HIGH_RISK_DEFECT")
            first_g = govt_hits[0]
            cls_lbl = (
                first_g["classification_check"].get("land_classification")
                or first_g["classification_check"].get("poramboke_status")
                or "Government / Poramboke / Restricted Land"
            )
            high_risk_findings.append(
                f"Confirmed revenue record classifies the parcel as Government / Poramboke / Restricted tenure "
                f"({cls_lbl}). Private marketable title is NOT established."
            )
            requisitions.append(
                "CRITICAL: Obtain certified A-Register / TSLR Extract and Collector/Tahsildar clarification "
                "regarding Government / Poramboke / Restricted land classification before proceeding."
            )

        # Primary confirmed record findings (extent + pattadar + spatial + parent-survey)
        p_ext = primary["extent_check"]
        p_pat = primary["pattadar_check"]
        p_cls = primary["classification_check"]

        ext_st = p_ext.get("status")
        if ext_st in (
            ExtentCheckStatus.EXTENT_DEFICIT_HIGH_ALERT,
            ExtentCheckStatus.EXCEEDS_PARENT_SURVEY_HIGH_ALERT,
            ExtentCheckStatus.UDS_EXCEEDS_PATTA_HIGH_ALERT,
        ):
            _raise_floor("CONDITIONAL_CLEAR")
            conditions.append(p_ext.get("explanation") or "Deed extent exceeds verified revenue extent beyond tolerance.")
            requisitions.append(
                "Reconcile the excess deed extent against the FMB / Town Survey Sketch and revenue register "
                "through a licensed surveyor / Taluk Surveyor before completion."
            )
        elif ext_st == ExtentCheckStatus.EXTENT_WITHIN_ROUNDING_TOLERANCE:
            conditions.append(p_ext.get("explanation"))
        elif ext_st == ExtentCheckStatus.EXTENT_LARGER_THAN_DEED:
            conditions.append(p_ext.get("explanation"))
            requisitions.append(
                "Apply for sub-division and separate Patta / TSLR Extract reflecting the exact extent conveyed under the deed."
            )
        elif ext_st == ExtentCheckStatus.CONTAINED_IN_PARENT_SURVEY:
            requisitions.append(
                "Obtain an individual sub-division Patta / TSLR Extract for the specific plot from the mother survey holding."
            )

        pat_st = p_pat.get("status")
        if pat_st == PattadarMatchStatus.STRANGER_NAME_MISMATCH_ALERT:
            _raise_floor("CONDITIONAL_CLEAR")
            stranger_lbl = ", ".join(p_pat.get("pattadars_verbatim") or [])
            conditions.append(
                f"Revenue record stands in the name of {stranger_lbl}, who does not appear in the verified title chain."
            )
            requisitions.append(
                "Verify the Patta Transfer Order, UDR A-Register, and VAO/Tahsildar records to explain why "
                "the confirmed revenue record stands in an unrelated party's name, and complete mutation in the owner's favour."
            )
        elif pat_st == PattadarMatchStatus.MATCHES_CURRENT_OWNER_JOINT_WITH_UNEXPLAINED_COPATTADAR:
            _raise_floor("CONDITIONAL_CLEAR")
            extra_lbl = ", ".join(p_pat.get("unexplained_copattadars") or [])
            conditions.append(
                f"Joint revenue holding on the exact sub-division includes unexplained co-pattadar(s) outside the title chain ({extra_lbl})."
            )
            requisitions.append(
                "Verify the entitlement/release of the unexplained co-pattadar(s) recorded on this sub-division "
                "and obtain a separate Patta / TSLR Extract in the current owner's exclusive name."
            )
        elif pat_st == PattadarMatchStatus.PRIOR_OWNER_JOINT_WITH_UNEXPLAINED_COPATTADAR:
            _raise_floor("CONDITIONAL_CLEAR")
            extra_lbl = ", ".join(p_pat.get("unexplained_copattadars") or [])
            docs_lbl = ", ".join(p_pat.get("matched_prior_doc_ids") or [])
            conditions.append(
                f"Revenue record still stands in prior chain owner's name ({docs_lbl or 'earlier deed'}) jointly with "
                f"unexplained co-pattadar(s) ({extra_lbl})."
            )
            requisitions.append(
                "Obtain Patta/TSLR transfer into the current owner's name after clarifying the unexplained co-pattadar's interest."
            )
        elif pat_st == PattadarMatchStatus.MATCHES_PRIOR_CHAIN_OWNER:
            docs_lbl = ", ".join(p_pat.get("matched_prior_doc_ids") or [])
            conditions.append(
                f"Revenue record stands in the name of a prior owner in the verified chain of title"
                + (f" (Doc {docs_lbl})" if docs_lbl else "")
                + "; Patta / TSLR mutation into the current owner's name is pending."
            )
            requisitions.append(
                "Apply for and complete Patta / TSLR name transfer (mutation) into the current owner's name."
            )
        elif pat_st == PattadarMatchStatus.MATCHES_CURRENT_OWNER_JOINT:
            requisitions.append(
                "Revenue record is a joint holding; obtain sub-division and separate Patta / TSLR Extract if exclusive demarcation is required."
            )

        if p_cls.get("spatial_hits"):
            _raise_floor("CONDITIONAL_CLEAR")
            conditions.append(
                "Cadastral spatial check flagged overlap/proximity with: " + ", ".join(p_cls["spatial_hits"]) + "."
            )
            requisitions.append(
                "Verify parcel boundaries on-site against the official FMB / Town Survey Sketch and confirm no "
                "encroachment into waterbody, forest, or highway widening alignments."
            )

    return {
        "schema_version": "1.0",
        "engine_version": "Engine R 1.0 (Deterministic TN Revenue & Cadastral Verification)",
        "identity_profile": identity_profile,
        "overall_identity_gate": overall_gate,
        "customer_display_allowed": customer_display_allowed,
        "records_evaluated_count": len(evaluated_records),
        "records_confirmed_count": len(confirmed),
        "recommended_risk_floor": recommended_risk_floor,
        "high_risk_findings": high_risk_findings,
        "conditions": conditions,
        "requisitions": list(dict.fromkeys(requisitions)),
        "primary_evaluation": primary,
        "evaluations": evaluated_records,
    }


def apply_revenue_risk_escalation(
    audit: Dict[str, Any],
    revenue_result: Dict[str, Any],
) -> None:
    """Apply Engine R's findings to Engine C's ``audit`` with strict monotonic precedence.

    Amendment #6: Revenue findings can ONLY escalate (worsen) or preserve
    ``overall_title_risk``, NEVER soften an earlier deed-chain defect, active
    encumbrance, or EC coverage gap.
    """
    before_risk = str(audit.get("overall_title_risk") or "CLEAR")
    floor_risk = str(revenue_result.get("recommended_risk_floor") or "CLEAR")

    before_rank = VERDICT_SEVERITY_RANK.get(before_risk, 0)
    floor_rank = VERDICT_SEVERITY_RANK.get(floor_risk, 0)
    after_risk = floor_risk if floor_rank > before_rank else before_risk

    audit["overall_title_risk"] = after_risk

    basis = audit.setdefault("opinion_basis", {})
    hr_list = basis.setdefault("high_risk_findings", [])
    cond_list = basis.setdefault("conditions", [])
    qual_list = audit.setdefault("opinion_qualifications", [])
    req_list = audit.setdefault("requisitions", [])

    for hr in revenue_result.get("high_risk_findings") or []:
        if hr not in hr_list:
            hr_list.append(hr)
    for c in revenue_result.get("conditions") or []:
        if c not in cond_list:
            cond_list.append(c)
        if c not in qual_list:
            qual_list.append(c)
    for r in revenue_result.get("requisitions") or []:
        if r not in req_list:
            req_list.append(r)

    # Update opinion summary cleanly if escalated
    summary = str(audit.get("legal_opinion_summary") or "")
    if after_risk != before_risk:
        if after_risk == "HIGH_RISK_DEFECT":
            rev_note = " ".join(revenue_result.get("high_risk_findings") or [])
            summary = f"HIGH RISK / DEFECTIVE TITLE (Revenue Record Alert). {rev_note} " + summary
        elif after_risk == "CONDITIONAL_CLEAR" and before_risk == "CLEAR":
            rev_note = " ".join(revenue_result.get("conditions") or [])
            summary = summary.replace(
                "NO ADVERSE RECORD FOUND.",
                "CONDITIONAL CLEAR TITLE (Revenue Record Verification).",
                1,
            )
            if rev_note:
                summary += " Revenue record subject to: " + rev_note
        audit["legal_opinion_summary"] = summary

    revenue_result["verdict_escalation"] = {
        "risk_before_revenue": before_risk,
        "revenue_recommended_floor": floor_risk,
        "risk_after_revenue": after_risk,
        "escalated": bool(after_risk != before_risk),
    }


# ---------------------------------------------------------------------------
# 7. Append-Only / Idempotent Audit Log (Amendment #8 — mirrors ec_elimination_log.json)
# ---------------------------------------------------------------------------

def _canonical_revenue_key(evaluation: Dict[str, Any]) -> str:
    rec = evaluation.get("record") or {}
    loc = rec.get("location") or {}
    tslr = rec.get("urban_tslr") or {}
    rural = rec.get("rural_or_natham") or {}
    loc_key = "|".join([
        _norm_place(loc.get("revenue_district")),
        _norm_place(loc.get("taluk")),
        _norm_place(loc.get("village_or_town")),
    ])
    if tslr.get("ts_no") or tslr.get("ward"):
        surv_key = f"TSLR:{tslr.get('ward') or ''}/{tslr.get('block') or ''}/{tslr.get('ts_no') or ''}/{tslr.get('ts_subdivision') or ''}"
    else:
        surv_key = f"SF:{rural.get('survey_no') or ''}/{rural.get('subdivision_no') or ''}"
    sha = str(rec.get("source_file_sha256") or "")[:16]
    return f"{rec.get('record_type') or 'UNKNOWN'}|{loc_key}|{surv_key}|{sha}"


def write_revenue_verification_log(
    log_path: str,
    revenue_result: Dict[str, Any],
    *,
    run_label: str = "",
    timestamp: Optional[str] = None,
) -> Dict[str, Any]:
    """Write or update ``revenue_verification_log.json`` in append-only / idempotent mode.

    Inherits the exact audit-trail guarantees of ``ec_elimination_log.json``:
      1. ``runs[]`` is strictly append-only across repeated ``--analyze-only`` runs.
      2. ``records[]`` is keyed canonically by ``(record_type, location, survey/TSLR, sha256)``:
         - Re-running on identical inputs never duplicates or drops rows.
         - ``first_seen_at`` is preserved; ``last_verified_at`` refreshes.
         - Any status transition (identity gate, extent check, or pattadar check)
           records ``previous_*`` fields and appends to ``reclassification_history``.
         - Any previously seen record absent in the current run is retained with
           ``absent_in_latest_run = True`` (zero silent deletion).
    """
    now = timestamp or datetime.now().isoformat(timespec="seconds")
    existing: Dict[str, Any] = {}
    if os.path.isfile(log_path):
        try:
            with open(log_path, "r", encoding="utf-8") as fp:
                loaded = json.load(fp)
            if isinstance(loaded, dict):
                existing = loaded
        except (OSError, ValueError):
            existing = {}

    prior_runs = list(existing.get("runs") or [])
    prior_by_key: Dict[str, Dict[str, Any]] = {}
    for row in (existing.get("records") or []):
        if isinstance(row, dict) and row.get("canonical_key"):
            prior_by_key[str(row["canonical_key"])] = dict(row)

    current_keys = set()
    updated_records: Dict[str, Dict[str, Any]] = {}

    for ev in (revenue_result.get("evaluations") or []):
        key = _canonical_revenue_key(ev)
        current_keys.add(key)
        new_gate = ev["identity_gate"]["status"]
        new_ext = ev["extent_check"]["status"]
        new_pat = ev["pattadar_check"]["status"]
        new_cls = ev["classification_check"]["status"]

        prev = prior_by_key.get(key)
        history = list(prev.get("reclassification_history") or []) if prev else []
        reclassified_at = prev.get("reclassified_at") if prev else None
        prev_gate = prev.get("previous_gate_status") if prev else None
        prev_pat = prev.get("previous_pattadar_status") if prev else None

        if prev and (
            prev.get("identity_gate_status") != new_gate
            or prev.get("extent_status") != new_ext
            or prev.get("pattadar_status") != new_pat
            or prev.get("classification_status") != new_cls
        ):
            prev_gate = prev.get("identity_gate_status")
            prev_pat = prev.get("pattadar_status")
            reclassified_at = now
            history.append({
                "at": now,
                "from": {
                    "identity_gate": prev.get("identity_gate_status"),
                    "extent": prev.get("extent_status"),
                    "pattadar": prev.get("pattadar_status"),
                    "classification": prev.get("classification_status"),
                },
                "to": {
                    "identity_gate": new_gate,
                    "extent": new_ext,
                    "pattadar": new_pat,
                    "classification": new_cls,
                },
            })

        updated_records[key] = {
            "canonical_key": key,
            "first_seen_at": prev["first_seen_at"] if (prev and prev.get("first_seen_at")) else now,
            "last_verified_at": now,
            "absent_in_latest_run": False,
            "record_type": ev["record"].get("record_type"),
            "source_channel": ev["record"].get("source_channel"),
            "source_file": ev["record"].get("source_file"),
            "fixture_provenance": ev["record"].get("fixture_provenance"),
            "identity_gate_status": new_gate,
            "extent_status": new_ext,
            "pattadar_status": new_pat,
            "classification_status": new_cls,
            "previous_gate_status": prev_gate,
            "previous_pattadar_status": prev_pat,
            "reclassified_at": reclassified_at,
            "reclassification_history": history,
            "evaluation_snapshot": ev,
        }

    # Retain any previously seen keys absent in this run (zero silent deletion)
    for k, old_row in prior_by_key.items():
        if k not in current_keys:
            retained = dict(old_row)
            retained["absent_in_latest_run"] = True
            updated_records[k] = retained

    run_entry = {
        "run_index": len(prior_runs) + 1,
        "timestamp": now,
        "run_label": run_label,
        "overall_identity_gate": revenue_result.get("overall_identity_gate"),
        "customer_display_allowed": revenue_result.get("customer_display_allowed"),
        "records_evaluated_count": revenue_result.get("records_evaluated_count", 0),
        "records_confirmed_count": revenue_result.get("records_confirmed_count", 0),
        "recommended_risk_floor": revenue_result.get("recommended_risk_floor"),
        "verdict_escalation": revenue_result.get("verdict_escalation"),
    }
    prior_runs.append(run_entry)

    payload = {
        "schema_version": "1.0",
        "log_type": "append_only_idempotent_revenue_verification_log",
        "run_count": len(prior_runs),
        "latest_run_timestamp": now,
        "latest_overall_identity_gate": revenue_result.get("overall_identity_gate"),
        "latest_customer_display_allowed": revenue_result.get("customer_display_allowed"),
        "runs": prior_runs,
        "records": list(updated_records.values()),
    }
    os.makedirs(os.path.dirname(os.path.abspath(log_path)), exist_ok=True)
    with open(log_path, "w", encoding="utf-8") as fp:
        json.dump(payload, fp, indent=2, ensure_ascii=False, default=str)
    return payload


class RevenueCrosscheckEngine:
    """Namespace wrapper mirroring Engine C class conventions."""

    evaluate_identity_gate = staticmethod(evaluate_identity_gate)
    evaluate_extent = staticmethod(evaluate_extent_crosscheck)
    evaluate_classification = staticmethod(evaluate_classification_and_hazards)
    evaluate_pattadar = staticmethod(evaluate_pattadar_match)
    verify = staticmethod(verify_revenue_records)
    apply_escalation = staticmethod(apply_revenue_risk_escalation)
    write_log = staticmethod(write_revenue_verification_log)
