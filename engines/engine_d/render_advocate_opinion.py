"""Render advocate_opinion_v1/v2 JSON to customer letter HTML (strips internals)."""
from __future__ import annotations

import html
from datetime import datetime
from typing import Any, Dict, List, Optional


def _esc(val: Any) -> str:
    return html.escape("" if val is None else str(val), quote=True)


def _paras(text: str) -> str:
    chunks = [c.strip() for c in (text or "").split("\n") if c.strip()]
    if not chunks:
        return "<p class='muted'>—</p>"
    return "".join(f"<p>{_esc(c)}</p>" for c in chunks)


def _bullets(items: Optional[List[Any]], ordered: bool = False) -> str:
    items = [x for x in (items or []) if str(x).strip()]
    if not items:
        return "<p class='muted'>None stated.</p>"
    tag = "ol" if ordered else "ul"
    return f"<{tag}>" + "".join(f"<li>{_esc(x)}</li>" for x in items) + f"</{tag}>"


def _css() -> str:
    # Legal memorandum look: white paper, black ink, Times, clear hierarchy, no website chrome.
    return """
  :root { --ink:#000; --muted:#333; --line:#000; --paper:#fff; }
  @page { margin: 22mm 20mm; }
  body { margin:0; background:#fff; color:var(--ink);
    font: 12pt/1.7 "Times New Roman", Times, serif; }
  main { max-width: 190mm; margin: 0 auto; padding: 18mm 16mm 24mm; }
  .letterhead { text-align:center; margin-bottom: 14pt; padding-bottom: 8pt; border-bottom: 1.5pt solid #000; }
  .letterhead .firm { font-size: 11pt; letter-spacing: .12em; text-transform: uppercase; }
  .letterhead .doc-type { font-size: 13pt; font-weight: bold; margin-top: 6pt; }
  h1 { font-size: 13pt; font-weight: bold; text-align: center; margin: 14pt 0 8pt; line-height: 1.35; }
  h2 { font-size: 12pt; font-weight: bold; margin: 16pt 0 6pt; text-transform: none;
    border-bottom: 0.75pt solid #000; padding-bottom: 2pt; }
  h3 { font-size: 12pt; font-weight: bold; margin: 12pt 0 4pt; }
  .meta { text-align: center; font-size: 10.5pt; margin: 0 0 10pt; }
  .badge { display:block; text-align:center; margin: 8pt 0 14pt; font-size: 11pt; font-weight: bold;
    border: 0.75pt solid #000; padding: 6pt 8pt; }
  p { margin: 0 0 8pt; text-align: justify; text-indent: 0; }
  .schedule { width:100%; border-collapse: collapse; margin: 6pt 0 12pt; font-size: 11pt; line-height: 1.45; }
  .schedule th, .schedule td { text-align:left; padding: 4pt 6pt; border: 0.5pt solid #000; vertical-align: top; }
  .schedule th { width: 34%; font-weight: bold; background: #f7f7f7; }
  .schedule td { white-space: normal; }
  .flow { margin: 8pt 0 12pt; font-size: 10.5pt; line-height: 1.5; }
  .flow .node { display:inline-block; border: 0.5pt solid #000; padding: 3pt 6pt; margin: 2pt 0; }
  .flow .arrow { display:inline-block; margin: 0 4pt; font-weight: bold; }
  .chapter { margin: 0 0 12pt; padding: 0 0 8pt; border-bottom: 0.5pt solid #999; }
  .chapter .sub { font-size: 10.5pt; margin: 0 0 6pt; font-style: italic; }
  ol, ul { margin: 4pt 0 10pt; padding-left: 22pt; }
  li { margin: 4pt 0; text-align: justify; }
  .muted { color: var(--muted); }
  footer { margin-top: 18pt; font-size: 9.5pt; border-top: 0.75pt solid #000; padding-top: 6pt; line-height: 1.45; }
  @media print {
    main { padding: 0; max-width: none; }
    .chapter { break-inside: avoid; }
  }
"""


def _format_boundaries_html(raw: Any) -> str:
    """Render N/E/S/W each on its own line (legal schedule style)."""
    if raw is None or raw == "":
        return ""
    if isinstance(raw, dict):
        lines = []
        for key, label in (
            ("north", "North"),
            ("east", "East"),
            ("south", "South"),
            ("west", "West"),
        ):
            val = raw.get(key)
            if val not in (None, ""):
                lines.append(f"{label}: {_esc(val)}")
        if lines:
            return "<br/>".join(lines)
        raw = raw.get("raw") or ""
    text = str(raw).strip()
    if not text:
        return ""
    # Split "North: …; East: …" or newline-separated
    import re
    parts = re.split(r"\s*;\s*|\n+", text)
    ordered: List[str] = []
    bucket = {"north": None, "east": None, "south": None, "west": None}
    for p in parts:
        p = p.strip()
        if not p:
            continue
        m = re.match(r"^(North|East|South|West)\s*:\s*(.+)$", p, re.I)
        if m:
            bucket[m.group(1).lower()] = f"{m.group(1).capitalize()}: {m.group(2).strip()}"
        else:
            ordered.append(_esc(p))
    for k in ("north", "east", "south", "west"):
        if bucket[k]:
            # already escaped pieces separately
            label, _, rest = bucket[k].partition(": ")
            ordered.append(f"{_esc(label)}: {_esc(rest)}")
    if not ordered:
        return _esc(text)
    return "<br/>".join(ordered)


def _schedule_table(sched: Dict[str, Any]) -> str:
    rows = [
        ("Flat / unit", sched.get("flat_no"), False),
        ("Floor", sched.get("floor"), False),
        ("Block", sched.get("block"), False),
        ("Apartment / building", sched.get("apartment_name"), False),
        ("Undivided share (UDS)", f"{sched.get('uds_sqft')} sq.ft" if sched.get("uds_sqft") not in (None, "") else None, False),
        ("Super built-up area", f"{sched.get('super_built_up_sqft')} sq.ft" if sched.get("super_built_up_sqft") not in (None, "") else None, False),
        ("Built-up area", f"{sched.get('built_up_sqft')} sq.ft" if sched.get("built_up_sqft") not in (None, "") else None, False),
        ("Carpet area", f"{sched.get('carpet_sqft')} sq.ft" if sched.get("carpet_sqft") not in (None, "") else None, False),
        ("Car parking", sched.get("car_parking"), False),
        ("Survey number(s)", sched.get("survey_number"), False),
        ("Street / locality", sched.get("street"), False),
        ("Village / ward", sched.get("village"), False),
        ("Boundaries", sched.get("boundaries"), True),
        ("Sub-Registrar", sched.get("sro_name"), False),
    ]
    cells = []
    for k, v, is_bounds in rows:
        if v in (None, "", "None"):
            continue
        td = _format_boundaries_html(v) if is_bounds else _esc(v)
        cells.append(f"<tr><th>{_esc(k)}</th><td>{td}</td></tr>")
    body = "".join(cells)
    prose = _paras(str(sched.get("schedule_prose") or ""))
    return f"{prose}<table class='schedule'>{body}</table>"


def _flowchart(flow: Dict[str, Any]) -> str:
    nodes = {str(n.get("id")): str(n.get("label") or n.get("id")) for n in (flow.get("nodes") or []) if isinstance(n, dict)}
    edges = [e for e in (flow.get("edges") or []) if isinstance(e, dict)]
    if not nodes:
        return "<p class='muted'>—</p>"
    # Render as a simple left-to-right chain using edge order when possible
    order: List[str] = []
    if edges:
        # Kahn-ish: start from nodes that are never a 'to'
        tos = {str(e.get("to")) for e in edges}
        starts = [i for i in nodes if i not in tos] or list(nodes.keys())[:1]
        seen = set()
        stack = list(starts)
        while stack:
            cur = stack.pop(0)
            if cur in seen:
                continue
            seen.add(cur)
            order.append(cur)
            for e in edges:
                if str(e.get("from")) == cur and str(e.get("to")) not in seen:
                    stack.append(str(e.get("to")))
        for i in nodes:
            if i not in seen:
                order.append(i)
    else:
        order = list(nodes.keys())

    parts: List[str] = []
    for idx, nid in enumerate(order):
        parts.append(f"<div class='node'>{_esc(nodes.get(nid, nid))}</div>")
        if idx < len(order) - 1:
            edge_lbl = ""
            for e in edges:
                if str(e.get("from")) == nid and str(e.get("to")) == order[idx + 1]:
                    edge_lbl = str(e.get("label") or "")
                    break
            arrow = f"<div class='arrow' title='{_esc(edge_lbl)}'>→</div>"
            parts.append(arrow)
    return "<div class='flow'>" + "".join(parts) + "</div>"


def _chapters_html(chapters: List[Dict[str, Any]]) -> str:
    blocks = []
    for ch in chapters:
        if not isinstance(ch, dict):
            continue
        blocks.append(
            "<section class='chapter'>"
            f"<h3>{_esc(ch.get('heading') or ch.get('document_id'))}</h3>"
            f"<div class='sub'>{_esc(ch.get('nature') or '')}"
            f"{(' · ' + _esc(ch.get('date'))) if ch.get('date') else ''}"
            f"{(' · ' + _esc(ch.get('parties_line'))) if ch.get('parties_line') else ''}</div>"
            f"{_paras(str(ch.get('narrative') or ''))}"
            "</section>"
        )
    return "".join(blocks) or "<p class='muted'>—</p>"


def _render_v2(opinion: Dict[str, Any], *, ref_no: str, generated: str, doc_line: str) -> str:
    heading = _esc(opinion.get("opinion_heading") or "Preliminary Title Opinion")
    label = _esc(opinion.get("bottom_line_label") or "")
    sched = opinion.get("property_schedule") if isinstance(opinion.get("property_schedule"), dict) else {}
    paras = opinion.get("opinion_paragraphs") or []
    opinion_html = "".join(_paras(str(p)) for p in paras)
    flow = opinion.get("title_flow") if isinstance(opinion.get("title_flow"), dict) else {}
    chapters = [c for c in (opinion.get("deed_chapters") or []) if isinstance(c, dict)]

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{heading}</title>
<style>{_css()}</style>
</head>
<body>
<main>
  <div class="letterhead">
    <div class="firm">Preliminary Title Check</div>
    <div class="doc-type">Memorandum of Title (AI-assisted)</div>
  </div>
  <h1>{heading}</h1>
  <div class="meta">Reference: {_esc(ref_no or 'PTSR')}<br/>Date: {_esc(generated)}{('<br/>' + _esc(doc_line)) if doc_line else ''}</div>
  <div class="badge">In brief: {label}</div>

  <h2>I. Subject property</h2>
  {_schedule_table(sched)}

  <h2>II. How title appears to derive</h2>
  {opinion_html}

  <h2>III. Flow of title</h2>
  {_flowchart(flow)}

  <h2>IV. Narration of title documents</h2>
  {_chapters_html(chapters)}

  <h2>V. Dealings after / beside the chain</h2>
  {_paras(str(opinion.get('subsequent_dealings_narrative') or ''))}

  <h2>VI. Mortgages and deposits on the subject property</h2>
  {_paras(str(opinion.get('encumbrances_narrative') or ''))}

  <h2>VII. Cautions</h2>
  {_bullets(opinion.get('cautions'))}

  <h2>VIII. What you should verify</h2>
  {_bullets(opinion.get('requisitions'), ordered=True)}

  <h2>IX. Disclaimer</h2>
  <p>We are not advocates. This report is AI-generated from encumbrance and deed extracts available in this
  brief. It is a <strong>preliminary title check</strong>, not a legal opinion. Obtain certified copies of each
  material document from the Sub-Registrar Office and have them verified before relying on title.</p>

  <footer>End of preliminary title check. Staff process notes omitted from this client copy.</footer>
</main>
</body>
</html>
"""


def _render_v1(opinion: Dict[str, Any], *, ref_no: str, generated: str) -> str:
    heading = _esc(opinion.get("opinion_heading") or "Preliminary Title Opinion")
    bottom = _esc(opinion.get("bottom_line_label") or opinion.get("bottom_line") or "")
    chain = [c for c in (opinion.get("chain_narrative") or []) if isinstance(c, dict)]
    chain_html = ""
    if chain:
        chain_html = "<ol class='chain'>" + "".join(
            f"<li><strong>{_esc(c.get('document_id'))}</strong> — {_esc(c.get('prose'))}</li>"
            for c in chain
        ) + "</ol>"
    else:
        chain_html = "<p class='muted'>—</p>"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{heading}</title>
<style>{_css()}</style>
</head>
<body>
<main>
  <div class="eyebrow">Preliminary Title Opinion</div>
  <h1>{heading}</h1>
  <div class="meta">Ref {_esc(ref_no or 'PTSR')} · {_esc(generated)}</div>
  <div class="badge">{bottom}</div>

  <h2>1. Property under opinion</h2>
  {_paras(str(opinion.get('property_description') or ''))}

  <h2>2. Opinion in brief</h2>
  {_paras(str(opinion.get('opinion_narrative') or ''))}

  <h2>3. Chain of title</h2>
  {chain_html}

  <h2>4. Encumbrances affecting this property</h2>
  {_paras(str(opinion.get('encumbrances_narrative') or ''))}

  <h2>5. Defects, gaps and cautions</h2>
  {_bullets(opinion.get('gaps_and_cautions'))}

  <h2>6. Requisitions</h2>
  {_bullets(opinion.get('requisitions'), ordered=True)}

  <h2>7. Closing</h2>
  <p>This is a preliminary opinion prepared from the official records and extracts available for this matter.
  It is not a substitute for final advice on original documents by the instructing advocate, and it does not
  certify absolute clear title.</p>

  <footer>Customer letter · internal process notes omitted</footer>
</main>
</body>
</html>
"""


def render_advocate_opinion_html(
    opinion: Dict[str, Any],
    *,
    run_label: str = "",
    ref_no: str = "",
    doc_line: str = "",
) -> str:
    """Render customer HTML. ``run_label`` is ignored for v2 (never shown to client)."""
    generated = datetime.now().astimezone().strftime("%d-%m-%Y")
    ver = opinion.get("schema_version")
    if ver == "advocate_opinion_v2":
        # Prefer explicit doc_line; never print run folder paths
        return _render_v2(opinion, ref_no=ref_no, generated=generated, doc_line=doc_line)
    return _render_v1(opinion, ref_no=ref_no, generated=generated)
