"""Parent survey levels for a TN survey/subdivision number.

173/2H predates as 173/2, then as 173. These helpers still compute
ancestor levels for analysis, but Engine B search rows must NOT include
hierarchy expansion: only survey/subdivision strings that appear verbatim
on a harvested deed are searched.
"""
from __future__ import annotations

import re
from typing import Iterable, List, Sequence, Tuple

# "2H", "2A", "2எச்" → parent subdivision "2"
_LETTER_SUFFIX = re.compile(
    r"^(\d+)([A-Za-z]+|[அ-ஹ]+)$",
    re.UNICODE,
)


def _norm_pair(survey_no: str, subdivision_no: str = "") -> Tuple[str, str]:
    return (str(survey_no or "").strip(), str(subdivision_no or "").strip())


def parent_survey_levels(survey_no: str, subdivision_no: str = "") -> List[Tuple[str, str]]:
    """Ancestors of (survey, subdivision), nearest parent first, excluding the pair itself."""
    s, sub = _norm_pair(survey_no, subdivision_no)
    if not s:
        return []
    out: List[Tuple[str, str]] = []
    seen = {(s, sub)}
    current_sub = sub
    while current_sub:
        m = _LETTER_SUFFIX.match(current_sub)
        nxt = m.group(1) if m else ""
        pair = (s, nxt)
        if pair not in seen:
            out.append(pair)
            seen.add(pair)
        current_sub = nxt
    bare = (s, "")
    if bare not in seen:
        out.append(bare)
    return out


def expand_survey_hierarchy(pairs: Iterable[Sequence[str]]) -> List[Tuple[str, str]]:
    """Union of the given pairs and every ancestor level, stable order."""
    ordered: List[Tuple[str, str]] = []
    seen = set()
    originals: List[Tuple[str, str]] = []
    for p in pairs or []:
        a = str(p[0]).strip() if p else ""
        b = str(p[1]).strip() if p and len(p) > 1 else ""
        if not a:
            continue
        originals.append((a, b))
    for pair in originals:
        if pair not in seen:
            ordered.append(pair)
            seen.add(pair)
    for pair in originals:
        for anc in parent_survey_levels(*pair):
            if anc not in seen:
                ordered.append(anc)
                seen.add(anc)
    return ordered

SCOPE_DEED = "FROM_DEED"
SCOPE_BROADER_PARENT = "BROADER_PARENT_SURVEY"
PROVENANCE_DEED = "from_deed"
PROVENANCE_HIERARCHY = "hierarchy_expansion"


def annotate_survey_hierarchy(pairs: Iterable[Sequence[str]]) -> List[dict]:
    """Tag each survey in the expanded union with scope and provenance.

    Pairs present in the input (harvested from a deed or already cited) keep
    provenance=from_deed and scope=FROM_DEED. Ancestors added only by
    parent_survey_levels are scope=BROADER_PARENT_SURVEY with
    provenance=hierarchy_expansion.
    """
    originals: List[Tuple[str, str]] = []
    seen_orig = set()
    for p in pairs or []:
        a = str(p[0]).strip() if p else ""
        b = str(p[1]).strip() if p and len(p) > 1 else ""
        if not a:
            continue
        pair = (a, b)
        if pair not in seen_orig:
            originals.append(pair)
            seen_orig.add(pair)
    out: List[dict] = []
    seen = set()
    for survey, sub in originals:
        if (survey, sub) in seen:
            continue
        seen.add((survey, sub))
        out.append({
            "survey": survey,
            "subdivision": sub,
            "pair": [survey, sub],
            "scope": SCOPE_DEED,
            "provenance": PROVENANCE_DEED,
        })
    for survey, sub in originals:
        for anc_s, anc_sub in parent_survey_levels(survey, sub):
            if (anc_s, anc_sub) in seen:
                continue
            seen.add((anc_s, anc_sub))
            out.append({
                "survey": anc_s,
                "subdivision": anc_sub,
                "pair": [anc_s, anc_sub],
                "scope": SCOPE_BROADER_PARENT,
                "provenance": PROVENANCE_HIERARCHY,
            })
    return out
