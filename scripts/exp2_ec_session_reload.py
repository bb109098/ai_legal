#!/usr/bin/env python3
"""EXP2 — reload of a validated session (PREPARE ONLY; do not run until approved).
SUPERSEDED for the next live run by scripts/ec_live_experiment.py,
which orchestrates a control print, this EXP2 step, the other session
test, and only then the 1579 end-to-end, under one hit budget and one
summary. Keep this script as the standalone form of the test; do not
run both on the same day.


Expected outcomes (stated up front)
-----------------------------------
After a session has been validated (captcha accepted, at least one successful
search of a small 1579 window with a *known saved count* <= 190):
  1. GET the EC search page again in the same session (reload).
  2. Search the same (or a second known) window and print.

Hypothesis H2: the reloaded session can search + print without a new captcha
if the cookies/tokens are still valid. Alternative (also recorded as a finding,
not necessarily an anomaly): the portal demands a new captcha after GET.

Pass: either (a) search+print succeeds without a new captcha and the PDF
matches the known saved count, or (b) the portal clearly asks for a new
captcha (documented, sanitised HTML kept). Ledger hits stay within budget.

Anomaly (STOP immediately, do not start a 1579 end-to-end):
  - error-page PDF / 'Please try after sometime';
  - daily-limit page;
  - printed certificate does not match the known saved count / window;
  - hit budget exceeded.

Run order when later approved: exp1 must have finished first; only then exp2;
only then a 1579 end-to-end. Total budget across both experiments ~15 hits.

This script makes no portal calls unless --go is passed *and*
AI_LEGAL_EC_LIVE_EXPERIMENT=1 is set.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime

HIT_BUDGET = 7  # health + session + captcha + GET reload + village + search + print
KNOWN_COUNTS = {
    "full_to_12-Nov-2026": 194,
    "full_to_30-Nov-2026": 206,
}


def _die(msg: str, out_dir: str, ledger: dict, step: str) -> int:
    rec = {"anomaly": True, "step": step, "reason": msg, "ledger": ledger,
           "stopped": True, "at": datetime.now().isoformat()}
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "exp2_anomaly.json"), "w", encoding="utf-8") as fp:
        json.dump(rec, fp, indent=2)
    print("ANOMALY (stopped):", msg, file=sys.stderr)
    return 2


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--go", action="store_true", help="Actually open the portal (also needs AI_LEGAL_EC_LIVE_EXPERIMENT=1)")
    p.add_argument("--plan", help="ec_query_plan.json with known saved leaf counts")
    p.add_argument("--out", default="output/exp2_session_reload", help="Where to write sanitised results")
    p.add_argument("--window", nargs=3, metavar=("START", "END", "COUNT"))
    args = p.parse_args(argv)

    os.makedirs(args.out, exist_ok=True)
    expected = {
        "experiment": "exp2_session_reload",
        "expected_outcome": (
            "After GET of the search page on a validated session, search+print "
            "either works without a new captcha, or the portal clearly demands one. "
            "The printed PDF matches the known saved count."
        ),
        "hypothesis": "H2: reload may or may not need a new captcha; both are findings if the PDF matches",
        "hit_budget": HIT_BUDGET,
        "stop_at_first_anomaly": True,
        "run_order": "exp1 -> exp2 -> 1579 end-to-end (only after both exps pass)",
        "known_reference_counts": KNOWN_COUNTS,
        "window": args.window,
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
