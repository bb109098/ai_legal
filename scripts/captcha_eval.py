"""Offline accuracy check for the captcha OCR on a LOCAL labelled folder. No portal calls.

Samples are files named ``<LABEL>_<anything>.png|jpg|gif`` (LABEL = the portal-accepted code),
e.g. the ones collected with AI_LEGAL_CAPTCHA_COLLECT=1 into data/captcha_samples/ (gitignored).
The report prints counts and rates only, never labels or predictions. Do not commit samples.

    python scripts/captcha_eval.py data/captcha_samples
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "engines", "engine_b"))

from ec_captcha_ocr import CaptchaOcrSolver, allowed_charset, expected_lengths  # noqa: E402


def main(folder: str) -> int:
    files = [f for f in sorted(os.listdir(folder)) if f.lower().endswith((".png", ".jpg", ".jpeg", ".gif"))]
    if not files:
        print("no samples found")
        return 1
    solver = CaptchaOcrSolver()
    n = gated_in = gated_ok = relaxed_ok = 0
    per_char_ok = per_char_n = 0
    for f in files:
        label = f.split("_", 1)[0].upper()
        data = open(os.path.join(folder, f), "rb").read()
        n += 1
        solver.relaxed = False
        got = solver(data)
        d = solver.last_decision
        if d is not None and d.reason == "ocr_unavailable":
            print("OCR engine unavailable (install rapidocr-onnxruntime, opencv-python, numpy)")
            return 2
        if got is not None:
            gated_in += 1
            gated_ok += int(got == label)
        solver.relaxed = True
        best = solver(data)
        relaxed_ok += int(best == label)
        if best:
            per_char_n += len(label)
            per_char_ok += sum(1 for a, b in zip(best, label) if a == b)
    print(f"samples: {n}  charset size: {len(allowed_charset())}  lengths: {expected_lengths()}")
    print(f"gate passes (would be submitted): {gated_in}/{n}  ({100.0 * gated_in / n:.0f}%)")
    print(f"  of those exactly right: {gated_ok}/{gated_in}" + (f"  ({100.0 * gated_ok / gated_in:.0f}%)" if gated_in else ""))
    print(f"all reads, gates off: exactly right {relaxed_ok}/{n}  ({100.0 * relaxed_ok / n:.0f}%)")
    if per_char_n:
        print(f"per-character accuracy (gates off): {100.0 * per_char_ok / per_char_n:.0f}%")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "data", "captcha_samples")))
