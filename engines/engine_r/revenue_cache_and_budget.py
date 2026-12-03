"""Disk cache (D: drive) & conservative rate-limit guard for Engine R (Phase 1A).

Standing governance & honesty rules encoded explicitly here:
  - TNGIS_CAPTCHA_POLICY = "ONE_TIME_MANUAL_SESSION_LOGIN_ONLY"
    (No per-request automated captcha solving; automated captcha solving is never a
    default and never shipped.)
  - TNGIS_PORTAL_LIMIT_STATUS = "REPORTED_UNVERIFIED_UNKNOWN_UNTIL_MEASURED"
    (Public TNGIS Tamil Nilam GI Viewer guides mention 25 req/hr / 250/day, but
    this is UNVERIFIED on our own account until empirically measured in Phase 2.)
  - TNGIS_SAFE_HOURLY_PLACEHOLDER_CAP = 15 (conservative placeholder cap pending
    Phase 2 measurement).
  - AUTH_ARTIFACTS_NEVER_PERSISTED = True
    (Access/refresh tokens, session key, session id, CSRF token, cookies, password,
    OTP, MFA token and captcha hash must NEVER appear in any cache file, fixture,
    log or commit. Only the sanitized response body (owner name and patta number
    already redacted) may be saved. Enforced by ``assert_no_auth_artifacts``,
    which ``put_cached`` calls before writing.)
  - Login (captcha + password + mobile OTP) is always completed by the human account
    owner on their own phone; no script or agent ever performs it.
  - Cache root defaults under the repo on D: (never C: user profile).
  - Zero network calls in this module; pure local filesystem persistence.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(os.path.dirname(_HERE))

TNGIS_CAPTCHA_POLICY = "ONE_TIME_MANUAL_SESSION_LOGIN_ONLY"
TNGIS_PORTAL_LIMIT_STATUS = "REPORTED_UNVERIFIED_UNKNOWN_UNTIL_MEASURED"
TNGIS_REPORTED_HOURLY_LIMIT_UNVERIFIED: Optional[int] = None  # Public guides say ~25/hr; [UNKNOWN] until measured
TNGIS_SAFE_HOURLY_PLACEHOLDER_CAP = 15
TNGIS_SAFE_DAILY_PLACEHOLDER_CAP = 120

DEFAULT_CACHE_TTL_SECONDS = 30 * 24 * 3600  # 30 days for cached official extracts

AUTH_ARTIFACTS_NEVER_PERSISTED = True
_AUTH_ARTIFACT_KEYS = frozenset(
    k.lower().replace("-", "").replace("_", "")
    for k in (
        "access_token", "refresh_token", "accessToken", "refreshToken", "token", "bearer",
        "sessionKey", "session_key", "sessionId", "session_id", "X-Session-ID",
        "csrfToken", "csrf_token", "X-CSRF-Token", "X-XSRF-TOKEN",
        "Authorization", "Cookie", "Set-Cookie", "tngis_user_info",
        "password", "otp", "mfaToken", "captchaHash", "captchaId",
    )
)


class AuthArtifactLeakError(ValueError):
    """Raised when a payload about to be persisted contains a login/session artifact."""


def _walk_auth_artifacts(obj: Any, path: str = "$") -> List[str]:
    hits: List[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            norm = str(k).lower().replace("-", "").replace("_", "")
            if norm in _AUTH_ARTIFACT_KEYS:
                hits.append(f"{path}.{k}")
            hits.extend(_walk_auth_artifacts(v, f"{path}.{k}"))
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            hits.extend(_walk_auth_artifacts(v, f"{path}[{i}]"))
    return hits


def assert_no_auth_artifacts(obj: Any) -> None:
    """Refuse to persist any structure carrying tokens, session keys, cookies, OTP or password."""
    hits = _walk_auth_artifacts(obj)
    if hits:
        raise AuthArtifactLeakError(
            "Refusing to persist login/session artifacts (field names only shown): " + ", ".join(hits[:10])
        )


def default_cache_dir() -> str:
    env_dir = os.environ.get("AI_LEGAL_REVENUE_CACHE_DIR", "").strip()
    if env_dir:
        return os.path.abspath(env_dir)
    return os.path.join(_REPO_ROOT, "cache", "engine_r_cache")


def canonical_lookup_key(
    *,
    source: str,
    regime: str,
    district: str,
    taluk: str,
    village_or_town: str,
    ward: str = "",
    block: str = "",
    survey_or_ts_no: str = "",
    subdivision_no: str = "",
) -> str:
    """Stable SHA-256 cache key for a single revenue parcel lookup."""
    parts = [
        str(source or "").strip().lower(),
        str(regime or "").strip().upper(),
        str(district or "").strip().lower(),
        str(taluk or "").strip().lower(),
        str(village_or_town or "").strip().lower(),
        str(ward or "").strip().upper(),
        str(block or "").strip().upper(),
        str(survey_or_ts_no or "").strip().upper(),
        str(subdivision_no or "").strip().upper(),
    ]
    raw = "|".join(parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class RevenueCacheAndBudget:
    """Offline-safe local disk cache + sliding-window rate-limit ledger."""

    def __init__(
        self,
        cache_dir: Optional[str] = None,
        *,
        hourly_cap: int = TNGIS_SAFE_HOURLY_PLACEHOLDER_CAP,
        daily_cap: int = TNGIS_SAFE_DAILY_PLACEHOLDER_CAP,
        ttl_seconds: int = DEFAULT_CACHE_TTL_SECONDS,
    ) -> None:
        self.cache_dir = os.path.abspath(cache_dir or default_cache_dir())
        self.records_dir = os.path.join(self.cache_dir, "records")
        self.budget_path = os.path.join(self.cache_dir, "budget_ledger.json")
        self.hourly_cap = max(1, int(hourly_cap))
        self.daily_cap = max(1, int(daily_cap))
        self.ttl_seconds = max(60, int(ttl_seconds))

    def _ensure_dirs(self) -> None:
        os.makedirs(self.records_dir, exist_ok=True)

    # ------------------------------------------------------------------ Cache
    def get_cached(self, key: str, *, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
        path = os.path.join(self.records_dir, f"{key}.json")
        if not os.path.isfile(path):
            return None
        try:
            with open(path, "r", encoding="utf-8") as fp:
                data = json.load(fp)
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        ts = float(data.get("cached_at_epoch") or 0.0)
        cur = time.time() if now is None else float(now)
        if ts and (cur - ts) > self.ttl_seconds:
            return None
        return data.get("payload")

    def put_cached(self, key: str, payload: Dict[str, Any], *, metadata: Optional[Dict[str, Any]] = None,
                   now: Optional[float] = None) -> str:
        assert_no_auth_artifacts(payload)
        assert_no_auth_artifacts(metadata or {})
        self._ensure_dirs()
        cur = time.time() if now is None else float(now)
        wrapper = {
            "schema_version": "1.0",
            "key": key,
            "cached_at_epoch": cur,
            "cached_at_iso": datetime.fromtimestamp(cur).isoformat(timespec="seconds"),
            "metadata": metadata or {},
            "payload": payload,
        }
        path = os.path.join(self.records_dir, f"{key}.json")
        with open(path, "w", encoding="utf-8") as fp:
            json.dump(wrapper, fp, indent=2, ensure_ascii=False)
        return path

    # ------------------------------------------------------------------ Budget
    def _load_budget(self) -> Dict[str, Any]:
        if not os.path.isfile(self.budget_path):
            return {
                "schema_version": "1.0",
                "captcha_policy": TNGIS_CAPTCHA_POLICY,
                "portal_limit_status": TNGIS_PORTAL_LIMIT_STATUS,
                "placeholder_hourly_cap": self.hourly_cap,
                "placeholder_daily_cap": self.daily_cap,
                "events": [],
            }
        try:
            with open(self.budget_path, "r", encoding="utf-8") as fp:
                data = json.load(fp)
            if isinstance(data, dict) and isinstance(data.get("events"), list):
                return data
        except (OSError, ValueError):
            pass
        return {
            "schema_version": "1.0",
            "captcha_policy": TNGIS_CAPTCHA_POLICY,
            "portal_limit_status": TNGIS_PORTAL_LIMIT_STATUS,
            "placeholder_hourly_cap": self.hourly_cap,
            "placeholder_daily_cap": self.daily_cap,
            "events": [],
        }

    def _save_budget(self, ledger: Dict[str, Any]) -> None:
        self._ensure_dirs()
        with open(self.budget_path, "w", encoding="utf-8") as fp:
            json.dump(ledger, fp, indent=2, ensure_ascii=False)

    def can_make_live_request(self, source: str = "tngis_gi", *, now: Optional[float] = None) -> Tuple[bool, str]:
        """Check whether another live portal request is permitted under the placeholder budget."""
        cur = time.time() if now is None else float(now)
        ledger = self._load_budget()
        events = [e for e in ledger.get("events", []) if str(e.get("source") or "") == source]
        last_hour = [e for e in events if (cur - float(e.get("epoch") or 0.0)) < 3600.0]
        last_day = [e for e in events if (cur - float(e.get("epoch") or 0.0)) < 86400.0]
        if len(last_hour) >= self.hourly_cap:
            return False, (
                f"Hourly placeholder budget reached for {source} "
                f"({len(last_hour)}/{self.hourly_cap} req/hr; portal limit status: {TNGIS_PORTAL_LIMIT_STATUS})"
            )
        if len(last_day) >= self.daily_cap:
            return False, (
                f"Daily placeholder budget reached for {source} "
                f"({len(last_day)}/{self.daily_cap} req/day; portal limit status: {TNGIS_PORTAL_LIMIT_STATUS})"
            )
        return True, f"OK ({len(last_hour)}/{self.hourly_cap} hr, {len(last_day)}/{self.daily_cap} day)"

    def record_live_request(
        self,
        source: str,
        *,
        endpoint: str = "",
        lookup_key: str = "",
        status: str = "OK",
        now: Optional[float] = None,
    ) -> Dict[str, Any]:
        cur = time.time() if now is None else float(now)
        ledger = self._load_budget()
        # Retain last 30 days of events
        kept: List[Dict[str, Any]] = [
            e for e in ledger.get("events", [])
            if (cur - float(e.get("epoch") or 0.0)) <= 30 * 86400.0
        ]
        ev = {
            "epoch": cur,
            "timestamp": datetime.fromtimestamp(cur).isoformat(timespec="seconds"),
            "source": source,
            "endpoint": endpoint,
            "lookup_key": lookup_key,
            "status": status,
        }
        kept.append(ev)
        ledger["events"] = kept
        ledger["captcha_policy"] = TNGIS_CAPTCHA_POLICY
        ledger["portal_limit_status"] = TNGIS_PORTAL_LIMIT_STATUS
        ledger["placeholder_hourly_cap"] = self.hourly_cap
        ledger["placeholder_daily_cap"] = self.daily_cap
        self._save_budget(ledger)
        return ev

    def budget_summary(self, source: str = "tngis_gi", *, now: Optional[float] = None) -> Dict[str, Any]:
        cur = time.time() if now is None else float(now)
        ledger = self._load_budget()
        events = [e for e in ledger.get("events", []) if str(e.get("source") or "") == source]
        last_hour = sum(1 for e in events if (cur - float(e.get("epoch") or 0.0)) < 3600.0)
        last_day = sum(1 for e in events if (cur - float(e.get("epoch") or 0.0)) < 86400.0)
        return {
            "source": source,
            "used_last_hour": last_hour,
            "hourly_placeholder_cap": self.hourly_cap,
            "used_last_24h": last_day,
            "daily_placeholder_cap": self.daily_cap,
            "portal_limit_status": TNGIS_PORTAL_LIMIT_STATUS,
            "captcha_policy": TNGIS_CAPTCHA_POLICY,
        }
