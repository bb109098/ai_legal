"""Print a ViewChitta fill plan (JSON) from deed place names, using public TNGIS lists only.

Examples (live calls happen only with --live):
  python tools/viewchitta_filler/make_plan.py --live --form-type Chitta \
      --district Tiruchirappalli --taluk Lalgudi --village "Neikuppai (S)" --survey 100 --subdivision 1
Then on the ViewChitta page: window.__VC_PLAN = <printed JSON>; and paste viewchitta_filler.js.
The plan never contains a mobile number, OTP, captcha, or any password.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from engines.engine_r.revenue_cache_and_budget import RevenueCacheAndBudget  # noqa: E402
from engines.engine_r.tngis_public_codes import (  # noqa: E402
    build_live_fetcher,
    build_viewchitta_fill_plan,
    resolve_rural_case,
    resolve_urban_case,
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true", help="allow anonymous public TNGIS GET calls")
    ap.add_argument("--form-type", default="Chitta")
    ap.add_argument("--area", choices=["rural", "urban"], default="rural")
    ap.add_argument("--district", required=True)
    ap.add_argument("--taluk", required=True, help="name, or digits for an urban-only taluk such as 01")
    ap.add_argument("--village", default="")
    ap.add_argument("--town", default="")
    ap.add_argument("--ward", default="")
    ap.add_argument("--block", default="")
    ap.add_argument("--survey", required=True)
    ap.add_argument("--subdivision", default=None)
    ap.add_argument("--budget-dir", default=os.path.join(".tngis_cache", "budget"))
    a = ap.parse_args()
    if not a.live:
        print("Refusing to call the network without --live.", file=sys.stderr)
        return 2
    fetch = build_live_fetcher(RevenueCacheAndBudget(cache_dir=a.budget_dir))
    if a.area == "rural":
        res = resolve_rural_case(fetch, district=a.district, taluk=a.taluk, village=a.village, survey=a.survey, subdivision=a.subdivision)
    else:
        res = resolve_urban_case(fetch, district=a.district, taluk=a.taluk, town=a.town, ward_label=a.ward, block=a.block, survey=a.survey, subdivision=a.subdivision)
    print(json.dumps({"resolved": res}, ensure_ascii=False, indent=1), file=sys.stderr)
    try:
        print(json.dumps(build_viewchitta_fill_plan(res, form_type=a.form_type), ensure_ascii=False))
    except ValueError as e:
        print(f"No fill plan: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
