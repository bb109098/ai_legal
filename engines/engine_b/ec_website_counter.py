"""Count-only searches on the public EC website (no PDF, no print).

The website's search step answers with an HTML page that holds the number of records
(`countNoRecords`) and the result table without names. That page is enough to decide
whether a date window is under the record limit. This module reads only that count.
It never prints or downloads a certificate; the REST route does that afterwards.

One captcha session is opened per union query and reused for every count, so a
whole date plan costs one captcha. The session is rotated (new captcha) only when
the portal rejects it. Every search is recorded in the daily request ledger.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from engines.engine_b.ec_rest_split import CountResult

LogFn = Callable[[str], None]


class WebsiteDailyLimit(Exception):
    """The website daily limit, or our own request budget, is used up. Stop all portal calls."""


class CountSourceUnavailable(Exception):
    """The website count could not be read. The caller may count over REST instead."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class CountInconsistent(CountSourceUnavailable):
    """Website counts that contradict each other (a child above its parent, or halves that do not add up)."""


Window = Tuple[str, str]


class CountConsistency:
    """Checks that website counts behave like real counts of one set of records.

    Saved runs showed every split adding up exactly (206 = 83 + 123, 606 = 90 + 69 + 177 + 270). So a
    child above its parent, or a split whose final windows do not add up to the parent, means the
    counts cannot be trusted for this case (for example a page that repeats an earlier number).
    """

    def __init__(self) -> None:
        self.counts: Dict[Window, int] = {}
        self.parent: Dict[Window, Window] = {}
        self.children: Dict[Window, List[Window]] = {}

    def split(self, parent: Window, left: Window, right: Window) -> None:
        self.children[parent] = [left, right]
        self.parent[left] = parent
        self.parent[right] = parent

    def observe(self, window: Window, count: Optional[int]) -> None:
        if count is None:
            return
        self.counts[window] = int(count)
        parent = self.parent.get(window)
        if parent is not None and parent in self.counts and int(count) > self.counts[parent]:
            raise CountInconsistent(
                "the website showed %s records for %s to %s, more than the %s of the whole %s to %s"
                % (count, window[0], window[1], self.counts[parent], parent[0], parent[1])
            )

    def _leaf_total(self, window: Window) -> Optional[int]:
        kids = self.children.get(window)
        if not kids:
            return self.counts.get(window)
        total = 0
        for kid in kids:
            part = self._leaf_total(kid)
            if part is None:
                return None
            total += part
        return total

    def verify(self) -> None:
        for window, kids in self.children.items():
            expected = self.counts.get(window)
            if expected is None:
                continue
            total = self._leaf_total(window)
            if total is not None and total != expected:
                raise CountInconsistent(
                    "the website counts for the parts of %s to %s add up to %s, not the %s shown for the whole"
                    % (window[0], window[1], total, expected)
                )


class WebsiteCountSource:
    def __init__(
        self,
        *,
        ledger: Any,
        resolve_sro: Callable[[str], Tuple[Optional[Dict[str, str]], Any, Any, Any]],
        log: Optional[LogFn] = None,
        portal: Any = None,
        max_villages_per_query: Optional[int] = None,
    ) -> None:
        if portal is None:
            from ec_portal_client import ECPortalClient
            portal = ECPortalClient
        self.portal = portal
        self.ledger = ledger
        self.resolve_sro = resolve_sro
        self._log = log
        if max_villages_per_query is None:
            from ec_matrix_planner import ECMatrixPlanner
            max_villages_per_query = ECMatrixPlanner.MAX_VILLAGES_PER_QUERY
        self.max_villages = max(1, int(max_villages_per_query))
        self.searches = 0
        self.sessions = 0
        self._session: Any = None
        self._ss: Optional[Dict[str, Any]] = None
        self._sro_info: Optional[Dict[str, str]] = None
        self._batches: List[List[Tuple[str, str]]] = []
        self._surveys: List[Tuple[str, str]] = []
        self._deed_villages: List[str] = []

    def log(self, message: str) -> None:
        if self._log:
            self._log(message)

    def release_session_for_reuse(self) -> bool:
        """Put the live captcha-verified session back so a later Delta EC HTML count can reuse it.

        Village/survey for the next count still come from that later union; only the
        security-code session is preserved (no second captcha when the jar is still valid).
        """
        if self._session is None or not self._ss:
            return False
        setter = getattr(self.portal, "set_primed_session", None)
        if not callable(setter):
            return False
        try:
            setter(self._session, self._ss)
        except Exception as exc:
            self.log("      [!] website count could not keep the captcha session for reuse: %s" % exc)
            return False
        self.log(
            "      [website count] kept the captcha-verified website session for a later Delta EC "
            "record-count check (village/survey will follow the new geography)."
        )
        self._session, self._ss = None, None
        return True

    def _daily_limit_error(self) -> Exception:
        return WebsiteDailyLimit("the website search budget for today is used up")

    def _open_session(self) -> None:
        """New cookie jar and a new captcha. Raises CountSourceUnavailable on failure."""
        if hasattr(self.ledger, "breaker_blocks") and self.ledger.breaker_blocks():
            raise CountSourceUnavailable("PORTAL_UNHEALTHY")
        previous, self._session, self._ss = self._session, None, None
        if previous is not None:
            try:
                previous.close()
            except Exception:
                pass
        taker = getattr(self.portal, "take_primed_session", None)
        primed = taker() if callable(taker) else None
        if primed and primed.get("session") is not None and primed.get("ss"):
            self._session, self._ss = primed["session"], primed["ss"]
            self.sessions += 1
            try:
                self.ledger.record("session")
            except Exception:
                pass
            self.log("      [website count] reusing the website session opened with the property confirmation.")
            return
        last_error = "SESSION_INIT_FAILED"
        for attempt in range(1, 4):
            if not self.ledger.can_afford(1):
                raise self._daily_limit_error()
            try:
                session = self.portal.create_session()
                health = self.portal.health_get(session, log_callback=self.log)
                if not health.get("ok"):
                    last_error = "portal health check failed"
                    time.sleep(2 * attempt)
                    continue
                ss = self.portal.init_ec_session(session, log_callback=self.log)
            except Exception as exc:
                if exc.__class__.__name__ == "PortalDailyLimitError":
                    raise WebsiteDailyLimit(str(exc))
                last_error = str(exc) or last_error
                self.log("      [!] website count session %s/3 notice: %s" % (attempt, last_error))
                time.sleep(2 * attempt)
                continue
            self._session, self._ss = session, ss
            self.sessions += 1
            try:
                self.ledger.record("session")
            except Exception:
                pass
            return
        raise CountSourceUnavailable(last_error)

    def for_union(self, union: Dict[str, Any]) -> Callable[[str, str], CountResult]:
        """Open the session, resolve villages (preferring exact REST village IDs when supplied), and return the count function."""
        sro_name = str(union.get("sro_name") or "")
        sro_info, _score, _top, _blocker = self.resolve_sro(sro_name)
        if not sro_info:
            raise CountSourceUnavailable("website office '%s' not resolved" % sro_name)
        self._sro_info = sro_info
        self._surveys = [(str(a), str(b or "")) for a, b in (union.get("surveys") or [])]
        self._deed_villages = list(union.get("deed_villages") or union.get("villages") or [])
        if not self._surveys:
            raise CountSourceUnavailable("no surveys to count")
        self._open_session()
        official_villages = union.get("official_villages") or []
        matched: List[Tuple[str, str]] = []
        for item in official_villages:
            if isinstance(item, (list, tuple)) and len(item) >= 2 and str(item[0]).strip():
                matched.append((str(item[0]).strip(), str(item[1]).strip()))
        if matched:
            self.log(
                "      [website count] locked to exact REST village IDs (%s village(s): %s) for 1-to-1 count parity."
                % (len(matched), ", ".join(name or vid for vid, name in matched))
            )
        else:
            try:
                matched_result = self.portal.match_villages_with_dual_registry(
                    session=self._session,
                    csrf_token=self._ss["csrf_token"],
                    sro_id=sro_info["sro_id"],
                    deed_villages=self._deed_villages,
                    log_callback=self.log,
                )
            except Exception as exc:
                if exc.__class__.__name__ == "PortalDailyLimitError":
                    raise WebsiteDailyLimit(str(exc))
                raise CountSourceUnavailable("website village match failed: %s" % exc)
            matched = [(str(v[0]), str(v[1])) for v in (matched_result.get("matched_villages") or [])]
            if not matched:
                raise CountSourceUnavailable("no website village matched %s" % ", ".join(self._deed_villages))
        self._batches = [matched[i:i + self.max_villages] for i in range(0, len(matched), self.max_villages)]
        self.log(
            "      [website count] office %s, %s village(s) in %s query batch(es), %s survey(s). "
            "Counts are read from the search page only; nothing is printed."
            % (sro_info.get("sro_name"), len(matched), len(self._batches), len(self._surveys))
        )
        return self.probe

    def _search(self, start: str, end: str, batch: Sequence[Tuple[str, str]]) -> Dict[str, Any]:
        items = [
            {"village_id": vid, "survey_no": a, "subdivision_no": b}
            for vid, _name in batch
            for a, b in self._surveys
        ]
        ledger = self.ledger

        def hook(category: str, n: int = 1) -> None:
            try:
                ledger.record(category, n)
            except Exception:
                pass

        self.searches += 1
        return self.portal.execute_ec_search(
            session=self._session,
            auth_token=self._ss["auth_token"],
            csrf_token=self._ss["csrf_token"],
            captcha_code=self._ss["captcha_code"],
            sro_info=self._sro_info,
            survey_items=items,
            start_date=start,
            end_date=end,
            output_pdf_path="",
            base_form_fields=self._ss.get("base_form_fields"),
            log_callback=self.log,
            count_only=True,
            print_attempts=0,
            request_hook=hook,
        )

    def _one_batch(self, start: str, end: str, batch: Sequence[Tuple[str, str]]) -> Tuple[Optional[int], bool]:
        """Return ``(count, verified_nil)`` for one village batch."""
        if not self.ledger.can_afford(1):
            raise self._daily_limit_error()
        res = self._search(start, end, batch)
        rotate = bool(res.get("session_rejected") or res.get("session_suspect") or res.get("transient"))
        if rotate and not res.get("daily_limit") and res.get("portal_record_count") is None:
            self.log("      [website count] the portal did not accept this session. Opening a new one (new captcha).")
            self._open_session()
            if not self.ledger.can_afford(1):
                raise self._daily_limit_error()
            res = self._search(start, end, batch)
        if res.get("daily_limit"):
            raise self._daily_limit_error()
        count = res.get("portal_record_count")
        if count is None or not res.get("count_field_present"):
            raise CountSourceUnavailable(
                "the search page for %s to %s did not show a record count (%s)"
                % (start, end, res.get("pdf_status") or res.get("error") or "unknown")
            )
        return int(count), bool(res.get("nil")) and int(count) == 0

    def probe(self, start: str, end: str) -> CountResult:
        total = 0
        all_nil = True
        for batch in self._batches:
            count, nil = self._one_batch(start, end, batch)
            total += count
            all_nil = all_nil and nil
        if total == 0 and all_nil:
            return CountResult.nil()
        if total == 0:
            raise CountSourceUnavailable("zero records at %s to %s were not verified as nil" % (start, end))
        return CountResult.of(total)
