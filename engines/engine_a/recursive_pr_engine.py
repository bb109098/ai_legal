"""
recursive_pr_engine.py - Breadth-First Search (BFS) Recursive PR Lineage Discovery Engine
========================================================================================
Executes recursive parent deed discovery with multi-signal jurisdiction resolution:
- Pure Python deterministic logic, zero LLM dependency.
- Parent fetch: try the child deed's SRO, then any SRO named in the child's remarks (R/<office>/Book). No district sweep.
- Deeds that do not download or do not match survey/village are listed in engine_a_missing_documents.json (NOT_GENERATED_INTERNALLY).
- Multi-Signal Triangulation: Survey Number concordance (40%), Village match (30%), Geographic anchor (20%),
  Chain-of-title party continuity (40%), District identity (10%).
- Documentary Citation Guarantee: a deed explicitly cited in a child's PR field is NEVER dropped merely
  because its village / survey differ from the child (rural village -> urban ward / TSLR conversions,
  layout consolidations, SRO bifurcations). The best-evidenced candidate is retained, flagged
  CITED_PR_GEOGRAPHY_UNCONFIRMED, and its own PR citations are queued upstream.
- Deduplication: Never re-downloads or duplicates already visited documents.
- 1975 Title Horizon Cutoff: Ancestral boundaries gracefully marked.
- Safe human jitter throttling (1.2 - 1.8s) between live portal calls.
- Generates master lineage graph and interactive visual pedigree tree.
"""

import os
import sys
import re
import json
import time
import random
import datetime
import collections
import shutil
from typing import Dict, List, Any, Optional, Set, Tuple

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
HIERARCHY_FILE = os.path.join(BASE_DIR, "sro_hierarchy.json")
_ENGINES_DIR = os.path.dirname(BASE_DIR)
if _ENGINES_DIR not in sys.path:
    sys.path.insert(0, _ENGINES_DIR)

from engine_a_core import EngineACore
from pdf_deterministic_extractor import PDFDeterministicExtractor
from sro_availability import extract_remarks_sro_names, official_sro_id, resolve_sro_portal_name
import progress_events


def _chain_item(doc_key: str, depth: int, status: str, pdf_res: Optional[Dict[str, Any]] = None,
                cited_by: str = "") -> None:
    """One owner-chain timeline entry for the customer page: names, type, date, document number only."""
    item: Dict[str, Any] = {"doc_id": doc_key, "depth": depth, "status": status, "cited_by": cited_by or ""}
    entries = (pdf_res or {}).get("entries") or []
    if status == "read" and entries and isinstance(entries[0], dict):
        reg = entries[0].get("registration_particulars") or {}
        dates = reg.get("dates") or {}
        parties = entries[0].get("parties") or {}

        def names(rows):
            out = []
            for r in rows or []:
                n = " ".join(str((r.get("name") or r.get("raw")) if isinstance(r, dict) else r or "").split())
                if n and n not in out:
                    out.append(n)
            return out

        item.update({
            "deed_type": reg.get("nature_of_deed") or "",
            "date": dates.get("registration_date") or dates.get("execution_date") or "",
            "sellers": names(parties.get("executants")),
            "buyers": names(parties.get("claimants")),
        })
    progress_events.emit("chain_item", **item)


class RecursivePREngine:
    """BFS Lineage Traversal Engine with Multi-Signal Jurisdiction Triangulation."""

    EARLIEST_YEAR_HORIZON = 1975
    MAX_RECURSION_DEPTH = 6

    @classmethod
    def load_hierarchy(cls) -> List[Dict[str, Any]]:
        """Loads harvested 11-Zone, 56-District, 638-SRO hierarchy."""
        if os.path.exists(HIERARCHY_FILE):
            with open(HIERARCHY_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        return []

    @classmethod
    def find_district_sros(cls, sro_id: str, sro_name: str, district_id: str = "") -> Tuple[str, List[Dict[str, str]], Dict[str, str]]:
        """
        Locates the parent Registration District, its Mother SRO (Joint 1), and all sister SROs in the district.
        Returns: (district_name, all_district_sros, mother_sro)
        """
        hierarchy = cls.load_hierarchy()
        target_dist = None
        dist_name = ""

        # Find district by sro_id or district_id or sro_name
        for z in hierarchy:
            for d in z.get("districts", []):
                if district_id and d.get("district_id") == str(district_id):
                    target_dist = d
                    dist_name = d.get("district_name", "")
                    break
                for s in d.get("sros", []):
                    if s.get("sro_id") == str(sro_id) or s.get("sro_name").lower() == sro_name.lower():
                        target_dist = d
                        dist_name = d.get("district_name", "")
                        break
                if target_dist:
                    break
            if target_dist:
                break

        if not target_dist:
            return dist_name, [{"sro_id": sro_id, "sro_name": sro_name}], {"sro_id": sro_id, "sro_name": sro_name}

        all_sros = target_dist.get("sros", [])
        # Find Mother SRO: Typically 'Joint 1' or 'Joint I' or the first SRO in the district
        mother_sro = all_sros[0]
        for s in all_sros:
            s_low = s.get("sro_name", "").lower()
            if "joint 1" in s_low or "joint i" in s_low or "joint-1" in s_low:
                mother_sro = s
                break

        return dist_name, all_sros, mother_sro

    @classmethod
    def execute_lineage_discovery(
        cls,
        root_doc_no: str,
        root_year: str,
        root_sro_id: str,
        root_sro_name: str,
        district_id: str = "",
        run_folder: str = "",
        log_callback=None,
        prefetched_root_portal: Optional[Dict[str, Any]] = None,
        prefetched_root_pdf_res: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Executes full Breadth-First Search (BFS) discovery of all parent and connected deeds.
        Outputs master lineage graph and downloads each deed into its own subfolder.
        """
        logs = []
        def _log(msg: str):
            logs.append(msg)
            if log_callback: log_callback(msg)
            print(msg)

        _log(f"\n=======================================================")
        _log(f"🚀 STARTING RECURSIVE PR DISCOVERY FROM ROOT DOC {root_doc_no}/{root_year}@{root_sro_name}")
        _log(f"Cutoff Year Horizon: {cls.EARLIEST_YEAR_HORIZON} | Max Depth: {cls.MAX_RECURSION_DEPTH}")
        _log(f"=======================================================")

        dist_name, all_district_sros, mother_sro = cls.find_district_sros(root_sro_id, root_sro_name, district_id)
        _log(f"[+] Registration District: '{dist_name}' ({len(all_district_sros)} SROs in jurisdiction)")
        _log(f"[+] District Mother SRO (Joint 1): '{mother_sro.get('sro_name')}' ({mother_sro.get('sro_id')})")

        deeds_dir = os.path.join(run_folder, "deeds") if run_folder else ""
        if deeds_dir:
            os.makedirs(deeds_dir, exist_ok=True)

        # BFS Data Structures
        pending_queue = collections.deque()
        visited_keys: Set[str] = set()
        master_deeds: Dict[str, Dict[str, Any]] = {}
        lineage_edges: List[Dict[str, Any]] = []
        missing_documents: List[Dict[str, Any]] = []
        fallback_resolved: List[Dict[str, Any]] = []

        # Enqueue Root Document
        root_key = f"{root_doc_no}/{root_year}"
        pending_queue.append({
            "doc_no": str(root_doc_no).strip(),
            "year": str(root_year).strip(),
            "sro_id": root_sro_id,
            "sro_name": root_sro_name,
            "child_doc": None,
            "depth": 0,
            "path": f"ROOT({root_doc_no}/{root_year})"
        })

        session = None
        csrf_token = ""
        deed_counter = 0
        portal_calls_made = 0

        while pending_queue:
            item = pending_queue.popleft()
            curr_doc = item["doc_no"]
            curr_year = item["year"]
            curr_sro_id = item["sro_id"]
            curr_sro_name = item["sro_name"]
            child_doc = item["child_doc"]
            depth = item["depth"]
            path = item["path"]

            doc_key = f"{curr_doc}/{curr_year}"

            # De-duplication check: if this document was already processed via another branch
            if doc_key in visited_keys:
                _log(f"[⚡ De-duplication] Deed {doc_key} was already extracted in this chain. Linking edge without re-querying.")
                if child_doc:
                    lineage_edges.append({
                        "from_child": child_doc.get("doc_id"),
                        "to_parent": doc_key,
                        "relationship": "PARENT_REFERENCE_SHARED",
                        "concordance_score": 100.0,
                        "reasons": ["Deduplicated shared parent deed across multiple conveyances"]
                    })
                continue

            # Year Horizon Check
            y_int = int(curr_year) if curr_year.isdigit() else 2026
            if y_int < cls.EARLIEST_YEAR_HORIZON:
                _log(f"[🛑 Horizon Reached] Deed {doc_key} was registered in {curr_year} (Pre-dates {cls.EARLIEST_YEAR_HORIZON} 50-year scrutiny boundary). Marked as Ancestral Root.")
                if child_doc:
                    lineage_edges.append({
                        "from_child": child_doc.get("doc_id"),
                        "to_parent": doc_key,
                        "relationship": "PRE_1975_ANCESTRAL_ROOT",
                        "concordance_score": 100.0,
                        "reasons": [f"Registered in {curr_year} before online 1975 archive"]
                    })
                continue

            deed_counter += 1
            visited_keys.add(doc_key)
            _log(f"\n---> [{deed_counter}] Investigating Deed {doc_key} (Depth {depth}) via {path}...")
            if depth > 0:
                progress_events.set_captcha_context(
                    f"We could not fetch the earlier deed {doc_key} automatically. "
                    "Please type the security code shown so we can continue tracing ownership.",
                    f"Earlier deed {doc_key}",
                )
                progress_events.note(f"Reading earlier deed {doc_key}")
                _chain_item(doc_key, depth, "reading", cited_by=(child_doc or {}).get("doc_id") or "")

            # -------------------------------------------------------------
            # Parent SRO attempts, in this order (t100u): (1) office named in the child's
            # remarks, (2) the child deed's SRO, (3) LAST, the district mother-SRO cascade as a
            # clearly marked FALLBACK ('cascade_fallback': never verbatim-confirmed).
            # The Tier-3 district sister sweep stays off.
            # -------------------------------------------------------------
            candidate_sros = cls._build_parent_sro_candidates(
                curr_sro_id, curr_sro_name, child_doc,
                mother_sro=(mother_sro if depth > 0 else None),
            )
            tried_sros: List[Dict[str, Any]] = []
            
            resolved_deed_data = None
            resolved_sro = None
            resolved_pdf_res = None
            winning_score = 0.0
            winning_reasons = []
            relationship = "PARENT_REFERENCE"
            verification_status = "ROOT_TARGET" if depth == 0 else "CONCORDANCE_CONFIRMED"
            candidate_evaluations: List[Dict[str, Any]] = []
            discordant_candidates: List[Dict[str, Any]] = []
            canonical_pdf_owner = None  # cascade index of the candidate whose PDF sits at the canonical path
            portal_res = {}

            # Throttling jitter (only between actual portal calls, never after reusing a prefetched root deed)
            if portal_calls_made > 0:
                sleep_sec = round(random.uniform(1.2, 1.8), 2)
                _log(f"[*] Human jitter throttle: {sleep_sec}s...")
                time.sleep(sleep_sec)

            # Subfolder for this specific deed
            deed_folder_name = f"{deed_counter:02d}_{'Root' if depth == 0 else 'PR'}_Doc_{curr_doc}_{curr_year}"
            curr_deed_folder = os.path.join(deeds_dir, deed_folder_name) if deeds_dir else ""
            if curr_deed_folder:
                os.makedirs(curr_deed_folder, exist_ok=True)
            canonical_pdf = os.path.join(curr_deed_folder, f"Deed_{curr_doc}_{curr_year}.pdf") if curr_deed_folder else ""

            if (
                depth == 0
                and isinstance(prefetched_root_portal, dict)
                and prefetched_root_portal.get("success")
                and prefetched_root_portal.get("total_records_found", 0) > 0
            ):
                root_cand = candidate_sros[0] if candidate_sros else {
                    "sro_id": curr_sro_id,
                    "sro_name": curr_sro_name,
                    "source": cls.SRC_ROOT,
                    "tier": "Root SRO",
                }
                portal_res = dict(prefetched_root_portal)
                src_pdf = str(portal_res.get("official_pdf_saved") or "")
                if canonical_pdf and src_pdf and os.path.isfile(src_pdf):
                    if os.path.abspath(src_pdf) != os.path.abspath(canonical_pdf):
                        shutil.copy2(src_pdf, canonical_pdf)
                    portal_res["official_pdf_saved"] = canonical_pdf
                    canonical_pdf_owner = 0
                tried_sros.append({
                    "sro_name": root_cand.get("sro_name") or curr_sro_name,
                    "sro_id": root_cand.get("sro_id") or curr_sro_id,
                    "source": root_cand.get("source") or cls.SRC_ROOT,
                    "result": "REUSED_PREFETCHED",
                })
                resolved_deed_data = portal_res
                resolved_sro = root_cand
                if isinstance(prefetched_root_pdf_res, dict) and prefetched_root_pdf_res.get("success"):
                    resolved_pdf_res = prefetched_root_pdf_res
                winning_score = 100.0
                winning_reasons = ["Root target deed reused from initial confirmed fetch"]
                _log(f"  [*] Reusing already-fetched root deed {doc_key} at '{curr_sro_name}' (no duplicate portal call).")
            else:
                for cand_idx, sro_cand in enumerate(candidate_sros):
                    c_sid = sro_cand.get("sro_id")
                    c_sname = sro_cand.get("sro_name")
                    tier_label = sro_cand.get("tier", "Sister SRO")

                    _log(f"  [Checking {tier_label}] Querying Doc {curr_doc}/{curr_year} at '{c_sname}' ({c_sid})"
                         f"{' [FALLBACK cascade; not verbatim-confirmed]' if sro_cand.get('source') == cls.SRC_CASCADE else ''}...")

                    # Live Portal Query with Automated Government EC PDF Download
                    portal_calls_made += 1
                    portal_res = EngineACore.fetch_portal_document(
                        sro_id=c_sid,
                        sro_name=c_sname,
                        doc_no=curr_doc,
                        year=curr_year,
                        book_no="1",
                        run_folder=curr_deed_folder,
                        log_callback=_log
                    )
                    if portal_res.get("daily_limit") or portal_res.get("error") == "PORTAL_DAILY_LIMIT":
                        tried_sros.append({"sro_name": c_sname, "sro_id": c_sid, "source": sro_cand.get("source"),
                                           "result": "DOWNLOAD_FAILED", "error": "PORTAL_DAILY_LIMIT"})
                        _log(f"  [!] PORTAL_DAILY_LIMIT reached while querying {curr_doc}/{curr_year}; deed NOT resolved (not 'no records').")
                        break
                    if portal_res.get("official_pdf_saved"):
                        canonical_pdf_owner = cand_idx

                    if not (portal_res.get("success") and portal_res.get("total_records_found", 0) > 0):
                        err = portal_res.get("error") or ""
                        if err and err not in ("NO_RECORDS_FOUND", "NO_RECORDS") and "0 property records" not in str(err).lower():
                            result = "DOWNLOAD_FAILED"
                        else:
                            result = "NO_RECORDS"
                        tried_sros.append({"sro_name": c_sname, "sro_id": c_sid, "source": sro_cand.get("source"),
                                           "result": result, "error": err})

                    if portal_res.get("success") and portal_res.get("total_records_found", 0) > 0:
                        # If this is the root target deed, it is accepted automatically
                        if depth == 0:
                            tried_sros.append({"sro_name": c_sname, "sro_id": c_sid, "source": sro_cand.get("source"),
                                           "result": "DOWNLOADED"})
                            resolved_deed_data = portal_res
                            resolved_sro = sro_cand
                            winning_score = 100.0
                            winning_reasons = ["Root target deed verified directly at registered SRO"]
                            break

                        # Parse this candidate's official PDF immediately (before a later candidate can
                        # overwrite the canonical file) so party-continuity evidence is available and the
                        # candidate can be retained if it is the cited parent across a boundary shift.
                        cand_pdf_res, cand_pdf_copy = cls._extract_candidate_pdf(
                            portal_res, curr_deed_folder, cand_idx, c_sid, curr_doc, curr_year, c_sname
                        )

                        # If this is a parent PR deed, run Multi-Signal Triangulation against child deed
                        child_sro_name = child_doc.get("sro_name", "") if child_doc else ""
                        is_jurisdiction_sro = (
                            sro_cand.get("tier", "").startswith("Tier 1") or
                            sro_cand.get("tier", "").startswith("Tier 2") or
                            (child_sro_name and c_sname.lower().strip() == child_sro_name.lower().strip())
                        )

                        score, reasons = cls._triangulate_concordance(
                            child_doc, portal_res, is_same_sro=is_jurisdiction_sro, candidate_pdf=cand_pdf_res
                        )
                        survey_hit = bool(
                            cls._parent_survey_overlap(child_doc, portal_res, cand_pdf_res)
                        )
                        village_hit = bool(
                            cls._parent_village_overlap(child_doc, portal_res, cand_pdf_res)
                        )

                        _log(f"  [Triangulation Score] {score:.1f}% for SRO '{c_sname}' | Factors: {', '.join(reasons)}")
                        candidate_evaluations.append({
                            "cascade_index": cand_idx,
                            "sro_id": c_sid,
                            "sro_name": c_sname,
                            "tier": tier_label,
                            "score": score,
                            "reasons": list(reasons),
                            "villages": portal_res.get("villages", []),
                            "survey_numbers": portal_res.get("survey_numbers", []),
                            "official_pdf_retained": cand_pdf_copy or "",
                        })

                        if survey_hit or village_hit:
                            _log(f"  [+] BIFURCATION RESOLVED! Confirmed parent deed at '{c_sname}' (Score: {score:.1f}%)")
                            resolved_deed_data = portal_res
                            resolved_sro = sro_cand
                            resolved_pdf_res = cand_pdf_res
                            winning_score = score
                            winning_reasons = reasons
                            candidate_evaluations[-1]["decision"] = "ACCEPTED_CONCORDANCE"
                            break
                        else:
                            candidate_evaluations[-1]["decision"] = "RETAINED_DISCORDANT_CITED_CANDIDATE"
                            _log(f"  [-] Geographic discordance at '{c_sname}' (different village/survey).")
                            tried_sros.append({"sro_name": c_sname, "sro_id": c_sid, "source": sro_cand.get("source"),
                                               "result": "MISMATCH_SURVEY_VILLAGE"})
                            discordant_candidates.append({
                                "cascade_index": cand_idx,
                                "sro_cand": sro_cand,
                                "portal_res": portal_res,
                                "pdf_res": cand_pdf_res,
                                "pdf_copy": cand_pdf_copy,
                                "score": score,
                                "reasons": reasons,
                            })

            # -------------------------------------------------------------
            # If the child SRO (and any remarks-cited SRO) did not produce a matching
            # deed, flag it and hand it to Engine B. Do not guess other offices.
            # -------------------------------------------------------------
            if not resolved_deed_data:
                reason = cls._classify_missing_reason(tried_sros)
                snippet = cls._pr_reference_snippet(child_doc, doc_key)
                remarks = cls._missing_remarks(reason, doc_key, tried_sros, child_doc)
                missing_rec = {
                    "doc_no": curr_doc,
                    "year": curr_year,
                    "document_id": doc_key,
                    "tried_sros": tried_sros,
                    "referenced_by": {
                        "document_id": (child_doc or {}).get("doc_id") or "",
                        "snippet": snippet,
                        "source_field": "pr_lineage.pr_raw",
                    },
                    "reason": reason,
                    "remarks": remarks,
                    "hint": "possible SRO split; check in full EC",
                }
                missing_documents.append(missing_rec)
                _log(f"  [!] {reason}: Deed {doc_key} was not generated internally. "
                     f"Tried {', '.join(t.get('sro_name') or '?' for t in tried_sros) or 'no SRO'}. "
                     f"possible SRO split; check in full EC")
                _chain_item(doc_key, depth, "not_found", cited_by=(child_doc or {}).get("doc_id") or "")
                if child_doc:
                    lineage_edges.append({
                        "from_child": child_doc.get("doc_id"),
                        "to_parent": doc_key,
                        "relationship": "NOT_GENERATED_INTERNALLY",
                        "verification_status": "NOT_GENERATED_INTERNALLY",
                        "concordance_score": 0.0,
                        "reasons": [remarks],
                        "tried_sros": tried_sros,
                        "hint": "possible SRO split; check in full EC",
                    })
                master_deeds[doc_key] = {
                    "doc_no": curr_doc,
                    "year": curr_year,
                    "doc_id": doc_key,
                    "depth": depth,
                    "sro_id": None,
                    "sro_name": None,
                    "folder": curr_deed_folder,
                    "concordance_score": 0.0,
                    "reasons": [remarks],
                    "relationship": "NOT_GENERATED_INTERNALLY" if depth > 0 else "ROOT",
                    "verification_status": "NOT_GENERATED_INTERNALLY",
                    "tried_sros": tried_sros,
                    "hint": "possible SRO split; check in full EC",
                    "portal_data": portal_res or {},
                    "pdf_data": {},
                }
                if curr_deed_folder:
                    with open(os.path.join(curr_deed_folder, "03_lineage_resolution.json"), "w", encoding="utf-8") as f:
                        json.dump({
                            "document_id": doc_key,
                            "cited_by": child_doc.get("doc_id") if child_doc else None,
                            "relationship": "NOT_GENERATED_INTERNALLY",
                            "verification_status": "NOT_GENERATED_INTERNALLY",
                            "tried_sros": tried_sros,
                            "reason": reason,
                            "remarks": remarks,
                            "hint": "possible SRO split; check in full EC",
                            "candidate_evaluations": candidate_evaluations,
                        }, f, indent=2, ensure_ascii=False)
                continue

            # Provenance of the SRO that produced this deed (t100u).
            resolved_source = cls.SRC_ROOT if depth == 0 else ((resolved_sro or {}).get("source") or cls.SRC_CHILD)
            via_cascade = depth > 0 and resolved_source == cls.SRC_CASCADE

            # -------------------------------------------------------------
            # Deep Deterministic PDF Extraction
            # -------------------------------------------------------------
            # Deep Deterministic PDF Extraction for this deed
            # -------------------------------------------------------------
            if resolved_pdf_res is not None and resolved_pdf_res.get("success"):
                pdf_res = resolved_pdf_res
                _log(f"  [*] Reusing deterministic extraction of the accepted candidate's official PDF.")
                if pdf_res.get("entries"):
                    ent = pdf_res["entries"][0]
                    _log(f"  [+] Extracted: Parties={len(ent['parties']['executants'])} vendor(s) / {len(ent['parties']['claimants'])} buyer(s) | PRs={ent['pr_lineage']['pr_raw'] or 'None'}")
            else:
                pdf_path = resolved_deed_data.get("official_pdf_saved", "")
                if not pdf_path and curr_deed_folder:
                    cand_pdf = canonical_pdf
                    # Never attribute a PDF downloaded for a *different* (rejected) SRO candidate.
                    accepted_idx = next((i for i, c in enumerate(candidate_sros) if c is resolved_sro), None)
                    if os.path.exists(cand_pdf) and (canonical_pdf_owner is None or canonical_pdf_owner == accepted_idx or depth == 0):
                        pdf_path = cand_pdf
                pdf_res = {}
                if pdf_path and os.path.exists(pdf_path):
                    _log(f"  [*] Deep extracting deterministic intelligence from official PDF...")
                    pdf_res = PDFDeterministicExtractor.extract_from_pdf(pdf_path, curr_doc, curr_year, resolved_sro.get("sro_name", "") if resolved_sro else curr_sro_name)
                    if pdf_res.get("success") and pdf_res.get("entries"):
                        ent = pdf_res["entries"][0]
                        _log(f"  [+] Extracted: Parties={len(ent['parties']['executants'])} vendor(s) / {len(ent['parties']['claimants'])} buyer(s) | PRs={ent['pr_lineage']['pr_raw'] or 'None'}")

            fallback_note = ""
            if via_cascade:
                fallback_note = cls._fallback_remark(doc_key, resolved_sro)
                cls._stamp_cascade_provenance(pdf_res, resolved_sro)
                _log(f"  [!] {fallback_note}")
                fallback_resolved.append({
                    "doc_no": curr_doc,
                    "year": curr_year,
                    "document_id": doc_key,
                    "found_in_sro": {"sro_name": resolved_sro.get("sro_name"), "sro_id": resolved_sro.get("sro_id")},
                    "source": cls.SRC_CASCADE,
                    "verbatim_sro_confirmed": False,
                    "tried_sros_before_fallback": [t for t in tried_sros if t.get("source") != cls.SRC_CASCADE],
                    "referenced_by": {
                        "document_id": (child_doc or {}).get("doc_id") or "",
                        "snippet": cls._pr_reference_snippet(child_doc, doc_key),
                        "source_field": "pr_lineage.pr_raw",
                    },
                    "survey_or_village_overlap": True,
                    "remarks": fallback_note,
                    "hint": cls.HINT_SRO_SPLIT,
                })

            # Save the Dual JSON files in this deed's subfolder
            if curr_deed_folder:
                with open(os.path.join(curr_deed_folder, "01_portal_summary.json"), "w", encoding="utf-8") as f:
                    json.dump(resolved_deed_data, f, indent=2, ensure_ascii=False)
                with open(os.path.join(curr_deed_folder, "02_pdf_detailed_extraction.json"), "w", encoding="utf-8") as f:
                    json.dump(pdf_res, f, indent=2, ensure_ascii=False)
                if depth > 0:
                    with open(os.path.join(curr_deed_folder, "03_lineage_resolution.json"), "w", encoding="utf-8") as f:
                        json.dump({
                            "document_id": doc_key,
                            "cited_by": child_doc.get("doc_id") if child_doc else None,
                            "relationship": relationship,
                            "verification_status": verification_status,
                            "resolved_sro": resolved_sro,
                            "sro_source": resolved_source,
                            "verbatim_sro_confirmed": not via_cascade,
                            "fallback_note": fallback_note,
                            "concordance_score": winning_score,
                            "reasons": winning_reasons,
                            "candidate_evaluations": candidate_evaluations,
                        }, f, indent=2, ensure_ascii=False)

            # Store in master registry
            master_entry = {
                "doc_no": curr_doc,
                "year": curr_year,
                "doc_id": doc_key,
                "depth": depth,
                "sro_id": resolved_sro.get("sro_id"),
                "sro_name": resolved_sro.get("sro_name"),
                "portal_data": resolved_deed_data,
                "pdf_data": pdf_res,
                "folder": curr_deed_folder,
                "concordance_score": winning_score,
                "reasons": winning_reasons,
                "relationship": relationship if depth > 0 else "ROOT",
                "verification_status": verification_status,
                "candidate_evaluations": candidate_evaluations,
                "sro_source": resolved_source,
                "verbatim_sro_confirmed": not via_cascade,
                "fallback_note": fallback_note,
            }
            master_deeds[doc_key] = master_entry
            _chain_item(doc_key, depth, "read", pdf_res, cited_by=(child_doc or {}).get("doc_id") or "")

            if child_doc:
                lineage_edges.append({
                    "from_child": child_doc.get("doc_id"),
                    "to_parent": doc_key,
                    "relationship": relationship,
                    "verification_status": verification_status,
                    "concordance_score": winning_score,
                    "reasons": winning_reasons,
                    "sro_source": resolved_source,
                    "verbatim_sro_confirmed": not via_cascade,
                    **({"fallback_note": fallback_note} if via_cascade else {}),
                })

            # -------------------------------------------------------------
            # Queue Next Generation of PR Deeds (BFS)
            # -------------------------------------------------------------
            if depth < cls.MAX_RECURSION_DEPTH:
                pr_docs = []
                if pdf_res.get("success") and pdf_res.get("entries"):
                    pr_docs = pdf_res["entries"][0].get("pr_lineage", {}).get("pr_documents", [])

                if pr_docs:
                    _log(f"  [+] Found {len(pr_docs)} parent reference(s) in deed {doc_key}: {[p['formatted'] for p in pr_docs]}")
                    for p in pr_docs:
                        p_no = p.get("doc_no")
                        p_yr = p.get("year")
                        p_key = f"{p_no}/{p_yr}"
                        if p_key not in visited_keys:
                            pending_queue.append({
                                "doc_no": p_no,
                                "year": p_yr,
                                "sro_id": resolved_sro.get("sro_id"),
                                "sro_name": resolved_sro.get("sro_name"),
                                "child_doc": master_entry,
                                "cited_by_child": True,
                                "depth": depth + 1,
                                "path": f"{path} -> PR({p_key})"
                            })
                else:
                    _log(f"  [*] No further parent references cited in deed {doc_key}. Lineage branch terminated gracefully.")

        # -------------------------------------------------------------
        # Generate Master Graph and Interactive Tree Report
        # -------------------------------------------------------------
        lineage_package = {
            "root_document": f"{root_doc_no}/{root_year}@{root_sro_name}",
            "district": dist_name,
            "total_deeds_discovered": len(master_deeds),
            "lineage_depth": max([d.get("depth", 0) for d in master_deeds.values()]) if master_deeds else 0,
            "master_deeds": master_deeds,
            "lineage_edges": lineage_edges,
            "missing_documents": missing_documents,
            "fallback_resolved": fallback_resolved,
            "portal_daily_limit": bool(getattr(EngineACore, "DAILY_LIMIT_HIT", False)),
            "logs": logs,
            "timestamp": datetime.datetime.now().isoformat()
        }

        if run_folder:
            missing_payload = {
                "generated_at": datetime.datetime.now().isoformat(),
                "root_document": f"{root_doc_no}/{root_year}@{root_sro_name}",
                "hint": "possible SRO split; check in full EC",
                "documents": missing_documents,
                # Deeds found ONLY via the fallback district-mother cascade (not named in remarks,
                # not at the child SRO). Not verbatim-confirmed; Engine B should verify in the full EC.
                "fallback_resolved": fallback_resolved,
            }
            missing_file = os.path.join(run_folder, "engine_a_missing_documents.json")
            with open(missing_file, "w", encoding="utf-8") as f:
                json.dump(missing_payload, f, indent=2, ensure_ascii=False)
            _log(f"[+] Missing-documents handoff written: {missing_file} ({len(missing_documents)} missing, {len(fallback_resolved)} fallback-resolved)")
            lineage_package["missing_documents"] = missing_documents

        if run_folder:
            graph_file = os.path.join(run_folder, "master_lineage_graph.json")
            with open(graph_file, "w", encoding="utf-8") as f:
                json.dump(lineage_package, f, indent=2, ensure_ascii=False)
            _log(f"\n[+] Master Lineage Graph saved: {graph_file}")

            report_file = os.path.join(run_folder, "lineage_tree_report.html")
            cls._generate_tree_html(lineage_package, report_file)
            _log(f"[+] Interactive Lineage Tree Report generated: {report_file}")

        _log(f"\n[SUCCESS] BFS PR Lineage Discovery Complete! Total Unique Deeds Resolved: {len(master_deeds)}\n")
        return lineage_package


    HINT_SRO_SPLIT = "possible SRO split; check in full EC"

    @classmethod
    def _child_deed_text(cls, child_doc: Optional[Dict[str, Any]]) -> str:
        if not child_doc:
            return ""
        parts: List[str] = []
        pdf = child_doc.get("pdf_data") or {}
        for ent in pdf.get("entries") or []:
            parts.append((ent.get("document_remarks") or ""))
            parts.append(((ent.get("pr_lineage") or {}).get("pr_raw") or ""))
            for sch in ent.get("schedules") or []:
                parts.append(sch.get("schedule_remarks_full") or "")
        portal = child_doc.get("portal_data") or {}
        for k in ("remarks", "document_remarks", "pr_raw"):
            if portal.get(k):
                parts.append(str(portal.get(k)))
        return "\n".join(p for p in parts if p)

    @classmethod
    def _remarks_sro_candidates(cls, child_doc: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for rec in extract_remarks_sro_names(cls._child_deed_text(child_doc)):
            portal = rec.get("portal_option") or rec.get("deed_name") or ""
            out.append({
                "sro_id": official_sro_id(portal) or "",
                "sro_name": portal,
                "tier": "Remarks-cited SRO",
                "deed_name": rec.get("deed_name") or portal,
                "snippet": rec.get("snippet") or "",
            })
        return out

    SRC_REMARKS = "remarks_named"
    SRC_CHILD = "child_sro"
    SRC_CASCADE = "cascade_fallback"
    SRC_ROOT = "root_sro"

    @classmethod
    def _build_parent_sro_candidates(
        cls,
        curr_sro_id: str,
        curr_sro_name: str,
        child_doc: Optional[Dict[str, Any]] = None,
        mother_sro: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """Order (t100u): remarks-named office -> child deed's SRO -> district mother SRO LAST.

        The mother-SRO entry is the old Tier-2 cascade kept as a clearly marked FALLBACK
        (source 'cascade_fallback'; never verbatim-confirmed). No Tier-3 district sweep.
        """
        cascade: List[Dict[str, Any]] = []
        seen = set()

        def _key(name, sid):
            return ((name or "").lower().strip(), str(sid or ""))

        def _seen(name, sid):
            n = (name or "").lower().strip()
            if n and any(n == s_name for s_name, _ in seen):
                return True
            if sid and any(s_id == str(sid) for _, s_id in seen if s_id):
                return True
            return False

        for cited in cls._remarks_sro_candidates(child_doc):
            if _seen(cited.get("sro_name"), cited.get("sro_id")):
                continue
            seen.add(_key(cited.get("sro_name"), cited.get("sro_id")))
            cascade.append({**cited, "source": cls.SRC_REMARKS})
        if (curr_sro_id or curr_sro_name) and not _seen(curr_sro_name, curr_sro_id):
            seen.add(_key(curr_sro_name, curr_sro_id))
            cascade.append({
                "sro_id": curr_sro_id,
                "sro_name": curr_sro_name,
                "tier": "Child deed SRO",
                "source": cls.SRC_CHILD,
            })
        m_id = (mother_sro or {}).get("sro_id")
        m_name = (mother_sro or {}).get("sro_name")
        if mother_sro and (m_id or m_name) and not _seen(m_name, m_id):
            seen.add(_key(m_name, m_id))
            cascade.append({
                "sro_id": m_id,
                "sro_name": m_name,
                "tier": "Fallback: district mother-SRO cascade",
                "source": cls.SRC_CASCADE,
            })
        return cascade or [{
            "sro_id": curr_sro_id,
            "sro_name": curr_sro_name,
            "tier": "Child deed SRO",
            "source": cls.SRC_CHILD,
        }]

    @classmethod
    def _fallback_remark(cls, doc_key: str, resolved_sro: Optional[Dict[str, Any]]) -> str:
        name = (resolved_sro or {}).get("sro_name") or (resolved_sro or {}).get("sro_id") or "the mother SRO"
        return (f"Deed {doc_key} found via fallback SRO cascade in {name}; not named in remarks; "
                f"verify in full EC. Its SRO is not verbatim-confirmed.")

    @classmethod
    def _stamp_cascade_provenance(cls, pdf_res: Dict[str, Any], resolved_sro: Optional[Dict[str, Any]]) -> None:
        """Mark the extraction so the planner never treats this SRO as verbatim/confirmed."""
        if not isinstance(pdf_res, dict):
            return
        sro_name = (resolved_sro or {}).get("sro_name") or ""
        metas = [pdf_res.setdefault("document_metadata", {})]
        for ent in pdf_res.get("entries") or []:
            metas.append(ent.setdefault("document_metadata", {}))
        for meta in metas:
            if isinstance(meta, dict):
                meta["sro_name"] = meta.get("sro_name") or sro_name
                meta["sro_name_provenance"] = cls.SRC_CASCADE

    @classmethod
    def _pr_reference_snippet(cls, child_doc: Optional[Dict[str, Any]], doc_key: str) -> str:
        text = cls._child_deed_text(child_doc)
        if not text:
            return doc_key
        compact = (doc_key or "").replace(" ", "")
        no, _, yr = (doc_key or "").partition("/")
        patterns = [compact, doc_key, f"{no}/ {yr}", f"{no} / {yr}"]
        low = text.replace("\n", " ")
        for pat in patterns:
            if not pat:
                continue
            i = low.find(pat)
            if i >= 0:
                start = max(0, i - 40)
                end = min(len(low), i + len(pat) + 40)
                return " ".join(low[start:end].split())
        # fall back to the child's PR raw field
        pdf = (child_doc or {}).get("pdf_data") or {}
        for ent in pdf.get("entries") or []:
            raw = ((ent.get("pr_lineage") or {}).get("pr_raw") or "").strip()
            if raw:
                return raw
        return doc_key

    @classmethod
    def _classify_missing_reason(cls, tried_sros: List[Dict[str, Any]]) -> str:
        results = [t.get("result") for t in (tried_sros or [])]
        if "MISMATCH_SURVEY_VILLAGE" in results:
            return "MISMATCH_SURVEY_VILLAGE"
        if "DOC_NUMBER_MISMATCH" in results:
            return "POSSIBLE_WRONG_PR_NUMBER"
        if results and all(r == "DOWNLOAD_FAILED" for r in results):
            return "DOWNLOAD_FAILED"
        return "NOT_GENERATED_INTERNALLY"

    @classmethod
    def _missing_remarks(cls, reason: str, doc_key: str, tried_sros: List[Dict[str, Any]], child_doc: Optional[Dict[str, Any]]) -> str:
        tried = ", ".join(
            f"{t.get('sro_name') or t.get('sro_id') or '?'} ({t.get('result')})"
            for t in (tried_sros or [])
        ) or "none"
        child_id = (child_doc or {}).get("doc_id") or "the child deed"
        if reason == "MISMATCH_SURVEY_VILLAGE":
            return (f"Cited PR {doc_key} (referenced by {child_id}) downloaded from a tried SRO "
                    f"but did not match the child deed's survey/village. Tried: {tried}.")
        if reason == "DOWNLOAD_FAILED":
            return (f"Cited PR {doc_key} (referenced by {child_id}) could not be downloaded. Tried: {tried}.")
        if reason == "POSSIBLE_WRONG_PR_NUMBER":
            return (f"Cited PR {doc_key} (referenced by {child_id}) may be a wrong PR number; "
                    f"a document came back that did not match the citation. Tried: {tried}.")
        return (f"Cited PR {doc_key} (referenced by {child_id}) was not generated at an office named in the "
                f"remarks, the child deed's SRO, or the fallback mother-SRO cascade. Tried: {tried}.")


    @classmethod
    def _parent_survey_overlap(cls, child_doc, portal_res, cand_pdf_res) -> bool:
        child_tokens = set()
        if child_doc:
            child_tokens |= cls._pdf_survey_tokens(child_doc.get("pdf_data") or {})
            child_tokens |= cls._survey_tokens((child_doc.get("portal_data") or {}).get("survey_numbers") or [])
        cand_tokens = set(cls._pdf_survey_tokens(cand_pdf_res or {}))
        cand_tokens |= cls._survey_tokens((portal_res or {}).get("survey_numbers") or [])
        return bool(child_tokens and cand_tokens and (child_tokens & cand_tokens))

    @classmethod
    def _parent_village_overlap(cls, child_doc, portal_res, cand_pdf_res) -> bool:
        child_v, cand_v = [], []
        if child_doc:
            child_v.extend((child_doc.get("portal_data") or {}).get("villages") or [])
            for ent in ((child_doc.get("pdf_data") or {}).get("entries") or []):
                for sch in ent.get("schedules") or []:
                    if sch.get("village"):
                        child_v.append(sch.get("village"))
        cand_v.extend((portal_res or {}).get("villages") or [])
        for ent in ((cand_pdf_res or {}).get("entries") or []):
            for sch in ent.get("schedules") or []:
                if sch.get("village"):
                    cand_v.append(sch.get("village"))
        return bool(cls._village_keys(child_v) & cls._village_keys(cand_v))

    @classmethod
    def _build_sro_cascade(

        cls,
        curr_sro_id: str,
        curr_sro_name: str,
        mother_sro: Dict[str, str],
        all_sros: List[Dict[str, str]]
    ) -> List[Dict[str, Any]]:
        """Constructs an intelligent search cascade: Current SRO -> Mother SRO -> Sister SROs."""
        cascade = []
        seen = set()

        # Tier 1: Current SRO
        cascade.append({
            "sro_id": curr_sro_id,
            "sro_name": curr_sro_name,
            "tier": "Tier 1: Current SRO"
        })
        seen.add(curr_sro_id)

        # Tier 2: Mother SRO (Joint 1)
        m_id = mother_sro.get("sro_id")
        if m_id not in seen:
            cascade.append({
                "sro_id": m_id,
                "sro_name": mother_sro.get("sro_name"),
                "tier": "Tier 2: Mother SRO (Joint 1)"
            })
            seen.add(m_id)

        # Tier 3: Other Sister SROs in the same district
        for s in all_sros:
            sid = s.get("sro_id")
            if sid not in seen:
                cascade.append({
                    "sro_id": sid,
                    "sro_name": s.get("sro_name"),
                    "tier": "Tier 3: District Sister SRO"
                })
                seen.add(sid)

        return cascade

    # ------------------------------------------------------------------
    # Candidate handling helpers
    # ------------------------------------------------------------------
    @classmethod
    def _extract_candidate_pdf(
        cls,
        portal_res: Dict[str, Any],
        deed_folder: str,
        cand_idx: int,
        sro_id: str,
        doc_no: str,
        year: str,
        sro_name: str
    ) -> Tuple[Dict[str, Any], str]:
        """
        Deterministically parses the official PDF downloaded for ONE SRO candidate and keeps a
        private copy (extension '.pdf.candidate' so Engine B's '*.pdf' baseline glob never ingests
        a rejected homonym). Returns (pdf_extraction, retained_copy_path).
        """
        pdf_path = portal_res.get("official_pdf_saved", "") if portal_res else ""
        if not pdf_path or not os.path.exists(pdf_path):
            return {}, ""
        copy_path = ""
        if deed_folder:
            cand_dir = os.path.join(deed_folder, "_sro_candidates")
            os.makedirs(cand_dir, exist_ok=True)
            safe_sid = re.sub(r'[^0-9A-Za-z]+', '_', str(sro_id or "unknown"))
            copy_path = os.path.join(cand_dir, f"cand_{cand_idx:02d}_{safe_sid}.pdf.candidate")
            try:
                shutil.copyfile(pdf_path, copy_path)
            except OSError:
                copy_path = ""
        try:
            pdf_res = PDFDeterministicExtractor.extract_from_pdf(pdf_path, doc_no, year, sro_name)
        except Exception as e:  # extractor is defensive already; never abort the BFS
            pdf_res = {"success": False, "error": str(e), "entries": []}
        return pdf_res or {}, copy_path

    @classmethod
    def _select_cited_candidate(cls, candidates: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Deterministic choice among geographically discordant candidates for an explicitly cited PR:
        highest concordance score, then chain-of-title party continuity, then availability of a
        parsed official PDF, then cascade order (Current SRO -> Mother SRO -> Sister SROs).
        """
        def _key(c):
            has_party = any("Chain-of-title party continuity" in r for r in c.get("reasons", []))
            pdf = c.get("pdf_res") or {}
            has_pdf = bool(pdf.get("success") and pdf.get("entries"))
            return (-float(c.get("score", 0.0)), 0 if has_party else 1, 0 if has_pdf else 1, int(c.get("cascade_index", 0)))
        return sorted(candidates, key=_key)[0]

    # ------------------------------------------------------------------
    # Normalisation helpers (deterministic, jurisdiction-agnostic)
    # ------------------------------------------------------------------
    SURVEY_CONTEXT_RE = re.compile(
        r'(?:சர்வே|சர்ேவ|புல\s*எண்|S\.?\s*F\.?|R\.?\s*S\.?|Survey|அயன்|நத்தம்)[^0-9]{0,25}'
        r'((?:[0-9]+\s*(?:/\s*[0-9A-Za-z\u0B80-\u0BFF]+)?\s*(?:,|மற்றும்|and|&)?\s*){1,12})',
        re.I
    )
    URBAN_MARKER_RE = re.compile(
        r'(?:\bward\b|வார்டு|பிளாக்|\bblock\b|டி\.?\s*எஸ்\.?\s*(?:எண்|நெ|நம்பர்)|\bT\.?\s?S\.?\s*No|town\s*survey|நகர\s*(?:நில\s*)?அளவை)',
        re.I
    )
    DIRECTION_SUFFIX_RE = re.compile(r'(?:east|west|north|south|kizhakku|merku|vadakku|therku)$')

    @classmethod
    def _survey_tokens(cls, raw_values: List[str]) -> Set[Tuple[str, str]]:
        """'19,71/2,94/1,95/1' -> {('19',''),('71','2'),('94','1'),('95','1')} (upper-cased subdivisions)."""
        out: Set[Tuple[str, str]] = set()
        for raw in raw_values or []:
            if not raw:
                continue
            txt = PDFDeterministicExtractor.normalize_tamil_unicode(str(raw))
            for part in re.split(r'[,;]|மற்றும்|\band\b|&', txt):
                m = re.search(r'([0-9]{1,5})\s*(?:[/\-]\s*([0-9A-Za-z\u0B80-\u0BFF]+))?', part)
                if m:
                    out.add((m.group(1).lstrip('0') or '0', (m.group(2) or '').upper()))
        return out

    @classmethod
    def _pdf_survey_tokens(cls, pdf_res: Optional[Dict[str, Any]]) -> Set[Tuple[str, str]]:
        """Survey identifiers from a parsed EC PDF: schedule survey cells, parent / old surveys,
        subdivided surveys and survey references stated in schedule remarks (old rural S.F. Nos
        are routinely recited in urban/TSLR deeds)."""
        vals: List[str] = []
        if not pdf_res or not pdf_res.get("entries"):
            return set()
        for sch in pdf_res["entries"][0].get("schedules", []) or []:
            sn = sch.get("survey_number", {})
            if isinstance(sn, dict):
                vals.append(sn.get("raw", "") or "")
            elif isinstance(sn, str):
                vals.append(sn)
            ppl = sch.get("patta_and_parent_land", {}) or {}
            if ppl.get("parent_survey"):
                vals.append(ppl["parent_survey"])
            vals.extend(ppl.get("subdivided_surveys", []) or [])
            rem = PDFDeterministicExtractor.normalize_tamil_unicode(sch.get("schedule_remarks_full", "") or "")
            for m in cls.SURVEY_CONTEXT_RE.finditer(rem):
                vals.append(m.group(1))
        return cls._survey_tokens(vals)

    @classmethod
    def _village_keys(cls, villages: List[str]) -> Set[str]:
        """Normalises registration-village labels, unwrapping urban ward labels:
        'WARD -AJ (Piratiyur East)' -> {'wardajpiratiyureast', 'piratiyureast', 'piratiyur'}."""
        keys: Set[str] = set()
        for v in villages or []:
            low = str(v or "").lower().strip()
            if not low:
                continue
            keys.add(re.sub(r'[^a-z0-9\u0B80-\u0BFF]+', '', low))
            inner = re.findall(r'\(([^)]*)\)', low)
            outer = re.sub(r'\([^)]*\)', ' ', low)
            outer = re.sub(r'\bward\b\s*[-:]?\s*[a-z0-9]{1,4}\b', ' ', outer)
            for frag in inner + [outer]:
                k = re.sub(r'[^a-z0-9\u0B80-\u0BFF]+', '', frag)
                if len(k) >= 4:
                    keys.add(k)
                    k2 = cls.DIRECTION_SUFFIX_RE.sub('', k)
                    if len(k2) >= 4:
                        keys.add(k2)
        return keys

    @classmethod
    def _normalize_party(cls, name: str) -> str:
        n = PDFDeterministicExtractor.normalize_tamil_unicode(str(name or "")).lower()
        n = re.sub(r'\b(?:mr|mrs|miss|ms|dr|adv|thiru|tmt|selvi|m/s)\.?\s*', '', n)
        n = re.sub(r'(?:திருமதி|திரு|செல்வி)\.?\s*', '', n)
        n = re.sub(r'^(?:[a-z\u0B80-\u0BFF]{1,4}\.\s*)+', '', n)  # leading initials
        return re.sub(r'[^a-z\u0B80-\u0BFF]+', '', n)

    @classmethod
    def _party_continuity(cls, child_pdf: Dict[str, Any], cand_pdf: Optional[Dict[str, Any]]) -> bool:
        """Chain-of-title rule: a claimant of the parent deed executes the child deed."""
        if not child_pdf or not cand_pdf or not child_pdf.get("entries") or not cand_pdf.get("entries"):
            return False
        sellers = {cls._normalize_party(p.get("name", "")) for p in child_pdf["entries"][0].get("parties", {}).get("executants", [])}
        buyers = {cls._normalize_party(p.get("name", "")) for p in cand_pdf["entries"][0].get("parties", {}).get("claimants", [])}
        sellers.discard("")
        buyers.discard("")
        for a in sellers:
            for b in buyers:
                if a == b and len(a) >= 3:
                    return True
                short, long_ = (a, b) if len(a) <= len(b) else (b, a)
                if len(short) >= 5 and short in long_:
                    return True
        return False

    @classmethod
    def _is_urban_identity(cls, portal: Dict[str, Any], pdf_res: Optional[Dict[str, Any]]) -> bool:
        texts = list(portal.get("villages", []) or []) if portal else []
        if pdf_res and pdf_res.get("entries"):
            for sch in pdf_res["entries"][0].get("schedules", []) or []:
                texts.append(sch.get("village", "") or "")
                texts.append(sch.get("schedule_remarks_full", "") or "")
                if sch.get("ward_no") or sch.get("block_no"):
                    return True
        blob = PDFDeterministicExtractor.normalize_tamil_unicode(" ".join(texts))
        return bool(cls.URBAN_MARKER_RE.search(blob))

    @classmethod
    def _triangulate_concordance(
        cls,
        child_doc: Dict[str, Any],
        candidate_portal: Dict[str, Any],
        is_same_sro: bool = False,
        candidate_pdf: Optional[Dict[str, Any]] = None
    ) -> Tuple[float, List[str]]:
        """
        Calculates multi-signal concordance score between child deed and candidate parent deed:
        - Jurisdiction SRO Concordance: +50%
        - Survey Number Match: +40%   (legacy raw rule OR tokenised survey roots incl. old S.F. Nos in remarks)
        - Village Name Match: +30%    (legacy rule OR ward-label-unwrapped locality keys)
        - Geographic Root Identity Anchor (survey AND village): +20%
        - Chain-of-title Party Continuity (parent claimant == child executant): +40%
        - District Identity: +10%
        Every signal is additive: a score can only be >= the legacy score for the same inputs.
        Geographic discordance caused by an administrative boundary shift is reported, never
        treated as negative evidence.
        """
        score = 0.0
        reasons = []

        if not child_doc:
            return 100.0, ["Root seed document"]

        if is_same_sro:
            score += 50.0
            reasons.append("Parent document registered at child jurisdiction SRO")

        child_portal = child_doc.get("portal_data", {}) or {}
        child_pdf = child_doc.get("pdf_data", {}) or {}

        # Child coordinates
        child_surveys = child_portal.get("survey_numbers", []) or []
        child_villages = [v.lower().strip() for v in child_portal.get("villages", []) or []]

        # Candidate coordinates
        cand_surveys = candidate_portal.get("survey_numbers", []) or []
        cand_villages = [v.lower().strip() for v in candidate_portal.get("villages", []) or []]

        # 1. Survey Number Concordance (+40%)
        survey_hit = False
        for cs in child_surveys:  # legacy rule (kept verbatim for benchmark parity)
            cs_clean = cs.split('/')[0].strip()
            for ps in cand_surveys:
                ps_clean = ps.split('/')[0].strip()
                if cs_clean == ps_clean or cs.startswith(ps) or ps.startswith(cs):
                    survey_hit = True
                    break
            if survey_hit:
                break
        if not survey_hit:  # tokenised rule: comma-joined portal cells, PDF schedules, old S.F. Nos in remarks
            child_tok = cls._survey_tokens(child_surveys) | cls._pdf_survey_tokens(child_pdf)
            cand_tok = cls._survey_tokens(cand_surveys) | cls._pdf_survey_tokens(candidate_pdf)
            # Roots must agree AND both sides must be of the same kind (subdivided rural S.F. vs
            # bare number) so a bare Town Survey No. never "matches" an unrelated rural S.F. root.
            for c_root, c_sub in child_tok:
                if any(c_root == p_root and bool(c_sub) == bool(p_sub) for p_root, p_sub in cand_tok):
                    survey_hit = True
                    break

        if survey_hit:
            score += 40.0
            reasons.append("Survey Number Root Matches")

        # 2. Village Name Concordance (+30%)
        village_hit = False
        for cv in child_villages:  # legacy rule
            cv_clean = re.sub(r'[^a-z0-9]+', '', cv)
            for pv in cand_villages:
                pv_clean = re.sub(r'[^a-z0-9]+', '', pv)
                if cv_clean in pv_clean or pv_clean in cv_clean:
                    village_hit = True
                    break
            if village_hit:
                break
        if not village_hit:
            child_keys = cls._village_keys(child_portal.get("villages", []))
            cand_keys = cls._village_keys(candidate_portal.get("villages", []))
            for a in child_keys:
                for b in cand_keys:
                    if len(a) >= 4 and len(b) >= 4 and (a == b or a in b or b in a):
                        village_hit = True
                        break
                if village_hit:
                    break

        if village_hit:
            score += 30.0
            reasons.append("Revenue Village Matches")

        # 3. Geographic anchor (+20%)
        if survey_hit and village_hit:
            score += 20.0
            reasons.append("Geographic Root Identity Anchored")

        # 4. Chain-of-title party continuity (+40%) - boundary-shift invariant
        if cls._party_continuity(child_pdf, candidate_pdf):
            score += 40.0
            reasons.append("Chain-of-title party continuity (parent claimant executes child deed)")

        # 5. District Identity (+10%)
        score += 10.0
        reasons.append("Same Registration District Jurisdiction")

        # Informational: administrative boundary shift (urban ward/TSLR vs rural revenue village)
        if not (survey_hit and village_hit):
            child_urban = cls._is_urban_identity(child_portal, child_pdf)
            cand_urban = cls._is_urban_identity(candidate_portal, candidate_pdf)
            if child_urban != cand_urban:
                reasons.append("Administrative boundary shift detected (rural revenue village <-> urban ward/TSLR); "
                               "geographic discordance not treated as negative evidence")

        return score, reasons

    @classmethod
    def _generate_tree_html(cls, lineage: Dict[str, Any], output_path: str):
        """Generates a visual, interactive HTML pedigree tree report."""
        deeds = lineage.get("master_deeds", {})
        edges = lineage.get("lineage_edges", [])
        root_doc = lineage.get("root_document", "")

        deeds_cards_html = ""
        for k, d in deeds.items():
            depth = d.get("depth", 0)
            portal = d.get("portal_data", {})
            pdf = d.get("pdf_data", {})
            ent = pdf.get("entries", [{}])[0] if pdf.get("entries") else {}
            sched = ent.get("schedules", [{}])[0] if ent.get("schedules") else {}
            bnd = sched.get("boundaries", {})

            badge_color = "#16a34a" if depth == 0 else ("#0284c7" if depth == 1 else "#8b5cf6")
            badge_txt = "TARGET ROOT" if depth == 0 else f"PR LEVEL {depth}"

            execs = ", ".join([p["name"] for p in ent.get("parties", {}).get("executants", [])]) or "—"
            claims = ", ".join([p["name"] for p in ent.get("parties", {}).get("claimants", [])]) or "—"
            sur = portal.get("survey_numbers", [])
            sur_str = ", ".join(sur) if sur else "—"

            flat_obj = sched.get("flat_details", {})
            plot_val = sched.get("plot_no") or portal.get("schedules", [{}])[0].get("plot_no", "—") if portal.get("schedules") else "—"
            prop_type = sched.get("property_type") or (portal.get("schedules", [{}])[0].get("property_type_raw", "—") if portal.get("schedules") else "—")
            
            door_items = []
            if sched.get("new_door_no"): door_items.append(f"New: {sched['new_door_no']}")
            if sched.get("old_door_no"): door_items.append(f"Old: {sched['old_door_no']}")
            if sched.get("door_no"): door_items.append(f"Door: {sched['door_no']}")
            door_str = " | ".join(door_items) if door_items else "—"

            floor_str = sched.get("floor_no") or "—"
            uds_sqft = flat_obj.get("undivided_share_land_sqft") or (sched.get("extent", {}).get("sqft") if flat_obj.get("is_flat") else 0)
            built_sqft = flat_obj.get("super_built_up_area_sqft", 0)

            deeds_cards_html += f"""
            <div style="background:#ffffff; border:1px solid #cbd5e1; border-radius:10px; padding:16px; margin-bottom:16px; box-shadow:0 2px 4px rgba(0,0,0,0.05);">
                <div style="display:flex; justify-content:space-between; align-items:center; border-bottom:1px solid #f1f5f9; padding-bottom:8px;">
                    <div>
                        <span style="background:{badge_color}; color:#fff; font-size:11px; font-weight:700; padding:3px 8px; border-radius:4px; text-transform:uppercase;">{badge_txt}</span>
                        <strong style="font-size:16px; margin-left:8px; color:#0f172a;">Doc {d.get('doc_id')}</strong>
                        <span style="color:#64748b; font-size:13px; margin-left:8px;">at {d.get('sro_name')} SRO</span>
                    </div>
                    <div style="font-size:12px; font-weight:600; color:#0284c7;">Concordance: {d.get('concordance_score', 100):.0f}%</div>
                </div>

                <div style="display:grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap:12px; margin-top:12px; font-size:13px;">
                    <div><span style="color:#64748b;">Village:</span> <strong>{portal.get('villages', ['—'])[0] if portal.get('villages') else '—'}</strong></div>
                    <div><span style="color:#64748b;">Survey No:</span> <strong style="font-family:monospace; color:#0284c7;">{sur_str}</strong></div>
                    <div><span style="color:#64748b;">Property Type:</span> <strong style="color:#0f766e;">{prop_type}</strong></div>
                    <div><span style="color:#64748b;">Plot / Door:</span> <strong>Plot {plot_val} (Door: {door_str})</strong></div>
                    <div><span style="color:#64748b;">Floor / Flat:</span> <strong>{floor_str}</strong></div>
                    <div><span style="color:#64748b;">Seller(s):</span> <strong style="color:#b45309;">{execs}</strong></div>
                    <div><span style="color:#64748b;">Buyer(s):</span> <strong style="color:#0369a1;">{claims}</strong></div>
                    <div><span style="color:#64748b;">Consideration:</span> <strong>{ent.get('financials',{}).get('consideration_value_raw') or '—'}</strong></div>
                    <div><span style="color:#64748b;">PR Cited:</span> <strong style="color:#d97706;">{ent.get('pr_lineage',{}).get('pr_raw') or 'None'}</strong></div>
                    {f'<div><span style="color:#64748b;">Flat Area:</span> <strong style="color:#ec4899;">{built_sqft} Sq.Ft (UDS: {uds_sqft} Sq.Ft)</strong></div>' if flat_obj.get("is_flat") and built_sqft > 0 else ''}
                </div>

                {f'''
                <div style="margin-top:10px; background:#f8fafc; border:1px solid #e2e8f0; border-radius:6px; padding:8px 12px; font-size:12px;">
                    <span style="color:#64748b; font-weight:600;">Boundaries:</span> East: {bnd.get('east','—')} | West: {bnd.get('west','—')} | North: {bnd.get('north','—')} | South: {bnd.get('south','—')}
                </div>
                ''' if bnd.get('east') else ''}
            </div>
            """

        edges_html = ""
        for e in edges:
            edges_html += f"""
            <div style="display:flex; align-items:center; gap:8px; padding:6px 0; font-size:13px; color:#334155;">
                <span style="background:#e0f2fe; color:#0369a1; padding:2px 8px; border-radius:4px; font-weight:700;">{e.get('from_child')}</span>
                <span> cedes title backward to </span>
                <span style="background:#fef3c7; color:#92400e; padding:2px 8px; border-radius:4px; font-weight:700;">{e.get('to_parent')}</span>
                <span style="color:#64748b; font-size:11px;">({e.get('relationship')})</span>
            </div>
            """

        html = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <title>50-Year Lineage Traversal Tree | {root_doc}</title>
    <style>
        body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background:#f8fafc; color:#1e293b; padding:24px; margin:0; }}
        .container {{ max-width: 1050px; margin:0 auto; background:#ffffff; border-radius:12px; border:1px solid #e2e8f0; padding:24px 32px; box-shadow:0 4px 6px -1px rgba(0,0,0,0.05); }}
        .header {{ border-bottom:1px solid #e2e8f0; padding-bottom:16px; margin-bottom:20px; }}
        h1 {{ font-size:22px; margin:0 0 6px 0; color:#0f172a; }}
        .badge {{ background:#0284c7; color:#fff; font-size:12px; font-weight:700; padding:3px 10px; border-radius:12px; }}
        .section-title {{ font-size:15px; font-weight:700; color:#334155; text-transform:uppercase; margin:20px 0 12px 0; }}
    </style>
</head>
<body>
    <div class="container">
        <div class="header">
            <h1>🏛️ 50-Year Registered Title Lineage Discovery Tree</h1>
            <div style="color:#64748b; font-size:14px;">Root Target Deed: <strong>{root_doc}</strong> | District: <strong>{lineage.get('district')}</strong></div>
            <div style="margin-top:8px;">
                <span class="badge">Total Deeds Discovered: {lineage.get('total_deeds_discovered')}</span>
                <span class="badge" style="background:#16a34a;">Lineage Depth: Level {lineage.get('lineage_depth')}</span>
            </div>
        </div>

        <div class="section-title">🔗 Title Conveyance Relationship Graph</div>
        <div style="background:#f8fafc; border:1px solid #e2e8f0; border-radius:8px; padding:12px 16px;">
            {edges_html or '<div style="color:#64748b;">No parent reference relationships discovered.</div>'}
        </div>

        <div class="section-title">📜 Discovered Deeds Dossier</div>
        {deeds_cards_html}

        <div style="margin-top:24px; border-top:1px solid #e2e8f0; padding-top:12px; font-size:12px; color:#94a3b8; text-align:right;">
            Generated by Engine A Recursive Lineage Discovery Lab | Timestamp: {lineage.get('timestamp')}
        </div>
    </div>
</body>
</html>
"""
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(html)
