"""Device-local cache of CERTIFIED historical EC windows.

Only windows whose date_end is strictly before the run's as-on date (or today
if as-on is omitted) and whose status is CERTIFIED under in-window rules are
stored. The key is (sro, villages, surveys, date_start, date_end). The PDF
bytes are hashed (sha256) on put and checked on get.

The cache lives on this device (default <repo>/.ec_window_cache/, gitignored).
It is not a server. Disable with AI_LEGAL_EC_WINDOW_CACHE=0.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from datetime import datetime
from typing import Any, Dict, List, Optional

CACHE_ENV = "AI_LEGAL_EC_WINDOW_CACHE"
CACHE_DIR_ENV = "AI_LEGAL_EC_WINDOW_CACHE_DIR"


def _default_dir() -> str:
    raw = (os.environ.get(CACHE_DIR_ENV) or "").strip()
    if raw:
        return os.path.abspath(raw)
    return os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".ec_window_cache"))


def is_enabled() -> bool:
    return (os.environ.get(CACHE_ENV) or "1").strip() != "0"


def _parse_date(raw: str):
    if not raw:
        return None
    for fmt in ("%d-%b-%Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(str(raw).strip(), fmt).date()
        except ValueError:
            continue
    return None


def is_immutable_past_window(date_end: str, as_on_date: str = "") -> bool:
    """True only when date_end is strictly before as_on (or today if as_on is blank)."""
    end = _parse_date(date_end)
    if not end:
        return False
    as_on = _parse_date(as_on_date) if as_on_date else datetime.now().date()
    if as_on_date and as_on is None:
        return False
    return end < as_on


def build_key(
    sro: str,
    villages: List[str],
    surveys: List,
    date_start: str,
    date_end: str,
) -> str:
    def _survey_token(item) -> str:
        if isinstance(item, (list, tuple)):
            return "/".join(str(x).strip() for x in item if str(x).strip())
        return str(item).strip()

    payload = {
        "sro": str(sro or "").strip().lower(),
        "villages": sorted({str(v).strip().lower() for v in (villages or []) if str(v).strip()}),
        "surveys": sorted({_survey_token(s).lower() for s in (surveys or []) if _survey_token(s)}),
        "date_start": str(date_start or "").strip(),
        "date_end": str(date_end or "").strip(),
    }
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def pdf_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


class ECWindowCache:
    """Disk-backed cache for immutable certified EC window PDFs (device-local)."""

    def __init__(self, cache_dir: Optional[str] = None):
        self.cache_dir = os.path.abspath(cache_dir or _default_dir())

    def _paths(self, key: str):
        return (
            os.path.join(self.cache_dir, f"{key}.json"),
            os.path.join(self.cache_dir, f"{key}.pdf"),
        )

    def put(
        self,
        sro: str,
        villages: List[str],
        surveys: List,
        date_start: str,
        date_end: str,
        pdf_path: str,
        phase1_count: Any,
        as_on_date: str = "",
        identity: Optional[Dict[str, Any]] = None,
        status: str = "CERTIFIED",
    ) -> Optional[Dict[str, Any]]:
        if not is_enabled():
            return None
        if status != "CERTIFIED":
            return None
        if not is_immutable_past_window(date_end, as_on_date):
            return None
        if not pdf_path or not os.path.isfile(pdf_path):
            return None
        digest = pdf_sha256(pdf_path)
        key = build_key(sro, villages, surveys, date_start, date_end)
        os.makedirs(self.cache_dir, exist_ok=True)
        meta_path, pdf_dest = self._paths(key)
        shutil.copy2(pdf_path, pdf_dest)
        rec = {
            "key": key,
            "sro": sro,
            "villages": list(villages or []),
            "surveys": list(surveys or []),
            "date_start": date_start,
            "date_end": date_end,
            "as_on_date": as_on_date,
            "phase1_count": phase1_count,
            "status": "CERTIFIED",
            "pdf_sha256": digest,
            "identity": identity or {},
        }
        tmp = meta_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(rec, fh, indent=2, ensure_ascii=False)
        os.replace(tmp, meta_path)
        return rec

    def get(
        self,
        sro: str,
        villages: List[str],
        surveys: List,
        date_start: str,
        date_end: str,
        dest_pdf_path: str,
        as_on_date: str = "",
    ) -> Optional[Dict[str, Any]]:
        if not is_enabled():
            return None
        if not is_immutable_past_window(date_end, as_on_date):
            return None
        key = build_key(sro, villages, surveys, date_start, date_end)
        meta_path, pdf_src = self._paths(key)
        if not os.path.isfile(meta_path) or not os.path.isfile(pdf_src):
            return None
        try:
            with open(meta_path, "r", encoding="utf-8") as fh:
                rec = json.load(fh)
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(rec, dict) or rec.get("status") != "CERTIFIED":
            return None
        expected = rec.get("pdf_sha256") or ""
        actual = pdf_sha256(pdf_src)
        if not expected or actual != expected:
            return None
        os.makedirs(os.path.dirname(os.path.abspath(dest_pdf_path)) or ".", exist_ok=True)
        shutil.copy2(pdf_src, dest_pdf_path)
        rec = dict(rec)
        rec["pdf_sha256"] = actual
        rec["cache_hit"] = True
        rec["pdf_saved"] = dest_pdf_path
        return rec
