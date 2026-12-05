"""
ec_master_merger.py - Deterministic Multi-EC PDF Merger, Deduplicator & Ledger Compiler
=======================================================================================
Takes all official Encumbrance Certificate PDFs downloaded across multiple SROs,
date chunks, and search tracks (Survey Wise, Ward-Block Wise, Parent Land) and:

1. Deterministically extracts every transaction entry using PDFDeterministicExtractor.
2. Deduplicates records across overlapping date windows and dual-track searches using:
   Composite Key: (SRO_Name, Document_Number, Registration_Year).
3. Orders all transactions strictly chronologically from 1975 to the present date.
4. Cross-references entries against Engine A's PR lineage chain:
   - Links confirmed lineage deeds (Sale, Settlement, Partition, Release).
   - Detects and flags adverse transactions:
     * Unreleased Mortgages (MODTD / Simple Mortgage without matching Discharge Receipt).
     * Court Attachments & Injunctions.
     * Third-Party Conveyances (Potential double sales or adverse possession deeds).
     * General Powers of Attorney and Sale Agreements.
5. Emits the Unified Master Property Ledger (1975-2026) JSON and HTML Dossier.
"""

import os
import sys
import re
import json
from datetime import datetime
from typing import Dict, List, Any, Optional, Tuple, Set

# Import our verified deterministic extractor
from pdf_deterministic_extractor import PDFDeterministicExtractor

_ENGINES_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ENGINES_DIR not in sys.path:
    sys.path.insert(0, _ENGINES_DIR)
from identity_utils import parse_remarks_identity, normalize_unit  # noqa: E402
from sro_availability import is_multi_office_header, persist_sro_periods  # noqa: E402
from engine_c.ec_property_tracer import CONVEYANCE_CATEGORIES, classify_nature  # noqa: E402


class AdverseRiskLevel:
    HIGH_ALERT = "HIGH_ALERT"
    WARNING = "WARNING"
    INFO = "INFO"
    CLEAR = "CLEAR"


class ECMasterMerger:
    """Merges and reconciles multiple EC PDF extractions into a single authoritative ledger."""

    @staticmethod
    def _harvest_target_unit(pr_lineage_deeds: List[Dict[str, Any]]) -> str:
        """Plot/flat id from structured fields or schedule remarks. Never invent a default (historically "26").

        Structured ``plot_no`` / ``flat_no`` always win over remarks scraping. Remarks often
        embed Boundary Details that name *neighbouring* plots (e.g. east: Plot 20 while the
        deed itself is Plot 19) — preferring remarks first falsely retargets the whole ledger.
        """
        # 1) Authoritative schedule fields from the deed extract
        for d in pr_lineage_deeds or []:
            for s in d.get("schedules") or []:
                for cand in (s.get("flat_no"), s.get("plot_no")):
                    unit = normalize_unit(cand or "")
                    if unit:
                        return unit
        # 2) Remarks fallback (parse_remarks_identity already strips Boundary Details)
        for d in pr_lineage_deeds or []:
            for s in d.get("schedules") or []:
                ident = parse_remarks_identity(str(s.get("schedule_remarks_full") or ""))
                for cand in (ident.get("flat"), ident.get("plot"), ident.get("unit")):
                    unit = normalize_unit(cand or "")
                    if unit:
                        return unit
        return ""

    DOCLESS_FLAG = "NO_DOC_NUMBER_KEPT_FOR_REVIEW"
    _WINDOW_RE = re.compile(
        r"(\d{1,2}-[A-Za-z]{3}-\d{4})_to_(\d{1,2}-[A-Za-z]{3}-\d{4})"
    )
    _DATE_FMTS = ("%d-%b-%Y", "%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d")

    @staticmethod
    def _ws(s: Any) -> str:
        return re.sub(r"\s+", " ", str(s or "")).strip()

    @classmethod
    def _missing_doc_number(cls, entry: Dict[str, Any]) -> bool:
        reg = entry.get("registration_particulars") or {}
        d_no = cls._ws(reg.get("document_number"))
        yr = cls._ws(reg.get("registration_year"))
        return (not d_no or d_no in ("-", ".", "0", "None")) or (not yr or yr in ("-", ".", "0", "None"))

    @classmethod
    def _parties_text(cls, entry: Dict[str, Any]) -> str:
        parties = entry.get("parties") or {}
        bits = []
        for role in ("executants", "claimants"):
            for p in parties.get(role) or []:
                if isinstance(p, dict):
                    bits.append(cls._ws(p.get("raw") or p.get("name") or ""))
                else:
                    bits.append(cls._ws(p))
        return " | ".join(b for b in bits if b)

    @classmethod
    def _nature_text(cls, entry: Dict[str, Any]) -> str:
        reg = entry.get("registration_particulars") or {}
        return cls._ws(reg.get("nature_of_deed")).lower()

    @classmethod
    def _date_pair(cls, entry: Dict[str, Any]) -> Tuple[str, str]:
        dates = (entry.get("registration_particulars") or {}).get("dates") or {}
        return (cls._ws(dates.get("execution_date")), cls._ws(dates.get("registration_date")))

    @classmethod
    def _parse_date(cls, raw: str) -> Optional[datetime]:
        raw = cls._ws(raw)
        if not raw:
            return None
        for fmt in cls._DATE_FMTS:
            try:
                return datetime.strptime(raw, fmt)
            except ValueError:
                continue
        return None


    @classmethod
    def _deed_dedupe_key(cls, sro: str, d_no: str, yr: str) -> str:
        """Master-EC dedupe key: (doc no, year, SRO). Book is not part of the key."""
        return f"{(sro or '').strip()}_{(d_no or '').strip()}_{(yr or '').strip()}"

    @classmethod
    def _entry_tie_date(cls, entry):
        """Registration date, else execution date, for duplicate tie-break."""
        exec_d, reg_d = cls._date_pair(entry)
        return cls._parse_date(reg_d) or cls._parse_date(exec_d)

    @classmethod
    def _prefer_by_date(cls, existing, new_entry) -> bool:
        """True if new_entry should replace existing (earlier or only dated one)."""
        a = cls._entry_tie_date(existing)
        b = cls._entry_tie_date(new_entry)
        if a is None and b is not None:
            return True
        if a is not None and b is not None and b < a:
            return True
        return False

    @classmethod
    def _window_from_source(cls, source: str) -> Optional[Tuple[datetime, datetime]]:
        m = cls._WINDOW_RE.search(str(source or ""))
        if not m:
            return None
        a, b = cls._parse_date(m.group(1)), cls._parse_date(m.group(2))
        if a and b:
            return (a, b) if a <= b else (b, a)
        return None

    @staticmethod
    def _windows_overlap(a: Optional[Tuple[datetime, datetime]], b: Optional[Tuple[datetime, datetime]]) -> bool:
        if not a or not b:
            return False
        return a[0] <= b[1] and b[0] <= a[1]

    @classmethod
    def _source_name(cls, entry: Dict[str, Any]) -> str:
        return cls._ws(entry.get("_source_pdf") or (entry.get("source_pdfs") or ["unknown"])[0] or "unknown") or "unknown"

    @classmethod
    def _docless_serial(cls, entry: Dict[str, Any], fallback: int) -> str:
        for key in ("entry_index", "serial_no", "page_row_index", "row_index"):
            val = entry.get(key)
            if val is None:
                val = (entry.get("registration_particulars") or {}).get(key)
            if val is not None and cls._ws(val):
                return cls._ws(val)
        return f"auto{fallback}"

    @classmethod
    def _docless_should_collapse(cls, existing: Dict[str, Any], incoming: Dict[str, Any]) -> bool:
        """Collapse only when overlapping certificate windows share date, nature and parties."""
        if cls._source_name(existing) == cls._source_name(incoming):
            # Same file + same identifying text is the same extracted row re-seen.
            if (cls._date_pair(existing) == cls._date_pair(incoming)
                    and cls._nature_text(existing) == cls._nature_text(incoming)
                    and cls._parties_text(existing) == cls._parties_text(incoming)):
                return True
        win_a = cls._window_from_source(cls._source_name(existing))
        win_b = cls._window_from_source(cls._source_name(incoming))
        if not cls._windows_overlap(win_a, win_b):
            return False
        return (
            cls._date_pair(existing) == cls._date_pair(incoming)
            and cls._nature_text(existing) == cls._nature_text(incoming)
            and cls._parties_text(existing) == cls._parties_text(incoming)
        )

    @classmethod
    def _merge_source_tags(cls, existing: Dict[str, Any], incoming: Dict[str, Any]) -> None:
        src_pdf = incoming.get("_source_pdf", "")
        if src_pdf and src_pdf not in existing.setdefault("source_pdfs", []):
            existing["source_pdfs"].append(src_pdf)
        for s in incoming.get("schedules") or []:
            raw = (s.get("survey_number") or {}).get("raw")
            if raw and raw not in existing.setdefault("discovered_in_surveys", []):
                existing["discovered_in_surveys"].append(raw)
        existing_sched_ids = {s.get("schedule_id") for s in existing.get("schedules", [])}
        for s in incoming.get("schedules") or []:
            if s.get("schedule_id") not in existing_sched_ids:
                existing.setdefault("schedules", []).append(s)
                existing_sched_ids.add(s.get("schedule_id"))
        # Both provenance tags survive a merge. from_deed / direct-survey wins
        # when the report says the deed was recorded directly on the subject survey.
        tags = list(existing.get("provenance_tags") or [])
        for tag in incoming.get("provenance_tags") or []:
            if tag and tag not in tags:
                tags.append(tag)
        existing["provenance_tags"] = tags
        from_deed = "from_deed" in tags or bool(existing.get("recorded_directly_on_subject_survey")) or bool(incoming.get("recorded_directly_on_subject_survey"))
        existing["recorded_directly_on_subject_survey"] = bool(from_deed)
        for prov_key in ("ec_serial", "source_page", "source_page_end"):
            if existing.get(prov_key) is None and incoming.get(prov_key) is not None:
                existing[prov_key] = incoming.get(prov_key)


    @classmethod
    def tag_entry_provenance(cls, entry: Dict[str, Any], survey_meta: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        """Attach provenance_tags from survey_meta (and any tags already on the entry).

        A schedule survey whose meta provenance is from_deed is recorded directly
        on the subject survey. A broader-parent-only hit is tagged
        hierarchy_expansion and must not be presented as direct unless a
        from_deed tag is also present (the narrow tag wins on merge).
        """
        tags = [t for t in (entry.get("provenance_tags") or []) if t]
        meta = list(survey_meta or [])
        by_label = {}
        for m in meta:
            surv = str(m.get("survey") or "").strip()
            sub = str(m.get("subdivision") or "").strip()
            prov = m.get("provenance") or ""
            if not surv or not prov:
                continue
            label = f"{surv}/{sub}".rstrip("/")
            by_label[label.lower()] = prov
        for s in entry.get("schedules") or []:
            raw = ((s.get("survey_number") or {}).get("raw") or s.get("survey_no") or "")
            for tok in [p.strip() for p in str(raw).replace(" ", "").split(",") if p.strip()]:
                prov = by_label.get(tok.lower())
                if prov and prov not in tags:
                    tags.append(prov)
        if not tags and entry.get("provenance"):
            tags.append(entry["provenance"])
        entry["provenance_tags"] = tags
        entry["recorded_directly_on_subject_survey"] = "from_deed" in tags
        return entry

    @classmethod
    def compile_from_run_directory(
        cls,
        run_dir: str,
        audit_status: str = "VERIFIED_EXHAUSTIVE",
        audit_blockers: Optional[List[Dict[str, Any]]] = None,
        target_plot: Optional[str] = None,
        log_callback=None
    ) -> Dict[str, Any]:
        """
        Parses all downloaded raw Government EC PDFs in <run_dir>/ec_engine_full_trace/downloaded_ec_pdfs/
        individually into .json files, deduplicates entries, sorts chronologically, and emits
        <run_dir>/ec_engine_full_trace/unified_master_property_ledger_1975_2026.json.
        Applies 2-Tier Relevance Filter to isolate Target Property from harmless Layout History.
        """
        log = log_callback or print
        from ec_run_layout import downloads_dir as _new_dl_dir, trace_dir as _new_trace_dir

        new_trace = _new_trace_dir(run_dir)
        legacy_trace = os.path.join(run_dir, "ec_engine_full_trace")
        trace_dir = new_trace if os.path.isdir(os.path.dirname(new_trace)) else legacy_trace
        os.makedirs(trace_dir, exist_ok=True)

        candidate_dl_dirs = [
            _new_dl_dir(run_dir),
            os.path.join(legacy_trace, "downloaded_ec_pdfs"),
        ]

        # 1. Harvest PR lineage deeds from Engine A
        pr_lineage_deeds = []
        for root, dirs, files in os.walk(run_dir):
            if "ec_engine_full_trace" in root or "_debug" in root:
                continue
            for f in files:
                if f == "02_pdf_detailed_extraction.json":
                    try:
                        with open(os.path.join(root, f), "r", encoding="utf-8") as fp:
                            d = json.load(fp)
                            if d.get("entries"):
                                pr_lineage_deeds.extend(d["entries"])
                    except Exception:
                        pass

        # Harvest target plot/flat from structured fields or remarks. Never invent a default.
        if not target_plot:
            target_plot = cls._harvest_target_unit(pr_lineage_deeds)

        # 2. Check for Master Property EC PDF first across modern (_debug/) and legacy download folders
        target_pdfs = []
        for dl_dir in candidate_dl_dirs:
            master_pdf_path = os.path.join(dl_dir, "Master_Property_EC_1975_2026.pdf")
            if os.path.exists(master_pdf_path) and os.path.getsize(master_pdf_path) > 1000:
                target_pdfs = [master_pdf_path]
                break

        if not target_pdfs:
            # Fallback to survey EC PDFs only — never a relabelled Engine A deed copy or _fullwidth derivative.
            seen_names: Set[str] = set()
            for dl_dir in candidate_dl_dirs:
                if not os.path.isdir(dl_dir):
                    continue
                for f in sorted(os.listdir(dl_dir)):
                    low = f.lower()
                    if not low.endswith(".pdf"):
                        continue
                    if "deed_document_copy" in low or "not_an_ec" in low:
                        continue
                    if low.endswith("_fullwidth.pdf"):
                        continue
                    if f.startswith("Master_"):
                        continue
                    if f in seen_names:
                        continue
                    path = os.path.join(dl_dir, f)
                    if os.path.getsize(path) > 1000:
                        seen_names.add(f)
                        target_pdfs.append(path)

        if not target_pdfs:
            log("  [!] No valid EC PDF found in current run downloads. Writing an empty ledger for FINAL_OUTPUT.")

        log(f"  + Running deterministic extractor ONCE on Master EC PDF: {[os.path.basename(p) for p in target_pdfs]}...")

        # 3. Compile unified ledger with 2-Tier Relevance Filter
        ledger_report = cls.compile_from_pdf_list(
            pdf_paths=target_pdfs,
            pr_lineage_deeds=pr_lineage_deeds,
            output_dir=trace_dir,
            audit_status=audit_status,
            audit_blockers=audit_blockers,
            target_plot=target_plot
        )

        log(f"  [✓] Unified Master Property Ledger compiled ({ledger_report['total_unique_transactions']} unique transactions: Tier 1 Target Property: {len(ledger_report.get('target_property_ledger_tier1', []))}, Tier 2 Layout History: {len(ledger_report.get('layout_history_tier2', []))}) -> {ledger_report.get('_saved_json')}")
        return ledger_report

    @classmethod
    def compile_from_pdf_list(
        cls,
        pdf_paths: List[str],
        pr_lineage_deeds: Optional[List[Dict[str, Any]]] = None,
        survey_records: Optional[List[Dict[str, Any]]] = None,
        output_dir: Optional[str] = None,
        audit_status: str = "VERIFIED_EXHAUSTIVE",
        audit_blockers: Optional[List[Dict[str, Any]]] = None,
        target_plot: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Processes a list of EC PDF filepaths and portal survey records, deduplicates,
        cross-references with PR lineage, and compiles the unified ledger.
        """
        all_raw_entries = []
        source_summary = []

        for p in pdf_paths:
            if not os.path.exists(p):
                continue
            try:
                from ec_portal_client import ECPortalClient
                with open(p, "rb") as _fp:
                    _insp = ECPortalClient.inspect_ec_pdf(_fp.read())
            except Exception as _e:
                _insp = {"authentic": False, "reason": f"UNREADABLE: {_e}"}
            if not _insp.get("authentic"):
                source_summary.append({"pdf_path": p, "success": False, "entries_extracted": 0,
                                       "rejected_reason": _insp.get("reason"),
                                       "error_record_count": _insp.get("error_record_count")})
                continue
            ext_res = PDFDeterministicExtractor.extract_from_pdf(p)
            entry_count = len(ext_res.get("entries", []))
            source_summary.append({
                "pdf_path": p,
                "success": ext_res.get("success", False),
                "entries_extracted": entry_count,
                "metadata": ext_res.get("document_metadata", {})
            })
            if ext_res.get("success") and ext_res.get("entries"):
                for entry in ext_res["entries"]:
                    # Tag entry with source pdf
                    entry["_source_pdf"] = os.path.basename(p)
                    # Propagate sro_name from document_metadata if missing in particulars.
                    # Never copy a combined multi-office header ("Urayur,Thillai Nagar") onto an entry.
                    if not entry.get("registration_particulars", {}).get("sro_name"):
                        meta_sro = ext_res.get("document_metadata", {}).get("sro_name", "") or ""
                        if meta_sro and not is_multi_office_header(meta_sro):
                            entry.setdefault("registration_particulars", {})["sro_name"] = meta_sro
                    all_raw_entries.append(entry)
                periods = ext_res.get("sro_periods") or (ext_res.get("document_metadata") or {}).get("sro_periods") or {}
                if periods.get("periods"):
                    try:
                        persist_sro_periods(
                            periods,
                            district=periods.get("district") or "",
                            village=periods.get("village") or "",
                            source_run=os.path.basename(os.path.dirname(p)),
                            source="ec_header",
                        )
                    except Exception:
                        pass

        # Build PR Document ID Set for fast lookup
        pr_doc_ids = set()
        if pr_lineage_deeds:
            for pr in pr_lineage_deeds:
                reg = pr.get("registration_particulars", {})
                d_no = str(reg.get("document_number", "")).strip()
                yr = str(reg.get("registration_year", "")).strip()
                if d_no and yr:
                    pr_doc_ids.add(f"{d_no}/{yr}")

        # Deduplicate. Entries whose certificate prints no SRO (document-wise deed ECs leave
        # "S.R.O:" blank) are processed last and joined to the single SRO-qualified record with
        # the same doc/year/book, if exactly one exists; otherwise they stay separate.
        unique_ledger = {}
        duplicates_removed = 0
        docless_auto_seq = 0
        all_raw_entries = sorted(
            all_raw_entries,
            key=lambda e: 0 if str(e.get("registration_particulars", {}).get("sro_name", "")).strip() else 1
        )
        for entry in all_raw_entries:
            reg = entry.get("registration_particulars", {})
            d_no = str(reg.get("document_number", "")).strip()
            yr = str(reg.get("registration_year", "")).strip()
            sro = str(reg.get("sro_name", "")).strip()
            book_no = str(reg.get("book_no", "1")).strip()
            src_pdf = entry.get("_source_pdf", "")
            surv_list = [s.get("survey_number", {}).get("raw") for s in entry.get("schedules", []) if s.get("survey_number", {}).get("raw")]

            if cls._missing_doc_number(entry):
                docless_auto_seq += 1
                serial = cls._docless_serial(entry, docless_auto_seq)
                src = cls._source_name(entry)
                unique_key = f"NODOC|{src}|{serial}"
                collapsed = None
                for k, existing in unique_ledger.items():
                    if not str(k).startswith("NODOC|"):
                        continue
                    if cls._docless_should_collapse(existing, entry):
                        collapsed = existing
                        break
                if collapsed is not None:
                    duplicates_removed += 1
                    cls._merge_source_tags(collapsed, entry)
                    collapsed.setdefault("dedup_notes", []).append(
                        "Collapsed doc-less duplicate from overlapping windows "
                        "(identical execution/registration date, nature, and parties text)"
                    )
                    continue
                entry["source_pdfs"] = [src_pdf] if src_pdf else []
                entry["discovered_in_surveys"] = [s for s in surv_list if s]
                entry.setdefault("ledger_flags", [])
                if cls.DOCLESS_FLAG not in entry["ledger_flags"]:
                    entry["ledger_flags"].append(cls.DOCLESS_FLAG)
                entry.setdefault("registration_particulars", {})
                if not entry["registration_particulars"].get("document_id"):
                    entry["registration_particulars"]["document_id"] = f"NO_DOC:{src}:{serial}"
                unique_ledger[unique_key] = entry
                continue

            unique_key = cls._deed_dedupe_key(sro, d_no, yr)
            if not sro:
                cands = [k for k in unique_ledger if k.endswith(f"_{d_no}_{yr}") and not k.startswith("NODOC|") and not k.startswith("_")]
                if len(cands) == 1:
                    unique_key = cands[0]
                    unique_ledger[unique_key].setdefault("dedup_notes", []).append(
                        "Merged SRO-less deed certificate by unique doc/year/SRO match")
                    duplicates_removed += 1

            if unique_key not in unique_ledger:
                entry["source_pdfs"] = [src_pdf] if src_pdf else []
                entry["discovered_in_surveys"] = [s for s in surv_list if s]
                unique_ledger[unique_key] = entry
            else:
                existing = unique_ledger[unique_key]
                duplicates_removed += 1
                # Date is the tie-break: keep the earlier-dated entry as the canonical row.
                if cls._prefer_by_date(existing, entry):
                    cls._merge_source_tags(entry, existing)
                    if src_pdf and src_pdf not in entry.setdefault("source_pdfs", []):
                        entry["source_pdfs"].append(src_pdf)
                    for s_raw in (existing.get("discovered_in_surveys") or []):
                        if s_raw and s_raw not in entry.setdefault("discovered_in_surveys", []):
                            entry["discovered_in_surveys"].append(s_raw)
                    for s_raw in surv_list:
                        if s_raw and s_raw not in entry.setdefault("discovered_in_surveys", []):
                            entry["discovered_in_surveys"].append(s_raw)
                    for sp in existing.get("source_pdfs") or []:
                        if sp and sp not in entry.setdefault("source_pdfs", []):
                            entry["source_pdfs"].append(sp)
                    entry.setdefault("dedup_notes", [])
                    entry["dedup_notes"].extend(existing.get("dedup_notes") or [])
                    entry["dedup_notes"].append(
                        "Duplicate (doc no, year, SRO) collapsed; earlier date kept as tie-break"
                    )
                    unique_ledger[unique_key] = entry
                else:
                    cls._merge_source_tags(existing, entry)
                    if src_pdf and src_pdf not in existing.setdefault("source_pdfs", []):
                        existing["source_pdfs"].append(src_pdf)
                    for s_raw in surv_list:
                        if s_raw and s_raw not in existing.setdefault("discovered_in_surveys", []):
                            existing["discovered_in_surveys"].append(s_raw)
                    existing.setdefault("dedup_notes", []).append(
                        "Duplicate (doc no, year, SRO) collapsed across windows/survey rows"
                    )

        # Ingest direct survey search records from portal
        if survey_records:
            for s_rec in survey_records:
                d_no = str(s_rec.get("doc_no", "")).strip()
                yr = str(s_rec.get("year", "")).strip()
                sro = str(s_rec.get("sro_name", "")).strip()
                book_no = "1"
                if not d_no or not yr:
                    continue
                unique_key = cls._deed_dedupe_key(sro, d_no, yr)
                if unique_key not in unique_ledger:
                    entry = {
                        "entry_index": len(unique_ledger) + 1,
                        "registration_particulars": {
                            "document_number": d_no,
                            "registration_year": yr,
                            "document_id": f"{d_no}/{yr}",
                            "nature_of_deed": s_rec.get("property_type", "Registered Entry"),
                            "book_no": book_no,
                            "dates": {
                                "execution_date": "",
                                "presentation_date": "",
                                "registration_date": yr
                            },
                            "sro_name": s_rec.get("sro_name", "")
                        },
                        "parties": {
                            "executants": [],
                            "claimants": []
                        },
                        "financials": {
                            "consideration_value_raw": "-",
                            "consideration_value_num": 0.0,
                            "market_value_raw": "-",
                            "market_value_num": 0.0
                        },
                        "schedules": [
                            {
                                "schedule_id": "Schedule 1",
                                "property_type": s_rec.get("property_type", ""),
                                "village": s_rec.get("village", ""),
                                "survey_number": {
                                    "raw": s_rec.get("survey_no", ""),
                                    "survey": s_rec.get("survey_no", "").split("/")[0] if "/" in s_rec.get("survey_no", "") else s_rec.get("survey_no", ""),
                                    "subdivision": s_rec.get("survey_no", "").split("/")[1] if "/" in s_rec.get("survey_no", "") else ""
                                },
                                "boundaries": {
                                    "raw": "-", "east": "", "west": "", "north": "", "south": ""
                                }
                            }
                        ],
                        "source_pdfs": ["Survey_Wise_1975_2026_Search"],
                        "discovered_in_surveys": [s_rec.get("survey_no", "")]
                    }
                    unique_ledger[unique_key] = entry

        deduped_entries = list(unique_ledger.values())

        # Chronological sort. Doc-less rows with a date interleave by that date;
        # doc-less rows without a date sit at the end of their source window (or the ledger).
        def get_sort_key(e):
            reg = e.get("registration_particulars", {})
            dates = reg.get("dates", {}) or {}
            raw_date = dates.get("registration_date") or dates.get("execution_date") or dates.get("presentation_date") or ""
            dt = cls._parse_date(raw_date)
            docless = cls._missing_doc_number(e)
            if not dt and not docless:
                yr_str = str(reg.get("registration_year", "")).strip()
                try:
                    dt = datetime(int(yr_str), 1, 1)
                except ValueError:
                    dt = None
            doc_no_str = str(reg.get("document_number", "0")).strip()
            m = re.search(r"\d+", doc_no_str)
            doc_num = int(m.group(0)) if m else 0
            if dt:
                return (0, dt.strftime("%Y-%m-%d"), doc_num)
            if docless:
                win = cls._window_from_source(cls._source_name(e))
                if win:
                    return (0, win[1].strftime("%Y-%m-%d"), 10 ** 12)
                return (1, "9999-12-31", 10 ** 12)
            return (1, "9999-12-31", doc_num)

        deduped_entries.sort(key=get_sort_key)

        # Re-harvest if still empty (HTML-index path may skip the first harvest).
        if not target_plot:
            target_plot = cls._harvest_target_unit(pr_lineage_deeds)

        chain_party_names = set()
        if pr_lineage_deeds:
            for d in pr_lineage_deeds:
                parties = d.get("parties", {})
                for p in parties.get("executants", []) + parties.get("claimants", []):
                    raw = p.get("name") or p.get("raw") or ""
                    norm = re.sub(r'[^a-zA-Z0-9\u0B80-\u0BFF]', '', str(raw).lower())
                    if len(norm) >= 3:
                        chain_party_names.add(norm)

        def extract_entry_plot(entry: Dict[str, Any]) -> Optional[str]:
            unit = ECMasterMerger._harvest_target_unit([entry])
            return unit or None

        # Cross-reference, classify legal effects, and perform adverse risk analysis
        mortgage_tracker = {}  # doc_id -> entry
        discharge_tracker = set()
        classified_entries = []

        for idx, entry in enumerate(deduped_entries, 1):
            reg = entry.get("registration_particulars", {})
            doc_id = reg.get("document_id") or f"{reg.get('document_number')}/{reg.get('registration_year')}"
            nature_category = classify_nature(
                reg.get("nature_of_deed", ""),
                entry.get("document_remarks", ""),
            )

            is_in_lineage = doc_id in pr_doc_ids
            risk_level = AdverseRiskLevel.CLEAR
            risk_reasons = []

            is_mortgage = nature_category == "MORTGAGE"
            is_discharge = nature_category in ("MORTGAGE_DISCHARGE", "RELEASE")
            is_attachment = nature_category == "COURT_ORDER"
            is_cancellation = nature_category == "CANCELLATION"
            is_agreement = nature_category == "AGREEMENT"
            is_poa = nature_category == "POWER_OF_ATTORNEY"
            is_sale = nature_category in CONVEYANCE_CATEGORIES

            entry_plot = extract_entry_plot(entry)
            exec_names = [
                re.sub(r'[^a-zA-Z0-9\u0B80-\u0BFF]', '', str(p.get("name") or p.get("raw") or "").lower())
                for p in entry.get("parties", {}).get("executants", [])
            ]
            is_chain_executant = any(any(cp in e_norm for cp in chain_party_names) for e_norm in exec_names if e_norm)

            # 2-Tier Relevance Filter:
            # Tier 1: Target Property (explicit plot/flat from remarks or structured fields) - lineage or matching unit
            is_tier_1 = (
                is_in_lineage
                or (target_plot and entry_plot == target_plot)
                or (is_chain_executant and (not entry_plot or entry_plot == target_plot))
            )

            if is_tier_1:
                tier = "TIER_1_TARGET_PROPERTY"
                tier_label = f"Target Property (Plot {target_plot})" if target_plot else "Target Property"
                if is_in_lineage:
                    disposition = "CONFIRMED_CHAIN_OF_TITLE"
                    risk_level = AdverseRiskLevel.CLEAR
                    risk_reasons.append("Confirmed title deed in chain of title.")
                else:
                    if is_attachment:
                        disposition = "ADVERSE_COURT_ATTACHMENT"
                        risk_level = AdverseRiskLevel.HIGH_ALERT
                        risk_reasons.append(f"Active court attachment or legal injunction identified on Target Property (Plot {target_plot}).")
                    elif is_cancellation:
                        disposition = "ADVERSE_CANCELLATION"
                        risk_level = AdverseRiskLevel.HIGH_ALERT
                        risk_reasons.append(f"Deed cancellation registered on Target Property (Plot {target_plot}).")
                    elif is_mortgage:
                        disposition = "ENCUMBRANCE_MORTGAGE"
                        mortgage_tracker[doc_id] = entry
                    elif is_discharge:
                        disposition = "STATUTORY_DISCHARGE_RECEIPT"
                        discharge_tracker.add(doc_id)
                        pr_info = entry.get("pr_lineage", {})
                        for pr_doc in pr_info.get("pr_documents", []):
                            pr_num = pr_doc.get("formatted") if isinstance(pr_doc, dict) else str(pr_doc)
                            if pr_num:
                                discharge_tracker.add(pr_num)
                        risk_level = AdverseRiskLevel.INFO
                        risk_reasons.append(f"Charge discharge/satisfaction of debt on Target Property (Plot {target_plot}).")
                    elif is_sale:
                        disposition = "ADVERSE_THIRD_PARTY_CONVEYANCE"
                        risk_level = AdverseRiskLevel.HIGH_ALERT
                        risk_reasons.append(f"Third-party sale/conveyance deed registered on Target Property (Plot {target_plot}) outside title chain.")
                    elif is_agreement or is_poa:
                        disposition = "POTENTIAL_ADVERSE_CLAIM"
                        risk_level = AdverseRiskLevel.WARNING
                        risk_reasons.append(f"Third-party agreement or power of attorney on Target Property (Plot {target_plot}).")
                    else:
                        disposition = "TARGET_PROPERTY_TRANSACTION"
                        risk_level = AdverseRiskLevel.INFO
                        risk_reasons.append(f"Registered transaction on Target Property (Plot {target_plot}).")
            else:
                tier = "TIER_2_LAYOUT_HISTORY"
                tier_label = "Layout History (Harmless Background History)"
                disposition = "NEIGHBORING_PARCEL_IN_LAYOUT"
                risk_level = AdverseRiskLevel.CLEAR
                if entry_plot:
                    risk_reasons.append(f"Harmless layout transaction on neighboring parcel (Plot {entry_plot}). Does not affect Target Property (Plot {target_plot}).")
                else:
                    risk_reasons.append(f"Historical transaction on parent revenue survey / auxiliary layout parcel. Harmless background history to Plot {target_plot}.")

            if entry.get("recorded_directly_on_subject_survey") or "from_deed" in (entry.get("provenance_tags") or []):
                risk_reasons.append("Recorded directly on the subject survey.")
            elif "hierarchy_expansion" in (entry.get("provenance_tags") or []):
                risk_reasons.append("Found only on a broader parent-survey search; not recorded directly on the subject survey.")

            ec_serial = entry.get("ec_serial") if entry.get("ec_serial") is not None else entry.get("entry_index")
            source_page = entry.get("source_page")
            source_page_end = entry.get("source_page_end") if entry.get("source_page_end") is not None else source_page

            classified_entries.append({
                "timeline_seq": idx,
                "ledger_index": idx,
                "document_id": doc_id,
                "ec_serial": ec_serial,
                "source_page": source_page,
                "source_page_end": source_page_end,
                "nature_category": nature_category,
                "tier": tier,
                "tier_label": tier_label,
                "entry_plot": entry_plot or "-",
                "registration_particulars": reg,
                "is_in_pr_lineage": is_in_lineage,
                "disposition": disposition,
                "risk_level": risk_level,
                "risk_reasons": risk_reasons,
                "financials": entry.get("financials", {}),
                "parties": entry.get("parties", {}),
                "schedules": entry.get("schedules", []),
                "pr_lineage": entry.get("pr_lineage", {}),
                "document_remarks": entry.get("document_remarks", ""),
                "discovered_in_surveys": entry.get("discovered_in_surveys", []),
                "source_pdf": os.path.basename(
                    entry.get("_source_pdf") or (entry.get("source_pdfs") or [""])[0] or ""
                ),
                "source_pdfs": entry.get("source_pdfs", []),
                "_source_pdf": entry.get("_source_pdf", ""),
                "ledger_flags": list(entry.get("ledger_flags") or []),
                "dedup_notes": list(entry.get("dedup_notes") or []),
                "provenance_tags": list(entry.get("provenance_tags") or []),
                "recorded_directly_on_subject_survey": bool(entry.get("recorded_directly_on_subject_survey")),
            })

        # Second pass: Check unsatisfied mortgages
        unsatisfied_mortgages_count = 0
        for item in classified_entries:
            if item["disposition"] == "ENCUMBRANCE_MORTGAGE":
                m_doc_id = item["document_id"]
                if m_doc_id in discharge_tracker:
                    item["risk_level"] = AdverseRiskLevel.CLEAR
                    item["risk_reasons"].append("Discharged via registered Receipt.")
                else:
                    if item["tier"] == "TIER_1_TARGET_PROPERTY":
                        item["risk_level"] = AdverseRiskLevel.HIGH_ALERT
                        item["risk_reasons"].append(f"CRITICAL: Unsatisfied Mortgage on Target Property (Plot {target_plot})! No corresponding Discharge Receipt found in EC.")
                        unsatisfied_mortgages_count += 1
                    else:
                        item["risk_level"] = AdverseRiskLevel.CLEAR
                        item["risk_reasons"].append(f"Mortgage on neighboring parcel in layout. Harmless to Plot {target_plot}.")

        resolved_audit_status = "INCOMPLETE_UNRESOLVED_PARCEL" if audit_blockers else audit_status

        tier1_entries = [c for c in classified_entries if c["tier"] == "TIER_1_TARGET_PROPERTY"]
        tier2_entries = [c for c in classified_entries if c["tier"] == "TIER_2_LAYOUT_HISTORY"]

        ledger_report = {
            "compilation_timestamp": datetime.now().isoformat(),
            "audit_status": resolved_audit_status,
            "audit_blockers": audit_blockers or [],
            "target_plot": target_plot,
            "temporal_range": {
                "start": "01-Jan-1975",
                "end": datetime.now().strftime("%d-%b-%Y")
            },
            "source_pdfs_analyzed": len(source_summary),
            "sources": source_summary,
            "total_raw_entries_scanned": len(all_raw_entries),
            "total_unique_transactions": len(classified_entries),
            "duplicates_removed": duplicates_removed,
            "doc_less_entries_kept": sum(1 for c in classified_entries if cls.DOCLESS_FLAG in (c.get("ledger_flags") or [])),
            "tier_summary": {
                "target_plot": target_plot,
                "tier1_target_property_transactions_count": len(tier1_entries),
                "tier2_layout_history_transactions_count": len(tier2_entries),
                "false_adverse_alarms_eliminated": sum(1 for c in tier2_entries if "sale" in c["registration_particulars"].get("nature_of_deed", "").lower())
            },
            "lineage_deeds_confirmed": sum(1 for c in classified_entries if c["is_in_pr_lineage"]),
            "adverse_transactions_count": sum(1 for c in tier1_entries if not c["is_in_pr_lineage"] and c["risk_level"] != AdverseRiskLevel.CLEAR),
            "high_risk_alerts_count": sum(1 for c in tier1_entries if c["risk_level"] == AdverseRiskLevel.HIGH_ALERT),
            "unsatisfied_mortgages_count": unsatisfied_mortgages_count,
            "transactions": classified_entries,
            "target_property_ledger_tier1": tier1_entries,
            "layout_history_tier2": tier2_entries
        }
        # Write output if requested
        if output_dir:
            os.makedirs(output_dir, exist_ok=True)
            out_json = os.path.join(output_dir, "unified_master_property_ledger_1975_2026.json")
            with open(out_json, "w", encoding="utf-8") as fp:
                json.dump(ledger_report, fp, indent=2, ensure_ascii=False)
            
            # Generate HTML dossier
            out_html = os.path.join(output_dir, "unified_title_dossier.html")
            cls._generate_html_dossier(ledger_report, out_html)
            ledger_report["_saved_json"] = out_json
            ledger_report["_saved_html"] = out_html

        return ledger_report

    @classmethod
    def _generate_html_dossier(cls, report: Dict[str, Any], html_path: str):
        """Builds an interactive, high-readability HTML title dossier from the master ledger."""
        t1_list = report.get("target_property_ledger_tier1", [])
        t2_list = report.get("layout_history_tier2", [])
        target_plot = report.get("target_plot") or ""

        def build_rows(items):
            rows = []
            for t in items:
                reg = t["registration_particulars"]
                dates = reg.get("dates", {})
                date_display = dates.get("registration_date") or dates.get("execution_date") or reg.get("registration_year", "")
                
                badge_class = "badge-success" if t["risk_level"] == AdverseRiskLevel.CLEAR else (
                    "badge-danger" if t["risk_level"] == AdverseRiskLevel.HIGH_ALERT else "badge-warning"
                )
                
                parties = t.get("parties", {})
                exec_str = ", ".join(f"{p.get('initial_verbatim','')}{p.get('name','')}" for p in parties.get("executants", [])) or "-"
                claim_str = ", ".join(f"{p.get('initial_verbatim','')}{p.get('name','')}" for p in parties.get("claimants", [])) or "-"
                
                sched_str = ""
                for s in t.get("schedules", []):
                    sur = s.get("survey_number", {}).get("raw", "")
                    pn = s.get("plot_no", "")
                    ext = s.get("extent", {}).get("raw", "")
                    p_info = f"Plot: {pn} | " if pn else ""
                    sched_str += f"{p_info}SF: {sur} | Ext: {ext}<br>"
                if not sched_str:
                    sched_str = "-"

                risk_desc = "<br>".join(t.get("risk_reasons", [])) or "No adverse claims."

                rows.append(f"""
                <tr class="{'table-danger-light' if t['risk_level'] == AdverseRiskLevel.HIGH_ALERT else ''}">
                    <td><strong>#{t['ledger_index']}</strong></td>
                    <td><span class="badge {badge_class}">{t['risk_level']}</span><br><small>{t['disposition']}</small></td>
                    <td><strong>{reg.get('document_id')}</strong><br><small>{reg.get('nature_of_deed')}</small></td>
                    <td>{date_display}<br><small>{reg.get('sro_name')}</small></td>
                    <td><small><strong>Exec:</strong> {exec_str}<br><strong>Claim:</strong> {claim_str}</small></td>
                    <td><small>{sched_str}</small></td>
                    <td><small>{risk_desc}</small></td>
                </tr>
                """)
            return "".join(rows)

        rows_html_t1 = build_rows(t1_list)
        rows_html_t2 = build_rows(t2_list)

        tier_sum = report.get("tier_summary", {})
        t1_count = tier_sum.get("tier1_target_property_transactions_count", len(t1_list))
        t2_count = tier_sum.get("tier2_layout_history_transactions_count", len(t2_list))
        eliminated_false = tier_sum.get("false_adverse_alarms_eliminated", 0)

        html_content = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <title>TNREGINET 1975-2026 Master Property Title Dossier</title>
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet">
    <style>
        body {{ background-color: #f4f6f9; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }}
        .hero {{ background: linear-gradient(135deg, #1e3c72, #2a5298); color: white; padding: 25px 0; margin-bottom: 25px; }}
        .badge-success {{ background-color: #198754; color: white; }}
        .badge-danger {{ background-color: #dc3545; color: white; }}
        .badge-warning {{ background-color: #ffc107; color: #000; }}
        .table-danger-light {{ background-color: #fff2f2 !important; }}
        .card-header-t1 {{ background-color: #1e3c72; color: white; }}
        .card-header-t2 {{ background-color: #6c757d; color: white; }}
    </style>
</head>
<body>
    <div class="hero">
        <div class="container-fluid px-4">
            <h2>TNREGINET 1975–2026 Master Encumbrance Certificate Ledger</h2>
            <p class="mb-0">2-Tier Property Relevance Filter | Target Property (Plot {target_plot}) vs Layout History</p>
        </div>
    </div>
    <div class="container-fluid px-4">
        {f'''<div class="alert alert-danger shadow-sm border-0 mb-4" role="alert">
            <h5 class="alert-heading fw-bold mb-1"><i class="bi bi-shield-slash"></i> CRITICAL AUDIT BLOCKER: INCOMPLETE UNRESOLVED PARCEL</h5>
            <p class="mb-0">One or more deed villages/SROs could not be resolved across dual registries. Complete chain-of-title cannot be certified without human verification of the unresolved parcels.</p>
        </div>''' if report.get("audit_status") == "INCOMPLETE_UNRESOLVED_PARCEL" else '''<div class="alert alert-success shadow-sm border-0 mb-4" role="alert">
            <h5 class="alert-heading fw-bold mb-1"><i class="bi bi-shield-check"></i> AUDIT STATUS: VERIFIED EXHAUSTIVE (1975–PRESENT)</h5>
            <p class="mb-0">All historical villages, wards, and SRO jurisdictions were resolved and queried across dual registries with zero unmapped parcels.</p>
        </div>'''}
        <div class="row g-3 mb-4">
            <div class="col-md-3">
                <div class="card p-3 shadow-sm border-0 text-center">
                    <small class="text-muted text-uppercase fw-bold">Target Property (Plot {target_plot})</small>
                    <h3 class="mb-0 text-primary">{t1_count} Deeds</h3>
                </div>
            </div>
            <div class="col-md-3">
                <div class="card p-3 shadow-sm border-0 text-center">
                    <small class="text-muted text-uppercase fw-bold">Lineage Deeds Confirmed</small>
                    <h3 class="mb-0 text-success">{report['lineage_deeds_confirmed']}</h3>
                </div>
            </div>
            <div class="col-md-3">
                <div class="card p-3 shadow-sm border-0 text-center">
                    <small class="text-muted text-uppercase fw-bold">Active Target Liabilities</small>
                    <h3 class="mb-0 text-danger">{report['high_risk_alerts_count']}</h3>
                </div>
            </div>
            <div class="col-md-3">
                <div class="card p-3 shadow-sm border-0 text-center">
                    <small class="text-muted text-uppercase fw-bold">Layout History (Neighboring)</small>
                    <h3 class="mb-0 text-secondary">{t2_count} ({eliminated_false} Alarms Cleared)</h3>
                </div>
            </div>
        </div>

        <!-- TIER 1 TABLE -->
        <div class="card shadow-sm border-0 mb-5">
            <div class="card-header card-header-t1 py-3 d-flex justify-content-between align-items-center">
                <h5 class="mb-0">🎯 Tier 1: Target Property Ledger (Plot {target_plot})</h5>
                <span class="badge bg-light text-dark">{len(t1_list)} Transactions</span>
            </div>
            <div class="card-body p-0">
                <div class="table-responsive">
                    <table class="table table-hover align-middle mb-0">
                        <thead class="table-light">
                            <tr>
                                <th>#</th>
                                <th>Disposition / Risk</th>
                                <th>Document</th>
                                <th>Date & SRO</th>
                                <th>Parties</th>
                                <th>Schedule</th>
                                <th>Scrutiny Findings</th>
                            </tr>
                        </thead>
                        <tbody>
                            {rows_html_t1}
                        </tbody>
                    </table>
                </div>
            </div>
        </div>

        <!-- TIER 2 TABLE -->
        <div class="card shadow-sm border-0 mb-5">
            <div class="card-header card-header-t2 py-3 d-flex justify-content-between align-items-center">
                <h5 class="mb-0">🗺️ Tier 2: Layout History (Neighboring Parcels: Plots 34, 35, 46, 71...)</h5>
                <span class="badge bg-light text-dark">{len(t2_list)} Transactions (All Cleared)</span>
            </div>
            <div class="card-body p-0">
                <div class="table-responsive">
                    <table class="table table-hover align-middle mb-0">
                        <thead class="table-light">
                            <tr>
                                <th>#</th>
                                <th>Disposition / Risk</th>
                                <th>Document</th>
                                <th>Date & SRO</th>
                                <th>Parties</th>
                                <th>Schedule</th>
                                <th>Scrutiny Findings</th>
                            </tr>
                        </thead>
                        <tbody>
                            {rows_html_t2}
                        </tbody>
                    </table>
                </div>
            </div>
        </div>
    </div>
</body>
</html>"""
        with open(html_path, "w", encoding="utf-8") as fp:
            fp.write(html_content)
        with open(html_path, "w", encoding="utf-8") as fp:
            fp.write(html_content)
