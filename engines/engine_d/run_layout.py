"""FINAL_OUTPUT customer/staff layout + optional _debug retention purge.

Does not delete deeds/ or resume artefacts. Safe on frozen runs.
"""
from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import Any, Dict, List

CUSTOMER_DIR = "customer"
STAFF_DIR = "staff"

CUSTOMER_FILES = (
    "Advocate_Opinion.html",
    "Advocate_Opinion.json",
)
STAFF_FILES = (
    "Scrutiny_Report.html",
    "Scrutiny_Report.json",
    "Title_Tree.html",
    "Title_Tree.json",
    "Bundle_Manifest.json",
    "Final_EC_Ledger.json",
    "EC_Coverage_Reconciliation.json",
    "EC_Coverage_Reconciliation.txt",
    "ec_elimination_log.json",
    "README.txt",
    "pending_fetch_commands.json",
)


def organize_final_output(run_dir: Path) -> Dict[str, Any]:
    """Copy key artefacts into FINAL_OUTPUT/customer and FINAL_OUTPUT/staff.

    Leaves originals in place for backward-compatible webapp paths.
    """
    run_dir = Path(run_dir)
    final = run_dir / "FINAL_OUTPUT"
    final.mkdir(parents=True, exist_ok=True)
    customer = final / CUSTOMER_DIR
    staff = final / STAFF_DIR
    customer.mkdir(exist_ok=True)
    staff.mkdir(exist_ok=True)
    copied: List[str] = []
    for name in CUSTOMER_FILES:
        src = final / name
        if src.is_file():
            dest = customer / name
            shutil.copy2(src, dest)
            copied.append(str(dest.relative_to(final)))
    for name in STAFF_FILES:
        src = final / name
        if src.is_file():
            dest = staff / name
            shutil.copy2(src, dest)
            copied.append(str(dest.relative_to(final)))
    # Also mirror advocate pack README pointer
    readme = customer / "README.txt"
    readme.write_text(
        "Customer folder: Advocate_Opinion.html is the client letter.\n"
        "Staff technical scrutiny lives in ../staff/Scrutiny_Report.html.\n",
        encoding="utf-8",
    )
    return {"ok": True, "copied": copied, "customer": str(customer), "staff": str(staff)}


def purge_debug_duplicates(run_dir: Path, *, older_than_days: int = 14, dry_run: bool = True) -> Dict[str, Any]:
    """Remove regenerable _debug ledger duplicates when Final_EC_Ledger exists.

    Never touches deeds/, ec_query_plan.json, or FINAL_OUTPUT staff/customer essentials.
    """
    run_dir = Path(run_dir)
    final_ledger = run_dir / "FINAL_OUTPUT" / "Final_EC_Ledger.json"
    debug = run_dir / "_debug" / "ec_engine_full_trace"
    removed: List[str] = []
    skipped: List[str] = []
    if not final_ledger.is_file():
        return {"ok": False, "reason": "Final_EC_Ledger.json missing — refusing purge", "removed": [], "dry_run": dry_run}
    if not debug.is_dir():
        return {"ok": True, "removed": [], "skipped": ["no _debug/ec_engine_full_trace"], "dry_run": dry_run}

    cutoff = time.time() - max(0, int(older_than_days)) * 86400
    patterns = (
        "unified_master_property_ledger_*.json",
        "unified_title_dossier.html",
    )
    for pat in patterns:
        for p in debug.glob(pat):
            if not p.is_file():
                continue
            if p.stat().st_mtime > cutoff:
                skipped.append(f"{p.name} (too new)")
                continue
            if dry_run:
                removed.append(f"DRY_RUN:{p}")
            else:
                p.unlink(missing_ok=True)
                removed.append(str(p))
    return {"ok": True, "removed": removed, "skipped": skipped, "dry_run": dry_run, "older_than_days": older_than_days}
