"""Ingest user-downloaded certified EC PDFs and apply in-window certification.

The device (or the user) supplies each PDF together with the window dates and
the Phase-1 portal count (`countNoRecords`). This module never calls the portal.
It copies PDFs into the run folder, certifies each window with the same rules
as a live Phase-2 print (`ec_count_first._apply_pdf_count`), and writes
FINAL_OUTPUT (merged Master_Property_EC_*.pdf + Final_EC_Ledger.json).
"""
from __future__ import annotations

import os
import re
import shutil
from typing import Any, Callable, Dict, List, Optional

from ec_count_first import CERTIFIED, ECCountFirstRunner, PLAN_FILENAME, query_signature
from ec_final_output import write_final_output
from ec_run_layout import ensure_run_layout
from ec_timing import pin_as_on_date
from ec_window_cache import pdf_sha256


def _safe_part(raw: str, fallback: str = "x") -> str:
    s = re.sub(r"[^A-Za-z0-9.-]+", "_", str(raw or "").strip())[:40]
    return s or fallback


def ingest_client_windows(
    run_dir: str,
    windows: List[Dict[str, Any]],
    as_on_date: Optional[str] = None,
    sro_name: str = "",
    sro_id: str = "",
    log_callback: Optional[Callable[[str], None]] = None,
    count_pdf_fn: Optional[Callable] = None,
) -> Dict[str, Any]:
    """Certify one or more user-provided window PDFs and write FINAL_OUTPUT.

    Each item in `windows` must include:
      - pdf / pdf_path: path to the downloaded certificate
      - date_start, date_end: portal-format dates (DD-Mon-YYYY)
      - phase1_count or search_count: the portal countNoRecords for that window
    Optional: query_id, villages, surveys, sro_name, sro_id.
    """
    log = log_callback or print
    run_dir = os.path.abspath(run_dir)
    os.makedirs(run_dir, exist_ok=True)
    paths = ensure_run_layout(run_dir)
    downloads = paths["downloads"]
    os.makedirs(downloads, exist_ok=True)
    # Also keep a copy path that older FINAL_OUTPUT scans used.
    legacy = os.path.join(run_dir, "ec_engine_full_trace", "downloaded_ec_pdfs")

    as_on = as_on_date or pin_as_on_date()
    runner_kw: Dict[str, Any] = {
        "plan_path": os.path.join(run_dir, PLAN_FILENAME),
        "pdf_dir": downloads,
        "search_fn": lambda **k: {"success": False, "error": "ingest: no portal"},
        "as_on_date": as_on,
        "log_callback": log,
    }
    if count_pdf_fn is not None:
        runner_kw["count_pdf_fn"] = count_pdf_fn
    runner = ECCountFirstRunner(**runner_kw)
    runner.plan.setdefault("as_on_date", as_on)
    runner.as_on_date = as_on
    runner.plan.setdefault("queries", {})

    ingested = []
    for i, item in enumerate(windows or [], start=1):
        src = item.get("pdf") or item.get("pdf_path") or item.get("path") or ""
        start = str(item.get("date_start") or "").strip()
        end = str(item.get("date_end") or "").strip()
        count = item.get("phase1_count")
        if count is None:
            count = item.get("search_count")
        if not src or not os.path.isfile(src):
            ingested.append({"ok": False, "error": "pdf missing", "index": i})
            continue
        if not start or not end or count is None:
            ingested.append({
                "ok": False,
                "error": "date_start, date_end and phase1_count are required",
                "index": i,
            })
            continue
        try:
            count_i = int(count)
        except (TypeError, ValueError):
            ingested.append({"ok": False, "error": "phase1_count must be an integer", "index": i})
            continue

        q_sro = item.get("sro_name") or sro_name or ""
        q_sro_id = item.get("sro_id") or sro_id or ""
        villages = list(item.get("villages") or [])
        surveys = [list(p) if isinstance(p, (list, tuple)) else p for p in (item.get("surveys") or [])]
        qid = item.get("query_id") or f"INGEST_{i:02d}"
        sig = query_signature(q_sro, villages, surveys) if (q_sro or villages or surveys) else qid
        fname = f"EC_{_safe_part(qid)}_{_safe_part(start)}_to_{_safe_part(end)}.pdf"
        dest = os.path.join(downloads, fname)
        shutil.copy2(src, dest)
        os.makedirs(legacy, exist_ok=True)
        legacy_dest = os.path.join(legacy, fname)
        if os.path.abspath(legacy_dest) != os.path.abspath(dest):
            shutil.copy2(dest, legacy_dest)
        digest = pdf_sha256(dest)

        rec = runner.plan["queries"].get(sig)
        if not rec:
            rec = {
                "query_id": qid,
                "signature": sig,
                "sro_name": q_sro,
                "sro_id": q_sro_id,
                "villages": villages,
                "surveys": surveys,
                "date_start": start,
                "date_end": end,
                "threshold": runner.threshold,
                "windows": [],
                "split_tree": [],
                "warnings": [],
                "as_on_date": as_on,
            }
            runner.plan["queries"][sig] = rec
        w = {
            "date_start": start,
            "date_end": end,
            "search_count": count_i,
            "villages": villages,
            "surveys": surveys,
            "source": "client_ingest",
        }
        rec["windows"].append(w)
        identity = {"pdf_sha256": digest, "source": "client_ingest"}
        runner._apply_pdf_count(rec, qid, w, dest, count_i, identity, {"cache_hit": False, "source": "client_ingest"})
        ingested.append({
            "ok": True,
            "query_id": qid,
            "date_start": start,
            "date_end": end,
            "phase1_count": count_i,
            "status": w.get("status"),
            "reason": w.get("reason"),
            "pdf_saved": dest,
            "pdf_sha256": digest,
        })
        log(f"  ingest {qid} {start}..{end} -> {w.get('status')}")

    runner._save()
    final = write_final_output(run_dir, log_callback=log, sync_root_ledger=True)
    certified_n = sum(1 for row in ingested if row.get("status") == CERTIFIED)
    return {
        "success": True,
        "run_dir": run_dir,
        "as_on_date": as_on,
        "plan_path": os.path.join(run_dir, PLAN_FILENAME),
        "windows": ingested,
        "certified_windows": certified_n,
        "final_output": final,
        "master_ec": final.get("master_ec"),
        "ledger": os.path.join(final.get("output_dir") or "", "Final_EC_Ledger.json") if final else "",
    }
