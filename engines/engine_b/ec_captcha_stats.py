"""Device-local captcha attempt statistics (gitignored). Never stores captcha text.

Each solve attempt appends one JSON line to ``data/captcha_stats.jsonl``
(override with AI_LEGAL_CAPTCHA_STATS; set it to "off" to disable). A line holds
timings, the outcome class and OCR confidence numbers. For a portal-ACCEPTED code
only its length and a has-digit flag are kept; that is the evidence used to learn
the real character set and length. The code itself, cookies and CSRF are never
written.

Optional, opt-in, local only (AI_LEGAL_CAPTCHA_COLLECT=1): after the portal accepts a
code, keep the image as ``data/captcha_samples/<LABEL>_<hash>.png`` so a labelled set
exists for ``scripts/captcha_eval.py`` or a future small classifier. The folder is
gitignored. Do not commit it.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

STATS_ENV = "AI_LEGAL_CAPTCHA_STATS"
COLLECT_ENV = "AI_LEGAL_CAPTCHA_COLLECT"
_LOCK = threading.Lock()
_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def _now_ist_iso() -> str:
    return datetime.now(timezone(timedelta(hours=5, minutes=30))).isoformat(timespec="seconds")


def stats_path() -> str:
    raw = os.environ.get(STATS_ENV)
    if raw is not None and raw.strip().lower() in ("off", "none", "0", "false"):
        return ""
    if raw and raw.strip():
        return os.path.abspath(raw.strip())
    return os.path.join(_ROOT, "data", "captcha_stats.jsonl")


def samples_dir() -> str:
    return os.path.join(os.path.dirname(stats_path()) or os.path.join(_ROOT, "data"), "captcha_samples")


def record_event(event: Dict[str, Any]) -> None:
    """Append one attempt line. Silent on any I/O problem; never raises."""
    path = stats_path()
    if not path:
        return
    safe = {k: v for k, v in (event or {}).items() if k not in ("code", "text", "captcha", "cookie", "csrf")}
    safe.setdefault("ts", _now_ist_iso())
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with _LOCK, open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(safe, ensure_ascii=False) + "\n")
    except OSError:
        return


def load_events(limit: int = 3000) -> list:
    path = stats_path()
    if not path or not os.path.isfile(path):
        return []
    out = []
    try:
        with open(path, "r", encoding="utf-8") as fh:
            lines = fh.readlines()[-limit:]
    except OSError:
        return []
    for line in lines:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def learned_profile(limit: int = 3000) -> Dict[str, Any]:
    """Evidence from portal-accepted codes: how many, any digit seen, length histogram."""
    n, digit_seen, hist = 0, False, Counter()
    for ev in load_events(limit):
        if ev.get("outcome") != "accepted":
            continue
        n += 1
        if ev.get("code_has_digit"):
            digit_seen = True
        if isinstance(ev.get("code_len"), int):
            hist[ev["code_len"]] += 1
    return {"accepted": n, "digit_seen": digit_seen, "length_hist": dict(hist)}


def summarize(limit: int = 3000) -> Dict[str, Any]:
    """Aggregate success rates and timings for the report / desktop app. No captcha text."""
    evs = load_events(limit)
    ocr = [e for e in evs if e.get("mode") == "OCR"]
    submitted = [e for e in ocr if e.get("submitted")]
    ok = [e for e in submitted if e.get("outcome") == "accepted"]
    rejected_unsubmitted = [e for e in ocr if not e.get("submitted")]
    sessions = {}
    for e in evs:
        sid = e.get("session")
        if sid:
            sessions.setdefault(sid, []).append(e)
    manual_sessions = sum(1 for v in sessions.values() if any(x.get("mode") == "typed" for x in v))
    first_try = sum(1 for v in sessions.values()
                    if [x for x in v if x.get("mode") == "OCR" and x.get("submitted")][:1]
                    and [x for x in v if x.get("mode") == "OCR" and x.get("submitted")][0].get("outcome") == "accepted")

    def _avg(rows, key):
        vals = [r.get(key) for r in rows if isinstance(r.get(key), (int, float))]
        return round(sum(vals) / len(vals), 1) if vals else None

    return {
        "events": len(evs),
        "sessions": len(sessions),
        "ocr_submitted": len(submitted),
        "ocr_accepted": len(ok),
        "ocr_submit_success_rate": round(len(ok) / len(submitted), 3) if submitted else None,
        "ocr_unsubmitted_refreshes": len(rejected_unsubmitted),
        "sessions_first_submit_accepted": first_try,
        "sessions_needing_typed": manual_sessions,
        "avg_ms_fetch": _avg(evs, "fetch_ms"),
        "avg_ms_solve": _avg(ocr, "solve_ms"),
        "avg_ms_verify": _avg(submitted, "verify_ms"),
    }


def collect_accepted_sample(image_bytes: bytes, code: str) -> Optional[str]:
    """Opt-in local labelled sample. Returns the path or None. The folder is gitignored."""
    if os.environ.get(COLLECT_ENV, "").strip().lower() not in ("1", "true", "yes", "on"):
        return None
    if not image_bytes or not code or not stats_path():
        return None
    try:
        d = samples_dir()
        os.makedirs(d, exist_ok=True)
        h = hashlib.sha1(image_bytes).hexdigest()[:10]
        path = os.path.join(d, f"{code}_{h}.png")
        with open(path, "wb") as fh:
            fh.write(image_bytes)
        return path
    except OSError:
        return None
