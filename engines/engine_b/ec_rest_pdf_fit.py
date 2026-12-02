"""Non-destructive fit of official REST EC PDFs whose table is wider than the page box.

The official-app / REST server draws some EC tables slightly past the A4
landscape MediaBox (842 x 595 pt). Viewers clip anything beyond the box, so
columns after "Name of Claimant" (Vol/page, and the rest of that header)
look cut off. The glyphs and rules are still in the file — pdfplumber and
pypdf extract them — so this is a crop/box problem, not missing server
content.

This module writes a sibling ``*_fullwidth.pdf`` with MediaBox / CropBox
(and Trim/Bleed/Art if present) expanded to include the overflow. The
official PDF is never overwritten.
"""

from __future__ import annotations

import os
import re
from typing import Any, Dict, Optional, Tuple

from pypdf import PdfReader, PdfWriter
from pypdf.generic import NameObject, RectangleObject

# Default A4 landscape width in PDF points (the official REST EC page size).
A4_LANDSCAPE_WIDTH = 842.0
DEFAULT_MARGIN = 16.0

_BOX_NAMES = ("/MediaBox", "/CropBox", "/TrimBox", "/BleedBox", "/ArtBox")
_NUM = re.compile(rb"[-+]?(?:\d+\.\d*|\.\d+|\d+)")


class PdfFitError(ValueError):
    """Refused to overwrite the official PDF, or the source could not be read."""


def fullwidth_path_for(official_path: str) -> str:
    """``slice_....pdf`` -> ``slice_...._fullwidth.pdf`` next to the official file."""
    root, ext = os.path.splitext(official_path)
    return root + "_fullwidth" + (ext or ".pdf")


def _box_tuple(page, name: str) -> Optional[Tuple[float, float, float, float]]:
    box = page.get(name)
    if box is None:
        return None
    try:
        return (float(box[0]), float(box[1]), float(box[2]), float(box[3]))
    except Exception:
        return None


def page_media_width(page) -> float:
    box = _box_tuple(page, "/MediaBox") or _box_tuple(page, "/CropBox")
    if not box:
        return A4_LANDSCAPE_WIDTH
    return max(box[0], box[2]) if box[2] >= box[0] else box[0]


def _content_bytes(page) -> bytes:
    try:
        contents = page.get("/Contents")
        if contents is None:
            return b""
        if hasattr(contents, "get_object"):
            contents = contents.get_object()
        if hasattr(contents, "get_data"):
            return contents.get_data() or b""
        # Array of streams
        chunks = []
        try:
            for part in contents:
                obj = part.get_object() if hasattr(part, "get_object") else part
                if hasattr(obj, "get_data"):
                    chunks.append(obj.get_data() or b"")
        except TypeError:
            return b""
        return b"".join(chunks)
    except Exception:
        return b""


def _max_x_from_content_stream(page) -> float:
    """Best-effort x extents from path/text operators (covers rules past the box)."""
    data = _content_bytes(page)
    if not data:
        return 0.0
    max_x = 0.0
    # "x y m", "x y l", "x y width height re"
    for m in re.finditer(
        rb"([-+]?(?:\d+\.\d*|\.\d+|\d+))\s+([-+]?(?:\d+\.\d*|\.\d+|\d+))\s+(?:m|l)\b",
        data,
    ):
        try:
            max_x = max(max_x, float(m.group(1)))
        except ValueError:
            pass
    for m in re.finditer(
        rb"([-+]?(?:\d+\.\d*|\.\d+|\d+))\s+([-+]?(?:\d+\.\d*|\.\d+|\d+))\s+"
        rb"([-+]?(?:\d+\.\d*|\.\d+|\d+))\s+([-+]?(?:\d+\.\d*|\.\d+|\d+))\s+re\b",
        data,
    ):
        try:
            x = float(m.group(1))
            w = float(m.group(3))
            max_x = max(max_x, x, x + w)
        except ValueError:
            pass
    return max_x


def _max_x_from_text(page) -> float:
    """Glyph x positions via pypdf's text visitor, plus a width estimate."""
    xs = [0.0]

    def visitor(text, cm, tm, font_dict, font_size):  # noqa: ARG001
        try:
            x = float(tm[4])
        except Exception:
            return
        size = float(font_size or 10.0)
        width = size * (len(text) if text else 0) * 0.6
        xs.append(x + width)

    try:
        page.extract_text(visitor_text=visitor)
    except TypeError:
        try:
            page.extract_text()
        except Exception:
            pass
    except Exception:
        pass
    return max(xs)


def _max_x_from_pdfplumber(path: str, page_index: int) -> float:
    try:
        import pdfplumber
    except ImportError:
        return 0.0
    try:
        with pdfplumber.open(path) as pdf:
            if page_index >= len(pdf.pages):
                return 0.0
            page = pdf.pages[page_index]
            xs = [0.0]
            for ch in page.chars or []:
                xs.append(float(ch.get("x1") or 0.0))
            for line in page.lines or []:
                xs.append(float(line.get("x0") or 0.0))
                xs.append(float(line.get("x1") or 0.0))
            return max(xs)
    except Exception:
        return 0.0


def measure_content_max_x(page, *, source_path: Optional[str] = None, page_index: int = 0) -> float:
    """Largest x coordinate of text or rules on this page, in PDF points."""
    values = [
        _max_x_from_text(page),
        _max_x_from_content_stream(page),
    ]
    if source_path:
        values.append(_max_x_from_pdfplumber(source_path, page_index))
    return max(values)


def measure_pdf_content_max_x(source: str) -> float:
    reader = PdfReader(source)
    widest = 0.0
    for i, page in enumerate(reader.pages):
        widest = max(widest, measure_content_max_x(page, source_path=source, page_index=i))
    return widest


def needs_width_expand(source: str, margin: float = DEFAULT_MARGIN) -> bool:
    reader = PdfReader(source)
    if not reader.pages:
        return False
    for i, page in enumerate(reader.pages):
        media_w = page_media_width(page)
        content_x = measure_content_max_x(page, source_path=source, page_index=i)
        if content_x > media_w + 0.5:
            return True
    return False


def _new_right(content_x: float, current_right: float, margin: float) -> float:
    if content_x <= current_right + 0.5:
        return current_right
    return max(current_right, content_x + float(margin))


def write_fullwidth_copy(
    official_path: str,
    dest_path: Optional[str] = None,
    *,
    margin: float = DEFAULT_MARGIN,
    force: bool = False,
) -> Dict[str, Any]:
    """Expand page boxes onto a new file. Never overwrites ``official_path``.

    Returns a dict with ``dest_path``, ``expanded`` (bool), ``content_max_x``,
    ``original_width``, and ``new_width``. If nothing overflows and ``force``
    is false, no dest file is written and ``dest_path`` is None.
    """
    official_path = os.path.abspath(official_path)
    if not os.path.isfile(official_path):
        raise PdfFitError("official EC PDF not found: %s" % official_path)

    dest = os.path.abspath(dest_path or fullwidth_path_for(official_path))
    if os.path.normcase(dest) == os.path.normcase(official_path):
        raise PdfFitError("refusing to overwrite the official EC PDF; dest must be a separate file")

    reader = PdfReader(official_path)
    if not reader.pages:
        return {
            "official_path": official_path,
            "dest_path": None,
            "expanded": False,
            "content_max_x": 0.0,
            "original_width": 0.0,
            "new_width": 0.0,
            "reason": "empty",
        }

    content_max_x = 0.0
    original_width = 0.0
    page_rights = []
    for i, page in enumerate(reader.pages):
        media_w = page_media_width(page)
        original_width = max(original_width, media_w)
        cx = measure_content_max_x(page, source_path=official_path, page_index=i)
        content_max_x = max(content_max_x, cx)
        page_rights.append(_new_right(cx, media_w, margin))

    new_width = max(page_rights) if page_rights else original_width
    expanded = new_width > original_width + 0.5
    if not expanded and not force:
        return {
            "official_path": official_path,
            "dest_path": None,
            "expanded": False,
            "content_max_x": content_max_x,
            "original_width": original_width,
            "new_width": original_width,
            "reason": "fits",
        }

    writer = PdfWriter()
    for page, right in zip(reader.pages, page_rights):
        target_right = new_width if expanded or force else right
        # Keep the original bottom/top; only widen to the right.
        media = _box_tuple(page, "/MediaBox") or (0.0, 0.0, target_right, 595.0)
        llx, lly, _, ury = media
        new_box = RectangleObject([llx, lly, float(target_right), ury])
        for name in _BOX_NAMES:
            existing = page.get(name)
            if existing is not None or name in ("/MediaBox", "/CropBox"):
                page[NameObject(name)] = new_box
        writer.add_page(page)

    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    with open(dest, "wb") as fh:
        writer.write(fh)

    return {
        "official_path": official_path,
        "dest_path": dest,
        "expanded": bool(expanded),
        "content_max_x": content_max_x,
        "original_width": original_width,
        "new_width": new_width,
        "reason": "expanded" if expanded else "forced_copy",
    }


def unclip_plumber_page(page: Any, margin: float = DEFAULT_MARGIN) -> Any:
    """Widen a pdfplumber page bbox so extract_tables sees glyphs past MediaBox.

    If no overflow is present, or pdfplumber cannot extend the crop, the
    original page is returned unchanged.
    """
    try:
        chars = page.chars or []
        lines = getattr(page, "lines", None) or []
        xs = [float(page.width or 0.0)]
        for ch in chars:
            xs.append(float(ch.get("x1") or 0.0))
        for line in lines:
            xs.append(float(line.get("x1") or 0.0))
        max_x = max(xs) if xs else 0.0
        width = float(page.width or 0.0)
        if max_x <= width + 0.5:
            return page
        new_right = max_x + float(margin)
        height = float(page.height or 0.0)
        # strict=False allows a crop that extends past the original bbox.
        return page.crop((0, 0, new_right, height), relative=False, strict=False)
    except Exception:
        return page
