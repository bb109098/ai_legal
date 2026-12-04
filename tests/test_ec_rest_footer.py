"""WP-3: PDF / text footer entry-count parser. Fails loud when the count is unclear.

No network. Fixtures only. The official 22-page dry-run PDF is not committed
(personal title records); an optional test runs only if it is present locally.
"""
from __future__ import annotations

import os

import pytest

from ec_rest_footer import FooterCountError, parse_entry_count_from_pdf, parse_entry_count_from_text

HERE = os.path.dirname(os.path.abspath(__file__))
FX = os.path.join(HERE, "fixtures", "ec_rest")
OFFICIAL_PDF = os.path.join(
    HERE,
    "..",
    "captures",
    "raw",
    "rest_dryrun_20261202",
    "surveyWise_173_2_and_173_2H.pdf",
)


def test_text_excerpt_from_dry_run_footer_is_42():
    text = open(os.path.join(FX, "footer_excerpt_count_42.txt"), encoding="utf-8").read()
    assert parse_entry_count_from_text(text) == 42


def test_synthetic_pdf_footer_is_42():
    assert parse_entry_count_from_pdf(os.path.join(FX, "footer_count_42.pdf")) == 42


def test_missing_footer_fails_loud_on_text_and_pdf():
    text = open(os.path.join(FX, "footer_missing.txt"), encoding="utf-8").read()
    with pytest.raises(FooterCountError, match="no .*footer count"):
        parse_entry_count_from_text(text)
    with pytest.raises(FooterCountError):
        parse_entry_count_from_pdf(os.path.join(FX, "footer_count_missing.pdf"))


def test_ambiguous_footer_fails_loud_on_text_and_pdf():
    text = open(os.path.join(FX, "footer_ambiguous.txt"), encoding="utf-8").read()
    with pytest.raises(FooterCountError, match="ambiguous"):
        parse_entry_count_from_text(text)
    with pytest.raises(FooterCountError, match="ambiguous"):
        parse_entry_count_from_pdf(os.path.join(FX, "footer_count_ambiguous.pdf"))


def test_empty_or_none_text_fails_loud():
    with pytest.raises(FooterCountError):
        parse_entry_count_from_text("")
    with pytest.raises(FooterCountError):
        parse_entry_count_from_text(None)  # type: ignore[arg-type]


@pytest.mark.skipif(not os.path.isfile(OFFICIAL_PDF), reason="official dry-run PDF is gitignored and not on this machine")
def test_official_dry_run_pdf_footer_is_42_when_present_locally():
    assert parse_entry_count_from_pdf(OFFICIAL_PDF) == 42
