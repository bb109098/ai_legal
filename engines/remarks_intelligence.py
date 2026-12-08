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
- Typed ``remarks_facets`` pack (identity / tenure / amenities / municipal /
  boundaries-in-remarks / citations) with confidence + evidence spans.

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

# Municipal / utility identifiers (English clerk idioms + common Tamil labels).
_PROP_TAX_RE = re.compile(
    r"(?:(?:New\s+)?(?:Property\s*Tax\s*)?Assessment\s*No\.?|Property\s*Tax\s*(?:No\.?|Number)|"
    r"சொத்து\s*வரி\s*(?:எண்|நெ|நம்பர்)?)"
    r"[\s:\.]*([0-9][0-9A-Za-z/\-]{2,24})",
    re.IGNORECASE,
)
_NEW_ASSESS_RE = re.compile(
    r"New\s+Assessment\s*No\.?[\s:\.]*([0-9][0-9A-Za-z/\-]{2,24})",
    re.IGNORECASE,
)
_WATER_TAP_RE = re.compile(
    r"(?:(?:New\s+)?Water\s*Tap\s*(?:Connection\s*)?(?:No\.?|Number)|"
    r"நீர்\s*(?:குழாய்|இணைப்பு)\s*(?:எண்|நெ)?)"
    r"[\s:\.]*([0-9][0-9A-Za-z/\-]{2,24})",
    re.IGNORECASE,
)
_NEW_WATER_RE = re.compile(
    r"New\s+Water\s*Tap\s*(?:Connection\s*)?(?:No\.?|Number)[\s:\.]*([0-9][0-9A-Za-z/\-]{2,24})",
    re.IGNORECASE,
)
_EB_RE = re.compile(
    r"(?:E\.?\s*B\.?\s*(?:Sc\.?\s*)?(?:No\.?|Number)?|Electric(?:ity)?\s*(?:Service\s*)?(?:Connection\s*)?(?:No\.?|Number)?|"
    r"மின்சார\s*(?:இணைப்பு|சேவை)?\s*(?:எண்|நெ)?)"
    r"[\s:\.]*([0-9][0-9A-Za-z/\-]{2,28})",
    re.IGNORECASE,
)
_CAR_PARK_RE = re.compile(
    r"(?:car\s*park(?:ing)?|covered\s*car\s*park(?:ing)?|parking\s*(?:slot|bay|space)|"
    r"கார்\s*பார்க்(?:ிங்)?|வாகன\s*நிறுத்துமிடம்)"
    r"[^0-9A-Za-z\u0B80-\u0BFF]{0,20}"
    r"([0-9A-Za-z\-/]{0,12})?",
    re.IGNORECASE,
)
_SHARE_FRAC_RE = re.compile(
    r"(?:(?:undivided|பிரி(?:படாத|க்கப்படாத)|பொதுவில்)\s*)?(?:share|பங்கு|பாகம்)"
    r"[^0-9]{0,20}(\d{1,3})\s*/\s*(\d{1,3})"
    r"|"
    r"(\d{1,3})\s*/\s*(\d{1,3})\s*(?:share|பங்கு|பாகம்|undivided|பிரி)",
    re.IGNORECASE,
)
_CARPET_RE = re.compile(
    r"(?:carpet\s*(?:area)?|கார்பெட்\s*(?:பரப்பு|ஏரியா)?)"
    r"[^0-9]{0,16}(\d[\d,]*(?:\.\d+)?)\s*(?:sq\.?\s*ft|sft|சதுர\s*அடி|சதுரடி)?",
    re.IGNORECASE,
)
_SUPER_BUILT_RE = re.compile(
    r"(?:super\s*built[\-\s]*up(?:\s*area)?|built[\-\s]*up(?:\s*area)?|கட்டப்பட்டுள்ள)"
    r"[^0-9]{0,16}(\d[\d,]*(?:\.\d+)?)\s*(?:sq\.?\s*ft|sft|சதுர\s*அடி|சதுரடி)?",
    re.IGNORECASE,
)
_STREET_RE = re.compile(
    r"(?:(?:in|at|on)\s+)?([A-Za-z][A-Za-z0-9\.\s]{2,40}?(?:Road|Street|Lane|Nagar|Salai))"
    r"(?:\s*,|\s+Door|\s+Ward|\s*$)",
    re.IGNORECASE,
)
_EASEMENT_RE = re.compile(
    r"(?:easement|pathway\s*rights?|common\s*pathway|பாத்தியம்|பாதை\s*உரிமை|easements?)",
    re.IGNORECASE,
)
_BOUNDARY_IN_REMARKS_RE = re.compile(
    r"(?:"
    r"(?:within\s+the\s+following\s+four\s+boundaries|four\s+boundaries)\s*:?\s*"
    r"|"
    r"(?:Boundary\s*Details|எல்லை\s*விவர(?:ங்கள்)?)\s*:?\s*"
    r")"
    r"([\s\S]{10,800}?)(?=(?:Door\s*No|Property\s*Tax|UDS|The\s+property\s+lies|Schedule\s*\d|\||$))",
    re.IGNORECASE,
)


def _norm_ws(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _facet(value: Any, *, confidence: str = "HIGH", evidence: str = "") -> Dict[str, Any]:
    """Typed facet cell: value + confidence band + short evidence quote."""
    return {
        "value": value,
        "confidence": confidence,
        "evidence": _norm_ws(evidence)[:160],
    }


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

        # 6. Plot / flat / door from remarks (excluding Boundary Details / four-boundaries
        # prose so neighbour plots are not misread as the subject unit).
        ident_text = re.sub(
            r"Boundary\s*Details\s*:.*?(?=(?:Schedule\s*Remarks|Schedule\s*\d+\s*Details|\||$))",
            " ",
            raw,
            flags=re.IGNORECASE | re.DOTALL,
        )
        ident_text = re.sub(
            r"(?:within\s+the\s+following\s+four\s+boundaries|four\s+boundaries)\s*:?\s*"
            r".*?(?=(?:Door\s*No|Property\s*Tax|UDS|The\s+property\s+lies|Flat\s*No|Schedule\s*\d|\||$))",
            " ",
            ident_text,
            flags=re.IGNORECASE | re.DOTALL,
        )
        # Also drop "North/South/East/West of : Plot No.N" neighbour clauses.
        ident_text = re.sub(
            r"(?:North|South|East|West)\s+of\s*:?\s*Plot\s*No\.?\s*[0-9A-Za-z\-/]+",
            " ",
            ident_text,
            flags=re.IGNORECASE,
        )
        ident = parse_remarks_identity(ident_text)

        # 7. Layout formation indicators.
        layout_hits = sorted({m.group(0).strip().lower() for m in _LAYOUT_INDICATOR_RE.finditer(raw)})

        # Legacy flat identity map (keep both parser keys and door_new/door_old aliases).
        identity_flat: Dict[str, Any] = {}
        for k in ("plot", "flat", "unit", "block", "floor", "ward", "apartment_name", "door", "new_door", "old_door"):
            if ident.get(k):
                identity_flat[k] = ident[k]
        # Aliases for older consumers that asked for door_new / door_old
        if ident.get("new_door"):
            identity_flat["door_new"] = ident["new_door"]
        elif ident.get("door"):
            identity_flat["door_new"] = ident["door"]
        if ident.get("old_door"):
            identity_flat["door_old"] = ident["old_door"]

        facets = cls.build_remarks_facets(
            raw,
            ident=ident,
            surveys=surveys,
            pr_documents=pr_docs,
            tslr=tslr,
            layout_approvals=layout_approvals,
            road_gift_refs=road_gift_refs,
            extents=extents,
            sro_mentions=sro_mentions,
        )

        return {
            "full_remarks_consumed_chars": len(raw),
            "surveys": surveys,
            "pr_documents": pr_docs,
            "tslr": tslr,
            "layout_approvals": layout_approvals,
            "road_gift_refs": road_gift_refs,
            "extents": extents,
            "sro_mentions": sro_mentions,
            "identity": identity_flat,
            "facets": facets,
            "is_layout_indicator": bool(layout_hits or layout_approvals or road_gift_refs),
            "layout_keywords": layout_hits,
        }

    @classmethod
    def build_remarks_facets(
        cls,
        raw: str,
        *,
        ident: Optional[Dict[str, str]] = None,
        surveys: Optional[List[Dict[str, Any]]] = None,
        pr_documents: Optional[List[Dict[str, str]]] = None,
        tslr: Optional[Dict[str, Any]] = None,
        layout_approvals: Optional[List[str]] = None,
        road_gift_refs: Optional[List[str]] = None,
        extents: Optional[List[Dict[str, Any]]] = None,
        sro_mentions: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Typed facet pack with confidence + evidence. Safe on empty / minimal remarks."""
        text = str(raw or "")
        ident = ident or parse_remarks_identity(text)
        identity: Dict[str, Any] = {}
        for key, conf in (
            ("plot", "HIGH"),
            ("flat", "HIGH"),
            ("floor", "HIGH"),
            ("door", "HIGH"),
            ("new_door", "HIGH"),
            ("old_door", "HIGH"),
            ("apartment_name", "MED"),
            ("building_block", "HIGH"),
            ("ward", "HIGH"),
            ("block", "HIGH"),
            ("town_survey", "HIGH"),
        ):
            if ident.get(key):
                identity[key] = _facet(ident[key], confidence=conf, evidence=str(ident[key]))
        if ident.get("door") and "new_door" not in identity:
            identity["new_door"] = _facet(ident["door"], confidence="HIGH", evidence=ident["door"])
        sm = _STREET_RE.search(text)
        if sm:
            identity["street"] = _facet(sm.group(1).strip(), confidence="MED", evidence=sm.group(0))

        tenure: Dict[str, Any] = {}
        if ident.get("uds_sqft"):
            tenure["uds_sqft"] = _facet(ident["uds_sqft"], confidence="HIGH", evidence=f"UDS {ident['uds_sqft']}")
        else:
            # Clerk often writes "618.66 sq.ft UDS" (number before the UDS token).
            um = re.search(
                r"(\d[\d,]*(?:\.\d+)?)\s*(?:sq\.?\s*ft|sft|சதுர\s*அடி|சதுரடி)\s*(?:UDS|undivided)",
                text,
                re.I,
            )
            if not um:
                um = re.search(
                    r"(?:UDS|undivided(?:\s+share)?)\s*(?:of|measuring|extent)?\s*"
                    r"(\d[\d,]*(?:\.\d+)?)\s*(?:sq\.?\s*ft|sft|சதுர\s*அடி|சதுரடி)?",
                    text,
                    re.I,
                )
            if um:
                tenure["uds_sqft"] = _facet(
                    um.group(1).replace(",", ""), confidence="HIGH", evidence=um.group(0)
                )
        if ident.get("built_up_sqft"):
            tenure["super_built_up_sqft"] = _facet(
                ident["built_up_sqft"], confidence="HIGH", evidence=f"built-up {ident['built_up_sqft']}"
            )
        for m in _SHARE_FRAC_RE.finditer(text):
            a, b = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
            if a and b and int(b) > 0:
                tenure["share_fraction"] = _facet(f"{int(a)}/{int(b)}", confidence="HIGH", evidence=m.group(0))
                break
        cm = _CARPET_RE.search(text)
        if cm:
            tenure["carpet_sqft"] = _facet(cm.group(1).replace(",", ""), confidence="MED", evidence=cm.group(0))
        if "super_built_up_sqft" not in tenure:
            sb = _SUPER_BUILT_RE.search(text)
            if sb:
                tenure["super_built_up_sqft"] = _facet(
                    sb.group(1).replace(",", ""), confidence="MED", evidence=sb.group(0)
                )
        if extents:
            tenure["extent_phrases"] = [
                _facet(e.get("raw"), confidence="MED", evidence=str(e.get("raw") or ""))
                for e in extents[:6]
                if e.get("raw")
            ]

        amenities: Dict[str, Any] = {}
        cp = _CAR_PARK_RE.search(text)
        if cp:
            slot = (cp.group(1) or "").strip()
            # Avoid capturing the word "slot" / "bay" as the id when the real token follows.
            if slot.lower() in ("slot", "bay", "space", "no", "number"):
                rest = text[cp.end() : cp.end() + 16]
                sm2 = re.match(r"[\s:\-]*([0-9A-Za-z\-/]{1,12})", rest)
                slot = (sm2.group(1) if sm2 else "").strip()
            amenities["car_parking"] = _facet(
                {"allotted": True, "slot": slot or None},
                confidence="HIGH" if slot else "MED",
                evidence=cp.group(0),
            )
        if _EASEMENT_RE.search(text):
            amenities["easement_or_pathway_rights"] = _facet(True, confidence="HIGH", evidence="easement/pathway")

        municipal: Dict[str, Any] = {}
        nm = _NEW_ASSESS_RE.search(text)
        if nm:
            municipal["assessment_new"] = _facet(nm.group(1), confidence="HIGH", evidence=nm.group(0))
        for m in _PROP_TAX_RE.finditer(text):
            val = m.group(1)
            label = m.group(0)
            if re.search(r"(?i)New\s+Assessment", label):
                municipal.setdefault("assessment_new", _facet(val, confidence="HIGH", evidence=label))
            else:
                municipal.setdefault("property_tax_or_assessment", _facet(val, confidence="HIGH", evidence=label))
        nw = _NEW_WATER_RE.search(text)
        if nw:
            municipal["water_tap_new"] = _facet(nw.group(1), confidence="HIGH", evidence=nw.group(0))
        for m in _WATER_TAP_RE.finditer(text):
            if re.search(r"(?i)New\s+Water", m.group(0)):
                municipal.setdefault("water_tap_new", _facet(m.group(1), confidence="HIGH", evidence=m.group(0)))
            else:
                municipal.setdefault("water_tap", _facet(m.group(1), confidence="HIGH", evidence=m.group(0)))
        em = _EB_RE.search(text)
        if em:
            municipal["eb_service_no"] = _facet(em.group(1), confidence="HIGH", evidence=em.group(0))

        boundaries_in_remarks: Dict[str, Any] = {}
        bm = _BOUNDARY_IN_REMARKS_RE.search(text)
        if bm:
            blob = bm.group(1).strip()
            try:
                parsed = PDFDeterministicExtractor._parse_boundaries(blob)
            except Exception:  # noqa: BLE001
                parsed = {}
            sides = {
                k: parsed.get(k)
                for k in ("north", "south", "east", "west")
                if str(parsed.get(k) or "").strip()
            }
            if sides:
                boundaries_in_remarks = {
                    "sides": _facet(sides, confidence="MED", evidence=blob[:120]),
                    "raw": _facet(blob[:400], confidence="MED", evidence="boundaries in remarks"),
                }

        citations: Dict[str, Any] = {}
        if pr_documents:
            citations["pr_documents"] = [
                _facet(p.get("formatted"), confidence="HIGH", evidence=p.get("context") or p.get("formatted") or "")
                for p in pr_documents
                if p.get("formatted")
            ]
        if layout_approvals:
            citations["layout_approvals"] = [
                _facet(a, confidence="HIGH", evidence=a) for a in layout_approvals
            ]
        if road_gift_refs:
            citations["road_gift_refs"] = [
                _facet(a, confidence="HIGH", evidence=a) for a in road_gift_refs
            ]
        if sro_mentions:
            citations["sro_mentions"] = [
                _facet(a, confidence="MED", evidence=a) for a in sro_mentions
            ]

        survey_history = {
            "surveys": [
                _facet(
                    {"raw": s.get("raw"), "role": s.get("role")},
                    confidence="HIGH",
                    evidence=str(s.get("raw") or ""),
                )
                for s in (surveys or [])
                if s.get("raw")
            ]
        }
        if tslr:
            survey_history["tslr"] = _facet(tslr, confidence="HIGH", evidence="TSLRUrbanParser")

        # Rough unparsed_tail: drop labelled spans we harvested (best-effort, not lossless).
        unparsed = text
        for rx in (
            _PROP_TAX_RE,
            _NEW_ASSESS_RE,
            _WATER_TAP_RE,
            _NEW_WATER_RE,
            _EB_RE,
            _CAR_PARK_RE,
            _SHARE_FRAC_RE,
            _CARPET_RE,
            _SUPER_BUILT_RE,
        ):
            unparsed = rx.sub(" ", unparsed)
        unparsed = _BOUNDARY_IN_REMARKS_RE.sub(" ", unparsed)
        unparsed = _norm_ws(unparsed)

        has_ta = bool(re.search(r"[\u0B80-\u0BFF]", text))
        has_en = bool(re.search(r"[A-Za-z]{3,}", text))
        lang = "mixed" if has_ta and has_en else ("tamil" if has_ta else ("english" if has_en else "unknown"))

        return {
            "identity": identity,
            "tenure_extent": tenure,
            "amenities": amenities,
            "municipal": municipal,
            "survey_history": survey_history,
            "boundaries_in_remarks": boundaries_in_remarks,
            "citations": citations,
            "meta": {
                "language": lang,
                "unparsed_tail": unparsed[:800],
                "raw_chars": len(text),
            },
        }

    @classmethod
    def attach_schedule_facets(cls, sched: Dict[str, Any]) -> Dict[str, Any]:
        """Persist remarks_facets on one schedule from its schedule_remarks_full."""
        if not isinstance(sched, dict):
            return sched
        rem = str(sched.get("schedule_remarks_full") or "")
        if not rem.strip():
            sched.setdefault("remarks_facets", {})
            return sched
        # Lightweight path: identity + municipal/amenities without full survey re-scan when already applied.
        intel = cls.extract_from_text(rem)
        sched["remarks_facets"] = intel.get("facets") or {}
        return sched

    @classmethod
    def facet_value(cls, facets: Dict[str, Any], group: str, key: str) -> Any:
        """Read a facet cell value or None."""
        cell = ((facets or {}).get(group) or {}).get(key)
        if isinstance(cell, dict) and "value" in cell:
            return cell.get("value")
        return None

    @classmethod
    def extract_from_entry(cls, entry: Dict[str, Any], *, own_doc_id: str = "") -> Dict[str, Any]:
        """Consume full document_remarks + schedule_remarks_full from an extracted deed/EC entry."""
        if not own_doc_id and isinstance(entry, dict):
            reg = entry.get("registration_particulars") or {}
            d_no = str(reg.get("document_number") or "").strip()
            yr = str(reg.get("registration_year") or "").strip()
            if d_no and yr:
                own_doc_id = f"{d_no}/{yr}"
            if not own_doc_id:
                own_doc_id = str(reg.get("document_id") or entry.get("document_id") or "").strip()
        combined, parts = cls.collect_full_remarks_text(entry)
        res = cls.extract_from_text(combined, own_doc_id=own_doc_id)
        res["document_id"] = own_doc_id
        res["remarks_segments_count"] = len(parts)
        # Also attach per-schedule facets for EC rows / multi-schedule deeds.
        if isinstance(entry, dict):
            for sched in entry.get("schedules") or []:
                if isinstance(sched, dict):
                    cls.attach_schedule_facets(sched)
        return res
