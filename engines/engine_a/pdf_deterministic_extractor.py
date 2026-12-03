"""Thin re-export shim for the single shared PDFDeterministicExtractor.

Canonical implementation lives in ``engines/pdf_deterministic_extractor.py``.
Keeping identical shims across engine_a, engine_b, and engine_c preserves all
legacy import paths while making cross-engine drift structurally impossible.
"""
import os
import sys

_ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _ROOT_DIR not in sys.path:
    sys.path.insert(0, _ROOT_DIR)

from engines.pdf_deterministic_extractor import PDFDeterministicExtractor  # noqa: E402, F401

__all__ = ["PDFDeterministicExtractor"]

if __name__ == "__main__":
    from engines.pdf_deterministic_extractor import _cli_main
    _cli_main()
