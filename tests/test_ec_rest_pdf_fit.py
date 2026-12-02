"""REST EC PDF page-cut: content past MediaBox, non-destructive fullwidth copy."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest
from pypdf import PdfReader
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfgen import canvas

from engines.engine_b.ec_rest_pdf_fit import (
    PdfFitError,
    fullwidth_path_for,
    measure_pdf_content_max_x,
    write_fullwidth_copy,
)

A4_LANDSCAPE = landscape(A4)  # 842.0 x 595.0
OVERFLOW_PHRASE = "Vol.No & Page. 3623, 425 Survey 173/2H Remarks hidden-col"


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _make_overflow_pdf(path: Path) -> None:
    """Official-shaped A4 landscape page with a column drawn past x=842."""
    c = canvas.Canvas(str(path), pagesize=A4_LANDSCAPE)
    c.setFont("Helvetica", 9)
    c.drawString(72, 400, "Name of Claimant(s)")
    c.drawString(850, 400, OVERFLOW_PHRASE)
    c.setStrokeColorRGB(0, 0, 0)
    c.line(70, 380, 910, 380)
    c.save()


def test_fullwidth_copy_expands_box_and_leaves_official_untouched(tmp_path):
    official = tmp_path / "slice_01Jan1975_to_16Dec2000.pdf"
    _make_overflow_pdf(official)
    before = _sha256(str(official))
    original_size = official.stat().st_size

    reader = PdfReader(str(official))
    media = reader.pages[0].mediabox
    assert float(media.right) == pytest.approx(842.0, abs=0.6)
    content_x = measure_pdf_content_max_x(str(official))
    assert content_x > 842.0

    # Overflow text is already in the official file (viewers clip it; parsers should not).
    text = reader.pages[0].extract_text() or ""
    assert "Vol.No" in text
    assert "173/2H" in text
    assert "hidden-col" in text

    result = write_fullwidth_copy(str(official))
    assert result["expanded"] is True
    assert result["dest_path"]
    assert result["dest_path"] != str(official.resolve())
    assert result["dest_path"] == str(Path(fullwidth_path_for(str(official))))
    assert result["new_width"] > 842.0
    assert result["new_width"] >= content_x
    assert official.stat().st_size == original_size
    assert _sha256(str(official)) == before

    fitted = PdfReader(result["dest_path"])
    fitted_right = float(fitted.pages[0].mediabox.right)
    assert fitted_right > 842.0
    assert fitted_right >= content_x
    # CropBox must also open, otherwise viewers still clip.
    crop_right = float(fitted.pages[0].cropbox.right)
    assert crop_right >= content_x
    fitted_text = fitted.pages[0].extract_text() or ""
    assert "Vol.No" in fitted_text
    assert "hidden-col" in fitted_text


def test_write_fullwidth_refuses_to_overwrite_official(tmp_path):
    official = tmp_path / "official.pdf"
    _make_overflow_pdf(official)
    with pytest.raises(PdfFitError, match="refusing to overwrite"):
        write_fullwidth_copy(str(official), str(official))


def test_fits_page_does_not_write_a_copy(tmp_path):
    path = tmp_path / "fits.pdf"
    c = canvas.Canvas(str(path), pagesize=A4_LANDSCAPE)
    c.drawString(72, 400, "Name of Claimant(s)")
    c.drawString(200, 400, "Vol.No 1, 2")
    c.save()
    result = write_fullwidth_copy(str(path))
    assert result["expanded"] is False
    assert result["dest_path"] is None
    assert result["reason"] == "fits"
    assert not Path(fullwidth_path_for(str(path))).exists()


@pytest.mark.skipif(
    not Path(__file__).resolve().parents[1].joinpath(
        "output", "rest_wp5_1579_2021_20261202", "slice_01Jan1975_to_16Dec2000.pdf"
    ).is_file(),
    reason="official WP-5 EC PDF is local-only and is not in git",
)
def test_official_wp5_slice_has_content_past_mediabox(tmp_path):
    official = Path(__file__).resolve().parents[1].joinpath(
        "output", "rest_wp5_1579_2021_20261202", "slice_01Jan1975_to_16Dec2000.pdf"
    )
    before = _sha256(str(official))
    dest = tmp_path / "slice_01Jan1975_to_16Dec2000_fullwidth.pdf"
    result = write_fullwidth_copy(str(official), str(dest))
    assert result["expanded"] is True
    assert result["content_max_x"] > 842.0
    assert result["new_width"] >= result["content_max_x"]
    assert _sha256(str(official)) == before
    text = PdfReader(str(official)).pages[0].extract_text() or ""
    assert "Vol.No" in text or "Page." in text
