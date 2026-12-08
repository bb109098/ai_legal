"""Engine D — post-run LLM reasoned report (experiment).

Read-only on completed Engine C runs. Never modifies Scrutiny_Report or
re-executes Engines A/B/C.
"""

from .build_llm_review_pack import build_llm_review_pack, PACK_DIR_NAME
from .render_llm_reasoned_report import render_llm_reasoned_report_html
from .validate_llm_reasoned_report import validate_llm_reasoned_report

__all__ = [
    "PACK_DIR_NAME",
    "build_llm_review_pack",
    "render_llm_reasoned_report_html",
    "validate_llm_reasoned_report",
]
