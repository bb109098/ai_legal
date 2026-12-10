"""
ec_matrix_planner.py - Search Envelope & Multi-SRO Matrix Planner for EC Engine
===============================================================================
Interconnects the findings of Engine A (PR Lineage & Target Deeds) to construct
an exhaustive, multi-tier search matrix for the TNREGINET Encumbrance Certificate engine.

Key Responsibilities:
1. Harvests all historical SROs, village variants, primary surveys, parent surveys,
   layout survey lists, and TSLR (Ward/Block) particulars across the PR deed chain.
2. Determines the jurisdictional timeline and applies safety buffer overlaps (±1 year)
   across SRO bifurcation points.
3. Classifies search tracks:
   - Track 1: Primary Plot Survey Wise (EC floor to yesterday).
   - Track 2: Parent Survey / Pre-Subdivision (EC floor to Year of Subdivision).
   - Track 3: Urban Ward / Block (optional; OFF by default — T.S. Nos fold into Survey Wise).
   - Track 4: Auxiliary Layout Surveys (Pre-Layout Era).
4. Emits an execution plan of discrete, prioritized SearchJob objects.
"""

import os
import sys
import re
import json
from datetime import datetime
from typing import Dict, List, Any, Optional, Tuple, Set

from tslr_urban_parser import TSLRUrbanParser
from ec_constants import ward_block_ec_search_enabled  # noqa: E402


class SearchTrack:
    PRIMARY_SURVEY = "PRIMARY_SURVEY"
    PARENT_SURVEY = "PARENT_SURVEY"
    URBAN_TSLR = "URBAN_TSLR"
    LAYOUT_AUXILIARY = "LAYOUT_AUXILIARY"
    PLOT_SUPPLEMENTARY = "PLOT_SUPPLEMENTARY"


class ECMatrixPlanner:
    """Plans and constructs the complete EC search envelope from PR lineage data."""

    SYSTEM_START_DATE = "01-Jan-1990"  # product default; prefer system_start_date()
    # Portal constraint: at most 3 VILLAGES per EC search; survey rows per search are unlimited.
    MAX_VILLAGES_PER_QUERY = 3

    @classmethod
    def system_start_date(cls) -> str:
        try:
            from ec_constants import ec_system_start_date
            return ec_system_start_date()
        except ImportError:
            try:
                from engines.engine_b.ec_constants import ec_system_start_date
                return ec_system_start_date()
            except ImportError:
                return "01-Jan-1990"
        except Exception:
            return "01-Jan-1990"

    @classmethod
    def system_end_date(cls) -> str:
        """Yesterday (Asia/Calcutta) — last day allowed on an EC search."""
        try:
            from ec_constants import ec_system_end_date
            return ec_system_end_date()
        except ImportError:
            try:
                from engines.engine_b.ec_constants import ec_system_end_date
                return ec_system_end_date()
            except ImportError:
                from datetime import timedelta
                return (datetime.now().date() - timedelta(days=1)).strftime("%d-%b-%Y")
        except Exception:
            from datetime import timedelta
            return (datetime.now().date() - timedelta(days=1)).strftime("%d-%b-%Y")

    @staticmethod
    def survey_snippet(raw_text: str, survey: str, subdivision: str = "", radius: int = 48) -> str:
        """Short verbatim excerpt around a survey token; empty if there is no text."""
        text = " ".join(str(raw_text or "").split())
        if not text:
            return ""
        token = f"{survey}/{subdivision}" if subdivision else str(survey)
        lower = text.lower()
        needle = token.lower()
        idx = lower.find(needle)
        if idx < 0:
            idx = lower.find(str(survey).lower())
            needle = str(survey).lower()
        if idx < 0:
            return text[:120]
        start = max(0, idx - radius)
        end = min(len(text), idx + len(needle) + radius)
        prefix = "..." if start else ""
        suffix = "..." if end < len(text) else ""
        return prefix + text[start:end] + suffix

    @classmethod
    def note_survey_source(cls, bucket, survey, sub, *, document_id, document_role, source_field, raw_text):
        """Record one verbatim deed citation for a (survey, subdivision) search row."""
        survey, sub = str(survey or "").strip(), str(sub or "").strip()
        if not survey or bucket is None:
            return
        rec = {
            "document_id": document_id or "",
            "document_role": document_role or "",
            "source_field": source_field or "",
            "snippet": cls.survey_snippet(raw_text, survey, sub),
        }
        srcs = bucket.setdefault((survey, sub), [])
        if rec not in srcs:
            srcs.append(rec)

    @staticmethod
    def survey_meta_from_sources(source_map, pairs=None):
        """Build survey_meta for harvested pairs only (no hierarchy expansion)."""
        keys = list(pairs) if pairs is not None else list(source_map.keys())
        # stable order
        keys = sorted({(str(a).strip(), str(b).strip()) for a, b in keys}, key=lambda p: (p[0], p[1]))
        meta = []
        for survey, sub in keys:
            meta.append({
                "survey": survey,
                "subdivision": sub,
                "pair": [survey, sub],
                "scope": "FROM_DEED",
                "provenance": "from_deed",
                "sources": list((source_map or {}).get((survey, sub), [])),
            })
        return meta


    @staticmethod
    def deed_text_blob(deed: Dict[str, Any]) -> str:
        """Concatenated visible/extracted deed text used to verify a name is verbatim."""
        parts: List[str] = []
        meta = deed.get("document_metadata") or {}
        if isinstance(meta, dict):
            for k, v in meta.items():
                if k in ("sro_name_provenance",) or k.startswith("search_query"):
                    continue
                if isinstance(v, str) and v.strip():
                    parts.append(v)
        for page in deed.get("raw_text_by_page") or []:
            if isinstance(page, dict):
                parts.append(str(page.get("text") or page.get("raw") or ""))
            else:
                parts.append(str(page or ""))
        # Some extracts store page text only as character counts; also keep schedule fields.
        for sched in deed.get("schedules") or []:
            if not isinstance(sched, dict):
                continue
            parts.append(str(sched.get("village") or ""))
            parts.append(str(sched.get("schedule_remarks_full") or ""))
            rtp = sched.get("raw_table_properties") or {}
            if isinstance(rtp, dict):
                parts.extend(str(v) for v in rtp.values())
            parts.append(json.dumps(sched.get("boundaries") or {}, ensure_ascii=False))
        if deed.get("raw_text"):
            parts.append(str(deed.get("raw_text")))
        return " ".join(" ".join(str(x).split()) for x in parts if str(x).strip())

    @classmethod
    def name_in_deed_text(cls, deed: Dict[str, Any], name: str) -> bool:
        name = str(name or "").strip()
        if not name:
            return False
        blob = cls.deed_text_blob(deed).lower()
        return name.lower() in blob if blob else False

    @classmethod
    def note_named_source(cls, bucket, name, *, document_id, document_role, source_field, raw_text, provenance="from_deed"):
        name = str(name or "").strip()
        if not name or bucket is None:
            return
        rec = {
            "document_id": document_id or "",
            "document_role": document_role or "",
            "source_field": source_field or "",
            "snippet": cls.survey_snippet(raw_text, name, ""),
            "provenance": provenance,
        }
        srcs = bucket.setdefault(name, [])
        if rec not in srcs:
            srcs.append(rec)

    @staticmethod
    def named_meta(source_map, names=None, *, kind: str) -> List[Dict[str, Any]]:
        keys = list(names) if names is not None else list((source_map or {}).keys())
        keys = sorted({str(k).strip() for k in keys if str(k).strip()})
        out = []
        for name in keys:
            srcs = list((source_map or {}).get(name, []))
            # portal_spelling rows may be stored as a single wrapper dict in the list
            provenance = "from_deed"
            deed_name = name
            portal_option = name
            if srcs and all(s.get("provenance") == "portal_spelling_of_deed_village" for s in srcs if isinstance(s, dict) and s.get("provenance")):
                provenance = "portal_spelling_of_deed_village"
                deed_name = srcs[0].get("deed_name") or name
                portal_option = srcs[0].get("portal_option") or name
            elif srcs and all(s.get("provenance") == "portal_confirmed_pr_fetch" for s in srcs if isinstance(s, dict) and s.get("provenance")):
                provenance = "portal_confirmed_pr_fetch"
            elif any(s.get("provenance") == "portal_spelling_of_deed_village" for s in srcs if isinstance(s, dict)):
                # mixed: verbatim on one deed, spelling of another
                provenance = "from_deed"
            out.append({
                kind: name,
                "provenance": provenance,
                "deed_name": deed_name,
                "portal_option": portal_option,
                "sources": srcs,
            })
        return out

    @classmethod
    def sourced_sro_from_deed(cls, deed: Dict[str, Any]) -> Dict[str, Any]:
        """Return {name, field, snippet, provenance} if the SRO is on the deed; else unsourced info."""
        reg = deed.get("registration_particulars") or {}
        meta = deed.get("document_metadata") or {}
        role_name = (reg.get("sro_name") or "").strip()
        meta_name = (meta.get("sro_name") or deed.get("sro_name") or "").strip()
        meta_prov = (meta.get("sro_name_provenance") or "").strip()
        if role_name:
            return {
                "ok": True,
                "name": role_name,
                "source_field": "registration_particulars.sro_name",
                "snippet": role_name,
                "provenance": "from_deed",
            }
        if meta_name and meta_prov == "portal_confirmed_pr_fetch":
            return {
                "ok": True,
                "name": meta_name,
                "source_field": "portal_confirmed_pr_fetch",
                "snippet": f"PR deed confirmed downloaded from {meta_name}",
                "provenance": "portal_confirmed_pr_fetch",
            }
        if meta_name and meta_prov == "cascade_fallback":
            return {
                "ok": False,
                "name": meta_name,
                "source_field": "document_metadata.sro_name",
                "snippet": meta_name,
                "provenance": "cascade_fallback",
                "flag": "UNSOURCED_SRO",
                "reason": ("Deed was found via the fallback SRO cascade; its office is not named in the deed "
                           "or remarks (not verbatim-confirmed). Verify in the full EC."),
            }
        if meta_name and meta_prov == "cli_fallback":
            return {
                "ok": False,
                "name": meta_name,
                "source_field": "document_metadata.sro_name",
                "snippet": meta_name,
                "provenance": "cli_fallback",
                "flag": "UNSOURCED_SRO",
                "reason": "SRO filled from the CLI/--sro fallback; the deed header did not name an SRO.",
            }
        if meta_name and (meta_prov == "deed_header" or cls.name_in_deed_text(deed, meta_name)):
            return {
                "ok": True,
                "name": meta_name,
                "source_field": "document_metadata.sro_name",
                "snippet": cls.survey_snippet(cls.deed_text_blob(deed) or meta_name, meta_name, ""),
                "provenance": "from_deed",
            }
        if meta_name:
            return {
                "ok": False,
                "name": meta_name,
                "source_field": "document_metadata.sro_name",
                "snippet": meta_name,
                "provenance": meta_prov or "unverified_metadata",
                "flag": "UNSOURCED_SRO",
                "reason": "SRO is in document metadata but was not found in the deed text.",
            }
        return {"ok": False, "name": "", "flag": "", "reason": "no SRO on this deed"}

    @classmethod
    def parse_bare_survey_numbers(cls, text: Any, exclude: Optional[Set[str]] = None) -> List[str]:
        """
        Survey numbers WITHOUT a subdivision in a schedule survey field, e.g. '173' or '45, 46/2'
        -> ['173'] / ['45']. Numbers that are the survey part of a pair ('46' in '46/2') and any
        number in `exclude` (Town Survey numbers) are never returned. Only for survey FIELDS,
        never free-text remarks.
        """
        if not text:
            return []
        s_clean = cls.replace_tamil_subdivision_letters(str(text))
        s_clean = re.sub(r'[\(\)\[\]]', ' ', s_clean)
        # Remove every survey/subdivision pair first (173/2H, 173-2H, 173 உட்பிரிவு 2H).
        s_rest = re.sub(r'\b[0-9]+\s*(?:உட்பிரிவு|sub\s*division|பிரிவு)\s*[0-9]+[A-Za-z0-9]*', ' ', s_clean, flags=re.I)
        s_rest = re.sub(r'\b[0-9]+\s*[\/\-]\s*[0-9]+(?:\s*[\/\-]?\s*[A-Za-z0-9]+)*\b', ' ', s_rest)
        # A bare survey field must be a plain list of numbers (no extents / door numbers / words).
        if re.search(r'(?:sq|ft|feet|acre|cent|hect|ஏக்கர்|சதுர|door|plot|ward|block|மனை|கதவு)', s_rest, re.I):
            return []
        excl = {str(e).strip() for e in (exclude or set())}
        out: List[str] = []
        for m in re.finditer(r'(?<![0-9A-Za-z\.])([0-9]{1,4})(?![0-9A-Za-z\.\/\-])', s_rest):
            n = m.group(1).lstrip("0") or "0"
            if n != "0" and n not in excl and n not in out:
                out.append(n)
        return out

    @classmethod
    def document_id_from_portal_summary(cls, data: Dict[str, Any]) -> str:
        """Build document_id from either Engine A PDF fields or portal_summary fields (doc_no/year)."""
        if not isinstance(data, dict):
            return ""
        doc_id = str(data.get("document_id") or "").strip()
        if doc_id:
            return doc_id
        doc_no = str(data.get("doc_no") or data.get("document_number") or "").strip()
        year = str(data.get("year") or data.get("registration_year") or "").strip()
        if doc_no and year:
            return f"{doc_no}/{year}"
        return ""


    @classmethod
    def _lookup_official_sro_id(cls, sro_name: str) -> str:
        name = str(sro_name or "").strip()
        if not name:
            return ""
        try:
            from sro_availability import official_sro_id
        except ImportError:
            try:
                from engines.sro_availability import official_sro_id
            except ImportError:
                return ""
        try:
            return str(official_sro_id(name) or "").strip()
        except Exception:
            return ""

    @classmethod
    def apply_portal_confirmed_pr_fetch(cls, extracted_deeds: List[Dict[str, Any]], portal_candidates: List[Dict[str, Any]]) -> None:
        """If the PR/root deed was successfully downloaded from an SRO, that office is a sourced search SRO.

        Also attaches the portal ``sro_id`` to matching extracted deeds without
        overwriting a ``deed_header`` SRO name.
        """
        confirmed = []
        id_by_doc: Dict[str, str] = {}
        for cand in portal_candidates or []:
            fetch = cand.get("_portal_fetch") or {}
            doc_id = (cand.get("registration_particulars") or {}).get("document_id") or cls.document_id_from_portal_summary(cand)
            cand_sro_id = str(fetch.get("sro_id") or (cand.get("registration_particulars") or {}).get("sro_id") or "").strip()
            ok = bool(fetch.get("official_pdf_saved")) or (fetch.get("success") and int(fetch.get("total_records_found") or 0) > 0)
            if ok and doc_id and cand_sro_id and doc_id not in id_by_doc:
                id_by_doc[doc_id] = cand_sro_id
            if cand.get("_portal_role") != "pr_root":
                continue
            sro = (fetch.get("sro_name") or (cand.get("registration_particulars") or {}).get("sro_name") or "").strip()
            if not sro or not ok:
                continue
            confirmed.append((doc_id, sro, cand_sro_id))
        if not confirmed and not id_by_doc:
            return
        # Prefer an explicit document id match; otherwise apply to entries tagged as root.
        by_id = {d: (s, i) for d, s, i in confirmed if d}
        for entry in extracted_deeds or []:
            reg = entry.setdefault("registration_particulars", {})
            doc_id = reg.get("document_id") or ""
            is_root = entry.get("_deed_role") == "root" or doc_id in by_id
            meta = entry.setdefault("document_metadata", {})
            if doc_id in id_by_doc:
                matched_id = id_by_doc[doc_id]
                if matched_id and not meta.get("sro_id"):
                    meta["sro_id"] = matched_id
                if matched_id and not reg.get("sro_id"):
                    reg["sro_id"] = matched_id
                if matched_id and not entry.get("sro_id"):
                    entry["sro_id"] = matched_id
            if not confirmed or not is_root:
                continue
            sro, sro_id = by_id.get(doc_id) or (confirmed[0][1], confirmed[0][2])
            if sro_id:
                if not meta.get("sro_id"):
                    meta["sro_id"] = sro_id
                if not reg.get("sro_id"):
                    reg["sro_id"] = sro_id
                if not entry.get("sro_id"):
                    entry["sro_id"] = sro_id
            if not sro:
                continue
            # Do not override a deed-header SRO; do upgrade CLI fallback / blank.
            if (meta.get("sro_name_provenance") or "") == "deed_header" and (
                (reg.get("sro_name") or "").strip() or (meta.get("sro_name") or "").strip()
            ):
                continue
            meta["sro_name"] = sro
            meta["sro_name_provenance"] = "portal_confirmed_pr_fetch"

    @classmethod
    def select_search_sro(cls, sros_by_era: List[Dict[str, Any]], timeline: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Current/latest SRO only: the PR/root deed's sourced office, else the latest last_seen_year."""
        root_items = [it for it in (timeline or []) if (it.get("entry") or {}).get("_deed_role") == "root"]
        if not root_items and timeline:
            max_yr = max(it.get("year") or 0 for it in timeline)
            root_items = [it for it in timeline if it.get("year") == max_yr]
        for it in root_items:
            src = it.get("sro_source") or {}
            name = (it.get("sro_name") or src.get("name") or "").strip()
            if src.get("ok") and name:
                rec = next((s for s in (sros_by_era or []) if s.get("sro_name") == name), None)
                if rec:
                    return rec
                entry = it.get("entry") or {}
                sro_id = str(
                    (entry.get("registration_particulars") or {}).get("sro_id")
                    or (entry.get("document_metadata") or {}).get("sro_id")
                    or entry.get("sro_id")
                    or cls._lookup_official_sro_id(name)
                    or ""
                ).strip()
                out = {"sro_name": name, "first_seen_year": it.get("year") or 1975, "last_seen_year": it.get("year") or 1975}
                if sro_id:
                    out["sro_id"] = sro_id
                return out
        if sros_by_era:
            return max(sros_by_era, key=lambda s: (s.get("last_seen_year") or 0, s.get("first_seen_year") or 0))
        floor_yr = int(cls.system_start_date().split("-")[-1] or 1990)
        return {"sro_name": "", "first_seen_year": floor_yr, "last_seen_year": floor_yr}

    @classmethod
    def flag_portal_only_candidates(cls, plan: Dict[str, Any], candidates: List[Dict[str, Any]]) -> None:
        """Record portal-only villages/SROs that did not appear on a deed, then drop them from search rows."""
        if not isinstance(plan, dict):
            return
        env = plan.setdefault("harvested_envelope", {})
        sourced_v = {str(v).strip() for v in (env.get("villages") or []) if str(v).strip()}
        sourced_s = {str(s.get("sro_name") or "").strip() for s in (env.get("sros_by_era") or []) if s.get("sro_name")}
        uns_v = list(env.get("unsourced_villages") or [])
        uns_s = list(env.get("unsourced_sros") or [])
        seen_v = {(u.get("name"), u.get("document_id"), u.get("source_field")) for u in uns_v}
        seen_s = {(u.get("name"), u.get("document_id"), u.get("source_field")) for u in uns_s}
        for entry in candidates or []:
            if not isinstance(entry, dict):
                continue
            reg = entry.get("registration_particulars") or {}
            doc_id = reg.get("document_id") or ""
            origin = entry.get("_portal_origin") or "portal"
            for sched in entry.get("schedules") or []:
                name = str((sched or {}).get("village") or "").strip()
                if not name or name in sourced_v:
                    continue
                key = (name, doc_id, "portal:" + origin)
                if key in seen_v:
                    continue
                seen_v.add(key)
                uns_v.append({
                    "name": name,
                    "flag": "UNSOURCED_VILLAGE",
                    "document_id": doc_id,
                    "source_field": "portal:" + origin,
                    "snippet": name,
                    "reason": "Name appears only in portal/lineage data, not in PR or parent deed text.",
                })
            sro = str(reg.get("sro_name") or "").strip()
            if sro and sro not in sourced_s:
                key = (sro, doc_id, "portal:" + origin)
                if key not in seen_s:
                    seen_s.add(key)
                    uns_s.append({
                        "name": sro,
                        "flag": "UNSOURCED_SRO",
                        "document_id": doc_id,
                        "source_field": "portal:" + origin,
                        "snippet": sro,
                        "reason": "SRO appears only in portal/lineage data or the CLI search, not in deed text.",
                    })
        env["unsourced_villages"] = uns_v
        env["unsourced_sros"] = uns_s
        for uq in plan.get("union_queries") or []:
            uq["unsourced_villages"] = uns_v
            uq["unsourced_sros"] = uns_s

    @classmethod
    def deed_entry_from_portal_summary(cls, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Normalise a 01_portal_summary.json / portal_data object into a planner deed entry."""
        if not isinstance(data, dict) or data.get("success") is False:
            return None
        doc_id = cls.document_id_from_portal_summary(data)
        doc_no = str(data.get("doc_no") or data.get("document_number") or "").strip()
        year = str(data.get("year") or data.get("registration_year") or "").strip()
        if not doc_id and doc_no and year:
            doc_id = f"{doc_no}/{year}"
        if "/" in doc_id and not doc_no:
            doc_no = doc_id.split("/")[0]
        if "/" in doc_id and not year:
            year = doc_id.split("/")[-1]
        if not doc_id and not (data.get("schedules") or data.get("villages") or data.get("sro_name")):
            return None
        schedules = [dict(s) for s in (data.get("schedules") or []) if isinstance(s, dict)]
        survey_numbers = data.get("survey_numbers") or []
        if isinstance(survey_numbers, str):
            survey_raw = survey_numbers
        else:
            survey_raw = ", ".join(str(x) for x in survey_numbers if x)
        have_villages = {(s.get("village") or "").strip() for s in schedules}
        for v in (data.get("villages") or []):
            name = str(v or "").strip()
            if name and name not in have_villages:
                schedules.append({"village": name, "survey_subdivision_raw": survey_raw})
                have_villages.add(name)
        # If there are no village rows but there are surveys, still keep a schedule so surveys harvest.
        if not schedules and survey_raw:
            schedules.append({"village": "", "survey_subdivision_raw": survey_raw})
        return {
            "registration_particulars": {
                "document_number": doc_no,
                "registration_year": year,
                "document_id": doc_id or (f"{doc_no}/{year}" if doc_no and year else ""),
                "sro_name": str(data.get("sro_name") or data.get("sro_office") or "").strip(),
                "sro_id": str(data.get("sro_id") or "").strip(),
                "dates": {"registration_date": data.get("registration_date") or data.get("timestamp") or ""},
            },
            "schedules": schedules,
            "source": "PORTAL_SUMMARY",
        }

    @classmethod
    def deed_entries_from_lineage_graph(cls, lineage: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Yield planner entries from master_lineage_graph.json master_deeds portal_data."""
        if not isinstance(lineage, dict):
            return []
        deeds = lineage.get("master_deeds") or {}
        items = deeds.items() if isinstance(deeds, dict) else enumerate(deeds or [])
        out: List[Dict[str, Any]] = []
        for key, deed in items:
            if not isinstance(deed, dict):
                continue
            portal = dict(deed.get("portal_data") or {})
            if not portal.get("sro_name"):
                portal["sro_name"] = deed.get("sro_name") or ""
            if not portal.get("sro_id"):
                portal["sro_id"] = deed.get("sro_id") or ""
            if not portal.get("doc_no"):
                portal["doc_no"] = deed.get("doc_no") or deed.get("document_number") or ""
            if not portal.get("year"):
                portal["year"] = deed.get("year") or deed.get("registration_year") or ""
            if not cls.document_id_from_portal_summary(portal):
                if isinstance(key, str) and "/" in key:
                    portal["document_id"] = key
            entry = cls.deed_entry_from_portal_summary(portal)
            if entry:
                out.append(entry)
        return out

    @classmethod
    def merge_portal_deed_entry(cls, extracted_deeds: List[Dict[str, Any]], entry: Dict[str, Any]) -> None:
        """Union portal schedules / SRO into an existing PDF entry, or append a new deed."""
        pid = (entry.get("registration_particulars") or {}).get("document_id") or ""
        preg = entry.get("registration_particulars") or {}
        for existing in extracted_deeds:
            eid = (existing.get("registration_particulars") or {}).get("document_id") or ""
            if pid and eid and pid == eid:
                ereg = existing.setdefault("registration_particulars", {})
                if preg.get("sro_name") and not ereg.get("sro_name"):
                    ereg["sro_name"] = preg["sro_name"]
                if preg.get("sro_id") and not ereg.get("sro_id"):
                    ereg["sro_id"] = preg["sro_id"]
                have = {(s.get("village") or "").strip() for s in (existing.get("schedules") or [])}
                for sched in entry.get("schedules") or []:
                    v = (sched.get("village") or "").strip()
                    # Always add a village that the PDF did not list (old village names).
                    if v and v not in have:
                        existing.setdefault("schedules", []).append(dict(sched))
                        have.add(v)
                    elif not v:
                        existing.setdefault("schedules", []).append(dict(sched))
                return
        extracted_deeds.append(entry)

    @classmethod
    def plan_from_engine_a_run(cls, run_dir: str) -> Dict[str, Any]:
        """
        Reads an Engine A run directory (containing target deed and all PR deed folders)
        and builds the comprehensive Search Matrix.
        """
        deeds_dir = os.path.join(run_dir, "deeds")
        if not os.path.exists(deeds_dir):
            deeds_dir = run_dir  # Fallback to direct directory

        extracted_deeds = []
        for root, dirs, files in os.walk(run_dir):
            if "ec_engine_full_trace" in root:
                continue
            for f in files:
                if f == "02_pdf_detailed_extraction.json":
                    p = os.path.join(root, f)
                    try:
                        with open(p, "r", encoding="utf-8") as fp:
                            data = json.load(fp)
                            if data.get("success") and data.get("entries"):
                                doc_meta = data.get("document_metadata", {})
                                is_root = ("01_Root" in root) or (
                                    os.path.basename(root.rstrip(os.sep)) == os.path.basename(run_dir.rstrip(os.sep))
                                    and f != "skip"
                                ) or (os.path.dirname(p) == run_dir)
                                for entry in data["entries"]:
                                    if "document_metadata" not in entry:
                                        entry["document_metadata"] = dict(doc_meta)
                                    if is_root:
                                        entry["_deed_role"] = "root"
                                    extracted_deeds.append(entry)
                    except Exception as e:
                        print(f"[!] Warning: failed reading {p}: {e}")

        # Portal summaries and lineage portal_data are NOT merged into search rows.
        # Search villages/SROs/surveys must appear on a deed. Portal-only names are
        # collected and flagged UNSOURCED_* after planning.
        portal_candidates: List[Dict[str, Any]] = []
        for root, dirs, files in os.walk(run_dir):
            if "ec_engine_full_trace" in root:
                continue
            for f in files:
                if f == "01_portal_summary.json":
                    pth = os.path.join(root, f)
                    try:
                        with open(pth, "r", encoding="utf-8") as fp:
                            data = json.load(fp)
                        entry = cls.deed_entry_from_portal_summary(data)
                        if entry:
                            entry["_portal_origin"] = "01_portal_summary.json"
                            is_root = ("01_Root" in root) or (os.path.dirname(pth) == run_dir)
                            if is_root:
                                entry["_portal_role"] = "pr_root"
                            entry["_portal_fetch"] = {
                                "success": bool(data.get("success")),
                                "official_pdf_saved": data.get("official_pdf_saved") or "",
                                "total_records_found": data.get("total_records_found") or 0,
                                "sro_name": data.get("sro_name") or (data.get("registration_particulars") or {}).get("sro_name") or "",
                                "sro_id": data.get("sro_id") or (data.get("registration_particulars") or {}).get("sro_id") or "",
                            }
                            portal_candidates.append(entry)
                    except Exception as e:
                        print(f"[!] Warning: failed reading {pth}: {e}")

        lineage_path = os.path.join(run_dir, "master_lineage_graph.json")
        if os.path.isfile(lineage_path):
            try:
                with open(lineage_path, "r", encoding="utf-8") as fp:
                    lineage = json.load(fp)
                for entry in cls.deed_entries_from_lineage_graph(lineage):
                    entry["_portal_origin"] = "master_lineage_graph.json"
                    portal_candidates.append(entry)
            except Exception as e:
                print(f"[!] Warning: failed reading {lineage_path}: {e}")

        # If master_dossier.json exists in run_dir, extract comprehensive property envelope as fallback
        if not extracted_deeds:
            master_dossier_path = os.path.join(run_dir, "master_dossier.json")
            if os.path.exists(master_dossier_path):
                try:
                    with open(master_dossier_path, "r", encoding="utf-8") as fp:
                        md = json.load(fp)
                    
                    sro = md.get("metadata", {}).get("sro_name", "")
                    if not sro and md.get("sro_lineage"):
                        sro = md["sro_lineage"][0].get("sro_name", "")

                    doc_no = md.get("metadata", {}).get("doc_no", "")
                    doc_yr = md.get("metadata", {}).get("doc_year", "")

                    cf = md.get("cadastral_family", {})
                    surveys = cf.get("search_surveys", [])
                    if not surveys:
                        target_id = cf.get("target_primary_identifier", "")
                        if target_id:
                            surveys.append(target_id)
                        if cf.get("parent_sf"):
                            surveys.append(cf.get("parent_sf"))

                    # Do not invent official village forms from a keyword hit in the dossier.
                    villages = []
                    for key in ("villages", "village_names", "deed_villages"):
                        raw = md.get(key) or (md.get("cadastral_family") or {}).get(key) or []
                        if isinstance(raw, str):
                            raw = [raw]
                        for v in raw:
                            name = str(v or "").strip()
                            if name and name not in villages:
                                villages.append(name)

                    schedules = []
                    for s_item in surveys:
                        for s_no, sub_no in cls.parse_survey_subdivision_string(s_item):
                            if not sub_no:
                                continue
                            for v in (villages or [""]):
                                schedules.append({
                                    "village": v,
                                    "survey_number": {
                                        "raw": s_item,
                                        "survey": s_no,
                                        "subdivision": sub_no
                                    },
                                    "ward_no": cf.get("ward", ""),
                                    "block_no": cf.get("block", ""),
                                    "plot_no": md.get("primary_deed", {}).get("plot_no", "")
                                })

                    if schedules or sro:
                        extracted_deeds.append({
                            "registration_particulars": {
                                "document_number": doc_no,
                                "registration_year": doc_yr,
                                "document_id": f"{doc_no}/{doc_yr}",
                                "sro_name": sro
                            },
                            "schedules": schedules
                        })
                except Exception as e:
                    print(f"[!] Warning reading master_dossier.json: {e}")

        cls.apply_portal_confirmed_pr_fetch(extracted_deeds, portal_candidates)
        plan = cls.plan_from_deeds(extracted_deeds)
        cls.flag_portal_only_candidates(plan, portal_candidates)
        missing_path = os.path.join(run_dir, "engine_a_missing_documents.json")
        missing = []
        if os.path.isfile(missing_path):
            try:
                with open(missing_path, "r", encoding="utf-8") as fp:
                    payload = json.load(fp)
                missing = payload.get("documents", payload) if isinstance(payload, dict) else payload
                if not isinstance(missing, list):
                    missing = []
            except Exception as e:
                print(f"[!] Warning: failed reading {missing_path}: {e}")
        fallback_resolved = []
        if os.path.isfile(missing_path):
            try:
                with open(missing_path, "r", encoding="utf-8") as fp:
                    payload2 = json.load(fp)
                if isinstance(payload2, dict) and isinstance(payload2.get("fallback_resolved"), list):
                    fallback_resolved = payload2["fallback_resolved"]
            except Exception:
                fallback_resolved = []
        plan["missing_documents"] = missing
        plan["fallback_resolved"] = fallback_resolved
        env = plan.setdefault("harvested_envelope", {})
        env["missing_documents"] = missing
        env["fallback_resolved"] = fallback_resolved
        for uq in plan.get("union_queries") or []:
            uq["missing_documents"] = missing
            uq["fallback_resolved"] = fallback_resolved
        return plan

    TAMIL_SUBDIVISION_LETTER_MAP = {
        'ஹெச்': 'H', 'எச்': 'H', 'எப்': 'F', 'ஜி': 'G', 'ஜே': 'J', 'கே': 'K',
        'எல்': 'L', 'எம்': 'M', 'என்': 'N', 'க்யூ': 'Q', 'ஆர்': 'R', 'எஸ்': 'S',
        'டபிள்யூ': 'W', 'எக்ஸ்': 'X', 'இசட்': 'Z', 'இஸட்': 'Z', 'ஒய்': 'Y',
        'ஏ': 'A', 'பி': 'B', 'சி': 'C', 'டி': 'D', 'இ': 'E', 'ஐ': 'I',
        'ஓ': 'O', 'யு': 'U', 'வி': 'V',
    }

    @classmethod
    def replace_tamil_subdivision_letters(cls, text: str) -> str:
        """Translates Tamil deed subdivision characters to English (e.g. எச் -> H, ஏ -> A, பி -> B)."""
        if not text:
            return ""
        s = str(text)
        sorted_keys = sorted(cls.TAMIL_SUBDIVISION_LETTER_MAP.keys(), key=len, reverse=True)
        letter_alt = '|'.join(re.escape(k) for k in sorted_keys)
        
        # Match letters following digit, slash, hyphen, or whitespace
        pattern = rf'([0-9]+[\/\-]?[0-9]*\s*[\/\-]?\s*)({letter_alt})(?![a-zA-Z0-9\u0B80-\u0BFF])'
        s = re.sub(pattern, lambda m: m.group(1) + cls.TAMIL_SUBDIVISION_LETTER_MAP.get(m.group(2), m.group(2)), s)
        
        pattern2 = rf'([0-9])({letter_alt})(?![a-zA-Z0-9\u0B80-\u0BFF])'
        s = re.sub(pattern2, lambda m: m.group(1) + cls.TAMIL_SUBDIVISION_LETTER_MAP.get(m.group(2), m.group(2)), s)
        return s

    @classmethod
    def parse_survey_subdivision_string(cls, text: Any) -> List[Tuple[str, str]]:
        """
        Parses survey strings accurately from deed schedules and boundaries:
          173/2H -> survey_no="173", subdivision_no="2H"
          173/2எச் -> survey_no="173", subdivision_no="2H"
          173/2ஏ -> survey_no="173", subdivision_no="2A"
          173/2 -> survey_no="173", subdivision_no="2"
          173/2 part or 173/2 பகுதி -> survey_no="173", subdivision_no="2"
          173-2H or 173 - 2H -> survey_no="173", subdivision_no="2H"
          173/2-H -> survey_no="173", subdivision_no="2H"
        DO NOT extract bare numbers as surveys if they are accompanied by a subdivision.
        """
        if not text:
            return []
        s_clean = str(text).strip()
        s_clean = re.sub(r'[\(\)\[\]]', ' ', s_clean)
        s_clean = re.sub(r'\b(?:part|portion|share)\b', '', s_clean, flags=re.I)
        
        # Translate Tamil subdivision letters (Tier 2 Normalization)
        s_clean = cls.replace_tamil_subdivision_letters(s_clean)
        
        results = []
        # 1. Match explicit 'subdivision / உட்பிரிவு' patterns: e.g. 173 உட்பிரிவு 2H
        for m in re.finditer(r'\b([0-9]+)\s*(?:உட்பிரிவு|sub\s*division|sub|பிரிவு)\s*([0-9]+(?:\s*[A-Za-z0-9]+)*)\b', s_clean, re.I):
            s_no = m.group(1).strip()
            sub_raw = m.group(2).strip()
            sub_no = re.sub(r'[\s\/\-]+', '', sub_raw).upper()
            if s_no and sub_no:
                results.append((s_no, sub_no))

        # Strip noise words for standard slash/dash matching
        s_clean_std = re.sub(r'(?:பகுதி|மற்றும்|பங்கு|உட்பிரிவு|பிரிவு|புல\s*எண்|சர்வே\s*எண்)', ' ', s_clean)

        # 2. Match standard slash/dash patterns: e.g. 173/2H, 173/2 A, 173-2H
        for m in re.finditer(r'\b([0-9]+)\s*[\/\-]\s*([0-9]+(?:\s*[\/\-]?\s*[A-Za-z0-9]+)*)\b', s_clean_std):
            s_no = m.group(1).strip()
            sub_raw = m.group(2).strip()
            sub_no = re.sub(r'[\s\/\-]+', '', sub_raw).upper()
            if s_no and sub_no and (s_no, sub_no) not in results:
                results.append((s_no, sub_no))
        return results

    @classmethod
    def plan_from_deeds(cls, deeds: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Core matrix planning algorithm from a list of structured deed entries.
        """
        current_year = datetime.now().year
        current_date_str = datetime.now().strftime("%d-%b-%Y")
        search_end_date_str = cls.system_end_date()  # yesterday — portal EC end cap

        # 1. Harvest & sort timeline
        timeline = []
        for d in deeds:
            reg_info = d.get("registration_particulars", {})
            yr_str = str(reg_info.get("registration_year", ""))
            try:
                yr = int(yr_str)
            except ValueError:
                yr = current_year
            sro_info = cls.sourced_sro_from_deed(d)
            timeline.append({
                "year": yr,
                "document_id": reg_info.get("document_id", ""),
                "sro_name": sro_info["name"] if sro_info.get("ok") else "",
                "sro_source": sro_info,
                "entry": d
            })

        # Do not inherit an SRO from another deed. A parent in a different office
        # is included only when that deed itself names the SRO.
        timeline.sort(key=lambda x: x["year"])

        # 2. Extract unique parameters across all deeds
        sros_by_era = []
        villages = set()
        primary_surveys = set()
        parent_surveys = set()
        layout_surveys = set()
        remarks_surveys = set()
        bare_surveys = set()  # (survey_no, "") from schedule survey fields with no subdivision
        survey_sources = {}  # (survey, sub) -> list of deed citations (verbatim only)
        village_sources = {}  # village name -> citations
        sro_sources = {}      # sro name -> citations
        unsourced_villages = []
        unsourced_sros = []
        tslr_entries = []
        plot_numbers = set()
        flat_numbers = set()
        earliest_subdivision_year = current_year
        earliest_layout_year = current_year

        def clean_village_name(v_raw: str) -> str:
            if not v_raw:
                return ""
            v = v_raw.strip()
            v = re.sub(r'^(?:&?\s*Street\s*\/|\bVillage\s*\/|\bVillage\b|\bகிராமம்\b|\bஊர்\b)[\s\:\.\-]*', '', v, flags=re.I)
            v = re.sub(r'[\r\n\t]+', ' ', v).strip()
            m_cut = re.search(r'(.*?)(?:Survey\s*No|Door\s*No|Plot\s*No|Ward\s*No|Extent)', v, flags=re.I)
            if m_cut and m_cut.group(1).strip():
                v = m_cut.group(1).strip()
            v = v.strip(" ,.:-&")
            return v

        max_timeline_yr = max(item["year"] for item in timeline) if timeline else current_year

        for item in timeline:
            d = item["entry"]
            yr = item["year"]
            sro = item["sro_name"]
            is_root_deed = (yr == max_timeline_yr)
            doc_id = item.get("document_id") or (d.get("registration_particulars") or {}).get("document_id") or ""
            doc_role = "root" if is_root_deed else "parent"

            sro_src = item.get("sro_source") or cls.sourced_sro_from_deed(d)
            sro_id = ""
            if sro_src.get("ok") and sro:
                cls.note_named_source(
                    sro_sources, sro,
                    document_id=doc_id, document_role=doc_role,
                    source_field=sro_src.get("source_field") or "sro_name",
                    raw_text=sro_src.get("snippet") or sro,
                    provenance=sro_src.get("provenance") or "from_deed",
                )
                # Portal SRO id is a mapping of a deed-written name, not a second office.
                sro_id = str(
                    (d.get("registration_particulars") or {}).get("sro_id")
                    or (d.get("document_metadata") or {}).get("sro_id")
                    or d.get("sro_id")
                    or cls._lookup_official_sro_id(sro)
                    or ""
                ).strip()
                if sro and not any(s["sro_name"] == sro for s in sros_by_era):
                    rec_sro = {"sro_name": sro, "first_seen_year": yr, "last_seen_year": yr}
                    if sro_id:
                        rec_sro["sro_id"] = sro_id
                    sros_by_era.append(rec_sro)
                else:
                    for s in sros_by_era:
                        if s["sro_name"] == sro:
                            s["last_seen_year"] = max(s["last_seen_year"], yr)
                            s["first_seen_year"] = min(s.get("first_seen_year", yr), yr)
                            if sro_id and not s.get("sro_id"):
                                s["sro_id"] = sro_id
            elif sro_src.get("flag") == "UNSOURCED_SRO" and sro_src.get("name"):
                rec_u = {
                    "name": sro_src["name"],
                    "flag": "UNSOURCED_SRO",
                    "document_id": doc_id,
                    "document_role": doc_role,
                    "source_field": sro_src.get("source_field") or "",
                    "snippet": sro_src.get("snippet") or sro_src["name"],
                    "reason": sro_src.get("reason") or "",
                }
                if rec_u not in unsourced_sros:
                    unsourced_sros.append(rec_u)

            sched_list = d.get("schedules", [])
            for sched in sched_list:
                # 1. Harvest Village (verbatim deed fields only)
                v_raw = sched.get("village", "").strip()
                v_clean = clean_village_name(v_raw)
                if v_clean:
                    villages.add(v_clean)
                    table_v = (
                        (sched.get("raw_table_properties") or {}).get("Village & Street/கிராமம் மற்றும் ெதரு")
                        or (sched.get("raw_table_properties") or {}).get("Village & Street")
                        or v_raw
                    )
                    cls.note_named_source(
                        village_sources, v_clean,
                        document_id=doc_id, document_role=doc_role,
                        source_field="schedules[].village",
                        raw_text=str(table_v or v_raw),
                        provenance="from_deed",
                    )

                # Check schedule remarks / boundaries for additional village references
                rem_txt = str(sched.get("schedule_remarks_full", "")) + " " + json.dumps(sched.get("boundaries", {}))
                for v_m in re.finditer(r'(?:கிராமம்|Village|வட்டம்|Taluk)[\s\:\-]+([A-Za-z0-9\-\.\s\(\)]+)', rem_txt, re.I):
                    v_found = clean_village_name(v_m.group(1).strip())
                    if len(v_found) >= 4 and not any(kw in v_found.lower() for kw in ['road', 'street', 'salai', 'lane', 'plot']):
                        villages.add(v_found)
                        cls.note_named_source(
                            village_sources, v_found,
                            document_id=doc_id, document_role=doc_role,
                            source_field="schedules[].schedule_remarks_full",
                            raw_text=rem_txt,
                            provenance="from_deed",
                        )

                # 1b. Urban TSLR classification (deterministic). Done BEFORE survey harvesting so an
                # explicitly declared Town Survey number is never planned as a rural S.F. number.
                tslr_info = TSLRUrbanParser.parse_schedule(sched)
                explicit_ts_pairs = set()
                if tslr_info.get("explicit_ts_keyword"):
                    explicit_ts_pairs = {(str(a), str(b).upper()) for a, b in tslr_info.get("ts_pairs", []) if b}

                # 2. Harvest Survey & Subdivision (Strict Clean Splitting)
                deed_surveys = []
                sur_obj = sched.get("survey_number", {})
                # If sur_obj is a dict, reconstruct full raw text and parse thoroughly
                if isinstance(sur_obj, dict):
                    raw_text = sur_obj.get("raw") or f"{sur_obj.get('survey', '')}/{sur_obj.get('subdivision', '')}"
                    deed_surveys.extend(cls.parse_survey_subdivision_string(raw_text))
                elif isinstance(sur_obj, str) and sur_obj.strip():
                    deed_surveys.extend(cls.parse_survey_subdivision_string(sur_obj))
                # Also check schedule raw fields
                if sched.get("survey_subdivision_raw"):
                    deed_surveys.extend(cls.parse_survey_subdivision_string(sched["survey_subdivision_raw"]))
                # Town Survey (TSLR) pairs are municipal identifiers, not rural survey fields.
                if explicit_ts_pairs:
                    deed_surveys = [(a, b) for a, b in deed_surveys if (str(a).strip(), str(b).strip().upper()) not in explicit_ts_pairs]
                # Bare survey numbers (no subdivision, e.g. '173' in older deeds). Kept for the
                # count-first union EC query only (legacy per-survey jobs are unchanged).
                ts_excl = {str(a).strip() for a, _b in tslr_info.get("ts_pairs", [])}
                ts_excl |= {str(t.get("survey_or_ts", "")).strip() for t in tslr_info.get("entries", []) if t.get("survey_or_ts")}
                bare_src = []
                if isinstance(sur_obj, dict):
                    if sur_obj.get("raw"):
                        bare_src.append(str(sur_obj["raw"]))
                    elif sur_obj.get("survey") and not sur_obj.get("subdivision"):
                        bare_src.append(str(sur_obj["survey"]))
                elif isinstance(sur_obj, str):
                    bare_src.append(sur_obj)
                if sched.get("survey_subdivision_raw"):
                    bare_src.append(sched["survey_subdivision_raw"])
                paired_nos = {str(a).strip() for a, b in deed_surveys if str(b).strip()}
                doc_id_b = item.get("document_id") or (d.get("registration_particulars") or {}).get("document_id") or ""
                doc_role_b = "root" if is_root_deed else "parent"
                for b_txt in bare_src:
                    for b_no in cls.parse_bare_survey_numbers(b_txt, exclude=ts_excl | paired_nos):
                        bare_surveys.add((b_no, ""))
                        cls.note_survey_source(
                            survey_sources, b_no, "",
                            document_id=doc_id_b, document_role=doc_role_b,
                            source_field="schedules[].survey_number.bare",
                            raw_text=b_txt,
                        )

                # Deduplicate clean (survey, subdivision) pairs
                doc_id = item.get("document_id") or (d.get("registration_particulars") or {}).get("document_id") or ""
                doc_role = "root" if is_root_deed else "parent"
                sched_raw_bits = []
                if isinstance(sur_obj, dict) and sur_obj.get("raw"):
                    sched_raw_bits.append(str(sur_obj["raw"]))
                elif isinstance(sur_obj, str) and sur_obj.strip():
                    sched_raw_bits.append(sur_obj)
                if sched.get("survey_subdivision_raw"):
                    sched_raw_bits.append(str(sched["survey_subdivision_raw"]))
                table_sv = ((sched.get("raw_table_properties") or {}).get("Survey No./புல எண்")
                            or (sched.get("raw_table_properties") or {}).get("Survey No.") or "")
                if table_sv:
                    sched_raw_bits.append(str(table_sv))
                pair_raw = " | ".join(x for x in sched_raw_bits if x)
                for s_no, sub_no in deed_surveys:
                    s_no = str(s_no).strip()
                    sub_no = str(sub_no).strip()
                    if not s_no or not sub_no:
                        continue
                    # If subdivision still contains a comma or slash (e.g. malformed), re-split
                    if "," in sub_no or "/" in sub_no:
                        sub_pairs = cls.parse_survey_subdivision_string(f"{s_no}/{sub_no}")
                        for sp_s, sp_sub in sub_pairs:
                            if not sp_s or not sp_sub:
                                continue
                            if is_root_deed:
                                primary_surveys.add((sp_s, sp_sub))
                                earliest_subdivision_year = min(earliest_subdivision_year, yr)
                            else:
                                parent_surveys.add((sp_s, sp_sub))
                            cls.note_survey_source(
                                survey_sources, sp_s, sp_sub,
                                document_id=doc_id, document_role=doc_role,
                                source_field="schedules[].survey_number",
                                raw_text=pair_raw or f"{sp_s}/{sp_sub}",
                            )
                    else:
                        if is_root_deed:
                            primary_surveys.add((s_no, sub_no))
                            earliest_subdivision_year = min(earliest_subdivision_year, yr)
                        else:
                            parent_surveys.add((s_no, sub_no))
                        cls.note_survey_source(
                            survey_sources, s_no, sub_no,
                            document_id=doc_id, document_role=doc_role,
                            source_field="schedules[].survey_number",
                            raw_text=pair_raw or f"{s_no}/{sub_no}",
                        )

                # Plot & Flat
                p_no = sched.get("plot_no", "").strip()
                if p_no:
                    plot_numbers.add(p_no)
                fl_no = sched.get("flat_no", "").strip()
                if fl_no:
                    flat_numbers.add(fl_no)

                # TSLR (Ward / Block / Town Survey) - deterministic urban identity
                def _add_tslr(entry: Dict[str, Any]):
                    key = (entry.get("ward", ""), entry.get("block", ""), entry.get("survey_or_ts", ""), entry.get("subdiv", ""))
                    if not any((t.get("ward", ""), t.get("block", ""), t.get("survey_or_ts", ""), t.get("subdiv", "")) == key for t in tslr_entries):
                        tslr_entries.append(entry)

                if tslr_info.get("entries"):
                    for t_ent in tslr_info["entries"]:
                        t_new = dict(t_ent)
                        t_new["year"] = yr
                        t_new["document_id"] = item.get("document_id", "")
                        _add_tslr(t_new)
                else:
                    # Legacy behaviour (kept for parity) when NO Town Survey number is stated anywhere:
                    # table Ward/Block fields without a TS number fall back to the first schedule survey.
                    ward_raw = sched.get("ward_no", "").strip()
                    block_raw = sched.get("block_no", "").strip()
                    if ward_raw or block_raw:
                        w_code, _ = TSLRUrbanParser.normalize_ward_code(ward_raw)
                        b_code = TSLRUrbanParser.normalize_block_code(block_raw)
                        ward = w_code or ward_raw
                        block = b_code or block_raw
                        if not any(t["ward"] == ward and t["block"] == block for t in tslr_entries):
                            tslr_entries.append({
                                "ward": ward,
                                "block": block,
                                "survey_or_ts": deed_surveys[0][0] if deed_surveys else "",
                                "subdiv": deed_surveys[0][1] if deed_surveys else "",
                                "year": yr,
                                "era": "CURRENT",
                                "ts_source": "LEGACY_FIRST_SCHEDULE_SURVEY_UNVERIFIED",
                                "document_id": item.get("document_id", "")
                            })
                    # Ward + Block declared but no TS number: record the urban identity (no job is
                    # emitted by Track 0 without a TS number; Track 3 keeps legacy behaviour).
                    if tslr_info.get("ward_detected") and tslr_info.get("block"):
                        w_guess = TSLRUrbanParser.ward_from_village(sched.get("village", ""))
                        if not w_guess:
                            w_guess = TSLRUrbanParser.parse_text(sched.get("schedule_remarks_full", ""))["current"]["ward"]
                        if w_guess:
                            _add_tslr({
                                "ward": w_guess, "block": tslr_info["block"], "survey_or_ts": "", "subdiv": "",
                                "year": yr, "era": "CURRENT", "ts_source": "",
                                "document_id": item.get("document_id", "")
                            })

                # Schedule Remarks Deep Mining for Layout Surveys
                remarks = sched.get("schedule_remarks_full", "")
                if remarks or sched.get("village", ""):
                    # Look for Layout formation surveys (only keep if subdivision present)
                    layout_m = re.search(r'(?:மனை\s*பிரிவு|layout|நகர்)[\s\S]{0,100}?(?:புல\s*எண்கள்?|சர்வே\s*எண்கள்?|Survey\s*Nos?\.?)[\s\:\-]*([0-9\,\s\/\.\-மற்றும்and]+)', remarks, re.I)
                    if layout_m:
                        earliest_layout_year = min(earliest_layout_year, yr)
                        raw_s_list = layout_m.group(1)
                        for ls_s, ls_sub in cls.parse_survey_subdivision_string(raw_s_list):
                            layout_surveys.add((ls_s, ls_sub))
                            cls.note_survey_source(
                                survey_sources, ls_s, ls_sub,
                                document_id=item.get('document_id') or '',
                                document_role='root' if is_root_deed else 'parent',
                                source_field='layout_survey',
                                raw_text=f'{ls_s}/{ls_sub}' if ls_sub else str(ls_s),
                            )

            # Full remarks consumption across document_remarks + all schedule_remarks_full
            try:
                from remarks_intelligence import RemarksIntelligence
                rem_intel = RemarksIntelligence.extract_from_entry(d, own_doc_id=item.get("document_id") or "")
                explicit_ts_pairs = {
                    (str(t.get("survey_or_ts") or "").strip(), str(t.get("subdiv") or "").strip().upper())
                    for t in tslr_entries
                    if str(t.get("survey_or_ts") or "").strip()
                }
                for rs in rem_intel.get("surveys") or []:
                    rs_s = str(rs.get("survey") or "").strip()
                    rs_sub = str(rs.get("subdivision") or "").strip().upper()
                    if not rs_s or not rs_sub:
                        continue
                    if (rs_s, rs_sub) in explicit_ts_pairs:
                        continue
                    if (rs_s, rs_sub) in primary_surveys or (rs_s, rs_sub) in parent_surveys or (rs_s, rs_sub) in layout_surveys:
                        continue
                    remarks_surveys.add((rs_s, rs_sub))
                    cls.note_survey_source(
                        survey_sources, rs_s, rs_sub,
                        document_id=item.get("document_id") or "",
                        document_role="root" if is_root_deed else "parent",
                        source_field="remarks_full",
                        raw_text=str(rs.get("raw") or f"{rs_s}/{rs_sub}"),
                    )
            except Exception:
                pass

        # 3. Construct the Search Jobs
        search_jobs = []
        job_seq = 1

        # Portal spelling of a deed-written village is allowed (punctuation,
        # or the revenue name already written inside a Ward form). Never invent
        # a Ward form from a bare revenue name, and never add an unrelated village.
        original_villages = set(villages)
        try:
            from ec_print_download import expand_village_name_variants
            for original in list(original_villages):
                orig_src = (village_sources.get(original) or [{}])[0]
                for variant in expand_village_name_variants([original]):
                    spelling = {
                        "provenance": "portal_spelling_of_deed_village",
                        "deed_name": original,
                        "portal_option": variant,
                        "document_id": orig_src.get("document_id", ""),
                        "document_role": orig_src.get("document_role", ""),
                        "source_field": "portal_spelling",
                        "snippet": orig_src.get("snippet", original),
                    }
                    if variant not in villages:
                        villages.add(variant)
                        village_sources[variant] = [spelling]
                    elif variant != original and all(
                        s.get("provenance") == "portal_spelling_of_deed_village" for s in (village_sources.get(variant) or [])
                    ):
                        if spelling not in village_sources[variant]:
                            village_sources[variant].append(spelling)
        except Exception:
            pass

        # Prioritize ward-specific / urban village name if present in schedules
        ward_villages = [v for v in villages if "ward" in v.lower()]
        orig_wards = [v for v in ward_villages if v in original_villages]
        if orig_wards:
            primary_village = orig_wards[0]
        elif ward_villages:
            primary_village = ward_villages[0]
        elif original_villages:
            primary_village = sorted(original_villages)[-1]
        elif villages:
            primary_village = sorted(list(villages))[-1]
        else:
            primary_village = ""

        # t94u: EC search uses only the current/latest SRO. The portal automatically
        # includes linked predecessor offices; do not add them as separate search SROs.
        # Never emit a job or union query with a blank sro_name (the resolver treats
        # '' as unresolved and would pause every track).
        search_sro_info = cls.select_search_sro(sros_by_era, timeline)
        named = str((search_sro_info or {}).get("sro_name") or "").strip()
        if named:
            search_sro_list = [search_sro_info]
        else:
            search_sro_list = [s for s in (sros_by_era or []) if str(s.get("sro_name") or "").strip()]
        plan_blockers: List[Dict[str, Any]] = []
        if not search_sro_list:
            plan_blockers.append({
                "type": "UNKNOWN_SEARCH_SRO",
                "deed_sro": "",
                "reason": (
                    "No deed-sourced or portal-confirmed PR SRO is available for the EC search. "
                    "The document-wise PDF header did not name an office, and the PR fetch did not confirm one. "
                    "A blank SRO will not be submitted to the portal resolver."
                ),
            })
            # Keep a placeholder so TSLR / survey jobs can still be planned; execution
            # is blocked by UNKNOWN_SEARCH_SRO and the orchestrator will not resolve ''.
            floor_yr = int(cls.system_start_date().split("-")[-1] or 1990)
            search_sro_list = [{"sro_name": "", "first_seen_year": floor_yr, "last_seen_year": current_year}]
        predecessor_sros_not_searched = [
            s for s in sros_by_era
            if s.get("sro_name") and s.get("sro_name") != (search_sro_info or {}).get("sro_name")
        ]

        # --- TRACK 0: URBAN WARD / BLOCK / TSLR SEARCH (Priority 0) ---
        # Disabled by default (ENABLE_WARD_BLOCK_EC_SEARCH / AI_LEGAL_ENABLE_WARD_BLOCK_EC).
        # Survey-wise MASTER / PRIMARY tracks cover the scrutiny path without Ward/Block captchas.
        if tslr_entries and ward_block_ec_search_enabled():
            for t_entry in tslr_entries:
                if t_entry.get("era", "CURRENT") != "CURRENT":
                    continue  # historical (old) TS numbers and ambiguous ward readings -> Track 3
                ward = t_entry.get("ward", "").strip()
                block = t_entry.get("block", "").strip()
                ts_no = t_entry.get("survey_or_ts", "").strip()
                ts_sub = t_entry.get("subdiv", "").strip()

                if ward and ts_no:
                    current_sro = (search_sro_list[0]["sro_name"] if search_sro_list else "")
                    search_jobs.append({
                        "job_id": f"JOB_{job_seq:02d}_TSLR_W{ward}_B{block}_TS{ts_no}",
                        "priority": 0,
                        "track": SearchTrack.URBAN_TSLR,
                        "sro_name": current_sro,
                        "village_name": primary_village,
                        "village_type": "REGISTRATION",
                        "search_mode": "WARD_BLOCK_WISE",
                        "ward_no": ward,
                        "block_no": block,
                        "survey_no": ts_no,
                        "subdivision_no": ts_sub,
                        "date_start": cls.system_start_date(),
                        "date_end": search_end_date_str,
                        "ts_source": t_entry.get("ts_source", ""),
                        "ward_source": t_entry.get("ward_source", ""),
                        "rationale": f"Municipal Corporation Town Survey (TSLR) search across Ward {ward}, Block {block}, T.S. {ts_no} ({cls.system_start_date()} to {search_end_date_str})."
                    })
                    job_seq += 1
        elif tslr_entries:
            # Product default: no Ward/Block Wise EC. Fold Town Survey (T.S.) numbers into
            # the same village Survey Wise harvest so they ride MASTER / COUNT_FIRST_UNION.
            folded = 0
            for t_entry in tslr_entries:
                ts_no = str(t_entry.get("survey_or_ts") or "").strip()
                ts_sub = str(t_entry.get("subdiv") or "").strip()
                if not ts_no:
                    continue
                if ts_sub:
                    pair = (ts_no, ts_sub)
                    if pair not in primary_surveys and pair not in parent_surveys:
                        primary_surveys.add(pair)
                        folded += 1
                        cls.note_survey_source(
                            survey_sources, ts_no, ts_sub,
                            document_id="", document_role="tslr_folded",
                            source_field="tslr.survey_or_ts",
                            raw_text=f"T.S. {ts_no}/{ts_sub}",
                        )
                else:
                    bare = (ts_no, "")
                    if bare not in bare_surveys:
                        bare_surveys.add(bare)
                        folded += 1
                        cls.note_survey_source(
                            survey_sources, ts_no, "",
                            document_id="", document_role="tslr_folded",
                            source_field="tslr.survey_or_ts",
                            raw_text=f"T.S. {ts_no}",
                        )
            plan_blockers.append({
                "type": "WARD_BLOCK_EC_DISABLED",
                "reason": (
                    "Ward/Block (TSLR) EC search is disabled. Town Survey (T.S.) numbers were "
                    "folded into the same-village Survey Wise search "
                    f"({folded} T.S. row(s) added). Set AI_LEGAL_ENABLE_WARD_BLOCK_EC=1 to "
                    "re-enable separate WARD_BLOCK_WISE jobs."
                ),
                "tslr_entries_count": len(tslr_entries),
                "ts_folded_into_survey_wise": folded,
            })

        # --- MASTER TRACK 0: COMPREHENSIVE MULTI-VILLAGE SRO BATCH ---
        # SRO-first grouping, all deed villages matched & expanded,
        # batched in groups of up to 3 villages, populated strictly with deed-reflected survey pairs.
        primary_clean_surveys = sorted([(s, sub) for s, sub in primary_surveys if sub])
        parent_clean_surveys = sorted([(s, sub) for s, sub in parent_surveys if sub and (s, sub) not in primary_surveys])

        for sro_info in search_sro_list:
            sro_name = sro_info["sro_name"]
            
            # Primary Plot Parcels (EC floor to yesterday)
            if primary_clean_surveys:
                search_jobs.append({
                    "job_id": f"JOB_{job_seq:02d}_MASTER_SRO_PRIMARY_{sro_name.replace(' ', '_')}",
                    "priority": 0,
                    "track": "MASTER_SRO_BATCH",
                    "sro_name": sro_name,
                    "deed_villages": list(villages),
                    "surveys": primary_clean_surveys,
                    "date_start": cls.system_start_date(),
                    "date_end": search_end_date_str,
                    "search_mode": "SURVEY_WISE",
                    "rationale": f"Comprehensive multi-village primary plot survey search in {sro_name} ({cls.system_start_date()} to {search_end_date_str})."
                })
                job_seq += 1

            # Parent Lineage Parcels (1975 to Pre-subdivision cutoff date)
            if parent_clean_surveys:
                parent_years = [item["year"] for item in timeline if item["year"] < max_timeline_yr]
                parent_cutoff_year = max(parent_years) if parent_years else 1983
                parent_end_date = f"31-Dec-{parent_cutoff_year}"
                search_jobs.append({
                    "job_id": f"JOB_{job_seq:02d}_MASTER_SRO_PARENT_{sro_name.replace(' ', '_')}",
                    "priority": 0,
                    "track": "MASTER_SRO_BATCH",
                    "sro_name": sro_name,
                    "deed_villages": list(villages),
                    "surveys": parent_clean_surveys,
                    "date_start": cls.system_start_date(),
                    "date_end": parent_end_date,
                    "search_mode": "SURVEY_WISE",
                    "rationale": f"Comprehensive multi-village parent lineage survey search in {sro_name} before subdivision ({cls.system_start_date()} to {parent_end_date})."
                })
                job_seq += 1

        # --- TRACK 1: PRIMARY PLOT SURVEY (EC floor to yesterday) ---
        for s_no, sub_no in sorted(primary_surveys):
            if not sub_no:
                continue
            # For each SRO in history
            for sro_info in search_sro_list:
                sro_name = sro_info["sro_name"]
                
                # Determine date window for this SRO with ±1 year buffer
                if len(sros_by_era) <= 1:
                    dt_start = cls.system_start_date()
                    dt_end = current_date_str
                else:
                    # Earlier SRO gets 1975 up to transition + 1
                    # Later SRO gets transition - 1 up to today
                    is_earliest = (sro_info["first_seen_year"] == min(s["first_seen_year"] for s in sros_by_era))
                    is_latest = (sro_info["last_seen_year"] == max(s["last_seen_year"] for s in sros_by_era))
                    
                    if is_earliest:
                        dt_start = cls.system_start_date()
                        dt_end = f"31-Dec-{sro_info['last_seen_year'] + 1}"
                    elif is_latest:
                        dt_start = f"01-Jan-{sro_info['first_seen_year'] - 1}"
                        dt_end = current_date_str
                    else:
                        dt_start = f"01-Jan-{sro_info['first_seen_year'] - 1}"
                        dt_end = f"31-Dec-{sro_info['last_seen_year'] + 1}"

                search_jobs.append({
                    "job_id": f"JOB_{job_seq:02d}_PRIMARY_SF_{s_no}_{sub_no}",
                    "priority": 1,
                    "track": SearchTrack.PRIMARY_SURVEY,
                    "sro_name": sro_name,
                    "village_name": primary_village,
                    "village_type": "REGISTRATION",
                    "search_mode": "SURVEY_WISE",
                    "survey_no": s_no,
                    "subdivision_no": sub_no,
                    "date_start": dt_start,
                    "date_end": dt_end,
                    "rationale": f"Primary plot parcel trace on Survey {s_no}/{sub_no} covering active jurisdiction ({dt_start} to {dt_end})."
                })
                job_seq += 1

        # --- TRACK 2: PARENT SURVEY PRE-SUBDIVISION (1975 to Earliest Subdivision Year) ---
        subdiv_cutoff_year = min(earliest_subdivision_year, current_year)
        if subdiv_cutoff_year > 1975:
            cutoff_date_str = f"31-Dec-{subdiv_cutoff_year}"
            for ps_no, psub_no in sorted(parent_surveys):
                if not psub_no:
                    continue
                # Search primarily in the Mother / Earliest SRO
                mother_sro = (search_sro_list[0]["sro_name"] if search_sro_list else "")
                search_jobs.append({
                    "job_id": f"JOB_{job_seq:02d}_PARENT_SF_{ps_no}_{psub_no or 'ALL'}",
                    "priority": 2,
                    "track": SearchTrack.PARENT_SURVEY,
                    "sro_name": mother_sro,
                    "village_name": primary_village,
                    "village_type": "REGISTRATION",
                    "search_mode": "SURVEY_WISE",
                    "survey_no": ps_no,
                    "subdivision_no": psub_no,
                    "date_start": cls.system_start_date(),
                    "date_end": cutoff_date_str,
                    "rationale": f"Parent land verification on Survey {ps_no}/{psub_no or '*'} before subdivision ({cls.system_start_date()} to {cutoff_date_str})."
                })
                job_seq += 1

        # --- TRACK 3: URBAN WARD / BLOCK / TSLR (if municipal conversion detected) ---
        if tslr_entries and ward_block_ec_search_enabled():
            for t_entry in tslr_entries:
                ward = t_entry.get("ward", "")
                block = t_entry.get("block", "")
                ts_no = t_entry.get("survey_or_ts", "")
                ts_sub = t_entry.get("subdiv", "")
                ts_yr = t_entry.get("year", 2000)

                if any(j.get("search_mode") == "WARD_BLOCK_WISE" and j.get("ward_no") == ward and j.get("survey_no") == ts_no for j in search_jobs):
                    continue

                ts_start_date = f"01-Jan-{max(1975, ts_yr - 5)}"
                current_sro = (search_sro_list[0]["sro_name"] if search_sro_list else "")

                search_jobs.append({
                    "job_id": f"JOB_{job_seq:02d}_TSLR_W{ward}_B{block}_TS{ts_no}",
                    "priority": 3,
                    "track": SearchTrack.URBAN_TSLR,
                    "sro_name": current_sro,
                    "village_name": primary_village,
                    "village_type": "REGISTRATION",
                    "search_mode": "WARD_BLOCK_WISE",
                    "ward_no": ward,
                    "block_no": block,
                    "survey_no": ts_no,
                    "subdivision_no": ts_sub,
                    "date_start": ts_start_date,
                    "date_end": search_end_date_str,
                    "era": t_entry.get("era", "CURRENT"),
                    "ts_source": t_entry.get("ts_source", ""),
                    "ward_source": t_entry.get("ward_source", ""),
                    "rationale": f"Municipal Corporation Town Survey (TSLR) search across Ward {ward}, Block {block}, T.S. {ts_no}/{ts_sub} ({ts_start_date} to {search_end_date_str})."
                })
                job_seq += 1

        # --- TRACK 4: AUXILIARY LAYOUT SURVEYS (Pre-layout era) ---
        if layout_surveys and earliest_layout_year > 1975:
            layout_end_date = f"31-Dec-{earliest_layout_year}"
            mother_sro = (search_sro_list[0]["sro_name"] if search_sro_list else "")
            for ls_no, lsub_no in sorted(layout_surveys):
                # Only search auxiliary surveys that are not already in primary
                if not any(p[0] == ls_no for p in primary_surveys):
                    search_jobs.append({
                        "job_id": f"JOB_{job_seq:02d}_LAYOUT_AUX_{ls_no}_{lsub_no or 'ALL'}",
                        "priority": 4,
                        "track": SearchTrack.LAYOUT_AUXILIARY,
                        "sro_name": mother_sro,
                        "village_name": primary_village,
                        "village_type": "REGISTRATION",
                        "search_mode": "SURVEY_WISE",
                        "survey_no": ls_no,
                        "subdivision_no": lsub_no,
                        "date_start": cls.system_start_date(),
                        "date_end": layout_end_date,
                        "rationale": f"Pre-layout promoter land encumbrance check on auxiliary layout survey {ls_no}/{lsub_no or '*'} ({cls.system_start_date()} to {layout_end_date})."
                    })
                    job_seq += 1

        # --- COUNT-FIRST UNION QUERIES (one combined EC search per SRO) ---
        # ALL survey / subdivision numbers (root + every PR deed + layout + bare surveys) and ALL
        # villages go into ONE query per SRO, EC floor to yesterday. The orchestrator counts it first
        # and halves the period only while the count exceeds the record threshold. Villages are
        # grouped 3 per query later (after portal village matching).
        # Search rows are ONLY survey/subdivision pairs that appear verbatim on a
        # harvested deed. Do not invent ancestors (173/2H must not add 173/2 or 173
        # unless those strings themselves appear on a deed).
        harvested_pairs = sorted(
            set(primary_surveys) | set(parent_surveys) | set(layout_surveys) | set(remarks_surveys) | set(bare_surveys)
        )
        survey_meta = cls.survey_meta_from_sources(survey_sources, harvested_pairs)
        union_pairs = list(harvested_pairs)
        hierarchy_expanded = []  # disabled for search rows; kept empty for plan compatibility
        union_queries = []
        if union_pairs:
            for uq_idx, sro_info in enumerate(search_sro_list, start=1):
                sro_name = sro_info["sro_name"]
                uq_sro_id = str(
                    sro_info.get("sro_id")
                    or cls._lookup_official_sro_id(sro_name)
                    or ""
                ).strip()
                if uq_sro_id and not sro_info.get("sro_id"):
                    sro_info["sro_id"] = uq_sro_id
                rationale = (
                    f"Count-first combined search: every verbatim deed survey and village "
                    f"in the current SRO {sro_name or '(unspecified)'}, {cls.system_start_date()} to {search_end_date_str}. "
                    f"Predecessor offices are not searched separately; the portal includes linked old SROs. "
                    f"Hierarchy expansion is not applied to search rows."
                )
                uq_entry: Dict[str, Any] = {
                    "query_id": f"UQ_{uq_idx:02d}_{sro_name.replace(' ', '_') or 'SRO'}",
                    "track": "COUNT_FIRST_UNION",
                    "sro_name": sro_name,
                    "deed_villages": sorted(villages),
                    "village_meta": cls.named_meta(village_sources, villages, kind="village"),
                    "sro_meta": cls.named_meta(sro_sources, [sro_name] if sro_name else [], kind="sro"),
                    "unsourced_villages": unsourced_villages,
                    "unsourced_sros": unsourced_sros,
                    "surveys": [[a, b] for a, b in union_pairs],
                    "survey_meta": survey_meta,
                    "date_start": cls.system_start_date(),
                    "date_end": search_end_date_str,
                    "search_mode": "SURVEY_WISE",
                    "rationale": rationale,
                }
                if uq_sro_id:
                    uq_entry["sro_id"] = uq_sro_id
                union_queries.append(uq_entry)

        plan = {
            "created_at": datetime.now().isoformat(),
            "target_deeds_analyzed": len(deeds),
            "timeline": timeline,
            "harvested_envelope": {
                "sros_by_era": sros_by_era,
                "search_sro": (search_sro_list[0] if search_sro_list else {"sro_name": ""}),
                "sro_search_policy": "current_latest_only",
                "predecessor_sros_not_searched": predecessor_sros_not_searched,
                "villages": list(villages),
                "village_meta": cls.named_meta(village_sources, villages, kind="village"),
                "sro_meta": cls.named_meta(sro_sources, [s["sro_name"] for s in sros_by_era], kind="sro"),
                "unsourced_villages": unsourced_villages,
                "unsourced_sros": unsourced_sros,
                "primary_surveys": [f"{s}/{sub}" if sub else s for s, sub in sorted(primary_surveys)],
                "parent_surveys": [f"{s}/{sub}" if sub else s for s, sub in sorted(parent_surveys)],
                "layout_surveys": [f"{s}/{sub}" if sub else s for s, sub in sorted(layout_surveys)],
                "remarks_surveys": [f"{s}/{sub}" if sub else s for s, sub in sorted(remarks_surveys)],
                "bare_surveys": sorted(s for s, _ in bare_surveys),
                "survey_meta": survey_meta,
                "hierarchy_expanded_surveys": [
                    (f"{m['survey']}/{m['subdivision']}" if m["subdivision"] else m["survey"])
                    for m in hierarchy_expanded
                ],
                "plot_numbers": list(plot_numbers),
                "flat_numbers": list(flat_numbers),
                "tslr_entries": tslr_entries,
                "earliest_subdivision_year": earliest_subdivision_year,
                "earliest_layout_year": earliest_layout_year
            },
            "total_search_jobs": len(search_jobs),
            "search_jobs": search_jobs,
            "union_queries": union_queries,
            "audit_blockers": plan_blockers,
        }
        if plan_blockers:
            plan["audit_status"] = "INCOMPLETE_UNRESOLVED_PARCEL"

        return plan
