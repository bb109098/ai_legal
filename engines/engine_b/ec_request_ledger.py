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
CATEGORIES = ("session", "getVillageDetails", "search", "print", "download", "captcha")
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

    def status_line(self, day: Optional[str] = None) -> str:
        """One-line budget for the desktop app / CLI. No secrets."""
        snap = self.snapshot(day)
        return (
            f"Portal hits today (IST {snap['day']}): "
            f"{snap['total']} / {snap['budget']} ({snap['remaining']} remaining)"
        )

    def record(self, category: str, n: int = 1, day: Optional[str] = None) -> Dict[str, int]:
        """Increment a category. Refuses (no write) when the hit would exceed the daily budget."""
        if category not in CATEGORIES:
            raise ValueError(f"Unknown ledger category {category!r}")
        day = day or today_ist()
        n = int(n)
        with _LOCK:
            data = load_ledger(self.path)
            days = data.setdefault("days", {})
            rec = _empty_day()
            rec.update(days.get(day) or {})
            rec["total"] = sum(int(rec.get(k) or 0) for k in CATEGORIES)
            if rec["total"] + max(0, n) > self.budget:
                snap = dict(rec)
                snap["budget"] = self.budget
                snap["remaining"] = max(0, self.budget - rec["total"])
                snap["day"] = day
                snap["accepted"] = False
                snap["refused"] = True
                return snap
            rec[category] = int(rec.get(category) or 0) + n
            rec["total"] = sum(int(rec.get(k) or 0) for k in CATEGORIES)
            days[day] = {k: int(rec.get(k) or 0) for k in list(CATEGORIES) + ["total"]}
            save_ledger(self.path, data)
            snap = dict(days[day])
            snap["budget"] = self.budget
            snap["remaining"] = max(0, self.budget - snap["total"])
            snap["day"] = day
            snap["accepted"] = True
            snap["refused"] = False
            return snap


    def get_breaker(self) -> Optional[Dict[str, Any]]:
        with _LOCK:
            data = load_ledger(self.path)
            rec = data.get("circuit_breaker")
            return dict(rec) if isinstance(rec, dict) else None

    def set_breaker(self, reason: str, earliest_retry: str, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Persist PORTAL_UNHEALTHY state so resume/restart honours the pause."""
        rec: Dict[str, Any] = {
            "reason": reason,
            "earliest_retry": earliest_retry,
            "tripped_at": _now_ist().isoformat(),
        }
        if extra:
            rec.update(extra)
        with _LOCK:
            data = load_ledger(self.path)
            data["circuit_breaker"] = rec
            save_ledger(self.path, data)
        return rec

    def clear_breaker(self) -> None:
        with _LOCK:
            data = load_ledger(self.path)
            data.pop("circuit_breaker", None)
            data["consecutive_search_print_failures"] = 0
            save_ledger(self.path, data)

    def breaker_blocks(self, now: Optional[datetime] = None) -> bool:
        rec = self.get_breaker()
        if not rec:
            return False
        raw = rec.get("earliest_retry") or ""
        if not raw:
            return True
        try:
            when = datetime.fromisoformat(raw)
        except ValueError:
            return True
        now = now or _now_ist()
        if when.tzinfo is None and now.tzinfo is not None:
            when = when.replace(tzinfo=now.tzinfo)
        elif when.tzinfo is not None and now.tzinfo is None:
            now = now.replace(tzinfo=when.tzinfo)
        return now < when

    def _failure_count(self) -> int:
        with _LOCK:
            data = load_ledger(self.path)
            return int(data.get("consecutive_search_print_failures") or 0)

    def note_captcha_retry(self) -> int:
        """OCR/captcha retries never increment the search/print breaker."""
        return self._failure_count()

    def note_search_print_success(self) -> None:
        with _LOCK:
            data = load_ledger(self.path)
            data["consecutive_search_print_failures"] = 0
            save_ledger(self.path, data)

    def note_search_print_failure(
        self,
        reason: str = "search/print failure",
        trip_after: Optional[int] = None,
        retry_after_s: int = 600,
    ) -> Dict[str, Any]:
        """Count a consecutive search or print error. Captcha OCR must not call this.

        After `trip_after` consecutive failures (default PRINT_CIRCUIT_BREAKER),
        persist a breaker with reason + earliest retry time.
        """
        try:
            from ec_constants import print_circuit_breaker
            default_trip = print_circuit_breaker()
        except Exception:
            default_trip = 2
        trip_after = int(trip_after if trip_after is not None else default_trip)
        with _LOCK:
            data = load_ledger(self.path)
            n = int(data.get("consecutive_search_print_failures") or 0) + 1
            data["consecutive_search_print_failures"] = n
            tripped = False
            breaker = data.get("circuit_breaker")
            if n >= trip_after:
                earliest = (_now_ist() + timedelta(seconds=int(retry_after_s))).isoformat()
                breaker = {
                    "reason": f"PORTAL_UNHEALTHY: {n} consecutive search/print failures ({reason})",
                    "earliest_retry": earliest,
                    "tripped_at": _now_ist().isoformat(),
                    "consecutive_failures": n,
                }
                data["circuit_breaker"] = breaker
                tripped = True
            save_ledger(self.path, data)
        out = {"consecutive_failures": n, "tripped": tripped, "circuit_breaker": breaker}
        return out

    def mark_daily_limit_logged(self, day: Optional[str] = None) -> Dict[str, int]:
        """Record (once per day) the hit count when the 100-limit page first appears."""
        day = day or today_ist()
        snap = self.snapshot(day)
        with _LOCK:
            data = load_ledger(self.path)
            flags = data.setdefault("daily_limit_first_seen", {})
            if day not in flags:
                flags[day] = {"total": snap["total"], "at": _now_ist().isoformat(), "snapshot": {
                    k: snap.get(k) for k in list(CATEGORIES) + ["total"]
                }}
                save_ledger(self.path, data)
                snap = dict(snap)
                snap["first_seen"] = True
            else:
                snap = dict(snap)
                snap["first_seen"] = False
                snap["first_seen_total"] = flags[day].get("total")
        return snap
