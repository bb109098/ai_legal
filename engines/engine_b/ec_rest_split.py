"""REST EC date-split planner, row-count rules, and boundary-safe merge.

Product flow (owner t143u; no MailEC):

1. Count the combined query for the full period.
2. If the count is below 180 (count <= 179), keep that window.
3. If the count is 180 or more, or the official app would overflow without a
   count (serviceStatus 1000002), split the date range and count again.
4. Recurse until every window is under the cap, or fail loud.

Row-count behaviour across splits
---------------------------------
Preferred splits are **contiguous, non-overlapping, inclusive on both ends**:
``[start, mid]`` and ``[mid+1, end]`` (see ``ECDateSplitter.split_interval``
and ``split_proportional``). A document registered on ``mid`` belongs only
in the left window. If the server is consistent, the slice counts **sum**
to the parent count C.

Merge still **dedupes by (document number, registration year, SRO)** — the
same key as ``ECMasterMerger._deed_dedupe_key`` — and **not** by which date
window a row came from. This is required because:

* tests (and a cautious live merge) must survive accidental inclusive /
  inclusive overlap on the same mid date, where the same deed would appear
  in both slices;
* a one-ended exclusive window that was off-by-one must not silently drop
  a boundary deed (unique count would then disagree with a known parent C).

After merge:

* ``unique_count`` is the certified size of the combined set.
* If a reliable parent count C is available (PDF footer or a website
  count-only result for the *same* query) and ``unique_count != C``, this
  module **fails loud** (``COUNT_MISMATCH``). That covers both a dropped
  boundary deed and an unexplained extra.
* If there is no parent C (overflow with no footer), the planner still
  requires full date coverage without gaps, and every *accepted* window
  under the cap; it cannot prove completeness against C.

Termination (no MailEC):

* Minimum window is **1 calendar day**. If that day is still at or above
  180, or still an overflow-without-count, raise ``HARD_OVERFLOW``.
* Maximum recursion depth is **10**. Hitting it raises
  ``BISECTION_DEPTH_CAP``. This is a loud failure, not a silent "done".

This module does not talk to the portal. A ``count_fn(start, end)`` is
injected so unit tests can drive it with fixtures.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from ec_constants import (
    rest_max_bisection_depth,
    rest_max_download_records,
    rest_min_span_days,
    rest_overflow_threshold,
    rest_split_target_records,
    rest_sure_span_days,
)
from ec_date_splitter import ECDateSplitter


KIND_COUNT = "count"
KIND_OVERFLOW_NO_COUNT = "overflow_no_count"
KIND_NIL = "nil"


class RestSplitError(Exception):
    """Loud failure of the REST count / split / merge planner."""

    def __init__(self, code: str, message: str, **context: object) -> None:
        super().__init__("%s: %s" % (code, message))
        self.code = code
        self.context = context


@dataclass(frozen=True)
class CountResult:
    kind: str
    count: Optional[int] = None

    @classmethod
    def of(cls, count: int) -> "CountResult":
        return cls(kind=KIND_COUNT, count=int(count))

    @classmethod
    def overflow(cls) -> "CountResult":
        return cls(kind=KIND_OVERFLOW_NO_COUNT, count=None)

    @classmethod
    def nil(cls) -> "CountResult":
        return cls(kind=KIND_NIL, count=0)

    def must_split(self, max_keep: Optional[int] = None) -> bool:
        keep = rest_max_download_records() if max_keep is None else int(max_keep)
        if self.kind == KIND_OVERFLOW_NO_COUNT:
            return True
        if self.kind == KIND_NIL:
            return False
        return int(self.count or 0) > keep


@dataclass(frozen=True)
class PlannedWindow:
    date_start: str
    date_end: str
    count: Optional[int]
    depth: int
    status: str  # "ok" or "nil"


CountFn = Callable[[str, str], CountResult]


def _span_days(start: str, end: str) -> int:
    a = ECDateSplitter.parse_date(start)
    b = ECDateSplitter.parse_date(end)
    return (b - a).days + 1


def plan_windows(
    count_fn: CountFn,
    date_start: str,
    date_end: str,
    *,
    depth: int = 0,
    max_keep: Optional[int] = None,
    split_target: Optional[int] = None,
    min_span_days: Optional[int] = None,
    max_depth: Optional[int] = None,
) -> List[PlannedWindow]:
    """Count, then date-split until every kept window is under the cap.

    ``count_fn`` is the only source of record counts. No HTTP is performed
    here. Over-cap or overflow-without-count windows are split and counted
    again. MailEC is never a way out — see ``RestSplitError``.
    """
    cap = rest_max_download_records() if max_keep is None else int(max_keep)
    target = rest_split_target_records() if split_target is None else int(split_target)
    min_span = rest_min_span_days() if min_span_days is None else int(min_span_days)
    depth_limit = rest_max_bisection_depth() if max_depth is None else int(max_depth)

    if depth > depth_limit:
        raise RestSplitError(
            "BISECTION_DEPTH_CAP",
            "date-split reached the maximum depth of %s without getting every window under %s records"
            % (depth_limit, cap + 1),
            date_start=date_start,
            date_end=date_end,
            depth=depth,
        )

    result = count_fn(date_start, date_end)
    if result.kind not in (KIND_COUNT, KIND_OVERFLOW_NO_COUNT, KIND_NIL):
        raise RestSplitError(
            "UNKNOWN_COUNT_KIND",
            "count_fn returned an unknown kind %r" % (result.kind,),
            date_start=date_start,
            date_end=date_end,
        )

    if result.kind == KIND_NIL or (result.kind == KIND_COUNT and int(result.count or 0) == 0):
        return [PlannedWindow(date_start, date_end, 0, depth, "nil")]

    if result.kind == KIND_COUNT and int(result.count) <= cap:
        return [PlannedWindow(date_start, date_end, int(result.count), depth, "ok")]

    # Need to split.
    span = _span_days(date_start, date_end)
    if span <= min_span:
        raise RestSplitError(
            "HARD_OVERFLOW",
            "window %s to %s is already at the minimum span (%s day(s)) and is still over the cap; MailEC is not used"
            % (date_start, date_end, min_span),
            date_start=date_start,
            date_end=date_end,
            count=result.count,
            kind=result.kind,
        )

    if depth == depth_limit:
        raise RestSplitError(
            "BISECTION_DEPTH_CAP",
            "cannot split further without exceeding maximum depth %s" % depth_limit,
            date_start=date_start,
            date_end=date_end,
            depth=depth,
            count=result.count,
        )

    if result.kind == KIND_COUNT:
        pieces = ECDateSplitter.split_proportional(
            date_start, date_end, int(result.count), target=target
        )
    else:
        left, right = ECDateSplitter.split_interval(date_start, date_end)
        pieces = [left, right]

    planned: List[PlannedWindow] = []
    for piece_start, piece_end in pieces:
        planned.extend(
            plan_windows(
                count_fn,
                piece_start,
                piece_end,
                depth=depth + 1,
                max_keep=cap,
                split_target=target,
                min_span_days=min_span,
                max_depth=depth_limit,
            )
        )
    return planned


def plan_sure_windows(
    count_fn: CountFn,
    date_start: str,
    date_end: str,
    *,
    max_keep: Optional[int] = None,
    split_target: Optional[int] = None,
    min_span_days: Optional[int] = None,
    first_span_days: Optional[int] = None,
) -> List[PlannedWindow]:
    """Walk the period in date slices. Keep a slice only when its count is under the cap.

    The full period is not sent first. A reply at or above the record limit, or an
    overflow with no count, is not a result: that slice is shortened and checked
    again. Only a slice already under the limit is returned. MailEC is not used.
    """
    cap = rest_max_download_records() if max_keep is None else int(max_keep)
    target = rest_split_target_records() if split_target is None else int(split_target)
    min_span = rest_min_span_days() if min_span_days is None else int(min_span_days)
    first_span = rest_sure_span_days() if first_span_days is None else int(first_span_days)
    if first_span < min_span:
        first_span = min_span

    start_dt = ECDateSplitter.parse_date(date_start)
    end_dt = ECDateSplitter.parse_date(date_end)
    cursor = start_dt
    span = min(first_span, _span_days(date_start, date_end))
    windows: List[PlannedWindow] = []
    steps = 0
    while cursor <= end_dt:
        steps += 1
        if steps > 400:
            raise RestSplitError(
                "BISECTION_DEPTH_CAP",
                "date walk did not finish %s to %s without exceeding 400 checks" % (date_start, date_end),
                date_start=date_start,
                date_end=date_end,
            )
        remaining = (end_dt - cursor).days + 1
        span = max(min_span, min(int(span), remaining))
        piece_end = cursor + timedelta(days=span - 1)
        start_s = ECDateSplitter.format_date(cursor)
        end_s = ECDateSplitter.format_date(piece_end)
        result = count_fn(start_s, end_s)
        if result.must_split(cap):
            if span <= min_span:
                raise RestSplitError(
                    "HARD_OVERFLOW",
                    "window %s to %s is one day and still over the record limit; that reply was not used. MailEC is not used"
                    % (start_s, end_s),
                    date_start=start_s,
                    date_end=end_s,
                    count=result.count,
                    kind=result.kind,
                )
            span = max(min_span, span // 2)
            continue
        count = 0 if result.kind == KIND_NIL else int(result.count or 0)
        windows.append(PlannedWindow(start_s, end_s, count, 0, "nil" if count == 0 else "ok"))
        cursor = piece_end + timedelta(days=1)
        if cursor > end_dt:
            break
        if count <= max(1, target // 2) and span > 0:
            grown = min(span * 2, remaining)
            if count * grown <= cap * span:
                span = grown
        elif count > target:
            span = max(min_span, span // 2)
    if not coverage_has_no_gaps(windows, date_start, date_end):
        raise RestSplitError(
            "COVERAGE_GAP",
            "date slices do not cover %s to %s without a gap" % (date_start, date_end),
            date_start=date_start,
            date_end=date_end,
        )
    return windows


def coverage_has_no_gaps(windows: Sequence[PlannedWindow], date_start: str, date_end: str) -> bool:
    """True if accepted windows cover [date_start, date_end] without gaps or overlaps."""
    if not windows:
        return False
    ordered = sorted(windows, key=lambda w: ECDateSplitter.parse_date(w.date_start))
    if ECDateSplitter.parse_date(ordered[0].date_start) != ECDateSplitter.parse_date(date_start):
        return False
    if ECDateSplitter.parse_date(ordered[-1].date_end) != ECDateSplitter.parse_date(date_end):
        return False
    cursor = ECDateSplitter.parse_date(ordered[0].date_end)
    for nxt in ordered[1:]:
        nxt_start = ECDateSplitter.parse_date(nxt.date_start)
        expected = cursor + timedelta(days=1)
        if nxt_start != expected:
            return False
        cursor = ECDateSplitter.parse_date(nxt.date_end)
    return True


def entry_dedupe_key(entry: Dict) -> str:
    """Same key as ECMasterMerger._deed_dedupe_key: (doc no, year, SRO)."""
    particulars = entry.get("registration_particulars") or {}
    sro = particulars.get("sro_name") or entry.get("sro_name") or ""
    doc = particulars.get("document_number") or entry.get("document_number") or ""
    year = particulars.get("registration_year") or entry.get("registration_year") or ""
    return "%s_%s_%s" % (str(sro).strip(), str(doc).strip(), str(year).strip())


def _tie_date(entry: Dict):
    particulars = entry.get("registration_particulars") or {}
    dates = particulars.get("dates") or {}
    for key in ("registration_date", "execution_date"):
        raw = dates.get(key)
        if not raw:
            continue
        try:
            return ECDateSplitter.parse_date(str(raw))
        except ValueError:
            continue
    return None


def _prefer_new_entry(existing: Dict, new_entry: Dict) -> bool:
    """True if new_entry should replace existing (earlier or only dated one)."""
    current = _tie_date(existing)
    incoming = _tie_date(new_entry)
    if current is None and incoming is not None:
        return True
    if current is not None and incoming is not None and incoming < current:
        return True
    return False


def merge_entries(entries: Iterable[Dict]) -> Tuple[List[Dict], int]:
    """Dedupe by (doc no, year, SRO). Earlier registration/execution date wins.

    Returns ``(unique_entries, duplicates_removed)``.
    """
    ledger: Dict[str, Dict] = {}
    removed = 0
    for entry in entries:
        key = entry_dedupe_key(entry)
        existing = ledger.get(key)
        if existing is None:
            ledger[key] = entry
            continue
        removed += 1
        if _prefer_new_entry(existing, entry):
            ledger[key] = entry
    return list(ledger.values()), removed


def certify_merged_count(unique_count: int, parent_count: Optional[int]) -> int:
    """If a parent count C is known, unique_count must equal it. Fail loud otherwise."""
    if parent_count is None:
        return int(unique_count)
    if int(unique_count) != int(parent_count):
        raise RestSplitError(
            "COUNT_MISMATCH",
            "merged unique entry count %s does not match parent count %s "
            "(possible dropped or double-counted boundary deed)"
            % (unique_count, parent_count),
            unique_count=int(unique_count),
            parent_count=int(parent_count),
        )
    return int(unique_count)
