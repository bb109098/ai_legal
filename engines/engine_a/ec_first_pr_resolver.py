"""
ec_first_pr_resolver.py - EC-First Lazy PR Resolution & Delta EC Controller
===========================================================================
Reduces TNREGINET portal hits by reversing the upfront PR crawl, without
silently treating "not in this EC" as proof a cited PR is safe to skip:

1. Start with ONLY the confirmed Root (Main) Deed -> build root-only lineage.
2. Run Pass-1 Engine B EC immediately using the Main Deed's SRO, village(s), verbatim
   surveys (schedule + full remarks), and urban TSLR identity.
3. Walk the PR citation chain inside the downloaded EC ledger first (0 portal hits for
   any cited PR deed already present in the EC!).
4. When a cited PR deed is NOT in the EC ledger:
   - ALWAYS fetch that PR deed via TNREGINET `getDocument` (same path as the main deed).
     "Not found in Pass-1 EC" is never treated as proof the deed does not exist.
   - Layout first-sale fan-out still fetches every cited parent so extents can be verified.
   - Layout subsequent-sale fan-out also fetches missing cited PRs (no silent skip).
   - If fetch fails / cannot be resolved: record an honest named gap (`missing_pr_deeds`)
     for the final report — never drop silently.
5. After a successful fetch, decide whether to run Delta EC for any NEW geography
   (old village split, old survey number, etc.):
   - If the PR registration year is before the EC floor (default 01-Jan-1990): always
     keep the fetched deed and NEVER run Delta EC (`PR_DEED_KEPT_WITHOUT_DELTA_EC_PRE_FLOOR`).
   - Within 30 years (and on/after the EC floor): always Delta EC when new geography appears.
   - Immediate / first PR on/after the floor, even if older than 30 years: still Delta EC
     when new geography appears.
   - Older than 30 years AND already 3+ title transfers within 30 years AND not the
     immediate PR: keep the fetched PR deed for the chain, but do NOT re-run EC for that
     older geography (`PR_DEED_KEPT_WITHOUT_DELTA_EC`).
6. Pass-1 and Delta EC windows are EC floor → yesterday (not 1975 → today). Delta EC may
   reuse the captcha-verified website count session from Pass-1.
"""
from __future__ import annotations

import datetime
import json
import os
import re
import shutil
import sys
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

_ENG_A = os.path.dirname(os.path.abspath(__file__))
_ENGINES = os.path.dirname(_ENG_A)
_ENG_B = os.path.join(_ENGINES, "engine_b")
_ENG_C = os.path.join(_ENGINES, "engine_c")
for _p in (_ENG_A, _ENG_B, _ENG_C, _ENGINES):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from engine_a_core import EngineACore  # noqa: E402
from pdf_deterministic_extractor import PDFDeterministicExtractor  # noqa: E402
from recursive_pr_engine import RecursivePREngine  # noqa: E402
from remarks_intelligence import RemarksIntelligence, SQFT_PER_ACRE, SQFT_PER_CENT  # noqa: E402
from ec_property_tracer import CONVEYANCE_CATEGORIES, classify_nature  # noqa: E402

try:
    import progress_events
except Exception:
    class _NoopProgress:
        STEP_CHAIN = 2
        STEP_PLAN = 3
        STEP_COLLECT = 4
        @staticmethod
        def step(*_a, **_k): pass
        @staticmethod
        def note(*_a, **_k): pass
        @staticmethod
        def emit(*_a, **_k): pass
        @staticmethod
        def set_captcha_context(*_a, **_k): pass
        @staticmethod
        def clear_captcha_context(*_a, **_k): pass
    progress_events = _NoopProgress()


# Legacy alias kept for report/audit compatibility; now means "fetched PR kept, no Delta EC".
SKIP_30YR_TRANSFER_CUTOFF = "SKIPPED_30YR_TRANSFER_CUTOFF"
KEEP_PR_DEED_WITHOUT_DELTA_EC = "PR_DEED_KEPT_WITHOUT_DELTA_EC"
KEEP_PR_DEED_WITHOUT_DELTA_EC_PRE_FLOOR = "PR_DEED_KEPT_WITHOUT_DELTA_EC_PRE_FLOOR"
# Deprecated as a fetch-skip reason (fetch is always attempted); retained for old fixtures/reports.
SKIP_LAYOUT_FANOUT_SUBSEQUENT = "SKIPPED_LAYOUT_FANOUT_SUBSEQUENT_SALE"
SKIP_PRE_1975_HORIZON = "PRE_1975_ANCESTRAL_ROOT"

DEFAULT_MIN_TITLE_TRANSFERS = 3
DEFAULT_TRANSFER_WINDOW_YEARS = 30
DEFAULT_PR_MAX_AGE_YEARS = 30
DEFAULT_LAYOUT_FANOUT_THRESHOLD = 3
DEFAULT_MAX_DELTA_EC_PASSES = 3

# Natures that represent a layout-formation / promoter / aggregation record (not an individual resale plot)
_LAYOUT_FORMATION_NATURES = {"POWER_OF_ATTORNEY", "PARTITION", "CONSTRUCTION", "AGREEMENT"}


def _norm_doc_id(doc_no: Any, year: Any) -> str:
    d = str(doc_no or "").strip()
    y = str(year or "").strip()
    if not d or not y:
        return ""
    if d.isdigit():
        d = str(int(d))
    return f"{d}/{y}"


def _parse_doc_id(doc_id: str) -> Tuple[str, str]:
    m = re.fullmatch(r"\s*(\d{1,6})\s*/\s*((?:19|20)\d{2})\s*", str(doc_id or ""))
    if not m:
        return "", ""
    return str(int(m.group(1))), m.group(2)


def _entry_doc_id(entry: Dict[str, Any]) -> str:
    reg = (entry or {}).get("registration_particulars") or {}
    return _norm_doc_id(reg.get("document_number"), reg.get("registration_year"))


def _entry_year(entry: Dict[str, Any]) -> Optional[int]:
    reg = (entry or {}).get("registration_particulars") or {}
    y = str(reg.get("registration_year") or "").strip()
    if y.isdigit():
        return int(y)
    d_id = _entry_doc_id(entry)
    _, y2 = _parse_doc_id(d_id)
    return int(y2) if y2.isdigit() else None


def _entry_nature_text(entry: Dict[str, Any]) -> str:
    reg = (entry or {}).get("registration_particulars") or {}
    return str(reg.get("nature_of_deed") or "").strip()


def is_title_transfer_deed(entry: Dict[str, Any]) -> bool:
    """True strictly for genuine title-transfer conveyances (excludes MOD/mortgage, discharge, release, POA)."""
    cat = classify_nature(_entry_nature_text(entry))
    return cat in CONVEYANCE_CATEGORIES


def _entry_extent_sqft_and_raw(entry: Dict[str, Any]) -> Tuple[float, str]:
    """Sum structured schedule extents for a deed/EC entry; fall back to full remarks extents if blank."""
    total_sqft = 0.0
    raw_parts: List[str] = []
    for sched in (entry or {}).get("schedules") or []:
        if not isinstance(sched, dict):
            continue
        ext = sched.get("extent")
        if isinstance(ext, dict):
            val = float(ext.get("sqft") or 0.0)
            raw = str(ext.get("raw") or "").strip()
            if val <= 0 and raw:
                val = float(PDFDeterministicExtractor._parse_extent_dict(raw).get("sqft") or 0.0)
            if val > 0:
                total_sqft += val
            if raw:
                raw_parts.append(raw)
        elif isinstance(ext, str) and ext.strip():
            parsed = PDFDeterministicExtractor._parse_extent_dict(ext)
            val = float(parsed.get("sqft") or 0.0)
            if val > 0:
                total_sqft += val
            raw_parts.append(ext.strip())

    if total_sqft <= 0:
        intel = RemarksIntelligence.extract_from_entry(entry)
        rem_exts = intel.get("extents") or []
        if rem_exts:
            best = max(rem_exts, key=lambda x: float(x.get("sqft") or 0.0))
            total_sqft = float(best.get("sqft") or 0.0)
            if best.get("raw"):
                raw_parts.append(str(best["raw"]))

    return round(total_sqft, 2), " + ".join(dict.fromkeys(raw_parts))


def collect_entry_pr_citations(entry: Dict[str, Any], *, own_doc_id: str = "") -> Tuple[List[Dict[str, str]], Dict[str, Any]]:
    """Merge structured `pr_lineage.pr_documents` with PR citations extracted from full remarks."""
    own = own_doc_id or _entry_doc_id(entry)
    intel = RemarksIntelligence.extract_from_entry(entry, own_doc_id=own)
    merged: List[Dict[str, str]] = []
    seen: Set[str] = set()

    for p in ((entry or {}).get("pr_lineage") or {}).get("pr_documents") or []:
        if not isinstance(p, dict):
            continue
        d_no = str(p.get("doc_no") or "").strip()
        yr = str(p.get("year") or "").strip()
        fmt = _norm_doc_id(d_no, yr)
        if not fmt or fmt == own or fmt in seen:
            continue
        seen.add(fmt)
        d_clean, y_clean = _parse_doc_id(fmt)
        if d_clean and y_clean:
            merged.append({"doc_no": d_clean, "year": y_clean, "formatted": fmt, "source": "pr_field"})

    for rp in intel.get("pr_documents") or []:
        fmt = _norm_doc_id(rp.get("doc_no"), rp.get("year"))
        if not fmt or fmt == own or fmt in seen:
            continue
        seen.add(fmt)
        d_clean, y_clean = _parse_doc_id(fmt)
        if d_clean and y_clean:
            merged.append({
                "doc_no": d_clean,
                "year": y_clean,
                "formatted": fmt,
                "source": "remarks_full",
                "context": str(rp.get("context") or ""),
            })

    return merged, intel


def should_skip_30yr_transfer_cutoff(
    pr_year: int,
    chain_entries: Sequence[Dict[str, Any]],
    *,
    reference_year: Optional[int] = None,
    min_transfers: int = DEFAULT_MIN_TITLE_TRANSFERS,
    window_years: int = DEFAULT_TRANSFER_WINDOW_YEARS,
    max_pr_age_years: int = DEFAULT_PR_MAX_AGE_YEARS,
) -> Tuple[bool, Dict[str, Any]]:
    """
    Narrow Rule A for Delta EC only (never for skipping the PR deed fetch).

    If >= 3 genuine title transfers (excluding MOD/mortgage, discharge, release)
    occurred within the last 30 years AND the prior PR is older than 30 years,
    the PR deed is still fetched and kept, but Delta EC for that older geography
    may be skipped — unless the PR is the immediate parent of the root deed.
    """
    ref_yr = int(reference_year or datetime.date.today().year)
    pr_age = ref_yr - int(pr_year)
    transfers_in_window: List[str] = []
    seen_ids: Set[str] = set()
    for ent in chain_entries or []:
        if not isinstance(ent, dict):
            continue
        if not is_title_transfer_deed(ent):
            continue
        yr = _entry_year(ent)
        if yr is None:
            continue
        if (ref_yr - yr) <= window_years:
            d_id = _entry_doc_id(ent) or f"year:{yr}"
            if d_id not in seen_ids:
                seen_ids.add(d_id)
                transfers_in_window.append(d_id)

    skip = (len(transfers_in_window) >= min_transfers) and (pr_age > max_pr_age_years)
    return skip, {
        "reference_year": ref_yr,
        "pr_year": int(pr_year),
        "pr_age_years": pr_age,
        "conveyance_transfers_within_30y": len(transfers_in_window),
        "transfer_doc_ids_within_30y": transfers_in_window,
        "min_transfers_required": min_transfers,
        "window_years": window_years,
    }


def _ec_floor_year() -> int:
    try:
        from ec_constants import ec_system_start_year
        return int(ec_system_start_year())
    except Exception:
        try:
            from engines.engine_b.ec_constants import ec_system_start_year
            return int(ec_system_start_year())
        except Exception:
            return 1990


def should_run_delta_ec_for_fetched_pr(
    pr_year: int,
    chain_entries: Sequence[Dict[str, Any]],
    *,
    is_immediate_pr: bool,
    reference_year: Optional[int] = None,
    min_transfers: int = DEFAULT_MIN_TITLE_TRANSFERS,
    window_years: int = DEFAULT_TRANSFER_WINDOW_YEARS,
    max_pr_age_years: int = DEFAULT_PR_MAX_AGE_YEARS,
) -> Tuple[bool, Dict[str, Any]]:
    """Return whether a successfully fetched missing PR should trigger Delta EC on new geography.

    Product rule: a cited PR registered before the EC floor (default 1990) that was missing
    from the floor→yesterday EC is document-fetched only — never Delta EC for that older
    geography (even if it is the immediate parent of the root deed).
    """
    floor_yr = _ec_floor_year()
    info: Dict[str, Any] = {
        "ec_floor_year": floor_yr,
        "pr_year": int(pr_year),
        "is_immediate_pr": bool(is_immediate_pr),
    }
    if int(pr_year) < floor_yr:
        info["delta_decision"] = KEEP_PR_DEED_WITHOUT_DELTA_EC_PRE_FLOOR
        info["reason"] = (
            f"PR year {pr_year} is before EC floor {floor_yr}; keep fetched deed, skip Delta EC"
        )
        return False, info

    skip_delta, cutoff_info = should_skip_30yr_transfer_cutoff(
        pr_year,
        chain_entries,
        reference_year=reference_year,
        min_transfers=min_transfers,
        window_years=window_years,
        max_pr_age_years=max_pr_age_years,
    )
    info.update(cutoff_info)
    info["is_immediate_pr"] = bool(is_immediate_pr)
    if is_immediate_pr:
        info["delta_decision"] = "RUN_DELTA_IMMEDIATE_PR"
        return True, info
    if int(info.get("pr_age_years") or 0) <= int(max_pr_age_years):
        info["delta_decision"] = "RUN_DELTA_WITHIN_30Y"
        return True, info
    if skip_delta:
        info["delta_decision"] = KEEP_PR_DEED_WITHOUT_DELTA_EC
        return False, info
    info["delta_decision"] = "RUN_DELTA_OLD_PR_FEWER_THAN_3_TRANSFERS"
    return True, info


def classify_layout_multi_pr(
    curr_entry: Dict[str, Any],
    depth: int,
    cited_pr_list: Sequence[Dict[str, str]],
    target_extent_sqft: float,
    *,
    curr_remarks_intel: Optional[Dict[str, Any]] = None,
    fanout_threshold: int = DEFAULT_LAYOUT_FANOUT_THRESHOLD,
) -> Dict[str, Any]:
    """
    Rule B: Layout multi-PR fan-out classification (>= 3 PR documents cited on one record).

    - Direct first sale from layout formation (`is_direct_layout_first_sale=True`):
      * Target deed itself (`depth == 0`) cites >= 3 parent PR deeds, OR
      * Immediate parent (`depth == 1`) is a layout-formation / promoter / parent-land
        aggregation deed (extent >= 2x target plot, OR promoter/layout nature such as
        POA/Partition/Construction/Agreement, OR remarks explicitly indicate layout
        formation and extent is larger than or not smaller than target plot).
      -> Must fetch/check ALL cited parent PR deeds and report individual + combined extents.

    - Subsequent resale (`is_direct_layout_first_sale=False`):
      * Read any cited PR deeds already available in the EC ledger (0 portal hits).
      * Missing cited PRs are still fetched via getDocument (never silently skipped);
        Delta EC for their geography follows the 30-year / immediate-PR rules.
    """
    pr_count = len(cited_pr_list or [])
    if pr_count < fanout_threshold:
        return {
            "is_fanout": False,
            "is_direct_layout_first_sale": False,
            "mode": "NORMAL",
            "cited_pr_count": pr_count,
            "reason": "",
        }

    intel = curr_remarks_intel or RemarksIntelligence.extract_from_entry(curr_entry)
    curr_sqft, _ = _entry_extent_sqft_and_raw(curr_entry)
    curr_cat = classify_nature(_entry_nature_text(curr_entry))
    is_layout_rem = bool(intel.get("is_layout_indicator"))

    is_direct_first_sale = False
    reason = ""
    if depth == 0:
        is_direct_first_sale = True
        reason = (
            f"Target deed directly cites {pr_count} parent/layout PR deeds "
            "(direct first sale from layout formation); all parent PR deeds must be verified."
        )
    elif depth == 1:
        larger_parent = (
            target_extent_sqft > 0
            and curr_sqft > 0
            and curr_sqft >= (target_extent_sqft * 2.0)
        )
        promoter_or_formation = curr_cat in _LAYOUT_FORMATION_NATURES
        layout_parent_no_small_plot = is_layout_rem and (
            curr_sqft <= 0 or target_extent_sqft <= 0 or curr_sqft > (target_extent_sqft * 1.5)
        )
        if larger_parent or promoter_or_formation or layout_parent_no_small_plot:
            is_direct_first_sale = True
            reason = (
                f"Target deed is the direct first plot sale from layout-formation deed "
                f"{_entry_doc_id(curr_entry)} citing {pr_count} parent PR deeds; "
                "all parent PR deeds must be verified and their extents combined."
            )

    if is_direct_first_sale:
        return {
            "is_fanout": True,
            "is_direct_layout_first_sale": True,
            "mode": "DIRECT_LAYOUT_FIRST_SALE",
            "cited_pr_count": pr_count,
            "parent_extent_sqft": curr_sqft,
            "target_extent_sqft": target_extent_sqft,
            "reason": reason,
        }

    return {
        "is_fanout": True,
        "is_direct_layout_first_sale": False,
        "mode": "SUBSEQUENT_SALE_LAYOUT_FANOUT",
        "cited_pr_count": pr_count,
        "parent_extent_sqft": curr_sqft,
        "target_extent_sqft": target_extent_sqft,
        "reason": (
            f"Prior deed {_entry_doc_id(curr_entry)} (depth {depth}) cites {pr_count} layout/parent PR deeds, "
            "and target deed is a subsequent plot resale; PRs present in EC are read and missing ones are skipped."
        ),
    }


def compute_layout_parent_extents(
    *,
    source_deed_id: str,
    cited_pr_ids: Sequence[str],
    entries_by_id: Dict[str, Dict[str, Any]],
    source_by_id: Dict[str, str],
    target_extent_sqft: float,
    target_extent_raw: str,
    is_direct_layout_first_sale: bool,
) -> Dict[str, Any]:
    """Compute per-deed and combined parent land extent across layout-formation PR deeds."""
    parent_rows: List[Dict[str, Any]] = []
    combined_sqft = 0.0
    with_extent = 0

    for pid in cited_pr_ids:
        ent = entries_by_id.get(pid)
        if ent:
            sqft, raw = _entry_extent_sqft_and_raw(ent)
            yr = _entry_year(ent)
            nature = _entry_nature_text(ent)
            src = source_by_id.get(pid, "ON_RECORD")
        else:
            sqft, raw = 0.0, ""
            _, y_str = _parse_doc_id(pid)
            yr = int(y_str) if y_str.isdigit() else None
            nature = ""
            src = source_by_id.get(pid, "NOT_ON_RECORD")

        if sqft > 0:
            combined_sqft += sqft
            with_extent += 1

        parent_rows.append({
            "document_id": pid,
            "registration_year": yr,
            "nature": nature or "Not stated",
            "extent_raw": raw or "Not stated",
            "extent_sqft": round(sqft, 2),
            "extent_cents": round(sqft / SQFT_PER_CENT, 4) if sqft > 0 else 0.0,
            "extent_acres": round(sqft / SQFT_PER_ACRE, 4) if sqft > 0 else 0.0,
            "source": src,
        })

    combined_sqft = round(combined_sqft, 2)
    within_parent: Optional[bool] = None
    if combined_sqft > 0 and target_extent_sqft > 0:
        within_parent = target_extent_sqft <= (combined_sqft * 1.05)

    return {
        "applicable": bool(is_direct_layout_first_sale and len(cited_pr_ids) >= 2),
        "is_direct_layout_first_sale": bool(is_direct_layout_first_sale),
        "source_deed_id": source_deed_id,
        "target_extent_sqft": round(float(target_extent_sqft or 0.0), 2),
        "target_extent_raw": target_extent_raw or "",
        "parent_deeds": parent_rows,
        "parent_deeds_total": len(parent_rows),
        "parent_deeds_with_extent": with_extent,
        "combined_parent_extent_sqft": combined_sqft,
        "combined_parent_extent_cents": round(combined_sqft / SQFT_PER_CENT, 4) if combined_sqft > 0 else 0.0,
        "combined_parent_extent_acres": round(combined_sqft / SQFT_PER_ACRE, 4) if combined_sqft > 0 else 0.0,
        "target_within_combined_parent": within_parent,
    }


def _build_ec_lookup(ledger: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Index EC ledger transactions by normalized `doc_no/year`."""
    lookup: Dict[str, Dict[str, Any]] = {}
    for tx in (ledger or {}).get("transactions") or []:
        if not isinstance(tx, dict):
            continue
        d_id = _entry_doc_id(tx)
        if not d_id:
            continue
        if d_id not in lookup:
            lookup[d_id] = tx
        else:
            # Prefer the copy that has fuller schedule remarks or structured PR citations.
            old_rem = len(RemarksIntelligence.collect_full_remarks_text(lookup[d_id])[0])
            new_rem = len(RemarksIntelligence.collect_full_remarks_text(tx)[0])
            if new_rem > old_rem:
                lookup[d_id] = tx
    return lookup


def _synthetic_portal_data_from_entry(entry: Dict[str, Any], sro_name: str, sro_id: str) -> Dict[str, Any]:
    """Minimal portal_data block compatible with ECMatrixPlanner & TitleScrutinyEngine."""
    reg = (entry or {}).get("registration_particulars") or {}
    d_no = str(reg.get("document_number") or "").strip()
    yr = str(reg.get("registration_year") or "").strip()
    return {
        "success": True,
        "source": "EC_LEDGER_RESOLVED",
        "sro_name": sro_name,
        "sro_id": sro_id,
        "doc_no": d_no,
        "year": yr,
        "total_records_found": 1,
        "records": [
            {
                "doc_no": d_no,
                "year": yr,
                "sro_name": sro_name,
                "sro_id": sro_id,
                "nature": reg.get("nature_of_deed") or "",
                "schedules": list(entry.get("schedules") or []),
            }
        ],
    }


def _persist_deed_extraction(deeds_dir: str, folder_name: str, pdf_res: Dict[str, Any]) -> str:
    folder = os.path.join(deeds_dir, folder_name)
    os.makedirs(folder, exist_ok=True)
    out_json = os.path.join(folder, "02_pdf_detailed_extraction.json")
    with open(out_json, "w", encoding="utf-8") as fp:
        json.dump(pdf_res, fp, indent=2, ensure_ascii=False)
    return folder


class ECFirstPRResolver:
    """Runs Root Deed -> Pass-1 EC -> EC-First PR Walk + Pruning -> Lazy Fetch + Delta EC."""

    @classmethod
    def seed_root_only_lineage(
        cls,
        *,
        root_doc_no: str,
        root_year: str,
        root_sro_id: str,
        root_sro_name: str,
        district_id: str,
        run_folder: str,
        prefetched_root_portal: Dict[str, Any],
        prefetched_root_pdf_res: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Write an initial root-only master_lineage_graph.json so Engine B Pass 1 can run immediately."""
        root_key = _norm_doc_id(root_doc_no, root_year)
        deeds_dir = os.path.join(run_folder, "deeds")
        os.makedirs(deeds_dir, exist_ok=True)

        root_folder_name = f"01_Root_Doc_{root_doc_no}_{root_year}"
        root_folder = os.path.join(deeds_dir, root_folder_name)
        os.makedirs(root_folder, exist_ok=True)

        src_pdf = str(prefetched_root_portal.get("official_pdf_saved") or "")
        canonical_pdf = os.path.join(root_folder, f"Deed_{root_doc_no}_{root_year}.pdf")
        if src_pdf and os.path.isfile(src_pdf) and os.path.abspath(src_pdf) != os.path.abspath(canonical_pdf):
            shutil.copy2(src_pdf, canonical_pdf)

        pdf_res = dict(prefetched_root_pdf_res or {})
        entries = list(pdf_res.get("entries") or [])
        root_entry = entries[0] if entries else {}
        root_pr_list, root_remarks_intel = collect_entry_pr_citations(root_entry, own_doc_id=root_key)
        if root_entry:
            root_entry.setdefault("pr_lineage", {})
            root_entry["pr_lineage"]["pr_documents"] = root_pr_list
            root_entry["remarks_intelligence"] = root_remarks_intel

        with open(os.path.join(root_folder, "02_pdf_detailed_extraction.json"), "w", encoding="utf-8") as fp:
            json.dump(pdf_res, fp, indent=2, ensure_ascii=False)

        portal_copy = dict(prefetched_root_portal or {})
        if os.path.isfile(canonical_pdf):
            portal_copy["official_pdf_saved"] = canonical_pdf

        master_deeds = {
            root_key: {
                "doc_id": root_key,
                "depth": 0,
                "sro_id": root_sro_id,
                "sro_name": root_sro_name,
                "verification_status": "ROOT_TARGET",
                "resolution_source": "ROOT_PREFETCHED",
                "concordance_score": 100.0,
                "concordance_reasons": ["Root target deed (EC-first Pass 1)"],
                "portal_data": portal_copy,
                "pdf_data": pdf_res,
                "remarks_intelligence": root_remarks_intel,
                "deed_folder": root_folder,
                "tried_sros": [
                    {
                        "sro_name": root_sro_name,
                        "sro_id": root_sro_id,
                        "source": RecursivePREngine.SRC_ROOT,
                        "result": "REUSED_PREFETCHED",
                    }
                ],
            }
        }

        lineage = {
            "resolution_mode": "EC_FIRST_LAZY_PR",
            "root_target": {
                "doc_no": root_doc_no,
                "year": root_year,
                "sro_id": root_sro_id,
                "sro_name": root_sro_name,
                "district_id": district_id,
            },
            "total_deeds_discovered": 1,
            "portal_daily_limit": False,
            "master_deeds": master_deeds,
            "lineage_edges": [],
            "missing_pr_deeds": [],
            "pruned_pr_deeds": [],
            "layout_parent_extents": None,
            "remarks_intelligence_by_doc": {root_key: root_remarks_intel},
            "portal_hit_savings": {
                "resolved_from_ec_count": 0,
                "fetched_via_portal_count": 0,
                "pruned_count": 0,
                "delta_ec_passes": 0,
            },
        }
        lineage_path = os.path.join(run_folder, "master_lineage_graph.json")
        with open(lineage_path, "w", encoding="utf-8") as fp:
            json.dump(lineage, fp, indent=2, ensure_ascii=False)
        return lineage

    @classmethod
    def _fetch_single_missing_pr(
        cls,
        *,
        pr_doc_no: str,
        pr_year: str,
        child_sro_id: str,
        child_sro_name: str,
        district_id: str,
        child_node: Dict[str, Any],
        deeds_dir: str,
        deed_counter: int,
        log: Callable[[str], None],
        doc_fetcher: Optional[Callable[..., Dict[str, Any]]] = None,
    ) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]], Optional[Dict[str, Any]], List[Dict[str, Any]], bool]:
        """Fetch one missing PR deed via TNREGINET getDocument using Engine A's SRO cascade."""
        pr_key = _norm_doc_id(pr_doc_no, pr_year)
        mother_sro = None
        try:
            _, district_sros, _ = RecursivePREngine.find_district_sros(child_sro_id, child_sro_name, district_id)
            if district_sros:
                mother_sro = RecursivePREngine._find_mother_sro(district_sros, child_sro_name) if hasattr(RecursivePREngine, "_find_mother_sro") else None
        except Exception:
            mother_sro = None

        candidate_sros = RecursivePREngine._build_parent_sro_candidates(
            child_sro_id, child_sro_name, child_node, mother_sro=mother_sro,
        )
        if not candidate_sros:
            candidate_sros = [{"sro_id": child_sro_id, "sro_name": child_sro_name, "source": RecursivePREngine.SRC_ROOT, "tier": "Child SRO"}]

        deed_folder = os.path.join(deeds_dir, f"{deed_counter:02d}_PR_Doc_{pr_doc_no}_{pr_year}")
        os.makedirs(deed_folder, exist_ok=True)
        tried_sros: List[Dict[str, Any]] = []

        fetcher = doc_fetcher or EngineACore.fetch_portal_document
        for sro_cand in candidate_sros:
            if EngineACore.DAILY_LIMIT_HIT:
                return None, None, None, tried_sros, True
            c_sid = sro_cand.get("sro_id") or child_sro_id
            c_sname = sro_cand.get("sro_name") or child_sro_name
            log(f"    [Lazy PR Fetch] Querying missing PR {pr_key} at '{c_sname}' ({c_sid})...")
            portal_res = fetcher(
                sro_id=c_sid,
                sro_name=c_sname,
                doc_no=pr_doc_no,
                year=pr_year,
                book_no="1",
                run_folder=deed_folder,
                log_callback=log,
            )
            if portal_res.get("daily_limit") or portal_res.get("error") == "PORTAL_DAILY_LIMIT":
                tried_sros.append({"sro_name": c_sname, "sro_id": c_sid, "result": "PORTAL_DAILY_LIMIT"})
                return None, None, None, tried_sros, True

            if portal_res.get("success") and (portal_res.get("total_records_found", 0) > 0 or portal_res.get("pdf_extraction")):
                pdf_res = portal_res.get("pdf_extraction")
                if not isinstance(pdf_res, dict) or not pdf_res.get("entries"):
                    pdf_path = str(portal_res.get("official_pdf_saved") or "")
                    if pdf_path and os.path.isfile(pdf_path):
                        pdf_res = PDFDeterministicExtractor.extract_from_pdf(
                            pdf_path, pr_doc_no, pr_year, c_sname
                        )
                if isinstance(pdf_res, dict) and pdf_res.get("entries"):
                    tried_sros.append({"sro_name": c_sname, "sro_id": c_sid, "result": "FOUND"})
                    with open(os.path.join(deed_folder, "02_pdf_detailed_extraction.json"), "w", encoding="utf-8") as fp:
                        json.dump(pdf_res, fp, indent=2, ensure_ascii=False)
                    return portal_res, pdf_res, sro_cand, tried_sros, False

            tried_sros.append({"sro_name": c_sname, "sro_id": c_sid, "result": portal_res.get("error") or "NO_RECORDS_FOUND"})

        return None, None, None, tried_sros, False

    @classmethod
    def run_ec_first_pipeline(
        cls,
        *,
        root_doc_no: str,
        root_year: str,
        root_sro_id: str,
        root_sro_name: str,
        district_id: str,
        run_folder: str,
        prefetched_root_portal: Dict[str, Any],
        prefetched_root_pdf_res: Dict[str, Any],
        ec_runner: Callable[..., Dict[str, Any]],
        doc_fetcher: Optional[Callable[..., Dict[str, Any]]] = None,
        log_callback: Optional[Callable[[str], None]] = None,
        reference_year: Optional[int] = None,
        min_transfers: int = DEFAULT_MIN_TITLE_TRANSFERS,
        window_years: int = DEFAULT_TRANSFER_WINDOW_YEARS,
        max_pr_age_years: int = DEFAULT_PR_MAX_AGE_YEARS,
        layout_fanout_threshold: int = DEFAULT_LAYOUT_FANOUT_THRESHOLD,
        max_delta_passes: int = DEFAULT_MAX_DELTA_EC_PASSES,
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """
        Execute the full EC-First + Lazy PR Backfill + Delta EC flow.

        Returns ``(lineage_result, final_ec_result)``.
        """
        from ec_engine_orchestrator import ECEngineOrchestrator
        from ec_matrix_planner import ECMatrixPlanner
        from ec_master_merger import ECMasterMerger
        from ec_final_output import write_final_output

        def log(msg: str) -> None:
            if log_callback:
                log_callback(msg)
            else:
                print(msg)

        ref_yr = int(reference_year or max(datetime.date.today().year, int(root_year) if str(root_year).isdigit() else 2026))
        root_key = _norm_doc_id(root_doc_no, root_year)
        deeds_dir = os.path.join(run_folder, "deeds")

        # ------------------------------------------------------------------
        # STEP 1: Seed root-only lineage (0 extra portal hits)
        # ------------------------------------------------------------------
        log("\n[EC-FIRST] Step 1: Seeding root-only lineage from Main Deed (skipping upfront PR crawl)...")
        lineage = cls.seed_root_only_lineage(
            root_doc_no=root_doc_no,
            root_year=root_year,
            root_sro_id=root_sro_id,
            root_sro_name=root_sro_name,
            district_id=district_id,
            run_folder=run_folder,
            prefetched_root_portal=prefetched_root_portal,
            prefetched_root_pdf_res=prefetched_root_pdf_res,
        )

        # ------------------------------------------------------------------
        # STEP 2: Pass-1 Engine B EC directly from Main Deed
        # ------------------------------------------------------------------
        progress_events.step(progress_events.STEP_PLAN, "Checking records for your property survey first")
        log("\n[EC-FIRST] Step 2: Running Pass-1 Engine B EC from Main Deed...")
        ec_result = ec_runner(engine_a_run_dir=run_folder, delta_filter=None)
        covered_geo = ECEngineOrchestrator.extract_covered_geography(ec_result.get("plan"))
        ec_lookup = _build_ec_lookup(ec_result.get("master_ledger") or {})
        log(f"[EC-FIRST] Pass-1 EC complete: {len(ec_lookup)} unique document(s) indexed in EC ledger.")

        # ------------------------------------------------------------------
        # STEP 3: Walk PR chain inside EC -> prune / lazy fetch -> Delta EC
        # ------------------------------------------------------------------
        progress_events.step(progress_events.STEP_CHAIN, "Linking prior deeds from the EC records")
        master_deeds: Dict[str, Any] = lineage["master_deeds"]
        lineage_edges: List[Dict[str, Any]] = lineage["lineage_edges"]
        missing_pr_deeds: List[Dict[str, Any]] = lineage["missing_pr_deeds"]
        pruned_pr_deeds: List[Dict[str, Any]] = lineage["pruned_pr_deeds"]
        remarks_by_doc: Dict[str, Any] = lineage["remarks_intelligence_by_doc"]
        savings = lineage["portal_hit_savings"]

        root_entry = (master_deeds[root_key].get("pdf_data") or {}).get("entries", [{}])[0]
        target_extent_sqft, target_extent_raw = _entry_extent_sqft_and_raw(root_entry)

        entries_by_id: Dict[str, Dict[str, Any]] = {root_key: root_entry}
        source_by_id: Dict[str, str] = {root_key: "ROOT_PREFETCHED"}
        visited_pr_keys: Set[str] = {root_key}
        deed_counter = 1
        delta_pass_no = 1
        layout_first_sale_spec: Optional[Dict[str, Any]] = None
        lineage_changed_since_last_ec = False

        # Queue item: (parent_node_key, parent_entry, depth_of_parent, chain_entries_to_parent)
        expand_queue: List[Tuple[str, Dict[str, Any], int, List[Dict[str, Any]]]] = [
            (root_key, root_entry, 0, [root_entry])
        ]

        while expand_queue:
            next_wave_fetched_ids: List[str] = []

            # Process all currently queued parents; if any missing PR is fetched from portal,
            # check for new geography and run Delta EC before expanding the next wave.
            current_batch = list(expand_queue)
            expand_queue.clear()

            for curr_key, curr_entry, curr_depth, chain_entries in current_batch:
                curr_node = master_deeds.get(curr_key) or {}
                curr_sro_id = str(curr_node.get("sro_id") or root_sro_id)
                curr_sro_name = str(curr_node.get("sro_name") or root_sro_name)

                cited_prs, curr_intel = collect_entry_pr_citations(curr_entry, own_doc_id=curr_key)
                remarks_by_doc[curr_key] = curr_intel
                if not cited_prs:
                    continue

                layout_cls = classify_layout_multi_pr(
                    curr_entry=curr_entry,
                    depth=curr_depth,
                    cited_pr_list=cited_prs,
                    target_extent_sqft=target_extent_sqft,
                    curr_remarks_intel=curr_intel,
                    fanout_threshold=layout_fanout_threshold,
                )
                is_direct_first_sale = bool(layout_cls.get("is_direct_layout_first_sale"))
                if is_direct_first_sale and layout_first_sale_spec is None:
                    layout_first_sale_spec = {
                        "source_deed_id": curr_key,
                        "cited_pr_ids": [p["formatted"] for p in cited_prs],
                    }
                    log(f"  [*] [LAYOUT FIRST SALE] {layout_cls['reason']}")
                elif layout_cls.get("mode") == "SUBSEQUENT_SALE_LAYOUT_FANOUT":
                    log(f"  [*] [LAYOUT FAN-OUT] {layout_cls['reason']}")

                for pr_item in cited_prs:
                    pr_doc_no = pr_item["doc_no"]
                    pr_year = pr_item["year"]
                    pr_key = pr_item["formatted"]
                    pr_year_int = int(pr_year) if pr_year.isdigit() else ref_yr

                    if pr_key in visited_pr_keys:
                        lineage_edges.append({
                            "from_child": curr_key,
                            "to_parent": pr_key,
                            "relationship": "PARENT_REFERENCE_SHARED",
                            "concordance_score": 100.0,
                            "reasons": ["Shared prior deed already linked in chain"],
                        })
                        continue

                    if pr_year_int < RecursivePREngine.EARLIEST_YEAR_HORIZON:
                        visited_pr_keys.add(pr_key)
                        lineage_edges.append({
                            "from_child": curr_key,
                            "to_parent": pr_key,
                            "relationship": SKIP_PRE_1975_HORIZON,
                            "concordance_score": 100.0,
                            "reasons": [f"Registered in {pr_year} before {RecursivePREngine.EARLIEST_YEAR_HORIZON} archive"],
                        })
                        continue

                    # ----------------------------------------------------------
                    # CASE 1: PR deed ALREADY EXISTS in the downloaded EC ledger
                    #         -> 0 extra TNREGINET portal hits!
                    # ----------------------------------------------------------
                    if pr_key in ec_lookup:
                        visited_pr_keys.add(pr_key)
                        deed_counter += 1
                        ec_tx = dict(ec_lookup[pr_key])
                        ec_pr_list, ec_intel = collect_entry_pr_citations(ec_tx, own_doc_id=pr_key)
                        ec_tx.setdefault("pr_lineage", {})
                        ec_tx["pr_lineage"]["pr_documents"] = ec_pr_list
                        ec_tx["remarks_intelligence"] = ec_intel
                        remarks_by_doc[pr_key] = ec_intel

                        ec_sro = str(
                            ((ec_tx.get("registration_particulars") or {}).get("sro_name"))
                            or curr_sro_name
                        )
                        synth_pdf_res = {
                            "success": True,
                            "source": "EC_LEDGER_RESOLVED",
                            "document_metadata": {
                                "sro_name": ec_sro,
                                "document_number": pr_doc_no,
                                "registration_year": pr_year,
                            },
                            "entries": [ec_tx],
                        }
                        folder_path = _persist_deed_extraction(
                            deeds_dir, f"{deed_counter:02d}_PR_EC_Doc_{pr_doc_no}_{pr_year}", synth_pdf_res
                        )
                        master_deeds[pr_key] = {
                            "doc_id": pr_key,
                            "depth": curr_depth + 1,
                            "sro_id": curr_sro_id,
                            "sro_name": ec_sro,
                            "verification_status": "RESOLVED_FROM_EC",
                            "resolution_source": "EC_LEDGER",
                            "concordance_score": 100.0,
                            "concordance_reasons": ["Found directly inside downloaded EC ledger (0 portal hits)"],
                            "portal_data": _synthetic_portal_data_from_entry(ec_tx, ec_sro, curr_sro_id),
                            "pdf_data": synth_pdf_res,
                            "remarks_intelligence": ec_intel,
                            "deed_folder": folder_path,
                            "tried_sros": [],
                        }
                        entries_by_id[pr_key] = ec_tx
                        source_by_id[pr_key] = "EC_LEDGER"
                        savings["resolved_from_ec_count"] += 1
                        lineage_changed_since_last_ec = True
                        lineage_edges.append({
                            "from_child": curr_key,
                            "to_parent": pr_key,
                            "relationship": "PARENT_REFERENCE_FROM_EC",
                            "concordance_score": 100.0,
                            "reasons": ["Linked directly from EC ledger without extra getDocument portal call"],
                        })
                        log(f"  [✓] [EC-HIT] PR {pr_key} found directly in EC ledger (0 portal calls).")
                        progress_events.note(f"Linked prior deed {pr_key} directly from EC records")
                        expand_queue.append((pr_key, ec_tx, curr_depth + 1, chain_entries + [ec_tx]))
                        continue

                    # ----------------------------------------------------------
                    # CASE 2: PR deed NOT in EC ledger -> ALWAYS fetch the deed.
                    # "Not in this EC" is never treated as safe to skip.
                    # Delta EC eligibility is decided only AFTER a successful fetch.
                    # ----------------------------------------------------------
                    visited_pr_keys.add(pr_key)
                    deed_counter += 1
                    is_immediate_pr = curr_depth == 0
                    progress_events.note(f"Prior deed {pr_key} was not in the EC; fetching it separately")
                    portal_res, pdf_res, resolved_sro, tried_sros, daily_limit = cls._fetch_single_missing_pr(
                        pr_doc_no=pr_doc_no,
                        pr_year=pr_year,
                        child_sro_id=curr_sro_id,
                        child_sro_name=curr_sro_name,
                        district_id=district_id,
                        child_node=curr_node,
                        deeds_dir=deeds_dir,
                        deed_counter=deed_counter,
                        log=log,
                        doc_fetcher=doc_fetcher,
                    )
                    if daily_limit:
                        lineage["portal_daily_limit"] = True
                        missing_pr_deeds.append({
                            "doc_id": pr_key,
                            "cited_by": curr_key,
                            "reason": "PORTAL_DAILY_LIMIT",
                            "report_gap": (
                                f"Could not verify linked prior Document No. {pr_key} — portal daily limit reached; "
                                "manual check required."
                            ),
                            "tried_sros": tried_sros,
                        })
                        log(f"  [!] PORTAL_DAILY_LIMIT while fetching missing PR {pr_key}; stopping further fetches.")
                        break

                    if not pdf_res or not pdf_res.get("entries"):
                        source_by_id[pr_key] = "NOT_ON_RECORD"
                        missing_pr_deeds.append({
                            "doc_id": pr_key,
                            "cited_by": curr_key,
                            "reason": "NOT_FOUND_ON_PORTAL",
                            "report_gap": (
                                f"Could not verify linked prior Document No. {pr_key} — "
                                "manual check required at the Sub-Registrar's Office."
                            ),
                            "tried_sros": tried_sros,
                        })
                        log(f"  [-] Missing PR {pr_key} could not be fetched from portal (named gap recorded).")
                        continue

                    pr_entry = pdf_res["entries"][0]
                    pr_pr_list, pr_intel = collect_entry_pr_citations(pr_entry, own_doc_id=pr_key)
                    pr_entry.setdefault("pr_lineage", {})
                    pr_entry["pr_lineage"]["pr_documents"] = pr_pr_list
                    pr_entry["remarks_intelligence"] = pr_intel
                    remarks_by_doc[pr_key] = pr_intel

                    res_sid = str((resolved_sro or {}).get("sro_id") or curr_sro_id)
                    res_sname = str((resolved_sro or {}).get("sro_name") or curr_sro_name)
                    pr_folder = os.path.join(deeds_dir, f"{deed_counter:02d}_PR_Doc_{pr_doc_no}_{pr_year}")
                    with open(os.path.join(pr_folder, "02_pdf_detailed_extraction.json"), "w", encoding="utf-8") as fp:
                        json.dump(pdf_res, fp, indent=2, ensure_ascii=False)

                    run_delta, delta_info = should_run_delta_ec_for_fetched_pr(
                        pr_year_int,
                        chain_entries,
                        is_immediate_pr=is_immediate_pr,
                        reference_year=ref_yr,
                        min_transfers=min_transfers,
                        window_years=window_years,
                        max_pr_age_years=max_pr_age_years,
                    )
                    master_deeds[pr_key] = {
                        "doc_id": pr_key,
                        "depth": curr_depth + 1,
                        "sro_id": res_sid,
                        "sro_name": res_sname,
                        "verification_status": "FETCHED_LAZY_FALLBACK",
                        "resolution_source": "PORTAL_DOCWISE_FALLBACK",
                        "concordance_score": 100.0,
                        "concordance_reasons": ["Missing from Pass-1 EC; fetched separately via getDocument"],
                        "portal_data": portal_res,
                        "pdf_data": pdf_res,
                        "remarks_intelligence": pr_intel,
                        "deed_folder": pr_folder,
                        "tried_sros": tried_sros,
                        "delta_ec_eligible": bool(run_delta),
                        "delta_ec_decision": delta_info.get("delta_decision"),
                        "is_immediate_pr": bool(is_immediate_pr),
                    }
                    entries_by_id[pr_key] = pr_entry
                    source_by_id[pr_key] = "PORTAL_DOCWISE_FALLBACK"
                    savings["fetched_via_portal_count"] += 1
                    if run_delta:
                        next_wave_fetched_ids.append(pr_key)
                    else:
                        savings["pruned_count"] += 1
                        pruned_pr_deeds.append({
                            "doc_id": pr_key,
                            "cited_by": curr_key,
                            "depth": curr_depth + 1,
                            "pr_year": pr_year_int,
                            "reason_code": KEEP_PR_DEED_WITHOUT_DELTA_EC,
                            "legacy_reason_code": SKIP_30YR_TRANSFER_CUTOFF,
                            "pr_age_years": delta_info.get("pr_age_years"),
                            "conveyance_transfers_within_30y": delta_info.get("conveyance_transfers_within_30y"),
                            "transfer_doc_ids_within_30y": delta_info.get("transfer_doc_ids_within_30y"),
                            "fetched": True,
                            "reason": (
                                f"Fetched prior deed {pr_key} and kept it in the chain, but did not re-run EC "
                                f"for its older geography ({delta_info.get('pr_age_years')} years old; "
                                f"{delta_info.get('conveyance_transfers_within_30y')} title transfers already "
                                f"verified within the last {window_years} years)."
                            ),
                        })
                        log(
                            f"  [+] [LAZY-FETCH / NO-DELTA] Fetched {pr_key} at '{res_sname}' and kept the deed; "
                            f"skipped Delta EC for older geography (age {delta_info.get('pr_age_years')}y, "
                            f"{delta_info.get('conveyance_transfers_within_30y')} transfers within {window_years}y)."
                        )
                    lineage_changed_since_last_ec = True
                    lineage_edges.append({
                        "from_child": curr_key,
                        "to_parent": pr_key,
                        "relationship": "PARENT_REFERENCE_LAZY_FETCHED",
                        "concordance_score": 100.0,
                        "reasons": ["Not present in Pass-1 EC; fetched separately via getDocument"],
                    })
                    if run_delta:
                        log(f"  [+] [LAZY-FETCH] Fetched missing PR {pr_key} at '{res_sname}' (full remarks consumed; Delta EC eligible).")
                    expand_queue.append((pr_key, pr_entry, curr_depth + 1, chain_entries + [pr_entry]))

                if lineage.get("portal_daily_limit"):
                    break

            # --------------------------------------------------------------
            # STEP 4: Check if newly fetched PRs revealed NEW geography -> Delta EC
            # --------------------------------------------------------------
            if next_wave_fetched_ids and not lineage.get("portal_daily_limit"):
                lineage["total_deeds_discovered"] = len(master_deeds)
                with open(os.path.join(run_folder, "master_lineage_graph.json"), "w", encoding="utf-8") as fp:
                    json.dump(lineage, fp, indent=2, ensure_ascii=False)

                updated_plan = ECMatrixPlanner.plan_from_engine_a_run(run_folder)
                delta_pass_no += 1
                delta_filter = {
                    "pass_no": delta_pass_no,
                    "covered_surveys": set(covered_geo["covered_surveys"]),
                    "covered_villages": set(covered_geo["covered_villages"]),
                    "covered_tslr": set(covered_geo["covered_tslr"]),
                }
                d_unions, d_jobs, has_new_geo = ECEngineOrchestrator._filter_plan_for_delta(updated_plan, delta_filter)
                if has_new_geo and (delta_pass_no - 1) <= max_delta_passes:
                    log(
                        f"\n[EC-FIRST] Step 4 (Delta EC Pass {delta_pass_no}): Missing PR(s) {next_wave_fetched_ids} "
                        f"revealed new geography ({len(d_unions)} union query(ies), {len(d_jobs)} TSLR job(s)). Running targeted Delta EC..."
                    )
                    progress_events.note("Found an earlier survey or village on a prior deed; checking its EC records")
                    ec_result = ec_runner(engine_a_run_dir=run_folder, delta_filter=delta_filter)
                    savings["delta_ec_passes"] += 1
                    new_geo = ECEngineOrchestrator.extract_covered_geography(ec_result.get("plan"))
                    covered_geo["covered_surveys"] |= new_geo["covered_surveys"]
                    covered_geo["covered_villages"] |= new_geo["covered_villages"]
                    covered_geo["covered_tslr"] |= new_geo["covered_tslr"]
                    ec_lookup = _build_ec_lookup(ec_result.get("master_ledger") or {})
                    lineage_changed_since_last_ec = False
                    log(f"[EC-FIRST] Delta EC Pass {delta_pass_no} merged: {len(ec_lookup)} total unique EC document(s).")
                else:
                    log(
                        f"[EC-FIRST] Missing PR(s) {next_wave_fetched_ids} introduced no new geography beyond Pass-1 EC; "
                        "no Delta EC needed."
                    )

            if lineage.get("portal_daily_limit"):
                break

        # ------------------------------------------------------------------
        # STEP 5: Finalize layout parent extents & persist lineage graph
        # ------------------------------------------------------------------
        if layout_first_sale_spec:
            lineage["layout_parent_extents"] = compute_layout_parent_extents(
                source_deed_id=layout_first_sale_spec["source_deed_id"],
                cited_pr_ids=layout_first_sale_spec["cited_pr_ids"],
                entries_by_id=entries_by_id,
                source_by_id=source_by_id,
                target_extent_sqft=target_extent_sqft,
                target_extent_raw=target_extent_raw,
                is_direct_layout_first_sale=True,
            )
            lpe = lineage["layout_parent_extents"]
            log(
                f"[EC-FIRST] Direct layout first sale: verified {lpe['parent_deeds_with_extent']}/{lpe['parent_deeds_total']} "
                f"parent PR extents -> combined {lpe['combined_parent_extent_sqft']:,.2f} sq.ft "
                f"({lpe['combined_parent_extent_acres']:.4f} acres / {lpe['combined_parent_extent_cents']:.2f} cents)."
            )

        lineage["total_deeds_discovered"] = len(master_deeds)
        lineage_path = os.path.join(run_folder, "master_lineage_graph.json")
        with open(lineage_path, "w", encoding="utf-8") as fp:
            json.dump(lineage, fp, indent=2, ensure_ascii=False)

        # If EC-resolved or lazy-fetched PR deeds updated master_lineage_graph.json without a
        # subsequent Delta EC pass, refresh the offline Master Ledger + FINAL_OUTPUT so Engine C
        # sees every confirmed lineage link with zero extra portal calls.
        if lineage_changed_since_last_ec:
            try:
                cur_audit_status = ec_result.get("audit_status") or "VERIFIED_EXHAUSTIVE"
                cur_blockers = ec_result.get("audit_blockers") or []
                refreshed = ECMasterMerger.compile_from_run_directory(
                    run_dir=run_folder,
                    audit_status=cur_audit_status,
                    audit_blockers=cur_blockers,
                    log_callback=log,
                )
                if refreshed.get("_saved_json") and os.path.isfile(refreshed["_saved_json"]):
                    shutil.copy2(
                        refreshed["_saved_json"],
                        os.path.join(run_folder, "04_unified_master_property_ledger_1975_2026.json"),
                    )
                if refreshed.get("_saved_html") and os.path.isfile(refreshed["_saved_html"]):
                    shutil.copy2(
                        refreshed["_saved_html"],
                        os.path.join(run_folder, "05_unified_title_dossier.html"),
                    )
                ec_result["master_ledger"] = refreshed
                write_final_output(run_folder, ledger=refreshed, log_callback=log)
            except Exception as exc:
                log(f"[!] Notice refreshing offline ledger after EC-first PR link: {exc}")

        log(
            f"[EC-FIRST SUMMARY] Resolved from EC (0 hits): {savings['resolved_from_ec_count']} | "
            f"Fetched via getDocument: {savings['fetched_via_portal_count']} | "
            f"Pruned by rule: {savings['pruned_count']} | "
            f"Delta EC passes: {savings['delta_ec_passes']}"
        )
        return lineage, ec_result
