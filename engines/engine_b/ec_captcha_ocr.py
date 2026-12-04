"""Accuracy-first, fully deterministic OCR for the TNREGINET ``SimpleCaptcha`` image.

Confirmed format (owner screenshots t105u/t106u; clarified t107u/t108u): EXACTLY 5 characters, each
UPPERCASE A-Z or digit 0-9 (all 36 can appear, including O/0, I/1, S/5, B/8). All letters, all digits or
any mix is valid, so there is NO letter/digit composition rule by default. Characters may repeat. Look: yellow/grey
background with a regular thin grey grid; thick dark characters in mixed colours (navy, green,
maroon), slightly warped; one dark thick diagonal strike line over the right-hand characters.

No LLM, no network. Pipeline:

 1. PREPROCESS: several variants of the same image that remove the grid and the strike line in
    different ways (colour distance from the background, darkness/"ink" channel, thin-line
    opening, long horizontal/vertical line removal, rotated long-line (strike) removal, inpaint).
 2. RECOGNISE every variant with RapidOCR (recognition only). The raw CTC probabilities are
    cut into character segments; each segment keeps a probability vector over A-Z0-9
    (lowercase mass is merged into its uppercase twin; digits are NEVER folded into
    letters). The segments are fitted to exactly 5 positions.
 3. CONSENSUS: the per-position probability matrices of all variants are averaged.
 4. DECODE: the best character at each of the 5 positions of the averaged matrix. O/0, I/1, S/5, B/8
    are resolved by probability at each position, never by folding. An optional composition rule
    (AI_LEGAL_CAPTCHA_REQUIRE_MIXED=1, off by default) is enforced with an exact dynamic programme.
 5. GATES: wrong length, low per-character confidence, low mean confidence or weak agreement
    between variants -> the read is REJECTED (``decision.text is None``) and the caller loads a
    fresh image instead of spending a portal check on a likely-wrong guess.

Honest limit: thresholds are starting values until real labelled samples exist
(AI_LEGAL_CAPTCHA_COLLECT=1, scripts/captcha_eval.py).
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

try:  # pragma: no cover - import guard
    import numpy as np
except Exception:  # pragma: no cover
    np = None  # type: ignore

UPPER = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
DIGITS = "0123456789"
ALNUM = UPPER + DIGITS
DEFAULT_LENGTH = 5

# Pairs of glyphs that are routinely confused. Used ONLY to avoid cutting one blurry glyph into two
# CTC segments; they are never used to change the answer.
_SEGMENT_GROUPS = ["O0", "I1", "S5", "B8", "Z2", "G6"]


def _envf(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return default


# ------------------------------------------------------------------ configuration
def allowed_charset() -> str:
    """A-Z0-9 by default (confirmed format). AI_LEGAL_CAPTCHA_CHARSET: alpha | alnum | explicit chars."""
    raw = (os.environ.get("AI_LEGAL_CAPTCHA_CHARSET") or "").strip()
    low = raw.lower()
    if low in ("alpha", "a-z", "letters"):
        return UPPER
    if low in ("alnum", "a-z0-9", "alphanumeric", ""):
        return ALNUM
    chars = "".join(sorted({c for c in raw.upper() if c.isalnum() and c.isascii()}))
    return chars or ALNUM


def expected_lengths() -> Tuple[int, ...]:
    """Exactly 5 by default. AI_LEGAL_CAPTCHA_LENGTH='5' | '5,6' | '4-6' overrides."""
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
    return (DEFAULT_LENGTH,)


def require_mixed() -> bool:
    """OFF by default: a captcha may be all letters, all digits or any mix (t108u). Setting
    AI_LEGAL_CAPTCHA_REQUIRE_MIXED=1 enforces at least one letter and one digit (not portal-confirmed)."""
    return (os.environ.get("AI_LEGAL_CAPTCHA_REQUIRE_MIXED", "0").strip().lower() in ("1", "true", "yes", "on"))


def composition_ok(text: str) -> bool:
    return any(c.isalpha() for c in text) and any(c.isdigit() for c in text)


# ------------------------------------------------------------------ text helpers
def normalize_text(raw: str, charset: str) -> str:
    """Lowercase -> uppercase, drop anything outside the charset. Digits are NOT folded to letters."""
    return "".join(c for c in (raw or "").upper() if c in charset)


@dataclass
class Read:
    """One recogniser result for one preprocessing variant.

    ``dist`` is an optional [n_chars, K] matrix (K = len(charset)): per position the probability
    of each charset glyph (rows sum to the emission probability, <= 1)."""
    text: str
    confs: List[float]
    variant: str = ""
    dist: Optional[Any] = None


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


# ------------------------------------------------------------------ CTC -> segments -> positions
@dataclass
class Segment:
    vec: Any            # [K] class probability mass, summed over the segment's frames, rescaled to peak mass
    peak: float         # highest total class mass in one frame (how sure a character exists here)
    frames: int


def _group_id(ch: str) -> str:
    for g in _SEGMENT_GROUPS:
        if ch in g:
            return g
    return ch


def ctc_segments(probs: "np.ndarray", character: Sequence[str], charset: str, blank_index: int = 0) -> List[Segment]:
    """Cut raw CTC probabilities [T, C] into character segments over ``charset``.

    Lowercase mass is merged into the uppercase class; digits stay digits. Mass of glyphs outside
    the charset counts as "no character", never as a spurious letter."""
    K = len(charset)
    col_class: Dict[int, int] = {}
    for idx, glyph in enumerate(character):
        if idx == blank_index or not glyph or len(glyph) != 1:
            continue
        g = glyph.upper()
        if g in charset:
            col_class[idx] = charset.index(g)
    T = probs.shape[0]
    M = np.zeros((T, K), dtype=np.float64)
    for idx, ci in col_class.items():
        if idx < probs.shape[1]:
            M[:, ci] += probs[:, idx]
    total = M.sum(axis=1)
    none = np.maximum(probs.sum(axis=1) - total, 0.0)
    best = M.argmax(axis=1)
    emitting = M.max(axis=1) > none
    segs: List[Segment] = []
    run: List[int] = []

    def flush():
        if not run:
            return
        vec = M[run].sum(axis=0)
        peak = float(total[run].max())
        s = vec.sum()
        segs.append(Segment(vec=(vec / s * min(1.0, peak)) if s > 0 else vec, peak=peak, frames=len(run)))
        run.clear()

    prev_group = None
    for t in range(T):
        if not emitting[t]:
            flush()
            prev_group = None
            continue
        grp = _group_id(charset[int(best[t])])
        if run and prev_group is not None and grp != prev_group:
            flush()                      # two different glyphs back to back, no blank between
        run.append(t)
        prev_group = grp
    flush()
    return segs


def fit_segments(segs: List[Segment], length: int) -> Optional["np.ndarray"]:
    """Fit segments to exactly ``length`` positions -> [length, K] matrix, or None when ambiguous.

    Too many: drop the weakest (only if they are weak noise). Too few by one: a segment about twice
    as wide as the others is a doubled character (CTC collapses repeats without a blank)."""
    segs = list(segs)
    if not segs:
        return None
    while len(segs) > length:
        weakest = min(range(len(segs)), key=lambda i: segs[i].peak)
        if segs[weakest].peak > 0.5:
            return None
        del segs[weakest]
    if len(segs) < length:
        missing = length - len(segs)
        if missing > 1 or len(segs) < 2:
            return None
        widths = sorted(s.frames for s in segs)
        median = widths[len(widths) // 2]
        widest = max(range(len(segs)), key=lambda i: segs[i].frames)
        if segs[widest].frames < 1.6 * max(1, median):
            return None
        segs.insert(widest, segs[widest])
    return np.vstack([s.vec for s in segs])


def constrained_best(dist: "np.ndarray", charset: str, need_mixed: bool) -> Tuple[str, List[float]]:
    """Best sequence for a per-position matrix [L, K]; with ``need_mixed`` under the rule 'at least one letter and
    one digit' (dynamic programme over positions x {letter seen, digit seen}). Returns (text, confs)."""
    L, K = dist.shape
    logp = np.log(np.maximum(dist, 1e-9))
    is_letter = np.array([c.isalpha() for c in charset])
    is_digit = np.array([c.isdigit() for c in charset])
    constrain = need_mixed and is_letter.any() and is_digit.any()
    if not constrain:
        idx = dist.argmax(axis=1)
        return "".join(charset[i] for i in idx), [float(dist[p, i]) for p, i in enumerate(idx)]
    NEG = -1e18
    best = np.full((L + 1, 4), NEG)
    back: Dict[Tuple[int, int], Tuple[int, int]] = {}
    best[0, 0] = 0.0
    for p in range(L):
        for f in range(4):
            if best[p, f] <= NEG / 2:
                continue
            for k in range(K):
                nf = f | (1 if is_letter[k] else 0) | (2 if is_digit[k] else 0)
                sc = best[p, f] + logp[p, k]
                if sc > best[p + 1, nf]:
                    best[p + 1, nf] = sc
                    back[(p + 1, nf)] = (f, k)
    f = 3
    out = []
    for p in range(L, 0, -1):
        pf, k = back[(p, f)]
        out.append(k)
        f = pf
    out.reverse()
    return "".join(charset[k] for k in out), [float(dist[p, k]) for p, k in enumerate(out)]


def _read_matrix(r: Read, charset: str) -> "np.ndarray":
    if r.dist is not None:
        return np.asarray(r.dist, dtype=np.float64)
    K = len(charset)
    M = np.zeros((len(r.text), K))
    for p, (ch, c) in enumerate(zip(r.text, r.confs)):
        if ch in charset:
            M[p, :] = max(0.0, 1.0 - c) / max(1, K - 1)
            M[p, charset.index(ch)] = c
    return M


def consensus(reads: Sequence[Read], lengths: Sequence[int], charset: str = ALNUM,
              need_mixed: bool = False) -> Tuple[Optional[str], List[float], float, int]:
    """Average the per-position matrices of all reads with an allowed length, then decode under the
    format rule. Returns (text, per-char confidence, weakest per-position agreement, n_reads_used).
    ``agreement`` at a position = weighted share of reads whose own best glyph equals the final one."""
    usable = [r for r in reads if r.text and len(r.text) in lengths and all(c in charset for c in r.text)]
    if not usable:
        return None, [], 0.0, 0
    weight_by_len: Dict[int, float] = {}
    for r in usable:
        w = sum(r.confs) / max(1, len(r.confs))
        weight_by_len[len(r.text)] = weight_by_len.get(len(r.text), 0.0) + w
    best_len = max(sorted(weight_by_len), key=lambda L: weight_by_len[L])
    pool = [r for r in usable if len(r.text) == best_len]
    mats = [_read_matrix(r, charset) for r in pool]
    weights = [max(1e-3, sum(r.confs) / max(1, len(r.confs))) for r in pool]
    avg = sum(w * m for w, m in zip(weights, mats)) / sum(weights)
    text, confs = constrained_best(avg, charset, need_mixed)
    wsum = sum(weights)
    weakest = 1.0
    for p, ch in enumerate(text):
        agree = sum(w for w, m in zip(weights, mats) if charset[int(m[p].argmax())] == ch) / wsum
        weakest = min(weakest, agree)
    return text, confs, weakest, len(pool)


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


def _ink_channel(img):
    """'Ink' score 0..255 (high = character). Yellow backgrounds are dark in blue, so the lowest-median
    channel is ignored and ink = 255 - min(the two bright channels): navy, green and maroon glyphs
    are all dark there, while a light-grey grid stays bright."""
    med = [float(np.median(img[:, :, c])) for c in range(3)]
    keep = sorted(range(3), key=lambda c: med[c])[1:]
    return 255 - np.minimum(img[:, :, keep[0]], img[:, :, keep[1]])


def _lab_distance(img):
    """Colour distance from the dominant background colour (median Lab), scaled to 0..255."""
    import cv2
    lab = cv2.cvtColor(img.astype(np.float32) / 255.0, cv2.COLOR_BGR2Lab)
    bg = np.median(lab.reshape(-1, 3), axis=0)
    d = np.sqrt(((lab - bg) ** 2).sum(axis=2))
    return np.clip(d * 2.5, 0, 255).astype(np.uint8)


def _otsu(gray):
    import cv2
    _, b = cv2.threshold(cv2.GaussianBlur(gray, (3, 3), 0), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return b


def _remove_thin_lines(white, scale: int, strength: int, k: Optional[int] = None):
    """Opening removes strokes thinner than the kernel (grid, noise lines); one geodesic dilation
    step restores the rounded corners of real glyph strokes."""
    import cv2
    if k is None:
        k = _odd(int(round(scale * (0.6 + 0.3 * strength))) + 1)
    se = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    opened = cv2.morphologyEx(white, cv2.MORPH_OPEN, se)
    grown = cv2.dilate(opened, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)))
    return cv2.bitwise_and(grown, white)


def _remove_grid_lines(white, scale: int):
    """Remove long horizontal / vertical lines (a regular grid). A line pixel is kept when a
    thick stroke runs through it perpendicular to the line, so glyph stems crossing a grid line survive."""
    import cv2
    H, W = white.shape
    lh = cv2.morphologyEx(white, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(15, W // 4), 1)))
    lv = cv2.morphologyEx(white, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(15, int(H * 0.85)))))
    t = max(5, 3 * scale)
    vert_thick = cv2.dilate(cv2.morphologyEx(white, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, t))),
                            np.ones((3, 3), np.uint8))
    horz_thick = cv2.dilate(cv2.morphologyEx(white, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (t, 1))),
                            np.ones((3, 3), np.uint8))
    kill = cv2.bitwise_or(cv2.bitwise_and(lh, cv2.bitwise_not(vert_thick)),
                          cv2.bitwise_and(lv, cv2.bitwise_not(horz_thick)))
    kill = cv2.dilate(kill, np.ones((3, 3), np.uint8))
    return cv2.bitwise_and(white, cv2.bitwise_not(kill))


def strike_line_mask(white, min_len_ratio: float = 1.1):
    """Mask (255) of one long, thin, DIAGONAL dark strike line, plus ``found``.

    A rotated 1-px line-kernel opening keeps only straight runs at least ``0.66 * min_len_ratio * H``
    long. The angle with the most surviving pixels is taken (with its +-5 degree neighbours); the largest
    connected piece must be elongated (>= 5:1) and at least ``min_len_ratio * H * 0.9`` long. Real glyph
    strokes are shorter than that, so they are not touched."""
    import cv2
    H, W = white.shape
    L = max(15, int(H * min_len_ratio * 0.6))
    per_angle = {}
    for ang in list(range(15, 66, 5)) + list(range(-65, -14, 5)):
        size = L + 2
        kern = np.zeros((size, size), np.uint8)
        c = size // 2
        dx, dy = int(round(np.cos(np.radians(ang)) * (L // 2))), int(round(np.sin(np.radians(ang)) * (L // 2)))
        cv2.line(kern, (c - dx, c - dy), (c + dx, c + dy), 1, 1)
        per_angle[ang] = cv2.morphologyEx(white, cv2.MORPH_OPEN, kern)
    best = max(per_angle, key=lambda a: int((per_angle[a] > 0).sum()))
    if int((per_angle[best] > 0).sum()) == 0:
        return np.zeros_like(white), False
    acc = per_angle[best].copy()
    for a in (best - 5, best + 5):
        if a in per_angle:
            acc = cv2.bitwise_or(acc, per_angle[a])
    acc = cv2.morphologyEx(acc, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    n, labels, stats, _ = cv2.connectedComponentsWithStats(acc, connectivity=8)
    if n < 2:
        return np.zeros_like(white), False
    i = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    ys, xs = np.where(labels == i)
    rect = cv2.minAreaRect(np.column_stack([xs, ys]).astype(np.float32))
    long_side, short_side = max(rect[1]), max(1.0, min(rect[1]))
    if long_side < min_len_ratio * H * 0.9 or long_side / short_side < 5.0:
        return np.zeros_like(white), False
    mask = np.zeros_like(white)
    mask[labels == i] = 255
    mask = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
    return mask, True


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


def _clean_mask(score, scale: int, remove_grid: bool = True, remove_strike: bool = True):
    """score (high = ink) -> cleaned text-white mask: Otsu, grid lines, thin lines, strike, specks, closing."""
    import cv2
    w = _text_white(_otsu(score))
    if remove_grid:
        w = _remove_grid_lines(w, scale)
    w = _remove_thin_lines(w, scale, 2, k=_odd(2 * scale + 1))          # 1-2 px original lines
    if remove_strike:
        m, found = strike_line_mask(w)
        if found:
            w = cv2.bitwise_and(w, cv2.bitwise_not(m))
    w = _remove_specks(w)
    return cv2.morphologyEx(w, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)))


def _inpaint_strike(score, scale: int, want_mask: bool = False):
    """Detect the strike line, inpaint it away on the score image itself (so the glyph strokes it
    covered are continued from their surroundings), then threshold and clean. No strike found -> plain clean.
    With ``want_mask`` returns (character mask, strike mask or None)."""
    import cv2
    base = _text_white(_otsu(score))
    base = _remove_thin_lines(_remove_grid_lines(base, scale), scale, 2, k=_odd(2 * scale + 1))
    m, found = strike_line_mask(base)
    if not found:
        out = _remove_specks(base)
        return (out, None) if want_mask else out
    inp = cv2.inpaint(score, m, 3, cv2.INPAINT_TELEA)
    w = _text_white(_otsu(inp))
    w = _remove_thin_lines(_remove_grid_lines(w, scale), scale, 2, k=_odd(2 * scale + 1))
    out = _remove_specks(w)
    return (out, m) if want_mask else out


def _on_white(src, mask, grow: int = 3):
    """Keep ``src`` only where (a slightly grown) character mask is set; everything else pure white."""
    import cv2
    keep = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (grow, grow)))
    out = np.full_like(src, 255)
    out[keep > 0] = src[keep > 0]
    return out


def debug_dir() -> str:
    """Local, gitignored folder for cleaned debug images. AI_LEGAL_CAPTCHA_DEBUG=1 (or a folder path)."""
    raw = (os.environ.get("AI_LEGAL_CAPTCHA_DEBUG") or "").strip()
    if not raw or raw.lower() in ("0", "false", "no", "off"):
        return ""
    if raw.lower() in ("1", "true", "yes", "on"):
        return os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "data", "captcha_debug")
    return raw


def _save_debug(variants, primary) -> None:
    """Write the grid-free image and a montage of every variant for the user to eyeball. Local only."""
    d = debug_dir()
    if not d:
        return
    try:
        import cv2
        os.makedirs(d, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S") + f"_{int(time.time() * 1000) % 1000:03d}"
        cv2.imwrite(os.path.join(d, f"grid_free_{stamp}.png"), primary)
        rows = []
        for name, v in variants:
            r = cv2.resize(v, (400, max(1, int(v.shape[0] * 400 / v.shape[1]))))
            cv2.putText(r, name, (2, 12), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 0, 255), 1)
            rows.append(r)
        cv2.imwrite(os.path.join(d, f"variants_{stamp}.png"), np.vstack(rows))
    except Exception:
        return


def preprocess_variants(image_bytes: bytes) -> List[Tuple[str, "np.ndarray"]]:
    """Variants of one captcha image. STEP 1 is always grid removal: the regular grey grid is taken out
    first (colour distance from the background, 'ink' channel, long horizontal/vertical line removal,
    1-2 px line opening, speck removal), leaving only the characters (and the strike line). Every
    variant below is derived from that grid-free result; the raw image is never sent to the OCR."""
    import cv2
    img = _decode_image(image_bytes)
    s3 = cv2.resize(img, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
    s4 = cv2.resize(img, None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC)

    # ---- step 1: grid removal -> character-only masks (ink channel and Lab-distance, two independent views)
    ink3 = cv2.medianBlur(_ink_channel(s3), 3)
    lab3 = cv2.medianBlur(_lab_distance(s3), 3)
    ink4 = cv2.medianBlur(_ink_channel(s4), 3)
    m_ink = _clean_mask(ink3, 3, remove_strike=False)
    m_lab = _clean_mask(lab3, 3, remove_strike=False)

    gray3 = cv2.cvtColor(s3, cv2.COLOR_BGR2GRAY)
    flat3 = _flatten_background(cv2.medianBlur(gray3, 3))
    pad = lambda a, v: cv2.copyMakeBorder(a, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=v)

    # ---- step 2: variants of the grid-free image. The strike line is kept in some and inpainted in
    # others; hard-erasing it was measured to be the worst option (it deletes the glyph under it), so it is not used.
    variants: List[Tuple[str, Any]] = []
    color_clean = pad(_on_white(s3, m_ink), (255, 255, 255))               # coloured characters on pure white
    variants.append(("gridfree_color_x3", color_clean))
    variants.append(("gridfree_gray_x3", cv2.cvtColor(pad(_on_white(flat3, m_ink), 255), cv2.COLOR_GRAY2BGR)))
    variants.append(("gridfree_ink_x3", _finish(m_ink)))
    variants.append(("gridfree_lab_x3", _finish(m_lab)))
    m_ii, strike = _inpaint_strike(ink3, 3, want_mask=True)
    variants.append(("gridfree_ink_inpaint_x3", _finish(m_ii)))
    variants.append(("gridfree_lab_inpaint_x3", _finish(_inpaint_strike(lab3, 3))))
    if strike is not None:
        inp_color = cv2.inpaint(s3, strike, 3, cv2.INPAINT_TELEA)
        variants.append(("gridfree_color_inpaint_x3", pad(_on_white(inp_color, m_ii), (255, 255, 255))))
    else:
        variants.append(("gridfree_color_inpaint_x3", color_clean))
    variants.append(("gridfree_ink_inpaint_x4", _finish(_inpaint_strike(ink4, 4))))
    variants.append(("gridfree_lab_inpaint_x4", _finish(_inpaint_strike(cv2.medianBlur(_lab_distance(s4), 3), 4))))
    _save_debug(variants, color_clean)
    return variants


# ------------------------------------------------------------------ recogniser (RapidOCR)
@dataclass
class RecResult:
    text: str
    confs: List[float]
    dist: Optional[Any] = None


class RapidOcrRecognizer:
    """Recognition-only RapidOCR wrapper. Uses the raw CTC probabilities (segment + per-position
    distributions) when the installed RapidOCR exposes them, else the public API with a post-filter."""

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

    def _probs(self, img) -> Optional[Tuple["np.ndarray", List[str]]]:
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
        arr = np.asarray(sess(norm)[0])[0]
        # Some builds emit logits, others softmax. Normalise only if rows do not already sum to ~1.
        if arr.min() < 0 or abs(float(arr[0].sum()) - 1.0) > 1e-2:
            e = np.exp(arr - arr.max(axis=1, keepdims=True))
            arr = e / e.sum(axis=1, keepdims=True)
        return arr, list(chars)

    def recognize(self, img, charset: str, fit_length: Optional[int] = None) -> RecResult:
        if self._raw_ok is not False:
            try:
                got = self._probs(img)
                if got is not None:
                    self._raw_ok = True
                    arr, chars = got
                    segs = ctc_segments(arr, chars, charset)
                    mat = fit_segments(segs, fit_length) if fit_length else (np.vstack([s.vec for s in segs]) if segs else None)
                    if mat is None:
                        # not fit-able to the expected length: keep the greedy text so the length gate can see it
                        text = "".join(charset[int(s.vec.argmax())] for s in segs)
                        return RecResult(text, [float(s.vec.max()) for s in segs], None)
                    idx = mat.argmax(axis=1)
                    return RecResult("".join(charset[i] for i in idx), [float(mat[p, i]) for p, i in enumerate(idx)], mat)
                self._raw_ok = False
            except ImportError:
                raise
            except Exception:
                self._raw_ok = False
        ocr = self._load()
        res = ocr(img, use_det=False, use_cls=False, use_rec=True)
        res = res[0] if isinstance(res, tuple) else res
        if not res:
            return RecResult("", [])
        first = res[0]
        raw_text = str(first[0]) if isinstance(first, (list, tuple)) else str(first)
        score = float(first[1]) if isinstance(first, (list, tuple)) and len(first) > 1 else 0.5
        text = normalize_text(raw_text, charset)
        return RecResult(text, [score] * len(text))


def _unpack(res) -> Tuple[str, List[float], Optional[Any]]:
    if isinstance(res, RecResult):
        return res.text, list(res.confs), res.dist
    text, confs = res[0], res[1]
    return text, list(confs), (res[2] if len(res) > 2 else None)


# ------------------------------------------------------------------ the solver
class CaptchaOcrSolver:
    """Callable ``solver(image_bytes) -> Optional[str]``. ``last_decision`` explains each call.

    ``relaxed`` is switched on by the caller after too many unsubmitted rejects: the confidence
    and agreement gates are skipped (length, charset and the optional composition rule stay enforced)."""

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
        mixed = require_mixed()
        fit = lengths[0] if len(lengths) == 1 else None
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
                text, confs, dist = _unpack(self.recognizer.recognize(img, charset, fit))
            except ImportError:
                return Decision(None, "ocr_unavailable", n_variants=len(variants))
            except Exception:
                if getattr(self.recognizer, "unavailable", False):
                    return Decision(None, "ocr_unavailable", n_variants=len(variants))
                continue
            if text:
                reads.append(Read(text, confs, name, dist))
        t2 = time.perf_counter()
        dec = Decision(None, "no_read", n_variants=len(variants), n_reads=len(reads),
                       ms_preprocess=(t1 - t0) * 1000, ms_ocr=(t2 - t1) * 1000)
        if not reads:
            return dec
        text, confs, agree, n_used = consensus(reads, lengths, charset, mixed)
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
        if mixed and any(c.isalpha() for c in charset) and any(c.isdigit() for c in charset) and not composition_ok(text):
            dec.reason = "low_confidence"        # cannot happen after constrained decode; defensive
            return dec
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
