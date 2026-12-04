"""Customer step flow: progress events, confirmation checkpoint, property card, captcha context, chain events."""
from __future__ import annotations

import json
import threading
import time

import pytest

import progress_events as pe
from property_card import build_property_card, card_summary_line


@pytest.fixture(autouse=True)
def _clean_context():
    pe.clear_captcha_context()
    yield
    pe.clear_captcha_context()


def test_events_are_dropped_without_a_progress_file(monkeypatch):
    monkeypatch.delenv(pe.PROGRESS_ENV, raising=False)
    pe.emit("note", message="nobody listens")


def test_events_round_trip_and_bad_lines_are_skipped(tmp_path, monkeypatch):
    path = tmp_path / "progress.jsonl"
    monkeypatch.setenv(pe.PROGRESS_ENV, str(path))
    pe.step(pe.STEP_PROPERTY, "Fetching your registered document")
    pe.note("hello")
    with open(path, "a", encoding="utf-8") as fh:
        fh.write("not json\n")
    rows = pe.read_events(str(path))
    assert [r["kind"] for r in rows] == ["step", "note"]
    assert rows[0]["step"] == 1 and rows[0]["name"] == "Confirm your property"
    assert pe.read_events(str(path), after=rows[0]["seq"])[0]["kind"] == "note"


def _answer_when_asked(relay, answer, wrong_first=False):
    def run():
        req = relay / "confirm_request.json"
        for _ in range(200):
            if req.is_file():
                break
            time.sleep(0.02)
        data = json.loads(req.read_text(encoding="utf-8"))
        if wrong_first:
            (relay / "confirm_answer.json").write_text(json.dumps({"id": "other", "answer": "yes"}))
            time.sleep(0.3)
        (relay / "confirm_answer.json").write_text(json.dumps({"id": data["id"], "answer": answer}))
    t = threading.Thread(target=run)
    t.start()
    return t


def test_confirmation_yes_no_and_timeout(tmp_path, monkeypatch):
    relay = tmp_path / "relay"
    monkeypatch.setenv(pe.RELAY_ENV, str(relay))
    card = {"document": "1/2021"}
    t = _answer_when_asked(relay, "yes")
    assert pe.wait_for_confirmation(card, timeout=10, poll=0.02) == pe.CONFIRM_YES
    t.join()
    assert not list(relay.iterdir()), "request and answer files are removed afterwards"

    t = _answer_when_asked(relay, "no")
    assert pe.wait_for_confirmation(card, timeout=10, poll=0.02) == pe.CONFIRM_NO
    t.join()

    assert pe.wait_for_confirmation(card, timeout=0.2, poll=0.02) == pe.CONFIRM_TIMEOUT


def test_confirmation_ignores_an_answer_for_another_request(tmp_path, monkeypatch):
    relay = tmp_path / "relay"
    monkeypatch.setenv(pe.RELAY_ENV, str(relay))
    t = _answer_when_asked(relay, "no", wrong_first=True)
    assert pe.wait_for_confirmation({}, timeout=10, poll=0.02) == pe.CONFIRM_NO
    t.join()


def test_confirmation_is_yes_on_the_command_line(monkeypatch):
    monkeypatch.delenv(pe.RELAY_ENV, raising=False)
    assert pe.wait_for_confirmation({}) == pe.CONFIRM_YES


EXTRACTION = {
    "entries": [{
        "registration_particulars": {
            "document_number": "1579/2021", "nature_of_deed": "Sale Deed",
            "dates": {"registration_date": "12-Mar-2021", "execution_date": "10-Mar-2021"},
        },
        "parties": {
            "executants": [{"name": "Babu K"}, {"raw": "Chitra"}],
            "claimants": [{"name": "Anand R"}],
        },
        "schedules": [{
            "property_type": "House site", "village": "Woraiyur",
            "survey_number": {"raw": "", "survey": "12", "subdivision": "1A"},
            "plot_no": "7", "extent": {"raw": "", "sqft": 1200}, "door_no": "4", "taluk": "Srirangam",
        }],
    }],
}


def test_property_card_has_customer_facts_and_marks_missing_fields():
    card = build_property_card(EXTRACTION, "1579", "2021", "Trichy Joint 1")
    assert card["title_holders"] == ["Anand R"] and card["sellers"] == ["Babu K", "Chitra"]
    assert card["deed_type"] == "Sale Deed" and card["deed_date"] == "12-Mar-2021"
    prop = card["properties"][0]
    assert prop["survey_no"] == "12/1A" and prop["plot_no"] == "7" and prop["extent"] == "1200 sq ft"
    assert prop["taluk"] == "Srirangam" and prop["district"] is None and prop["flat_no"] is None
    assert card["readable"] is True
    assert "Anand R" in card_summary_line(card)
    assert "hash" not in json.dumps(card).lower()


def test_property_card_for_an_unreadable_deed_guesses_nothing():
    card = build_property_card(None, "1", "2020", "X")
    assert card["title_holders"] == [] and card["properties"] == [] and card["readable"] is False


def test_captcha_context_travels_with_the_relay_request(tmp_path):
    from ec_captcha import RelayCaptchaSolver

    relay = tmp_path / "relay"
    pe.set_captcha_context("We could not fetch earlier deed 235/2021 automatically. Please type the code shown.",
                           "Earlier deed 235/2021")
    solver = RelayCaptchaSolver(str(relay), timeout=0.5, poll=0.05)
    seen = {}

    def peek():
        for _ in range(100):
            meta = relay / "captcha_request.json"
            if meta.is_file():
                seen.update(json.loads(meta.read_text(encoding="utf-8")))
                return
            time.sleep(0.01)

    t = threading.Thread(target=peek)
    t.start()
    solver.solve(b"img")
    t.join()
    assert "235/2021" in seen["purpose"] and seen["item"] == "Earlier deed 235/2021"
    pe.clear_captcha_context()
    assert pe.get_captcha_context() == {}


def test_chain_events_carry_names_dates_and_document_numbers_only(tmp_path, monkeypatch):
    from recursive_pr_engine import _chain_item

    path = tmp_path / "progress.jsonl"
    monkeypatch.setenv(pe.PROGRESS_ENV, str(path))
    _chain_item("235/2021", 1, "reading", cited_by="1579/2021")
    _chain_item("235/2021", 1, "read", EXTRACTION, cited_by="1579/2021")
    _chain_item("9/2001", 2, "not_found")
    rows = pe.read_events(str(path))
    assert [r["status"] for r in rows] == ["reading", "read", "not_found"]
    read = rows[1]
    assert read["sellers"] == ["Babu K", "Chitra"] and read["buyers"] == ["Anand R"]
    assert read["deed_type"] == "Sale Deed" and read["date"] == "12-Mar-2021" and read["cited_by"] == "1579/2021"
    assert "sellers" not in rows[2]
