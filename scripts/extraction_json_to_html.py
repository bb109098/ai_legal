#!/usr/bin/env python3
"""Render EC ``02_pdf_detailed_extraction.json`` as a human-readable HTML table.

Open the HTML beside the EC PDF to visually check every extracted field.
Highlights rows with UNPARSED boundaries or fewer than 4 filled sides.

  python scripts/extraction_json_to_html.py path/to/02_pdf_detailed_extraction.json
  python scripts/extraction_json_to_html.py path/to/file.json -o path/to/out.html
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional


def _esc(v: Any) -> str:
    return html.escape("" if v is None else str(v), quote=True)


def _party_names(parties: Any) -> str:
    if not parties:
        return ""
    names = []
    for p in parties:
        if isinstance(p, dict):
            # Prefer normalized name; fall back to raw
            names.append(str(p.get("name") or p.get("raw") or "").strip())
        else:
            names.append(str(p).strip())
    return "; ".join(n for n in names if n)


def _sides_filled(b: Dict[str, Any]) -> int:
    return sum(1 for k in ("north", "south", "east", "west") if str(b.get(k) or "").strip())


def _filled(v: Any) -> bool:
    s = str(v or "").strip()
    return bool(s) and s not in ("-", "0", "None", "none")


def _door_display(s: Dict[str, Any]) -> str:
    parts = []
    new_d = s.get("new_door_no") or ""
    old_d = s.get("old_door_no") or ""
    door = s.get("door_no") or ""
    if _filled(new_d):
        parts.append(f"New {new_d}")
    if _filled(old_d):
        parts.append(f"Old {old_d}")
    if _filled(door) and door not in (new_d, old_d):
        parts.append(str(door))
    return " / ".join(parts)


def _vol_page(reg: Dict[str, Any]) -> str:
    vol = reg.get("volume_no")
    page = reg.get("page_no")
    raw = reg.get("vol_page_raw") or ""
    if _filled(vol) or _filled(page):
        return f"{vol or '-'} / {page or '-'}"
    return str(raw).strip() if _filled(raw) else ""


def _building_display(s: Dict[str, Any]) -> str:
    parts = []
    apt = s.get("apartment_name") or (s.get("flat_details") or {}).get("apartment_name") or ""
    blk = s.get("building_block") or (s.get("flat_details") or {}).get("block_no") or ""
    if _filled(apt):
        parts.append(str(apt))
    if _filled(blk):
        parts.append(f"Block {blk}")
    return " · ".join(parts)


def _facet_chips_html(s: Dict[str, Any]) -> str:
    """Compact chips from schedule.remarks_facets for visual PDF check."""
    facets = s.get("remarks_facets") if isinstance(s.get("remarks_facets"), dict) else {}
    if not facets:
        return ""
    chips: List[str] = []

    def add(group: str, key: str, label: str) -> None:
        cell = (facets.get(group) or {}).get(key)
        if not isinstance(cell, dict) or cell.get("value") in (None, "", False):
            return
        val = cell.get("value")
        if isinstance(val, dict):
            if val.get("slot"):
                text = f"{label}:{val.get('slot')}"
            elif val.get("allotted"):
                text = f"{label}:yes"
            else:
                text = label
        else:
            text = f"{label}:{val}"
        conf = str(cell.get("confidence") or "").lower()
        chips.append(f"<span class='chip {conf}'>{_esc(text)}</span>")

    add("identity", "flat", "Flat")
    add("identity", "floor", "Floor")
    add("identity", "door", "Door")
    add("identity", "new_door", "NewDoor")
    add("identity", "old_door", "OldDoor")
    add("identity", "apartment_name", "Apt")
    add("identity", "ward", "Ward")
    add("identity", "block", "Block")
    add("identity", "town_survey", "TS")
    add("tenure_extent", "uds_sqft", "UDS")
    add("tenure_extent", "share_fraction", "Share")
    add("tenure_extent", "super_built_up_sqft", "SBA")
    add("tenure_extent", "carpet_sqft", "Carpet")
    add("amenities", "car_parking", "CarPark")
    add("amenities", "easement_or_pathway_rights", "Easement")
    add("municipal", "property_tax_or_assessment", "Tax")
    add("municipal", "assessment_new", "NewTax")
    add("municipal", "water_tap", "Water")
    add("municipal", "water_tap_new", "NewWater")
    add("municipal", "eb_service_no", "EB")
    if (facets.get("boundaries_in_remarks") or {}).get("sides"):
        chips.append("<span class='chip med'>Bounds@remarks</span>")
    return " ".join(chips)


def _coverage_counts(entries: List[Dict[str, Any]]) -> Dict[str, int]:
    market = market_numeric = sched_rem = doc_rem = flat = floor = door = building = 0
    for e in entries:
        fin = e.get("financials") or {}
        mraw = str(fin.get("market_value_raw") or "").strip()
        if mraw:
            market += 1
        if _filled(mraw):
            market_numeric += 1
        if _filled(e.get("document_remarks")):
            doc_rem += 1
        for s in e.get("schedules") or []:
            if _filled(s.get("schedule_remarks_full")):
                sched_rem += 1
            if _filled(s.get("flat_no")):
                flat += 1
            if _filled(s.get("floor_no")):
                floor += 1
            if _filled(s.get("door_no")) or _filled(s.get("new_door_no")) or _filled(s.get("old_door_no")):
                door += 1
            if _filled(s.get("apartment_name")) or _filled(s.get("building_block")):
                building += 1
    return {
        "market_value": market,
        "market_value_numeric": market_numeric,
        "schedule_remarks": sched_rem,
        "document_remarks": doc_rem,
        "flat": flat,
        "floor": floor,
        "door": door,
        "building": building,
    }


def _header_meta_html(data: Dict[str, Any]) -> str:
    meta = data.get("document_metadata") or {}
    periods = meta.get("sro_periods") or data.get("sro_periods") or {}
    search = periods.get("search_period") or {}
    bits: List[str] = []
    sro = meta.get("sro_name") or meta.get("sro_header_raw") or ""
    if sro:
        bits.append(f"SRO: <b>{_esc(sro)}</b>")
    if meta.get("certificate_date"):
        bits.append(f"Date: <b>{_esc(meta.get('certificate_date'))}</b>")
    village = periods.get("village") or ""
    if village:
        bits.append(f"Village: <b>{_esc(village)}</b>")
    if search.get("from") or search.get("to"):
        bits.append(f"Search: <b>{_esc(search.get('from') or '?')} – {_esc(search.get('to') or '?')}</b>")
    if periods.get("district"):
        bits.append(f"District: {_esc(periods.get('district'))}")
    if periods.get("zone"):
        bits.append(f"Zone: {_esc(periods.get('zone'))}")
    if not bits:
        return ""
    return "<div class='meta header-meta'>" + " · ".join(bits) + "</div>"


def render_html(data: Dict[str, Any], *, source: str = "") -> str:
    entries = data.get("entries") or []
    meta = data.get("document_metadata") or {}
    footer = meta.get("total_entries_count")
    rows: List[str] = []
    issue_n = 0
    manual_verify: List[str] = []
    cov = _coverage_counts(entries)

    for e in entries:
        reg = e.get("registration_particulars") or {}
        dates = reg.get("dates") or {}
        parties = e.get("parties") or {}
        fin = e.get("financials") or {}
        pr = e.get("pr_lineage") or {}
        pr_fmt = ", ".join(
            (p.get("formatted") if isinstance(p, dict) else str(p))
            for p in (pr.get("pr_documents") or [])
        ) or str(pr.get("pr_raw") or "")
        scheds = e.get("schedules") or [{}]
        doc_remarks = e.get("document_remarks") or ""
        # One HTML row per schedule (multi-schedule deeds expand)
        for si, s in enumerate(scheds):
            b = s.get("boundaries") or {}
            fam = str(b.get("layout_family") or "")
            filled = _sides_filled(b)
            bad = fam == "UNPARSED" or (filled < 4 and str(b.get("raw") or "").strip() and fam not in (
                "EMPTY_ON_CERTIFICATE",
                "NOT_ON_CERTIFICATE",
            ))
            if bad:
                issue_n += 1
            # Flag Schedule-N-only entries (e.g. Entry 80 Schedule 3 without 1/2) for manual verify
            sid = str(s.get("schedule_id") or "")
            flag_manual = False
            if len(scheds) == 1 and re_schedule_only_high(sid):
                flag_manual = True
                did0 = reg.get("document_id") or e.get("document_id") or ""
                if did0 and did0 not in manual_verify:
                    manual_verify.append(str(did0))
            cls = " ".join(x for x in ("issue" if bad else "", "manual" if flag_manual else "") if x)
            doc_id = reg.get("document_id") or e.get("document_id") or ""
            if len(scheds) > 1:
                doc_id = f"{doc_id} [{s.get('schedule_id') or f'S{si+1}'}]"
            elif flag_manual and sid:
                doc_id = f"{doc_id} [{sid} — verify]"
            extent = s.get("extent") or {}
            survey = s.get("survey_number") or {}
            cons = (
                fin.get("consideration_value_raw")
                or fin.get("consideration")
                or reg.get("consideration_value")
                or ""
            )
            mkt = fin.get("market_value_raw") or ""
            page_span = e.get("source_page")
            if e.get("source_page_end") and e.get("source_page_end") != e.get("source_page"):
                page_span = f"{e.get('source_page')}–{e.get('source_page_end')}"
            rows.append(
                f"<tr class='{cls}'>"
                f"<td>{_esc(e.get('ec_serial') or e.get('entry_index') or '')}</td>"
                f"<td class='doc'>{_esc(doc_id)}</td>"
                f"<td>{_esc(reg.get('nature_of_deed'))}</td>"
                f"<td>{_esc(dates.get('registration_date'))}</td>"
                f"<td class='wrap'>{_esc(_party_names(parties.get('executants')))}</td>"
                f"<td class='wrap'>{_esc(_party_names(parties.get('claimants')))}</td>"
                f"<td class='wrap'>{_esc(s.get('property_type'))}</td>"
                f"<td>{_esc(survey.get('raw'))}</td>"
                f"<td>{_esc(s.get('plot_no'))}</td>"
                f"<td class='wrap'>{_esc(_building_display(s))}</td>"
                f"<td>{_esc(s.get('flat_no'))}</td>"
                f"<td>{_esc(s.get('floor_no'))}</td>"
                f"<td>{_esc(_door_display(s))}</td>"
                f"<td>{_esc(extent.get('raw') or extent.get('sqft'))}</td>"
                f"<td>{_esc(s.get('village'))}</td>"
                f"<td class='wrap'>{_esc(b.get('north'))}</td>"
                f"<td class='wrap'>{_esc(b.get('south'))}</td>"
                f"<td class='wrap'>{_esc(b.get('east'))}</td>"
                f"<td class='wrap'>{_esc(b.get('west'))}</td>"
                f"<td>{_esc(fam)}<br><small>{filled}/4</small></td>"
                f"<td class='wrap muted'>{_esc(b.get('raw'))}</td>"
                f"<td class='facets'>{_facet_chips_html(s)}</td>"
                f"<td class='wrap remarks'>{_esc(s.get('schedule_remarks_full'))}</td>"
                f"<td class='wrap remarks'>{_esc(doc_remarks if si == 0 else '')}</td>"
                f"<td class='wrap'>{_esc(pr_fmt)}</td>"
                f"<td>{_esc(cons)}</td>"
                f"<td>{_esc(mkt)}</td>"
                f"<td>{_esc(_vol_page(reg) if si == 0 else '')}</td>"
                f"<td>{_esc(page_span)}</td>"
                f"</tr>"
            )

    title = Path(source).name if source else "EC extraction"
    cov_bits = (
        f"Market Value <b>{cov['market_value']}</b>/{len(entries)}"
        f" (numeric <b>{cov['market_value_numeric']}</b>)"
        f" · Sched remarks <b>{cov['schedule_remarks']}</b>"
        f" · Doc remarks <b>{cov['document_remarks']}</b>"
        f" · Flat <b>{cov['flat']}</b> · Floor <b>{cov['floor']}</b>"
        f" · Door <b>{cov['door']}</b> · Building <b>{cov['building']}</b>"
    )
    manual_html = ""
    if manual_verify:
        manual_html = (
            f"<div class='meta'><span class='badge warn'>Manual verify "
            f"(Schedule N-only): {_esc(', '.join(manual_verify))}</span></div>"
        )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<title>EC extraction check — {_esc(title)}</title>
<style>
  :root {{ font-family: "Segoe UI", Tahoma, sans-serif; }}
  body {{ margin: 16px; background: #f8fafc; color: #0f172a; }}
  h1 {{ font-size: 1.25rem; margin: 0 0 6px; }}
  .meta {{ color: #475569; font-size: 0.9rem; margin-bottom: 10px; }}
  .header-meta {{ background: #e2e8f0; padding: 8px 10px; border-radius: 4px; }}
  .badge {{ display: inline-block; padding: 2px 8px; border-radius: 4px; font-size: 0.8rem; margin-right: 6px; }}
  .ok {{ background: #dcfce7; color: #166534; }}
  .warn {{ background: #fef3c7; color: #92400e; }}
  .bad {{ background: #fee2e2; color: #991b1b; }}
  .wrap-box {{ overflow: auto; max-height: calc(100vh - 160px); border: 1px solid #cbd5e1; background: #fff; }}
  table {{ border-collapse: collapse; width: 100%; font-size: 12px; }}
  th, td {{ border: 1px solid #e2e8f0; padding: 6px 8px; vertical-align: top; }}
  th {{ position: sticky; top: 0; background: #0f172a; color: #fff; z-index: 1; white-space: nowrap; }}
  tr:nth-child(even) {{ background: #f1f5f9; }}
  tr.issue {{ background: #fff7ed !important; outline: 2px solid #f97316; }}
  tr.manual {{ outline: 2px dashed #ca8a04; }}
  td.wrap {{ max-width: 180px; word-break: break-word; white-space: pre-wrap; }}
  td.remarks {{ max-width: 280px; word-break: break-word; white-space: pre-wrap; }}
  td.facets {{ max-width: 220px; }}
  td.doc {{ font-weight: 600; white-space: nowrap; }}
  .muted {{ color: #64748b; font-size: 11px; }}
  .chip {{ display: inline-block; margin: 1px 2px; padding: 1px 6px; border-radius: 3px;
           background: #e2e8f0; font-size: 10px; white-space: nowrap; }}
  .chip.high {{ background: #dcfce7; color: #166534; }}
  .chip.med {{ background: #fef3c7; color: #92400e; }}
  .chip.low {{ background: #fee2e2; color: #991b1b; }}
  caption {{ text-align: left; padding: 8px; font-weight: 600; }}
</style>
</head>
<body>
  <h1>EC PDF ↔ JSON visual check</h1>
  {_header_meta_html(data)}
  <div class="meta">
    Source: <code>{_esc(source)}</code><br/>
    Entries: <b>{len(entries)}</b>
    · Footer count: <b>{_esc(footer)}</b>
    · Schedules/rows shown: <b>{len(rows)}</b>
    · Issue rows (partial/UNPARSED with text):
    <span class="badge {'bad' if issue_n else 'ok'}">{issue_n}</span>
    <span class="badge ok">Open this beside the EC PDF and scan down the rows</span>
  </div>
  <div class="meta">JSON field coverage: {cov_bits}</div>
  {manual_html}
  <div class="wrap-box">
  <table>
    <thead>
      <tr>
        <th>#</th><th>Doc</th><th>Nature</th><th>Reg date</th>
        <th>Executants</th><th>Claimants</th>
        <th>Property Type</th>
        <th>Survey</th><th>Plot</th>
        <th>Building / Apt</th><th>Flat</th><th>Floor</th><th>Door</th>
        <th>Extent</th><th>Village</th>
        <th>North</th><th>South</th><th>East</th><th>West</th>
        <th>Bound family</th><th>Boundary raw</th>
        <th>Remarks facets</th>
        <th>Schedule Remarks</th><th>Document Remarks</th>
        <th>PR</th><th>Consideration</th><th>Market Value</th>
        <th>Vol / Page</th><th>Page</th>
      </tr>
    </thead>
    <tbody>
      {''.join(rows)}
    </tbody>
  </table>
  </div>
</body>
</html>
"""


def re_schedule_only_high(schedule_id: str) -> bool:
    """True when the sole schedule is Schedule 2+ (possible missing earlier schedules)."""
    m = re.search(r"(?i)schedule\s*([0-9]+)", schedule_id or "")
    if not m:
        return False
    try:
        return int(m.group(1)) >= 2
    except ValueError:
        return False


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("json_path", help="Path to 02_pdf_detailed_extraction.json")
    ap.add_argument("-o", "--output", default="", help="Output HTML path (default: beside JSON)")
    args = ap.parse_args(argv)

    src = Path(args.json_path)
    if not src.is_file():
        print(f"not found: {src}", file=sys.stderr)
        return 2
    data = json.loads(src.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "entries" not in data:
        print("JSON must be an extraction result with an 'entries' array", file=sys.stderr)
        return 2
    out = Path(args.output) if args.output else src.with_name(src.stem + "_readable.html")
    html_text = render_html(data, source=str(src))
    out.write_text(html_text, encoding="utf-8", newline="\n")
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
