"""Captcha accuracy layer: uppercase + A-Z whitelist, refresh-first, gated rejects that cost no
portal check, consensus voting, preprocessing, and code-free local stats. Offline: the recogniser is
faked (the real RapidOCR runs on the user's PC); preprocessing runs on a synthetic image."""
import io
import json
import os
import random
import sys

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


# ---------------------------------------------------------------- uppercase / charset / length
def test_all_output_is_uppercase():
    assert sanitize_captcha_text("abCd12") == "ABCD12"
    assert ocr.normalize_text("aB-c", ocr.ALNUM) == "ABC"


def test_digits_are_never_folded_into_letters_and_all_36_glyphs_are_allowed():
    # O/0, I/1, S/5, B/8 are all valid characters: nothing is folded, only lowercase -> uppercase
    assert ocr.normalize_text("O0I1S5B8Z2G6", ocr.ALNUM) == "O0I1S5B8Z2G6"
    assert ocr.normalize_text("a1b0", ocr.ALNUM) == "A1B0"
    assert ocr.normalize_text("a b.c", ocr.ALNUM) == "ABC"
    assert set(ocr.allowed_charset()) == set("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")


def test_charset_and_length_defaults_and_env(monkeypatch):
    assert ocr.allowed_charset() == ocr.ALNUM and ocr.expected_lengths() == (5,)
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_CHARSET", "alpha")
    assert ocr.allowed_charset() == ocr.UPPER
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_CHARSET", "abc12")
    assert ocr.allowed_charset() == "12ABC"
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_LENGTH", "5-6")
    assert ocr.expected_lengths() == (5, 6)
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_LENGTH", "6")
    assert ocr.expected_lengths() == (6,)


def test_no_letter_digit_composition_rule_by_default(monkeypatch):
    """All digits, all letters or any mix are valid (t108u)."""
    assert ocr.require_mixed() is False
    for code in ("12345", "ABCDE", "A1B2C"):
        reads = [R(code, 0.95) for _ in range(4)]
        text, _, _, _ = ocr.consensus(reads, (5,), ocr.ALNUM, ocr.require_mixed())
        assert text == code
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_REQUIRE_MIXED", "1")
    assert ocr.require_mixed() is True


def test_optional_mixed_rule_picks_best_sequence_by_dp():
    K = len(ocr.ALNUM)
    M = np.full((5, K), 0.001)
    for p, ch in enumerate("ABCDE"):
        M[p, ocr.ALNUM.index(ch)] = 0.9
    M[3, ocr.ALNUM.index("0")] = 0.3          # position 3 is the cheapest place to put a digit
    text, confs = ocr.constrained_best(M, ocr.ALNUM, need_mixed=True)
    assert text == "ABC0E" and any(c.isdigit() for c in text)
    assert ocr.constrained_best(M, ocr.ALNUM, need_mixed=False)[0] == "ABCDE"


# ---------------------------------------------------------------- CTC -> segments -> 5 positions
CHARS = ["blank", "0", "O", "o", "A", "1", "I", "#", "5", "S", "B", "8"]


def _probs(seq, top=0.9):
    """seq: list of column indices, one per timestep."""
    P = np.full((len(seq), len(CHARS)), (1 - top) / (len(CHARS) - 1))
    for t, c in enumerate(seq):
        P[t, c] = top
    return P


def test_segments_keep_digits_and_letters_apart_and_merge_only_lowercase():
    # '0' blank 'o' blank '5' blank '#'(not in charset) blank 'S' 'S' blank '1' blank 'B'
    seq = [1, 0, 3, 0, 8, 0, 7, 0, 9, 9, 0, 5, 0, 10]
    segs = ocr.ctc_segments(_probs(seq), CHARS, ocr.ALNUM)
    got = "".join(ocr.ALNUM[int(s.vec.argmax())] for s in segs)
    assert got == "0O5S1B"                      # '0' stays a digit, 'o'->'O' (case only), '5' stays 5; '#' ignored
    assert all(0.0 < s.peak <= 1.0 for s in segs)


def test_confusable_pair_is_decided_by_probability_mass_not_a_rule():
    P = np.zeros((1, len(CHARS)))
    P[0, 0] = 0.1
    P[0, 1] = 0.25      # '0'
    P[0, 2] = 0.30      # 'O'
    P[0, 3] = 0.30      # 'o'  (merges into O: O total 0.60 beats 0 at 0.25)
    P[0, 4] = 0.05
    seg = ocr.ctc_segments(P, CHARS, ocr.ALNUM)[0]
    assert ocr.ALNUM[int(seg.vec.argmax())] == "O"
    P[0, 1], P[0, 2], P[0, 3] = 0.70, 0.08, 0.07
    seg = ocr.ctc_segments(P, CHARS, ocr.ALNUM)[0]
    assert ocr.ALNUM[int(seg.vec.argmax())] == "0"


def test_blurry_confusable_glyph_is_one_segment_not_two():
    seq = [1, 1, 2, 2, 0, 4]                    # 0,0,O,O then A: one blurry O/0 glyph, then A
    segs = ocr.ctc_segments(_probs(seq), CHARS, ocr.ALNUM)
    assert len(segs) == 2


def test_fit_to_five_drops_noise_and_splits_a_doubled_char():
    def seg(ch, peak=0.95, frames=2):
        v = np.zeros(len(ocr.ALNUM)); v[ocr.ALNUM.index(ch)] = peak
        return ocr.Segment(v, peak, frames)
    five = [seg(c) for c in "AB12C"]
    assert ocr.fit_segments(five, 5).shape == (5, len(ocr.ALNUM))
    noisy = five + [seg("Z", peak=0.2, frames=1)]
    assert "".join(ocr.ALNUM[i] for i in ocr.fit_segments(noisy, 5).argmax(axis=1)) == "AB12C"
    assert ocr.fit_segments(five + [seg("Z", 0.9)], 5) is None          # a strong extra char is ambiguous
    doubled = [seg("A"), seg("5", frames=5), seg("B"), seg("C")]          # '55' collapsed into one wide run
    assert "".join(ocr.ALNUM[i] for i in ocr.fit_segments(doubled, 5).argmax(axis=1)) == "A55BC"
    assert ocr.fit_segments([seg("A"), seg("B"), seg("C")], 5) is None


# ---------------------------------------------------------------- consensus
def R(text, c=0.9, name=""):
    return ocr.Read(text, [c] * len(text), name)


def test_consensus_averages_per_position_and_picks_length_first():
    reads = [R("AB1DE"), R("AB1DE"), R("ABXDE", 0.6), R("ABCD", 0.9), R("ZZZZZZZZZZ")]
    text, confs, weakest, n = ocr.consensus(reads, (4, 5, 6), ocr.ALNUM)
    assert text == "AB1DE" and n == 3 and len(confs) == 5
    assert 0.5 < weakest < 1.0


def test_consensus_rejects_when_no_read_has_allowed_length():
    assert ocr.consensus([R("AB"), R("ABCDEFGHIJ")], (5,), ocr.ALNUM)[0] is None
    assert ocr.consensus([], (5,), ocr.ALNUM)[0] is None


def test_look_alike_resolved_by_voting_over_variants():
    # three variants say 0, two say O at the same position, with similar confidence -> majority mass wins
    reads = [R("AB0DE", 0.8), R("AB0DE", 0.8), R("AB0DE", 0.8), R("ABODE", 0.8), R("ABODE", 0.8)]
    assert ocr.consensus(reads, (5,), ocr.ALNUM)[0] == "AB0DE"
    reads = [R("ABODE", 0.9), R("ABODE", 0.9), R("AB0DE", 0.5)]
    assert ocr.consensus(reads, (5,), ocr.ALNUM)[0] == "ABODE"


# ---------------------------------------------------------------- decision gates (fake recogniser)
class _FakeRec:
    def __init__(self, reads):
        self.reads, self.i = reads, 0

    def recognize(self, img, charset, fit_length=None):
        r = self.reads[self.i % len(self.reads)]
        self.i += 1
        return r.text, r.confs


def _solver(reads, n_variants=None):
    n = n_variants or len(reads)
    return ocr.CaptchaOcrSolver(recognizer=_FakeRec(reads),
                                variants_fn=lambda b: [(f"v{i}", np.zeros((8, 8, 3), np.uint8)) for i in range(n)])


def test_decision_accepts_consistent_confident_reads_and_uppercases():
    s = _solver([R("AB1DE", 0.95)] * 5)
    assert s(b"x") == "AB1DE"
    assert s.last_decision.reason == "ok" and s.last_decision.agreement == 1.0
    assert _solver([R("12345", 0.95)] * 3)(b"x") == "12345"        # all digits is valid
    assert _solver([R("ABCDE", 0.95)] * 3)(b"x") == "ABCDE"        # all letters is valid


def test_decision_rejects_wrong_length_low_conf_and_weak_agreement(monkeypatch):
    assert _solver([R("AB1", 0.99)] * 4)(b"x") is None               # too short
    assert _solver([R("AB12CD", 0.99)] * 4)(b"x") is None            # too long (exactly 5 required)
    s = _solver([R("AB1DE", 0.5)] * 3)
    assert s(b"x") is None and s.last_decision.reason == "low_confidence"
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_MIN_CHAR_CONF", "0.05")
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_MIN_MEAN_CONF", "0.3")
    weak = _solver([R("AB1DE", 0.9), R("AB2DE", 0.9), R("AB3DE", 0.9), R("AB4DE", 0.9)])
    assert weak(b"x") is None and weak.last_decision.reason == "weak_agreement"
    assert _solver([R("AB1DE", 0.8)], n_variants=1)(b"x") is None     # a single unconfirmed read below the bar
    assert _solver([R("AB1DE", 0.97)], n_variants=1)(b"x") == "AB1DE"


def test_relaxed_mode_still_enforces_length_but_drops_confidence_gates():
    s = _solver([R("AB1DE", 0.2)] * 3)
    assert s(b"x") is None
    s.relaxed = True
    assert s(b"x") == "AB1DE" and s.last_decision.reason == "ok_relaxed"
    s2 = _solver([R("AB1", 0.99)] * 3)
    s2.relaxed = True
    assert s2(b"x") is None


def test_tunable_thresholds_from_env(monkeypatch):
    s = _solver([R("AB1DE", 0.6)] * 3)
    assert s(b"x") is None
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_MIN_CHAR_CONF", "0.3")
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_MIN_MEAN_CONF", "0.5")
    assert s(b"x") == "AB1DE"


def test_ocr_unavailable_when_recogniser_cannot_load():
    class Boom:
        unavailable = True
        def recognize(self, img, charset, fit_length=None):
            raise ImportError("no rapidocr")
    s = ocr.CaptchaOcrSolver(recognizer=Boom(), variants_fn=lambda b: [("v", np.zeros((8, 8, 3), np.uint8))])
    assert s(b"x") is None and s.last_decision.reason == "ocr_unavailable"


# ---------------------------------------------------------------- preprocessing: GRID REMOVAL FIRST
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import captcha_synth as synth  # noqa: E402


def _png(label, seed=3, **kw):
    return synth.render(label, random.Random(seed), **kw)


def _variants(png):
    return dict(ocr.preprocess_variants(png))


def test_every_variant_is_derived_from_the_grid_free_image():
    v = _variants(_png("A7K2Z"))
    assert len(v) >= 8
    assert not any(n in ("color_x3", "gray_flat_x3") for n in v)            # the raw image never reaches the OCR
    assert all(n.startswith("gridfree_") for n in v)
    for name, img in v.items():
        assert img.dtype == np.uint8 and img.ndim == 3 and img.shape[2] == 3
        assert img.shape[0] >= 3 * 50 and img.shape[1] >= 3 * 150, name       # upscaled
        assert img.mean() > 170, name                                         # characters on a clean light page


def _longest_run(v):
    best = cur = 0
    for x in v:
        cur = cur + 1 if x else 0
        best = max(best, cur)
    return best


def test_grid_is_removed_completely_from_every_variant():
    """The same image with and without the grid must give (almost) identical grid-free variants,
    and no long straight horizontal/vertical run may survive in the binary variants."""
    with_grid = _variants(_png("H5N7Q", grid=True))
    no_grid = _variants(_png("H5N7Q", grid=False))
    for name in ("gridfree_ink_x3", "gridfree_lab_x3", "gridfree_ink_nostrike_x3", "gridfree_ink_inpaint_x3"):
        a = with_grid[name][:, :, 0] < 128
        b = no_grid[name][:, :, 0] < 128
        diff = (a ^ b).sum() / max(1, (a | b).sum())
        assert diff < 0.06, (name, diff)
        H, W = a.shape
        row_run = max(_longest_run(r) for r in a)
        col_run = max(_longest_run(c) for c in a.T)
        assert row_run < 0.3 * W and col_run < 0.8 * H                        # no grid line left
    # the colour/gray variants have a pure white page where the grid was
    color = with_grid["gridfree_color_x3"]
    bgmask = no_grid["gridfree_ink_x3"][:, :, 0] > 200
    assert (color[bgmask][:, 0] > 240).mean() > 0.97


def test_thin_line_removal_keeps_thick_glyph_strokes_and_grid_lines_go():
    white = np.zeros((90, 200), np.uint8)
    white[20:70, 30:42] = 255              # thick glyph stroke (12px)
    white[44:46, 0:200] = 255              # 2px noise line crossing it
    out = ocr._remove_thin_lines(white, 3, 1)
    assert out[20:70, 30:42].mean() > 240
    assert out[44:46, 100:200].max() == 0
    grid = np.zeros((150, 450), np.uint8)
    for x in range(0, 450, 30):
        grid[:, x:x + 3] = 255
    for y in range(0, 150, 30):
        grid[y:y + 3, :] = 255
    grid[40:110, 200:215] = 255             # a glyph stem crossing grid lines
    cleaned = ocr._remove_thin_lines(ocr._remove_grid_lines(grid, 3), 3, 2, k=7)   # as in the pipeline
    assert cleaned[45:105, 202:213].mean() > 200          # stem kept
    assert cleaned[:, :190].sum() == 0                    # grid gone away from the stem


def test_strike_line_is_detected_and_glyphs_are_not():
    import cv2
    white = np.zeros((150, 450), np.uint8)
    white[30:120, 40:56] = 255                                  # tall stem (no strike)
    cv2.line(white, (250, 15), (430, 130), 255, 12)             # thick diagonal strike
    mask, found = ocr.strike_line_mask(white)
    assert found
    assert mask[75, 340] > 0                                    # on the strike
    assert mask[30:120, 40:56].sum() == 0                       # glyph stem untouched
    none, found2 = ocr.strike_line_mask(np.where(np.zeros_like(white) == 0, 0, 0).astype(np.uint8) + _stem_only())
    assert not found2


def _stem_only():
    w = np.zeros((150, 450), np.uint8)
    w[30:120, 40:56] = 255
    w[100:116, 40:90] = 255
    return w


def test_debug_images_are_written_only_when_enabled(monkeypatch, tmp_path):
    png = _png("A7K2Z")
    ocr.preprocess_variants(png)
    assert not list(tmp_path.glob("*.png"))
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_DEBUG", str(tmp_path / "dbg"))
    ocr.preprocess_variants(png)
    names = sorted(p.name.split("_")[0] for p in (tmp_path / "dbg").glob("*.png"))
    assert names == ["grid", "variants"]
    gi = open(os.path.join(os.path.dirname(__file__), "..", ".gitignore"), encoding="utf-8").read()
    assert "data/captcha_debug/" in gi


def test_end_to_end_real_preprocessing_with_fake_recogniser_votes_over_all_variants():
    rec = _FakeRec([R("A7K2Z", 0.95)])
    s = ocr.CaptchaOcrSolver(recognizer=rec)
    assert s(_png("A7K2Z")) == "A7K2Z"
    assert rec.i >= 8 and s.last_decision.n_variants == rec.i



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
