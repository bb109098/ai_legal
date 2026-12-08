"""Render validated LLM reasoned-report JSON to a self-contained HTML file."""
from __future__ import annotations

import html
from datetime import datetime
from typing import Any, Dict, List, Optional


def _esc(val: Any) -> str:
    return html.escape("" if val is None else str(val), quote=True)


def _list_html(items: Optional[List[Any]], ordered: bool = False) -> str:
    items = items or []
    if not items:
        return "<p class='muted'>None.</p>"
    tag = "ol" if ordered else "ul"
    body = "".join(f"<li>{_esc(x if not isinstance(x, dict) else x)}</li>" for x in items)
    # dict items handled by callers with custom formatters
    if items and isinstance(items[0], dict):
        return ""
    return f"<{tag}>{body}</{tag}>"


def _docs_table(rows: List[Dict[str, Any]], cols: List[tuple]) -> str:
    if not rows:
        return "<p class='muted'>None.</p>"
    head = "".join(f"<th>{_esc(label)}</th>" for _, label in cols)
    body_rows = []
    for r in rows:
        tds = "".join(f"<td>{_esc(r.get(key))}</td>" for key, _ in cols)
        body_rows.append(f"<tr>{tds}</tr>")
    return f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(body_rows)}</tbody></table>"


def render_llm_reasoned_report_html(
    report: Dict[str, Any],
    *,
    run_label: str = "",
    target_doc: str = "",
) -> str:
    risk = _esc(report.get("overall_title_risk"))
    opinion = _esc(report.get("executive_opinion")).replace("\n", "<br>")
    title = target_doc or "Target property"
    generated = datetime.now().astimezone().strftime("%d-%m-%Y %H:%M")

    chain_html = _docs_table(
        [r for r in (report.get("title_chain") or []) if isinstance(r, dict)],
        [("document_id", "Document"), ("role", "Role"), ("note", "Note")],
    )
    kept_html = _docs_table(
        [r for r in (report.get("related_documents_kept") or []) if isinstance(r, dict)],
        [("document_id", "Document"), ("why_related", "Why related")],
    )
    removed_html = _docs_table(
        [r for r in (report.get("documents_removed_as_unrelated") or []) if isinstance(r, dict)],
        [("document_id", "Document"), ("python_hint", "Python hint"), ("why_removed", "Why removed")],
    )
    enc_html = _docs_table(
        [r for r in (report.get("material_encumbrances") or []) if isinstance(r, dict)],
        [("document_id", "Document"), ("status", "Status"), ("summary", "Summary")],
    )

    def bullets(key: str, ordered: bool = False) -> str:
        items = [x for x in (report.get(key) or []) if str(x).strip()]
        if not items:
            return "<p class='muted'>None.</p>"
        tag = "ol" if ordered else "ul"
        return f"<{tag}>" + "".join(f"<li>{_esc(x)}</li>" for x in items) + f"</{tag}>"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>LLM Reasoned Scrutiny — {_esc(title)}</title>
<style>
  :root {{ --ink:#1a1a1a; --muted:#5c5c5c; --line:#d8d2c8; --bg:#f7f4ef; --card:#fff; --accent:#245b4a; --warn:#8a4b12; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font:16px/1.55 Georgia, 'Times New Roman', serif; color:var(--ink); background:linear-gradient(180deg,#efe8dc,var(--bg)); }}
  main {{ max-width:920px; margin:0 auto; padding:2rem 1.25rem 3rem; }}
  header {{ margin-bottom:1.75rem; }}
  .eyebrow {{ font:12px/1.2 ui-sans-serif,system-ui,sans-serif; letter-spacing:.08em; text-transform:uppercase; color:var(--accent); }}
  h1 {{ font-size:1.85rem; margin:.35rem 0 .5rem; font-weight:600; }}
  h2 {{ font-size:1.15rem; margin:1.75rem 0 .6rem; color:var(--accent); }}
  .meta {{ color:var(--muted); font:13px/1.4 ui-sans-serif,system-ui,sans-serif; }}
  .badge {{ display:inline-block; margin-top:.6rem; padding:.35rem .7rem; border:1px solid var(--line); background:var(--card); font:12px/1 ui-sans-serif,system-ui,sans-serif; letter-spacing:.04em; }}
  .card {{ background:var(--card); border:1px solid var(--line); padding:1rem 1.1rem; margin:.75rem 0; }}
  table {{ width:100%; border-collapse:collapse; font-size:.95rem; }}
  th, td {{ border-bottom:1px solid var(--line); padding:.45rem .35rem; text-align:left; vertical-align:top; }}
  th {{ font:12px/1.2 ui-sans-serif,system-ui,sans-serif; text-transform:uppercase; letter-spacing:.04em; color:var(--muted); }}
  ul, ol {{ padding-left:1.2rem; }}
  li {{ margin:.35rem 0; }}
  .muted {{ color:var(--muted); }}
  footer {{ margin-top:2rem; font:12px/1.4 ui-sans-serif,system-ui,sans-serif; color:var(--muted); }}
</style>
</head>
<body>
<main>
  <header>
    <div class="eyebrow">LLM reasoned preliminary scrutiny</div>
    <h1>{_esc(title)}</h1>
    <div class="meta">Generated { _esc(generated) } · prompt { _esc(report.get('prompt_version')) } · { _esc(run_label) }</div>
    <div class="badge">Risk: {risk}</div>
  </header>

  <section class="card">
    <h2>Executive opinion</h2>
    <p>{opinion}</p>
  </section>

  <section>
    <h2>Title chain</h2>
    {chain_html}
  </section>

  <section>
    <h2>Related documents kept</h2>
    {kept_html}
  </section>

  <section>
    <h2>Documents removed as unrelated</h2>
    {removed_html}
  </section>

  <section>
    <h2>Material encumbrances</h2>
    {enc_html}
  </section>

  <section>
    <h2>Observations</h2>
    {bullets('observations')}
  </section>

  <section>
    <h2>Requisitions</h2>
    {bullets('requisitions', ordered=True)}
  </section>

  <section>
    <h2>Disagreements with Python</h2>
    {bullets('disagreements_with_python')}
  </section>

  <section>
    <h2>Cannot determine</h2>
    {bullets('cannot_determine')}
  </section>

  <section>
    <h2>Citations used</h2>
    {bullets('citations_used')}
  </section>

  <footer>
    This LLM reasoned report is an experimental second opinion. It does not replace the Python scrutiny
    report or advice from an advocate. Evidence was limited to the filtered review pack for this run.
  </footer>
</main>
</body>
</html>
"""
