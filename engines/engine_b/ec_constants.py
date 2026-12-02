"""
Single source of EC fetch limits and fetch-mode names.

The window cap is 190 records (not the portal's historical 200-record
email-prompt figure). A window is downloaded when countNoRecords <= 190
and split when the count is greater than 190. Override with
AI_LEGAL_EC_MAX_RECORDS if needed; keep one constant in code.
"""

from __future__ import annotations

import os
from typing import Tuple

# Split the date range only when the portal count exceeds this value.
EC_OVERFLOW_THRESHOLD = 190

# Portal banner: "Maximum Limit of 100 request". We count every application
# hit (session init, getVillageDetails, search, print, pdf download) in a
# persistent ledger and stop before starting a hit that would exceed this.
DAILY_REQUEST_BUDGET = 100

# Print attempts per window (a same-window retry is a brand-new session).
# 5 attempts were too expensive (~6 hits each). 3 is the cap.
PRINT_MAX_ATTEMPTS = 3
PRINT_BACKOFF_S: Tuple[int, ...] = (30, 120)

# Circuit breaker: this many consecutive print failures *across windows*
# pause the whole run as PORTAL_UNHEALTHY (resumable).
PRINT_CIRCUIT_BREAKER = 2

# Proportional split: k = ceil(C / SPLIT_TARGET_RECORDS) date-proportional pieces.
SPLIT_TARGET_RECORDS = 160

# First-stage date-split floor (31 days). Overflow at or below this still
# escalates: split down to 1 day, then survey-row split, then OVERFLOW_AT_MIN_SPAN.
MIN_DATE_SPAN_DAYS = 31
ABSOLUTE_MIN_SPAN_DAYS = 1
# Alias kept so older imports keep working.
LEGACY_MIN_SPAN_DAYS = MIN_DATE_SPAN_DAYS

FETCH_MODE_DIRECT = "direct"
FETCH_MODE_BROWSER = "browser"
FETCH_MODE_AUTO = "auto"
FETCH_MODES = (FETCH_MODE_DIRECT, FETCH_MODE_BROWSER, FETCH_MODE_AUTO)

# After this many failed direct prints in auto mode, try the headed/headless
# browser path that clicks the portal's own "generate Encumbrance Certificate" link.
AUTO_BROWSER_AFTER_PRINT_FAILURES = 1

# Official printEC() values (must stay in lockstep with the saved portal JS).
PRINT_ACTION = "directPrintDwnLoad"
PRINT_SCREEN_ID = "700786"
PRINT_TEMPLATE_ID = "8400004"  # printEC sets tmpltMstID=8400004; 8400003 is preview only
PRINT_CONTAINER = "pageContent"

PORTAL_ORIGIN = "https://tnreginet.gov.in"


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


def overflow_threshold() -> int:
    """Effective count cap (default 190)."""
    return _env_int("AI_LEGAL_EC_MAX_RECORDS", EC_OVERFLOW_THRESHOLD)


def daily_request_budget() -> int:
    return _env_int("AI_LEGAL_EC_DAILY_REQUEST_BUDGET", DAILY_REQUEST_BUDGET)


def print_backoffs() -> Tuple[int, ...]:
    raw = (os.environ.get("AI_LEGAL_EC_PRINT_BACKOFF_S") or "").strip()
    if raw == "0":
        return tuple()
    if raw:
        try:
            return tuple(int(x) for x in raw.split(",") if x.strip() != "")
        except ValueError:
            pass
    return PRINT_BACKOFF_S


def normalize_fetch_mode(value: str | None) -> str:
    mode = (value or FETCH_MODE_AUTO).strip().lower()
    if mode not in FETCH_MODES:
        raise ValueError(f"Unknown fetch mode {value!r}; expected one of {FETCH_MODES}")
    return mode


def split_target_records() -> int:
    return _env_int("AI_LEGAL_EC_SPLIT_TARGET", SPLIT_TARGET_RECORDS)


def print_max_attempts() -> int:
    return _env_int("AI_LEGAL_EC_PRINT_MAX_ATTEMPTS", PRINT_MAX_ATTEMPTS)


def print_circuit_breaker() -> int:
    return _env_int("AI_LEGAL_EC_PRINT_CIRCUIT_BREAKER", PRINT_CIRCUIT_BREAKER)


def min_span_days() -> int:
    return _env_int("AI_LEGAL_EC_MIN_SPAN_DAYS", MIN_DATE_SPAN_DAYS)


def absolute_min_span_days() -> int:
    return _env_int("AI_LEGAL_EC_ABSOLUTE_MIN_SPAN_DAYS", ABSOLUTE_MIN_SPAN_DAYS)


# --- print scope (t112u) -----------------------------------------------------
# Evidence (log section 31): the portal's print/download emits the criteria's FULL
# period (SRO + villages + survey rows, 1975..today) and ignores the search window
# (13-Nov Job 05 printed 42 rows for a 23-row window; every 606/206 error page cites
# the full-period count, not the window count). A date split therefore cannot shrink
# a print. "full_period" (default) splits an over-cap query by verbatim survey row
# instead; "window" restores the old date-split planning (use only if a live test
# proves the portal honours the window).
PRINT_SCOPE_FULL_PERIOD = "full_period"
PRINT_SCOPE_WINDOW = "window"


def print_scope() -> str:
    raw = (os.environ.get("AI_LEGAL_EC_PRINT_SCOPE") or "").strip().lower()
    return PRINT_SCOPE_WINDOW if raw in ("window", "windowed", "date") else PRINT_SCOPE_FULL_PERIOD


def rows_first() -> bool:
    """With print_scope=full_period and >1 survey rows: count per row first, skip the
    full-range (usually over-cap) count so the first search of the day is never an
    over-cap search. Set AI_LEGAL_EC_ROWS_FIRST=0 to count the combined query first."""
    return (os.environ.get("AI_LEGAL_EC_ROWS_FIRST") or "1").strip().lower() not in ("0", "false", "no", "off")
