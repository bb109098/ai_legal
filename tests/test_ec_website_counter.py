"""Website record counts decide the date windows; REST only downloads the windows that pass."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List

import pytest

from engines.engine_b.ec_rest_runner import (
    REASON_DAILY_LIMIT,
    STATUS_FAILED,
    STATUS_OK,
    run_rest_union_queries,
)
from engines.engine_b.ec_rest_split import CountResult
from engines.engine_b.ec_website_counter import (
    CountConsistency,
    CountInconsistent,
    CountSourceUnavailable,
    WebsiteCountSource,
    WebsiteDailyLimit,
)
from test_ec_rest_runner import UNION, VILLAGE_IDS, _client

FULL = ("01-Jan-1975", "01-Dec-2026")


def _source(counts):
    """A count source whose probe answers from a dict, and records what was asked."""
    asked: List[tuple] = []

    def factory(union):
        def probe(start, end):
            asked.append((start, end))
            value = counts(start, end) if callable(counts) else counts[(start, end)]
            return value
        return probe

    return factory, asked


def _run(tmp_path, behavior, factory):
    client, transport = _client(behavior)
    logs: List[str] = []
    summary = run_rest_union_queries(
        [UNION], downloads_dir=str(tmp_path), client=client, village_ids=VILLAGE_IDS,
        log=logs.append, today=date(2026, 12, 2), count_source=factory,
    )
    return summary, transport, logs


def test_website_count_under_the_limit_means_one_rest_download_for_the_full_period(tmp_path):
    factory, asked = _source({FULL: CountResult.of(120)})
    summary, transport, logs = _run(tmp_path, "small", factory)
    assert summary["status"] == STATUS_OK
    assert asked == [FULL]
    assert len(transport.calls) == 1
    body = transport.calls[0]["body"]
    assert (body["ecPeriodStartDate"], body["ecPeriodEndDate"]) == FULL
    query = summary["queries"][0]
    assert query["count_source"] == "website"
    assert query["windows"][0]["website_count"] == 120
    assert any("Nothing was printed" in line for line in logs)


def test_website_overflow_is_halved_on_the_website_and_rest_never_sees_the_oversized_period(tmp_path):
    def counts(start, end):
        return CountResult.of(180) if (start, end) == FULL else CountResult.of(90)

    factory, asked = _source(counts)
    summary, transport, _ = _run(tmp_path, "small", factory)
    assert summary["status"] == STATUS_OK
    assert asked[0] == FULL and len(asked) == 3
    rest_windows = [(c["body"]["ecPeriodStartDate"], c["body"]["ecPeriodEndDate"]) for c in transport.calls]
    assert FULL not in rest_windows
    assert rest_windows == list(reversed(asked[1:]))  # latest period is downloaded first
    assert len(summary["pdf_paths"]) == 2
    assert summary["queries"][0]["count_source"] == "website"


def test_website_counts_that_do_not_add_up_are_not_trusted(tmp_path):
    def counts(start, end):
        return CountResult.of(400) if (start, end) == FULL else CountResult.of(90)

    factory, _ = _source(counts)
    summary, transport, logs = _run(tmp_path, "small", factory)
    assert summary["queries"][0]["count_source"] == "rest"
    assert any("did not add up" in line for line in logs)
    assert (transport.calls[0]["body"]["ecPeriodStartDate"], transport.calls[0]["body"]["ecPeriodEndDate"]) == FULL


def test_consistency_guard_flags_child_above_parent_and_repeated_counts():
    parent, left, right = ("a", "d"), ("a", "b"), ("c", "d")
    guard = CountConsistency()
    guard.observe(parent, 200)
    guard.split(parent, left, right)
    guard.observe(left, 120)
    with pytest.raises(CountInconsistent):
        guard.observe(right, 250)

    guard = CountConsistency()
    guard.observe(parent, 200)
    guard.split(parent, left, right)
    guard.observe(left, 90)
    guard.observe(right, 110)
    guard.verify()

    guard = CountConsistency()
    guard.observe(parent, 200)
    guard.split(parent, left, right)
    guard.observe(left, 90)
    guard.observe(right, 200)  # the repeated number: right half equals the parent while left is not zero
    with pytest.raises(CountInconsistent):
        guard.verify()


def test_progress_events_list_periods_newest_first(tmp_path, monkeypatch):
    import progress_events

    path = tmp_path / "progress.jsonl"
    monkeypatch.setenv(progress_events.PROGRESS_ENV, str(path))

    def counts(start, end):
        return CountResult.of(180) if (start, end) == FULL else CountResult.of(90)

    factory, _ = _source(counts)
    _run(tmp_path, "small", factory)
    events = progress_events.read_events(str(path))
    periods = [e for e in events if e["kind"] == "periods"][0]["periods"]
    starts = [datetime.strptime(p["date_start"], "%d-%b-%Y").date() for p in periods]
    assert starts == sorted(starts, reverse=True)
    statuses = [(e["kind"], e.get("status")) for e in events if e["kind"] == "period_status"]
    assert ("period_status", "fetching") in statuses and ("period_status", "done") in statuses


def test_a_website_nil_window_costs_no_rest_call(tmp_path):
    def counts(start, end):
        if (start, end) == FULL:
            return CountResult.overflow()
        return CountResult.nil() if start == "01-Jan-1975" else CountResult.of(30)

    factory, _ = _source(counts)
    summary, transport, _ = _run(tmp_path, "small", factory)
    assert summary["status"] == STATUS_OK
    assert len(transport.calls) == 1
    assert len(summary["pdf_paths"]) == 1
    assert summary["queries"][0]["windows"][-1]["status"] == "nil"


def test_rest_still_gates_a_window_the_website_passed(tmp_path):
    factory, _ = _source({FULL: CountResult.of(150)})
    summary, transport, _ = _run(tmp_path, "over_limit_pdf", factory)
    assert summary["status"] == STATUS_OK
    assert len(transport.calls) == 3  # full period over limit on REST, then two halves
    assert len(summary["pdf_paths"]) == 2


def test_unavailable_website_count_falls_back_to_rest_probing(tmp_path):
    def factory(union):
        raise CountSourceUnavailable("no captcha session")

    summary, transport, logs = _run(tmp_path, "small", factory)
    assert summary["status"] == STATUS_OK
    assert summary["queries"][0]["count_source"] == "rest"
    assert len(transport.calls) == 1
    assert any("Counting over REST instead" in line for line in logs)


def test_website_count_failing_midway_falls_back_to_rest_probing(tmp_path):
    def counts(start, end):
        raise CountSourceUnavailable("count not rendered")

    factory, _ = _source(counts)
    summary, transport, _ = _run(tmp_path, "small", factory)
    assert summary["status"] == STATUS_OK
    assert summary["queries"][0]["count_source"] == "rest"
    assert len(transport.calls) == 1


def test_website_daily_limit_stops_the_case_without_rest_calls(tmp_path):
    def counts(start, end):
        raise WebsiteDailyLimit("limit")

    factory, _ = _source(counts)
    summary, transport, _ = _run(tmp_path, "small", factory)
    assert summary["status"] == STATUS_FAILED
    assert summary["reason"] == REASON_DAILY_LIMIT
    assert transport.calls == []


class FakeLedger:
    def __init__(self, budget=100):
        self.budget = budget
        self.used: Dict[str, int] = {}

    def can_afford(self, n=1):
        return sum(self.used.values()) + n <= self.budget

    def record(self, category, n=1):
        self.used[category] = self.used.get(category, 0) + n
        return {"total": sum(self.used.values()), "budget": self.budget}


class FakePortal:
    def __init__(self, results):
        self.results = list(results)
        self.sessions = 0
        self.searches: List[Dict[str, Any]] = []

    def create_session(self):
        self.sessions += 1
        return object()

    def health_get(self, session, log_callback=None):
        return {"ok": True}

    def init_ec_session(self, session, log_callback=None):
        return {"auth_token": "a", "csrf_token": "c", "captcha_code": "x", "base_form_fields": []}

    def match_villages_with_dual_registry(self, **kw):
        return {"matched_villages": [("17908", "K-Abishekapuram"), ("700545855", "Ward -AG")]}

    def execute_ec_search(self, **kw):
        self.searches.append(kw)
        return self.results.pop(0)


def _counted(n):
    return {"success": True, "count_only": True, "portal_record_count": n, "count_field_present": n is not None,
            "nil": n == 0, "pdf_status": "COUNT_ONLY"}


def _count_source(portal, ledger=None, max_villages=10):
    sro = {"sro_id": "20445", "sro_name": "Trichy Joint 1"}
    return WebsiteCountSource(
        ledger=ledger or FakeLedger(), resolve_sro=lambda name: (sro, 1.0, [], None),
        portal=portal, max_villages_per_query=max_villages,
    )


def test_one_session_serves_every_count_and_nothing_is_printed():
    portal = FakePortal([_counted(150), _counted(60), _counted(70)])
    source = _count_source(portal)
    probe = source.for_union(UNION)
    assert probe("01-Jan-1975", "01-Dec-2026") == CountResult.of(150)
    assert probe("01-Jan-1975", "01-Jun-2000") == CountResult.of(60)
    assert probe("02-Jun-2000", "01-Dec-2026") == CountResult.of(70)
    assert portal.sessions == 1 and source.sessions == 1
    assert all(s["count_only"] is True and s["print_attempts"] == 0 and s["output_pdf_path"] == ""
               for s in portal.searches)
    assert len(portal.searches[0]["survey_items"]) == 4  # two villages x two surveys


def test_village_batches_are_added_together():
    portal = FakePortal([_counted(40), _counted(35)])
    probe = _count_source(portal, max_villages=1).for_union(UNION)
    assert probe(*FULL) == CountResult.of(75)
    assert len(portal.searches) == 2


def test_verified_nil_is_nil():
    probe = _count_source(FakePortal([_counted(0)])).for_union(UNION)
    assert probe(*FULL) == CountResult.nil()


def test_a_page_without_a_count_opens_one_new_session_then_gives_up():
    bad = {"success": False, "portal_record_count": None, "count_field_present": False,
           "session_suspect": True, "pdf_status": "COUNT_NOT_RENDERED"}
    portal = FakePortal([bad, bad])
    probe = _count_source(portal).for_union(UNION)
    with pytest.raises(CountSourceUnavailable):
        probe(*FULL)
    assert portal.sessions == 2


def test_a_rejected_session_is_replaced_and_the_count_retried():
    bad = {"success": False, "portal_record_count": None, "count_field_present": False, "session_rejected": True}
    portal = FakePortal([bad, _counted(55)])
    probe = _count_source(portal).for_union(UNION)
    assert probe(*FULL) == CountResult.of(55)
    assert portal.sessions == 2


def test_daily_limit_page_raises_the_stop_signal():
    limited = {"success": False, "daily_limit": True, "portal_record_count": None, "count_field_present": False}
    probe = _count_source(FakePortal([limited])).for_union(UNION)
    with pytest.raises(WebsiteDailyLimit):
        probe(*FULL)


def test_no_budget_means_no_website_search():
    portal = FakePortal([_counted(10)])
    ledger = FakeLedger(budget=1)
    source = _count_source(portal, ledger=ledger)
    probe = source.for_union(UNION)  # the session uses the one hit
    ledger.used["session"] = 1
    with pytest.raises(WebsiteDailyLimit):
        probe(*FULL)
    assert portal.searches == []
