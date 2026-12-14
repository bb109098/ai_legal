---
name: advocate-title-opinion-tn
description: >-
  Draft a Tamil Nadu preliminary title check memorandum (customer HTML) from an
  Advocate Opinion Pack. Use when building or revising advocate_opinion_v2
  output, the pack composer, or golden letters. Narrative/labeling only — never
  invent facts or re-decide document relatedness. Customer voice = counsel
  reading deeds/EC; never expose internal process.
---

# Preliminary title check (TN) — memorandum voice

## Product line (customer-facing idea)

This is a **preliminary title check**, not a certified legal opinion. It may look like a legal memorandum. It narrates how title **appears** to derive from the target deed, the prior deeds in the brief, and the encumbrance extract, and it states unit-matched mortgages. It does **not** assure clear title. Certified copies must be obtained from the SRO and verified. We are not advocates; the report is AI-generated.

## Labour split (for builders — do not put this wording in the customer letter)

| Layer | Does | Does not |
|-------|------|----------|
| Pack / scrutiny | Fix chain order; supply full deed table records; list unit charges | Ask the model to invent relatedness |
| Skill + model | Narrate like counsel reading the extracts; counsel deed labels | Invent parties, extents, links, or charges; name internal tools |
| Validator | Reject invented facts, wrong verdict framing, process jargon | Call another model |

## Reading order for the model

1. Target deed **full table record** (property type + complete schedule remarks).  
2. Each prior deed in the brief’s title order the same way.  
3. Unit charges / related records listed for this property.  
4. If a listed charge’s schedule clearly does not match the subject unit **as already shown**, omit it from the encumbrance story and caution — do not build a new chain.  
5. Narrate derivation + unit mortgages; never bare “no encumbrance” when charges are listed.

## Output

JSON only: schema `advocate_opinion_v2`. Customer HTML strips `internal_notes` and `fetch_commands`.

## Playbooks

See `playbooks/` (composed by `compose_system_prompt.py`). Start with `chain-narration.md` for voice and failure modes.
