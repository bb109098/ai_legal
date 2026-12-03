"""Offline analysis of an existing run folder: Engine C plus the base-tier bundle.

``run_analyze_only`` never touches the portal. The whole call runs inside ``blocked_network()``,
so a stray network attempt fails loudly instead of reaching a live service. Optionally it first
ingests user-downloaded EC PDFs (``ec_windows``, same shape as ``scripts/ec_ingest_client_pdfs.py``).
"""
from __future__ import annotations

import os
import shutil
import sys
from typing import Any, Callable, Dict, List, Optional, Sequence

_HERE = os.path.dirname(os.path.abspath(__file__))
_ENGINES = os.path.dirname(_HERE)
for _p in (_HERE, os.path.join(_ENGINES, "engine_b"), _ENGINES):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from offline_guard import blocked_network  # noqa: E402
from scrutiny_bundle import publish_scrutiny_bundle  # noqa: E402
from title_scrutiny_engine import TitleScrutinyEngine  # noqa: E402

_ROOT_LEDGER = "04_unified_master_property_ledger_1975_2026.json"
_TRACE_LEDGER = os.path.join("ec_engine_full_trace", "unified_master_property_ledger_1975_2026.json")


def parse_ec_window(raw: str) -> Dict[str, str]:
    """``path|DD-Mon-YYYY|DD-Mon-YYYY|PORTAL_COUNT`` -> window dict (same format as the ingest script)."""
    parts = [x.strip() for x in str(raw).split("|")]
    if len(parts) != 4 or not all(parts):
        raise ValueError("each EC window must be path|date_start|date_end|portal_count")
    return {"pdf": parts[0], "date_start": parts[1], "date_end": parts[2], "phase1_count": parts[3]}


def run_analyze_only(
    run_dir: str,
    *,
    plot: Optional[str] = None,
    flat: Optional[str] = None,
    door: Optional[str] = None,
    ec_windows: Sequence[Dict[str, Any]] = (),
    sro_name: str = "",
    refresh_ledger: bool = False,
    revenue_files: Sequence[Any] = (),
    revenue_overrides: Optional[Dict[str, Any]] = None,
    allow_commercial_basemap_embed: bool = False,
    log_callback: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    log = log_callback or print
    run_dir = os.path.abspath(run_dir)
    if not os.path.isdir(run_dir):
        raise FileNotFoundError(f"run folder not found: {run_dir}")

    with blocked_network() as blocked:
        ingest_result: Optional[Dict[str, Any]] = None
        if ec_windows:
            from ec_ingest import ingest_client_windows
            log(f"[OFFLINE] Ingesting {len(ec_windows)} user-supplied EC window(s)...")
            ingest_result = ingest_client_windows(
                run_dir=run_dir, windows=list(ec_windows), sro_name=sro_name, log_callback=log)
            trace = os.path.join(run_dir, _TRACE_LEDGER)
            if os.path.isfile(trace):
                shutil.copy2(trace, os.path.join(run_dir, _ROOT_LEDGER))
        elif refresh_ledger:
            from ec_final_output import write_final_output
            log("[OFFLINE] Refreshing master EC ledger from local EC PDFs (no portal calls)...")
            write_final_output(run_dir, ledger=None, log_callback=log, sync_root_ledger=True)
        else:
            recon_path = os.path.join(run_dir, "FINAL_OUTPUT", "EC_Coverage_Reconciliation.json")
            if not (os.path.isfile(recon_path) and os.path.getsize(recon_path) > 0):
                from ec_final_output import write_final_output
                import json as _json
                saved = None
                for rel in (_ROOT_LEDGER, _TRACE_LEDGER):
                    p = os.path.join(run_dir, rel)
                    if os.path.isfile(p):
                        try:
                            with open(p, "r", encoding="utf-8") as fp:
                                data = _json.load(fp)
                            if isinstance(data, dict):
                                saved = data
                                break
                        except (OSError, ValueError):
                            pass
                write_final_output(run_dir, ledger=saved, log_callback=log)

        report = TitleScrutinyEngine.scrutinize_run(
            run_dir=run_dir, target_plot=plot, log_callback=log,
            target_flat=flat, target_door=door,
            revenue_files=list(revenue_files) if revenue_files else None,
            revenue_overrides=revenue_overrides,
            allow_commercial_basemap_embed=allow_commercial_basemap_embed)
        bundle = publish_scrutiny_bundle(run_dir, log)

    return {
        "report": report,
        "bundle": bundle,
        "ingest": ingest_result,
        "network_attempts_blocked": list(blocked),
    }
