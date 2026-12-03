"""Confidence-Gated Offline Cadastral / FMB Visual Renderer (Engine R — Phase 1C).

Enforces two strict governance gates:
  1. IDENTITY GATE: Renders a parcel visual ONLY when ``gate_status`` is
     ``CONFIRMED_EXACT`` or ``CONFIRMED_PARENT_SURVEY``. Unconfirmed parcels
     never receive a map or sketch.
  2. G1 / G-N5 COMMERCIAL BASEMAP PERMISSION GATE (Amendment #5):
     Embedding government raster satellite/Bhuvan/TNGIS map tiles in a paid
     customer deliverable is disabled by default
     (``allow_commercial_basemap_embed=False``) pending written counsel/TNeGA
     clearance consolidated with G1 / G-N5.
     When parcel polygon coordinates or FMB boundary dimensions are available
     offline, a clean, self-contained **vector SVG boundary diagram** (zero
     external URLs, zero third-party raster tiles) is rendered with the
     mandatory legal caveat.
"""
from __future__ import annotations

import base64
import html
import os
from typing import Any, Dict, List, Optional, Tuple

MANDATORY_MAP_CAVEAT = (
    "Indicative boundary diagram for location reference only; official Field Measurement Book (FMB) / "
    "Town Survey Sketch governs legal boundaries and measurements."
)


def _normalize_polygon_points(geometry: Any) -> List[Tuple[float, float]]:
    """Extract a 2D ring of ``[(x, y), ...]`` from GeoJSON Polygon or list of pairs."""
    if not geometry:
        return []
    raw_ring = None
    if isinstance(geometry, dict):
        gtype = str(geometry.get("type") or "").lower()
        coords = geometry.get("coordinates")
        if gtype == "polygon" and isinstance(coords, list) and coords:
            raw_ring = coords[0]
        elif gtype == "multipolygon" and isinstance(coords, list) and coords and coords[0]:
            raw_ring = coords[0][0]
        elif isinstance(geometry.get("points"), list):
            raw_ring = geometry["points"]
    elif isinstance(geometry, list):
        raw_ring = geometry

    if not isinstance(raw_ring, list):
        return []
    pts: List[Tuple[float, float]] = []
    for pt in raw_ring:
        if isinstance(pt, (list, tuple)) and len(pt) >= 2:
            try:
                pts.append((float(pt[0]), float(pt[1])))
            except (TypeError, ValueError):
                continue
    return pts if len(pts) >= 3 else []


def _render_vector_cadastral_svg(
    points: List[Tuple[float, float]],
    *,
    title: str,
    subtitle: str,
    extent_label: str,
    is_parent_survey: bool,
) -> str:
    """Build a crisp, self-contained vector SVG cadastral boundary diagram (zero external assets)."""
    w, h = 520, 260
    pad_l, pad_r, pad_t, pad_b = 46, 46, 52, 42
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    span_x = max(max_x - min_x, 1e-9)
    span_y = max(max_y - min_y, 1e-9)

    avail_w = w - pad_l - pad_r
    avail_h = h - pad_t - pad_b
    scale = min(avail_w / span_x, avail_h / span_y)
    draw_w = span_x * scale
    draw_h = span_y * scale
    ox = pad_l + (avail_w - draw_w) / 2.0
    oy = pad_t + (avail_h - draw_h) / 2.0

    svg_pts = []
    for x, y in points:
        sx = ox + (x - min_x) * scale
        # Invert Y so north (larger latitude / Y) points UP
        sy = oy + (max_y - y) * scale
        svg_pts.append(f"{sx:.1f},{sy:.1f}")

    cx = ox + draw_w / 2.0
    cy = oy + draw_h / 2.0
    fill = "#fffbeb" if is_parent_survey else "#ecfdf5"
    stroke = "#b45309" if is_parent_survey else "#15803d"
    badge = "Mother / Parent Survey Boundary" if is_parent_survey else "Confirmed Parcel Boundary"

    return (
        f"<svg viewBox='0 0 {w} {h}' width='{w}' height='{h}' "
        f"role='img' aria-label='{html.escape(title)}'>"
        f"<rect x='0' y='0' width='{w}' height='{h}' rx='6' fill='#f8fafc' stroke='#cbd5e1'/>"
        f"<text x='16' y='24' font-size='13' font-weight='700' fill='#0f172a'>{html.escape(title)}</text>"
        f"<text x='16' y='40' font-size='11' fill='#475569'>{html.escape(subtitle)}</text>"
        # North arrow
        f"<g transform='translate({w - 34}, 26)'>"
        f"<polygon points='0,-12 5,4 0,0 -5,4' fill='#334155'/>"
        f"<text x='0' y='15' font-size='9' font-weight='700' text-anchor='middle' fill='#334155'>N</text>"
        f"</g>"
        # Parcel polygon
        f"<polygon points='{' '.join(svg_pts)}' fill='{fill}' stroke='{stroke}' stroke-width='2.2'/>"
        f"<text x='{cx:.1f}' y='{cy - 4:.1f}' font-size='11' font-weight='700' text-anchor='middle' fill='#0f172a'>{html.escape(extent_label)}</text>"
        f"<text x='{cx:.1f}' y='{cy + 12:.1f}' font-size='9.5' text-anchor='middle' fill='#475569'>{html.escape(badge)}</text>"
        f"<text x='16' y='{h - 14}' font-size='9.5' fill='#64748b'>{html.escape(MANDATORY_MAP_CAVEAT)}</text>"
        f"</svg>"
    )


def render_cadastral_visual(
    *,
    gate_status: str,
    record: Dict[str, Any],
    allow_commercial_basemap_embed: bool = False,
) -> Dict[str, Any]:
    """Produce an offline-embeddable cadastral visual if identity and legal gates pass."""
    if gate_status not in ("CONFIRMED_EXACT", "CONFIRMED_PARENT_SURVEY"):
        return {
            "render_allowed": False,
            "visual_mode": "NONE",
            "reason": f"Identity gate did not pass ({gate_status})",
            "basemap_embed_status": "GATED_OUT",
            "svg_markup": None,
            "data_uri": None,
            "caveat": MANDATORY_MAP_CAVEAT,
        }

    is_parent = (gate_status == "CONFIRMED_PARENT_SURVEY")
    loc = record.get("location") or {}
    tslr = record.get("urban_tslr") or {}
    rural = record.get("rural_or_natham") or {}
    ext = record.get("extent") or {}

    if tslr.get("ts_no"):
        title = (
            f"Ward {tslr.get('ward') or '?'} / Block {tslr.get('block') or '?'} / "
            f"T.S.No {tslr.get('ts_no')}"
            + (f"/{tslr['ts_subdivision']}" if tslr.get("ts_subdivision") else "")
        )
    else:
        title = (
            f"S.F.No {rural.get('survey_no') or '?'}"
            + (f"/{rural['subdivision_no']}" if rural.get("subdivision_no") else "")
        )
    subtitle = ", ".join(
        str(x) for x in (loc.get("village_or_town"), loc.get("taluk"), loc.get("revenue_district")) if x
    )
    sqft = ext.get("extent_sqft")
    extent_label = f"{sqft:,.2f} sq.ft" if isinstance(sqft, (int, float)) and sqft > 0 else "Extent per register"

    # Check G1/G-N5 commercial basemap permission gate for any government raster tile image
    raster_path = record.get("basemap_raster_path")
    basemap_status = "NOT_SUPPLIED"
    if raster_path:
        if not allow_commercial_basemap_embed:
            basemap_status = "BLOCKED_PENDING_G1_CLEARANCE"
        elif os.path.isfile(str(raster_path)):
            with open(str(raster_path), "rb") as fp:
                raw_bytes = fp.read()
            b64 = base64.b64encode(raw_bytes).decode("ascii")
            mime = "image/jpeg" if str(raster_path).lower().endswith((".jpg", ".jpeg")) else "image/png"
            return {
                "render_allowed": True,
                "visual_mode": "RASTER_BASEMAP_CLEARED",
                "basemap_embed_status": "EMBEDDED_WITH_CLEARANCE",
                "svg_markup": None,
                "data_uri": f"data:{mime};base64,{b64}",
                "title": title,
                "subtitle": subtitle,
                "is_parent_survey": is_parent,
                "caveat": MANDATORY_MAP_CAVEAT,
            }
        else:
            basemap_status = "RASTER_FILE_MISSING"

    # Vector-only cadastral / FMB polygon diagram (no government raster tiles)
    pts = _normalize_polygon_points(record.get("geometry"))
    if pts:
        svg = _render_vector_cadastral_svg(
            pts,
            title=title,
            subtitle=subtitle,
            extent_label=extent_label,
            is_parent_survey=is_parent,
        )
        svg_standalone = svg.replace("<svg ", "<svg xmlns='http://www.w3.org/2000/svg' ", 1)
        return {
            "render_allowed": True,
            "visual_mode": "VECTOR_POLYGON_SVG",
            "basemap_embed_status": basemap_status,
            "svg_markup": svg,
            "data_uri": "data:image/svg+xml;base64," + base64.b64encode(svg_standalone.encode("utf-8")).decode("ascii"),
            "title": title,
            "subtitle": subtitle,
            "is_parent_survey": is_parent,
            "caveat": MANDATORY_MAP_CAVEAT,
        }

    return {
        "render_allowed": False,
        "visual_mode": "NONE",
        "reason": "No verified parcel geometry available for offline boundary diagram",
        "basemap_embed_status": basemap_status,
        "svg_markup": None,
        "data_uri": None,
        "caveat": MANDATORY_MAP_CAVEAT,
    }


class CadastralMapRenderer:
    render = staticmethod(render_cadastral_visual)
