"""Engine D — post-run LLM opinion packs (debug + advocate customer letter).

Read-only on completed Engine C runs. Never modifies Scrutiny_Report or
re-executes Engines A/B/C unless an approved FETCH_MISSING_DEED is executed
by operator tooling.
"""

from .build_llm_review_pack import build_llm_review_pack, PACK_DIR_NAME
from .build_advocate_opinion_pack import build_advocate_opinion_pack, ADVOCATE_PACK_DIR_NAME
from .render_llm_reasoned_report import render_llm_reasoned_report_html
from .render_advocate_opinion import render_advocate_opinion_html
from .validate_llm_reasoned_report import validate_llm_reasoned_report
from .validate_advocate_opinion import validate_advocate_opinion

__all__ = [
    "PACK_DIR_NAME",
    "ADVOCATE_PACK_DIR_NAME",
    "build_llm_review_pack",
    "build_advocate_opinion_pack",
    "render_llm_reasoned_report_html",
    "render_advocate_opinion_html",
    "validate_llm_reasoned_report",
    "validate_advocate_opinion",
]
