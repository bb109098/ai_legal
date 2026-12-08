"""
ec_engine_orchestrator.py - Master Controller for End-to-End Property EC Engine
==============================================================================
Orchestrates the entire Encumbrance Certificate discovery workflow from 1975 to Present:

Workflow:
1. Intake: Consumes the PR lineage deeds output by Engine A (or triggers Engine A).
2. Matrix Planning (ec_matrix_planner): Builds the multi-tier search jobs across
   SROs, villages, primary surveys, parent surveys, and urban TSLR.
3. Adaptive Date Halving (ec_date_splitter): Bypasses 200-page overflows seamlessly.
4. Deduplication & Reconciliation (ec_master_merger): Compiles all downloaded EC PDFs
   into the unified 1975-2026 Master Property Ledger and visual HTML dossier.
"""

import os
import sys
import re
import time
import json
import glob
import shutil
import requests
from datetime import datetime
from typing import Dict, List, Any, Optional, Tuple

from ec_matrix_planner import ECMatrixPlanner, SearchTrack
from ec_date_splitter import ECDateSplitter
from ec_master_merger import ECMasterMerger
from ec_final_output import write_final_output
from ec_portal_client import ECPortalClient, PortalDailyLimitError
from ec_constants import (
    overflow_threshold,
    normalize_fetch_mode,
    normalize_ec_route,
    FETCH_MODE_DIRECT,
    FETCH_MODE_AUTO,
    FETCH_MODE_BROWSER,
    EC_ROUTE_REST,
    EC_ROUTE_WEBSITE,
    ward_block_ec_search_enabled,
)
from ec_rest_runner import run_rest_union_queries, rest_stage_allowed, STATUS_OK, STATUS_PARTIAL, STATUS_FALLBACK, STATUS_FAILED
from ec_rest_device_id import load_or_create_device_uuid
from ec_rest_http import RestEcClient
from ec_run_layout import ensure_run_layout, existing_downloads_dir, rejected_prints_dir, debug_dir, user_log_path, debug_log_path, LEGACY_DEED_PDF_NAME
from ec_request_ledger import RequestLedger, default_ledger_path
from ec_user_log import RunLogger
from ec_count_first import (
    ECCountFirstRunner,
    PLAN_FILENAME as EC_QUERY_PLAN_FILENAME,
    OK_STATUSES as CF_OK_STATUSES,
    queries_for_resume,
    load_plan,
    save_plan,
    apply_uncovered_queries_to_saved_plan,
    default_max_searches,
    BUDGET_EXHAUSTED,
)
from engine_a_core import EngineACore
import progress_events as _progress_events
from pdf_deterministic_extractor import PDFDeterministicExtractor



DEED_COPY_NOT_AN_EC = "Deed_Document_Copy_NOT_an_EC.pdf"
DEED_COPY_NOT_AN_EC_ROOT = "03_Deed_Document_Copy_NOT_an_EC.pdf"
MASTER_EC_BASENAME = "Master_Property_EC_1975_2026.pdf"
MISNAMED_ROOT_MASTER = "03_Full_Raw_Encumbrance_Certificate_1975_2026.pdf"


def relabel_misnamed_master_ec(
    run_dir: str,
    ec_downloads_dir: str,
    has_survey_ecs: bool = False,
    log_callback=None,
) -> list:
    """Rename a 'Master EC' that was built only from Engine A deed-document copies.

    If authentic survey EC PDFs exist, leave a real Master_Property_EC in place (or let
    the caller overwrite it). Returns the list of paths that were renamed.
    """
    log = log_callback or (lambda m: None)
    renamed = []
    if has_survey_ecs:
        return renamed
    label = (
        "This file is a copy of an Engine A registered-document PDF "
        "(often saved as official_encumbrance_certificate.pdf). It is NOT a survey "
        "encumbrance certificate and must not be treated as Master_Property_EC_1975_2026.pdf. "
        "Renamed automatically because no authentic survey EC PDFs were present to merge."
    )
    candidates = [
        (os.path.join(ec_downloads_dir, MASTER_EC_BASENAME), os.path.join(ec_downloads_dir, DEED_COPY_NOT_AN_EC)),
        (os.path.join(run_dir, MISNAMED_ROOT_MASTER), os.path.join(run_dir, DEED_COPY_NOT_AN_EC_ROOT)),
        (os.path.join(run_dir, MASTER_EC_BASENAME), os.path.join(run_dir, DEED_COPY_NOT_AN_EC)),
    ]
    for src, dest in candidates:
        if not (src and os.path.isfile(src) and os.path.getsize(src) > 0):
            continue
        try:
            if os.path.abspath(src) != os.path.abspath(dest):
                if os.path.exists(dest):
                    os.replace(src, dest)
                else:
                    os.rename(src, dest)
                note = dest + ".txt"
                with open(note, "w", encoding="utf-8") as fp:
                    fp.write(label + "\n")
                log(f"  [i] Relabelled misnamed Master EC {os.path.basename(src)} -> {os.path.basename(dest)} (deed copy, not an EC).")
                renamed.append(dest)
        except Exception as e:
            log(f"  [!] Could not relabel {src}: {e}")
    return renamed




def phase1_session_should_rotate(res) -> bool:
    """Phase 1 (count-only) keeps one session across overflow splits.

    Rotate only when the captcha/session was actually rejected. Printing never
    happens in a count session, so an overflow search no longer poisons a later
    window: each download uses its own brand-new session (see download_fn).
    This supersedes the db6ee26 rotate-after-overflow policy.
    """
    if not res:
        return False
    return bool(res.get("session_rejected") or res.get("session_suspect") or res.get("unrendered"))


class ECEngineOrchestrator:
    """Master controller orchestrating complete 1975-Present property EC discovery."""

    WINDOW_TRANSIENT_RETRIES = 2
    WINDOW_TRANSIENT_BACKOFF_S = 20

    @staticmethod
    def dedupe_audit_blockers(blockers: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Collapse identical audit blockers (e.g. nine copies of a blank UNRESOLVED_SRO)."""
        out: List[Dict[str, Any]] = []
        seen = set()
        for b in blockers or []:
            if not isinstance(b, dict):
                out.append(b)
                continue
            key = json.dumps(b, sort_keys=True, default=str, ensure_ascii=False)
            if key in seen:
                continue
            seen.add(key)
            out.append(b)
        return out

    @staticmethod
    def sro_resolution_blocker(sro_name: str, score: float = 0.0, top_3: Optional[List[Any]] = None) -> Dict[str, Any]:
        """One clear blocker for a missing or unresolvable SRO. Blank names are not 'unresolved in the hierarchy'."""
        name = str(sro_name or "").strip()
        if not name:
            return {
                "type": "UNKNOWN_SEARCH_SRO",
                "deed_sro": "",
                "confidence_score": 0.0,
                "top_3_candidates": [],
                "reason": (
                    "Blank SRO was not submitted to the portal resolver. "
                    "Use the current/latest office confirmed by the PR deed fetch, or record that the SRO is unknown."
                ),
            }
        return {
            "type": "UNRESOLVED_SRO",
            "deed_sro": name,
            "confidence_score": score,
            "top_3_candidates": list(top_3 or []),
        }

    @classmethod
    def resolve_search_sro(cls, sro_name: str, log=None):
        """Resolve a job/query SRO. Never calls the hierarchy resolver with a blank name.

        Returns (sro_info, score, top_3, blocker_or_None).
        """
        name = str(sro_name or "").strip()
        if not name:
            if log:
                log("  [!] No SRO name on this query/job; not calling the SRO resolver with a blank string.")
            return None, 0.0, [], cls.sro_resolution_blocker("")
        result = ECPortalClient.resolve_sro_hierarchy(name, return_details=True)
        if isinstance(result, tuple) and len(result) == 3:
            info, score, top = result
        else:
            info, score, top = result, 0.0, []
        if not info:
            return None, score, top, cls.sro_resolution_blocker(name, score, top)
        return info, score, top, None


    @staticmethod
    def classify_window_result(res: Optional[Dict[str, Any]], reason: str = "") -> Dict[str, Any]:
        """
        Deterministic verdict for one portal search window.
        ok=True only for an authentic downloaded certificate or a verified zero-record response
        (countNoRecords explicitly 0 in the portal form and no PDF expected).
        """
        if reason:
            return {"ok": False, "outcome": "FAILED", "reason": reason}
        if not res:
            return {"ok": False, "outcome": "FAILED", "reason": "NO_RESPONSE"}
        if res.get("split_needed") or res.get("overflow"):
            return {"ok": False, "outcome": "FAILED", "reason": "OVERFLOW_NOT_SPLIT"}
        if not res.get("success"):
            return {"ok": False, "outcome": "FAILED", "reason": res.get("pdf_status") or res.get("error") or "SEARCH_FAILED"}
        if res.get("nil"):
            if res.get("count_field_present") and int(res.get("portal_record_count") or 0) == 0:
                return {"ok": True, "outcome": "NIL_VERIFIED", "reason": "countNoRecords=0"}
            return {"ok": False, "outcome": "FAILED", "reason": "NIL_UNVERIFIED"}
        if res.get("pdf_saved") and os.path.exists(res["pdf_saved"]):
            return {"ok": True, "outcome": "CERTIFIED", "reason": "OK"}
        return {"ok": False, "outcome": "FAILED", "reason": f"EC_PDF_{res.get('pdf_status') or 'NOT_OBTAINED'}"}

    @classmethod
    def extract_covered_geography(cls, plan: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """Snapshot of (sro, survey/subdiv), (sro, village), and (sro, ward/block/ts) already planned/searched."""
        covered_surveys: set = set()
        covered_villages: set = set()
        covered_tslr: set = set()
        if not isinstance(plan, dict):
            return {
                "covered_surveys": covered_surveys,
                "covered_villages": covered_villages,
                "covered_tslr": covered_tslr,
            }
        for uq in plan.get("union_queries") or []:
            sro_key = str(uq.get("sro_name") or "").strip().lower()
            for v in (uq.get("deed_villages") or uq.get("villages") or []):
                vs = str(v or "").strip().lower()
                if vs:
                    covered_villages.add((sro_key, vs))
            for sv in uq.get("surveys") or []:
                if isinstance(sv, (list, tuple)) and len(sv) >= 2:
                    s_no, sub_no = str(sv[0] or "").strip(), str(sv[1] or "").strip()
                else:
                    s_no, sub_no = str(sv or "").strip(), ""
                if s_no:
                    covered_surveys.add((sro_key, s_no, sub_no))
        for q in (plan.get("rest_ec") or {}).get("queries") or []:
            sro_key = str(q.get("sro_name") or q.get("sro") or "").strip().lower()
            for v in (q.get("deed_villages") or q.get("villages") or []):
                vs = str(v or "").strip().lower()
                if vs:
                    covered_villages.add((sro_key, vs))
            for sv in q.get("surveys") or []:
                if isinstance(sv, (list, tuple)) and len(sv) >= 2:
                    s_no, sub_no = str(sv[0] or "").strip(), str(sv[1] or "").strip()
                elif isinstance(sv, str) and "/" in sv:
                    s_no, sub_no = sv.split("/", 1)
                    s_no, sub_no = s_no.strip(), sub_no.strip()
                else:
                    s_no, sub_no = str(sv or "").strip(), ""
                if s_no:
                    covered_surveys.add((sro_key, s_no, sub_no))
        for job in plan.get("search_jobs") or []:
            if job.get("search_mode") == "WARD_BLOCK_WISE" or job.get("track") == "URBAN_TSLR":
                sro_key = str(job.get("sro_name") or "").strip().lower()
                w = str(job.get("ward_no") or "").strip().upper()
                b = str(job.get("block_no") or "").strip().upper()
                ts = str(job.get("survey_no") or "").strip().upper()
                if w and ts:
                    covered_tslr.add((sro_key, w, b, ts))
        return {
            "covered_surveys": covered_surveys,
            "covered_villages": covered_villages,
            "covered_tslr": covered_tslr,
        }

    @classmethod
    def _filter_plan_for_delta(
        cls,
        plan: Dict[str, Any],
        delta_filter: Dict[str, Any],
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], bool]:
        """Narrow a freshly planned matrix to ONLY newly discovered surveys, villages, or TSLR entries."""
        pass_no = int(delta_filter.get("pass_no") or 2)
        cov_surveys = set(delta_filter.get("covered_surveys") or set())
        cov_villages = set(delta_filter.get("covered_villages") or set())
        cov_tslr = set(delta_filter.get("covered_tslr") or set())

        delta_unions: List[Dict[str, Any]] = []
        for uq in plan.get("union_queries") or []:
            sro_key = str(uq.get("sro_name") or "").strip().lower()
            all_villages = [
                str(v).strip()
                for v in (uq.get("deed_villages") or uq.get("villages") or [])
                if str(v or "").strip()
            ]
            all_surveys = []
            for sv in uq.get("surveys") or []:
                if isinstance(sv, (list, tuple)) and len(sv) >= 2:
                    s_no, sub_no = str(sv[0] or "").strip(), str(sv[1] or "").strip()
                else:
                    s_no, sub_no = str(sv or "").strip(), ""
                if s_no:
                    all_surveys.append([s_no, sub_no])

            new_surveys = [
                sv for sv in all_surveys
                if (sro_key, sv[0], sv[1]) not in cov_surveys
            ]
            old_surveys = [
                sv for sv in all_surveys
                if (sro_key, sv[0], sv[1]) in cov_surveys
            ]
            new_villages = [
                v for v in all_villages
                if (sro_key, v.lower()) not in cov_villages
            ]

            base_qid = str(uq.get("query_id") or f"UNION_{sro_key.replace(' ', '_')}")
            if new_surveys and all_villages:
                q_new_s = dict(uq)
                q_new_s["query_id"] = f"DELTA_P{pass_no}_{base_qid}"
                q_new_s["deed_villages"] = list(all_villages)
                q_new_s["villages"] = list(all_villages)
                q_new_s["surveys"] = list(new_surveys)
                delta_unions.append(q_new_s)
            if new_villages and old_surveys:
                q_new_v = dict(uq)
                q_new_v["query_id"] = f"DELTA_P{pass_no}V_{base_qid}"
                q_new_v["deed_villages"] = list(new_villages)
                q_new_v["villages"] = list(new_villages)
                q_new_v["surveys"] = list(old_surveys)
                delta_unions.append(q_new_v)

        delta_jobs: List[Dict[str, Any]] = []
        if ward_block_ec_search_enabled():
            for job in plan.get("search_jobs") or []:
                is_wb = (job.get("search_mode") == "WARD_BLOCK_WISE" or job.get("track") == "URBAN_TSLR")
                if not is_wb:
                    continue
                sro_key = str(job.get("sro_name") or "").strip().lower()
                w = str(job.get("ward_no") or "").strip().upper()
                b = str(job.get("block_no") or "").strip().upper()
                ts = str(job.get("survey_no") or "").strip().upper()
                if w and ts and (sro_key, w, b, ts) not in cov_tslr:
                    j_copy = dict(job)
                    j_copy["job_id"] = f"DELTA_P{pass_no}_{job.get('job_id', 'TSLR')}"
                    delta_jobs.append(j_copy)

        has_new = bool(delta_unions or delta_jobs)
        return delta_unions, delta_jobs, has_new

    @classmethod
    def run_for_engine_a_output(
        cls,
        engine_a_run_dir: str,
        output_base_dir: Optional[str] = None,
        simulate_live_portal: bool = False,
        log_callback=None,
        ec_max_records: Optional[int] = None,
        ec_max_searches: Optional[int] = None,
        ec_session_reuse: Optional[bool] = None,
        ec_count_first: Optional[bool] = None,
        fetch_mode: Optional[str] = None,
        ec_route: Optional[str] = None,
        rest_client=None,
        rest_village_ids: Optional[Dict[str, str]] = None,
        delta_filter: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Runs the full EC Engine workflow using an Engine A PR lineage directory as input.

        Count-first mode (default; disable with ec_count_first=False or AI_LEGAL_EC_COUNT_FIRST=0):
        the planner's `union_queries` (ONE combined query per SRO with every deed survey + village)
        are counted first and date-halved only while count > ec_max_records (default 190,
        AI_LEGAL_EC_MAX_RECORDS). Final windows are saved to <run>/ec_query_plan.json and reused on
        rerun. Survey-wise jobs of an SRO covered by a union query are not searched again.

        EC route (default REST; override with ec_route= or AI_LEGAL_EC_ROUTE=website):
        captcha-free official-app REST is tried first (combined multi-bean, date-split under
        180, no MailEC). The website+captcha path runs only when REST is unreachable or keeps
        erroring. Official REST PDFs are saved untouched; a ``_fullwidth.pdf`` copy is written
        when the server drew columns past the page box. Live REST is not started under pytest
        or simulate_live_portal unless a rest_client is injected.
        """
        def log(msg: str):
            if log_callback:
                log_callback(msg)
            else:
                print(msg)

        log("========================================================================")
        log("TNREGINET 1975–2026 COMPREHENSIVE PROPERTY EC ENGINE")
        log("========================================================================")
        log(f"[*] Analyzing Engine A PR lineage run: {engine_a_run_dir}")

        if not os.path.exists(engine_a_run_dir):
            raise FileNotFoundError(f"Run directory not found: {engine_a_run_dir}")

        # Set up output directory: traces and downloads live under _debug/
        layout = ensure_run_layout(engine_a_run_dir)
        if not output_base_dir:
            output_base_dir = layout["trace"]
        os.makedirs(output_base_dir, exist_ok=True)
        ec_downloads_dir = layout["downloads"]
        # Resume of a pre-layout run still reads any leftover PDFs in the legacy folder.
        legacy_dl = os.path.join(engine_a_run_dir, "ec_engine_full_trace", "downloaded_ec_pdfs")
        if os.path.isdir(legacy_dl) and not os.listdir(ec_downloads_dir):
            ec_downloads_dir = legacy_dl
        os.makedirs(ec_downloads_dir, exist_ok=True)
        rejected_dir = layout["rejected_prints"]
        try:
            mode = normalize_fetch_mode(fetch_mode)
        except ValueError as e_mode:
            log(f"      [!] {e_mode}; falling back to auto.")
            mode = FETCH_MODE_AUTO
        repo_output = os.path.abspath(os.path.join(engine_a_run_dir, os.pardir))
        ledger = RequestLedger(default_ledger_path(repo_output))
        ECPortalClient._active_ledger = ledger
        snap0 = ledger.snapshot()
        log(f"  + Request ledger {snap0['day']}: used {snap0['total']}/{snap0['budget']} "
            f"(session={snap0['session']} village={snap0['getVillageDetails']} search={snap0['search']} print={snap0['print']})")
        run_logger = RunLogger(user_log_path(engine_a_run_dir), debug_log_path(engine_a_run_dir), also=log_callback)
        def log(msg: str):
            run_logger.debug(msg if isinstance(msg, str) else str(msg))
        def user_log(msg: str):
            run_logger.user(msg)

        # STAGE 1: PLAN SEARCH MATRIX
        log("\n[STAGE 1] Building Search Envelope & Multi-SRO Matrix...")
        plan = ECMatrixPlanner.plan_from_engine_a_run(engine_a_run_dir)
        env = plan["harvested_envelope"]
        
        log(f"  + Historical SROs detected: {[s['sro_name'] for s in env.get('sros_by_era', [])]}")
        log(f"  + Villages: {env.get('villages')}")
        log(f"  + Primary Plot Surveys: {env.get('primary_surveys')}")
        log(f"  + Parent Surveys (Pre-subdivision): {env.get('parent_surveys')}")
        log(f"  + Layout Auxiliary Surveys: {env.get('layout_surveys')}")
        log(f"  + Urban TSLR (Ward/Block): {len(env.get('tslr_entries', []))} references")
        log(f"  + Earliest Subdivision Year: {env.get('earliest_subdivision_year')}")
        log(f"  ==> Generated {plan['total_search_jobs']} Exhaustive Search Jobs.")

        plan_file = os.path.join(output_base_dir, "01_ec_search_matrix_plan.json")
        legacy_plan_file = os.path.join(engine_a_run_dir, "ec_engine_full_trace", "01_ec_search_matrix_plan.json")
        prior_plan_data: Dict[str, Any] = {}
        prior_window_outcomes: List[Dict[str, Any]] = []
        prior_src = plan_file if os.path.isfile(plan_file) else (legacy_plan_file if os.path.isfile(legacy_plan_file) else "")
        if prior_src:
            try:
                with open(prior_src, "r", encoding="utf-8") as fp:
                    prior_plan_data = json.load(fp) or {}
                    prior_window_outcomes = list(prior_plan_data.get("window_outcomes") or [])
            except Exception as e_prior:
                log(f"  [!] Could not read previous window_outcomes: {e_prior}")

        full_union_queries_snapshot = list(plan.get("union_queries") or [])
        full_search_jobs_snapshot = list(plan.get("search_jobs") or [])
        if isinstance(delta_filter, dict):
            delta_unions, delta_jobs, has_delta = cls._filter_plan_for_delta(plan, delta_filter)
            log(f"  + [DELTA EC Pass {delta_filter.get('pass_no', 2)}] Narrowed to {len(delta_unions)} new union query(ies) and {len(delta_jobs)} new TSLR job(s).")
            plan["union_queries"] = delta_unions
            plan["search_jobs"] = delta_jobs
            if not has_delta:
                log("  + [DELTA EC] No new geography beyond previous EC pass; preserving existing EC plan.")
        with open(plan_file, "w", encoding="utf-8") as fp:
            json.dump(plan, fp, indent=2, ensure_ascii=False)
        log(f"  + Saved search plan to {plan_file}")

        # STAGE 2: EXECUTION OF SEARCH JOBS
        log("\n[STAGE 2] Executing Live Search Matrix & Adaptive Date Windows on TNREGINET...")
        collected_pdf_paths = []
        collected_survey_records = []
        audit_blockers = list(plan.get("audit_blockers") or [])

        # Collect existing official PDFs from Engine A as baseline
        existing_pdfs = glob.glob(os.path.join(engine_a_run_dir, "deeds", "**", "*.pdf"), recursive=True)
        for ep in existing_pdfs:
            collected_pdf_paths.append(ep)

        # Initialize live HTTP session for portal searches
        session = ECPortalClient.create_session()

        # Per-window outcome ledger: a run is exhaustive only if EVERY planned window ended
        # with an authentic certificate (CERTIFIED) or a verified zero-record response (NIL_VERIFIED).
        window_outcomes: List[Dict[str, Any]] = []

        def _record_window(job_id: str, w_start: str, w_end: str, res: Optional[Dict[str, Any]], reason: str = "") -> Dict[str, Any]:
            outcome = ECEngineOrchestrator.classify_window_result(res, reason)
            row = {
                "job_id": job_id,
                "date_start": w_start,
                "date_end": w_end,
                "outcome": outcome["outcome"],
                "reason": outcome["reason"],
                "portal_record_count": (res or {}).get("portal_record_count"),
                "html_records": len((res or {}).get("records") or []),
                "pdf_saved": (res or {}).get("pdf_saved"),
                "error": (res or {}).get("error"),
            }
            window_outcomes.append(row)
            if not outcome["ok"]:
                audit_blockers.append({
                    "type": "EC_WINDOW_NOT_CERTIFIED",
                    "job_id": job_id,
                    "date_start": w_start,
                    "date_end": w_end,
                    "reason": outcome["reason"],
                    "portal_record_count": row["portal_record_count"],
                })
                log(f"      [!] AUDIT BLOCKER: {job_id} {w_start}..{w_end} not certified ({outcome['reason']}).")
            return row

        search_budget = {
            "used": 0,
            "max": int(ec_max_searches) if ec_max_searches is not None else default_max_searches(),
        }

        def _init_ec_session(sess, *, is_wb: bool = False):
            if is_wb:
                try:
                    return ECPortalClient.init_ec_session(sess, log_callback=log, is_ward_block=True)
                except TypeError:
                    return ECPortalClient.init_ec_session(sess, log_callback=log)
            return ECPortalClient.init_ec_session(sess, log_callback=log)

        MAX_LEGACY_ACK_MISMATCH = 2
        legacy_ack_mismatch_counts: Dict[str, int] = {}

        def _legacy_sro_key(sro_info_or_name: Any) -> str:
            if isinstance(sro_info_or_name, dict):
                return str(sro_info_or_name.get("sro_name") or sro_info_or_name.get("sro_id") or "").strip().lower()
            return str(sro_info_or_name or "").strip().lower()

        def run_search_with_halving(
            cur_start: str,
            cur_end: str,
            sro_info: Dict[str, str],
            survey_items: List[Dict[str, str]],
            base_job_id: str,
            depth: int = 0,
            is_ward_block: bool = False,
            ward_no: str = "",
            block_no: str = "",
            initial_session: Any = None,
            initial_session_state: Optional[Dict[str, Any]] = None,
        ) -> List[Dict[str, Any]]:
            """Recursively queries TNREGINET, splitting the date interval when email prompt is triggered."""
            nonlocal session
            if EngineACore.DAILY_LIMIT_HIT:
                fail = ECPortalClient.daily_limit_result("skipped (limit reached earlier)")
                _record_window(base_job_id, cur_start, cur_end, fail)
                return [fail]
            sro_k = _legacy_sro_key(sro_info)
            if legacy_ack_mismatch_counts.get(sro_k, 0) >= MAX_LEGACY_ACK_MISMATCH:
                fail = {
                    "success": False,
                    "nil": False,
                    "pdf_status": "WEBSITE_PRINT_SCOPE_BLOCKED",
                    "error": f"stopped after {MAX_LEGACY_ACK_MISMATCH} ACK_COUNT_MISMATCH print failures for {sro_info.get('sro_name')}",
                }
                _record_window(base_job_id, cur_start, cur_end, fail, reason=fail["error"])
                return [fail]
            log(f"      [Step] Querying interval {cur_start} to {cur_end} (depth={depth})...")

            if search_budget["used"] >= search_budget["max"]:
                fail = {"success": False, "nil": False, "pdf_status": BUDGET_EXHAUSTED,
                        "error": f"search budget {search_budget['max']} exhausted; not searched"}
                _record_window(base_job_id, cur_start, cur_end, fail, reason=BUDGET_EXHAUSTED)
                return [fail]
            
            clean_sro = sro_info['sro_name'].replace(' ', '_')
            out_pdf_name = f"EC_{base_job_id}_{clean_sro}_{cur_start}_to_{cur_end}.pdf"
            out_pdf_path = os.path.join(ec_downloads_dir, out_pdf_name)
            
            # Reuse an untouched village-match session for the first search (0 prior searches),
            # otherwise open a fresh HTTP session per window to avoid server-side report buffer contamination.
            if depth == 0 and initial_session is not None and initial_session_state is not None:
                session = initial_session
                session_state = initial_session_state
            else:
                session = ECPortalClient.create_session()
                session_state = None
                for s_att in range(1, 4):
                    try:
                        session_state = _init_ec_session(session, is_wb=is_ward_block)
                        break
                    except Exception as e_init:
                        log(f"      [!] Session init attempt {s_att}/3 notice: {e_init}")
                        if isinstance(e_init, PortalDailyLimitError):
                            EngineACore.mark_daily_limit()
                            fail = ECPortalClient.daily_limit_result("EC search page")
                            _record_window(base_job_id, cur_start, cur_end, fail)
                            return [fail]
                        if s_att < 3:
                            time.sleep(2 * s_att)
                            session = ECPortalClient.create_session()
                        else:
                            fail = {"success": False, "pdf_status": "SESSION_INIT_FAILED", "error": str(e_init)}
                            _record_window(base_job_id, cur_start, cur_end, fail)
                            return [fail]

            res = None
            for s_att in range(1, 4):
                try:
                    res = ECPortalClient.execute_ec_search(
                        session=session,
                        auth_token=session_state["auth_token"],
                        csrf_token=session_state["csrf_token"],
                        captcha_code=session_state["captcha_code"],
                        sro_info=sro_info,
                        survey_items=survey_items,
                        start_date=cur_start,
                        end_date=cur_end,
                        output_pdf_path=out_pdf_path,
                        base_form_fields=session_state.get("base_form_fields"),
                        is_ward_block=is_ward_block,
                        ward_no=ward_no,
                        block_no=block_no,
                        log_callback=log
                    )
                    break
                except (ConnectionResetError, requests.exceptions.RequestException, Exception) as e_exec:
                    log(f"      [!] Search execution network error (attempt {s_att}/3): {e_exec}")
                    if s_att < 3:
                        time.sleep(2 * s_att)
                        try:
                            session = ECPortalClient.create_session()
                            session_state = _init_ec_session(session, is_wb=is_ward_block)
                        except Exception as e_reinit:
                            log(f"      [!] Session re-init notice: {e_reinit}")
                    else:
                        res = {"success": False, "pdf_status": "SEARCH_FAILED", "error": str(e_exec)}
            if res is not None:
                search_budget["used"] += int(res.get("_searches_used") or 1)

            # Transient portal error ("Please try after sometime"): retry the SAME window with a fresh
            # session and longer backoff. Never date-split on it; the error page's record count is stale.
            t_att = 0
            while res and res.get("transient") and t_att < cls.WINDOW_TRANSIENT_RETRIES:
                t_att += 1
                wait_s = cls.WINDOW_TRANSIENT_BACKOFF_S * t_att
                log(f"      [↻] Transient portal error for {cur_start} to {cur_end}; window retry {t_att}/{cls.WINDOW_TRANSIENT_RETRIES} after {wait_s}s (no date split).")
                time.sleep(wait_s)
                try:
                    session = ECPortalClient.create_session()
                    session_state = ECPortalClient.init_ec_session(session, log_callback=log)
                    res = ECPortalClient.execute_ec_search(
                        session=session,
                        auth_token=session_state["auth_token"],
                        csrf_token=session_state["csrf_token"],
                        captcha_code=session_state["captcha_code"],
                        sro_info=sro_info,
                        survey_items=survey_items,
                        start_date=cur_start,
                        end_date=cur_end,
                        output_pdf_path=out_pdf_path,
                        base_form_fields=session_state.get("base_form_fields"),
                        is_ward_block=is_ward_block,
                        ward_no=ward_no,
                        block_no=block_no,
                        log_callback=log
                    )
                except Exception as e_tr:
                    log(f"      [!] Transient-retry notice: {e_tr}")
                    res = {"success": False, "transient": True, "pdf_status": "PORTAL_TRANSIENT_ERROR", "error": str(e_tr)}
                if res is not None:
                    search_budget["used"] += int(res.get("_searches_used") or 1)

            results = []
            if res and res.get("daily_limit"):
                EngineACore.mark_daily_limit()
                res["_window_outcome"] = _record_window(base_job_id, cur_start, cur_end, res)
                return [res]
            if res.get("split_needed") or res.get("overflow"):
                log(f"      [!] Portal email submission prompt active: records exceed synchronous threshold.")
                log(f"      [⇄] Applying Adaptive Binary Halving on {cur_start} to {cur_end}...")
                
                try:
                    left_half, right_half = ECDateSplitter.split_interval(cur_start, cur_end)
                    # Recurse left
                    res_left = run_search_with_halving(left_half[0], left_half[1], sro_info, survey_items, base_job_id, depth + 1, is_ward_block, ward_no, block_no)
                    results.extend(res_left)
                    # Recurse right
                    res_right = run_search_with_halving(right_half[0], right_half[1], sro_info, survey_items, base_job_id, depth + 1, is_ward_block, ward_no, block_no)
                    results.extend(res_right)
                except Exception as e_split:
                    log(f"      [!] Cannot split further ({cur_start} to {cur_end}): {e_split}")
                    _record_window(base_job_id, cur_start, cur_end, res, reason=f"OVERFLOW_UNSPLITTABLE: {e_split}")
                    results.append(res)
            else:
                if res.get("pdf_saved"):
                    collected_pdf_paths.append(res["pdf_saved"])
                if res.get("records"):
                    collected_survey_records.extend(res["records"])
                if str(res.get("pdf_status") or "") == "ACK_COUNT_MISMATCH":
                    sro_k = _legacy_sro_key(sro_info)
                    legacy_ack_mismatch_counts[sro_k] = legacy_ack_mismatch_counts.get(sro_k, 0) + 1
                    if legacy_ack_mismatch_counts[sro_k] == MAX_LEGACY_ACK_MISMATCH:
                        log(
                            f"      [!] Website print ignored the date window {MAX_LEGACY_ACK_MISMATCH} times for "
                            f"{sro_info.get('sro_name')} (ACK_COUNT_MISMATCH); stopping remaining website print windows to save captchas."
                        )
                        audit_blockers.append({
                            "type": "WEBSITE_PRINT_SCOPE_BLOCKED",
                            "sro_name": sro_info.get("sro_name"),
                            "reason": f"Portal print returned ACK_COUNT_MISMATCH {MAX_LEGACY_ACK_MISMATCH} consecutive times",
                        })
                res["_window_outcome"] = _record_window(base_job_id, cur_start, cur_end, res)
                results.append(res)
                
            return results

        executed_master_sros = set()
        # sro -> list of {"surveys": set((s, sub)), "start", "end", "ok"} for MASTER_SRO_BATCH runs
        master_coverage: Dict[str, List[Dict[str, Any]]] = {}

        def _master_covers(job: Dict[str, Any]) -> bool:
            key = (str(job.get("survey_no", "")), str(job.get("subdivision_no", "") or ""))
            try:
                j_start = ECDateSplitter.parse_date(job["date_start"])
                j_end = ECDateSplitter.parse_date(job["date_end"])
            except Exception:
                return False
            for cov in master_coverage.get(job["sro_name"], []):
                if not cov["ok"] or key not in cov["surveys"]:
                    continue
                try:
                    if ECDateSplitter.parse_date(cov["start"]) <= j_start and ECDateSplitter.parse_date(cov["end"]) >= j_end:
                        return True
                except Exception:
                    continue
            return False

        def _job_skipped(job: Dict[str, Any], reason: str):
            audit_blockers.append({"type": "EC_JOB_NOT_EXECUTED", "job_id": job.get("job_id"), "reason": reason})
            window_outcomes.append({"job_id": job.get("job_id"), "date_start": job.get("date_start"),
                                    "date_end": job.get("date_end"), "outcome": "NOT_EXECUTED", "reason": reason})

        # ---------------------------------------------------------------------------------
        # STAGE 2a: COUNT-FIRST COMBINED QUERIES (one search per SRO with all surveys + villages)
        # ---------------------------------------------------------------------------------
        def _flag(env_name: str, explicit: Optional[bool], default: bool) -> bool:
            if explicit is not None:
                return bool(explicit)
            v = os.environ.get(env_name, "")
            return default if v == "" else v.strip().lower() not in ("0", "false", "no", "off")

        count_first = _flag("AI_LEGAL_EC_COUNT_FIRST", ec_count_first, True)
        session_reuse = _flag("AI_LEGAL_EC_SESSION_REUSE", ec_session_reuse, True)
        union_sros: set = set()
        coverage_warnings: List[Dict[str, Any]] = []
        session_stats = {"captcha_sessions": 0, "reuse_ok": 0, "reuse_rejected": 0, "searches": 0,
                         "search_step_transient_retries": 0, "session_reuse_enabled": session_reuse,
                         "phase1_counts": 0, "phase2_downloads": 0, "phase2_sessions": 0}
        cf_summary: Dict[str, Any] = {"enabled": bool(count_first and plan.get("union_queries")), "queries": []}
        rest_summary: Dict[str, Any] = {"enabled": False, "status": "skipped", "reason": ""}
        route = normalize_ec_route(ec_route)
        log(f"[*] EC route: {route} (website+captcha is fallback only when REST is unreachable or keeps erroring)")

        run_website_union = bool(count_first and plan.get("union_queries"))
        if route == EC_ROUTE_REST and plan.get("union_queries") and rest_stage_allowed(
            simulate_live_portal=simulate_live_portal, rest_client=rest_client
        ):
            log("\n[STAGE 2a-REST] Combined official-app surveyWise (full Engine A chain; MailEC is never used)...")
            active_client = rest_client
            if active_client is None:
                # Live client: UUID stays in a gitignored local file and is not logged.
                active_client = RestEcClient(device_uuid=load_or_create_device_uuid())
            count_source = None
            _site_counter = None
            if rest_client is None and os.environ.get("AI_LEGAL_EC_COUNT_SOURCE", "website").strip().lower() != "rest":
                from engines.engine_b.ec_website_counter import WebsiteCountSource
                _site_counter = WebsiteCountSource(
                    ledger=ledger,
                    resolve_sro=lambda name: ECEngineOrchestrator.resolve_search_sro(name, log=log),
                    log=log,
                )
                count_source = _site_counter.for_union
            rest_summary = run_rest_union_queries(
                plan.get("union_queries") or [],
                downloads_dir=layout["downloads"],
                client=active_client,
                village_ids=rest_village_ids or {},
                harvested_envelope=plan.get("harvested_envelope") or {},
                log=log,
                ledger=ledger,
                count_source=count_source,
            )
            # Keep the Pass-1 captcha session available for a later Delta EC HTML count
            # (new village/survey from a fetched PR). Village/survey still follow that later union.
            if _site_counter is not None:
                try:
                    _site_counter.release_session_for_reuse()
                except Exception:
                    pass
            rest_summary["enabled"] = True
            plan["rest_ec"] = {k: v for k, v in rest_summary.items() if k != "enabled"}
            for path in rest_summary.get("pdf_paths") or []:
                if path and path not in collected_pdf_paths:
                    collected_pdf_paths.append(path)
            for name in rest_summary.get("covered_sros") or []:
                union_sros.add(name)
            status = rest_summary.get("status")
            if status in (STATUS_OK, STATUS_PARTIAL) and rest_summary.get("pdf_paths"):
                run_website_union = False
                log(f"      [=] REST complete ({status}): {len(rest_summary.get('pdf_paths') or [])} official PDF(s)")
            elif status == STATUS_FALLBACK:
                run_website_union = bool(count_first and plan.get("union_queries"))
                log(f"      [!] REST fallback to website+captcha ({rest_summary.get('reason')})")
            else:
                # 1015, hard overflow, window mismatch, unresolved villages: do not also burn the website path
                # AND do not silently fall through into Legacy Stage 2b (which would spam manual captchas).
                run_website_union = False
                attempted_sros = sorted({
                    str(uq.get("sro_name") or "").strip()
                    for uq in (plan.get("union_queries") or [])
                    if str(uq.get("sro_name") or "").strip()
                })
                for s_name in attempted_sros:
                    union_sros.add(s_name)
                reason_str = str(rest_summary.get("reason") or status or "REST_FAILED")
                audit_blockers.append({
                    "type": "REST_EC_FAILED",
                    "reason": reason_str,
                    "sros": attempted_sros,
                    "status": status,
                })
                log(f"      [!] REST stopped without website fallback ({reason_str}); skipping legacy per-survey website jobs.")
        elif route == EC_ROUTE_WEBSITE:
            rest_summary = {"enabled": False, "status": "skipped", "reason": "website_route"}
        elif route == EC_ROUTE_REST:
            rest_summary = {"enabled": False, "status": "skipped", "reason": "simulate_or_test_without_client"}
            log("      [i] REST not started in simulate/test without an injected client; website path may run.")

        cf_summary["rest"] = rest_summary

        if run_website_union:
            log("\n[STAGE 2a] Count-first combined EC queries (all deed surveys + villages per SRO)...")
            cf_plan_path = os.path.join(engine_a_run_dir, EC_QUERY_PLAN_FILENAME)
            cf_state: Dict[str, Any] = {"session": None, "ss": None, "fresh_needed": True, "phase": "count"}

            session_trace_path = os.path.join(engine_a_run_dir, "ec_session_trace.jsonl")
            session_seq = {"n": 0, "seen_jsid": set()}

            def _trace_session(fp_before: Dict[str, Any], fp_after: Dict[str, Any]) -> None:
                """Cookie NAMES + one-way JSESSIONID hash only (never values): proves each window session
                started with an empty jar and got a JSESSIONID not seen earlier in this run."""
                session_seq["n"] += 1
                jh = fp_after.get("jsid_hash")
                fresh_id = bool(jh) and jh not in session_seq["seen_jsid"]
                if jh:
                    session_seq["seen_jsid"].add(jh)
                row = {"seq": session_seq["n"], "at": datetime.now().isoformat(timespec="seconds"),
                       "phase": cf_state.get("phase"), "cookies_before_init": fp_before.get("n_cookies"),
                       "cookie_names_after_init": fp_after.get("cookie_names"), "jsid_hash": jh,
                       "jsid_new_in_run": fresh_id}
                log(f"      [session-trace] #{row['seq']} phase={row['phase']} cookies_before={row['cookies_before_init']} "
                    f"after={row['cookie_names_after_init']} jsid#={jh} new_jsid={fresh_id}")
                try:
                    with open(session_trace_path, "a", encoding="utf-8") as fh:
                        fh.write(json.dumps(row) + "\n")
                except Exception:
                    pass

            def _new_cf_session() -> Optional[str]:
                """Returns None on success, else a failure reason.

                Captcha OCR retries here must not trip the search/print circuit breaker.
                """
                if hasattr(ledger, "breaker_blocks") and ledger.breaker_blocks():
                    br = ledger.get_breaker() or {}
                    log(f"      [!] PORTAL_UNHEALTHY: breaker open until {br.get('earliest_retry')} ({br.get('reason')})")
                    return "PORTAL_UNHEALTHY"
                # Always drop the previous cookie jar before opening a new one.
                prev = cf_state.get("session")
                if prev is not None:
                    try:
                        prev.close()
                    except Exception:
                        pass
                cf_state["session"] = None
                cf_state["ss"] = None
                cf_state["fresh_needed"] = True
                primed = ECPortalClient.take_primed_session()
                if primed and primed.get("session") is not None and primed.get("ss"):
                    cf_state["session"], cf_state["ss"] = primed["session"], primed["ss"]
                    session_stats["captcha_sessions"] += 1
                    try:
                        ledger.record("session")
                    except Exception:
                        pass
                    cf_state["fresh_needed"] = False
                    log("      [session] reusing the website session opened with the property confirmation.")
                    return None
                for att in range(1, 4):
                    try:
                        if not ledger.can_afford(1):
                            EngineACore.mark_daily_limit()
                            return "PORTAL_DAILY_LIMIT"
                        try:
                            from ec_timing import sleep_jitter
                            sleep_jitter()
                        except Exception:
                            pass
                        probe = ECPortalClient.create_session()
                        health = ECPortalClient.health_get(probe, log_callback=log)
                        if not health.get("ok"):
                            log(f"      [!] Portal health GET failed ({health}); retrying session init.")
                            if att < 3:
                                time.sleep(2 * att)
                            continue
                        cf_state["session"] = probe
                        _fp0 = ECPortalClient.session_fingerprint(probe)
                        cf_state["ss"] = ECPortalClient.init_ec_session(cf_state["session"], log_callback=log)
                        _trace_session(_fp0, ECPortalClient.session_fingerprint(probe))
                        session_stats["captcha_sessions"] += 1
                        try:
                            ledger.record("session")
                        except Exception:
                            pass
                        cf_state["fresh_needed"] = False
                        return None
                    except PortalDailyLimitError:
                        EngineACore.mark_daily_limit()
                        try:
                            snap = ledger.mark_daily_limit_logged()
                            if snap.get("first_seen"):
                                log(f"      [!] Maximum Limit of 100 request first seen; ledger hits={snap.get('total')}")
                        except Exception:
                            pass
                        return "PORTAL_DAILY_LIMIT"
                    except Exception as e_s:
                        # Captcha OCR / session-init failures do not trip the breaker.
                        if hasattr(ledger, "note_captcha_retry"):
                            try:
                                ledger.note_captcha_retry()
                            except Exception:
                                pass
                        log(f"      [!] Count-first session init {att}/3 notice: {e_s}")
                        if att < 3:
                            time.sleep(2 * att)
                cf_state["ss"] = None
                return "SESSION_INIT_FAILED"

            def _items_for_surveys(batch_villages, surveys_subset):
                return [{"village_id": v_id, "survey_no": str(a), "subdivision_no": str(b or "")}
                        for v_id, _vn in batch_villages for a, b in surveys_subset]

            def _make_count_fn(sro_info_q: Dict[str, str], items_all: List[Dict[str, str]], batch_villages=None):
                def _exec(start, end, out_pdf_path="", print_attempts=0, count_only=True, expected_count=None,
                          surveys=None, **_kw):
                    items = _items_for_surveys(batch_villages, surveys) if (surveys and batch_villages) else items_all
                    ss = cf_state["ss"]
                    if not ledger.can_afford(1):
                        EngineACore.mark_daily_limit()
                        return ECPortalClient.daily_limit_result("request ledger budget")
                    def _hook(cat, n=1, _led=ledger):
                        try:
                            snap = _led.record(cat, n)
                            if snap["total"] >= snap["budget"]:
                                EngineACore.mark_daily_limit()
                        except Exception:
                            pass
                    try:
                        return ECPortalClient.execute_ec_search(
                            session=cf_state["session"], auth_token=ss["auth_token"], csrf_token=ss["csrf_token"],
                            captcha_code=ss["captcha_code"], sro_info=sro_info_q, survey_items=items,
                            start_date=start, end_date=end, output_pdf_path=out_pdf_path,
                            base_form_fields=ss.get("base_form_fields"), log_callback=log,
                            max_records=runner_threshold, count_only=count_only,
                            print_attempts=0 if count_only else (print_attempts or 1),
                            expected_count=expected_count,
                            rejected_pdf_dir=rejected_dir, request_hook=_hook)
                    except Exception as e_x:
                        return {"success": False, "pdf_status": "SEARCH_FAILED", "error": str(e_x), "transient": False}

                def count_fn(start, end, out_pdf_path="", print_attempts=0, count_only=True, **kw):
                    # Phase 1: reuse one session across overflow splits.
                    # Optimistic first contact may print in this same session when count <= 190.
                    if EngineACore.DAILY_LIMIT_HIT:
                        return ECPortalClient.daily_limit_result("skipped (limit reached earlier)")
                    if hasattr(ledger, "breaker_blocks") and ledger.breaker_blocks():
                        br = ledger.get_breaker() or {}
                        return {"success": False, "pdf_status": "PORTAL_UNHEALTHY",
                                "error": br.get("reason") or "circuit breaker open", "_searches_used": 0}
                    optimistic = bool(kw.get("optimistic")) and not count_only
                    reusable = (session_reuse and cf_state["ss"] and not cf_state["fresh_needed"]
                                and cf_state.get("phase") == "count" and not optimistic)
                    if not reusable:
                        _progress_events.set_captcha_context(
                            "The automatic route did not work for your records. To check how many records exist "
                            "for your survey numbers, please type the security code shown.",
                            f"Record count {start} to {end}")
                        why = _new_cf_session()
                        if why == "PORTAL_DAILY_LIMIT":
                            return ECPortalClient.daily_limit_result("EC search page")
                        if why:
                            return {"success": False, "pdf_status": why, "error": why, "_searches_used": 0}
                    cf_state["phase"] = "count"
                    sv_kw = kw.get("surveys")
                    res = _exec(start, end, out_pdf_path,
                                print_attempts=(1 if optimistic else 0),
                                count_only=not optimistic,
                                expected_count=kw.get("expected_count"), surveys=sv_kw)
                    used = 1
                    mode = "reused" if reusable else "new"
                    if reusable and phase1_session_should_rotate(res):
                        session_stats["reuse_rejected"] += 1
                        log("      [session] SESSION_REUSE_REJECTED: portal did not accept the reused captcha/session; "
                            "retrying this count once with a new session.")
                        why = _new_cf_session()
                        if not why:
                            cf_state["phase"] = "count"
                            res = _exec(start, end, out_pdf_path, print_attempts, count_only=True, surveys=sv_kw)
                            used += 1
                            mode = "reuse_rejected_then_new"
                    elif reusable:
                        session_stats["reuse_ok"] += 1
                    if res.get("transient") and res.get("portal_record_count") is None and not res.get("daily_limit"):
                        session_stats["search_step_transient_retries"] += 1
                        time.sleep(cls.WINDOW_TRANSIENT_BACKOFF_S)
                        if not _new_cf_session():
                            cf_state["phase"] = "count"
                            res = _exec(start, end, out_pdf_path, print_attempts, count_only=True, surveys=sv_kw)
                            used += 1
                    if res.get("daily_limit"):
                        EngineACore.mark_daily_limit()
                        try:
                            snap = ledger.mark_daily_limit_logged()
                            if snap.get("first_seen"):
                                log(f"      [!] Maximum Limit of 100 request first seen; ledger hits={snap.get('total')}")
                        except Exception:
                            pass
                    # Stay on this count session even after overflow, so child counts reuse it.
                    # A successful first-contact print consumes the session (do not reuse for Phase 2).
                    if optimistic and res.get("success") and res.get("pdf_saved"):
                        cf_state["fresh_needed"] = True
                        cf_state["phase"] = "download"
                    else:
                        cf_state["fresh_needed"] = bool(res.get("session_rejected"))
                        cf_state["phase"] = "count"
                    session_stats["searches"] += used
                    session_stats["phase1_counts"] = session_stats.get("phase1_counts", 0) + used
                    res["_searches_used"] = used
                    res["_session_mode"] = mode
                    return res
                return count_fn

            def _make_download_fn(sro_info_q: Dict[str, str], items_all: List[Dict[str, str]], batch_villages=None):
                def download_fn(start, end, out_pdf_path, print_attempts=1, count_only=False,
                                expected_count=None, attempt=1, surveys=None, **kw):
                    items = _items_for_surveys(batch_villages, surveys) if (surveys and batch_villages) else items_all
                    # Phase 2: brand-new session, exactly one search, then print. Never a second search.
                    if EngineACore.DAILY_LIMIT_HIT:
                        return ECPortalClient.daily_limit_result("skipped (limit reached earlier)")
                    _progress_events.set_captcha_context(
                        f"We could not fetch the records for the period {start} to {end} automatically. "
                        "Please type the security code shown.",
                        f"Record period {start} to {end}")
                    why = _new_cf_session()
                    if why == "PORTAL_DAILY_LIMIT":
                        return ECPortalClient.daily_limit_result("EC search page")
                    if why:
                        return {"success": False, "pdf_status": why, "error": why, "_searches_used": 0}
                    cf_state["phase"] = "download"
                    cf_state["fresh_needed"] = True  # this session must never be reused
                    ss = cf_state["ss"]
                    if not ledger.can_afford(1):
                        EngineACore.mark_daily_limit()
                        return ECPortalClient.daily_limit_result("request ledger budget")
                    def _hook(cat, n=1, _led=ledger):
                        try:
                            snap = _led.record(cat, n)
                            if snap["total"] >= snap["budget"]:
                                EngineACore.mark_daily_limit()
                        except Exception:
                            pass
                    try:
                        res = ECPortalClient.execute_ec_search(
                            session=cf_state["session"], auth_token=ss["auth_token"], csrf_token=ss["csrf_token"],
                            captcha_code=ss["captcha_code"], sro_info=sro_info_q, survey_items=items,
                            start_date=start, end_date=end, output_pdf_path=out_pdf_path,
                            base_form_fields=ss.get("base_form_fields"), log_callback=log,
                            max_records=runner_threshold, count_only=False, print_attempts=1,
                            expected_count=expected_count,
                            rejected_pdf_dir=rejected_dir, request_hook=_hook,
                            require_fresh_session=True)
                    except Exception as e_x:
                        res = {"success": False, "pdf_status": "SEARCH_FAILED", "error": str(e_x), "transient": False}
                    if res.get("daily_limit"):
                        EngineACore.mark_daily_limit()
                        try:
                            snap = ledger.mark_daily_limit_logged()
                            if snap.get("first_seen"):
                                log(f"      [!] Maximum Limit of 100 request first seen; ledger hits={snap.get('total')}")
                        except Exception:
                            pass
                    session_stats["searches"] += 1
                    session_stats["phase2_downloads"] = session_stats.get("phase2_downloads", 0) + 1
                    session_stats["phase2_sessions"] = session_stats.get("phase2_sessions", 0) + 1
                    res["_searches_used"] = 1
                    res["_session_mode"] = "new"
                    return res
                return download_fn

            runner_threshold = int(ec_max_records) if ec_max_records else None
            runner = ECCountFirstRunner(
                search_fn=lambda **kw: None,  # replaced per batch below
                threshold=runner_threshold, max_searches=ec_max_searches, plan_path=cf_plan_path,
                pdf_dir=ec_downloads_dir, log_callback=log, user_log=user_log,
                is_daily_limited=lambda: EngineACore.DAILY_LIMIT_HIT, on_daily_limit=EngineACore.mark_daily_limit,
                ledger=ledger)
            user_log(f"Count-first start  threshold={runner.threshold}  fetch_mode={mode}  budget_searches={runner.max_searches}  "
                     f"requests_left_today={ledger.remaining()}")
            runner_threshold = runner.threshold
            log(f"  + Threshold: {runner.threshold} records/window | min span {runner.min_span_days}d | "
                f"search budget {runner.max_searches} | session reuse {'ON' if session_reuse else 'OFF'} | plan: {cf_plan_path}")
            search_budget["max"] = runner.max_searches

            saved_cf = load_plan(cf_plan_path)
            added = apply_uncovered_queries_to_saved_plan(
                saved_cf, plan.get("union_queries") or [],
                max_villages_per_query=ECMatrixPlanner.MAX_VILLAGES_PER_QUERY)
            if added:
                save_plan(cf_plan_path, saved_cf)
                log(f"  + Added {len(added)} count-first quer(y/ies) for villages/surveys not in the saved plan "
                    f"(existing verified windows kept): {[r['query_id'] for r in added]}")
            union_to_run = queries_for_resume(
                plan.get("union_queries") or [], saved_cf,
                max_villages_per_query=ECMatrixPlanner.MAX_VILLAGES_PER_QUERY)
            if len(union_to_run) != len(plan.get("union_queries") or []):
                log(f"  + Count-first queries this run: {len(union_to_run)} "
                    f"(planner emitted {len(plan.get('union_queries') or [])}; extras are new villages/surveys/SROs)")

            for uq in union_to_run:
                sro_info_q, sro_score_q, sro_top_q, sro_blocker_q = ECEngineOrchestrator.resolve_search_sro(uq.get("sro_name"), log=log)
                if not sro_info_q:
                    audit_blockers.append(sro_blocker_q)
                    log(f"  [!] Count-first: unresolved SRO '{uq.get('sro_name')}' (score {sro_score_q:.2f}); falling back to per-job plan.")
                    continue
                if EngineACore.DAILY_LIMIT_HIT:
                    _job_skipped({"job_id": uq["query_id"], "date_start": uq["date_start"], "date_end": uq["date_end"]}, "PORTAL_DAILY_LIMIT")
                    union_sros.add(uq["sro_name"])
                    continue
                if runner.searches_used >= runner.max_searches:
                    log(f"  [!] Search budget {runner.max_searches} exhausted; not starting {uq.get('query_id')} (no new session).")
                    rec = runner.run_query({"query_id": uq.get("query_id"), "sro_name": uq.get("sro_name"),
                                            "villages": uq.get("deed_villages") or uq.get("villages") or [],
                                            "surveys": uq.get("surveys") or [],
                                            "date_start": uq["date_start"], "date_end": uq["date_end"]})
                    union_sros.add(uq["sro_name"])
                    cf_summary["queries"].append({"query_id": rec.get("query_id"), "status": rec.get("status"),
                                                  "final_windows": len(rec.get("windows") or [])})
                    continue
                why = _new_cf_session()
                if why:
                    log(f"  [!] Count-first: session not available ({why}).")
                    if why == "PORTAL_DAILY_LIMIT":
                        _job_skipped({"job_id": uq["query_id"], "date_start": uq["date_start"], "date_end": uq["date_end"]}, why)
                        union_sros.add(uq["sro_name"])
                    continue
                try:
                    v_res = ECPortalClient.match_villages_with_dual_registry(
                        session=cf_state["session"], csrf_token=cf_state["ss"]["csrf_token"],
                        sro_id=sro_info_q["sro_id"], deed_villages=uq.get("deed_villages", []), log_callback=log)
                except Exception as e_v:
                    log(f"      [!] Village dual-registry resolution notice: {e_v}")
                    v_res = {"matched_villages": [], "unresolved_villages": []}
                if v_res.get("unresolved_villages"):
                    audit_blockers.extend(v_res["unresolved_villages"])
                matched = v_res.get("matched_villages") or []
                uq["matched_portal_villages"] = [v[1] for v in matched]
                if not matched:
                    log(f"  [!] Count-first: no portal village matched for {uq['deed_villages']}; falling back to per-job plan.")
                    continue
                union_sros.add(uq["sro_name"])
                surveys = [(str(a), str(b or "")) for a, b in uq.get("surveys", [])]
                v_batches = [matched[i:i + ECMatrixPlanner.MAX_VILLAGES_PER_QUERY]
                             for i in range(0, len(matched), ECMatrixPlanner.MAX_VILLAGES_PER_QUERY)]
                log(f"  --> {uq['query_id']}: SRO {sro_info_q['sro_name']} | {len(surveys)} survey(s) "
                    f"{[f'{a}/{b}' if b else a for a, b in surveys]} | {len(matched)} village(s) in {len(v_batches)} query batch(es)")
                for b_idx, batch in enumerate(v_batches, start=1):
                    items = [{"village_id": v_id, "survey_no": a, "subdivision_no": b} for v_id, _vn in batch for a, b in surveys]
                    runner.search_fn = _make_count_fn(sro_info_q, items, batch)
                    runner.download_fn = _make_download_fn(sro_info_q, items, batch)
                    cf_state["fresh_needed"] = False  # village-matching session is reused for Phase 1 counts only
                    cf_state["phase"] = "count"
                    qid = f"{uq['query_id']}_B{b_idx:02d}"
                    rec = runner.run_query({"query_id": qid, "sro_name": sro_info_q["sro_name"],
                                            "villages": [vn for _vi, vn in batch], "surveys": [list(p) for p in surveys],
                                            "date_start": uq["date_start"], "date_end": uq["date_end"]})
                    for w in rec["windows"]:
                        ok_w = w["status"] in CF_OK_STATUSES
                        row = {"job_id": qid, "date_start": w["date_start"], "date_end": w["date_end"],
                               "outcome": w["status"] if ok_w else "FAILED",
                               "reason": "OK" if ok_w else f"{w['status']}: {w.get('reason', '')}",
                               "portal_record_count": w.get("search_count"), "pdf_record_count": w.get("pdf_record_count"),
                               "pdf_saved": w.get("pdf_saved"), "resumed": bool(w.get("resumed")), "track": "COUNT_FIRST_UNION"}
                        window_outcomes.append(row)
                        if w.get("pdf_saved") and os.path.exists(w["pdf_saved"]):
                            collected_pdf_paths.append(w["pdf_saved"])
                        if not ok_w:
                            audit_blockers.append({"type": "EC_WINDOW_NOT_CERTIFIED", "job_id": qid, "date_start": w["date_start"],
                                                   "date_end": w["date_end"], "reason": w["status"],
                                                   "portal_record_count": w.get("search_count")})
                    for wn in rec["warnings"]:
                        coverage_warnings.append(dict(wn, job_id=qid))
                        if wn["type"] == "SPLIT_COUNT_SUM_MISMATCH":
                            audit_blockers.append({"type": "EC_SPLIT_COUNT_MISMATCH", "job_id": qid, "date_start": wn["date_start"],
                                                   "date_end": wn["date_end"], "reason": "SPLIT_COUNT_SUM_MISMATCH",
                                                   "portal_record_count": wn["parent_count"]})
                    cf_summary["queries"].append({"query_id": qid, "status": rec["status"], "final_windows": len(rec["windows"]),
                                                  "resumed_windows": rec["resumed_windows"], "warnings": len(rec["warnings"])})
                    log(f"      [=] {qid}: {rec['status']} | {rec['stats']['ok_windows']}/{len(rec['windows'])} window(s) verified "
                        f"| searches so far {runner.searches_used}")
            cf_summary["searches_used"] = runner.searches_used
            cf_summary["threshold"] = runner.threshold
            cf_summary["plan_file"] = cf_plan_path
            search_budget["used"] = runner.searches_used
            search_budget["max"] = runner.max_searches

        def _prior_verified_job(job: Dict[str, Any]) -> Optional[Dict[str, Any]]:
            for o in prior_window_outcomes:
                if (o.get("job_id") == job.get("job_id")
                        and o.get("date_start") == job.get("date_start")
                        and o.get("date_end") == job.get("date_end")
                        and o.get("outcome") in ("NIL_VERIFIED", "CERTIFIED")):
                    return o
            return None

        for job in plan["search_jobs"]:
            track = job.get("track", "")
            is_wb_job = (
                job.get("search_mode") == "WARD_BLOCK_WISE"
                or track in (SearchTrack.URBAN_TSLR, "URBAN_TSLR")
            )
            if is_wb_job and not ward_block_ec_search_enabled():
                _job_skipped(job, "WARD_BLOCK_EC_DISABLED")
                log(
                    f"      [⊘] Skipping {job.get('job_id')}: Ward/Block EC search is disabled "
                    f"(no captcha). Survey-wise coverage only. Set AI_LEGAL_ENABLE_WARD_BLOCK_EC=1 to re-enable."
                )
                continue
            if job.get("sro_name") in union_sros and track in ("MASTER_SRO_BATCH", SearchTrack.PRIMARY_SURVEY, SearchTrack.PARENT_SURVEY,
                                                              SearchTrack.LAYOUT_AUXILIARY):
                window_outcomes.append({"job_id": job["job_id"], "date_start": job.get("date_start"), "date_end": job.get("date_end"),
                                        "outcome": "COVERED_BY_UNION_QUERY",
                                        "reason": "surveys searched in the count-first combined query (its windows carry the verdict)"})
                continue
            prior_ok = _prior_verified_job(job)
            if prior_ok:
                window_outcomes.append({
                    "job_id": job["job_id"], "date_start": job.get("date_start"), "date_end": job.get("date_end"),
                    "outcome": prior_ok.get("outcome"), "reason": "resumed: already verified in a previous run",
                    "resumed": True,
                })
                log(f"      [↺] Skipping {job.get('job_id')} ({prior_ok.get('outcome')}); already verified — no new session.")
                continue
            if search_budget["used"] >= search_budget["max"]:
                _job_skipped(job, BUDGET_EXHAUSTED)
                log(f"      [!] Search budget {search_budget['max']} exhausted; not starting leftover job {job.get('job_id')} (no new session).")
                continue
            if EngineACore.DAILY_LIMIT_HIT:
                _job_skipped(job, "PORTAL_DAILY_LIMIT")
                continue
            if legacy_ack_mismatch_counts.get(_legacy_sro_key(job.get("sro_name")), 0) >= MAX_LEGACY_ACK_MISMATCH:
                _job_skipped(job, "WEBSITE_PRINT_SCOPE_BLOCKED")
                log(f"      [!] Skipping {job.get('job_id')}: website print scope blocked for {job.get('sro_name')} (no new captcha).")
                continue
            sro_info, sro_score, sro_top_3, sro_blocker = ECEngineOrchestrator.resolve_search_sro(job.get("sro_name"), log=log)
            if not sro_info:
                already = any(
                    isinstance(b, dict)
                    and b.get("type") == sro_blocker.get("type")
                    and b.get("deed_sro") == sro_blocker.get("deed_sro")
                    for b in audit_blockers
                )
                if already:
                    continue
                log("\n" + "=" * 76)
                log("CRITICAL AUDIT BLOCKER: " + sro_blocker["type"])
                log("=" * 76)
                log(f"  Deed SRO Query: '{job.get('sro_name') or ''}'")
                if sro_blocker.get("reason"):
                    log(f"  Reason: {sro_blocker['reason']}")
                log(f"  Confidence Score: {sro_score:.2f} (< 0.80)")
                log("  Top 3 Closest Candidate Suggestions in 575+ SRO Hierarchy:")
                for c_idx, c_name in enumerate(sro_top_3, 1):
                    log(f"    {c_idx}. '{c_name}'")
                log("  ACTION REQUIRED: Pausing search track to prevent false clean title opinion.")
                log("=" * 76 + "\n")
                audit_blockers.append(sro_blocker)
                continue

            if track == "MASTER_SRO_BATCH":
                if not job.get("surveys"):
                    log(f"      [!] No deed-reflected surveys identified for MASTER_SRO_BATCH. Skipping.")
                    _job_skipped(job, "NO_SURVEYS_FOR_MASTER_BATCH")
                    continue
                executed_master_sros.add(job["sro_name"])
                log(f"\n  --> Executing {job['job_id']}: MASTER SRO BATCH | SRO: {job['sro_name']} | Dates: {job['date_start']} to {job['date_end']}")
                
                # Harvested villages across all lineage deeds
                harvested_villages = job.get("deed_villages", [])
                log(f"      [+] All villages harvested from both the main deed AND the parent PR deed(s): {harvested_villages}")

                # Match deed villages using Tier 1 & Tier 3 Dual-Registry Resolver
                try:
                    session_state = ECPortalClient.init_ec_session(session, log_callback=log)
                    village_resolution = ECPortalClient.match_villages_with_dual_registry(
                        session=session,
                        csrf_token=session_state["csrf_token"],
                        sro_id=sro_info["sro_id"],
                        deed_villages=harvested_villages,
                        log_callback=log
                    )
                except Exception as e_v:
                    log(f"      [!] Village dual-registry resolution notice: {e_v}")
                    village_resolution = {"matched_villages": [], "unresolved_villages": []}

                if village_resolution.get("unresolved_villages"):
                    audit_blockers.extend(village_resolution["unresolved_villages"])

                matched_villages = village_resolution.get("matched_villages", [])
                matched_names = [v[1] for v in matched_villages]
                job["matched_portal_villages"] = matched_names
                log(f"      [+] All matching portal village variants ({len(matched_villages)} variants): {matched_names}")

                # Save updated plan reflecting matched portal villages
                try:
                    with open(plan_file, "w", encoding="utf-8") as fp:
                        json.dump(plan, fp, indent=2, ensure_ascii=False)
                except Exception:
                    pass

                if not matched_villages:
                    log(f"      [!] Zero valid portal villages matched for SRO '{sro_info['sro_name']}'. Track paused by Audit Shield.")
                    _job_skipped(job, "NO_PORTAL_VILLAGE_MATCHED")
                    continue

                # Batch into groups of up to 3 villages (strict portal constraint)
                v_batches = [matched_villages[i:i+3] for i in range(0, len(matched_villages), 3)]
                log(f"      [+] Grouped into {len(v_batches)} execution search batch(es) (maximum 3 villages per portal query constraint):")

                survey_tuples = job.get("surveys", [])
                batch_ok = True
                survey_display = [f"{s}/{sub}" if sub else str(s) for s, sub in survey_tuples]

                for b_idx, batch in enumerate(v_batches, start=1):
                    batch_names = [v[1] for v in batch]
                    log(f"\n    [Executing Batch {b_idx}/{len(v_batches)}] Villages: {batch_names} | Surveys: {survey_display}")
                    survey_items = []
                    for v_id, v_name in batch:
                        for s_no, sub_no in survey_tuples:
                            survey_items.append({
                                "village_id": v_id,
                                "survey_no": str(s_no),
                                "subdivision_no": str(sub_no or "")
                            })
                    
                    is_wb = (job.get("search_mode") == "WARD_BLOCK_WISE")
                    w_no = str(job.get("ward_no", "") or "")
                    b_no = str(job.get("block_no", "") or "")
                    n_before = len(window_outcomes)
                    run_search_with_halving(
                        cur_start=job["date_start"],
                        cur_end=job["date_end"],
                        sro_info=sro_info,
                        survey_items=survey_items,
                        base_job_id=f"{job['job_id']}_B{b_idx:02d}",
                        is_ward_block=is_wb,
                        ward_no=w_no,
                        block_no=b_no
                    )
                    new_rows = window_outcomes[n_before:]
                    if not new_rows or any(r.get("outcome") not in ("CERTIFIED", "NIL_VERIFIED") for r in new_rows):
                        batch_ok = False
                master_coverage.setdefault(job["sro_name"], []).append({
                    "surveys": {(str(s), str(sub or "")) for s, sub in survey_tuples},
                    "start": job["date_start"],
                    "end": job["date_end"],
                    "ok": batch_ok,
                })
            elif job["sro_name"] in executed_master_sros and track in [SearchTrack.PRIMARY_SURVEY, SearchTrack.PARENT_SURVEY, SearchTrack.LAYOUT_AUXILIARY, "PRIMARY_SURVEY", "PARENT_SURVEY", "LAYOUT_AUXILIARY"] and _master_covers(job):
                log(f"      [i] SRO '{job['sro_name']}' survey {job.get('survey_no')}/{job.get('subdivision_no')} {job['date_start']}..{job['date_end']} already certified by MASTER_SRO_BATCH. Skipping redundant job {job['job_id']}.")
                window_outcomes.append({"job_id": job["job_id"], "date_start": job["date_start"], "date_end": job["date_end"],
                                        "outcome": "COVERED_BY_MASTER_BATCH", "reason": "same SRO, survey and date range certified"})
                continue
            else:
                log(f"\n  --> Executing {job['job_id']}: {job['search_mode']} | SRO: {job['sro_name']} | Dates: {job['date_start']} to {job['date_end']} | Survey: {job.get('survey_no')}/{job.get('subdivision_no')}")
                # Target output PDF path
                clean_sro = sro_info['sro_name'].replace(' ', '_')
                out_pdf_name = f"EC_{job['job_id']}_{clean_sro}_{job['date_start']}_to_{job['date_end']}.pdf"
                out_pdf_path = os.path.join(ec_downloads_dir, out_pdf_name)

                # Match village using dual-registry resolver (reuse this fresh session for the search itself)
                v_cand = [job["village_name"]] if job.get("village_name") else []
                v_id, v_name = "", ""
                is_wb = (job.get("search_mode") == "WARD_BLOCK_WISE" or track == "URBAN_TSLR")
                w_no = str(job.get("ward_no", "") or "")
                b_no = str(job.get("block_no", "") or "")
                job_session = None
                job_session_state = None
                try:
                    import progress_events as _pe_job
                    if is_wb:
                        _pe_job.set_captcha_context(
                            "To check the urban Ward/Block encumbrance records on TNREGINET, please type the security code shown.",
                            f"Ward {w_no} / Block {b_no} / TS {job.get('survey_no', '')} ({job['date_start']} to {job['date_end']})",
                        )
                except Exception:
                    _pe_job = None
                if v_cand:
                    try:
                        job_session = ECPortalClient.create_session()
                        job_session_state = _init_ec_session(job_session, is_wb=is_wb)
                        v_res = ECPortalClient.match_villages_with_dual_registry(
                            session=job_session,
                            csrf_token=job_session_state["csrf_token"],
                            sro_id=sro_info["sro_id"],
                            deed_villages=v_cand,
                            log_callback=log
                        )
                        if v_res.get("unresolved_villages"):
                            audit_blockers.extend(v_res["unresolved_villages"])
                        if v_res.get("matched_villages"):
                            v_id, v_name = v_res["matched_villages"][0]
                    except Exception as e_v:
                        log(f"      [!] Village dual-registry match notice: {e_v}")
                        job_session = None
                        job_session_state = None

                if not v_id:
                    if _pe_job is not None:
                        _pe_job.clear_captcha_context()
                    log(f"      [!] Unresolved village for job {job['job_id']}. Skipping to avoid false clean title.")
                    _job_skipped(job, "UNRESOLVED_VILLAGE")
                    continue

                s_item = [{
                    "village_id": v_id,
                    "survey_no": str(job.get("survey_no", "")),
                    "subdivision_no": str(job.get("subdivision_no", "") or "")
                }]
                try:
                    run_search_with_halving(
                        cur_start=job["date_start"],
                        cur_end=job["date_end"],
                        sro_info=sro_info,
                        survey_items=s_item,
                        base_job_id=job["job_id"],
                        is_ward_block=is_wb,
                        ward_no=w_no,
                        block_no=b_no,
                        initial_session=job_session,
                        initial_session_state=job_session_state,
                    )
                finally:
                    if _pe_job is not None:
                        _pe_job.clear_captcha_context()

        # STAGE 2.5: PROPERTY-SPECIFIC SUBSEQUENT DEED RESOLUTION & MASTER EC PDF COMPILATION
        log("\n[STAGE 2.5] Compiling Official Government Survey EC PDFs & Deed Registrations...")
        
        # Determine candidate deeds from survey search that match primary subdivision or root deed year/after
        prim_survs = env.get("primary_surveys", [])
        deeds_dir = os.path.join(engine_a_run_dir, "deeds")
        
        # Existing deeds
        existing_doc_ids = set()
        for root, dirs, files in os.walk(deeds_dir):
            for f in files:
                if f == "02_pdf_detailed_extraction.json":
                    try:
                        with open(os.path.join(root, f), "r", encoding="utf-8") as fp:
                            d = json.load(fp)
                            if d.get("entries"):
                                reg = d["entries"][0].get("registration_particulars", {})
                                d_id = f"{reg.get('document_number')}/{reg.get('registration_year')}"
                                existing_doc_ids.add(d_id)
                    except:
                        pass

        # Identify subsequent encumbrance deeds (e.g. 1583/2021, 83/2024 on plot subdivision)
        plot_surveys = [s for s in prim_survs if any(c.isalpha() for c in s)]
        if not plot_surveys:
            plot_surveys = prim_survs

        candidate_deeds_to_fetch = []
        for s_rec in collected_survey_records:
            d_no = str(s_rec.get("doc_no", "")).strip()
            yr = str(s_rec.get("year", "")).strip()
            d_id = f"{d_no}/{yr}"
            s_no = str(s_rec.get("survey_no", "")).strip()
            
            # Match if on specific plot survey (e.g. 173/2H)
            is_plot_match = any(ps in s_no for ps in plot_surveys)
            if is_plot_match and d_id not in existing_doc_ids and d_id not in [c[0] for c in candidate_deeds_to_fetch]:
                candidate_deeds_to_fetch.append((d_id, d_no, yr, s_rec.get("sro_name")))

        # Fetch official PDF for property encumbrance deeds
        fetched_official_pdfs = []
        for idx, (d_id, d_no, yr, s_name) in enumerate(candidate_deeds_to_fetch, start=len(existing_doc_ids)+1):
            if EngineACore.DAILY_LIMIT_HIT:
                log(f"  [!] PORTAL_DAILY_LIMIT: subsequent deed {d_id} not fetched.")
                audit_blockers.append({"type": "SUBSEQUENT_DEED_NOT_FETCHED", "document_id": d_id, "reason": "PORTAL_DAILY_LIMIT"})
                continue
            if not str(s_name or "").strip():
                audit_blockers.append(ECEngineOrchestrator.sro_resolution_blocker(""))
                log(f"  [!] Subsequent deed {d_id} has no SRO; not calling the resolver with a blank name.")
                continue
            sro_info = ECPortalClient.resolve_sro_hierarchy(s_name)
            if not sro_info:
                audit_blockers.append(ECEngineOrchestrator.sro_resolution_blocker(s_name))
                log(f"  [!] Subsequent deed {d_id}: could not resolve SRO '{s_name}'.")
                continue
            sro_id = sro_info["sro_id"]
            sro_name = sro_info["sro_name"]
            
            sub_folder_name = f"{idx:02d}_Subsequent_Doc_{d_no}_{yr}"
            sub_folder = os.path.join(deeds_dir, sub_folder_name)
            
            log(f"  + Fetching official government EC PDF for {d_id} at SRO '{sro_name}'...")
            fetch_res = EngineACore.fetch_portal_document(
                sro_id=sro_id,
                sro_name=sro_name,
                doc_no=d_no,
                year=yr,
                run_folder=sub_folder,
                log_callback=log
            )
            
            if fetch_res.get("success"):
                pdf_path = os.path.join(sub_folder, "official_encumbrance_certificate.pdf")
                if os.path.exists(pdf_path):
                    # Run deterministic extraction
                    ext_res = PDFDeterministicExtractor.extract_from_pdf(
                        pdf_path=pdf_path,
                        fallback_doc_no=d_no,
                        fallback_year=yr,
                        fallback_sro=sro_name
                    )
                    ext_json_path = os.path.join(sub_folder, "02_pdf_detailed_extraction.json")
                    with open(ext_json_path, "w", encoding="utf-8") as fp:
                        json.dump(ext_res, fp, indent=2, ensure_ascii=False)
                    log(f"    [✓] Extracted full JSON conversion: {ext_json_path}")
                    fetched_official_pdfs.append(pdf_path)
                    collected_pdf_paths.append(pdf_path)
                    existing_doc_ids.add(d_id)

        # Build Master Property EC PDF by concatenating all official Government EC PDFs in chronological order
        all_official_ec_pdfs = []

        # 1. Freshly downloaded survey EC PDFs from the CURRENT run (exclude derived _fullwidth copies)
        survey_pdfs_in_downloads = [
            os.path.join(ec_downloads_dir, f)
            for f in sorted(os.listdir(ec_downloads_dir))
            if f.endswith(".pdf")
            and not f.startswith("Master_")
            and not f.lower().endswith("_fullwidth.pdf")
            and os.path.getsize(os.path.join(ec_downloads_dir, f)) > 1000
        ]
        # Never splice a portal error/retry page into the master certificate.
        _authentic = []
        for _p in survey_pdfs_in_downloads:
            try:
                with open(_p, "rb") as _fp:
                    _insp = ECPortalClient.inspect_ec_pdf(_fp.read())
            except Exception as _e:
                _insp = {"authentic": False, "reason": f"UNREADABLE: {_e}"}
            if _insp.get("authentic"):
                _authentic.append(_p)
            else:
                log(f"      [!] Excluding non-certificate PDF from master: {os.path.basename(_p)} ({_insp.get('reason')})")
        survey_pdfs_in_downloads = _authentic

        if not survey_pdfs_in_downloads:
            log("      [i] No multi-page survey EC PDFs downloaded during current live run.")

        for p in survey_pdfs_in_downloads:
            if p not in all_official_ec_pdfs:
                all_official_ec_pdfs.append(p)

        # 2. Never merge Engine A deed copies (often saved as official_encumbrance_certificate.pdf)
        # into the Master EC. Those are registered-document PDFs, not survey encumbrance certificates.
        # If a previous run wrote Master_Property_EC_* from such a copy, relabel it.

        def _get_pdf_sort_key(p):
            fname = os.path.basename(p)
            m = re.search(r'(\d{4})', fname)
            yr = int(m.group(1)) if m else 2026
            return (0 if "EC_JOB" in fname else 1, yr)

        all_official_ec_pdfs.sort(key=_get_pdf_sort_key)
        if all_official_ec_pdfs:
            log(f"  + Merging {len(all_official_ec_pdfs)} authentic survey EC PDF stream(s): {[os.path.basename(p) for p in all_official_ec_pdfs]}")
        else:
            log("  + No authentic survey EC PDFs to merge; will not write a Master EC from deed-document copies.")

        canonical_master_path = os.path.join(ec_downloads_dir, "Master_Property_EC_1975_2026.pdf")
        relabel_misnamed_master_ec(engine_a_run_dir, ec_downloads_dir, has_survey_ecs=bool(all_official_ec_pdfs), log_callback=log)

        if all_official_ec_pdfs:
            from pypdf import PdfWriter, PdfReader
            import pdfplumber
            writer = PdfWriter()
            for pdf_p in all_official_ec_pdfs:
                try:
                    # Mediabox Safety Net: Inspect table width across pages to prevent right-side clipping
                    table_width = 0
                    try:
                        with pdfplumber.open(pdf_p) as plumb:
                            for plumb_page in plumb.pages[:10]:
                                tables = plumb_page.find_tables()
                                for t in tables:
                                    if t.bbox[2] > table_width:
                                        table_width = t.bbox[2]
                    except Exception:
                        pass

                    r = PdfReader(pdf_p)
                    for page in r.pages:
                        cur_w = float(page.mediabox.width)
                        cur_h = float(page.mediabox.height) or 595.0
                        if table_width > cur_w:
                            new_w = max(842.0, table_width + 20.0)
                            page.mediabox.left = 0
                            page.mediabox.bottom = 0
                            page.mediabox.right = new_w
                            page.mediabox.top = cur_h
                            if hasattr(page, 'cropbox') and page.cropbox:
                                page.cropbox.right = new_w
                        writer.add_page(page)
                except Exception as e_pdf:
                    log(f"    [!] Error reading {pdf_p}: {e_pdf}")

            with open(canonical_master_path, "wb") as fp:
                writer.write(fp)
            log(f"\n[✓] Compiled Master Consolidated Property EC PDF ({len(writer.pages)} pages) -> {canonical_master_path}")

            # Also publish directly in the root run directory
            import shutil
            root_master_pdf = os.path.join(engine_a_run_dir, "03_Full_Raw_Encumbrance_Certificate_1975_2026.pdf")
            try:
                shutil.copy2(canonical_master_path, root_master_pdf)
                log(f"[✓] Published Full Raw EC PDF directly to run directory: {root_master_pdf}")
            except Exception as e_cp:
                log(f"    [!] Notice copying to root run dir: {e_cp}")

            # Also publish root-level deed PDFs for immediate local visibility
            try:
                for sub_d in sorted(os.listdir(deeds_dir)):
                    sub_p = os.path.join(deeds_dir, sub_d)
                    if os.path.isdir(sub_p):
                        d_pdf = os.path.join(sub_p, "official_encumbrance_certificate.pdf")
                        if os.path.exists(d_pdf):
                            dest_pdf = os.path.join(engine_a_run_dir, f"{sub_d}.pdf")
                            if not os.path.exists(dest_pdf):
                                shutil.copy2(d_pdf, dest_pdf)
            except Exception as e_pub:
                log(f"    [!] Notice publishing deed PDFs to root: {e_pub}")

            if canonical_master_path not in collected_pdf_paths:
                collected_pdf_paths.append(canonical_master_path)

        # STAGE 3: DETERMINISTIC RECONCILIATION & MASTER LEDGER
        log("\n[STAGE 3] Reconciling All EC PDFs into Master Property Ledger (1975-2026)...")
        
        # Save final audit status in plan (merge prior pass outcomes & REST queries on Delta EC)
        if isinstance(delta_filter, dict) and prior_plan_data:
            plan["union_queries"] = full_union_queries_snapshot
            plan["search_jobs"] = full_search_jobs_snapshot
            prior_rest = prior_plan_data.get("rest_ec") if isinstance(prior_plan_data.get("rest_ec"), dict) else {}
            cur_rest = plan.get("rest_ec") if isinstance(plan.get("rest_ec"), dict) else {}
            if prior_rest or cur_rest:
                merged_queries = list(prior_rest.get("queries") or []) + list(cur_rest.get("queries") or [])
                merged_pdfs = list(dict.fromkeys(list(prior_rest.get("pdf_paths") or []) + list(cur_rest.get("pdf_paths") or [])))
                merged_fw = list(dict.fromkeys(list(prior_rest.get("fullwidth_paths") or []) + list(cur_rest.get("fullwidth_paths") or [])))
                merged_sros = list(dict.fromkeys(list(prior_rest.get("covered_sros") or []) + list(cur_rest.get("covered_sros") or [])))
                merged_skipped = list(dict.fromkeys(list(prior_rest.get("skipped_villages") or []) + list(cur_rest.get("skipped_villages") or [])))
                statuses = [s for s in (prior_rest.get("status"), cur_rest.get("status")) if s and s != "skipped"]
                if "FAILED" in statuses:
                    merged_st = "FAILED"
                elif "PARTIAL" in statuses:
                    merged_st = "PARTIAL"
                elif "OK" in statuses:
                    merged_st = "OK"
                else:
                    merged_st = cur_rest.get("status") or prior_rest.get("status") or "skipped"
                plan["rest_ec"] = {
                    "status": merged_st,
                    "reason": cur_rest.get("reason") or prior_rest.get("reason") or "",
                    "pdf_paths": merged_pdfs,
                    "fullwidth_paths": merged_fw,
                    "covered_sros": merged_sros,
                    "queries": merged_queries,
                    "skipped_villages": merged_skipped,
                }
                cf_summary["rest"] = dict(plan["rest_ec"], enabled=True)
            window_outcomes = list(prior_plan_data.get("window_outcomes") or []) + list(window_outcomes)
            coverage_warnings = list(prior_plan_data.get("coverage_warnings") or []) + list(coverage_warnings)
            audit_blockers = list(prior_plan_data.get("audit_blockers") or []) + list(audit_blockers)
            prior_cf_q = list((prior_plan_data.get("count_first") or {}).get("queries") or [])
            if prior_cf_q:
                cf_summary["queries"] = prior_cf_q + list(cf_summary.get("queries") or [])

        audit_blockers = ECEngineOrchestrator.dedupe_audit_blockers(audit_blockers)
        if EngineACore.DAILY_LIMIT_HIT:
            audit_status = "PORTAL_DAILY_LIMIT"
            audit_blockers.append({"type": "PORTAL_DAILY_LIMIT", "reason": "TNREGINET 'Maximum Limit of 100 request' page; "
                                   "remaining searches were not run. Not evidence of no records - rerun with --resume_run."})
            audit_blockers = ECEngineOrchestrator.dedupe_audit_blockers(audit_blockers)
        else:
            audit_status = "INCOMPLETE_UNRESOLVED_PARCEL" if audit_blockers else "VERIFIED_EXHAUSTIVE"
        plan["audit_status"] = audit_status
        plan["audit_blockers"] = audit_blockers
        plan["window_outcomes"] = window_outcomes
        plan["coverage_warnings"] = coverage_warnings
        plan["count_first"] = cf_summary
        plan["session_stats"] = session_stats
        plan["portal_daily_limit"] = bool(EngineACore.DAILY_LIMIT_HIT)
        try:
            with open(plan_file, "w", encoding="utf-8") as fp:
                json.dump(plan, fp, indent=2, ensure_ascii=False)
        except Exception:
            pass

        # Compile individual EC PDFs, deduplicate, and assemble unified master property ledger
        master_ledger = ECMasterMerger.compile_from_run_directory(
            run_dir=engine_a_run_dir,
            audit_status=audit_status,
            audit_blockers=audit_blockers,
            log_callback=log
        )

        # Publish copy to root run folder for immediate visibility
        try:
            root_ledger_copy = os.path.join(engine_a_run_dir, "04_unified_master_property_ledger_1975_2026.json")
            if master_ledger.get("_saved_json") and os.path.exists(master_ledger["_saved_json"]):
                shutil.copy2(master_ledger["_saved_json"], root_ledger_copy)
                log(f"[✓] Published Unified Master Property Ledger to run root: {root_ledger_copy}")
            
            root_html_copy = os.path.join(engine_a_run_dir, "05_unified_title_dossier.html")
            if master_ledger.get("_saved_html") and os.path.exists(master_ledger["_saved_html"]):
                shutil.copy2(master_ledger["_saved_html"], root_html_copy)
                log(f"[✓] Published Interactive HTML Dossier to run root: {root_html_copy}")
        except Exception:
            pass

        log("\n========================================================================")
        log("SCRUTINY RESULTS & FINAL 1975-2026 PROPERTY LEDGER")
        log("========================================================================")
        log(f"  + Audit Status: {master_ledger.get('audit_status', 'UNKNOWN')}")
        if master_ledger.get('audit_blockers'):
            log(f"  + [!] CRITICAL AUDIT BLOCKERS ({len(master_ledger['audit_blockers'])} unresolved parcel(s)):")
            for b_idx, b_item in enumerate(master_ledger['audit_blockers'], 1):
                log(f"      {b_idx}. {b_item}")
        else:
            log("  + [✓] Audit Shield: Zero Unresolved Parcels. 100% Jurisdictional Coverage Confirmed.")
        log(f"  + Total Unique Transactions: {master_ledger.get('total_unique_transactions', 0)}")
        log(f"  + Confirmed Chain-of-Title Deeds: {master_ledger.get('lineage_deeds_confirmed', 0)}")
        log(f"  + Adverse / Other Transactions: {master_ledger.get('adverse_transactions_count', 0)}")
        log(f"  + High Risk Alerts: {master_ledger.get('high_risk_alerts_count', 0)}")
        log(f"  + Unsatisfied Mortgages: {master_ledger.get('unsatisfied_mortgages_count', 0)}")
        log(f"  + Master JSON Ledger: {master_ledger.get('_saved_json')}")
        log(f"  + Interactive HTML Dossier: {master_ledger.get('_saved_html')}")

        # Publish the small user-facing pack. Safe when there are no certified PDFs
        # (no fake Master EC is written). Does not alter trace folders.
        try:
            fo = write_final_output(engine_a_run_dir, ledger=master_ledger, log_callback=log)
            if fo.get("output_dir"):
                log(f"[✓] FINAL_OUTPUT -> {fo['output_dir']} ({fo.get('coverage')})")
        except Exception as e_fo:
            log(f"    [!] FINAL_OUTPUT could not be written: {e_fo}")

        log("========================================================================")
        try:
            snap = ledger.snapshot()
            user_log("======= RUN SUMMARY =======")
            user_log(f"Audit: {master_ledger.get('audit_status', 'UNKNOWN')}")
            user_log(f"Windows: {len(window_outcomes)}  blockers: {len(master_ledger.get('audit_blockers') or [])}")
            user_log(f"Unique transactions: {master_ledger.get('total_unique_transactions', 0)}")
            user_log(f"Requests today: {snap['total']}/{snap['budget']} remaining={snap['remaining']}")
            user_log(f"FINAL_OUTPUT: {os.path.join(engine_a_run_dir, 'FINAL_OUTPUT')}")
            user_log("======= END SUMMARY =======")
        except Exception:
            pass

        return {
            "success": True,
            "audit_status": master_ledger.get("audit_status", "UNKNOWN"),
            "audit_blockers": master_ledger.get("audit_blockers", []),
            "plan": plan,
            "master_ledger": master_ledger,
            "total_unique_transactions": master_ledger.get("total_unique_transactions", 0),
            "lineage_deeds_confirmed": master_ledger.get("lineage_deeds_confirmed", 0),
            "adverse_transactions_count": master_ledger.get("adverse_transactions_count", 0),
            "high_risk_alerts_count": master_ledger.get("high_risk_alerts_count", 0),
            "unsatisfied_mortgages_count": master_ledger.get("unsatisfied_mortgages_count", 0),
            "dossier_html": master_ledger.get("_saved_html"),
            "ledger_json": master_ledger.get("_saved_json"),
            "output_dir": output_base_dir,
            "final_output_dir": os.path.join(engine_a_run_dir, "FINAL_OUTPUT"),
            "ec_route": route,
            "rest_ec": rest_summary,
        }


if __name__ == "__main__":
    target_dir = sys.argv[1] if len(sys.argv) > 1 else r"d:\Ai_legal\output\run_20261106_123245_Doc_1579_2021_Trichy_Joint_1"
    ECEngineOrchestrator.run_for_engine_a_output(target_dir, log_callback=print)
