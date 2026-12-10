---
name: advocate-title-opinion-tn
description: >-
  Draft a Tamil Nadu preliminary title check memorandum (customer HTML) from an
  Advocate Opinion Pack. Use when building or revising advocate_opinion_v2
  output, the pack composer, or golden letters. Narrative/labeling only — never
  invent facts or re-decide document relatedness.
---

# Advocate title opinion (TN) — preliminary title check

## Product line (verbatim)

This is a **preliminary title check**, not a legal opinion. Presentation may look like a legal memorandum. We narrate how title appears to derive from the main deed, PR links, and Python-marked records, and we state unit-matched mortgages. We do **not** assure clear or fully covered title. Certified copies must be obtained from the SRO and verified. We are not advocates; the report is AI-generated.

## Hard split of labour

| Layer | Does | Does not |
|-------|------|----------|
| Engine C / pack | Classify `property_shape`; supply **full table records** (property_type + complete `schedule_remarks_full`) for main + each PR; marked records; unit charges | Ask the LLM “is this related?” or invent schedule text |
| Skill + LLM | Narrate; map natures to counsel labels (e.g. Power of Attorney); follow PR route from main deed | Invent parties, extents, links, or charges |
| Validator | Reject invented facts, wrong verdict framing, banned jargon | Call another LLM |

If classification is `mixed_or_unclassified`, use the generic conservative playbook and say so plainly.

## Reading order for the model

1. Full **main / target** deed dossier.  
2. Follow **PR / prior** links in that record and the pack’s `pr_route` / chain dossiers in order.  
3. Read every **`python_marked_records`** / `unit_matched_charges` entry.  
4. If a marked record’s schedule/parties clearly do not match the subject unit **as already shown in the pack**, omit it from the encumbrance story and add a short caution — do not build a new chain.  
5. Narrate title derivation + mortgages; never a bare “no encumbrance” when charges are in the pack.

## Output

JSON only: schema `advocate_opinion_v2`. Customer HTML strips `internal_notes` and `fetch_commands`.

## Playbooks (compose into system prompt)

See `playbooks/` in this skill. Pack builder loads them via `compose_system_prompt.py`.
