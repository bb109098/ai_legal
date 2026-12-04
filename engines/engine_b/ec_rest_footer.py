"""Parse the official EC PDF footer entry count as untrusted text.

The REST surveyWise JSON has no countNoRecords field. The official
certificate prints the count in the footer, e.g.

    Number of Entries/பதிவுகளின் எண்ணிக்கை: 42

That text must be parsed, not trusted blindly. If the count cannot be
determined uniquely, this module **fails loud** (raises FooterCountError).
It never defaults to 'under cap' or 'over cap'.
"""

from __future__ import annotations

import io
import re
from typing import Iterable, List, Union

# English and both Tamil spellings seen in existing extractors (including a
# common broken-cluster typo). The official bilingual line is one phrase
# followed by a single integer; duplicate matches of the *same* integer are OK.
_COUNT_RE = re.compile(
    r"(?:Number\s*of\s*Entries|பதிவுகளின்\s*எண்ணிக்கை|பதிவுகளின்\s*எண்ணிக்ைக)"
    r"\s*(?:/\s*(?:Number\s*of\s*Entries|பதிவுகளின்\s*எண்ணிக்கை|பதிவுகளின்\s*எண்ணிக்ைக)\s*)?"
    r"[:\-–]?\s*([0-9]+)",
    re.IGNORECASE,
)


class FooterCountError(ValueError):
    """The footer count is missing, unreadable, or ambiguous."""


def extract_pdf_text(source: Union[str, bytes]) -> str:
    """Extract plain text from a PDF path or raw bytes (pypdf)."""
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover
        raise FooterCountError("pypdf is required to read EC PDF text") from exc

    if isinstance(source, bytes):
        reader = PdfReader(io.BytesIO(source))
    else:
        reader = PdfReader(str(source))
    parts: List[str] = []
    for page in reader.pages:
        try:
            parts.append(page.extract_text() or "")
        except Exception as exc:
            raise FooterCountError("failed to extract text from an EC PDF page") from exc
    return "\n".join(parts)


def parse_entry_count_from_text(text: str) -> int:
    """Return the unique footer entry count from already-extracted text."""
    if text is None:
        raise FooterCountError("no text provided")
    found: List[int] = []
    for match in _COUNT_RE.finditer(text):
        found.append(int(match.group(1)))
    if not found:
        raise FooterCountError("no 'Number of Entries' (or Tamil equivalent) footer count found")
    unique = set(found)
    if len(unique) > 1:
        raise FooterCountError(
            "ambiguous footer entry counts in the same document: %s"
            % ", ".join(str(n) for n in sorted(unique))
        )
    return found[0]


def parse_entry_count_from_pdf(source: Union[str, bytes]) -> int:
    """Extract text from a PDF and parse the footer count. Fails loud."""
    return parse_entry_count_from_text(extract_pdf_text(source))


def footer_counts_in_texts(texts: Iterable[str]) -> List[int]:
    """Helper for tests: parse each text independently."""
    return [parse_entry_count_from_text(t) for t in texts]

_PERIOD_RE = re.compile(
    r"Search\s*Period\s*(?:/[^:\n]{0,40})?\s*[:\-–]?\s*"
    r"(\d{1,2}-[A-Za-z]{3}-\d{4})\s*(?:[-–—]|to)+\s*(\d{1,2}-[A-Za-z]{3}-\d{4})",
    re.IGNORECASE,
)

_BLANK_SEARCH_PERIOD_RE = re.compile(
    r"Search\s*Period\s*(?:/[^:\n]{0,40})?\s*[:\-–]\s*(?:-\s*){2,}(?:\r?\n|$)",
    re.IGNORECASE,
)

_FROM_TO_PERIOD_RE = re.compile(
    r"Sub\s*Registrar\s*Office\s*:[^\n]{0,80}?\bFrom\s+(\d{1,2}-[A-Za-z]{3}-\d{4})\s+To\s+(\d{1,2}-[A-Za-z]{3}-\d{4})",
    re.IGNORECASE,
)


def parse_data_availability_from_text(text: str):
    """Return ``(start, end)`` from the village 'Data Availability Period' line, or ``None``.

    TNREGINET prints both a village's Data Availability Period (which may stop at the
    SRO's latest indexed date, e.g. 03-Nov-2026) and a Search Period (the requested range).
    Keeping them distinct prevents valid certificates from being rejected as WINDOW_MISMATCH.
    """
    matches = _FROM_TO_PERIOD_RE.findall(text or "")
    if not matches:
        return None
    unique = {(a.strip(), b.strip()) for a, b in matches}
    if len(unique) == 1:
        return next(iter(unique))
    return None


def parse_search_period_from_text(text: str):
    """Return ``(start, end)`` from the certificate header Search Period line, or ``None``."""
    raw = text or ""
    match = _PERIOD_RE.search(raw)
    if match:
        return match.group(1), match.group(2)
    # Genuine TNREGINET certificates sometimes print "Search Period / ...: - - -" (blank).
    # Do not substitute the village Data Availability Period in that case.
    if _BLANK_SEARCH_PERIOD_RE.search(raw):
        return None
    return parse_data_availability_from_text(raw)


def parse_search_period_from_pdf(source: Union[str, bytes]):
    return parse_search_period_from_text(extract_pdf_text(source))

