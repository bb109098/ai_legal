"""Accuracy smoke check of the captcha OCR on SYNTHETIC TNREGINET-style images (no portal, no real captchas).

    python scripts/captcha_synth_eval.py [N] [SEED]

Real accuracy can only be measured on real labelled samples (scripts/captcha_eval.py). Synthetic images are
usually easier or different; treat this number as a regression / sanity check only.
"""
import os
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("AI_LEGAL_CAPTCHA_STATS", "off")
sys.path.insert(0, os.path.join(ROOT, "engines", "engine_b"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import captcha_synth as cs  # noqa: E402
import ec_captcha_ocr as o  # noqa: E402


def main(n: int, seed: int) -> int:
    solver = o.CaptchaOcrSolver()
    gate_pass = gate_ok = relaxed_ok = pos_ok = 0
    t0 = time.time()
    for label, img in cs.make_set(n, seed=seed):
        solver.relaxed = False
        got = solver(img)
        if solver.last_decision is not None and solver.last_decision.reason == "ocr_unavailable":
            print("OCR engine unavailable")
            return 2
        if got:
            gate_pass += 1
            gate_ok += int(got == label)
        solver.relaxed = True
        best = solver(img)
        relaxed_ok += int(best == label)
        if best:
            pos_ok += sum(1 for a, b in zip(best, label) if a == b)
    print(f"engine raw CTC path: {getattr(solver.recognizer, '_raw_ok', None)}")
    print(f"synthetic images: {n}  avg {1000 * (time.time() - t0) / n / 2:.0f} ms per solve")
    print(f"gate pass (would be submitted): {gate_pass}/{n}; of those exactly right: {gate_ok}")
    print(f"gates off: exact {relaxed_ok}/{n} ({100.0 * relaxed_ok / n:.0f}%), per-char {100.0 * pos_ok / (5 * n):.0f}%")
    return 0


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]) if len(sys.argv) > 1 else 40, int(sys.argv[2]) if len(sys.argv) > 2 else 21))
