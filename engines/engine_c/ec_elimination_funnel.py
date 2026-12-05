"""
ec_elimination_funnel.py - Deterministic EC Audit & Elimination Funnel (WP-3)
=============================================================================
Deterministic, zero-LLM rule engine that classifies every transaction in a
merged Encumbrance Certificate (EC) ledger into three transparent audit buckets:

  - ACTIVE     : Confirmed title-chain deeds and active target-parcel hazards/claims.
  - PARKED     : Pre-subdivision parent holdings, ambiguous/insufficient-evidence rows,
                 conflicting identities, and Hard Safety Tripwire escalations.
  - ELIMINATED : 100% provably non-active or companion/unrelated records (discharged
                 mortgages, companion plots/flats, disjoint subdivisions, unrelated
                 surveys, local-body road/OSR gifts, Rule-of-Two boundary exclusions).

IMPORTANT DOWNSTREAM VISIBILITY CONTRACT:
  "ELIMINATED" means excluded from the active adverse determination — NOT deleted
  from the customer report. Every ELIMINATED row is persisted in
  ``ec_elimination_log.json`` and surfaced in ``Scrutiny_Report.json`` (including
  ``discharged_encumbrances`` labeled e.g. "Discharged: Doc X via Receipt Y" and
  ``elimination_audit``) so an advocate can inspect every decision.

EXPLICITLY EXCLUDED LEGACY PROTOTYPE UNSAFE DEFAULTS (NOT PORTED):
  This module intentionally omits four unsafe defaults found in the external
  legacy prototype (``D:\\Ai_legal\\digital_scrutiny_engine``):
    1. Fabricated ancestral root & guessed ``-15`` year date — excluded from
       ``title_graph_chainer.py`` lines 82-98 (``parent_year = int(doc_year) - 15``
       and synthetic ``VALID_ANCESTRAL_ROOT`` / ``Ancestral Agricultural Title Holders``)
       and ``engine_e_reporting.py`` line 861 (``ANCESTRAL_ROOT``).
    2. Hardcoded ``"100% CLEAR & UNENCUMBERED AS-ON-DATE"`` ignoring EC coverage —
       excluded from ``title_graph_chainer.py`` line 172.
    3. Default-retaining every unexcluded EC row into confirmed pedigree — excluded
       from ``ledger_disambiguator.py`` lines 200-203 (fallthrough
       ``RETAINED_PEDIGREE_CANDIDATE`` / ``RETAINED``). Ambiguous/parent rows land
       strictly in ``PARKED``, never in confirmed title pedigree.
    4. Treating missing extent (``0.0``) as congruent — excluded from
       ``engine_c_intelligence.py`` lines 290-299 (``is_congruent: True`` when
       ``p_sqft <= 0.0 or c_sqft <= 0.0``). Missing extent is ``INSUFFICIENT_EVIDENCE``.

BOUNDARY RULE OF TWO (``EXCLUDED_BOUNDARY_RULE_OF_TWO``) — ALL 6 CONDITIONS REQUIRED:
  1. ``compare_identity`` returned ``INSUFFICIENT_EVIDENCE``.
  2. Hard safety tripwire clear (not in PR chain, ``cites_chain == False``,
     ``party_link == False``).
  3. Not a parent/larger parcel (``survey_relation != "PARENT"`` and
     ``ext_ratio is None or ext_ratio <= 1.03``, where ``ext_ratio = candidate_sqft / target_sqft``).
  4. No explicit unit match (``plot_eq == False``, ``flat_eq == False``, ``door_eq == False``).
  5. ``len(bsim["matched_sides"]) == 0`` AND ``len(bsim["differing_sides"]) >= 2``
     (missing sides on either deed are NEVER counted as differing) AND the comparable
     sides are not cross-script (Tamil vs English personal-name boundary text).
  6. Orientation-shift (rotation/swap) guard: fewer than 2 sides match under every
     non-identity cardinal permutation (90 deg CW, 90 deg CCW, 180 deg flip,
     East<->West swap, North<->South swap). If >= 2 sides match under rotation/swap,
     the row stays ``PARKED`` with ``orientation_shift_suspected = True``.

EXPLICIT 18-CODE MAPPING & ROW 18c (SINGLE SOURCE OF TRUTH):
  ACTIVE (7):
    - Row 1   : ``doc_id in pr_chain_doc_ids`` -> ``RETAINED_TARGET_CHAIN``
    - Row 3   : ``SAME_PARCEL`` + ``COURT_ORDER`` -> ``FLAG_COURT_ATTACHMENT``
    - Row 4   : ``SAME_PARCEL`` + ``CANCELLATION`` -> ``FLAG_DEED_CANCELLATION``
    - Row 6   : ``SAME_PARCEL`` + unsatisfied ``MORTGAGE`` -> ``FLAG_ACTIVE_MORTGAGE``
    - Row 8   : ``SAME_PARCEL`` + ``CONVEYANCE_CATEGORIES`` (outside PR chain) -> ``FLAG_SAME_PLOT_DOUBLE_SALE``
    - Row 9   : ``SAME_PARCEL`` + other registered claim -> ``RETAINED_TARGET_ENCUMBRANCE_OR_CLAIM``
    - Row 18a : Hard Safety Tripwire (``cites_chain`` + adverse nature) -> ``FLAG_TRIPWIRE_ADVERSE_CHAIN_LINK``
  PARKED (4):
    - Row 10  : ``CONFLICTING_IDENTITY`` (default) -> ``PARKED_CONFLICTING_IDENTITY``
    - Row 11  : ``PARENT_PARCEL`` -> ``PARKED_PARENT_PRE_SUBDIVISION``
    - Row 13  : ``INSUFFICIENT_EVIDENCE`` (any Rule-of-Two guard blocks exclusion) -> ``PARKED_INSUFFICIENT_EVIDENCE``
    - Row 18b : Hard Safety Tripwire (``party_link`` or non-adverse ``cites_chain``) -> ``PARKED_SAFETY_TRIPWIRE_CHAIN_LINK``
  ELIMINATED (7):
    - Row 2   : Local-body Road/OSR/Park gift (``plot_eq=False``, ``flat_eq=False``) -> ``EXCLUDED_ROAD_OSR_GIFT``
    - Row 5/7 : 1-to-1 verified discharged mortgage & its discharge receipt -> ``EXCLUDED_DISCHARGED_MORTGAGE``
    - Row 12  : ``INSUFFICIENT_EVIDENCE`` passing all 6 Rule-of-Two conditions -> ``EXCLUDED_BOUNDARY_RULE_OF_TWO``
    - Row 14  : ``SIBLING_OR_REMAINDER`` (tripwire clear) -> ``EXCLUDED_DISJOINT_SUBDIVISION``
    - Row 15  : ``SAME_LAND_DIFFERENT_UNIT`` (tripwire clear) -> ``EXCLUDED_COMPANION_FLAT``
    - Row 16  : ``NEIGHBOR`` (tripwire clear) -> ``EXCLUDED_COMPANION_PLOT``
    - Row 17  : ``UNRELATED_PARCEL`` (tripwire clear) -> ``EXCLUDED_UNRELATED_SURVEY``

  ROW 18c — MASTER POA / COMMON LAYOUT-ROOT / PROMOTER COMPANION-UNIT NARROWING:
    Narrow carve-out on the Safety Tripwire (rows 15/16/18) for layouts where many
    unrelated plots cite the same root/partition/master-POA deed. Reuses
    ``EXCLUDED_COMPANION_PLOT`` / ``EXCLUDED_COMPANION_FLAT`` ONLY when ALL hold:
      1. ``cites_chain or party_link`` triggered (strictly a tripwire narrowing).
      2. Explicit ``plot_diff`` or ``flat_diff`` with ``plot_eq=False``,
         ``flat_eq=False``, ``door_eq=False``.
      3. Candidate boundary text does NOT name the target's own plot number
         (if it does → PARK, not eliminate).
      4. ``len(bsim["matched_sides"]) < 3`` (guards against plot-number typos that
         match the target parcel's own boundaries).
      5. ``nature_category not in ("CANCELLATION", "COURT_ORDER")``.
      6. Shared cited chain docs are limited to ``parent_or_poa_doc_ids`` and/or
         auto-detected common layout-root PRs (cited by >= 3 distinct plot numbers
         in this same EC). Never the unique non-root chain deeds alone.
      7. If ``party_link``, every matched chain party is in ``promoter_or_poa_parties``
         when that list is supplied (never the target buyer/owner).

  COMPANION PLOT/FLAT ELIMINATION GATE (locked layout priority):
    ``EXCLUDED_COMPANION_PLOT`` / ``EXCLUDED_COMPANION_FLAT`` require an explicit
    differing plot/flat/door; survey/extent alone never eliminate. No unit number,
    boundary naming the target plot, or inconclusive boundaries → PARK.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

try:
    from engines.engine_c import ec_property_tracer as T
except ImportError:  # pragma: no cover
    import ec_property_tracer as T  # type: ignore


# ---------------------------------------------------------------------------
# Funnel Buckets
# ---------------------------------------------------------------------------
BUCKET_ACTIVE = "ACTIVE"
BUCKET_PARKED = "PARKED"
BUCKET_ELIMINATED = "ELIMINATED"

# ---------------------------------------------------------------------------
# Audit Codes (18 canonical codes across all 8 compare_identity dispositions)
# ---------------------------------------------------------------------------
# ACTIVE (7)
CODE_RETAINED_TARGET_CHAIN = "RETAINED_TARGET_CHAIN"
CODE_FLAG_COURT_ATTACHMENT = "FLAG_COURT_ATTACHMENT"
CODE_FLAG_DEED_CANCELLATION = "FLAG_DEED_CANCELLATION"
CODE_FLAG_ACTIVE_MORTGAGE = "FLAG_ACTIVE_MORTGAGE"
CODE_FLAG_SAME_PLOT_DOUBLE_SALE = "FLAG_SAME_PLOT_DOUBLE_SALE"
CODE_RETAINED_TARGET_CLAIM = "RETAINED_TARGET_ENCUMBRANCE_OR_CLAIM"
CODE_FLAG_TRIPWIRE_ADVERSE = "FLAG_TRIPWIRE_ADVERSE_CHAIN_LINK"

# PARKED (4)
CODE_PARKED_CONFLICTING_IDENTITY = "PARKED_CONFLICTING_IDENTITY"
CODE_PARKED_INSUFFICIENT_EVIDENCE = "PARKED_INSUFFICIENT_EVIDENCE"
CODE_PARKED_PARENT_PRE_SUBDIVISION = "PARKED_PARENT_PRE_SUBDIVISION"
CODE_PARKED_SAFETY_TRIPWIRE = "PARKED_SAFETY_TRIPWIRE_CHAIN_LINK"

# ELIMINATED (7)
CODE_EXCLUDED_DISCHARGED_MORTGAGE = "EXCLUDED_DISCHARGED_MORTGAGE"
CODE_EXCLUDED_ROAD_OSR_GIFT = "EXCLUDED_ROAD_OSR_GIFT"
CODE_EXCLUDED_BOUNDARY_RULE_OF_TWO = "EXCLUDED_BOUNDARY_RULE_OF_TWO"
CODE_EXCLUDED_DISJOINT_SUBDIVISION = "EXCLUDED_DISJOINT_SUBDIVISION"
CODE_EXCLUDED_COMPANION_FLAT = "EXCLUDED_COMPANION_FLAT"
CODE_EXCLUDED_COMPANION_PLOT = "EXCLUDED_COMPANION_PLOT"
CODE_EXCLUDED_UNRELATED_SURVEY = "EXCLUDED_UNRELATED_SURVEY"

ALL_AUDIT_CODES: Tuple[str, ...] = (
    CODE_RETAINED_TARGET_CHAIN,
    CODE_FLAG_COURT_ATTACHMENT,
    CODE_FLAG_DEED_CANCELLATION,
    CODE_FLAG_ACTIVE_MORTGAGE,
    CODE_FLAG_SAME_PLOT_DOUBLE_SALE,
    CODE_RETAINED_TARGET_CLAIM,
    CODE_FLAG_TRIPWIRE_ADVERSE,
    CODE_PARKED_CONFLICTING_IDENTITY,
    CODE_PARKED_INSUFFICIENT_EVIDENCE,
    CODE_PARKED_PARENT_PRE_SUBDIVISION,
    CODE_PARKED_SAFETY_TRIPWIRE,
    CODE_EXCLUDED_DISCHARGED_MORTGAGE,
    CODE_EXCLUDED_ROAD_OSR_GIFT,
    CODE_EXCLUDED_BOUNDARY_RULE_OF_TWO,
    CODE_EXCLUDED_DISJOINT_SUBDIVISION,
    CODE_EXCLUDED_COMPANION_FLAT,
    CODE_EXCLUDED_COMPANION_PLOT,
    CODE_EXCLUDED_UNRELATED_SURVEY,
)

# Priority order when an EC entry has multiple schedules (most conservative wins).
_DISPOSITION_PRIORITY: Dict[str, int] = {
    "SAME_PARCEL": 0,
    "CONFLICTING_IDENTITY": 1,
    "INSUFFICIENT_EVIDENCE": 2,
    "PARENT_PARCEL": 3,
    "SAME_LAND_DIFFERENT_UNIT": 4,
    "SIBLING_OR_REMAINDER": 5,
    "NEIGHBOR": 6,
    "UNRELATED_PARCEL": 7,
}

_ADVERSE_TRIPWIRE_NATURES: Set[str] = (
    set(T.CONVEYANCE_CATEGORIES)
    | {"COURT_ORDER", "CANCELLATION", "MORTGAGE", "LEASE", "POWER_OF_ATTORNEY", "AGREEMENT"}
)

_LOCAL_BODY_RE = re.compile(
    r'\b(?:corporation|municipality|municipal\s+commissioner|town\s+panchayat|'
    r'village\s+panchayat|panchayat\s+union|panchayat\s+president|executive\s+officer|'
    r'commissioner|cmda|dtcp|tnhb|local\s+body|local\s+authority|governor\s+of\s+tamil\s*nadu)\b|'
    r'மாநகராட்சி|நகராட்சி|பேரூராட்சி|ஊராட்சி|பஞ்சாயத்து|ஆணையர்|செயல்\s*அலுவலர்|'
    r'தமிழ்நாடு\s*அரசு|நகரமைப்பு',
    re.I,
)

_ROAD_OSR_TEXT_RE = re.compile(
    r'\b(?:osr|open\s*space|public\s*road|layout\s*road|road\s*gift|gift\s*for\s*road|'
    r'park|public\s*purpose|street\s*dedication|road\s*widening)\b|'
    r'சாலை|தெரு|பூங்கா|திறந்தவெளி|பொது\s*உபயோகம்|தான\s*பத்திரம்|தானம்',
    re.I,
)

_CARDINAL_PERMUTATIONS = T._CARDINAL_PERMUTATIONS


# ---------------------------------------------------------------------------
# Helpers: Document IDs, Citations, Orientation Shift, Script Guard, Road/OSR
# ---------------------------------------------------------------------------

def _tx_doc_id(tx: Dict[str, Any]) -> str:
    reg = tx.get("registration_particulars") or {}
    did = str(tx.get("document_id") or reg.get("document_id") or "").strip()
    if did:
        return did
    d_no = str(reg.get("document_number") or "").strip()
    yr = str(reg.get("registration_year") or "").strip()
    return f"{d_no}/{yr}" if (d_no and yr) else (d_no or "UNKNOWN")


def _tx_nature_raw(tx: Dict[str, Any]) -> str:
    reg = tx.get("registration_particulars") or {}
    return str(reg.get("nature_of_deed") or tx.get("nature_of_deed") or "")


def _tx_remarks_text(tx: Dict[str, Any]) -> str:
    parts = [str(tx.get("document_remarks") or "")]
    for s in tx.get("schedules") or []:
        parts.append(str(s.get("schedule_remarks_full") or ""))
    return " ".join(p for p in parts if p)


def _extract_cited_doc_ids(tx: Dict[str, Any]) -> Set[str]:
    """All doc_no/year references cited in pr_lineage or remarks."""
    cited: Set[str] = set()
    pr_info = tx.get("pr_lineage") or {}
    for item in pr_info.get("pr_documents") or []:
        if isinstance(item, dict):
            fmt = str(item.get("formatted") or "").strip()
            if fmt:
                cited.add(fmt)
            d_no = str(item.get("document_number") or "").strip()
            yr = str(item.get("year") or "").strip()
            if d_no and yr:
                cited.add(f"{d_no}/{yr}")
        elif item:
            cited.add(str(item).strip())
    for m in re.finditer(r'\b([0-9]{1,7})\s*/\s*((?:19|20)[0-9]{2})\b', _tx_remarks_text(tx)):
        cited.add(f"{m.group(1)}/{m.group(2)}")
    cited.discard(_tx_doc_id(tx))
    return cited


def _has_party_overlap(tx: Dict[str, Any], chain_parties: Iterable[str]) -> Tuple[bool, List[str]]:
    """Return (matched, matched_names) using ec_property_tracer.parties_match."""
    chain_list = [p for p in chain_parties if p]
    if not chain_list:
        return False, []
    tx_parties = T.party_names(tx, "executants") + T.party_names(tx, "claimants")
    matched: List[str] = []
    for tp in tx_parties:
        for cp in chain_list:
            ok, _ = T.parties_match(tp, cp)
            if ok:
                matched.append(tp)
                break
    return bool(matched), matched


def _predominant_script(text: str) -> str:
    tamil = len(re.findall(r'[\u0B80-\u0BFF]', text or ""))
    latin = len(re.findall(r'[A-Za-z]', text or ""))
    if tamil >= 4 and latin == 0:
        return "TAMIL"
    if latin >= 4 and tamil == 0:
        return "LATIN"
    if tamil >= 4 and tamil > latin * 2:
        return "TAMIL"
    if latin >= 4 and latin > tamil * 2:
        return "LATIN"
    return "MIXED_OR_NUMERIC"


def _is_cross_script_boundary_pair(
    target_bounds: Dict[str, str],
    cand_bounds: Dict[str, str],
    differing_sides: List[str],
) -> bool:
    """True when differing boundary sides compare predominantly Tamil text against
    predominantly Latin text (where personal names would fail exact substring match)."""
    if not differing_sides:
        return False
    t_text = " ".join(str(target_bounds.get(s) or "") for s in differing_sides)
    c_text = " ".join(str(cand_bounds.get(s) or "") for s in differing_sides)
    st, sc = _predominant_script(t_text), _predominant_script(c_text)
    return {st, sc} == {"TAMIL", "LATIN"}


def detect_boundary_orientation_shift(
    target_bounds: Dict[str, str],
    cand_bounds: Dict[str, str],
) -> Dict[str, Any]:
    """Single source of truth delegated to ``ec_property_tracer.detect_boundary_orientation_shift``."""
    return T.detect_boundary_orientation_shift(target_bounds, cand_bounds)


def _is_road_or_osr_local_body_gift(
    tx: Dict[str, Any],
    nature_category: str,
    plot_eq: bool,
    flat_eq: bool,
) -> Tuple[bool, str]:
    """True only when a deed gifts/dedicates layout road/OSR/park land to a
    statutory local body AND does not name the target's exact plot or flat."""
    if plot_eq or flat_eq:
        return False, ""
    claimants = T.party_names(tx, "claimants")
    matched_body = ""
    for c in claimants:
        if _LOCAL_BODY_RE.search(T.normalize_text(c)):
            matched_body = c
            break
    if not matched_body:
        return False, ""
    remarks_and_nature = T.normalize_text(_tx_nature_raw(tx) + " " + _tx_remarks_text(tx))
    is_gift_or_dedication = (
        nature_category in ("GIFT", "SETTLEMENT")
        or bool(_ROAD_OSR_TEXT_RE.search(remarks_and_nature))
    )
    if not is_gift_or_dedication:
        return False, ""
    return True, matched_body


def _build_one_to_one_discharge_map(
    transactions: List[Dict[str, Any]],
) -> Tuple[Dict[str, str], Dict[str, List[str]]]:
    """Build strict explicit-citation discharge maps:
      - mortgage_to_receipt: mortgage_doc_id -> discharge_receipt_doc_id
      - receipt_to_mortgages: discharge_receipt_doc_id -> [mortgage_doc_id, ...]
    Only matches when a MORTGAGE_DISCHARGE receipt explicitly cites a MORTGAGE
    document ID present in the ledger (prevents one receipt from clearing an
    unrelated mortgage).
    """
    mortgage_ids: Set[str] = set()
    for tx in transactions:
        cat = tx.get("nature_category") or T.classify_nature(_tx_nature_raw(tx), _tx_remarks_text(tx))
        if cat == "MORTGAGE":
            mortgage_ids.add(_tx_doc_id(tx))

    mortgage_to_receipt: Dict[str, str] = {}
    receipt_to_mortgages: Dict[str, List[str]] = {}
    for tx in transactions:
        cat = tx.get("nature_category") or T.classify_nature(_tx_nature_raw(tx), _tx_remarks_text(tx))
        if cat != "MORTGAGE_DISCHARGE":
            continue
        r_id = _tx_doc_id(tx)
        cited = _extract_cited_doc_ids(tx)
        matched = sorted(m_id for m_id in cited if m_id in mortgage_ids)
        if matched:
            receipt_to_mortgages[r_id] = matched
            for m_id in matched:
                mortgage_to_receipt.setdefault(m_id, r_id)
    return mortgage_to_receipt, receipt_to_mortgages


def _evaluate_best_schedule(
    target_fp: Dict[str, Any],
    tx: Dict[str, Any],
    cites_chain: bool,
    target_plot_override: str,
    party_link: bool,
) -> Tuple[Dict[str, Any], Dict[str, Any], int]:
    """Evaluate compare_identity across ALL schedules on ``tx`` and return the most
    conservative (highest-relevance) ``(cand_fp, cmp_result, sched_idx)`` tuple."""
    scheds = tx.get("schedules") or [{}]
    best: Optional[Tuple[int, Dict[str, Any], Dict[str, Any], int]] = None
    for idx in range(len(scheds)):
        cand_fp = T.fingerprint(tx, sched_idx=idx)
        cmp_res = T.compare_identity(
            target_fp,
            cand_fp,
            cites_chain=cites_chain,
            target_plot_override=target_plot_override,
            party_link=party_link,
        )
        rank = _DISPOSITION_PRIORITY.get(cmp_res["disposition"], 99)
        if best is None or rank < best[0]:
            best = (rank, cand_fp, cmp_res, idx)
    assert best is not None
    return best[1], best[2], best[3]


def _compute_ext_ratio(target_fp: Dict[str, Any], cand_fp: Dict[str, Any]) -> Optional[float]:
    """Pinned direction: ``ext_ratio = candidate_sqft / target_sqft``.
      - ``> 1.03`` : candidate is larger than target (parent / pre-subdivision parcel)
      - ``0.97..1.03`` : congruent extent
      - ``< 0.97`` : candidate is smaller than target
      - ``None`` : missing extent on either side OR incompatible extent kinds (UDS vs LAND)
    Missing extent (0.0) is NEVER treated as congruent.
    """
    t_sq = float(target_fp.get("extent_sqft") or 0.0)
    c_sq = float(cand_fp.get("extent_sqft") or 0.0)
    if t_sq <= 0.0 or c_sq <= 0.0:
        return None
    if target_fp.get("extent_kind") != cand_fp.get("extent_kind"):
        return None
    return round(c_sq / t_sq, 4)


def _detect_common_layout_root_prs(
    transactions: List[Dict[str, Any]],
    *,
    min_distinct_plots: int = 3,
) -> Set[str]:
    """Return PR document IDs cited by many differently numbered plots in this EC.

    In Tamil Nadu layouts, the same root/partition deed often appears as the PR Number
    on dozens of unrelated individual plot sales. That shared citation is not evidence
    that those rows are the same chain — same trap as a shared parent survey list.
    """
    pr_to_plots: Dict[str, Set[str]] = {}
    for tx in transactions or []:
        plot = ""
        try:
            plot = str((T.fingerprint(tx) or {}).get("plot") or "").strip()
        except Exception:
            plot = str(((tx.get("schedules") or [{}])[0] or {}).get("plot_no") or "").strip()
        if not plot:
            continue
        for cid in _extract_cited_doc_ids(tx):
            if not cid:
                continue
            pr_to_plots.setdefault(cid, set()).add(plot)
    return {pr for pr, plots in pr_to_plots.items() if len(plots) >= int(min_distinct_plots)}


def _companion_unit_may_eliminate(
    *,
    plot_diff: bool,
    flat_diff: bool,
    plot_eq: bool,
    flat_eq: bool,
    door_eq: bool,
    names_target_plot: bool,
    matched_sides: List[str],
    s_rel: str,
    ext_ratio: Optional[float],
) -> Tuple[bool, str]:
    """Locked companion-plot/flat gate. Survey/extent alone never authorize elimination."""
    if flat_eq or door_eq:
        return False, "target flat/door number matches"
    # Same plot + different flat is a valid companion-flat elimination (apartment).
    # Same plot without flat_diff must not eliminate.
    if plot_eq and not flat_diff:
        return False, "target plot number matches"
    if not plot_diff and not flat_diff:
        return False, "no explicit differing plot/flat/door number"
    if names_target_plot and not flat_diff:
        return False, "boundary text names the target plot as a neighbour"
    if len(matched_sides or []) >= 3 and not flat_diff:
        return False, "three or more boundary sides match the target (possible plot-number typo)"
    if s_rel == "PARENT" or (ext_ratio is not None and ext_ratio > 1.03):
        return False, "candidate looks like parent / pre-subdivision land"
    return True, ""


# ---------------------------------------------------------------------------
# Main Deterministic Elimination Funnel
# ---------------------------------------------------------------------------

class ECEliminationFunnel:
    """Deterministic, auditable EC Elimination Funnel."""

    @classmethod
    def classify_entry(
        cls,
        tx: Dict[str, Any],
        target_fp: Dict[str, Any],
        *,
        pr_chain_doc_ids: Set[str],
        chain_parties: Iterable[str],
        mortgage_to_receipt: Dict[str, str],
        receipt_to_mortgages: Dict[str, List[str]],
        target_plot_override: str = "",
        parent_or_poa_doc_ids: Optional[Set[str]] = None,
        promoter_or_poa_parties: Optional[Iterable[str]] = None,
    ) -> Dict[str, Any]:
        """Classify a single EC transaction deterministically into ACTIVE, PARKED,
        or ELIMINATED with full audit provenance."""
        doc_id = _tx_doc_id(tx)
        nature_raw = _tx_nature_raw(tx)
        remarks = _tx_remarks_text(tx)
        nature_category = tx.get("nature_category") or T.classify_nature(nature_raw, remarks)

        cited_ids = _extract_cited_doc_ids(tx)
        cited_chain_docs = sorted(cited_ids & pr_chain_doc_ids)
        cites_chain = bool(cited_chain_docs)
        party_link, matched_chain_parties = _has_party_overlap(tx, chain_parties)

        t_plot = target_plot_override or str(target_fp.get("plot") or "")
        cand_fp, cmp_res, best_sched_idx = _evaluate_best_schedule(
            target_fp=target_fp,
            tx=tx,
            cites_chain=cites_chain,
            target_plot_override=t_plot,
            party_link=party_link,
        )
        disp = cmp_res["disposition"]
        s_rel = cmp_res["survey_relation"]
        bsim = cmp_res["boundary_comparison"]
        ext_ratio = _compute_ext_ratio(target_fp, cand_fp)

        plot_eq = bool(t_plot and cand_fp.get("plot") and t_plot == cand_fp["plot"])
        plot_diff = bool(t_plot and cand_fp.get("plot") and t_plot != cand_fp["plot"])
        flat_eq = bool(
            target_fp.get("flat")
            and cand_fp.get("flat")
            and target_fp["flat"].upper() == cand_fp["flat"].upper()
        )
        flat_diff = bool(
            target_fp.get("flat")
            and cand_fp.get("flat")
            and target_fp["flat"].upper() != cand_fp["flat"].upper()
        )
        door_eq = bool(set(target_fp.get("doors") or []) & set(cand_fp.get("doors") or []))

        # Provenance from WP-1 / WP-2 (unified with ec_property_tracer.tx_provenance)
        prov = T.tx_provenance(tx)
        ec_serial = prov["ec_serial"]
        source_page = prov["source_page"]
        source_page_end = prov["source_page_end"]
        source_pdf = prov["source_pdf"]

        orientation_info = detect_boundary_orientation_shift(
            target_fp.get("boundaries") or {},
            cand_fp.get("boundaries") or {},
        )
        cross_script_bounds = _is_cross_script_boundary_pair(
            target_fp.get("boundaries") or {},
            cand_fp.get("boundaries") or {},
            bsim.get("differing_sides") or [],
        )

        bucket = BUCKET_PARKED
        audit_code = CODE_PARKED_INSUFFICIENT_EVIDENCE
        reason = ""
        tripwire_triggered = False
        tripwire_basis: List[str] = []
        discharge_doc_id = ""
        discharged_mortgage_ids: List[str] = []
        downstream_label = ""

        # Narrow Big-Layout Master-POA / common layout-root companion exception.
        # parent_or_poa_doc_ids may include caller-supplied IDs plus auto-detected
        # common roots (PR cited by >= 3 distinct plots in this EC).
        parent_poa_set = set(parent_or_poa_doc_ids or set())
        promoter_list = list(promoter_or_poa_parties or [])
        names_target_plot = bool(cmp_res.get("names_target_plot"))
        only_parent_poa_cited = bool(parent_poa_set) and (
            not cited_chain_docs or set(cited_chain_docs).issubset(parent_poa_set)
        )
        only_promoter_matched = bool(promoter_list) and (
            not matched_chain_parties
            or all(
                any(T.parties_match(mp, pp)[0] for pp in promoter_list)
                for mp in matched_chain_parties
            )
        )
        companion_ok, _companion_block = _companion_unit_may_eliminate(
            plot_diff=plot_diff,
            flat_diff=flat_diff,
            plot_eq=plot_eq,
            flat_eq=flat_eq,
            door_eq=door_eq,
            names_target_plot=names_target_plot,
            matched_sides=list(bsim.get("matched_sides") or []),
            s_rel=str(s_rel or ""),
            ext_ratio=ext_ratio,
        )
        is_harmless_master_poa_companion = (
            companion_ok
            and (cites_chain or party_link)
            and nature_category not in ("CANCELLATION", "COURT_ORDER")
            and (not cites_chain or only_parent_poa_cited)
            and (
                (not party_link)
                or only_promoter_matched
                or (bool(parent_poa_set) and only_parent_poa_cited and not matched_chain_parties)
            )
            and (bool(parent_poa_set) or bool(promoter_list))
        )

        # ------------------------------------------------------------------
        # STAGE 0: Confirmed PR Title Chain (never eliminated)
        # ------------------------------------------------------------------
        if doc_id in pr_chain_doc_ids:
            bucket = BUCKET_ACTIVE
            audit_code = CODE_RETAINED_TARGET_CHAIN
            reason = f"Confirmed title deed {doc_id} in target property's PR lineage chain."

        # ------------------------------------------------------------------
        # STAGE 1: Public Road / OSR Gift to Statutory Local Body
        # ------------------------------------------------------------------
        else:
            is_road_gift, local_body = _is_road_or_osr_local_body_gift(
                tx, nature_category, plot_eq=plot_eq, flat_eq=flat_eq
            )
            if is_road_gift:
                bucket = BUCKET_ELIMINATED
                audit_code = CODE_EXCLUDED_ROAD_OSR_GIFT
                reason = (
                    f"Public road / OSR dedication gift to statutory local body ({local_body}); "
                    f"does not encumber target unit."
                )
                downstream_label = f"Excluded (Road/OSR Gift to {local_body}): Doc {doc_id}"

            # --------------------------------------------------------------
            # STAGE 2: Explicit 8-Disposition Mapping
            # --------------------------------------------------------------
            elif disp == "SAME_PARCEL":
                if nature_category == "COURT_ORDER":
                    bucket = BUCKET_ACTIVE
                    audit_code = CODE_FLAG_COURT_ATTACHMENT
                    reason = f"Court attachment / prohibitory order on target parcel (Doc {doc_id})."
                elif nature_category == "CANCELLATION":
                    bucket = BUCKET_ACTIVE
                    audit_code = CODE_FLAG_DEED_CANCELLATION
                    reason = f"Registered cancellation deed affecting target parcel (Doc {doc_id})."
                elif nature_category == "MORTGAGE":
                    dis_id = mortgage_to_receipt.get(doc_id, "")
                    if dis_id:
                        bucket = BUCKET_ELIMINATED
                        audit_code = CODE_EXCLUDED_DISCHARGED_MORTGAGE
                        discharge_doc_id = dis_id
                        reason = (
                            f"Mortgage Doc {doc_id} explicitly discharged by registered Receipt "
                            f"Doc {dis_id}."
                        )
                        downstream_label = f"Discharged: Doc {doc_id} via Receipt {dis_id}"
                    else:
                        bucket = BUCKET_ACTIVE
                        audit_code = CODE_FLAG_ACTIVE_MORTGAGE
                        reason = (
                            f"Unsatisfied mortgage on target parcel (Doc {doc_id}); no matching "
                            f"discharge receipt citing {doc_id} found in EC."
                        )
                elif nature_category == "MORTGAGE_DISCHARGE" and doc_id in receipt_to_mortgages:
                    discharged_mortgage_ids = list(receipt_to_mortgages[doc_id])
                    bucket = BUCKET_ELIMINATED
                    audit_code = CODE_EXCLUDED_DISCHARGED_MORTGAGE
                    reason = (
                        f"Statutory discharge receipt Doc {doc_id} satisfying mortgage(s) "
                        f"{', '.join(discharged_mortgage_ids)}."
                    )
                    downstream_label = (
                        f"Discharge Receipt: Doc {doc_id} clearing {', '.join(discharged_mortgage_ids)}"
                    )
                elif nature_category in T.CONVEYANCE_CATEGORIES:
                    bucket = BUCKET_ACTIVE
                    audit_code = CODE_FLAG_SAME_PLOT_DOUBLE_SALE
                    reason = (
                        f"Competing/post-target conveyance ({nature_category}) on target parcel "
                        f"outside confirmed PR chain (Doc {doc_id})."
                    )
                else:
                    bucket = BUCKET_ACTIVE
                    audit_code = CODE_RETAINED_TARGET_CLAIM
                    reason = (
                        f"Registered {nature_category} on target parcel kept for scrutiny "
                        f"(Doc {doc_id})."
                    )

            elif disp == "CONFLICTING_IDENTITY":
                if is_harmless_master_poa_companion:
                    bucket = BUCKET_ELIMINATED
                    if flat_diff:
                        audit_code = CODE_EXCLUDED_COMPANION_FLAT
                        reason = (
                            f"Companion unit/flat ({cand_fp.get('flat') or '?'}) under shared "
                            f"master POA / layout promoter deed."
                        )
                        downstream_label = (
                            f"Excluded (Companion Flat {cand_fp.get('flat') or '?'}): Doc {doc_id}"
                        )
                    else:
                        audit_code = CODE_EXCLUDED_COMPANION_PLOT
                        reason = (
                            f"Companion plot ({cand_fp.get('plot') or '?'}) under shared "
                            f"master POA / layout promoter deed."
                        )
                        downstream_label = (
                            f"Excluded (Companion Plot {cand_fp.get('plot') or '?'}): Doc {doc_id}"
                        )
                elif cites_chain and nature_category in _ADVERSE_TRIPWIRE_NATURES:
                    tripwire_triggered = True
                    tripwire_basis.append(f"cites_chain:{','.join(cited_chain_docs)}")
                    if party_link:
                        tripwire_basis.append("party_link")
                    bucket = BUCKET_ACTIVE
                    audit_code = CODE_FLAG_TRIPWIRE_ADVERSE
                    reason = (
                        f"SAFETY TRIPWIRE -> ACTIVE: Doc {doc_id} ({nature_category}) "
                        f"has conflicting identity ({'; '.join(cmp_res['evidence'].get('conflicting') or [])}) "
                        f"but cites chain deed(s) {', '.join(cited_chain_docs)}; cannot be eliminated."
                    )
                else:
                    bucket = BUCKET_PARKED
                    audit_code = CODE_PARKED_CONFLICTING_IDENTITY
                    reason = (
                        f"Conflicting identity signals on Doc {doc_id} — never auto-eliminated "
                        f"({'; '.join(cmp_res['evidence'].get('conflicting') or [])})."
                    )
                    if cites_chain or party_link:
                        tripwire_triggered = True
                        if cites_chain:
                            tripwire_basis.append(f"cites_chain:{','.join(cited_chain_docs)}")
                        if party_link:
                            tripwire_basis.append("party_link")

            elif disp == "PARENT_PARCEL":
                bucket = BUCKET_PARKED
                audit_code = CODE_PARKED_PARENT_PRE_SUBDIVISION
                reason = (
                    f"Pre-subdivision / larger parent-survey holding (survey_relation={s_rel}, "
                    f"ext_ratio={ext_ratio}); parked for lineage review, never auto-retained "
                    f"as confirmed pedigree."
                )

            elif disp == "INSUFFICIENT_EVIDENCE":
                # Strict 6-condition EXCLUDED_BOUNDARY_RULE_OF_TWO check
                rule_of_two_ok = (
                    not cites_chain
                    and not party_link
                    and s_rel != "PARENT"
                    and (ext_ratio is None or ext_ratio <= 1.03)
                    and not plot_eq
                    and not flat_eq
                    and not door_eq
                    and len(bsim.get("matched_sides") or []) == 0
                    and len(bsim.get("differing_sides") or []) >= 2
                    and not cross_script_bounds
                    and not orientation_info["orientation_shift_suspected"]
                )
                if rule_of_two_ok:
                    bucket = BUCKET_ELIMINATED
                    audit_code = CODE_EXCLUDED_BOUNDARY_RULE_OF_TWO
                    diff_sides = ", ".join(bsim["differing_sides"])
                    reason = (
                        f"Zero matched boundaries and {len(bsim['differing_sides'])} non-missing "
                        f"differing cardinal sides ({diff_sides}) with no orientation shift, "
                        f"no parent-parcel relation, and no chain/party link."
                    )
                    downstream_label = f"Excluded (Boundary Rule-of-Two: {diff_sides}): Doc {doc_id}"
                else:
                    bucket = BUCKET_PARKED
                    audit_code = CODE_PARKED_INSUFFICIENT_EVIDENCE
                    extra_notes = []
                    if orientation_info["orientation_shift_suspected"]:
                        extra_notes.append(
                            f"orientation shift suspected ({orientation_info['best_permutation']} "
                            f"matches {', '.join(orientation_info['permuted_matched_sides'])})"
                        )
                    if cross_script_bounds:
                        extra_notes.append("cross-script Tamil/English boundaries — manual check")
                    if ext_ratio is not None and ext_ratio > 1.03:
                        extra_notes.append(f"larger parcel ext_ratio={ext_ratio}")
                    suffix = f" [{'; '.join(extra_notes)}]" if extra_notes else ""
                    reason = (
                        f"Insufficient identity evidence on Doc {doc_id} "
                        f"(missing: {', '.join(cmp_res['evidence'].get('missing') or ['unspecified'])})."
                        f"{suffix}"
                    )

            elif disp == "SIBLING_OR_REMAINDER":
                bucket = BUCKET_ELIMINATED
                audit_code = CODE_EXCLUDED_DISJOINT_SUBDIVISION
                reason = (
                    f"Disjoint revenue subdivision ({cand_fp.get('survey_raw') or 'sibling'}) "
                    f"distinct from target survey ({target_fp.get('survey_raw') or '-'})."
                )
                downstream_label = (
                    f"Excluded (Disjoint Subdivision {cand_fp.get('survey_raw') or ''}): Doc {doc_id}"
                )

            elif disp == "SAME_LAND_DIFFERENT_UNIT":
                if companion_ok:
                    bucket = BUCKET_ELIMINATED
                    audit_code = CODE_EXCLUDED_COMPANION_FLAT
                    reason = (
                        f"Companion unit/flat ({cand_fp.get('flat') or '?'}) on shared land, "
                        f"distinct from target flat ({target_fp.get('flat') or '?'})."
                    )
                    downstream_label = (
                        f"Excluded (Companion Flat {cand_fp.get('flat') or '?'}): Doc {doc_id}"
                    )
                else:
                    bucket = BUCKET_PARKED
                    audit_code = CODE_PARKED_INSUFFICIENT_EVIDENCE
                    reason = (
                        f"Possible companion flat on Doc {doc_id} parked — "
                        f"{_companion_block or 'unit identity not conclusive for elimination'}."
                    )

            elif disp == "NEIGHBOR":
                if companion_ok:
                    bucket = BUCKET_ELIMINATED
                    audit_code = CODE_EXCLUDED_COMPANION_PLOT
                    reason = (
                        f"Companion / neighbouring plot ({cand_fp.get('plot') or 'adjoining'}) "
                        f"in layout, distinct from target plot ({t_plot or '?'})."
                    )
                    downstream_label = (
                        f"Excluded (Companion Plot {cand_fp.get('plot') or 'neighbour'}): Doc {doc_id}"
                    )
                else:
                    bucket = BUCKET_PARKED
                    audit_code = CODE_PARKED_INSUFFICIENT_EVIDENCE
                    reason = (
                        f"Layout neighbour signal on Doc {doc_id} parked — "
                        f"{_companion_block or 'not safe to eliminate without an explicit differing plot number'}."
                    )

            elif disp == "UNRELATED_PARCEL":
                bucket = BUCKET_ELIMINATED
                audit_code = CODE_EXCLUDED_UNRELATED_SURVEY
                reason = (
                    f"Unrelated base survey ({cand_fp.get('survey_raw') or '?'}) disjoint from "
                    f"target survey ({target_fp.get('survey_raw') or '?'})."
                )
                downstream_label = (
                    f"Excluded (Unrelated Survey {cand_fp.get('survey_raw') or '?'}): Doc {doc_id}"
                )

            # --------------------------------------------------------------
            # HARD SAFETY TRIPWIRE OVERRIDE
            # Guards EVERY geographic elimination against silent false drops.
            # --------------------------------------------------------------
            geographic_exclusions = {
                CODE_EXCLUDED_BOUNDARY_RULE_OF_TWO,
                CODE_EXCLUDED_DISJOINT_SUBDIVISION,
                CODE_EXCLUDED_COMPANION_FLAT,
                CODE_EXCLUDED_COMPANION_PLOT,
                CODE_EXCLUDED_UNRELATED_SURVEY,
            }
            if bucket == BUCKET_ELIMINATED and audit_code in geographic_exclusions:
                if cites_chain or party_link:
                    if is_harmless_master_poa_companion:
                        reason += " [Companion unit under shared master POA / layout promoter deed.]"
                    else:
                        tripwire_triggered = True
                        if cites_chain:
                            tripwire_basis.append(f"cites_chain:{','.join(cited_chain_docs)}")
                        if party_link:
                            tripwire_basis.append("party_link")
                        if cites_chain and nature_category in _ADVERSE_TRIPWIRE_NATURES:
                            bucket = BUCKET_ACTIVE
                            audit_code = CODE_FLAG_TRIPWIRE_ADVERSE
                            reason = (
                                f"SAFETY TRIPWIRE -> ACTIVE: Doc {doc_id} ({nature_category}) "
                                f"classified as {disp} but cites chain deed(s) "
                                f"{', '.join(cited_chain_docs)}; cannot be eliminated."
                            )
                        else:
                            bucket = BUCKET_PARKED
                            audit_code = CODE_PARKED_SAFETY_TRIPWIRE
                            reason = (
                                f"SAFETY TRIPWIRE -> PARKED: Doc {doc_id} classified as {disp} "
                                f"but triggered safety tripwire ({', '.join(tripwire_basis)}); "
                                f"cannot be eliminated."
                            )
                        downstream_label = ""

        return {
            "document_id": doc_id,
            "ec_serial": ec_serial,
            "source_pdf": source_pdf,
            "source_page": source_page,
            "source_page_end": source_page_end,
            "schedule_index_evaluated": best_sched_idx,
            "nature_of_deed": nature_raw,
            "nature_category": nature_category,
            "compare_identity_disposition": disp,
            "survey_relation": s_rel,
            "ext_ratio": ext_ratio,
            "ext_ratio_definition": "candidate_sqft / target_sqft",
            "bucket": bucket,
            "audit_code": audit_code,
            "reason": reason,
            "downstream_label": downstream_label,
            "tripwire_triggered": tripwire_triggered,
            "tripwire_basis": tripwire_basis,
            "cites_chain": cites_chain,
            "cited_chain_docs": cited_chain_docs,
            "party_link": party_link,
            "matched_chain_parties": matched_chain_parties,
            "discharge_doc_id": discharge_doc_id,
            "discharged_mortgage_ids": discharged_mortgage_ids,
            "boundary_comparison": bsim,
            "orientation_shift": orientation_info,
            "cross_script_boundaries": cross_script_bounds,
            "evidence": cmp_res.get("evidence") or {"matching": [], "conflicting": [], "missing": []},
        }

    @classmethod
    def run(
        cls,
        transactions: List[Dict[str, Any]],
        target_fp: Dict[str, Any],
        *,
        pr_chain_doc_ids: Iterable[str],
        chain_parties: Iterable[str],
        target_plot_override: str = "",
        parent_or_poa_doc_ids: Optional[Iterable[str]] = None,
        promoter_or_poa_parties: Optional[Iterable[str]] = None,
    ) -> Dict[str, Any]:
        """Run the deterministic elimination funnel over all EC ledger transactions."""
        chain_id_set = {str(d).strip() for d in (pr_chain_doc_ids or []) if str(d).strip()}
        chain_party_list = [str(p).strip() for p in (chain_parties or []) if str(p).strip()]
        parent_poa_set = {str(d).strip() for d in (parent_or_poa_doc_ids or []) if str(d).strip()}
        promoter_list = [str(p).strip() for p in (promoter_or_poa_parties or []) if str(p).strip()]
        # Auto-detect shared layout root / partition PRs (cited by many distinct plots).
        common_root_prs = _detect_common_layout_root_prs(list(transactions or []))
        parent_poa_set |= common_root_prs

        m2r, r2m = _build_one_to_one_discharge_map(transactions)

        entries: List[Dict[str, Any]] = []
        active: List[Dict[str, Any]] = []
        parked: List[Dict[str, Any]] = []
        eliminated: List[Dict[str, Any]] = []
        counts_by_code: Dict[str, int] = {}

        for tx in transactions:
            rec = cls.classify_entry(
                tx,
                target_fp,
                pr_chain_doc_ids=chain_id_set,
                chain_parties=chain_party_list,
                mortgage_to_receipt=m2r,
                receipt_to_mortgages=r2m,
                target_plot_override=target_plot_override,
                parent_or_poa_doc_ids=parent_poa_set,
                promoter_or_poa_parties=promoter_list,
            )
            rec["common_layout_root_prs"] = sorted(common_root_prs)
            entries.append(rec)
            code = rec["audit_code"]
            counts_by_code[code] = counts_by_code.get(code, 0) + 1
            if rec["bucket"] == BUCKET_ACTIVE:
                active.append(rec)
            elif rec["bucket"] == BUCKET_PARKED:
                parked.append(rec)
            else:
                eliminated.append(rec)

        discharged_labeled = [
            {
                "document_id": e["document_id"],
                "discharge_doc_id": e["discharge_doc_id"],
                "discharged_mortgage_ids": e["discharged_mortgage_ids"],
                "label": e["downstream_label"] or f"Discharged: Doc {e['document_id']}",
                "ec_serial": e["ec_serial"],
                "source_pdf": e["source_pdf"],
                "source_page": e["source_page"],
            }
            for e in eliminated
            if e["audit_code"] == CODE_EXCLUDED_DISCHARGED_MORTGAGE
        ]

        return {
            "schema_version": "1.0",
            "total_evaluated": len(entries),
            "counts_by_bucket": {
                BUCKET_ACTIVE: len(active),
                BUCKET_PARKED: len(parked),
                BUCKET_ELIMINATED: len(eliminated),
            },
            "counts_by_code": counts_by_code,
            "common_layout_root_prs": sorted(common_root_prs),
            "active_entries": active,
            "parked_entries": parked,
            "eliminated_entries": eliminated,
            "discharged_encumbrances_labeled": discharged_labeled,
            "tripwire_escalations_count": sum(1 for e in entries if e["tripwire_triggered"]),
            "entries": entries,
        }


# ---------------------------------------------------------------------------
# Append-Only / Idempotent Audit Log Writer (ec_elimination_log.json)
# ---------------------------------------------------------------------------

def _canonical_entry_key(entry: Dict[str, Any]) -> str:
    doc_id = str(entry.get("document_id") or "").strip()
    serial = str(entry.get("ec_serial") if entry.get("ec_serial") is not None else "").strip()
    pdf = os.path.basename(str(entry.get("source_pdf") or "").strip())
    return f"{doc_id}|{serial}|{pdf}"


def write_elimination_log(
    log_path: str,
    funnel_result: Dict[str, Any],
    *,
    run_label: str = "",
    timestamp: Optional[str] = None,
) -> Dict[str, Any]:
    """Write or update ``ec_elimination_log.json`` in append-only / idempotent mode.

    Guarantees:
      1. ``runs[]`` is strictly append-only across repeated ``--analyze-only`` runs.
      2. ``entries[]`` is keyed canonically by ``(document_id, ec_serial, source_pdf)``:
         - Re-running on identical inputs never duplicates or drops rows.
         - ``first_seen_at`` is preserved; ``last_verified_at`` refreshes.
         - If an entry's ``bucket`` or ``audit_code`` changes between runs (e.g. a
           later EC window reveals a discharge receipt), ``previous_bucket``,
           ``previous_audit_code``, ``reclassified_at``, and ``reclassification_history``
           record the exact transition rather than silently overwriting history.
         - Any previously seen key absent in the current run is retained with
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
        except Exception:
            existing = {}

    runs: List[Dict[str, Any]] = list(existing.get("runs") or [])
    runs.append({
        "run_seq": len(runs) + 1,
        "run_timestamp": now,
        "run_label": run_label,
        "total_evaluated": int(funnel_result.get("total_evaluated") or 0),
        "counts_by_bucket": dict(funnel_result.get("counts_by_bucket") or {}),
        "counts_by_code": dict(funnel_result.get("counts_by_code") or {}),
        "tripwire_escalations_count": int(funnel_result.get("tripwire_escalations_count") or 0),
    })

    existing_by_key: Dict[str, Dict[str, Any]] = {}
    ordered_keys: List[str] = []
    for prev in existing.get("entries") or []:
        k = _canonical_entry_key(prev)
        if k not in existing_by_key:
            existing_by_key[k] = dict(prev)
            ordered_keys.append(k)

    seen_now: Set[str] = set()
    for cur in funnel_result.get("entries") or []:
        k = _canonical_entry_key(cur)
        seen_now.add(k)
        if k not in existing_by_key:
            row = dict(cur)
            row["canonical_key"] = k
            row["first_seen_at"] = now
            row["last_verified_at"] = now
            row["previous_bucket"] = None
            row["previous_audit_code"] = None
            row["reclassified_at"] = None
            row["reclassification_history"] = []
            row["absent_in_latest_run"] = False
            existing_by_key[k] = row
            ordered_keys.append(k)
        else:
            prev = existing_by_key[k]
            old_bucket = prev.get("bucket")
            old_code = prev.get("audit_code")
            new_bucket = cur.get("bucket")
            new_code = cur.get("audit_code")
            history = list(prev.get("reclassification_history") or [])
            prev_bucket = prev.get("previous_bucket")
            prev_code = prev.get("previous_audit_code")
            reclassified_at = prev.get("reclassified_at")

            if old_bucket != new_bucket or old_code != new_code:
                prev_bucket = old_bucket
                prev_code = old_code
                reclassified_at = now
                history.append({
                    "at": now,
                    "from_bucket": old_bucket,
                    "to_bucket": new_bucket,
                    "from_audit_code": old_code,
                    "to_audit_code": new_code,
                    "reason": cur.get("reason") or "",
                })

            updated = dict(cur)
            updated["canonical_key"] = k
            updated["first_seen_at"] = prev.get("first_seen_at") or now
            updated["last_verified_at"] = now
            updated["previous_bucket"] = prev_bucket
            updated["previous_audit_code"] = prev_code
            updated["reclassified_at"] = reclassified_at
            updated["reclassification_history"] = history
            updated["absent_in_latest_run"] = False
            existing_by_key[k] = updated

    for k in ordered_keys:
        if k not in seen_now:
            existing_by_key[k]["absent_in_latest_run"] = True

    merged_entries = [existing_by_key[k] for k in ordered_keys]
    payload = {
        "schema_version": "1.0",
        "append_only": True,
        "updated_at": now,
        "run_count": len(runs),
        "total_unique_entries": len(merged_entries),
        "latest_counts_by_bucket": dict(funnel_result.get("counts_by_bucket") or {}),
        "latest_counts_by_code": dict(funnel_result.get("counts_by_code") or {}),
        "runs": runs,
        "entries": merged_entries,
    }
    os.makedirs(os.path.dirname(os.path.abspath(log_path)), exist_ok=True)
    with open(log_path, "w", encoding="utf-8") as fp:
        json.dump(payload, fp, indent=2, ensure_ascii=False, default=str)
    return payload
