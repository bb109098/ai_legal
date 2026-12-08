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
            names.append(str(p.get("raw") or p.get("name") or "").strip())
        else:
            names.append(str(p).strip())
    return "; ".join(n for n in names if n)


def _sides_filled(b: Dict[str, Any]) -> int:
    return sum(1 for k in ("north", "south", "east", "west") if str(b.get(k) or "").strip())


def render_html(data: Dict[str, Any], *, source: str = "") -> str:
    entries = data.get("entries") or []
    meta = data.get("document_metadata") or {}
    footer = meta.get("total_entries_count")
    rows: List[str] = []
    issue_n = 0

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
            cls = "issue" if bad else ""
            doc_id = reg.get("document_id") or e.get("document_id") or ""
            if len(scheds) > 1:
                doc_id = f"{doc_id} [{s.get('schedule_id') or f'S{si+1}'}]"
            extent = s.get("extent") or {}
            survey = s.get("survey_number") or {}
            cons = (
                fin.get("consideration_value_raw")
                or fin.get("consideration")
                or reg.get("consideration_value")
                or ""
            )
            rows.append(
                f"<tr class='{cls}'>"
                f"<td>{_esc(e.get('ec_serial') or e.get('entry_index') or '')}</td>"
                f"<td class='doc'>{_esc(doc_id)}</td>"
                f"<td>{_esc(reg.get('nature_of_deed'))}</td>"
                f"<td>{_esc(dates.get('registration_date'))}</td>"
                f"<td class='wrap'>{_esc(_party_names(parties.get('executants')))}</td>"
                f"<td class='wrap'>{_esc(_party_names(parties.get('claimants')))}</td>"
                f"<td>{_esc(survey.get('raw'))}</td>"
                f"<td>{_esc(s.get('plot_no'))}</td>"
                f"<td>{_esc(s.get('flat_no'))}</td>"
                f"<td>{_esc(extent.get('raw') or extent.get('sqft'))}</td>"
                f"<td>{_esc(s.get('village'))}</td>"
                f"<td class='wrap'>{_esc(b.get('north'))}</td>"
                f"<td class='wrap'>{_esc(b.get('south'))}</td>"
                f"<td class='wrap'>{_esc(b.get('east'))}</td>"
                f"<td class='wrap'>{_esc(b.get('west'))}</td>"
                f"<td>{_esc(fam)}<br><small>{filled}/4</small></td>"
                f"<td class='wrap muted'>{_esc(b.get('raw'))}</td>"
                f"<td class='wrap'>{_esc(pr_fmt)}</td>"
                f"<td>{_esc(cons)}</td>"
                f"<td>{_esc(e.get('source_page'))}</td>"
                f"</tr>"
            )

    title = Path(source).name if source else "EC extraction"
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<title>EC extraction check — {_esc(title)}</title>
<style>
  :root {{ font-family: "Segoe UI", Tahoma, sans-serif; }}
  body {{ margin: 16px; background: #f8fafc; color: #0f172a; }}
  h1 {{ font-size: 1.25rem; margin: 0 0 6px; }}
  .meta {{ color: #475569; font-size: 0.9rem; margin-bottom: 14px; }}
  .badge {{ display: inline-block; padding: 2px 8px; border-radius: 4px; font-size: 0.8rem; margin-right: 6px; }}
  .ok {{ background: #dcfce7; color: #166534; }}
  .warn {{ background: #fef3c7; color: #92400e; }}
  .bad {{ background: #fee2e2; color: #991b1b; }}
  .wrap-box {{ overflow: auto; max-height: calc(100vh - 120px); border: 1px solid #cbd5e1; background: #fff; }}
  table {{ border-collapse: collapse; width: 100%; font-size: 12px; }}
  th, td {{ border: 1px solid #e2e8f0; padding: 6px 8px; vertical-align: top; }}
  th {{ position: sticky; top: 0; background: #0f172a; color: #fff; z-index: 1; white-space: nowrap; }}
  tr:nth-child(even) {{ background: #f1f5f9; }}
  tr.issue {{ background: #fff7ed !important; outline: 2px solid #f97316; }}
  td.wrap {{ max-width: 180px; word-break: break-word; white-space: pre-wrap; }}
  td.doc {{ font-weight: 600; white-space: nowrap; }}
  .muted {{ color: #64748b; font-size: 11px; }}
  caption {{ text-align: left; padding: 8px; font-weight: 600; }}
</style>
</head>
<body>
  <h1>EC PDF ↔ JSON visual check</h1>
  <div class="meta">
    Source: <code>{_esc(source)}</code><br/>
    Entries: <b>{len(entries)}</b>
    · Footer count: <b>{_esc(footer)}</b>
    · Schedules/rows shown: <b>{len(rows)}</b>
    · Issue rows (partial/UNPARSED with text):
    <span class="badge {'bad' if issue_n else 'ok'}">{issue_n}</span>
    <span class="badge ok">Open this beside the EC PDF and scan down the rows</span>
  </div>
  <div class="wrap-box">
  <table>
    <thead>
      <tr>
        <th>#</th><th>Doc</th><th>Nature</th><th>Reg date</th>
        <th>Executants</th><th>Claimants</th>
        <th>Survey</th><th>Plot</th><th>Flat</th><th>Extent</th><th>Village</th>
        <th>North</th><th>South</th><th>East</th><th>West</th>
        <th>Bound family</th><th>Boundary raw</th><th>PR</th><th>Consideration</th><th>Page</th>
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
