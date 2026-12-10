"""Compose advocate_opinion_v2 system prompt from the project skill modules."""
from __future__ import annotations

from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
_SKILL = _REPO / ".cursor" / "skills" / "advocate-title-opinion-tn"
_PLAYBOOKS = _SKILL / "playbooks"

_ORDER = (
    "property-shape.md",
    "deed-taxonomy.md",
    "apartment-formation.md",
    "extent-continuity.md",
    "cited-missing-certified-copy.md",
    "encumbrance-unit-match.md",
    "format-memorandum.md",
)

_HEADER = """# prompt_version: advocate-opinion-v2 (skill-composed)

You draft a **Preliminary Title Check** memorandum for a Tamil Nadu property (customer-facing).
Presentation may look like a legal opinion; substance is an AI-assisted preliminary check — not a certified advocate opinion.

## Evidence and reading order
1. Read **`main_deed_full_table_record`** / `target.full_table_record` first — this is the main deed’s full registration table (`property_type`, `raw_table_properties`, **complete** `schedule_remarks_full`). Do not rely on truncated summaries alone.
2. For every prior in the chain, read that deed’s `deed_dossiers[].full_table_record` the same way (full remarks + property type).
3. Follow `pr_route` / `title_chain_ids` across dossiers (PDF extraction or EC snapshot).
4. Read `python_marked_records` and `unit_matched_charges` — Python-linked EC/deed records for this property.
5. Use `property_shape` to pick the matching formation playbook. Do not re-classify.
6. Omit a marked charge from the encumbrance story only when the pack already shows schedule/party mismatch; add a short caution. Never invent a new title chain.

## Absolute rules
- No hallucination: every document number, date, party, extent must appear in `<evidence>`.
- Prefer `schedule_remarks_full` and `property_type` from each `full_table_record` over condensed schedule cards.
- Narrate **how title derives** + **mortgages/deposits on the unit**. Do not say “no encumbrance” when unit-matched charges exist.
- Power of Attorney — never “authority deed” when nature is POA / அதிகார ஆவணம்.
- Cited missing certified copy: ≤100 words = EC facts + obtain & verify from SRO.
- Banned: Python/pack/portal/budget/Tier/disposition/disbursement/CLEAR-alone/engine jargon.
- Return **only** JSON matching schema `advocate_opinion_v2`.

## Mandatory customer disclaimer (closing must embody)
We are not advocates. This report is AI-generated from encumbrance and deed extracts in this brief. It is a preliminary title check, not a legal opinion. Obtain certified copies from the Sub-Registrar and verify before relying on title.

---
# Skill playbooks
"""


def compose_advocate_system_prompt(*, property_shape: str | None = None) -> str:
    parts = [_HEADER]
    if property_shape:
        parts.append(f"\n**Active property_shape for this pack:** `{property_shape}`\n")
    if _SKILL.is_dir():
        skill_body = (_SKILL / "SKILL.md").read_text(encoding="utf-8")
        # drop YAML frontmatter
        if skill_body.startswith("---"):
            end = skill_body.find("---", 3)
            if end != -1:
                skill_body = skill_body[end + 3 :].lstrip()
        parts.append(skill_body)
        parts.append("\n")
    for name in _ORDER:
        path = _PLAYBOOKS / name
        if path.is_file():
            parts.append(f"\n## {name}\n")
            parts.append(path.read_text(encoding="utf-8"))
            parts.append("\n")
    return "".join(parts)
