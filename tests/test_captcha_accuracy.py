"""Captcha accuracy layer: uppercase + A-Z whitelist, refresh-first, gated rejects that cost no
portal check, consensus voting, preprocessing, and code-free local stats. Offline: the recogniser is
faked (the real RapidOCR runs on the user's PC); preprocessing runs on a synthetic image."""
import io
import json
import os

import numpy as np
import pytest

import ec_captcha
import ec_captcha_ocr as ocr
import ec_captcha_stats as stats
from ec_captcha import (OCR_MAX_ATTEMPTS, OCR_MAX_REJECTS, FixedSolver, sanitize_captcha_text,
                        solve_and_verify_session_captcha)
from ec_request_ledger import RequestLedger

SECRET_A = "QWERTY"      # synthetic strings used only inside tests; not portal captchas
SECRET_B = "ZXCVBN"


class _Resp:
    def __init__(self, content=b"", text="", status_code=200):
        self.content, self.text, self.status_code = content, text, status_code


class _Sess:
    """Distinct image per GET so the test can prove which image was solved."""
    def __init__(self, accept_after_posts=0):
        self.gets, self.posts = [], []
        self.accept_after_posts = accept_after_posts

    def get(self, url, **kw):
        self.gets.append(url)
        return _Resp(content=f"IMG{len(self.gets) - 1}".encode(), status_code=200)

    def post(self, url, data=None, **kw):
        self.posts.append(url)
        return _Resp(text="#true#" if len(self.posts) > self.accept_after_posts else "#false#")


class _GatedSolver:
    """Mimics CaptchaOcrSolver: rejects (None + last_decision) until `reject_n`, honours .relaxed."""
    def __init__(self, reject_n, code=SECRET_A, reason="low_confidence", reject_until_relaxed=False):
        self.reject_n, self.code, self.reason = reject_n, code, reason
        self.reject_until_relaxed = reject_until_relaxed
        self.relaxed = False
        self.calls, self.images, self.last_decision = 0, [], None

    def __call__(self, image):
        self.calls += 1
        self.images.append(image)
        reject = (not self.relaxed) if self.reject_until_relaxed else self.calls <= self.reject_n
        if reject:
            self.last_decision = ocr.Decision(None, self.reason, length=6, mean_conf=0.3, min_conf=0.1)
            return None
        self.last_decision = ocr.Decision(self.code, "ok", length=len(self.code), mean_conf=0.9, min_conf=0.8)
        return self.code


# ---------------------------------------------------------------- uppercase / charset
def test_all_output_is_uppercase():
    assert sanitize_captcha_text("abCd12") == "ABCD12"
    assert ocr.normalize_text("aB-c", ocr.UPPER) == "ABC"


def test_alpha_only_folds_confusables_and_drops_other_glyphs():
    assert ocr.normalize_text("5I0B8", ocr.UPPER) == "SIOBB"      # 5->S, 1/I->I, 0->O, 8->B
    assert ocr.normalize_text("a1b0", ocr.UPPER) == "AIBO"
    assert ocr.normalize_text("a1b0", ocr.UPPER + ocr.DIGITS) == "A1B0"
    assert ocr.normalize_text("a b.c", ocr.UPPER) == "ABC"


def test_charset_default_env_and_learned(monkeypatch):
    assert ocr.allowed_charset() == ocr.UPPER
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_CHARSET", "alnum")
    assert ocr.allowed_charset() == ocr.UPPER + ocr.DIGITS
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_CHARSET", "abc12")
    assert ocr.allowed_charset() == "12ABC"
    monkeypatch.delenv("AI_LEGAL_CAPTCHA_CHARSET")
    # portal-accepted letters-only codes do not widen the set...
    stats.record_event({"mode": "OCR", "outcome": "accepted", "code_len": 6, "code_has_digit": False})
    assert ocr.allowed_charset() == ocr.UPPER
    # ...one portal-accepted code with a digit does (evidence-driven)
    stats.record_event({"mode": "typed", "outcome": "accepted", "code_len": 6, "code_has_digit": True})
    assert ocr.allowed_charset() == ocr.UPPER + ocr.DIGITS


def test_expected_length_env_and_learned(monkeypatch):
    assert ocr.expected_lengths() == (4, 5, 6, 7, 8)
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_LENGTH", "5-6")
    assert ocr.expected_lengths() == (5, 6)
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_LENGTH", "6")
    assert ocr.expected_lengths() == (6,)
    monkeypatch.delenv("AI_LEGAL_CAPTCHA_LENGTH")
    for _ in range(9):
        stats.record_event({"mode": "OCR", "outcome": "accepted", "code_len": 6, "code_has_digit": False})
    assert ocr.expected_lengths() == (6,)


# ---------------------------------------------------------------- CTC whitelist decode
CHARS = ["blank", "0", "O", "o", "A", "1", "I", "#", "5", "S", "B", "8"]


def _probs(seq, top=0.9):
    """seq: list of column indices, one per timestep."""
    P = np.full((len(seq), len(CHARS)), (1 - top) / (len(CHARS) - 1))
    for t, c in enumerate(seq):
        P[t, c] = top
    return P


def test_ctc_restricted_decode_merges_confusables_into_uppercase():
    # raw model says: '0' blank 'o' '5' '#'(not allowed) '1' '8' -> O O S (# dropped) I B
    seq = [1, 0, 3, 0, 8, 7, 0, 5, 0, 11]
    text, confs = ocr.ctc_decode_restricted(_probs(seq), CHARS, ocr.UPPER)
    assert text == "OOSIB"
    assert len(confs) == len(text) and all(0.0 < c <= 1.0 for c in confs)
    # with digits allowed the digits survive
    text2, _ = ocr.ctc_decode_restricted(_probs(seq), CHARS, ocr.UPPER + ocr.DIGITS)
    assert text2 == "0" + "O" + "5" + "1" + "8"


def test_ctc_collapses_repeats_and_blank_separates_doubles():
    text, _ = ocr.ctc_decode_restricted(_probs([4, 4, 4, 0, 4, 4]), CHARS, ocr.UPPER)
    assert text == "AA"


def test_ctc_probability_mass_merge_beats_single_column():
    # '0' slightly ahead of 'O' per column, but 'O'+'o' together outweigh -> merged class O
    P = np.full((1, len(CHARS)), 0.0)
    P[0, 0] = 0.1      # blank
    P[0, 1] = 0.30     # '0'
    P[0, 2] = 0.25     # 'O'
    P[0, 3] = 0.25     # 'o'
    P[0, 4] = 0.10     # 'A'
    text, confs = ocr.ctc_decode_restricted(P, CHARS, ocr.UPPER)
    assert text == "O" and confs[0] == pytest.approx(0.8 / 1.0, abs=0.01)  # 0 + O + o all fold to O


# ---------------------------------------------------------------- consensus
def R(text, c=0.9, name=""):
    return ocr.Read(text, [c] * len(text), name)


def test_consensus_votes_per_position_and_length_first():
    reads = [R("ABCDEF"), R("ABCDEF"), R("ABXDEF", 0.6), R("ABCDE", 0.9), R("ZZZZZZZZZZ")]
    text, confs, weakest, n = ocr.consensus(reads, (4, 5, 6, 7, 8))
    assert text == "ABCDEF" and n == 3 and len(confs) == 6
    assert 0.5 < weakest < 1.0          # position 3: C (0.9+0.9) vs X (0.6)


def test_consensus_rejects_when_no_read_has_allowed_length():
    assert ocr.consensus([R("AB"), R("ABCDEFGHIJ")], (4, 5, 6))[0] is None
    assert ocr.consensus([], (6,))[0] is None


# ---------------------------------------------------------------- decision gates (fake recogniser)
class _FakeRec:
    def __init__(self, reads):
        self.reads, self.i = reads, 0

    def recognize(self, img, charset):
        r = self.reads[self.i % len(self.reads)]
        self.i += 1
        return r.text, r.confs


def _solver(reads, n_variants=None):
    n = n_variants or len(reads)
    return ocr.CaptchaOcrSolver(recognizer=_FakeRec(reads),
                                variants_fn=lambda b: [(f"v{i}", np.zeros((8, 8, 3), np.uint8)) for i in range(n)])


def test_decision_accepts_consistent_confident_reads_and_uppercases():
    s = _solver([R("ABCDEF", 0.95)] * 5)
    assert s(b"x") == "ABCDEF"
    assert s.last_decision.reason == "ok" and s.last_decision.agreement == 1.0


def test_decision_rejects_wrong_length_low_conf_and_weak_agreement():
    assert _solver([R("AB", 0.99)] * 4)(b"x") is None
    s = _solver([R("ABCDEF", 0.99)] * 3 + [R("ABCDEF", 0.99)])
    s.recognizer.reads = [R("ABCDEF", 0.95), R("ABCDEF", 0.30)]   # one character confidence too low
    assert s(b"x") is None and s.last_decision.reason == "low_confidence"
    weak = _solver([R("ABCDEF", 0.9), R("ABXDEF", 0.9), R("ABYDEF", 0.9), R("ABZDEF", 0.9)])
    assert weak(b"x") is None and weak.last_decision.reason == "weak_agreement"
    lone = _solver([R("ABCDEF", 0.8)], n_variants=1)
    assert lone(b"x") is None            # a single unconfirmed read below the single-read bar
    assert _solver([R("ABCDEF", 0.97)], n_variants=1)(b"x") == "ABCDEF"


def test_relaxed_mode_still_enforces_length_but_drops_confidence_gates():
    s = _solver([R("ABCDEF", 0.2)] * 3)
    assert s(b"x") is None
    s.relaxed = True
    assert s(b"x") == "ABCDEF" and s.last_decision.reason == "ok_relaxed"
    s2 = _solver([R("AB", 0.99)] * 3)
    s2.relaxed = True
    assert s2(b"x") is None


def test_tunable_thresholds_from_env(monkeypatch):
    s = _solver([R("ABCDEF", 0.6)] * 3)
    assert s(b"x") is None
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_MIN_CHAR_CONF", "0.3")
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_MIN_MEAN_CONF", "0.5")
    assert s(b"x") == "ABCDEF"


def test_ocr_unavailable_when_recogniser_cannot_load():
    class Boom:
        unavailable = True
        def recognize(self, img, charset):
            raise ImportError("no rapidocr")
    s = ocr.CaptchaOcrSolver(recognizer=Boom(), variants_fn=lambda b: [("v", np.zeros((8, 8, 3), np.uint8))])
    assert s(b"x") is None and s.last_decision.reason == "ocr_unavailable"


# ---------------------------------------------------------------- preprocessing (synthetic image)
def _synthetic_png():
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGB", (160, 50), (235, 235, 245))
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.load_default(size=30)
    except TypeError:
        font = ImageFont.load_default()
    d.text((12, 6), "QWERTY", fill=(20, 20, 90), font=font)
    for y in (12, 25, 38):                       # thin noise lines across the glyphs
        d.line([(0, y), (160, y + 6)], fill=(150, 60, 60), width=1)
    rng = np.random.RandomState(7)
    arr = np.array(img)
    for _ in range(80):
        arr[rng.randint(0, 50), rng.randint(0, 160)] = (0, 0, 0)
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, format="PNG")
    return buf.getvalue()


def test_preprocess_makes_multiple_clean_variants():
    variants = ocr.preprocess_variants(_synthetic_png())
    names = [n for n, _ in variants]
    assert len(variants) >= 7 and len(set(names)) == len(names)
    for name, v in variants:
        assert v.dtype == np.uint8 and v.ndim == 3 and v.shape[2] == 3
        assert v.shape[0] >= 3 * 50 and v.shape[1] >= 3 * 160, name   # upscaled (>= x3) incl. padding
        assert v.mean() > 128, name                                    # text dark on a light background


def test_thin_line_removal_keeps_thick_glyph_strokes():
    import cv2
    white = np.zeros((90, 200), np.uint8)
    white[20:70, 30:42] = 255              # thick glyph stroke (12px)
    white[44:46, 0:200] = 255              # 2px noise line crossing it
    out = ocr._remove_thin_lines(white, 3, 1)
    assert out[20:70, 30:42].mean() > 240                  # stroke intact
    assert out[44:46, 100:200].max() == 0                  # line gone away from the glyph
    speck = np.zeros((90, 200), np.uint8)
    speck[5, 5] = 255
    speck[30:70, 60:90] = 255
    cleaned = ocr._remove_specks(speck)
    assert cleaned[5, 5] == 0 and cleaned[40, 70] == 255


def test_end_to_end_real_preprocessing_with_fake_recogniser_votes_over_all_variants():
    rec = _FakeRec([R("QWERTY", 0.95)])
    s = ocr.CaptchaOcrSolver(recognizer=rec)
    assert s(_synthetic_png()) == "QWERTY"
    assert rec.i >= 7 and s.last_decision.n_variants == rec.i


# ---------------------------------------------------------------- refresh-first + gated loop
def test_refresh_first_never_solves_the_page_load_image(monkeypatch):
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_MODE", "auto")
    seen = []
    sess = _Sess()
    code = solve_and_verify_session_captcha(sess, "csrf", log_callback=lambda m: None,
                                            ocr_fn=lambda img: seen.append(img) or SECRET_A)
    assert code == SECRET_A
    assert seen == [b"IMG1"]                     # IMG0 (shown on first load) was discarded
    assert len(sess.gets) == 2 and len(sess.posts) == 1


def test_refresh_first_in_manual_mode_too(monkeypatch):
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_MODE", "manual")
    shown = []

    class Human:
        def solve(self, image):
            shown.append(image)
            return SECRET_A
    sess = _Sess()
    assert solve_and_verify_session_captcha(sess, "csrf", log_callback=lambda m: None, human=Human()) == SECRET_A
    assert shown == [b"IMG1"]


def test_gated_rejects_cost_a_fresh_image_but_no_check_post_and_no_ledger_hit(monkeypatch, tmp_path):
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_MODE", "auto")
    logs = []
    led = RequestLedger(str(tmp_path / "ec_request_ledger.json"), budget=20)
    before = led.snapshot() if hasattr(led, "snapshot") else None
    solver = _GatedSolver(reject_n=3)
    sess = _Sess()
    code = solve_and_verify_session_captcha(sess, "csrf", log_callback=logs.append, ocr_fn=solver, ledger=led)
    assert code == SECRET_A
    assert len(sess.posts) == 1                       # three low-confidence reads were never submitted
    assert len(sess.gets) == 1 + 4                    # refresh + 3 rejected + 1 solved
    assert solver.images[0] == b"IMG1"
    assert led.get_breaker() is None and led._failure_count() == 0
    if before is not None:
        assert led.snapshot() == before               # refreshing consumed no portal-hit budget
    blob = "\n".join(logs)
    assert SECRET_A not in blob and "accuracy gate" in blob


def test_reject_cap_relaxes_gates_so_flow_always_ends(monkeypatch):
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_MODE", "ocr")
    solver = _GatedSolver(reject_n=0, reject_until_relaxed=True)
    sess = _Sess(accept_after_posts=0)
    code = solve_and_verify_session_captcha(sess, "csrf", log_callback=lambda m: None, ocr_fn=solver)
    assert code == SECRET_A
    assert solver.calls == OCR_MAX_REJECTS + 1        # 8 gated + the first relaxed one
    assert len(sess.posts) == 1
    assert solver.relaxed is False                    # reset afterwards


def test_never_loops_forever_when_solver_always_rejects(monkeypatch):
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_MODE", "ocr")
    solver = _GatedSolver(reject_n=10**6, reason="wrong_length")
    sess = _Sess()
    code = solve_and_verify_session_captcha(sess, "csrf", log_callback=lambda m: None, ocr_fn=solver)
    assert code is None
    assert solver.calls == OCR_MAX_REJECTS + OCR_MAX_ATTEMPTS
    assert len(sess.posts) == 0 and len(sess.gets) == 1 + OCR_MAX_REJECTS + OCR_MAX_ATTEMPTS


def test_submitted_attempts_still_capped_at_five_then_typed(monkeypatch):
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_MODE", "auto")
    solver = _GatedSolver(reject_n=2, code=SECRET_B)
    human = FixedSolver(SECRET_A)
    sess = _Sess(accept_after_posts=OCR_MAX_ATTEMPTS)
    code = solve_and_verify_session_captcha(sess, "csrf", log_callback=lambda m: None, ocr_fn=solver, human=human)
    assert code == SECRET_A and human.calls == 1
    assert len(sess.posts) == OCR_MAX_ATTEMPTS + 1


def test_ocr_unavailable_goes_straight_to_typed_without_burning_fetches(monkeypatch):
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_MODE", "auto")

    class Missing:
        relaxed = False
        last_decision = None
        def __call__(self, image):
            self.last_decision = ocr.Decision(None, "ocr_unavailable")
            return None
    human = FixedSolver(SECRET_A)
    sess = _Sess()
    assert solve_and_verify_session_captcha(sess, "csrf", log_callback=lambda m: None, ocr_fn=Missing(), human=human) == SECRET_A
    assert len(sess.gets) == 1 + 1 + 1                # refresh, one OCR probe, one typed image


# ---------------------------------------------------------------- stats are code-free
def test_stats_have_timings_and_outcomes_but_never_the_code(monkeypatch):
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_MODE", "auto")
    solver = _GatedSolver(reject_n=1, code=SECRET_A)
    sess = _Sess(accept_after_posts=1)
    code = solve_and_verify_session_captcha(sess, "csrf-secret-token", log_callback=lambda m: None, ocr_fn=solver)
    assert code == SECRET_A
    raw = open(stats.stats_path(), encoding="utf-8").read()
    assert SECRET_A not in raw and "csrf-secret-token" not in raw and "IMG" not in raw
    evs = [json.loads(l) for l in raw.splitlines()]
    assert [e["outcome"] for e in evs] == ["reject_low_confidence", "rejected", "accepted"]
    assert [e["submitted"] for e in evs] == [False, True, True]
    assert all("total_ms" in e and "fetch_ms" in e and e["session"] == evs[0]["session"] for e in evs)
    acc = evs[-1]
    assert acc["code_len"] == len(SECRET_A) and acc["code_has_digit"] is False and "code" not in acc
    summ = stats.summarize()
    assert summ["ocr_submitted"] == 2 and summ["ocr_accepted"] == 1 and summ["ocr_unsubmitted_refreshes"] == 1
    assert summ["ocr_submit_success_rate"] == 0.5


def test_stats_can_be_disabled(monkeypatch, tmp_path):
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_STATS", "off")
    stats.record_event({"outcome": "accepted"})
    assert stats.load_events() == []


def test_sample_collection_is_opt_in_and_local(monkeypatch, tmp_path):
    assert stats.collect_accepted_sample(b"png", SECRET_A) is None
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_COLLECT", "1")
    path = stats.collect_accepted_sample(b"png", SECRET_A)
    assert path and os.path.isfile(path) and str(tmp_path) in path
    gi = open(os.path.join(os.path.dirname(__file__), "..", ".gitignore"), encoding="utf-8").read()
    assert "data/captcha_stats.jsonl" in gi and "data/captcha_samples/" in gi
