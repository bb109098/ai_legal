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
    """Default off. One combined count is made first, so a period already within
    the record limit is printed once instead of asking for a captcha per survey.
    Per-survey searches happen only when that count is over the limit.
    Set AI_LEGAL_EC_ROWS_FIRST=1 to count each survey row first and never make
    an over-cap search."""
    return (os.environ.get("AI_LEGAL_EC_ROWS_FIRST") or "0").strip().lower() in ("1", "true", "yes", "on")

# REST EC path (official-app JSON under /portal/rest/). The website path keeps
# EC_OVERFLOW_THRESHOLD = 190. These values do not change website behaviour
# and do not make REST the default Engine B route.
#
# Owner / CTO review (t143u, WP-3/4): download only when the record count is
# strictly below 180 (count <= 179). Split when count >= 180. Aim each split
# at ~160 so slices are not tight against the cap. MailEC is not used.
EC_REST_OVERFLOW_THRESHOLD = 180
EC_REST_MAX_DOWNLOAD_RECORDS = 179
EC_REST_SPLIT_TARGET_RECORDS = 160
EC_REST_MIN_SPAN_DAYS = 1
EC_REST_MAX_BISECTION_DEPTH = 10
EC_REST_COOLDOWN_S = 3.0
EC_REST_COOLDOWN_JITTER_S = 2.0


def rest_overflow_threshold() -> int:
    """Split when the count is at or above this value (default 180)."""
    return _env_int("AI_LEGAL_EC_REST_MAX_RECORDS", EC_REST_OVERFLOW_THRESHOLD)


def rest_max_download_records() -> int:
    """Largest count that may be kept as a single downloaded window."""
    return rest_overflow_threshold() - 1


def rest_split_target_records() -> int:
    return _env_int("AI_LEGAL_EC_REST_SPLIT_TARGET", EC_REST_SPLIT_TARGET_RECORDS)


def rest_min_span_days() -> int:
    return _env_int("AI_LEGAL_EC_REST_MIN_SPAN_DAYS", EC_REST_MIN_SPAN_DAYS)


def rest_max_bisection_depth() -> int:
    return _env_int("AI_LEGAL_EC_REST_MAX_BISECTION_DEPTH", EC_REST_MAX_BISECTION_DEPTH)


def _env_float_ec(name: str, default: float) -> float:
    try:
        return max(0.0, float(os.environ.get(name, "") or default))
    except ValueError:
        return default


def rest_cooldown_s() -> float:
    """Pause between two EC REST searches (seconds)."""
    return _env_float_ec("AI_LEGAL_EC_REST_COOLDOWN_S", EC_REST_COOLDOWN_S)


def rest_cooldown_jitter_s() -> float:
    return _env_float_ec("AI_LEGAL_EC_REST_COOLDOWN_JITTER_S", EC_REST_COOLDOWN_JITTER_S)


# ---------------------------------------------------------------------------
# EC search start floor (portal windows). Product default: 01-Jan-1990.
# End of every window is capped at yesterday (Asia/Calcutta) at execute time.
# Pre-floor history is expected via PR/citation deed fetch only (no Delta EC
# for geography revealed only by a pre-floor PR). Override with
# AI_LEGAL_EC_START_DATE (not earlier than archival min 01-Jan-1975).
# ---------------------------------------------------------------------------
EC_SYSTEM_START_DATE_DEFAULT = "01-Jan-1990"
EC_SYSTEM_START_DATE_ARCHIVAL_MIN = "01-Jan-1975"
ENV_EC_START_DATE = "AI_LEGAL_EC_START_DATE"


def ec_system_start_date() -> str:
    """Effective EC search floor (DD-Mon-YYYY). Invalid env values fall back to default."""
    import re
    from datetime import datetime

    archival = datetime.strptime(EC_SYSTEM_START_DATE_ARCHIVAL_MIN, "%d-%b-%Y")
    raw = (os.environ.get(ENV_EC_START_DATE) or "").strip()
    if not raw:
        return EC_SYSTEM_START_DATE_DEFAULT
    for fmt in ("%d-%b-%Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            dt = datetime.strptime(raw, fmt)
            if dt < archival:
                return EC_SYSTEM_START_DATE_ARCHIVAL_MIN
            return dt.strftime("%d-%b-%Y")
        except ValueError:
            continue
    if re.match(r"^\d{4}$", raw):
        try:
            dt = datetime.strptime(f"01-Jan-{raw}", "%d-%b-%Y")
            if dt < archival:
                return EC_SYSTEM_START_DATE_ARCHIVAL_MIN
            return dt.strftime("%d-%b-%Y")
        except ValueError:
            pass
    return EC_SYSTEM_START_DATE_DEFAULT


def ec_system_start_year() -> int:
    """Integer year of the effective EC floor (for pre-floor PR / Delta decisions)."""
    start = ec_system_start_date()
    try:
        return int(start.split("-")[-1])
    except Exception:
        return 1990


def ec_system_end_date(today=None) -> str:
    """Last day allowed on an EC search: yesterday in Asia/Calcutta (DD-Mon-YYYY)."""
    from datetime import datetime, timedelta

    if today is None:
        try:
            from zoneinfo import ZoneInfo

            today = datetime.now(ZoneInfo("Asia/Calcutta")).date()
        except Exception:
            today = datetime.now().date()
    if isinstance(today, datetime):
        today = today.date()
    return (today - timedelta(days=1)).strftime("%d-%b-%Y")


def ec_coverage_disclosure(start_date: str | None = None) -> str:
    """Honest coverage sentence for opinions / bundle README."""
    start = start_date or ec_system_start_date()
    end = ec_system_end_date()
    base = (
        f"Encumbrance Certificate searches in this run are planned from {start} "
        f"to {end} (day before generation). History before {start} is not covered "
        "by EC windows and is expected only via prior-deed / PR citations and fetched parent deeds."
    )
    if start == EC_SYSTEM_START_DATE_DEFAULT and not (os.environ.get(ENV_EC_START_DATE) or "").strip():
        return base
    return base + f" Floor override: {ENV_EC_START_DATE}."


# ---------------------------------------------------------------------------
# Ward / Block (TSLR municipal) EC search — OFF by product decision
# ---------------------------------------------------------------------------
# Owner: do not plan or execute TNREGINET Ward/Block Wise EC searches. They burn
# captchas on WARD_NOT_FOUND / WARD_BLOCK_UNRESOLVED and are not required for the
# survey-wise scrutiny path. Set AI_LEGAL_ENABLE_WARD_BLOCK_EC=1 to re-enable.
ENABLE_WARD_BLOCK_EC_SEARCH = False
ENV_ENABLE_WARD_BLOCK_EC = "AI_LEGAL_ENABLE_WARD_BLOCK_EC"


def ward_block_ec_search_enabled() -> bool:
    import os
    env = (os.environ.get(ENV_ENABLE_WARD_BLOCK_EC) or "").strip().lower()
    if env in ("1", "true", "yes", "on"):
        return True
    if env in ("0", "false", "no", "off"):
        return False
    return bool(ENABLE_WARD_BLOCK_EC_SEARCH)


# ---------------------------------------------------------------------------
# Engine B route: official-app REST is the default; website+captcha is fallback
# ---------------------------------------------------------------------------
EC_ROUTE_REST = "rest"
EC_ROUTE_WEBSITE = "website"
EC_ROUTE_DEFAULT = EC_ROUTE_REST
ENV_EC_ROUTE = "AI_LEGAL_EC_ROUTE"


def normalize_ec_route(value: str | None) -> str:
    text = (value or "").strip().lower()
    if text in ("", "default", "auto"):
        import os
        env = os.environ.get(ENV_EC_ROUTE, "").strip().lower()
        text = env or EC_ROUTE_DEFAULT
    if text in ("web", "website", "portal", "captcha"):
        return EC_ROUTE_WEBSITE
    if text in ("rest", "app", "official-app", "official_app"):
        return EC_ROUTE_REST
    return EC_ROUTE_DEFAULT


# ---------------------------------------------------------------------------
# Engine A document-wise route: official-app REST is the default; website+captcha is fallback
# ---------------------------------------------------------------------------
DOC_ROUTE_REST = "rest"
DOC_ROUTE_WEBSITE = "website"
DOC_ROUTE_DEFAULT = DOC_ROUTE_REST
ENV_DOC_ROUTE = "AI_LEGAL_DOC_ROUTE"
ENV_REST_DOCWISE = "AI_LEGAL_REST_DOCWISE"


def normalize_doc_route(value: str | None = None) -> str:
    text = (value or "").strip().lower()
    if text in ("", "default", "auto"):
        import os
        env = os.environ.get(ENV_DOC_ROUTE, "").strip().lower()
        if env:
            text = env
        elif os.environ.get(ENV_REST_DOCWISE, "").strip().lower() in ("1", "true", "yes", "on"):
            return DOC_ROUTE_REST
        else:
            text = DOC_ROUTE_DEFAULT
    if text in ("rest", "app", "official-app", "official_app"):
        return DOC_ROUTE_REST
    if text in ("web", "website", "portal", "captcha"):
        return DOC_ROUTE_WEBSITE
    return DOC_ROUTE_DEFAULT


