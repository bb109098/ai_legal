"""Regression: _span_from_pdfs must not call .values() on list(queries)."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "engines", "engine_b"))
from ec_final_output import _span_from_pdfs  # noqa: E402


def test_span_from_pdfs_with_dict_queries():
    plan = {"queries": {"UQ1": {"date_start": "01-Jan-1990", "date_end": "31-Dec-2000"}}}
    start, end = _span_from_pdfs([], plan)
    assert start == "01-Jan-1990"
    assert end == "31-Dec-2000"


def test_span_from_pdfs_with_list_queries():
    plan = {"queries": [{"date_start": "01-Jan-1995", "date_end": "31-Dec-1999"}]}
    start, end = _span_from_pdfs([], plan)
    assert start == "01-Jan-1995"
    assert end == "31-Dec-1999"
