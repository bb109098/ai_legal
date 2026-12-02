"""Synthetic captchas that mimic the TNREGINET look, for offline tests and accuracy smoke checks.

Style (from the owner's description): yellow/grey background with a regular thin grey grid, thick dark
characters in mixed colours (navy, green, maroon), slightly warped, one dark thick diagonal strike line
over the right-hand characters. Exactly 5 characters from A-Z0-9 with at least one letter and one digit.
SYNTHETIC ONLY: these are not portal captchas and say nothing about real-world accuracy.
"""
import io
import random
from typing import Optional, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ALNUM = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
COLORS = [(20, 30, 110), (20, 110, 40), (115, 25, 35)]          # navy, green, maroon
BACKGROUNDS = [(238, 224, 140), (232, 222, 150), (215, 215, 205)]  # yellow-ish, grey-ish


def random_label(rng: random.Random, length: int = 5) -> str:
    while True:
        s = "".join(rng.choice(ALNUM) for _ in range(length))
        if any(c.isalpha() for c in s) and any(c.isdigit() for c in s):
            return s


def _font(size: int):
    for name in ("arialbd.ttf", "Arial Bold.ttf", "DejaVuSans-Bold.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def render(label: str, rng: random.Random, size: Tuple[int, int] = (150, 50), strike: bool = True,
           grid: bool = True, warp: float = 8.0) -> bytes:
    W, H = size
    bg = rng.choice(BACKGROUNDS)
    img = Image.new("RGB", size, bg)
    d = ImageDraw.Draw(img)
    if grid:
        gc = tuple(int(c * 0.82) for c in bg)
        for x in range(0, W, 10):
            d.line([(x, 0), (x, H)], fill=gc, width=1)
        for y in range(0, H, 10):
            d.line([(0, y), (W, y)], fill=gc, width=1)
    font = _font(34)
    step = (W - 16) / len(label)
    for i, ch in enumerate(label):
        layer = Image.new("RGBA", (44, 52), (0, 0, 0, 0))
        ImageDraw.Draw(layer).text((6, 4), ch, fill=rng.choice(COLORS) + (255,), font=font, stroke_width=1,
                                   stroke_fill=None)
        layer = layer.rotate(rng.uniform(-warp, warp), resample=Image.BICUBIC, expand=False)
        img.paste(layer, (int(8 + i * step + rng.randint(-2, 2)), rng.randint(-2, 3)), layer)
    if strike:
        d = ImageDraw.Draw(img)
        x0 = int(W * 0.58)
        d.line([(x0, rng.randint(2, 10)), (W - 2, H - rng.randint(2, 10))], fill=(28, 28, 32), width=4)
    arr = np.array(img).astype(np.int16)
    arr += np.random.RandomState(rng.randint(0, 10**6)).randint(-6, 7, arr.shape)
    buf = io.BytesIO()
    Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)).save(buf, format="PNG")
    return buf.getvalue()


def make_set(n: int, seed: int = 11, **kw):
    rng = random.Random(seed)
    out = []
    for _ in range(n):
        label = random_label(rng)
        out.append((label, render(label, rng, **kw)))
    return out
