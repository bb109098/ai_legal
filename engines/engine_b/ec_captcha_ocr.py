"""Accuracy-first, fully deterministic OCR for the TNREGINET ``SimpleCaptcha`` image.

No LLM, no network. The pipeline is:

 1. PREPROCESS -> several cleaned variants of the same image (upscale, grayscale,
    background flattening, denoise, Otsu + adaptive threshold, thin-line removal,
    speck removal, morphology, polarity normalisation, padding).
 2. RECOGNISE each variant with RapidOCR (recognition only) and decode the raw CTC
    probabilities against a RESTRICTED CHARSET (default A-Z): every probability
    mass that belongs to a lowercase twin or a classic confusable digit
    (0->O, 1->I, 5->S, 8->B ...) is merged into the uppercase letter, so the
    answer can never contain a character the portal does not use. Each character
    keeps its own confidence.
 3. CONSENSUS across variants: vote on length first, then per position with
    confidence weights.
 4. GATE: wrong length, low per-character confidence, low mean confidence or weak
    agreement -> the read is REJECTED (``decision.text is None``) and the caller
    fetches a fresh image instead of spending a portal check on a likely-wrong guess.

The portal captcha is always UPPERCASE, so output is forced to uppercase. Digits are
only allowed when configured (AI_LEGAL_CAPTCHA_CHARSET=alnum) or when portal-accepted
codes recorded in the local stats file prove digits occur.

Honest limit: thresholds below are starting values. They are tuned from the
local stats file / ``scripts/captcha_eval.py`` once real labelled samples exist.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

try:  # pragma: no cover - import guard
    import numpy as np
except Exception:  # pragma: no cover
    np = None  # type: ignore

import ec_captcha_stats as _stats

UPPER = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
DIGITS = "0123456789"
# Visually confusable characters folded onto the uppercase letter when digits are not allowed.
CONFUSABLE_TO_ALPHA = {"0": "O", "1": "I", "5": "S", "8": "B", "2": "Z", "6": "G", "|": "I", "!": "I"}

DEFAULT_MIN_LEN = 4
DEFAULT_MAX_LEN = 8


def _envf(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return default


# ------------------------------------------------------------------ configuration
def allowed_charset() -> str:
    """A-Z by default. AI_LEGAL_CAPTCHA_CHARSET: alpha | alnum | explicit characters.
    Otherwise digits are enabled only if a portal-accepted code with a digit was recorded."""
    raw = (os.environ.get("AI_LEGAL_CAPTCHA_CHARSET") or "").strip()
    low = raw.lower()
    if low in ("alpha", "a-z", "letters"):
        return UPPER
    if low in ("alnum", "a-z0-9", "alphanumeric"):
        return UPPER + DIGITS
    if raw:
        chars = "".join(sorted({c for c in raw.upper() if c.isalnum() and c.isascii()}))
        if chars:
            return chars
    if _stats.learned_profile().get("digit_seen"):
        return UPPER + DIGITS
    return UPPER


def expected_lengths() -> Tuple[int, ...]:
    """AI_LEGAL_CAPTCHA_LENGTH='6' | '5,6' | '4-6'. Else learned from portal-accepted codes
    (>=8 samples and >=85% share of one length), else 4..8."""
    raw = (os.environ.get("AI_LEGAL_CAPTCHA_LENGTH") or "").strip()
    if raw:
        try:
            if "-" in raw:
                lo, hi = raw.split("-", 1)
                return tuple(range(int(lo), int(hi) + 1))
            vals = tuple(sorted({int(x) for x in raw.split(",") if x.strip()}))
            if vals:
                return vals
        except ValueError:
            pass
    prof = _stats.learned_profile()
    hist = prof.get("length_hist") or {}
    total = sum(hist.values())
    if total >= 8:
        length, cnt = max(hist.items(), key=lambda kv: kv[1])
        if cnt / total >= 0.85:
            return (int(length),)
    return tuple(range(DEFAULT_MIN_LEN, DEFAULT_MAX_LEN + 1))


# ------------------------------------------------------------------ text helpers
def normalize_text(raw: str, charset: str) -> str:
    """Uppercase, fold confusables when letters only, drop anything outside the charset."""
    out = []
    for ch in (raw or ""):
        c = ch.upper()
        if c in charset:
            out.append(c)
        elif c in CONFUSABLE_TO_ALPHA and CONFUSABLE_TO_ALPHA[c] in charset and c not in charset:
            out.append(CONFUSABLE_TO_ALPHA[c])
    return "".join(out)


@dataclass
class Read:
    """One recogniser result for one preprocessing variant."""
    text: str
    confs: List[float]
    variant: str = ""


@dataclass
class Decision:
    text: Optional[str]                 # final uppercase code, or None when rejected
    reason: str                         # ok | ok_relaxed | no_read | wrong_length | low_confidence | weak_agreement | ocr_unavailable
    length: int = 0
    mean_conf: float = 0.0
    min_conf: float = 0.0
    agreement: float = 0.0              # weakest per-position weighted agreement 0..1
    n_variants: int = 0
    n_reads: int = 0
    ms_preprocess: float = 0.0
    ms_ocr: float = 0.0
    candidate_text: Optional[str] = None  # the best guess even when rejected (never logged/committed)


# ------------------------------------------------------------------ CTC decode with whitelist
def ctc_decode_restricted(probs: "np.ndarray", character: Sequence[str], charset: str,
                          blank_index: int = 0) -> Tuple[str, List[float]]:
    """Greedy CTC decode over a restricted charset.

    probs: [T, C] softmax probabilities; ``character[i]`` is the glyph of column i
    (column ``blank_index`` is the CTC blank). Mass of lowercase twins and confusable digits
    is merged into the allowed uppercase class. Returns (text, per-char confidence).
    """
    classes: List[str] = []
    col_class: Dict[int, int] = {}
    for idx, glyph in enumerate(character):
        if idx == blank_index or not glyph:
            continue
        g = glyph.upper() if len(glyph) == 1 else ""
        target = None
        if g in charset:
            target = g
        elif g in CONFUSABLE_TO_ALPHA and CONFUSABLE_TO_ALPHA[g] in charset:
            target = CONFUSABLE_TO_ALPHA[g]
        if target is None:
            continue
        if target not in classes:
            classes.append(target)
        col_class[idx] = classes.index(target)
    T = probs.shape[0]
    mat = np.zeros((T, len(classes) + 1), dtype=np.float64)   # col 0 = "no allowed char", 1.. = classes
    for idx, ci in col_class.items():
        if idx < probs.shape[1]:
            mat[:, ci + 1] += probs[:, idx]
    # Blank AND the mass of glyphs outside the charset both mean "no allowed character here".
    # They are not renormalised away, so a step dominated by a forbidden glyph cannot turn into a
    # spurious letter; confidences stay true model probabilities.
    mat[:, 0] = np.maximum(probs.sum(axis=1) - mat[:, 1:].sum(axis=1), 0.0)
    best = mat.argmax(axis=1)
    text, confs = [], []
    prev, run_best = 0, 0.0
    for t in range(T):
        b = int(best[t])
        if b != 0 and b == prev:
            run_best = max(run_best, float(mat[t, b]))
            confs[-1] = run_best
        elif b != 0:
            text.append(classes[b - 1])
            run_best = float(mat[t, b])
            confs.append(run_best)
        prev = b
    return "".join(text), confs


# ------------------------------------------------------------------ consensus
def consensus(reads: Sequence[Read], lengths: Sequence[int]) -> Tuple[Optional[str], List[float], float, int]:
    """Vote the final text. Returns (text, per-char conf, weakest per-position agreement, n_used).

    Length is chosen first (confidence-weighted vote among reads whose length is allowed),
    then every position is a confidence-weighted vote among reads of that length."""
    usable = [r for r in reads if r.text and len(r.text) in lengths and len(r.confs) == len(r.text)]
    if not usable:
        return None, [], 0.0, 0
    weight_by_len: Dict[int, float] = {}
    for r in usable:
        weight_by_len[len(r.text)] = weight_by_len.get(len(r.text), 0.0) + (sum(r.confs) / len(r.confs))
    best_len = max(sorted(weight_by_len), key=lambda L: weight_by_len[L])
    pool = [r for r in usable if len(r.text) == best_len]
    out, confs, weakest = [], [], 1.0
    for pos in range(best_len):
        tally: Dict[str, float] = {}
        best_conf: Dict[str, float] = {}
        for r in pool:
            tally[r.text[pos]] = tally.get(r.text[pos], 0.0) + r.confs[pos]
            best_conf[r.text[pos]] = max(best_conf.get(r.text[pos], 0.0), r.confs[pos])
        total = sum(tally.values()) or 1.0
        ch = max(sorted(tally), key=lambda c: tally[c])
        out.append(ch)
        weakest = min(weakest, tally[ch] / total)
        # confidence of the winning glyph = its mean confidence over the reads that chose it
        voters = [r.confs[pos] for r in pool if r.text[pos] == ch]
        confs.append(sum(voters) / len(voters))
    return "".join(out), confs, weakest, len(pool)


# ------------------------------------------------------------------ preprocessing
def _odd(n: int) -> int:
    n = int(max(3, n))
    return n if n % 2 else n + 1


def _decode_image(image_bytes: bytes):
    import cv2
    arr = np.frombuffer(image_bytes, np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_UNCHANGED)
    if img is None:  # e.g. GIF: use PIL
        from PIL import Image
        import io
        pil = Image.open(io.BytesIO(image_bytes))
        pil.seek(0)
        img = cv2.cvtColor(np.array(pil.convert("RGBA")), cv2.COLOR_RGBA2BGRA)
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    elif img.shape[2] == 4:
        a = img[:, :, 3:4].astype(np.float32) / 255.0
        img = (img[:, :, :3].astype(np.float32) * a + 255.0 * (1 - a)).astype(np.uint8)
    return img


def _flatten_background(gray):
    """Divide by a large-kernel morphological-close background estimate: removes shading/gradients."""
    import cv2
    k = _odd(min(gray.shape[:2]) // 2)
    bg = cv2.morphologyEx(gray, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    bg = cv2.GaussianBlur(bg, (0, 0), max(1.0, k / 6.0))
    return cv2.divide(gray, np.maximum(bg, 1), scale=255)


def _text_white(binary):
    """Return an image where text is WHITE on black (polarity normalised: text is the minority)."""
    return binary if (binary > 0).mean() < 0.5 else 255 - binary


def _remove_thin_lines(white, scale: int, strength: int):
    """Opening removes strokes thinner than the kernel (noise lines); one geodesic dilation
    step restores the rounded corners of real glyph strokes."""
    import cv2
    k = _odd(int(round(scale * (0.6 + 0.3 * strength))) + 1)
    se = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    opened = cv2.morphologyEx(white, cv2.MORPH_OPEN, se)
    grown = cv2.dilate(opened, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)))
    return cv2.bitwise_and(grown, white)


def _remove_specks(white, min_area_ratio: float = 0.0015):
    import cv2
    n, labels, stats, _ = cv2.connectedComponentsWithStats(white, connectivity=8)
    min_area = max(8, int(white.shape[0] * white.shape[1] * min_area_ratio))
    keep = np.zeros_like(white)
    for i in range(1, n):
        if stats[i, cv2.CC_STAT_AREA] >= min_area:
            keep[labels == i] = 255
    return keep


def _finish(white, pad: int = 20):
    """text black on white, padded, 3-channel (what the recogniser expects)."""
    import cv2
    out = cv2.copyMakeBorder(255 - white, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=255)
    return cv2.cvtColor(out, cv2.COLOR_GRAY2BGR)


def preprocess_variants(image_bytes: bytes) -> List[Tuple[str, "np.ndarray"]]:
    """Deterministic set of cleaned variants of one captcha image."""
    import cv2
    img = _decode_image(image_bytes)
    variants: List[Tuple[str, Any]] = []

    def up(a, s):
        return cv2.resize(a, None, fx=s, fy=s, interpolation=cv2.INTER_CUBIC)

    s3 = up(img, 3)
    gray3 = cv2.cvtColor(s3, cv2.COLOR_BGR2GRAY)
    chanmin3 = s3.min(axis=2)                       # coloured noise/lines are bright in at least one channel
    den3 = cv2.medianBlur(gray3, 3)
    flat3 = _flatten_background(den3)
    flat_cm = _flatten_background(cv2.medianBlur(chanmin3, 3))

    variants.append(("color_x3", cv2.copyMakeBorder(s3, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=(255, 255, 255))))
    variants.append(("gray_flat_x3", cv2.cvtColor(cv2.copyMakeBorder(flat3, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=255), cv2.COLOR_GRAY2BGR)))

    _, otsu = cv2.threshold(flat3, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    w_otsu = _text_white(otsu)
    variants.append(("otsu_x3", _finish(w_otsu)))

    block = _odd(gray3.shape[0] // 4)
    adap = cv2.adaptiveThreshold(den3, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, block, 10)
    w_adap = _text_white(adap)
    variants.append(("adaptive_x3", _finish(w_adap)))

    nl = _remove_thin_lines(w_otsu, 3, 1)
    variants.append(("otsu_noline_x3", _finish(_remove_specks(nl))))

    nl2 = _remove_thin_lines(w_adap, 3, 2)
    clean2 = cv2.morphologyEx(_remove_specks(nl2), cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)))
    variants.append(("adaptive_noline_close_x3", _finish(clean2)))

    _, otsu_cm = cv2.threshold(flat_cm, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    cm = _remove_specks(_remove_thin_lines(_text_white(otsu_cm), 3, 1))
    variants.append(("chanmin_otsu_noline_x3", _finish(cm)))

    s4 = up(img, 4)
    den4 = cv2.medianBlur(cv2.cvtColor(s4, cv2.COLOR_BGR2GRAY), 3)
    adap4 = cv2.adaptiveThreshold(den4, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, _odd(den4.shape[0] // 4), 10)
    variants.append(("adaptive_noline_x4", _finish(_remove_specks(_remove_thin_lines(_text_white(adap4), 4, 1)))))
    return variants


# ------------------------------------------------------------------ recogniser (RapidOCR)
class RapidOcrRecognizer:
    """Recognition-only RapidOCR wrapper. Uses the raw CTC logits (restricted-charset decode)
    when the installed RapidOCR exposes them, else the public API with a post-filter."""

    def __init__(self) -> None:
        self._ocr = None
        self._raw_ok: Optional[bool] = None
        self.unavailable = False

    def _load(self):
        if self._ocr is None:
            try:
                from rapidocr_onnxruntime import RapidOCR
                self._ocr = RapidOCR()
            except Exception:
                self.unavailable = True
                raise
        return self._ocr

    def _raw(self, img, charset: str) -> Optional[Tuple[str, List[float]]]:
        ocr = self._load()
        rec = getattr(ocr, "text_rec", None)
        sess = getattr(rec, "session", None) if rec is not None else None
        chars = getattr(getattr(rec, "postprocess_op", None), "character", None)
        if rec is None or sess is None or not chars or not hasattr(rec, "resize_norm_img"):
            return None
        h, w = img.shape[:2]
        shape = getattr(rec, "rec_image_shape", [3, 48, 320])
        ratio = max(shape[2] / float(shape[1]), w / float(h))
        norm = rec.resize_norm_img(img, ratio)[np.newaxis, :].astype(np.float32)
        out = sess(norm)[0]
        arr = np.asarray(out)[0]
        # Some builds emit logits, others softmax. Normalise only if rows do not already sum to ~1.
        if arr.min() < 0 or abs(float(arr[0].sum()) - 1.0) > 1e-2:
            e = np.exp(arr - arr.max(axis=1, keepdims=True))
            arr = e / e.sum(axis=1, keepdims=True)
        return ctc_decode_restricted(arr, list(chars), charset)

    def recognize(self, img, charset: str) -> Tuple[str, List[float]]:
        if self._raw_ok is not False:
            try:
                got = self._raw(img, charset)
                if got is not None:
                    self._raw_ok = True
                    return got
                self._raw_ok = False
            except ImportError:
                raise
            except Exception:
                self._raw_ok = False
        ocr = self._load()
        res = ocr(img, use_det=False, use_cls=False, use_rec=True)
        res = res[0] if isinstance(res, tuple) else res
        if not res:
            return "", []
        first = res[0]
        raw_text = str(first[0]) if isinstance(first, (list, tuple)) else str(first)
        score = float(first[1]) if isinstance(first, (list, tuple)) and len(first) > 1 else 0.5
        text = normalize_text(raw_text, charset)
        return text, [score] * len(text)


# ------------------------------------------------------------------ the solver
class CaptchaOcrSolver:
    """Callable ``solver(image_bytes) -> Optional[str]``. ``last_decision`` explains each call.

    ``relaxed`` is switched on by the caller after too many unsubmitted rejects: the confidence
    and agreement gates are skipped (length and charset stay enforced) so the flow still ends."""

    MIN_CHAR_CONF = 0.45
    MIN_MEAN_CONF = 0.70
    MIN_AGREEMENT = 0.50
    HIGH_CONF_SINGLE = 0.90     # a lone surviving read must be at least this confident

    def __init__(self, recognizer: Optional[Any] = None,
                 variants_fn: Optional[Callable[[bytes], List[Tuple[str, Any]]]] = None) -> None:
        self.recognizer = recognizer or RapidOcrRecognizer()
        self.variants_fn = variants_fn or preprocess_variants
        self.relaxed = False
        self.last_decision: Optional[Decision] = None

    def __call__(self, image_bytes: bytes) -> Optional[str]:
        self.last_decision = self.decide(image_bytes)
        return self.last_decision.text

    def decide(self, image_bytes: bytes) -> Decision:
        charset = allowed_charset()
        lengths = expected_lengths()
        min_char = _envf("AI_LEGAL_CAPTCHA_MIN_CHAR_CONF", self.MIN_CHAR_CONF)
        min_mean = _envf("AI_LEGAL_CAPTCHA_MIN_MEAN_CONF", self.MIN_MEAN_CONF)
        min_agree = _envf("AI_LEGAL_CAPTCHA_MIN_AGREEMENT", self.MIN_AGREEMENT)
        if np is None:
            return Decision(None, "ocr_unavailable")
        t0 = time.perf_counter()
        try:
            variants = self.variants_fn(image_bytes)
        except ImportError:
            return Decision(None, "ocr_unavailable")
        except Exception:
            return Decision(None, "no_read")
        t1 = time.perf_counter()
        reads: List[Read] = []
        for name, img in variants:
            try:
                text, confs = self.recognizer.recognize(img, charset)
            except ImportError:
                return Decision(None, "ocr_unavailable", n_variants=len(variants))
            except Exception:
                if getattr(self.recognizer, "unavailable", False):
                    return Decision(None, "ocr_unavailable", n_variants=len(variants))
                continue
            if text:
                reads.append(Read(text, list(confs), name))
        t2 = time.perf_counter()
        dec = Decision(None, "no_read", n_variants=len(variants), n_reads=len(reads),
                       ms_preprocess=(t1 - t0) * 1000, ms_ocr=(t2 - t1) * 1000)
        if not reads:
            return dec
        text, confs, agree, n_used = consensus(reads, lengths)
        if text is None:
            best = max(reads, key=lambda r: sum(r.confs) / max(1, len(r.confs)))
            dec.reason = "wrong_length"
            dec.length = len(best.text)
            dec.candidate_text = best.text
            return dec
        dec.candidate_text = text
        dec.length = len(text)
        dec.mean_conf = sum(confs) / len(confs)
        dec.min_conf = min(confs)
        dec.agreement = agree
        if self.relaxed:
            dec.text, dec.reason = text, "ok_relaxed"
            return dec
        if dec.min_conf < min_char or dec.mean_conf < min_mean:
            dec.reason = "low_confidence"
            return dec
        if n_used >= 2 and agree < min_agree:
            dec.reason = "weak_agreement"
            return dec
        if n_used < 2 and dec.mean_conf < self.HIGH_CONF_SINGLE:
            dec.reason = "weak_agreement"
            return dec
        dec.text, dec.reason = text, "ok"
        return dec


_DEFAULT: Optional[CaptchaOcrSolver] = None


def get_default_solver() -> CaptchaOcrSolver:
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = CaptchaOcrSolver()
    return _DEFAULT
