"""Canonical Tamil Nadu official SRO and District name resolver.

Reads ``data/tnreginet_official_sro_master.json`` (all 638 official TNREGINET SROs)
and normalises portal abbreviations (e.g. ``Trichy Joint 1``, ``Trichi Joint III``,
``Chengleput Joint I``, ``Tuticorin Joint I``) into full official Tamil Nadu
Registration Department names suitable for client-facing title scrutiny reports.
"""
from __future__ import annotations

import json
import os
import re
from functools import lru_cache
from typing import Dict, Optional, Tuple

_ENGINES_DIR = os.path.dirname(os.path.abspath(__file__))
_ROOT_DIR = os.path.dirname(_ENGINES_DIR)
_MASTER_CANDIDATES = (
    os.path.join(_ROOT_DIR, "data", "tnreginet_official_sro_master.json"),
    os.path.join(_ROOT_DIR, "tnreginet_official_sro_master.json"),
)

# Official Tamil Nadu Gazette spellings for commonly abbreviated portal names.
_OFFICIAL_PLACE_REPLACEMENTS: Tuple[Tuple[re.Pattern, str], ...] = (
    (re.compile(r"\bTrich[iy]\b", re.I), "Tiruchirappalli"),
    (re.compile(r"\bChengleput\b", re.I), "Chengalpattu"),
    (re.compile(r"\bTuticorin\b", re.I), "Thoothukudi"),
    (re.compile(r"\bDindugal\b", re.I), "Dindigul"),
    (re.compile(r"\bDindugul\b", re.I), "Dindigul"),
    (re.compile(r"\bKarakudi\b", re.I), "Karaikudi"),
    (re.compile(r"\bNagapatinam\b", re.I), "Nagapattinam"),
    (re.compile(r"\bPalayankottai\b", re.I), "Palayamkottai"),
    (re.compile(r"\bTanjore\b", re.I), "Thanjavur"),
    (re.compile(r"\bOoty\b", re.I), "Udhagamandalam"),
    (re.compile(r"\bUthagamandalam\b", re.I), "Udhagamandalam"),
    (re.compile(r"\bCbe\b", re.I), "Coimbatore"),
    (re.compile(r"\bPudukottai\b", re.I), "Pudukkottai"),
    (re.compile(r"\bThiruvalur\b", re.I), "Tiruvallur"),
    (re.compile(r"\bThirunelveli\b", re.I), "Tirunelveli"),
    (re.compile(r"\bKaniyakumari\b", re.I), "Kanniyakumari"),
    (re.compile(r"\bMaiyaladuthurai\b", re.I), "Mayiladuthurai"),
    (re.compile(r"\bSivagengai\b", re.I), "Sivagangai"),
    (re.compile(r"\bViruthachalam\b", re.I), "Vriddhachalam"),
    (re.compile(r"\bDindivanam\b", re.I), "Tindivanam"),
    (re.compile(r"\bArakonam\b", re.I), "Arakkonam"),
    (re.compile(r"\bKancheepuram\b", re.I), "Kanchipuram"),
)

_ROMAN_MAP = {"1": "I", "2": "II", "3": "III", "4": "IV", "5": "V"}
_JOINT_NUM_RE = re.compile(r"(?:\s*-\s*|\s+)Joint\s+([1-5])\b", re.I)
_JOINT_CASE_RE = re.compile(r"(?:\s*-\s*|\s+)joint\s+(I{1,3}|IV|V)\b", re.I)
_CLOSED_SUFFIX_RE = re.compile(r"(?:\s*[-_]\s*|\s+)closed\s*$", re.I)
_SRO_PREFIX_RE = re.compile(
    r"^(?:Sub[\s-]*Registrar(?:'s)?\s+Office(?:\s*,|\s+of|\s+at)?\s*|S\.?R\.?O\.?\s*[:,-]?\s*)",
    re.I,
)


def _norm_key(text: str) -> str:
    s = re.sub(r"\([^)]*\)", "", str(text or ""))
    s = _SRO_PREFIX_RE.sub("", s.strip())
    s = re.sub(r"\bjt\.?\b", "joint", s, flags=re.I)
    s = re.sub(r"\b1\b", "i", s)
    s = re.sub(r"\b2\b", "ii", s)
    s = re.sub(r"\b3\b", "iii", s)
    s = re.sub(r"\b4\b", "iv", s)
    s = re.sub(r"\btrichi\b|\btiruchirappalli\b|\btiruchirapalli\b", "trichy", s, flags=re.I)
    return re.sub(r"[^a-z0-9]+", "", s.lower())


@lru_cache(maxsize=1)
def _load_sro_master() -> Tuple[Dict[str, Dict[str, str]], Dict[str, Dict[str, str]]]:
    by_id: Dict[str, Dict[str, str]] = {}
    by_key: Dict[str, Dict[str, str]] = {}
    path = next((p for p in _MASTER_CANDIDATES if os.path.isfile(p)), None)
    if not path:
        return by_id, by_key
    try:
        with open(path, "r", encoding="utf-8") as fp:
            raw = json.load(fp)
    except Exception:
        return by_id, by_key
    if not isinstance(raw, dict):
        return by_id, by_key
    for dist_label, entries in raw.items():
        dist_clean = str(dist_label or "").split("(")[0].strip()
        for item in entries or []:
            sid = str(item.get("id") or "").strip()
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            rec = {"id": sid, "name": name, "district": dist_clean}
            if sid:
                by_id[sid] = rec
                code = sid.split(":")[0].strip()
                if code:
                    by_id[code] = rec
            k = _norm_key(name)
            if k and k not in by_key:
                by_key[k] = rec
    return by_id, by_key


def _expand_official_spelling(name: str) -> str:
    s = re.sub(r"\s+", " ", str(name or "")).strip()
    if not s:
        return ""
    s = _CLOSED_SUFFIX_RE.sub("", s).strip()
    # Replace underscores used in some portal names (e.g. Arani_Cheyyar) only when unambiguous
    if "_" in s and not s.startswith("_"):
        s = s.replace("_", " - ")
    for pat, repl in _OFFICIAL_PLACE_REPLACEMENTS:
        s = pat.sub(repl, s)
    # Normalise "Joint 1" -> "Joint I", "-Joint I" -> " Joint I", "joint I" -> "Joint I"
    s = _JOINT_NUM_RE.sub(lambda m: f" Joint {_ROMAN_MAP.get(m.group(1), m.group(1))}", s)
    s = _JOINT_CASE_RE.sub(lambda m: f" Joint {m.group(1).upper()}", s)
    # Title-case ALL-CAPS portal names like "NAGAMALAI PUDUKOTTAI"
    if s.isupper() and len(s) > 3:
        s = " ".join(w.capitalize() for w in s.split())
        for pat, repl in _OFFICIAL_PLACE_REPLACEMENTS:
            s = pat.sub(repl, s)
    return re.sub(r"\s+", " ", s).strip()


def official_sro_short(raw_sro: Optional[str], *, sro_id: str = "") -> str:
    """Resolve an abbreviated/portal SRO name or ID to its official short name.

    Example: ``'Trichy Joint 1'`` or ``'20445:1'`` -> ``'Tiruchirappalli Joint I'``.
    """
    raw = str(raw_sro or "").strip()
    if not raw and not sro_id:
        return ""
    by_id, by_key = _load_sro_master()
    rec = None
    if sro_id:
        sid = str(sro_id).strip()
        rec = by_id.get(sid) or by_id.get(sid.split(":")[0].strip())
    cleaned = _SRO_PREFIX_RE.sub("", raw).strip()
    if rec is None and cleaned:
        rec = by_key.get(_norm_key(cleaned))
    base = rec["name"] if rec else cleaned
    return _expand_official_spelling(base)


def official_sro_full(raw_sro: Optional[str], *, sro_id: str = "") -> str:
    """Return full formal title, e.g. ``\"Sub-Registrar's Office, Tiruchirappalli Joint I\"``."""
    short = official_sro_short(raw_sro, sro_id=sro_id)
    return f"Sub-Registrar's Office, {short}" if short else ""


def official_district_name(raw_district: Optional[str]) -> str:
    """Expand abbreviated Tamil Nadu district names, e.g. ``'Trichy'`` -> ``'Tiruchirappalli'``."""
    s = str(raw_district or "").strip()
    if not s:
        return ""
    s = s.split("(")[0].strip()
    s = re.sub(r"\bS\.?R\.?O\.?\b", "", s, flags=re.I).strip()
    return _expand_official_spelling(s)
