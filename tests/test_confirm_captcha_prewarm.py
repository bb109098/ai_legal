"""Security code on the confirmation card: hand-off, session reuse by the website count, safe fallbacks."""
from __future__ import annotations

import json
import threading
import time

import pytest

import ec_session_prewarm
import progress_events as pe
from ec_portal_client import ECPortalClient
from ec_website_counter import CountSourceUnavailable, WebsiteCountSource


@pytest.fixture(autouse=True)
def _clean_primed():
    ECPortalClient.clear_primed_session()
    yield
    ECPortalClient.clear_primed_session()


class _Session:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


def _answer(relay, **extra):
    def run():
        req = relay / "confirm_request.json"
        for _ in range(300):
            if req.is_file():
                break
            time.sleep(0.02)
        data = json.loads(req.read_text(encoding="utf-8"))
        body = {"id": data["id"], "answer": "yes"}
        body.update(extra)
        (relay / "confirm_answer.json").write_text(json.dumps(body))
    t = threading.Thread(target=run)
    t.start()
    return t


def test_confirmation_carries_image_and_code(tmp_path, monkeypatch):
    relay = tmp_path / "relay"
    monkeypatch.setenv(pe.RELAY_ENV, str(relay))
    seen = {}

    def run():
        req = relay / "confirm_request.json"
        for _ in range(300):
            if req.is_file():
                break
            time.sleep(0.02)
        data = json.loads(req.read_text(encoding="utf-8"))
        seen["captcha"] = data.get("captcha")
        seen["png"] = (relay / pe.CONFIRM_IMAGE).read_bytes()
        (relay / "confirm_answer.json").write_text(json.dumps({"id": data["id"], "answer": "yes", "code": "AB12"}))
    t = threading.Thread(target=run)
    t.start()
    assert pe.wait_for_confirmation({}, timeout=10, poll=0.02, captcha_png=b"PNGDATA") == pe.CONFIRM_YES
    t.join()
    assert seen == {"captcha": True, "png": b"PNGDATA"}
    assert pe.take_confirm_code() == "AB12"
    assert pe.take_confirm_code() == ""
    assert not list(relay.iterdir()), "image, request and answer are removed afterwards"


def test_no_answer_never_returns_a_code(tmp_path, monkeypatch):
    relay = tmp_path / "relay"
    monkeypatch.setenv(pe.RELAY_ENV, str(relay))
    t = _answer(relay, answer="no", code="ZZZZ")
    assert pe.wait_for_confirmation({}, timeout=10, poll=0.02, captcha_png=b"x") == pe.CONFIRM_NO
    t.join()
    assert pe.take_confirm_code() == ""


def test_finish_accepts_and_parks_session(monkeypatch):
    import ec_captcha
    monkeypatch.setattr(ec_captcha, "verify_captcha", lambda s, csrf, code: code == "AB12" and csrf == "tok")
    sess = _Session()
    prepared = {"session": sess, "ss": {"csrf_token": "tok", "auth_token": "a", "base_form_fields": []}, "image": b"x"}
    assert ec_session_prewarm.finish(prepared, "ab12") is True
    primed = ECPortalClient.take_primed_session()
    assert primed["session"] is sess and primed["ss"]["captcha_code"] == "AB12"
    assert ECPortalClient.take_primed_session() is None, "handed out once"
    assert not sess.closed


def test_finish_rejects_wrong_or_empty_code(monkeypatch):
    import ec_captcha
    monkeypatch.setattr(ec_captcha, "verify_captcha", lambda s, csrf, code: False)
    for code in ("WRONG", ""):
        sess = _Session()
        prepared = {"session": sess, "ss": {"csrf_token": "tok"}, "image": b"x"}
        assert ec_session_prewarm.finish(prepared, code) is False
        assert sess.closed and ECPortalClient.take_primed_session() is None


def test_prepare_returns_none_when_portal_fails(monkeypatch):
    def boom(session, log_callback=None, is_ward_block=False):
        raise RuntimeError("portal down")
    monkeypatch.setattr(ECPortalClient, "open_ec_page", classmethod(lambda cls, s, **k: boom(s)))
    assert ec_session_prewarm.prepare() is None


def test_prepare_opens_page_and_fetches_image(monkeypatch):
    import ec_captcha
    monkeypatch.setattr(ECPortalClient, "create_session", classmethod(lambda cls: _Session()))
    monkeypatch.setattr(
        ECPortalClient, "open_ec_page",
        classmethod(lambda cls, s, **k: {"csrf_token": "tok", "auth_token": "a", "base_form_fields": [("x", "1")]}),
    )
    monkeypatch.setattr(ec_captcha, "fetch_captcha_image", lambda s, timeout=12: b"IMG")
    prepared = ec_session_prewarm.prepare()
    assert prepared["image"] == b"IMG" and prepared["ss"]["csrf_token"] == "tok"


class _Ledger:
    def __init__(self):
        self.sessions = 0

    def can_afford(self, n):
        return True

    def record(self, category, n=1):
        if category == "session":
            self.sessions += 1


class _NoNewSessionPortal:
    """Fake portal: opening a fresh captcha session is an error, only the primed one may be used."""
    @staticmethod
    def take_primed_session():
        return ECPortalClient.take_primed_session()

    @staticmethod
    def create_session():
        raise AssertionError("a new website session (new captcha) must not be opened")


def test_website_count_reuses_primed_session_once(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    sess = _Session()
    ss = {"csrf_token": "tok", "auth_token": "a", "captcha_code": "AB12", "base_form_fields": []}
    ECPortalClient.set_primed_session(sess, ss)
    ledger = _Ledger()
    src = WebsiteCountSource(ledger=ledger, resolve_sro=lambda n: (None, 0, None, None), portal=_NoNewSessionPortal)
    src._open_session()
    assert src._session is sess and src._ss is ss and ledger.sessions == 1
    with pytest.raises(CountSourceUnavailable, match="must not be opened"):
        src._open_session()


def test_website_count_opens_new_session_when_nothing_primed():
    ledger = _Ledger()
    opened = []

    class Portal:
        @staticmethod
        def create_session():
            s = _Session()
            opened.append(s)
            return s

        @staticmethod
        def health_get(session, log_callback=None):
            return {"ok": True}

        @staticmethod
        def init_ec_session(session, log_callback=None):
            return {"csrf_token": "t", "auth_token": "a", "captcha_code": "ZZ99", "base_form_fields": []}

    src = WebsiteCountSource(ledger=ledger, resolve_sro=lambda n: (None, 0, None, None), portal=Portal)
    src._open_session()
    assert len(opened) == 1 and ledger.sessions == 1
