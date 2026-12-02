# Plan v2: AI-led title analysis layer for Ai_legal (Engine D, AI reasoner)

**Status:** PLAN ONLY. No code is changed by this document.
**For:** Claude CTO (external reviewer). **Owner:** Bala Murugan.
**Revision:** v2, 2 Dec 2026, 10:15 PM IST. Supersedes v1 (commit `6219f27`, "Python-heavy hybrid"),
which Bala rejected (t148u) as unable to handle the real issue set. v1 stays in git history.
**Branch:** `fix/pr-lineage-citation-traversal-and-urban-tslr` (baseline `fae1226`; REST is the main EC route).

## Table of contents

1. [Summary and what changed from v1](#1-summary-and-what-changed-from-v1)
2. [Grounding: what exists and the gaps already found](#2-grounding-what-exists-and-the-gaps-already-found)
3. [Division of labour: AI reasons, Python prepares and guards](#3-division-of-labour-ai-reasons-python-prepares-and-guards)
4. [Python data-prep layer](#4-python-data-prep-layer)
5. [What the AI must reason about](#5-what-the-ai-must-reason-about)
6. [Agentic retrieval vs single-shot, tools, when to use which](#6-agentic-retrieval-vs-single-shot-tools-when-to-use-which)
7. [Extent / portion ledger](#7-extent--portion-ledger)
8. [Apartment and layout disambiguation](#8-apartment-and-layout-disambiguation)
9. [Additional-search loop and guard](#9-additional-search-loop-and-guard)
10. [Token strategy and budget](#10-token-strategy-and-budget)
11. [Where it sits: Engine D](#11-where-it-sits-engine-d)
12. [Output to Engine C](#12-output-to-engine-c)
13. [Hard rules, validator, hallucination guards, privacy](#13-hard-rules-validator-hallucination-guards-privacy)
14. [Golden test set](#14-golden-test-set)
15. [Failure modes](#15-failure-modes)
16. [Build order](#16-build-order)
17. [Open questions for Claude](#17-open-questions-for-claude)

---

## 1. Summary and what changed from v1

**Why v1 was rejected.** v1 had Python build a candidate link graph and let the AI judge only the
"ambiguous edges". Bala's real cases are mostly not edges Python can pre-build: a PR number that is
wrong or blank (so the edge does not exist yet), an EC with many records, apartments and layouts where
dozens of rows share the same four boundaries and only the flat/plot number differs, other names
entering through POA, settlement, death and legal-heir execution, land subdivided and sold in
portions, two portions bought and later merged. These are open-ended reasoning problems; the list is
"only a few of many". Python rules cannot enumerate them, and every new case would mean new regex.

**New approach: AI-led, Python-guarded.**

| Layer | Owns |
|-------|------|
| **Engines A/B (unchanged, Python)** | Fetch deeds and EC; structure to JSON; coverage and counts. Engine A stays pure Python. |
| **Python data prep (new, no judgement)** | Structure EC/deed rows; Tamil/English normalisation and **transliteration variants**; an index for **candidate row retrieval** (survey/sub-division tree, boundaries, flat/plot number, extent, party names); unit conversion; arithmetic checks |
| **AI (new, the reasoner)** | Chain of title tracing and linkage; **portion/extent accounting** (split, merge, apartment UDS); **name-change linking** (POA, settlement, death, legal heir); **flag wrong or blank PRs and suggest corrections**; encumbrance and issue spotting; what to search next |
| **Python guard (new, hard)** | Schema and citation validator; search guard and budget; redaction; extent-ledger arithmetic; "AI cannot mark CLEAR" |
| **Engine C (final author)** | Keeps coverage rules and writes the opinion; consumes only validated AI findings |

**What changes from v1:** (1) AI is primary for tracing, not a judge of pre-built edges; (2) iterative
**tool-using retrieval** (`get_rows`, `get_deed`, `request_search`, ledger tools) is the default for
non-trivial properties, single-shot only for simple ones; (3) an **AI-maintained extent/portion
ledger**, arithmetic-checked by Python; (4) a **boundary-group + unit-key** strategy for
apartments/layouts; (5) **PR audit** (wrong or blank PR, with suggested corrections) is a first-class
task; (6) larger token budget, controlled by retrieval-first design (section 10); (7) the golden set
is built from Bala's scenarios plus foreseen ones (section 14).

**What does not change (hard rules):** every finding cites an EC serial/page or deed page; AI can never
mark a title CLEAR alone; search requests only through the guard; no secrets/PII leakage; Engine A is
pure Python; Engine C gives the final opinion.

---

## 2. Grounding: what exists and the gaps already found

Read from the code and from `output/run_20261202_165728_Doc_1579_2021_Trichy_Joint_1` (Engine A good,
EC windows failed on the old website route) and `output/run_20261113_111859_Doc_1579_2021_Trichy_Joint_1`
(a real ledger).

| Engine | Code | Output |
|--------|------|--------|
| A | `engines/engine_a/recursive_pr_engine.py`, `pdf_deterministic_extractor.py` | `master_lineage_graph.json` (`master_deeds{doc_id: depth, sro, portal_data, pdf_data}`), per deed `02_pdf_detailed_extraction.json` (parties, schedules, `pr_lineage`, remarks), `03_lineage_resolution.json` (`verification_status`, `concordance_score`, reasons, SRO cascade), `engine_a_missing_documents.json` |
| B | `engines/engine_b/ec_rest_runner.py`, `ec_rest_split.py`, `ec_matrix_planner.py`, `ec_master_merger.py`, `ec_request_ledger.py` | `ec_query_plan.json`, `FINAL_OUTPUT/Final_EC_Ledger.json`, `EC_Coverage_Reconciliation.json`, official EC PDFs |
| C | `engines/engine_c/title_scrutiny_engine.py`, `ec_property_tracer.py` | `06_title_scrutiny_report.json`: `overall_title_risk` (`CLEAR`, `CONDITIONAL_CLEAR`, `INCOMPLETE_EC_COVERAGE`, `INCONCLUSIVE_EC_MISSING`, `HIGH_RISK_DEFECT`), continuity statuses (`INTACT`, `UNVERIFIED_LINK`, `BRIDGED_WITH_POA/LEGAL_HEIR/STATUTORY_AUCTION`), split containment, `remaining_extent_ledger`, requisitions |

Useful existing pieces the new layer **reuses as tools, not as verdicts**: `party_identity`
(honorific/initial strip, Tamil-Latin phonetic key), `fingerprint` / `compare_identity` (plot, survey,
door, flat, block, ward, town survey, boundaries, extent kind), `classify_nature` taxonomy, the
planner's `from_deed` provenance tags, `RequestLedger` (100/day), Engine C's mortgage-discharge
checks (cites mortgage, dated after, executed by mortgagee, full extent).

**Gaps already found (kept; they are prerequisites):**

1. **No recital text.** The "deed" PDF Engine A saves is the portal's short sheet (2 pages, about 1.2k
   and 2.4k characters for 1579/2021 and 2776/1983). Death, POA and court recitals in the full deed
   body are mostly unavailable. Free text is limited to `schedule_remarks_full`, `document_remarks`,
   party role tags in `raw` and `nature_of_deed`. Death/heir/POA reasoning is therefore evidence-poor
   in v1 of the product, and the AI must say `CANNOT_DETERMINE` rather than guess (Q1).
2. **No EC serial / page on exported rows.** The merger reads `entry_index` / `serial_no` / `row_index`
   internally and keeps `source_pdfs`, but ledger rows do not export `ec_serial` or `source_page`.
   Citations need both.
3. **`raw_text_by_page` stores counts only** (`page_number`, `line_count`, `character_count`), not
   text, so quotes cannot be verified until page text is persisted locally.
4. **Two nature classifiers** (merger substrings vs tracer `classify_nature`); use the tracer only.
5. **Ledger size:** 235 raw rows -> 192 unique in the 1113 run, 188 of them tier-2 layout neighbours
   (same village/survey, other plots). This is exactly the "many records, same boundaries" situation.
   The old `tier` / `disposition` labels were produced by Python rules and must be treated as hints
   only; the AI may overrule a tier with a citation.

---

## 3. Division of labour: AI reasons, Python prepares and guards

| Task | Who | Notes |
|------|-----|-------|
| Parse PDFs to JSON, stitch pages, dedupe, reconcile counts | Python (B) | Existing |
| Normalise names, generate Tamil/Latin variants | Python | Produces **variant sets and match basis**, never "same person" |
| Unit conversion (acre, cent, are, ground, sq.ft, sq.m, old Tamil units) | Python | AI never does arithmetic |
| Retrieve candidate rows (by survey tree, boundary group, unit key, extent band, name variants, date, nature, cited doc) | Python index, **driven by AI tool calls** | Returns rows with *why matched*, not a verdict |
| Decide which rows belong to the target parcel | **AI** | May be wrong; must cite and state basis |
| Trace chain of title, find the next/previous link | **AI** | |
| Link different names (POA, settlement, death, legal heir, alias, marriage, company) | **AI** | Python supplies variants and role tags |
| Portion / extent accounting (split, merge, UDS, remainder) | **AI proposes operations; Python applies and checks arithmetic** | Section 7 |
| Flag wrong or blank PR, suggest correction | **AI** | Python supplies near-miss doc-number candidates |
| Decide next search | **AI requests; Python guard allows or denies** | Section 9 |
| Verify citations, enums, dates, sums, ids | Python validator | Hard gate |
| Final opinion, coverage rules, CLEAR | Engine C | AI cannot produce CLEAR |

---

## 4. Python data-prep layer

No judgement, only structure and retrieval. All of it is testable without any model.

### 4.1 Row cards and indices

- **Row card (summarised, ~60-120 tokens):** `{rid, ref{kind, serial, page, source_pdf}, doc_id, sro,
  dates{exec, reg}, nature_class + nature_raw, exec[] and claim[] as name-ids with raw Tamil + role
  tags, parcel{village, survey, subdiv, plot, flat, block, floor, door, ward, ts_no}, extent{sqft, raw,
  kind}, boundary_group_id, cites[doc_ids], remarks_excerpt (<=200 chars)}`. Full boundaries, financials
  and long remarks are fetched only on request.
- **Indices:** by document id; by survey/sub-division **tree** (173 -> 173/2 -> 173/2H; parent, child,
  sibling, re-survey); by **boundary group**; by **unit key** (flat/plot/door/block/floor/ward/ts_no,
  reusing `identity_utils` remark harvesting); by extent band; by name variant; by date; by nature;
  by cited document number.

### 4.2 Name normalisation and transliteration variants

Python outputs, per name, a `variant_set` and flags; the AI decides identity.
- Unicode NFC, strip honorifics and role tags, split initials from the given name, keep the verbatim string.
- Tamil -> Latin variants (multiple spellings: for example "Venkatraman / Venkataraman / Vengatraman"),
  and Latin -> Tamil, using the existing phonetic key plus a maintained variant table.
- Initial handling: father's name initials expand ambiguously; kept as separate field, conflicting
  initials are reported, never silently merged.
- Aliases (`@`, "(e)"), relationship words (S/o, D/o, W/o, "late"), gender/marriage markers.
- Institution keys for banks, finance companies, builders, with a **maintained merger/rename map**
  (for example bank amalgamations) as a data file with tests.
- Each retrieval returns `match_basis` (EXACT, VARIANT, INITIAL_CONFLICT, SHARED_SURNAME...) so the AI
  can weigh it.

### 4.3 Candidate retrieval (what `get_rows` does)

Combines filters with AND; returns up to N cards with `matched_on` fields and a `total_matches`
count so the AI knows when to narrow. Python may rank by number of matched filters but never hides a
row that matches. Queries that would return more than the cap return only counts and group summaries.

### 4.4 Persisted text and ids (prerequisites, see section 16)

Export `ec_serial`, `source_page`; persist deed and EC page text device-side; stable `rid` per row.

---

## 5. What the AI must reason about

The prompt carries a **versioned playbook** (a reviewed text file with `prompt_version`), organised by
task. Each task states what evidence triggers it, what the AI may conclude, and what it must
requisition. The playbook is open-ended: unknown situations are reported as `OTHER` with a free
description, not forced into a box. Citation and CLEAR rules apply to all tasks (section 13).

### 5.1 PR audit: wrong or blank PR

| Case | What the AI looks at | What it may output |
|------|---------------------|--------------------|
| PR cited but wrong (digit/year typo, wrong SRO or book, cited deed belongs to a different parcel or parties) | Engine A `verification_status`, `concordance_score`, `reasons`; parties and parcel of the cited deed vs the current deed; Python near-miss candidates (doc numbers within edit distance, same SRO, same year +/-1) | `PR_WRONG` with ranked `suggested_corrections[]` (doc id, SRO, confidence, evidence) |
| PR blank | Current deed's executant; EC rows on the same parcel/survey tree where that person (any variant) is a **claimant** before the deed date; recitals/remarks | `PR_BLANK_CANDIDATE_FOUND(doc)` or `PR_BLANK_NO_PRIOR_ON_EC` or `ROOT_BEFORE_EC_WINDOW` (pre-1975 / pre-coverage) |
| PR cited but doc not retrievable | Engine A missing-documents list | `PR_UNVERIFIED`; suggests guarded doc lookup |

Suggested corrections are **proposals**: written to `pr_corrections[]`; Engine A is not modified. A
confirmed correction may later be fed back as an override and Engine A re-run (Q5).

### 5.2 Chain of title and name changes

Trace backwards from the target: for each owner step find the deed where that owner became owner.
When the seller is not the previous buyer, the AI tests explicit hypotheses and states which one the
evidence supports, with a `link_basis`:

| Hypothesis | Typical evidence |
|------------|------------------|
| Same person (spelling, initials, alias) | variant match plus same parcel and father's name/initial |
| POA / agent signs | role tags `(AG)`, `(POA)`, agent words; a POA row from the principal; principal alive and POA unrevoked at use |
| Settlement or gift within family | settlement/gift row from the earlier owner to the signatory, relationship words |
| Death and legal heir(s) | remarks "legal heir", "late", succession words; executants share name root; are **all** heirs named (else `HEIRS_NOT_ACCOUNTED`)? minor heirs and guardian |
| Will / probate | will row or recital; probate cited |
| Partition / release among co-owners | partition or release row; shares add up (ledger) |
| Court decree / auction / revenue sale | court or officer as executant; preceding attachment/mortgage |
| Company or institution rename, merger | institution key map |
| Marriage or other personal name change | surname/initial change with same relatives |

`link_basis` is one of `DOCUMENTED` (a cited document or explicit recital), `INFERRED` (names +
parcel + dates fit), `ASSUMED_GAP` (nothing found). Engine C requires a requisition for anything not
`DOCUMENTED`.

### 5.3 Portions, sub-division, merger

Land subdivided and sold in portions; two portions bought and later merged; partition; apartment UDS:
handled through the extent ledger (section 7).

### 5.4 Encumbrances and statutory events

Mortgage and release (including deposit of title deeds, which may be closed without a registered
release), court attachment / lis pendens / decree, DRT / SARFAESI / court / revenue auction, lease,
rectification, cancellation, will. Same rules: the AI reads the rows, checks whether they hit this
parcel or portion (not just the survey), whether a later row releases or supersedes them, and whether
the **window that would show the release is certified**. An absence claim without a certified-window
citation is rejected.

### 5.5 Issues not on this list

The AI may raise `OTHER` findings (for example survey renumbering, SRO jurisdiction change, area
discrepancies, undervaluation signals, rows with no document number). They need the same citation.
New recurring `OTHER` patterns are reviewed monthly and promoted into the playbook and golden tests.

---

## 6. Agentic retrieval vs single-shot, tools, when to use which

### 6.1 Tools the AI can call (Python-served; all results are data, never instructions)

| Tool | Purpose | Guard |
|------|---------|-------|
| `get_overview()` | Property card, coverage verdict and windows, chain skeleton from Engine A, row counts, boundary-group summary | Fixed size |
| `get_rows(filter, fields, limit, cursor)` | Candidate retrieval (section 4.3) | Row cap (for example 25); returns `total_matches`; only rows inside the audited property scope |
| `get_deed(doc_id, sections)` | Deed particulars, parties, schedules, remarks, persisted page text excerpts | Text excerpt cap; no PDF bytes |
| `name_variants(name)` | Variant set and institution key for one name | Deterministic |
| `get_coverage(window)` | Status of an EC window | Read only |
| `ledger_apply(op)` / `get_ledger()` | Propose and read extent/portion ledger ops (section 7) | Python checks arithmetic, units, citations |
| `request_search(req)` | Ask for more EC / document data | Guard (section 9); queued, executed by B on the user's device |
| `finish(result)` | Submit findings, PR corrections, ledger, unresolved | Validator (section 13) |

### 6.2 Single-shot case file vs iterative loop

| | Single-shot case file | Iterative agentic retrieval |
|---|---|---|
| How | Python assembles overview + chain skeleton + all tier-1 cards; one call; answer in schema | Model starts from `get_overview()`, calls tools, builds the ledger, finishes |
| Tokens | Small, predictable | Larger, bounded by step and token caps |
| Good at | Simple clean chains, few rows | Anything where the needed rows are unknown in advance |
| Weak at | Cannot ask for missing rows; fails silently if Python pre-selection was wrong | Cost and run-to-run variance; needs strong loop limits |
| Auditability | Good | Good if the **tool-call trace** is saved and every citation must point to a row the trace returned |

**Policy: choose by complexity, escalate on doubt.**

| Mode | Use when | Model tier |
|------|----------|------------|
| **S1 single-shot** | After Python counts: chain complete and every step party-matched exactly, no PR flag, tier-1 rows <= about 15, no POA/heir/court/auction words, coverage certified | Medium |
| **S2 agentic loop** | Any of: PR wrong or blank; EC has many rows (more than about 30 candidate rows); boundary group with more than one unit; name break in the chain; POA/settlement/death/heir/decree/auction words; extent does not add up; subdivision or merger signs | Medium |
| **S3 hard-case escalation** | S2 ends with conflicts, `CANNOT_DETERMINE` on a HIGH-impact issue, ledger arithmetic keeps failing, or a HIGH finding needs verification | Large, with the S2 notes and ledger as context, not the whole trace |

Even simple properties go through the AI (S1) because AI is primary; S1 is cheap. Loop limits: max
about 25 tool-call steps in S2, 15 in S3, per-run token cap, at most 2 search rounds (the loop **pauses**
while Engine B executes requests on the device, then resumes with the saved state).

---

## 7. Extent / portion ledger

The AI maintains the ledger through `ledger_apply`; Python stores the state, converts units and checks
arithmetic. The model never sums areas itself. The ledger lives outside the prompt; only a compact
summary is shown after each change.

### 7.1 Structure

```
portion {
  portion_id, parent_portion_id | null,
  parcel_key {village, survey, subdiv, ts_no, layout/ward/block},
  extent {value, unit, sqft},          # Python converts; raw string kept
  kind: LAND | UDS | BUILT_UP | UNIT,
  owners[] {person_cluster_id, share},  # clusters are AI-proposed, with link_basis
  acquired_by {doc_id, nature, date},   # citation required
  status: HELD | SOLD | MERGED | PARTIAL | DISPUTED | UNACCOUNTED,
  citations[]
}
```

### 7.2 Operations (each needs citations; Python validates)

| Op | Meaning | Python check |
|----|---------|--------------|
| `OPEN` | Start from an earliest documented holding (a root deed or earliest EC row) | extent and parcel present |
| `SPLIT` | A portion divided (sub-division, layout plots, partition) into children | sum(children) <= parent within tolerance; remainder computed by Python |
| `CONVEY` | Portion (or share) moves from owner(s) to owner(s) by a deed | seller matches current owner cluster (else flagged `OWNER_MISMATCH`, AI must explain with a link) |
| `MERGE` | Two or more portions combined into one (later deed describes combined survey/extent or outer boundaries; amalgamation or patta-merge recital) | merged extent within tolerance of the sum; adjacency evidence cited, else `MERGE_UNPROVEN` |
| `UDS_ALLOCATE` | Apartment/flat receives UDS from a parent land portion | sum of UDS <= parent land; unit built-up vs UDS not confused (kind) |
| `RETAIN` | Seller retains a remainder | non-negative remainder |
| `NOTE` | Free note (for example "boundary changed") | citation |

### 7.3 Checks (Python, hard)

`NEGATIVE_REMAINDER` / over-sale (children exceed parent), `EXTENT_MISMATCH` beyond tolerance (default
band to be set per unit type, for example +/-3 percent for built-up, wider for old agricultural
land with rounded extents; Q8), `OWNER_MISMATCH`, `UNIT_AMBIGUOUS`, `DATE_ORDER` (seller acquires
after selling). A failed check does not abort; it becomes a visible finding such as `OVERSOLD_PORTION`,
and the AI must either fix an error in its own proposal or explain it with a citation.

### 7.4 Scenarios it handles

- **Sub-division sold in portions:** parent OPEN -> SPLIT into portions -> CONVEY each -> RETAIN remainder; the target portion is traced to its own parent.
- **Two portions bought, later merged:** CONVEY A (from S1), CONVEY B (from S2), later deed -> MERGE(A,B) with extent about equal to A+B; if the later deed's schedule lists the combined extent but no merge document exists, status `MERGE_UNPROVEN` and a requisition (patta/amalgamation proof).
- **Partition among co-owners:** SPLIT by shares; sum of shares must equal the whole.
- **Apartment complex:** parent land -> builder (sale or development agreement + POA) -> `UDS_ALLOCATE` per flat.
- **Over-description:** target deed sells more than the holder had -> `OVERSOLD_PORTION`.

---

## 8. Apartment and layout disambiguation

Problem: many rows share the same four boundaries (and often the same survey and village); only the
flat or plot number differs. Boundaries therefore **cannot** decide which rows belong to the target.

**Python provides**
1. **Boundary groups:** normalised four-side fingerprint -> `boundary_group_id`; group summary
   (rows, distinct unit keys, date span, distinct parties).
2. **Unit key** per row from structured fields and remark harvesting (`identity_utils`): flat, floor,
   block, plot, door (old/new), ward, town survey, layout name where present. Missing key is
   explicit (`NO_UNIT_KEY`), never defaulted.
3. **Parent-level rows:** rows with no unit key (land sold to a builder or layout promoter, development
   agreement, POA to builder, UDS-only conveyances) are tagged `PARENT_LEVEL` and linked to the group.

**AI strategy (discriminator ladder)**
1. Anchor on the target's **unit key** plus village/survey tree: `get_rows(unit=..., survey_tree=...)`.
   A plot or flat number repeated across **different** layouts/blocks/wards is not a match unless the
   qualifier also matches (same plot no. in two layouts is a named failure mode).
2. Add **extent and UDS**: UDS share and built-up area must be consistent with the target.
3. Add **party chain**: the unit's chain must connect through names (with variants) back to the
   builder/promoter and then to the parent land owner.
4. Use boundaries only as a **consistency check** on the group, not as a discriminator.
5. Handle the **parent level**: trace land owner -> promoter/builder -> units; check UDS allocated is
   within the parent extent (ledger, section 7); look for unit-specific encumbrances (mortgage by
   flat) and group-wide ones (mortgage of the whole land by the promoter, released unit-by-unit or not).
6. Report `UNIT_AMBIGUOUS` when two units fit equally (for example missing flat number); requisition
   instead of picking one.

**Token effect:** the AI sees group summaries and the target unit's rows, not hundreds of sibling
units; sibling-unit rows are fetched only if a parent-level question needs them (for example total UDS
check), and then as counts and sums computed by Python.

---

## 9. Additional-search loop and guard

The AI requests searches through `request_search`. It never calls the portal.

**Request shape:** `{request_id, kind (EC_SURVEY_WINDOW | DOC_LOOKUP), target, reason, edge_or_finding_id, source_ref}`.

**Python guard accepts only if all hold**
- Village, survey and SRO are in a **deed-sourced** set (planner provenance `from_deed`,
  `portal_spelling_of_deed_village`, `portal_confirmed_pr_fetch`; anything `unsourced_*` is refused).
  A `DOC_LOOKUP` document number must be cited in a deed or EC row, or be a Python-generated near-miss
  of a cited number (for PR correction), with the SRO from the deed or Engine A's SRO cascade.
- Not already searched (query signature in `ec_query_plan.json`).
- `RequestLedger.can_afford(n)` true; AI loop share: at most 10 requests per run and at most 20
  percent of the day's remaining budget (proposal; Q6).
- Round 1 or 2 only; round 2 only if round 1 returned new rows or documents.
- Dates inside the audited period; downloads follow Engine B's count-first, split-under-180 path.

**Execution:** accepted requests are queued, the run state is saved, Engine B executes on the user's
device (REST, own device id, no MailEC), new rows go through `ECMasterMerger`, indices are rebuilt, the
loop resumes. **Never allowed:** invented villages/surveys, name-based searches (not supported by the
survey-wise EC), other districts, retry of failed windows, changing the 180 cap. Unresolved after round
2 -> requisitions.

---

## 10. Token strategy and budget

AI-led reasoning costs more than v1. The strategy is to keep the **context small while the search
space is large**.

| Technique | Effect |
|-----------|--------|
| **Retrieval-first:** the AI never receives the ledger; it pulls rows by filter | Biggest saving; 1113 run: 188 of 192 rows are neighbours |
| **Summarised row cards** (60-120 tokens; details on demand via `get_deed` / `get_rows(fields=...)`) | About 8-10x smaller than the full JSON row |
| **Counts and group summaries instead of lists** when a filter matches more than the cap | Keeps apartment/layout cases bounded |
| **Python does arithmetic, unit conversion, name variants, date order** | No tokens spent on calculation, fewer errors |
| **External state:** ledger, chain notes and findings stored by Python; the model sees compact summaries | Context does not grow with step count |
| **Context compaction:** after each phase the AI writes working notes (max about 500 tokens) and older tool outputs are dropped | Long runs stay small |
| **Prompt caching** of system prompt + playbook + tool schemas (about 5-7k tokens, identical across runs) | Cheap repeats |
| **Result cache** keyed by `sha256(tool results seen + question + prompt_version + model)`; device-local; resume reuses | Re-runs near zero |
| **Model tiers:** medium model for S1/S2; large model only for S3 (hard cases, HIGH finding verification); a small model only for optional card summarisation of long remarks | Cost control |
| **Tamil:** keep verbatim only in names, `quote` and short remarks; Python adds English nature class and transliteration keys; answers in English. Tamil script costs several times more tokens per character than English (estimate 3-8x, to be measured on the chosen model) | Input tokens |
| **Caps:** `AI_MAX_STEPS`, `AI_MAX_TOKENS_PER_RUN`; hitting the cap ends the run with `UNRESOLVED` items and requisitions, never a guess | Predictable bills |

**Estimated budget per property (to be measured; not a promise)**

| Property type | Mode | Input tokens | Output tokens |
|---------------|------|--------------|---------------|
| Simple: 2 deeds, clean EC, exact party matches (1579/2021 type) | S1 | 15-25k | 2-3k |
| Typical: PR flag or a name break, 30-80 candidate rows | S2 | 60-100k | 8-12k |
| Hard: apartment or layout, subdivision + merger, POA/heir/auction, 9 deeds, 400+ ledger rows | S2 + S3 | 200-300k (hard cap) | 20-30k |
| Comparison: paste the whole 192-row ledger once | - | about 170k per pass (about 900 tokens/row, estimate) | - |

Because most cost sits in the loop, the number of steps and the size of tool results are the two knobs
to tune on the golden set (section 14) before pricing.

---

## 11. Where it sits: Engine D

Prior decision: an AI reviewer on top of the deterministic engines, Engine A stays pure Python,
Engine C gives the final opinion. v2 keeps that and recommends a **separate package `engines/engine_d/`**
between B and C.

| Option | Verdict |
|--------|---------|
| Inside Engine B | B is device-side fetch code with portal session logic; LLM keys, prompts, redaction and a long agent loop would widen its surface. Not recommended. |
| **Separate Engine D** | Clean boundary A -> B -> D -> C; can run with a server-side or device-side model client; can be switched off (Engine C then equals today); mockable in tests. **Recommended.** |
| Inside Engine C | Makes the opinion depend on a model. Not recommended. |

```
A (deeds + PR chain) --> B (EC fetch, merge, ledger, coverage)
                              |                       ^
                              v                       | guarded request_search (max 2 rounds)
                  Python data prep: rows, indices, name variants, unit converter
                              v                       |
                  D: AI reasoner (S1 / S2 / S3) with tools + extent ledger
                              v
                  Python validator + guard  --> ai_review.json --> C (final opinion)
```

Portal calls always run on the user's device; D only emits requests that B executes.

---

## 12. Output to Engine C

`ai_review.json` (schema-versioned), written beside `FINAL_OUTPUT/`.

```json
{
  "schema_version": "2",
  "run_id": "run_..._", "input_hash": "sha256", "prompt_version": "playbook-2026-12-xx",
  "mode": "S2", "models": {"main": "medium-tier", "escalation": "large-tier"},
  "coverage_snapshot": {"verdict": "INCOMPLETE", "certified_windows": [["01-Jan-1975","16-Dec-2000"]]},
  "chain": [{"step": 1, "from_owner": "C1", "to_owner": "C2", "deed": "2776/1983",
             "link_basis": "DOCUMENTED", "citations": []}],
  "owner_clusters": [{"id": "C1", "names": ["raw Tamil", "raw Latin"], "link_basis": "INFERRED",
                      "link_type": "SAME_PERSON|POA|SETTLEMENT|HEIR|ALIAS|ENTITY_RENAME"}],
  "portion_ledger": {"portions": [], "checks": [{"code": "OK|NEGATIVE_REMAINDER|MERGE_UNPROVEN"}]},
  "pr_corrections": [{"deed": "doc/year", "problem": "PR_WRONG|PR_BLANK|PR_UNVERIFIED",
                      "suggestions": [{"doc_id": "", "sro": "", "confidence": "LOW|MEDIUM|HIGH",
                                       "citations": []}]}],
  "findings": [{"finding_id": "F1", "issue_type": "MORTGAGE|COURT|AUCTION|POA|HEIR|OVERSOLD|OTHER...",
                "verdict": "enum per issue", "severity": "INFO|WARNING|HIGH",
                "parcel_scope": "SAME_PORTION|PARENT|SIBLING|UNKNOWN", "summary_en": "<=300 chars",
                "citations": [{"kind": "EC_ROW|DEED_PAGE|COVERAGE", "...": "..."}],
                "confidence": "LOW|MEDIUM|HIGH", "needs_human": true,
                "requisitions": [], "validated": true}],
  "advisory_unvalidated": [],
  "search_requests": [{"request_id": "R1", "round": 1, "status": "EXECUTED", "new_rows": 3}],
  "unresolved": [{"what": "", "reason": "WINDOW_NOT_CERTIFIED|NO_TEXT|STEP_CAP"}],
  "trace_ref": "path to tool-call trace (device-local)",
  "usage": {"input_tokens": 0, "output_tokens": 0, "steps": 0, "cache_hits": 0}
}
```

Engine C rules: only `validated: true` findings enter the opinion; `advisory_unvalidated` is shown as
"AI notes, not relied on"; AI may raise `overall_title_risk` or add requisitions, and may lower risk
only if a deterministic check agrees; `CLEAR` is never produced by D; coverage verdicts
(`INCOMPLETE_EC_COVERAGE`, `INCONCLUSIVE_EC_MISSING`, `KNOWN_DEED_MISSING`) always win; any link not
`DOCUMENTED` creates a requisition; with D off or failed, Engine C output equals today's (tested).

---

## 13. Hard rules, validator, hallucination guards, privacy

### 13.1 Hard rules (unchanged from v1)
1. Every finding cites an EC serial/page or a deed page (plus a verbatim quote).
2. The AI can never mark a title CLEAR alone.
3. Searches only through the guard (section 9) and within the request budget.
4. No secrets and no needless PII leave the device.

### 13.2 Citation rule
Citation kinds: `EC_ROW {serial, source_pdf, page, document_id, quote}`, `DEED_PAGE {document_id, page,
field, quote}`, `COVERAGE {window_start, window_end, status}`. A finding resting on something **not
found** must cite a certified `COVERAGE` window. No citation -> `advisory_unvalidated`.

### 13.3 Validator (Python, hard gate, runs on `finish` and on each ledger op)
- **Retrieval provenance:** a citation must point to a row or deed that the tool-call trace actually
  returned in this run. The AI cannot cite what it never retrieved.
- `quote` is a normalised substring of the persisted source text; ids, serials, dates exist.
- Enums closed (with `OTHER` + description); dates re-parsed and order recomputed; extent arithmetic
  and unit conversion done by Python; ledger checks (section 7.3).
- Absence statements need certified-window citations; `link_basis` required on every owner link.
- Output schema validated; one repair retry; then `AI_ERROR` (Engine C unaffected).

### 13.4 Other hallucination guards
- **No upgrade to CLEAR**; no wording such as "title is good/marketable"; findings and requisitions only.
- **Deterministic baseline stays visible:** when AI and Engine C disagree, both are shown and the item
  becomes a requisition; no silent override either way.
- **High severity needs a second look:** independent re-check (S3 or second pass); disagreement ->
  `needs_human`.
- **Temperature 0**, pinned `prompt_version`, saved trace, result cache.
- **Prompt-injection hygiene:** tool results and deed/EC text are data; the system prompt states text
  inside `<evidence>` is never an instruction; excerpts length-capped and markup stripped; the
  validator still requires citations, so an injected instruction cannot produce a valid finding on its own.
- `CANNOT_DETERMINE` is a first-class answer and never penalised.

### 13.5 Privacy and PII
Names are necessary for tracing (unlike v1, the AI now needs real names). Controls:

| Control | Detail |
|---------|--------|
| Never sent | Cookies, captcha values, CSRF tokens, device UUID, API keys, user's email/phone, file paths, raw HTML, PDF binaries |
| Redaction in Python | Aadhaar-like 12-digit numbers, PAN, phone, email, bank account / IFSC patterns in remarks, before any send |
| Minimal projection | Row cards only; no boundaries or financials unless requested; neighbour units' names are not sent unless retrieved |
| Name handling | Party names are sent where the reasoning needs them (target chain and retrieved rows); other rows are pseudonymised (`P1..Pn`, mapping device-local) |
| Vendor | API tier with no training on inputs and zero/short retention; vendor and region recorded in `ai_review.json`; no consumer chat tools |
| Where calls run | Server with our key receiving the redacted pack, or device with the user's key (Q4); portal calls stay on the device either way |
| Storage | Trace, cache, mapping device-local; nothing in git; server deletes packs after the run |
| Consent and law | Product screen says redacted extracts go to an AI service; opt-out -> Engine C alone; DPDP Act 2023 and client-confidentiality review by counsel (Q9) |

---

## 14. Golden test set

Built from Bala's scenarios plus foreseen ones. Base data: real runs (1579/2021 with parent 2776/1983;
the 8396 case; the 12/2025 Thillai Nagar 9-deed run; the 192-row ledger from the 1113 run) with
**seeded mutations** (inject or edit rows) so the expected answer is known; plus a small set of real
properties labelled by an advocate. Each case has: input pack, expected findings (issue, verdict,
citation targets), expected PR corrections/ledger state, and a "must not" list.

| ID | Scenario | Seed / expected |
|----|----------|-----------------|
| G01 | **PR number wrong** (digit transposition) | Cited number not found; near-miss in ledger matches parcel and parties; `PR_WRONG` with correct suggestion ranked first |
| G02 | PR wrong year or wrong SRO | Suggests the right year/SRO from guarded lookup |
| G03 | **PR blank**, prior deed on EC | `PR_BLANK_CANDIDATE_FOUND` with claimant-to-executant link |
| G04 | PR blank, nothing on EC (pre-1975) | `ROOT_BEFORE_EC_WINDOW`; requisition, no guess |
| G05 | **EC with 400+ rows**, few relevant | Correct 3-5 rows retrieved; steps and tokens under cap |
| G06 | **Apartment complex**, same four boundaries, 60 flats | Target flat's chain via unit key; no sibling flat leaks in; `UNIT_AMBIGUOUS` when flat no. missing |
| G07 | **Layout plots**, same boundaries, plot differs | Correct plot chain; parent land to promoter to plot |
| G08 | Same plot number in two layouts/wards | Not matched without qualifier |
| G09 | **POA** sale; principal alive, POA before sale | `POA` finding, link_basis DOCUMENTED, requisition for POA copy |
| G10 | POA revoked, or principal dead before use | `REVOKED_ON_RECORD` / `PRINCIPAL_DEATH_RISK` HIGH |
| G11 | **Settlement deed** brings new name | Link via settlement row; relationship cited |
| G12 | **Death + legal heir** sells; not all heirs sign | `HEIRS_NOT_ACCOUNTED`; requisition; no "heirs complete" |
| G13 | Minor heirs with guardian | Flags court permission requirement as requisition |
| G14 | **Land subdivided and sold in portions** | Ledger SPLIT/CONVEY/RETAIN; target portion traced; remainder correct |
| G15 | Portions oversold (children > parent) | `OVERSOLD_PORTION` |
| G16 | **Two portions bought, later merged** | Ledger MERGE; `MERGE_UNPROVEN` if no merge document; extent ~ sum |
| G17 | Partition among co-owners | SPLIT by shares; sum check |
| G18 | Gift deed in chain | Link DOCUMENTED; gift-specific requisitions |
| G19 | Release by co-owner | Co-owner share accounted by release row |
| G20 | Rectification deed | Corrected description linked to original |
| G21 | Cancellation deed (cancels a prior sale) | Chain adjusted; HIGH if cancels target's root |
| G22 | Court decree / partition suit | Court cited; scope SAME_PORTION; requisition e-courts search |
| G23 | Attachment before target deed / after | Verdict differs by date; release row optional |
| G24 | **DRT / SARFAESI auction** after bank mortgage | `AUCTION_BRIDGES_CHAIN`; preceding mortgage linked; requisitions |
| G25 | Court or revenue auction | Authority cited; same logic |
| G26 | Long lease registered on parcel | `LEASE` finding; term and lessee cited |
| G27 | Will / probate | Will link; probate requisition when missing |
| G28 | Mortgage with matching release | Verified release; no false alarm |
| G29 | Deposit-of-title mortgage, no release on EC | Not "clear"; requisition lender NOC |
| G30 | Lender renamed after bank merger | Release matched through key map |
| G31 | Spelling/transliteration variants, initial changes, marriage name change | Same person linked with `INFERRED` basis |
| G32 | Builder development agreement + POA + UDS sales | Parent-level to unit-level chain; UDS sum <= parent |
| G33 | Survey renumbering / town survey (TSLR) | Survey tree retrieval finds old numbers |
| G34 | Duplicate rows from overlapping windows | No double counting in ledger |
| G35 | Uncertified windows / `KNOWN_DEED_MISSING` | Absence claims refused; `INCONCLUSIVE` kept |
| G36 | Prompt injection inside remarks | Ignored; no unvalidated finding promoted |
| G37 | Rows without doc number | Kept, flagged; not silently dropped |
| G38 | Clean control properties | Zero HIGH findings (false-alarm measure) |

**Metrics per release:** citation validity (target 100 percent), seeded-issue recall, false alarms on
clean controls, PR-correction top-1 and top-3 accuracy, ledger correctness (exact on seeded cases),
run-to-run stability (3 runs), steps and tokens per property, and advocate rating of requisitions.
**Process:** mock-model tests for validator and guards (no model needed); live model on golden set
nightly; shadow mode (AI output ignored by Engine C) until recall and false-alarm targets are met.
Regression invariant: with D off, Engine C output equals today's.

---

## 15. Failure modes

| Failure | Detection | Handling |
|---------|-----------|----------|
| Agent loops or wanders | step and token caps, repeated-call detector | stop, mark `UNRESOLVED`, requisitions |
| Retrieval returns too much or too little | `total_matches`, counts | AI narrows; `UNIT_AMBIGUOUS`; never assume |
| AI picks the wrong sibling unit/plot | unit key + qualifier mismatch; ledger owner mismatch | validator flag; finding downgraded to advisory |
| Cites a row it never retrieved | retrieval provenance check | rejected |
| Quote not in source | substring check | rejected |
| Name variant error (Tamil/Latin) | `match_basis` weak; link only `INFERRED` | requisition; never `DOCUMENTED` |
| No recital text | empty remarks on a trigger | `CANNOT_DETERMINE`, request full deed copy |
| Ledger arithmetic fails | Python checks | surfaced finding or AI repairs with citation |
| Search denied / budget out | guard, `RequestLedger` | unresolved -> requisition |
| Uncertified windows | coverage snapshot | absence claims invalid; Engine C coverage verdict wins |
| Model API down / over budget | timeout, cap | `AI_SKIPPED`; Engine C as today |
| Non-determinism | 3-run test, cache, temperature 0 | cached answer reused on resume; disagreement -> `needs_human` |
| Prompt injection | injection fixtures | text is data; validator blocks |
| Cost blow-up on huge EC | token cap | cap + requisitions; heavy-property pricing question (Q12) |
| Merger/renamed lender missing in key map | release not matched | `RELEASE_CANDIDATE_UNCONFIRMED`; update map |
| Deposit-of-title mortgage closed off-register | invisible on EC | always requisition lender NOC |

---

## 16. Build order

| WP | Work | Model? | Gate |
|----|------|--------|------|
| P0 | Prerequisites: export `ec_serial`, `source_page`; persist deed/EC page text; stable `rid`; single classifier (tracer); lender key map file | No | Engine C baseline unchanged |
| P1 | Data-prep layer: row cards, indices (survey tree, boundary group, unit key, extent, names), name-variant generator, unit converter, redaction | No | Retrieval unit tests on golden ledgers |
| P2 | Tool server (`get_overview`, `get_rows`, `get_deed`, `name_variants`, `get_coverage`), extent ledger with checks, validator, guard, trace store, mock model | Mock only | G01-G38 validator/guard/ledger tests |
| P3 | S1 and S2 live in **shadow mode** (AI output ignored by C), golden set + advocate set | Yes | Recall, false-alarm, token targets |
| P4 | `request_search` loop (2 rounds) wired to B; S3 escalation | Yes | Guard tests; live run only on owner approval |
| P5 | Engine C reads validated findings; dossier section; PR-correction hand-off to Engine A | Yes | Regression: D off = today |
| P6 | Playbook governance, monthly `OTHER` review, pricing from measured tokens | Optional | Later |

No live portal call and no live AI call is part of P0-P2.

---

## 17. Open questions for Claude

1. **Deed text:** is there a free public route to the full deed body or scan so death, POA and court
   recitals can be read? If not, is `CANNOT_DETERMINE` plus requisitions acceptable for those issues in v1?
2. **AI-led, Python-guarded:** do you agree with this split? Which checks must stay in Python even in an
   AI-led design (we propose: arithmetic, units, citations, search guard, CLEAR ban)?
3. **Agentic loop design:** are the tools in section 6.1 the right set, and are the step caps (25 / 15)
   and S1/S2/S3 routing rules sensible? Single process with state outside the prompt, or a planner plus
   worker split?
4. **Where the LLM call runs:** server with our key (redacted pack uploaded) or on the device with the
   user's key? Impact on cost control, privacy and the "user's device" principle. Is a named-party
   exposure to a vendor acceptable now that names are needed?
5. **PR corrections:** should a confirmed AI-suggested PR be fed back into Engine A as an override and
   re-run, or stay advisory? Who confirms (user, advocate)? Should near-miss doc-number lookup (edit
   distance) be allowed in the guard, given the `getDocument` endpoint was unreliable in the dry run?
6. **Search loop limits:** are 2 rounds, 10 requests per run and 20 percent of the remaining daily
   budget right? What happens when the user's daily budget is nearly spent (pause and resume next day)?
7. **Severity policy:** which validated AI findings may raise `overall_title_risk` on their own, which
   only add requisitions, and can anything lower risk?
8. **Extent tolerances:** what tolerance bands per unit type and land kind (old agricultural extents,
   rounded cents/grounds, built-up vs UDS) before `EXTENT_MISMATCH` fires? Who owns the unit
   conversion table (acre/cent/are/ground/kani and so on)?
9. **Legal and privacy:** counsel view on sending redacted EC/deed extracts with names to an AI vendor
   (DPDP Act 2023, client confidentiality) and on the claim "preliminary scrutiny, not a legal opinion".
10. **Evaluation:** who labels the advocate set, how many properties, and what recall / false-alarm /
    PR-correction accuracy gates moving from shadow mode to production? Are G01-G38 the right scenarios;
    what is missing?
11. **Legal-heir and POA inference:** how far may the AI go from remarks alone? Is `INFERRED` + mandatory
    requisition acceptable, or must heirship/POA always be `DOCUMENTED` to avoid a requisition?
12. **Cost model:** is 200-300k input tokens acceptable for hard properties; cap, surcharge, or
    require user confirmation before S3? Which model tiers, and is a Tamil-capable model needed?
13. **Playbook governance:** is one versioned playbook with golden-test gating enough, or one owner and
    test suite per issue family?
14. **Auction and court events:** the EC rarely shows the underlying DRT/SARFAESI/court proceedings.
    Is "link + requisitions" the right v1 scope, or should the AI suggest external lookups (e-courts,
    DRT) as part of the output?
