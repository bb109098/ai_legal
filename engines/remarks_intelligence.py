"""
remarks_intelligence.py - Full Remarks Deterministic Consumer (Main Deed + All PR Deeds)
========================================================================================
Consumes the complete, untruncated text of `document_remarks` and every
`schedules[].schedule_remarks_full` on a Main Deed or PR Deed (whether extracted from a
TNREGINET `getDocument` PDF or an EC ledger entry) and surfaces structured details:

- Rural survey / subdivision numbers cited in remarks (old, new, parent, layout surveys)
  while avoiding dates, document numbers, door numbers, and TSLR numbers.
- Prior / referenced document numbers (`doc_no/year`) cited in remarks.
- Urban TSLR references (Ward / Block / T.S. No.) via `TSLRUrbanParser`.
- Layout approvals (DTCP / LPA / CMDA / Panchayat / Corporation) and road/park gift deeds.
- Extent / area figures mentioned in remarks (normalized to sq.ft, cents, acres).
- SRO mentions (`R/<SRO>/Book 1/...` or `<Name> SRO`).
- Plot / flat / door identifiers via `identity_utils.parse_remarks_identity`.
- Layout formation / promoter indicators.

Zero-LLM, 100% deterministic. Never truncates input remarks.
"""
from __future__ import annotations

import os
import re
import sys
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

_HERE = os.path.dirname(os.path.abspath(__file__))
_ENG_B = os.path.join(_HERE, "engine_b")
for _p in (_HERE, _ENG_B):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from identity_utils import parse_remarks_identity  # noqa: E402
from pdf_deterministic_extractor import PDFDeterministicExtractor  # noqa: E402
from tslr_urban_parser import TSLRUrbanParser  # noqa: E402

SQFT_PER_ACRE = 43560.0
SQFT_PER_CENT = 435.6

# Survey keyword anchors in English & Tamil remarks.
# Intentionally excludes T.S.No / TSLR / Town Survey (handled by TSLRUrbanParser).
_SURVEY_ANCHOR_RE = re.compile(
    r"(?P<qual>(?:old|new|parent|former|pre[\s\-]*udr|layout|பழைய|புதிய|பழய|முன்|மனை\s*பிரிவு)\s*)?"
    r"(?P<kw>"
    r"(?:r\.?\s*s\.?\s*f\.?|r\.?\s*s\.?|o\.?\s*s\.?|n\.?\s*s\.?|s\.?\s*f\.?|sy\.?|s\.?)\s*nos?\.?"
    r"|survey\s*(?:field\s*)?nos?\.?"
    r"|ரீ\.?\s*சர்வே\s*(?:எண்(?:கள்)?|நெ)"
    r"|சர்வே\s*(?:எண்(?:கள்)?|நெ|நம்பர்)"
    r"|புல\s*(?:எண்(?:கள்)?|நெ|நம்பர்)"
    r")"
    r"[\s:\-\.=]*"
    r"(?P<tail>[0-9][0-9A-Za-z\u0B80-\u0BFF\s,/\.\-&மற்றும்and]{0,110})",
    re.IGNORECASE | re.UNICODE,
)

# Individual survey/subdivision token inside a matched tail (e.g., 173/2H, 173/2, 45/1A2, 274/1A3A, 274/1A3B1).
# Must capture the full alphanumeric subdivision chain and never backtrack into a truncated prefix like 274/1.
_SURVEY_PAIR_RE = re.compile(
    r"(?<![0-9A-Za-z/])(\d{1,4})\s*/\s*(\d{1,3}(?:[A-Za-z0-9]{0,8})|[A-Za-z]\d{0,2}[A-Za-z0-9]{0,6})(?![0-9A-Za-z/])"
)

# Stop parsing a survey list tail if we cross into a document/date/plot/TS/extent/share/boundary keyword.
_SURVEY_TAIL_STOP_RE = re.compile(
    r"(?:doc(?:ument)?\s*no|reg\.?\s*no|dt\.?|dated|plot\s*no|flat\s*no|door\s*no|"
    r"t\.?\s*s\.?\s*no|tslr|ward|block|dtcp|l\.?\s*p\.?\s*a|cmda|patta|"
    r"share|undivided|uds|extent|boundaries|east|west|north|south|sq\.?\s*ft|acre|cent|"
    r"ஆவண\s*எண்|பத்திர\s*எண்|மனை\s*எண்|கதவு\s*எண்|பட்டா|வார்டு|பிளாக்|டி\.?\s*எஸ்|"
    r"பங்கு|பாகம்|சென்ட்|ஏக்கர்|சதுர|விஸ்தீரணம்|எல்லை|கிழக்கு|மேற்கு|வடக்கு|தெற்கு)",
    re.IGNORECASE | re.UNICODE,
)

_TS_PRECEDING_RE = re.compile(r"(?:^|[\s,\(\-\.])(?:t\.?\s*|டி\.?\s*)$", re.IGNORECASE | re.UNICODE)
_FRACTION_AFTER_RE = re.compile(
    r"^\s*(?:share|part|portion|undivided|uds|cent|cents|acre|acres|ground|பங்கு|பாகம்|சென்ட்|ஏக்கர்|பகுதி)\b",
    re.IGNORECASE | re.UNICODE,
)

# Document number citations in remarks (English + Tamil + TNREGINET R/SRO/Book 1/doc/year).
_BOOK_PATH_DOC_RE = re.compile(
    r"\bR\s*/\s*([^/\n]{2,60}?)\s*/\s*Book\s*\d+\s*/\s*(\d{1,6})\s*/\s*((?:19|20)\d{2})\b",
    re.IGNORECASE,
)

_REMARKS_DOC_RE = re.compile(
    r"(?:doc(?:ument)?\s*(?:no\.?|number|#)?|"
    r"pr\s*(?:no\.?|number)?|"
    r"prior\s*(?:deed|doc(?:ument)?)\s*(?:no\.?)?|"
    r"parent\s*(?:deed|doc(?:ument)?)\s*(?:no\.?)?|"
    r"sale\s*deed\s*(?:no\.?)?|"
    r"settlement\s*deed\s*(?:no\.?)?|"
    r"partition\s*deed\s*(?:no\.?)?|"
    r"gift\s*deed\s*(?:no\.?)?|"
    r"power\s*(?:of\s*attorney\s*)?deed\s*(?:no\.?)?|"
    r"reg(?:istration)?\.?\s*(?:doc\.?\s*)?no\.?|"
    r"ஆவண\s*(?:எண்|நெ|நம்பர்)|"
    r"பத்திர\s*(?:எண்|நெ|நம்பர்)|"
    r"முந்தைய\s*ஆவண\s*(?:எண்|நெ)?|"
    r"கிரய\s*ஆவண\s*(?:எண்|நெ)?|"
    r"தான\s*(?:பத்திர|ஆவண)\s*(?:எண்|நெ)?|"
    r"பாகப்பிரிவினை\s*ஆவண\s*(?:எண்|நெ)?)"
    r"[\s:\-\.=]*(?:no\.?\s*)?(\d{1,6})\s*/\s*((?:19|20)\d{2})",
    re.IGNORECASE | re.UNICODE,
)

# Layout approval references (DTCP / LPA / CMDA / Panchayat / Corporation / Director of Town Planning).
_LAYOUT_APPROVAL_RE = re.compile(
    r"(?:(?:d\.?\s*t\.?\s*c\.?\s*p\.?|l\.?\s*p\.?\s*a\.?|c\.?\s*m\.?\s*d\.?\s*a\.?|"
    r"d\.?\s*t\.?\s*p\.?|t\.?\s*c\.?\s*p\.?|ma\.?\s*va\.?\s*no\.?|"
    r"டி\.?\s*டி\.?\s*சி\.?\s*பி\.?|எல்\.?\s*பி\.?\s*ஏ\.?|சி\.?\s*எம்\.?\s*டி\.?\s*ஏ\.?|"
    r"மனை\s*ப்பிரிவு\s*(?:அங்கீகார|ஒப்புதல்)\s*எண்|"
    r"layout\s*approval\s*(?:no\.?|number)?|"
    r"approval\s*(?:no\.?|rc\.?\s*no\.?))"
    r"(?:\s*(?:approval|sanction|rc\.?|l\.?p\.?/?|ma\.?\s*va\.?|no\.?|number|எண்)\.?\s*){0,3}"
    r"[\s:\-\./]*[A-Za-z0-9/\-\(\)\.]{2,40})",
    re.IGNORECASE | re.UNICODE,
)

# Road / park / OSR gift deed mentions in layout remarks.
_ROAD_GIFT_RE = re.compile(
    r"(?:(?:road|park|osr|open\s*space|public\s*purpose)\s*(?:gift|handover)\s*(?:deed)?|"
    r"சாலை\s*தான|பூங்கா\s*தான|பொது\s*உபயோக\s*தான)"
    r"[^,;\n]{0,80}",
    re.IGNORECASE | re.UNICODE,
)

# Layout formation / promoter keywords.
_LAYOUT_INDICATOR_RE = re.compile(
    r"\b(?:layout|lay\s*out|dtcp|l\.?p\.?a\.?|cmda|promoter|approved\s*plot|road\s*gift|osr)\b|"
    r"மனை\s*ப்பிரிவு|மனை\s*பிரிவு|அங்கீகரிக்கப்பட்ட\s*மனை|டி\.?\s*டி\.?\s*சி\.?\s*பி|சாலை\s*தான",
    re.IGNORECASE | re.UNICODE,
)

# Explicit extent phrases inside remarks (number + area unit).
_REMARKS_EXTENT_RE = re.compile(
    r"(\d[\d,]*(?:\.\d+)?)\s*"
    r"(square\s*feet|sq\.?\s*ft\.?|sqft|sft\b|சதுரடி|சதுர\s*அடி|ச\.?\s*அடி|"
    r"hectares?|ஹெக்டேர்|acres?|ஏக்கர்|ares?\b|ஏர்ஸ்|"
    r"cents?|சென்ட்|செண்ட்|grounds?|கிரவுண்ட்|kuzhis?|குழி|"
    r"square\s*met(?:er|re)s?|sq\.?\s*m(?:tr|t)?\.?|சதுர\s*மீட்டர்|ச\.?\s*மீ)",
    re.IGNORECASE | re.UNICODE,
)

# SRO mentions in Tamil/English remarks.
_SRO_MENTION_RE = re.compile(
    r"(?:([A-Za-z][A-Za-z0-9\s\-\.]{2,40}?)\s+(?:sub[\s\-]*registrar(?:'?s)?\s*office|\bSRO\b))|"
    r"(?:([\u0B80-\u0BFF\s\.]{3,40}?)\s+சார்பதிவாளர்\s*அலுவலகம்)",
    re.IGNORECASE | re.UNICODE,
)


def _norm_ws(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _is_year_like_subdiv(sub: str) -> bool:
    s = str(sub or "").strip()
    return bool(re.fullmatch(r"(?:19|20)\d{2}", s))


def _classify_survey_role(qual: str, context_before: str) -> str:
    q = f"{qual or ''} {context_before or ''}".lower()
    if any(k in q for k in ("old", "former", "pre-udr", "pre udr", "பழைய", "பழய", "முன்")):
        return "old"
    if any(k in q for k in ("layout", "மனைப்பிரிவு", "மனை பிரிவு")):
        return "layout"
    if any(k in q for k in ("new", "புதிய")):
        return "new"
    if "parent" in q:
        return "parent"
    return "stated"


class RemarksIntelligence:
    """Deterministic deep parser over full `document_remarks` and `schedule_remarks_full`."""

    @classmethod
    def collect_full_remarks_text(cls, entry: Dict[str, Any]) -> Tuple[str, List[str]]:
        """Collect untruncated document_remarks and all schedule_remarks_full strings."""
        parts: List[str] = []
        if not isinstance(entry, dict):
            return "", parts
        doc_rem = _norm_ws(entry.get("document_remarks"))
        if doc_rem:
            parts.append(doc_rem)
        for sched in entry.get("schedules") or []:
            if not isinstance(sched, dict):
                continue
            sr = _norm_ws(sched.get("schedule_remarks_full"))
            if sr and sr not in parts:
                parts.append(sr)
            raw_props = sched.get("raw_table_properties") or {}
            if isinstance(raw_props, dict):
                for k, v in raw_props.items():
                    if any(tag in str(k).lower() for tag in ("remark", "குறிப்பு", "description", "விவரம்")):
                        rv = _norm_ws(v)
                        if rv and rv not in parts:
                            parts.append(rv)
        return " | ".join(parts), parts

    @classmethod
    def extract_from_text(
        cls,
        text: str,
        *,
        own_doc_id: str = "",
    ) -> Dict[str, Any]:
        """Extract all structured signals from full remarks text."""
        raw = str(text or "")
        own_norm = _norm_ws(own_doc_id)

        # 1. TSLR urban details first so we never treat a T.S. No. as a rural survey number.
        tslr = TSLRUrbanParser.parse_text(raw)
        ts_numbers: Set[str] = set()
        ts_buckets: List[Dict[str, Any]] = []
        if isinstance(tslr.get("current"), dict):
            ts_buckets.append(tslr["current"])
        hist_val = tslr.get("historical")
        if isinstance(hist_val, dict):
            ts_buckets.append(hist_val)
        elif isinstance(hist_val, list):
            ts_buckets.extend(b for b in hist_val if isinstance(b, dict))
        for b in ts_buckets:
            for item in b.get("ts_numbers") or []:
                if isinstance(item, (list, tuple)) and len(item) >= 2:
                    t_s, t_sub = str(item[0] or "").strip(), str(item[1] or "").strip().upper()
                    if t_s and t_sub:
                        ts_numbers.add(f"{t_s}/{t_sub}")
                    elif t_s:
                        ts_numbers.add(t_s)
                elif isinstance(item, str) and item.strip():
                    ts_numbers.add(item.strip().upper())

        # 2. Rural survey / subdivision citations in remarks (old / new / parent / layout).
        surveys: List[Dict[str, Any]] = []
        seen_surveys: Set[Tuple[str, str]] = set()
        for m in _SURVEY_ANCHOR_RE.finditer(raw):
            pre_anchor = raw[max(0, m.start() - 6) : m.start()]
            if _TS_PRECEDING_RE.search(pre_anchor):
                continue
            qual = m.group("qual") or ""
            tail = m.group("tail") or ""
            stop = _SURVEY_TAIL_STOP_RE.search(tail)
            if stop:
                tail = tail[: stop.start()]
            before_ctx = raw[max(0, m.start() - 40) : m.start()]
            role = _classify_survey_role(qual, before_ctx)
            for pm in _SURVEY_PAIR_RE.finditer(tail):
                s_no = pm.group(1).strip()
                sub_no = pm.group(2).strip().upper()
                if not s_no or not sub_no or _is_year_like_subdiv(sub_no):
                    continue
                after_pair = tail[pm.end() : pm.end() + 24]
                if _FRACTION_AFTER_RE.search(after_pair) and s_no in {"1", "2", "3"} and sub_no in {"2", "3", "4", "5", "6", "8"}:
                    continue
                if f"{s_no}/{sub_no}" in ts_numbers:
                    continue
                if (s_no, sub_no) not in seen_surveys:
                    seen_surveys.add((s_no, sub_no))
                    surveys.append({
                        "survey": s_no,
                        "subdivision": sub_no,
                        "raw": f"{s_no}/{sub_no}",
                        "role": role,
                    })

        # 3. Document / PR citations + R/<SRO>/Book mentions.
        pr_docs: List[Dict[str, str]] = []
        seen_docs: Set[str] = set()
        sro_mentions: List[str] = []
        seen_sros: Set[str] = set()

        def _add_sro(name: str) -> None:
            cleaned = _norm_ws(name).strip(" ,.-:/")
            if len(cleaned) >= 3 and cleaned.lower() not in seen_sros:
                seen_sros.add(cleaned.lower())
                sro_mentions.append(cleaned)

        def _add_doc(d_no: str, yr: str, context: str) -> None:
            d_clean = str(int(d_no)) if d_no.isdigit() else d_no.strip()
            y_clean = yr.strip()
            fmt = f"{d_clean}/{y_clean}"
            if not d_clean or not y_clean or fmt == own_norm or fmt in seen_docs:
                return
            seen_docs.add(fmt)
            pr_docs.append({
                "doc_no": d_clean,
                "year": y_clean,
                "formatted": fmt,
                "context": _norm_ws(context)[:120],
            })

        for bm in _BOOK_PATH_DOC_RE.finditer(raw):
            _add_sro(bm.group(1))
            _add_doc(bm.group(2), bm.group(3), bm.group(0))

        for dm in _REMARKS_DOC_RE.finditer(raw):
            _add_doc(dm.group(1), dm.group(2), dm.group(0))

        for sm in _SRO_MENTION_RE.finditer(raw):
            _add_sro(sm.group(1) or sm.group(2) or "")

        # 4. Layout approvals & road/park gift deeds.
        layout_approvals: List[str] = []
        for lm in _LAYOUT_APPROVAL_RE.finditer(raw):
            val = _norm_ws(lm.group(0)).strip(" ,.;")
            if val and val not in layout_approvals:
                layout_approvals.append(val)

        road_gift_refs: List[str] = []
        for rm in _ROAD_GIFT_RE.finditer(raw):
            val = _norm_ws(rm.group(0)).strip(" ,.;")
            if val and val not in road_gift_refs:
                road_gift_refs.append(val)

        # 5. Extents stated in remarks.
        extents: List[Dict[str, Any]] = []
        seen_ext: Set[str] = set()
        for em in _REMARKS_EXTENT_RE.finditer(raw):
            phrase = _norm_ws(em.group(0))
            if phrase.lower() in seen_ext:
                continue
            seen_ext.add(phrase.lower())
            parsed = PDFDeterministicExtractor._parse_extent_dict(phrase)
            sqft = float(parsed.get("sqft") or 0.0)
            if sqft > 0:
                extents.append({
                    "raw": phrase,
                    "sqft": round(sqft, 2),
                    "cents": round(sqft / SQFT_PER_CENT, 4),
                    "acres": round(sqft / SQFT_PER_ACRE, 4),
                })

        # 6. Plot / flat / door from remarks (excluding Boundary Details so neighbor plots are not misread as ours).
        ident_text = re.sub(
            r"Boundary\s*Details\s*:.*?(?=(?:Schedule\s*Remarks|Schedule\s*\d+\s*Details|\||$))",
            " ",
            raw,
            flags=re.IGNORECASE | re.DOTALL,
        )
        ident = parse_remarks_identity(ident_text)

        # 7. Layout formation indicators.
        layout_hits = sorted({m.group(0).strip().lower() for m in _LAYOUT_INDICATOR_RE.finditer(raw)})

        return {
            "full_remarks_consumed_chars": len(raw),
            "surveys": surveys,
            "pr_documents": pr_docs,
            "tslr": tslr,
            "layout_approvals": layout_approvals,
            "road_gift_refs": road_gift_refs,
            "extents": extents,
            "sro_mentions": sro_mentions,
            "identity": {
                k: ident.get(k)
                for k in ("plot", "flat", "unit", "door_new", "door_old", "block", "floor")
                if ident.get(k)
            },
            "is_layout_indicator": bool(layout_hits or layout_approvals or road_gift_refs),
            "layout_keywords": layout_hits,
        }

    @classmethod
    def extract_from_entry(cls, entry: Dict[str, Any], *, own_doc_id: str = "") -> Dict[str, Any]:
        """Consume full document_remarks + schedule_remarks_full from an extracted deed/EC entry."""
        if not own_doc_id and isinstance(entry, dict):
            reg = entry.get("registration_particulars") or {}
            d_no = str(reg.get("document_number") or "").strip()
            yr = str(reg.get("registration_year") or "").strip()
            if d_no and yr:
                own_doc_id = f"{d_no}/{yr}"
        combined, parts = cls.collect_full_remarks_text(entry)
        res = cls.extract_from_text(combined, own_doc_id=own_doc_id)
        res["document_id"] = own_doc_id
        res["remarks_segments_count"] = len(parts)
        return res
