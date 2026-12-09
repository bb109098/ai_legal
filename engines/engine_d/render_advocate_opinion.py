"""Render advocate_opinion_v1 JSON to customer letter HTML (strips internal_notes)."""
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


def render_advocate_opinion_html(
    opinion: Dict[str, Any],
    *,
    run_label: str = "",
    ref_no: str = "",
) -> str:
    generated = datetime.now().astimezone().strftime("%d-%m-%Y")
    heading = _esc(opinion.get("opinion_heading") or "Preliminary Title Opinion")
    bottom = _esc(opinion.get("bottom_line") or "")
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
<style>
  :root {{ --ink:#1b1b1b; --muted:#5a5a5a; --line:#d6d0c6; --paper:#fbfaf7; --accent:#1f4d3a; }}
  body {{ margin:0; font:16px/1.55 Georgia,'Times New Roman',serif; color:var(--ink); background:var(--paper); }}
  main {{ max-width:820px; margin:0 auto; padding:2.25rem 1.25rem 3rem; }}
  .eyebrow {{ font:12px/1.2 ui-sans-serif,system-ui,sans-serif; letter-spacing:.08em; text-transform:uppercase; color:var(--accent); }}
  h1 {{ font-size:1.7rem; margin:.4rem 0 .35rem; font-weight:600; }}
  h2 {{ font-size:1.05rem; margin:1.6rem 0 .5rem; color:var(--accent); border-bottom:1px solid var(--line); padding-bottom:.25rem; }}
  .meta {{ color:var(--muted); font:13px/1.4 ui-sans-serif,system-ui,sans-serif; }}
  .badge {{ display:inline-block; margin-top:.55rem; padding:.3rem .65rem; border:1px solid var(--line); font:12px/1 ui-sans-serif,system-ui,sans-serif; }}
  ol.chain, ol.req, ul {{ padding-left:1.2rem; }}
  li {{ margin:.35rem 0; }}
  .muted {{ color:var(--muted); }}
  footer {{ margin-top:2rem; font:12px/1.45 ui-sans-serif,system-ui,sans-serif; color:var(--muted); border-top:1px solid var(--line); padding-top:.8rem; }}
</style>
</head>
<body>
<main>
  <div class="eyebrow">Preliminary Title Opinion</div>
  <h1>{heading}</h1>
  <div class="meta">Ref {_esc(ref_no or 'PTSR')} · {_esc(generated)} · {_esc(run_label)}</div>
  <div class="badge">Bottom line: {bottom}</div>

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

  <footer>Customer letter · internal process notes omitted · {_esc(run_label)}</footer>
</main>
</body>
</html>
"""
