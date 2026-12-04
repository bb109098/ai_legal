"""IST clock, jitter, and the run-level as-on date."""
from __future__ import annotations

import os
import random
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

try:
    from zoneinfo import ZoneInfo
    IST = ZoneInfo("Asia/Calcutta")
except Exception:
    IST = timezone(timedelta(hours=5, minutes=30))


def now_ist(now: Optional[datetime] = None) -> datetime:
    if now is not None:
        if now.tzinfo is None:
            return now.replace(tzinfo=IST)
        return now.astimezone(IST)
    return datetime.now(IST)


def pin_as_on_date(now: Optional[datetime] = None) -> str:
    """Portal-format date (DD-Mon-YYYY) pinned at run start in IST."""
    return now_ist(now).strftime("%d-%b-%Y")


def jitter_seconds() -> float:
    raw = (os.environ.get("AI_LEGAL_EC_JITTER_S") or "").strip()
    if raw == "0":
        return 0.0
    if raw:
        try:
            parts = [float(x) for x in raw.split(",") if x.strip() != ""]
            if len(parts) == 1:
                return max(0.0, parts[0])
            if len(parts) >= 2:
                lo, hi = parts[0], parts[1]
                if hi < lo:
                    lo, hi = hi, lo
                return random.uniform(lo, hi)
        except ValueError:
            pass
    return random.uniform(2.0, 5.0)


def sleep_jitter() -> float:
    delay = jitter_seconds()
    if delay:
        time.sleep(delay)
    return delay
