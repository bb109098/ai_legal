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
    return """
  :root { --ink:#1b1b1b; --muted:#5a5a5a; --line:#d6d0c6; --paper:#fbfaf7; --accent:#1f4d3a; --chip:#eef4f0; }
  body { margin:0; font:16px/1.55 Georgia,'Times New Roman',serif; color:var(--ink); background:var(--paper); }
  main { max-width:860px; margin:0 auto; padding:2.25rem 1.25rem 3rem; }
  .eyebrow { font:12px/1.2 ui-sans-serif,system-ui,sans-serif; letter-spacing:.08em; text-transform:uppercase; color:var(--accent); }
  h1 { font-size:1.7rem; margin:.4rem 0 .35rem; font-weight:600; }
  h2 { font-size:1.08rem; margin:1.7rem 0 .55rem; color:var(--accent); border-bottom:1px solid var(--line); padding-bottom:.25rem; }
  h3 { font-size:1rem; margin:1.1rem 0 .35rem; font-weight:600; }
  .meta { color:var(--muted); font:13px/1.4 ui-sans-serif,system-ui,sans-serif; }
  .badge { display:inline-block; margin-top:.55rem; padding:.35rem .75rem; border:1px solid var(--line); background:var(--chip); font:13px/1.3 ui-sans-serif,system-ui,sans-serif; }
  .schedule { width:100%; border-collapse:collapse; margin:.4rem 0 1rem; font:14px/1.45 ui-sans-serif,system-ui,sans-serif; }
  .schedule th, .schedule td { text-align:left; padding:.4rem .5rem; border-bottom:1px solid var(--line); vertical-align:top; }
  .schedule th { width:32%; color:var(--muted); font-weight:600; }
  .flow { display:flex; flex-wrap:wrap; gap:.45rem; align-items:center; margin:.6rem 0 1rem; }
  .flow .node { border:1px solid var(--line); background:#fff; padding:.35rem .55rem; font:12px/1.3 ui-sans-serif,system-ui,sans-serif; max-width:11rem; }
  .flow .arrow { color:var(--accent); font:14px/1 ui-sans-serif,system-ui,sans-serif; }
  .chapter { margin:1rem 0 1.25rem; padding-bottom:.6rem; border-bottom:1px dashed var(--line); }
  .chapter .sub { color:var(--muted); font:13px/1.4 ui-sans-serif,system-ui,sans-serif; margin:.15rem 0 .5rem; }
  ol.req, ul { padding-left:1.2rem; }
  li { margin:.4rem 0; }
  .muted { color:var(--muted); }
  footer { margin-top:2rem; font:12px/1.45 ui-sans-serif,system-ui,sans-serif; color:var(--muted); border-top:1px solid var(--line); padding-top:.8rem; }
"""


def _schedule_table(sched: Dict[str, Any]) -> str:
    rows = [
        ("Flat / unit", sched.get("flat_no")),
        ("Floor", sched.get("floor")),
        ("Block", sched.get("block")),
        ("Apartment / building", sched.get("apartment_name")),
        ("Undivided share (UDS)", f"{sched.get('uds_sqft')} sq.ft" if sched.get("uds_sqft") not in (None, "") else None),
        ("Super built-up area", f"{sched.get('super_built_up_sqft')} sq.ft" if sched.get("super_built_up_sqft") not in (None, "") else None),
        ("Built-up area", f"{sched.get('built_up_sqft')} sq.ft" if sched.get("built_up_sqft") not in (None, "") else None),
        ("Carpet area", f"{sched.get('carpet_sqft')} sq.ft" if sched.get("carpet_sqft") not in (None, "") else None),
        ("Car parking", sched.get("car_parking")),
        ("Survey number(s)", sched.get("survey_number")),
        ("Street / locality", sched.get("street")),
        ("Village / ward", sched.get("village")),
        ("Boundaries", sched.get("boundaries")),
        ("Sub-Registrar", sched.get("sro_name")),
    ]
    body = "".join(
        f"<tr><th>{_esc(k)}</th><td>{_esc(v)}</td></tr>"
        for k, v in rows if v not in (None, "", "None")
    )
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
  <div class="eyebrow">Preliminary Title Opinion</div>
  <h1>{heading}</h1>
  <div class="meta">Ref {_esc(ref_no or 'PTSR')} · {_esc(generated)}{(' · ' + _esc(doc_line)) if doc_line else ''}</div>
  <div class="badge">{label}</div>

  <h2>1. Subject property</h2>
  {_schedule_table(sched)}

  <h2>2. Opinion</h2>
  {opinion_html}

  <h2>3. Title flow</h2>
  {_flowchart(flow)}

  <h2>4. Story of title</h2>
  {_chapters_html(chapters)}

  <h2>5. Subsequent dealings</h2>
  {_paras(str(opinion.get('subsequent_dealings_narrative') or ''))}

  <h2>6. Encumbrances affecting this property</h2>
  {_paras(str(opinion.get('encumbrances_narrative') or ''))}

  <h2>7. Cautions</h2>
  {_bullets(opinion.get('cautions'))}

  <h2>8. Requisitions</h2>
  {_bullets(opinion.get('requisitions'), ordered=True)}

  <h2>9. Closing</h2>
  <p>This is a preliminary opinion prepared from the official records and extracts available for this matter.
  It is not a substitute for final advice on original documents by the instructing advocate, and it does not
  certify absolute clear title.</p>

  <footer>Preliminary title opinion for the client / lending bank. Internal process notes omitted.</footer>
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
