"""Run-folder layout: FINAL_OUTPUT on top, traces under _debug/."""

from __future__ import annotations

import os
from typing import Optional

DEBUG_DIRNAME = "_debug"
FINAL_OUTPUT_DIRNAME = "FINAL_OUTPUT"
DOWNLOADS_DIRNAME = "downloaded_ec_pdfs"
REJECTED_PRINTS_DIRNAME = "rejected_prints"
TRACE_DIRNAME = "ec_engine_full_trace"
USER_LOG_NAME = "user.log"
DEBUG_LOG_NAME = "debug.log"
LEGACY_DEED_PDF_NAME = "official_encumbrance_certificate.pdf"


def debug_dir(run_dir: str) -> str:
    return os.path.join(run_dir, DEBUG_DIRNAME)


def final_output_dir(run_dir: str) -> str:
    return os.path.join(run_dir, FINAL_OUTPUT_DIRNAME)


def downloads_dir(run_dir: str) -> str:
    return os.path.join(debug_dir(run_dir), DOWNLOADS_DIRNAME)


def rejected_prints_dir(run_dir: str) -> str:
    return os.path.join(debug_dir(run_dir), REJECTED_PRINTS_DIRNAME)


def trace_dir(run_dir: str) -> str:
    return os.path.join(debug_dir(run_dir), TRACE_DIRNAME)


def user_log_path(run_dir: str) -> str:
    return os.path.join(run_dir, USER_LOG_NAME)


def debug_log_path(run_dir: str) -> str:
    return os.path.join(debug_dir(run_dir), DEBUG_LOG_NAME)


def ensure_run_layout(run_dir: str) -> dict:
    paths = {
        "run": run_dir,
        "debug": debug_dir(run_dir),
        "downloads": downloads_dir(run_dir),
        "rejected_prints": rejected_prints_dir(run_dir),
        "trace": trace_dir(run_dir),
        "final_output": final_output_dir(run_dir),
    }
    for key in ("debug", "downloads", "rejected_prints", "trace"):
        os.makedirs(paths[key], exist_ok=True)
    return paths


def existing_downloads_dir(run_dir: str) -> str:
    """Prefer the new _debug location; fall back to a legacy run's trace folder."""
    new = downloads_dir(run_dir)
    if os.path.isdir(new):
        return new
    legacy = os.path.join(run_dir, TRACE_DIRNAME, DOWNLOADS_DIRNAME)
    if os.path.isdir(legacy):
        return legacy
    return new


def deed_pdf_filename(doc_no: str, year: str) -> str:
    return f"Deed_{doc_no}_{year}.pdf"


def find_deed_pdf(folder: str, doc_no: str = "", year: str = "") -> Optional[str]:
    """Locate a deed PDF. Accepts the new Deed_N_Y.pdf name and the legacy alias."""
    if not folder or not os.path.isdir(folder):
        return None
    names = []
    if doc_no and year:
        names.append(deed_pdf_filename(doc_no, year))
    names.extend(["deed.pdf", LEGACY_DEED_PDF_NAME])
    for name in names:
        path = os.path.join(folder, name)
        if os.path.isfile(path) and os.path.getsize(path) > 100:
            return path
    # Any clearly named Target_/Parent_/Deed_ file
    try:
        for fn in os.listdir(folder):
            low = fn.lower()
            if low.endswith(".pdf") and (low.startswith("deed_") or low.startswith("target_deed") or low.startswith("parent_deed")):
                path = os.path.join(folder, fn)
                if os.path.getsize(path) > 100:
                    return path
    except OSError:
        return None
    return None
