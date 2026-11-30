"""Persistent per-day portal request ledger (Asia/Calcutta days)."""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from ec_constants import daily_request_budget

def _now_ist() -> datetime:
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Asia/Calcutta"))
    except Exception:
        return datetime.now(timezone(timedelta(hours=5, minutes=30)))
CATEGORIES = ("session", "getVillageDetails", "search", "print", "download")
_LOCK = threading.Lock()

LEDGER_FILENAME = "ec_request_ledger.json"


def today_ist(now: Optional[datetime] = None) -> str:
    dt = now or _now_ist()
    if dt.tzinfo is None:
        dt = _now_ist().replace(hour=dt.hour, minute=dt.minute, second=dt.second, microsecond=dt.microsecond)
    return dt.strftime("%Y-%m-%d")


def default_ledger_path(output_dir: str = "") -> str:
    if output_dir:
        return os.path.join(os.path.abspath(output_dir), LEDGER_FILENAME)
    here = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "output"))
    return os.path.join(here, LEDGER_FILENAME)


def _empty_day() -> Dict[str, int]:
    d = {k: 0 for k in CATEGORIES}
    d["total"] = 0
    return d


def load_ledger(path: str) -> Dict[str, Any]:
    if path and os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                data.setdefault("days", {})
                return data
        except (OSError, json.JSONDecodeError):
            pass
    return {"days": {}}


def save_ledger(path: str, data: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


class RequestLedger:
    def __init__(self, path: str = "", budget: Optional[int] = None):
        self.path = path or default_ledger_path()
        self.budget = int(budget if budget is not None else daily_request_budget())

    def snapshot(self, day: Optional[str] = None) -> Dict[str, int]:
        day = day or today_ist()
        with _LOCK:
            data = load_ledger(self.path)
            rec = dict(_empty_day())
            rec.update(data.get("days", {}).get(day) or {})
            rec["total"] = int(rec.get("total") or sum(int(rec.get(k) or 0) for k in CATEGORIES))
            rec["budget"] = self.budget
            rec["remaining"] = max(0, self.budget - rec["total"])
            rec["day"] = day
            return rec

    def remaining(self, day: Optional[str] = None) -> int:
        return self.snapshot(day)["remaining"]

    def can_afford(self, n: int = 1, day: Optional[str] = None) -> bool:
        return self.remaining(day) >= max(0, int(n))

    def record(self, category: str, n: int = 1, day: Optional[str] = None) -> Dict[str, int]:
        if category not in CATEGORIES:
            raise ValueError(f"Unknown ledger category {category!r}")
        day = day or today_ist()
        with _LOCK:
            data = load_ledger(self.path)
            days = data.setdefault("days", {})
            rec = _empty_day()
            rec.update(days.get(day) or {})
            rec[category] = int(rec.get(category) or 0) + int(n)
            rec["total"] = sum(int(rec.get(k) or 0) for k in CATEGORIES)
            days[day] = {k: int(rec.get(k) or 0) for k in list(CATEGORIES) + ["total"]}
            save_ledger(self.path, data)
            snap = dict(days[day])
            snap["budget"] = self.budget
            snap["remaining"] = max(0, self.budget - snap["total"])
            snap["day"] = day
            return snap
