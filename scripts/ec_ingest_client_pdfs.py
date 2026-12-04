#!/usr/bin/env python3
"""Offline ingest of user-downloaded TNREGINET EC PDFs.

Does not call the portal. Each --window is:
  path|DD-Mon-YYYY|DD-Mon-YYYY|PHASE1_COUNT
Example:
  python scripts/ec_ingest_client_pdfs.py --run-dir output/run_manual \\
      --sro "Trichy Joint 1" \\
      --window "C:\\pdfs\\w1.pdf|01-Jan-1975|31-Dec-1999|40" \\
      --window "C:\\pdfs\\w2.pdf|01-Jan-2000|30-Nov-2026|80"
"""
from __future__ import annotations

import argparse
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
for p in (os.path.join(ROOT, "engines", "engine_b"), os.path.join(ROOT, "engines", "engine_a"), ROOT):
    if p not in sys.path:
        sys.path.insert(0, p)

from ec_ingest import ingest_client_windows  # noqa: E402


def _parse_window(raw: str) -> dict:
    parts = [x.strip() for x in raw.split("|")]
    if len(parts) != 4:
        raise argparse.ArgumentTypeError(
            "Each --window must be path|date_start|date_end|phase1_count"
        )
    return {
        "pdf": parts[0],
        "date_start": parts[1],
        "date_end": parts[2],
        "phase1_count": parts[3],
    }


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Ingest already-downloaded EC PDFs (no portal calls).")
    p.add_argument("--run-dir", required=True, help="Run folder to write plan + FINAL_OUTPUT into")
    p.add_argument("--sro", default="", help="SRO name (optional, stored on the plan)")
    p.add_argument("--as-on", default="", help="As-on date DD-Mon-YYYY (default: today IST)")
    p.add_argument(
        "--window",
        action="append",
        required=True,
        type=_parse_window,
        help="path|date_start|date_end|phase1_count (repeatable)",
    )
    args = p.parse_args(argv)
    result = ingest_client_windows(
        run_dir=args.run_dir,
        windows=args.window,
        as_on_date=args.as_on or None,
        sro_name=args.sro,
    )
    print(f"Certified windows: {result['certified_windows']} / {len(result['windows'])}")
    if result.get("master_ec"):
        print(f"Master EC: {result['master_ec']}")
    if result.get("ledger"):
        print(f"Ledger: {result['ledger']}")
    return 0 if result.get("success") else 1


if __name__ == "__main__":
    raise SystemExit(main())
