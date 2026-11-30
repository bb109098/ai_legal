#!/usr/bin/env python3
"""EXP1 — session semantics (PREPARE ONLY; do not run until explicitly approved).
SUPERSEDED for the next live run by scripts/ec_live_experiment.py,
which orchestrates a control print, this EXP1 step, the other session
test, and only then the 1579 end-to-end, under one hit budget and one
summary. Keep this script as the standalone form of the test; do not
run both on the same day.


Expected outcomes (stated up front)
-----------------------------------
In ONE fresh portal session:
  1. Search small window A (known saved count, <= 190).
  2. Search small window B (known saved count, <= 190).
  3. Print once (the session's Print / directPrintDwnLoad).

Hypothesis H1 (design assumption): the print is the certificate for window A
(the session's *first* search), not B, and not a mix of both.

Pass: printed PDF identity (SRO / villages / surveys / dates / unique serials)
matches window A and its known saved count; ledger hits stay within budget.

Anomaly (STOP immediately, do not continue, do not start exp2 or a 1579 e2e):
  - print matches B, or a mix, or an error page, or a count that is not A's
    known saved count;
  - session rejected / captcha failure after the first search;
  - daily-limit page;
  - hit budget exceeded.

Run order when later approved: exp1 -> exp2 -> only then 1579 end-to-end.

Windows
-------
Use 1579/2021 Trichy Joint 1 leaves with *known saved counts* from a prior plan
(default: the 17:36 IST 30 Nov 2026 overflow split, 206 = 83 + 123, if those
exact dates are provided via --plan). Do NOT use the overflowing full period.

This script makes no portal calls unless --go is passed *and*
AI_LEGAL_EC_LIVE_EXPERIMENT=1 is set. Default is a dry-run that only writes
the expected-outcomes file.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime

HIT_BUDGET = 8  # session + health + 2 village preludes + 2 searches + 1 print (+ margin)
KNOWN_COUNTS = {
    # Documented reference counts. Leaf dates must come from a saved plan.
    "full_to_12-Nov-2026": 194,   # Job 02 certified (do not use for this exp)
    "full_to_30-Nov-2026": 206,   # 17:36 IST live overflow (do not use for this exp)
}

# Fill from --plan (ec_query_plan.json) or --window-a / --window-b.
# Placeholders: operator must supply two COUNTED/CERTIFIED leaves with count <= 190.


def _die(msg: str, out_dir: str, ledger: dict, step: str) -> int:
    rec = {"anomaly": True, "step": step, "reason": msg, "ledger": ledger,
           "stopped": True, "at": datetime.now().isoformat()}
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "exp1_anomaly.json"), "w", encoding="utf-8") as fp:
        json.dump(rec, fp, indent=2)
    print("ANOMALY (stopped):", msg, file=sys.stderr)
    return 2


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--go", action="store_true", help="Actually open the portal (also needs AI_LEGAL_EC_LIVE_EXPERIMENT=1)")
    p.add_argument("--plan", help="ec_query_plan.json with known saved leaf counts")
    p.add_argument("--out", default="output/exp1_session_semantics", help="Where to write sanitised results")
    p.add_argument("--window-a", nargs=3, metavar=("START", "END", "COUNT"))
    p.add_argument("--window-b", nargs=3, metavar=("START", "END", "COUNT"))
    args = p.parse_args(argv)

    os.makedirs(args.out, exist_ok=True)
    expected = {
        "experiment": "exp1_session_semantics",
        "expected_outcome": (
            "Print after search(A) then search(B) in one session is the certificate "
            "for A (first search), with unique serials == known count of A."
        ),
        "hypothesis": "H1: the session prints its first search",
        "hit_budget": HIT_BUDGET,
        "stop_at_first_anomaly": True,
        "run_order": "exp1 -> exp2 -> 1579 end-to-end (only after both exps pass)",
        "known_reference_counts": KNOWN_COUNTS,
        "windows": {"A": args.window_a, "B": args.window_b},
        "prepared_at": datetime.now().isoformat(),
    }
    with open(os.path.join(args.out, "expected_outcomes.json"), "w", encoding="utf-8") as fp:
        json.dump(expected, fp, indent=2)
    print("Wrote", os.path.join(args.out, "expected_outcomes.json"))
    print("Expected:", expected["expected_outcome"])
    print("Hit budget:", HIT_BUDGET)
    print("Stop at first anomaly: yes")

    live = args.go and os.environ.get("AI_LEGAL_EC_LIVE_EXPERIMENT") == "1"
    if not live:
        print("Dry-run only. Pass --go and set AI_LEGAL_EC_LIVE_EXPERIMENT=1 to run (not now).")
        return 0

    return _die("Live portal execution is disabled in this tree until explicitly approved.",
                args.out, {}, "preflight")


if __name__ == "__main__":
    raise SystemExit(main())
