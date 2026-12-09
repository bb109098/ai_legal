# Plan v3 (DRAFT): AI-led title analysis layer for Ai_legal (Engine D, AI reasoner)

> **HISTORICAL — frozen 2026-12-09.** This document describes an earlier *agentic* Engine D design.
> What shipped is a **post-run single-shot** Engine D (`llm_reasoned_report_v1` debug path) plus the
> **customer** `advocate_opinion_v1` pack/prompt/schema/renderer (see `engines/engine_d/` and
> `scripts/advocate_opinion.py`). The LLM never calls the portal; missing deeds emit
> `FETCH_MISSING_DEED` commands only. Do not treat agentic portal tools in this draft as product intent.

**Status: DRAFT FOR DISCUSSION, NOT FINAL (issue-collection phase).** PLAN ONLY. No code is changed by this document.
Nothing here is locked. The purpose of this phase is to **bring out all the issues and all the ways a chain can break**
(section 7), then plan the design around them. Thresholds, rule lists and model/tier choices are proposals for review.
**For:** Claude CTO (external reviewer). **Owner:** Bala Murugan.
**Revision:** v3 draft, 2 Dec 2026, about 10:30 PM IST. v2 (commit `4318a9a`, AI-led, Python-guarded) is kept in full;
v3 adds the record-elimination funnel (section 5), adaptive widening (section 6) and the chain-break / issue
catalogue (section 7) after Bala's t149u. v1 (commit `6219f27`, "Python-heavy hybrid") was rejected in t148u.
**Branch:** `fix/pr-lineage-citation-traversal-and-urban-tslr` (baseline `fae1226`; REST is the main EC route).

## Table of contents

1. [Summary and what changed (v1 -> v2 -> v3)](#1-summary-and-what-changed-from-v1)
2. [Grounding: what exists and the gaps already found](#2-grounding-what-exists-and-the-gaps-already-found)
3. [Division of labour: AI reasons, Python prepares and guards](#3-division-of-labour-ai-reasons-python-prepares-and-guards)
4. [Python data-prep layer](#4-python-data-prep-layer)
5. [Record-elimination funnel (Python, before the AI)](#5-record-elimination-funnel-python-before-the-ai)
6. [Adaptive widening: eliminate more when the chain is proper, include more when it breaks](#6-adaptive-widening-eliminate-more-when-the-chain-is-proper-include-more-when-it-breaks)
7. [Chain-break and issue catalogue (81 issues, draft)](#7-chain-break-and-issue-catalogue-draft-collection-phase)
8. [What the AI must reason about](#8-what-the-ai-must-reason-about)
9. [Agentic retrieval vs single-shot, tools, when to use which](#9-agentic-retrieval-vs-single-shot-tools-when-to-use-which)
10. [Extent / portion ledger](#10-extent--portion-ledger)
11. [Apartment and layout disambiguation](#11-apartment-and-layout-disambiguation)
12. [Additional-search loop and guard](#12-additional-search-loop-and-guard)
13. [Token strategy and budget](#13-token-strategy-and-budget)
14. [Where it sits: Engine D](#14-where-it-sits-engine-d)
15. [Output to Engine C](#15-output-to-engine-c)
16. [Hard rules, validator, hallucination guards, privacy](#16-hard-rules-validator-hallucination-guards-privacy)
17. [Golden test set](#17-golden-test-set)
18. [Failure modes](#18-failure-modes)
19. [Build order](#19-build-order)
20. [Open questions for Claude](#20-open-questions-for-claude)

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
task; (6) larger token budget, controlled by retrieval-first design (section 13); (7) the golden set
is built from Bala's scenarios plus foreseen ones (section 17).

**What v3 adds (t149u, draft):** (a) a Python **record-elimination funnel** that removes only *certain* non-matches before the AI, anchored on the compulsory PR deed, with every elimination logged and reversible (section 5); (b) **adaptive widening**: strong elimination where Python confirms the chain link by link, widening rings that re-include rows where the chain breaks or cannot be confirmed (section 6); (c) a **chain-break / issue catalogue** of 81 issues in five groups to collect every way a Tamil Nadu title chain or its data can break before the design is frozen (section 7). Rule: a missing field means keep, never eliminate; party names, nature and date never eliminate alone.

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
| **Eliminate certain non-matches** (funnel T0-T3), log every elimination, run the tripwire scan | Python | Section 5; certain (C1) only; reversible; nothing deleted |
| **Widen** (rings R1-R6) where a link is weak or broken | Python on its own trigger, or on AI request via the guard | Section 6 |
| Retrieve candidate rows (by survey tree, boundary group, unit key, extent band, name variants, date, nature, cited doc) | Python index, **driven by AI tool calls** | Returns rows with *why matched*, not a verdict |
| Decide which rows belong to the target parcel | **AI** | May be wrong; must cite and state basis |
| Trace chain of title, find the next/previous link | **AI** | |
| Link different names (POA, settlement, death, legal heir, alias, marriage, company) | **AI** | Python supplies variants and role tags |
| Portion / extent accounting (split, merge, UDS, remainder) | **AI proposes operations; Python applies and checks arithmetic** | Section 10 |
| Flag wrong or blank PR, suggest correction | **AI** | Python supplies near-miss doc-number candidates |
| Decide next search | **AI requests; Python guard allows or denies** | Section 12 |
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

### 4.4 Persisted text and ids (prerequisites, see section 19)

Export `ec_serial`, `source_page`; persist deed and EC page text device-side; stable `rid` per row.

---

## 5. Record-elimination funnel (Python, before the AI)

Bala (t149u): records that can be eliminated with **100 percent certainty** must be eliminated first,
so the count drops drastically before any model sees data. The PR deed is compulsory. Four
boundaries, plot number, flat number and similar fields are the first discriminators. Where Python
confirms the chain link by link, eliminate more; where the chain breaks or cannot be confirmed,
include more (section 6). This section is a **draft for discussion**; thresholds and rule lists are
proposals to be reviewed against the catalogue in section 7.

### 5.1 Three record states, nothing deleted

| State | Meaning | Visible to the AI by default? |
|-------|---------|-------------------------------|
| `ACTIVE` | Candidate; shown by `get_rows` | Yes |
| `PARKED` | **Probable** non-match (C2). Hidden, counted, first to return in widening rings | No (counts by reason only) |
| `ELIMINATED` | **Certain** non-match (C1) under a named rule and version | No (counts and sample on request) |

Every state change is an **append-only log line** in `ec_elimination_log.json`: `rid`, `state`,
`reason_code`, `rule_id`, `rule_version`, `fields_compared` (both values), `anchor_hash`,
`chain_status_at_time`, `round`, `timestamp`. Rows are never removed from `Final_EC_Ledger.json`.
Re-running the funnel with a new anchor or a new rule version recomputes states deterministically;
widening (section 6) and an explicit AI request (`get_eliminated`, `widen`) flip rows back with a
logged reason (`REINCLUDED_RING_n`, `REINCLUDED_AI_REQUEST`, `REINCLUDED_TRIPWIRE`). The audit file
answers "why was this record not looked at?" for any serial.

### 5.2 Anchor: the target and its PR deeds are compulsory

The funnel needs an **anchor set**: the target deed plus every PR deed Engine A found, each with its
parcel (village, survey/sub-division, plot, flat, block, ward, town survey, extent, four boundaries)
and parties. The anchor is trusted only when it is itself present and consistent.

| Anchor status | Condition | Funnel behaviour |
|---------------|-----------|------------------|
| `ANCHORED` | Target present; every cited PR doc number is present in the deeds/ledger; Engine A `verification_status` confirmed; known-deed recall passed | Full funnel (5.4) allowed |
| `PR_CITED_NOT_CONFIRMED` | PR cited but not found, or concordance low, or points to a different parcel (catalogue A1, A3) | Only T0 (classification) and the **unit-safe** eliminations on rows with no relation to any anchor; rings R1-R4 open immediately; AI PR audit runs first; chain flagged `NOT_ANCHORED` |
| `PR_BLANK` | Deed cites no PR (catalogue A2) | **Unanchored mode:** the current deed's executant (all name variants) becomes a *temporary anchor*; every row on the same village/survey tree with that person as claimant before the deed date is `ACTIVE`; only structural eliminations (5.4, tier T1 hard unit mismatches against the target itself) run; widening starts at R1 |
| `ROOT_DECLARED` | A genuine first deed (original grant, government assignment, pre-EC root) established by evidence | Anchor = that deed; `PR_BLANK` is accepted as non-blocking, with requisitions |

**Product rule (interpretation of "PR compulsory", to confirm in Q15):** a missing, blank or
unconfirmed PR is a **blocking** condition. Engine C cannot go beyond `INCONCLUSIVE` /
`CONDITIONAL_CLEAR` with a requisition while the chain is `NOT_ANCHORED`; it is cleared only when a
PR is confirmed (by guarded lookup, user-supplied document or an AI suggestion confirmed by a retrieved
deed) or `ROOT_DECLARED` is justified with citations.

### 5.3 Certain versus probable: precise definitions

A discriminator yields **C1 CERTAIN** (state `ELIMINATED`) only if **all** of these hold:

1. **Both values present** on the row and on the anchor, from **structured fields** (not guessed from remarks); extraction confidence high; no OCR-low flag, no `ledger_flags` for the field.
2. **Same qualifiers:** the compared values live in the same frame (same village or confirmed alias, same layout/ward/block, same survey tree, same SRO era).
3. **Normalised comparison fails**, after canonical forms (digits, leading zeros, suffix letters, Tamil/Latin digits and spelling) and known aliases/maps are applied.
4. **No safe-condition exception** from the "not safe when" list in 5.5 applies.
5. **Hard discriminator, or two independent soft discriminators** both failing (rule of two).
6. The row is **not on the KEEP-ALWAYS list** (5.6).

Otherwise: **C2 PROBABLE** (`PARKED`) if the contradiction is real but one safety condition is
uncertain; **C3 KEEP** (`ACTIVE`) if a field is missing, ambiguous, low confidence, or the rule is
inapplicable. **A missing field means keep, never eliminate.**

| Class | Examples |
|-------|----------|
| Hard discriminators | Unit key mismatch with equal qualifiers (plot, flat); survey tree unrelated in the same village with no re-survey map |
| Soft discriminators | Four-boundary mismatch; extent incompatibility; unrelated village (no alias); nature irrelevant (never alone) |
| Never discriminators alone | Party names (death, POA, heirs, settlement introduce new names); date; nature; consideration |

### 5.4 Funnel tiers

| Tier | Rule | Certain when | Probable (park) when | Reason code |
|------|------|--------------|----------------------|-------------|
| **T0** classify (no elimination) | Split rows into `PRE_TARGET` (chain candidates) and `POST_TARGET` (adverse/encumbrance sweep, double sale), by registration date vs target date | always | - | `BUCKET_PRE`, `BUCKET_POST` |
| **T1a** plot no. | Row plot differs from target plot | both plots parsed from structured field, same layout/ward/block qualifier, clean numerics (26 vs 27), row survey tree equals or descends the target's, row not a multi-plot or parent-level row | suffix forms (26 vs 26A), qualifier unknown | `ELIM_PLOT_MISMATCH`, `PARK_PLOT_SUFFIX` |
| **T1b** flat / door / floor / block | Row flat/floor/block differs from the target unit | same building/block qualifier, same numbering scheme, clean values | scheme differs (A-101 vs 101), old vs new door | `ELIM_FLAT_MISMATCH`, `PARK_UNIT_SCHEME` |
| **T1c** four boundaries (rule of two) | All four sides of the row differ materially from the target **and every anchor deed**, on boundaries that are all present | **and** a second independent hard or soft discriminator fails (unit key or survey tree or extent) | boundaries differ but nothing else contradicts | `ELIM_BOUNDARY_PLUS_UNIT`, `PARK_BOUNDARY_ONLY` |
| **T1d** survey / sub-division | Row survey unrelated to the target tree (not ancestor, descendant, same parent, re-survey/TSLR/UDR map) | same village, structured survey, no cross-reference in remarks, no mapping data | sibling sub-division (173/1 vs 173/2) -> park, never certain | `ELIM_SURVEY_UNRELATED`, `PARK_SURVEY_SIBLING` |
| **T1e** extent | Row extent exceeds the largest possible containing extent, or is of a different kind with incompatible size, and the unit key also differs | rule of two | extents rounded, zero or unit-converted | `ELIM_EXTENT_PLUS_UNIT`, `PARK_EXTENT` |
| **T2** chain-proper extras (only when every link is `PROPER`, 5.7) | (i) rows older than the root deed on the same unit that are not encumbrance natures; (ii) rows on sibling sub-divisions; (iii) rows with name **and** parcel both unrelated | as T1 plus chain `PROPER` | - | `ELIM_PRE_ROOT`, `ELIM_SIBLING_CHAIN_PROPER`, `ELIM_NAME_AND_PARCEL` |
| **T3** tripwire (safety net) | Python searches the eliminated + parked pool for any chain-owner name variant, any cited chain document number, any anchor boundary pair | n/a | any hit is re-included (`REINCLUDED_TRIPWIRE`) and flagged | `TRIPWIRE_HIT` |

### 5.5 When a discriminator is NOT safe (any one forces PARK or KEEP)

| Discriminator | Not safe when |
|---------------|---------------|
| **Four boundaries** | Neighbours change over time (names of owners on the boundary, new roads, widened roads); the target is a **portion** of a larger parcel whose boundaries are those of the parent; later sub-division changes sides; boundaries written in different styles (prefix label vs Tamil suffix relative, direction words swapped, "as_written" order); OCR or Tamil spelling differences; a side is blank or "-"; two portions merged (outer boundaries). Boundaries are **never** a hard discriminator and never eliminate alone. |
| **Plot number** | Layout re-numbered or regularised; plots merged (26+27) or split (26A/26B); rows with plot ranges; the same plot number in a different layout/ward; plot in remarks vs structured field disagree; OCR digit errors (6/8, 1/7); town survey numbers confused with plot numbers; parent-level rows (no plot) |
| **Flat / door / floor / block** | Numbering scheme differs (A-101, 101, 1-A); block renamed; old vs new door numbers; flat merged or divided; UDS-only conveyances without flat; commercial vs residential numbering; multi-flat rows |
| **Survey / sub-division** | Re-survey, UDR, patta sub-division, town survey (TSLR) renumbering; sub-division **later** than the row (row is under the parent number); typos and Tamil survey-suffix letters; sibling numbers reassigned; the row has several schedules and only one is shown |
| **Village / ward** | Village renamed, merged into a town, ward re-numbered, alias spellings, same village under different SRO; Tamil/English spelling variants |
| **Extent** | Rounded or zero extents; unit mix (cents, ground, sq.ft); UDS vs built-up vs land; sale of a share |
| **Party names** | Death, legal heirs, POA, settlement, marriage and entity renames introduce new names; initials and transliteration; "and others" truncation. Names are **never** a discriminator alone. |
| **Date** | Execution vs registration lag; EC lag; pre-root history that still carries encumbrances |
| **Nature** | A neighbour's mortgage, attachment or lease may still bind a parent parcel; nature never eliminates alone |

### 5.6 KEEP-ALWAYS list (never eliminated, never parked)

1. The anchor deeds and any row that **cites** an anchor document number.
2. Any row with the **same unit key** (plot / flat) in the same village and survey tree, whatever its nature or parties (double sale, sale after sale).
3. Any row where a chain-owner **name variant** appears and the unit key is missing or equal, or the parcel is in the survey tree.
4. Any row with a missing, blank or low-confidence field used by the rule that would eliminate it.
5. Encumbrance natures (mortgage, deposit, attachment, lis pendens, decree, lease, agreement, cancellation, rectification, court/auction) on the survey tree or parent parcel, whatever their unit key, **until** the AI or a ring check clears them (they are `PARKED` at worst).
6. Rows flagged `NO_DOC_NUMBER_KEPT_FOR_REVIEW` or page-cut/OCR-low.
7. Rows dated after the target deed that touch the same survey tree and are sale / gift / mortgage / court natures (post-target sweep).

### 5.7 Chain status per link: PROPER / WEAK / BROKEN

Python assesses each link `deed i -> deed i+1` from the existing deterministic pieces:

| Test | Source |
|------|--------|
| PR cited on deed i+1 present and equals deed i | Engine A `verification_status`, `pr_lineage` |
| Claimant(i) matches executant(i+1) **exactly** (variants allowed, no role tags needed) | tracer `parties_match` |
| Parcel `SAME_PARCEL` or `PARENT_PARCEL` | `compare_identity` |
| Extent containment: child <= parent, remaining >= 0 | `split_containment_analysis`, extent ledger |
| Dates ordered; execution not before predecessor registration | dates |
| Certified EC coverage for the interval | `coverage_assessment` |

All pass -> `PROPER`. Any soft failure (variant-only name match, unknown extent, coverage partial) ->
`WEAK`. Any hard failure (PR missing/not found, owner mismatch, over-sale, uncertified window) ->
`BROKEN`. The funnel is **link-local**: the aggressiveness for the rows around a link follows that
link's status. The whole chain is `PROPER` only if all links are.

### 5.8 Safety checks on the funnel itself

- **Tripwire scan (T3)** after every funnel run and after every ring.
- **Golden safety metric:** `relevant rows in ELIMINATED state` must be **zero** on the golden set; PARKED relevant rows are allowed but must be recovered by a ring.
- Rule versions pinned; a rule change re-runs the golden set before use.
- The AI sees `eliminated_summary` (counts by reason) and may call `get_eliminated(reason, limit)` for a sample; it can ask `widen`. It cannot silently change a state.

---

## 6. Adaptive widening: eliminate more when the chain is proper, include more when it breaks

### 6.1 Principle

Aggressiveness follows evidence. For each link, Python holds the status (5.7). `PROPER` links keep
the strongest funnel (T1+T2). A `WEAK` or `BROKEN` link **re-includes parked and eliminated rows in
rings**, local to that link (its parties, parcel and date gap), until the link is confirmed or the
stop rules fire. After a link is confirmed, rows that did not contribute return to `PARKED`.

### 6.2 Rings (re-inclusion order)

| Ring | Re-includes | Typical use |
|------|-------------|-------------|
| **R0** | Default `ACTIVE` set after the funnel | start |
| **R1** | Parked rows in the **same survey tree** (ancestors, descendants, same sub-division, TSLR/UDR mapped numbers) and same village | PR blank/wrong; survey renumbering |
| **R2** | **Same survey parent and neighbouring sub-divisions** (173/1, 173/3, 173/2A...), and parent-level rows of the same layout | sub-division, portions, merger |
| **R3** | **Boundary near-matches** (two or more of four sides match, any survey/unit) and extent within a band | wrong parcel, renumbering, boundary-only identity |
| **R4** | **Name matches:** any row in the village/ward (and aliases) where a chain-owner, gap-party or candidate-heir name variant appears, any parcel | death/heir, POA, settlement, name change |
| **R5** | **Date window around the gap** (gap start - delta to gap end + delta; default delta 6 months, tunable): all rows in the village regardless of parcel | missing link, double sale, unexplained transfer |
| **R6** | Beyond the ledger: guarded `request_search` for other villages/SROs/surveys that **a deed names** (search guard, section 12) | uncertified window, jurisdiction change, village rename |

### 6.3 Break type -> ring order

| Break type | Ring order |
|------------|-----------|
| PR missing / blank / not found | R1, R4 (executant as claimant), R5, R2, R6 |
| PR points to another parcel | R3, R1, R2, R4, R6 |
| Owner name mismatch (no PR problem) | R4, R5, R1 |
| Over-sale / extent does not add up | R2, R3, R5 |
| Survey / village mismatch | R1, R2, R6 |
| Uncertified window / missing EC | R6 (search), then R1, R5 on the new rows |
| Encumbrance cannot be matched to a release | R5 (after the encumbrance date), R4 (lender/mortgagor names), R1 |

### 6.4 Stop rules

1. Stop at the **first ring that restores the link** to `PROPER`/documented (state change logged); later rings stay closed.
2. **Row caps:** at most 60 rows added per ring and 150 per link; beyond the cap only counts and group summaries are shown, and the link is marked `WIDENING_CAP_REACHED`.
3. **Ring budget:** the AI loop may open at most 3 rings per link in S2 and 5 in S3; R6 is limited by the search guard (max 2 rounds).
4. If rings are exhausted, the link stays `UNCONFIRMED` and becomes a **requisition**; no guess.
5. Widening requests come from Python (automatic for a `BROKEN` link) or from the AI (`widen(link_id, ring)`); the guard enforces the order above unless the break-type table allows a skip.
6. After widening, the **tripwire scan** and the funnel's KEEP-ALWAYS list are re-applied to the added rows.

### 6.5 Expected record-count reduction (illustrative ESTIMATE, not measured)

Example only: the two REST EC PDFs for 1579/2021 hold **203 entries** (83 + 120;
`output/rest_wp5_1579_2021_20261202`; the website count was 206). That EC has **not yet been run
through the new pipeline**, so its composition is unknown. The ratios below are an **estimate** based on
the older 1113 ledger, where 188 of 192 rows were layout neighbours (about 2 percent were target-level).

| Case | Active rows for the AI | Basis |
|------|------------------------|-------|
| Chain `PROPER` (2 deeds, exact party match, certified windows): T1 + T2 | about 10-25 of 203 (roughly 88-95 percent fewer) | plot/flat/boundary/survey eliminations + pre-root + siblings parked; same-unit and encumbrance natures kept |
| One link `WEAK` (name variant), rings R1-R4 for that link | about 25-60 | add same-tree, siblings, name matches |
| Chain `BROKEN`/`NOT_ANCHORED` (PR blank), rings up to R5 with caps | about 60-120 (capped by 60 per ring, 150 per link) | widening is deliberate and bounded |
| Apartment/layout group with 60 sibling units (illustrative) | counts + target unit rows + parent-level rows (about 15-40) | unit key discriminator; siblings never listed |

To be replaced with measured numbers on the golden set; the target metric is
`active_rows / ledger_rows` per chain status, plus the safety metric (zero relevant rows eliminated).

---

## 7. Chain-break and issue catalogue (draft, collection phase)

**Purpose:** collect every way a Tamil Nadu title chain or its data can break, before finalising any
design. This is a **living list**; Bala and Claude are expected to add, merge and correct. Rows are
terse on purpose. Legal statements are **flags for review by counsel**, not legal conclusions.

**Legend.** *Python signal*: what existing fields can reveal it (`none` = invisible in EC; requisition
only). *AI?*: `Y` AI reasoning needed, `A` AI assists a Python signal, `N` Python is enough.
*Re-include*: rings from 6.2 (`REQ` = guarded search). *Flag*: the output code in `findings[]` or
`pr_corrections[]`. *Q*: short open question for review.

### 7.1 Group A: data and identification issues (22)

| ID | Issue | Shows in EC / deed | Python signal | AI? | Re-include | Flag | Q |
|----|-------|--------------------|---------------|-----|------------|------|---|
| A1 | PR number wrong (typo, year, book) | Cited doc not found or found with other parties/parcel | `verification_status` not confirmed, `KNOWN_DEED_MISSING`, low `concordance_score`; near-miss doc numbers (edit distance) | Y | R3, R1, R4, REQ | `PR_WRONG` + suggestions | auto re-run Engine A with correction? |
| A2 | PR blank | `pr_raw` empty; no recital | `pr_documents == []` | Y | R1, R4, R5, R2 | `PR_BLANK_*` | which blank PRs are genuine roots? |
| A3 | PR points to another property | Valid document, other survey/village/plot | `compare_identity` = NEIGHBOR/CONFLICTING | Y | R3, R1, R2 | `PR_OTHER_PARCEL` | parcel tolerance? |
| A4 | PR cites several deeds / only part of the land | `pr_documents` > 1, schedules differ | count > 1, extents do not add up | Y | R2 | `PR_PARTIAL`, `PR_MULTI` | trace all branches? |
| A5 | PR is not a registered document (patta, inheritance, court order, "by possession") | Remarks name non-document source | no doc id parseable | Y | R4, R5 | `PR_NONREGISTERED_SOURCE` | accept as root? |
| A6 | PR from another SRO, book or district | Cited number resolves only at another SRO | SRO cascade hits | A | REQ | `PR_OTHER_SRO` | cascade order? |
| A7 | OCR / extraction errors (digits, Tamil letters, cut columns) | Garbled doc no., survey, plot | confidence flags, page-cut markers | A | R1, R3 | `DATA_OCR_LOW` | per-field confidence source? |
| A8 | Tamil/English transliteration, spelling, initials | Same person written differently | variant set, `match_basis` | Y | R4 | `NAME_VARIANT_LINK` | variant table owner? |
| A9 | EC period missing or window not certified / print failed | `PORTAL_UNHEALTHY`, `EC_WINDOW_NOT_CERTIFIED` | coverage verdict | N | R6 | `COVERAGE_GAP` | retry policy? |
| A10 | EC split across SROs; jurisdiction reorganised; parcel moved to another SRO | Old rows under former SRO | planner `unsourced_sros`, `sro_periods` | A | R6 | `SRO_JURISDICTION_CHANGE` | SRO history data source? |
| A11 | Village renamed, merged into town, ward renumbered | K-Abishekapuram vs Ward AG | village alias map, planner village list | A | R1, R6 | `VILLAGE_ALIAS_LINK` | alias maintenance? |
| A12 | Survey renumbering, re-survey, UDR, TSLR, patta sub-division | Old vs new survey in different deeds | survey tree, `town_survey_no` | Y | R1, R2 | `SURVEY_RENUMBERED` | mapping data available? |
| A13 | Sub-division done after the row (row under parent number) | Parent survey rows only | parent-child relation | A | R1, R2 | `SUBDIV_LATER` | cut-off dates? |
| A14 | Pre-1975 / pre-EC root | Chain ends at oldest EC row | oldest date at window start | Y | R6 | `ROOT_BEFORE_EC_WINDOW` | accepted horizon (35 y policy)? |
| A15 | Row with no doc number or year | `NO_DOC_NUMBER_KEPT_FOR_REVIEW` | ledger flag | A | R1 | `ROW_NO_DOC_ID` | treatment? |
| A16 | Count mismatch (portal count vs PDF serials; 206 vs 203) | reconciliation MISMATCH | `EC_Coverage_Reconciliation` | N | - | `COUNT_DISCREPANCY` | tolerance? |
| A17 | Extent unit/format issues (cents, grounds, zero extents) | "0 Sq.Ft.", mixed units | unit converter returns 0 / unknown | A | R3 | `EXTENT_UNKNOWN` | conversion table owner? |
| A18 | Missing field (unit no., boundaries, survey) | blank cells | field null | N | keep | `FIELD_MISSING_KEPT` | - |
| A19 | Duplicate rows from overlapping windows | same doc id in two windows | merger dedupe notes | N | - | `DEDUP_NOTE` | - |
| A20 | Multi-schedule deed (several properties, one relevant) | many `schedules[]` | schedule count > 1 | A | R2 | `MULTI_SCHEDULE` | per-schedule rows? |
| A21 | Party list truncated ("and others"), mononyms, institutions | party strings | truncation markers | Y | R4 | `PARTIES_INCOMPLETE` | where full list? |
| A22 | Documents never in EC (unregistered agreement, unregistered will/partition, patta transfer, bank NOC) | invisible | none | - | - | `NOT_ON_EC_REQUISITION` | standard requisition list? |

### 7.2 Group B: succession, capacity and authority (21)

| ID | Issue | Shows in EC / deed | Python signal | AI? | Re-include | Flag | Q |
|----|-------|--------------------|---------------|-----|------------|------|---|
| B1 | Owner died; legal heir(s) sell | "legal heir", "late", executants differ from owner | heir words in remarks, name break | Y | R4, R5 | `HEIR_SALE` | proof required (certificate)? |
| B2 | Intestate succession (personal law, daughters' shares) | no will row; heirs named | no WILL row | Y | R4 | `INTESTATE_HEIRS_UNVERIFIED` | share rules per law? |
| B3 | Will; probate / letters of administration | WILL row or recital; probate cited | WILL class | Y | R4, R5 | `WILL_PROBATE_REQ` | when mandatory? |
| B4 | Not all legal heirs sign | fewer executants than heirs | executant count vs named heirs | Y | R4 | `HEIRS_NOT_ACCOUNTED` | evidence of heir list? |
| B5 | Sale by guardian of a minor, no court permission | guardian/minor tags | role tags | Y | R4 | `MINOR_GUARDIAN_SALE` | permission evidence? |
| B6 | HUF / karta sale; coparceners | HUF in party, "karta" | institution/role key | Y | R4 | `HUF_KARTA_SALE` | coparcener proof? |
| B7 | Co-owner sells more than share / specific portion without partition | extent > share; no partition row | extent ledger share check | Y | R2, R5 | `OVERSOLD_SHARE` | tolerance? |
| B8 | Partition (registered or oral), shares mismatch | PARTITION row; later sale by one party | nature class, share sum | Y | R2, R4 | `PARTITION_CHECK` | unregistered partition? |
| B9 | Settlement deed (family), life interest, reservation, revocable? | SETTLEMENT row | nature class | Y | R4 | `SETTLEMENT_LINK` | revocability? |
| B10 | Gift deed (acceptance, revocation, conditional, to minor) | GIFT row | nature class | Y | R4 | `GIFT_LINK` | acceptance proof? |
| B11 | Release deed by co-owner / relinquishment | RELEASE row | nature class, share ledger | Y | R2, R4 | `RELEASE_LINK` | release to whom? |
| B12 | POA sale (general/specific) | agent tags; POA row | role tag, POA row from principal | Y | R4, REQ | `POA_LINK` | POA copy needed? |
| B13 | POA after principal's death, or revoked POA, or agent buying for self | POA date vs death recital; cancellation row | death words + POA | Y | R4, R5 | `POA_INVALID_RISK` | revocation evidence on EC only? |
| B14 | Marriage / conversion / adoption / alias name change | surname or initial changes | variant set | Y | R4 | `NAME_CHANGE_LINK` | proof standard? |
| B15 | NRI / foreign executant, POA attested abroad | foreign address, consulate | address hints | Y | R4 | `FOREIGN_EXECUTANT` | attestation rules? |
| B16 | Company / firm / trust / society executant; rename or merger; authority | institution names | institution key map | A | R4 | `ENTITY_AUTHORITY_REQ` | board resolution? |
| B17 | Temple / HR&CE / wakf / mutt property | institution name, remarks | keyword set | Y | R4 | `RELIGIOUS_ENDOWMENT_RISK` | statutory permission? |
| B18 | Government, assignment, Natham, poramboke, Panchami, inam land restrictions | remarks, property type | keyword set | Y | R1 | `GOVT_ASSIGNED_LAND_RISK` | restriction rules (counsel)? |
| B19 | Land acquisition, notification, award | court/collector rows | nature words | Y | R1, R6 | `ACQUISITION_RISK` | external check source? |
| B20 | Land ceiling / surplus land | remarks | keyword set | Y | R1 | `CEILING_RISK` | applicability (counsel)? |
| B21 | Executant of unsound mind, fraud, impersonation, forged deed | not visible | anomalies (same-day, nominal consideration) | A | R5 | `FRAUD_SIGNALS` | how far to flag? |

### 7.3 Group C: land division, units and layouts (11)

| ID | Issue | Shows in EC / deed | Python signal | AI? | Re-include | Flag | Q |
|----|-------|--------------------|---------------|-----|------------|------|---|
| C1 | Sub-division sold in portions; remainder | many deeds on children of one parent | extent ledger | Y | R2 | `PORTION_ACCOUNTING` | remainder rule? |
| C2 | Over-sale (portions exceed parent) | extents sum > parent | ledger negative remainder | Y | R2, R5 | `OVERSOLD_PORTION` | tolerance? |
| C3 | Two portions purchased, later merged | combined extent, outer boundaries, merge recital | extent ~ sum, boundary change | Y | R2, R3 | `MERGE_PROVEN/UNPROVEN` | merge proof (patta)? |
| C4 | Apartment UDS allocation, parking, common areas | UDS in schedule | UDS sum vs parent land | Y | R2 | `UDS_CHECK` | UDS tolerance? |
| C5 | Layout plots: DTCP/CMDA approval, unapproved layout, LRS, OSR/road land sold | layout name, remarks | keyword, plot-level rows | Y | R1, R2 | `LAYOUT_APPROVAL_REQ` | approval data source? |
| C6 | Plot renumbering / layout re-plotting | plot differs between deeds, same boundaries | boundary equal, plot differs, extent equal | Y | R3 | `PLOT_RENUMBERED` | evidence of renumbering? |
| C7 | Same plot number in different layouts/wards | plot equal, qualifiers differ | qualifier mismatch | A | R1 | `PLOT_NO_COLLISION` | qualifier set? |
| C8 | Development agreement / JV + POA to builder; builder insolvency | agreement, POA rows | nature class | Y | R2, R4 | `BUILDER_CHAIN` | how deep? |
| C9 | Boundary change, road widening, encroachment, extent shortage | boundaries differ, extent differs | boundary diff, extent diff | Y | R3 | `BOUNDARY_CHANGED` | survey evidence? |
| C10 | Flat merged or divided | combined/partial unit | unit key + UDS | Y | R2 | `UNIT_RESHAPED` | evidence? |
| C11 | Easement / access / landlocked | remarks | keyword set | Y | R1 | `ACCESS_RISK` | detect only? |

### 7.4 Group D: encumbrances and competing transactions (21)

| ID | Issue | Shows in EC / deed | Python signal | AI? | Re-include | Flag | Q |
|----|-------|--------------------|---------------|-----|------------|------|---|
| D1 | Mortgage without release | MORTGAGE row, no later discharge | pair-matching checks | A | R5, R4 | `MORTGAGE_NO_RELEASE` | window after date certified? |
| D2 | Equitable mortgage / deposit of title deeds, may be unregistered | MODT row or none | nature class | A | R5 | `MODT_REQ_NOC` | lender NOC standard? |
| D3 | Release citing wrong doc, partial release, successor bank | RELEASE row mismatching | cites/extent/lender checks | Y | R4, R5 | `RELEASE_PARTIAL/UNCONFIRMED` | bank-merger map? |
| D4 | Auction DRT / SARFAESI | sale certificate, authorised officer | keyword class | Y | R5, R4 | `AUCTION_BRIDGE` | verification sources? |
| D5 | Court / execution / revenue recovery sale | court officer executant | keyword class | Y | R5 | `COURT_SALE_BRIDGE` | confirmation proof? |
| D6 | Attachment (before / after judgment) | COURT_ORDER row | nature class, dates | Y | R5, R4 | `ATTACHMENT` | release proof? |
| D7 | Lis pendens | notice row | nature class | Y | R5 | `LIS_PENDENS` | unregistered suits invisible? |
| D8 | Court decree (partition, specific performance, injunction, compromise) | decree row, case no. | nature class | Y | R4, R5 | `DECREE_LINK` | e-courts lookup? |
| D9 | Cancellation deed (sale, settlement, POA) | CANCELLATION row | nature class, cites | Y | R4, R5 | `CANCELLATION` | unilateral cancellation validity? |
| D10 | Rectification deed | RECTIFICATION row | nature class, cites | Y | R1 | `RECTIFICATION_LINK` | which original governs? |
| D11 | Agreement of sale pending / with possession | AGREEMENT row | nature class | Y | R5 | `AGREEMENT_PENDING` | expiry? |
| D12 | Lease (long, option to purchase) | LEASE row | nature class, term | Y | R5 | `LEASE` | term limit? |
| D13 | Double sale / sale after prior sale / seller already sold | two sales by same seller, same unit | same unit key, seller repeated | Y | R5, R4 | `DOUBLE_SALE` | priority rule? |
| D14 | Sale by non-owner / stranger | seller not in chain | owner mismatch | Y | R4, R5 | `SELLER_NOT_OWNER` | - |
| D15 | Exchange deed | EXCHANGE row | nature class | Y | R4 | `EXCHANGE_LINK` | equal values? |
| D16 | Multiple wills / codicil | WILL rows | nature class | Y | R4 | `WILL_CONFLICT` | which prevails? |
| D17 | Stamp deficiency / undervaluation (Sec. 47A style) | low consideration, market value | value vs guideline (if data) | A | R5 | `UNDERVALUATION_SIGNAL` | guideline data? |
| D18 | Tax / statutory attachment, dues charge | attachment row | nature words | Y | R5 | `STATUTORY_CHARGE` | scope? |
| D19 | Insolvency / IBC moratorium / official assignee | court rows | keywords | Y | R5, R4 | `INSOLVENCY_RISK` | detect only? |
| D20 | Court-sanctioned sale for minor/lunatic | court + guardian | tags | Y | R4 | `COURT_PERMISSION_SALE` | evidence? |
| D21 | Encumbrance on parent parcel not on the unit | mortgage on whole land | survey tree, no unit key | Y | R1, R2 | `PARENT_PARCEL_ENCUMBRANCE` | released unit by unit? |

### 7.5 Group E: chain-structure and sequencing (6)

| ID | Issue | Shows in EC / deed | Python signal | AI? | Re-include | Flag | Q |
|----|-------|--------------------|---------------|-----|------------|------|---|
| E1 | Cycle (A->B->A) | repeated owners | graph cycle | A | R5 | `CHAIN_CYCLE` | legitimate? |
| E2 | Branching (PR cites two deeds) | two PRs | `pr_documents` > 1 | Y | R2 | `CHAIN_BRANCH` | trace order? |
| E3 | Chain ends before a documented root | oldest row not a grant | no PR, no root evidence | Y | R1, R6 | `ROOT_UNDOCUMENTED` | stop condition? |
| E4 | Date order violation (seller sells before buying) | dates inverted | date test | N | R5 | `DATE_ORDER_VIOLATION` | exec vs reg date? |
| E5 | Same-day back-to-back sales, nominal consideration | multiple rows same date | same date, low value | A | R5 | `BACK_TO_BACK` | threshold? |
| E6 | Long ownership gap with no rows | no activity decades | gap > N years | A | R5 | `LONG_GAP` | N? |

**Catalogue size: 81 issues in 5 groups (A 22, B 21, C 11, D 21, E 6).** Section 7.6 lists what
Python can do alone and what needs the AI.

### 7.6 Reading the catalogue

- **Python alone (`N`):** A9, A16, A18, A19, E4 (5 issues). These are data-state checks.
- **Python signal + AI (`A`):** 17 issues; Python detects, AI explains and links.
- **AI-led (`Y`):** 58 issues; Python only retrieves candidates (rings) and validates citations.
- **Invisible in the EC:** A22 and parts of B2, B3, B21, D2, D7, D17: requisitions are the only output; the AI must not suggest the issue is absent.
- **Not an exhaustive legal list.** Statutory references (HR&CE, assignment, ceiling, acquisition) are placeholders for counsel; the product reports the *flag and requisition*, not the legal conclusion.

---

## 8. What the AI must reason about

The prompt carries a **versioned playbook** (a reviewed text file with `prompt_version`), organised by
task. Each task states what evidence triggers it, what the AI may conclude, and what it must
requisition. The playbook is open-ended: unknown situations are reported as `OTHER` with a free
description, not forced into a box. Citation and CLEAR rules apply to all tasks (section 16).

### 8.1 PR audit: wrong or blank PR

| Case | What the AI looks at | What it may output |
|------|---------------------|--------------------|
| PR cited but wrong (digit/year typo, wrong SRO or book, cited deed belongs to a different parcel or parties) | Engine A `verification_status`, `concordance_score`, `reasons`; parties and parcel of the cited deed vs the current deed; Python near-miss candidates (doc numbers within edit distance, same SRO, same year +/-1) | `PR_WRONG` with ranked `suggested_corrections[]` (doc id, SRO, confidence, evidence) |
| PR blank | Current deed's executant; EC rows on the same parcel/survey tree where that person (any variant) is a **claimant** before the deed date; recitals/remarks | `PR_BLANK_CANDIDATE_FOUND(doc)` or `PR_BLANK_NO_PRIOR_ON_EC` or `ROOT_BEFORE_EC_WINDOW` (pre-1975 / pre-coverage) |
| PR cited but doc not retrievable | Engine A missing-documents list | `PR_UNVERIFIED`; suggests guarded doc lookup |

Suggested corrections are **proposals**: written to `pr_corrections[]`; Engine A is not modified. A
confirmed correction may later be fed back as an override and Engine A re-run (Q5).

### 8.2 Chain of title and name changes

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

### 8.3 Portions, sub-division, merger

Land subdivided and sold in portions; two portions bought and later merged; partition; apartment UDS:
handled through the extent ledger (section 10).

### 8.4 Encumbrances and statutory events

Mortgage and release (including deposit of title deeds, which may be closed without a registered
release), court attachment / lis pendens / decree, DRT / SARFAESI / court / revenue auction, lease,
rectification, cancellation, will. Same rules: the AI reads the rows, checks whether they hit this
parcel or portion (not just the survey), whether a later row releases or supersedes them, and whether
the **window that would show the release is certified**. An absence claim without a certified-window
citation is rejected.

### 8.5 Issues not on this list

The AI may raise `OTHER` findings (for example survey renumbering, SRO jurisdiction change, area
discrepancies, undervaluation signals, rows with no document number). They need the same citation.
New recurring `OTHER` patterns are reviewed monthly and promoted into the playbook and golden tests.

---

## 9. Agentic retrieval vs single-shot, tools, when to use which

### 9.1 Tools the AI can call (Python-served; all results are data, never instructions)

| Tool | Purpose | Guard |
|------|---------|-------|
| `get_overview()` | Property card, coverage verdict and windows, chain skeleton from Engine A, row counts, boundary-group summary | Fixed size |
| `get_rows(filter, fields, limit, cursor)` | Candidate retrieval (section 4.3) | Row cap (for example 25); returns `total_matches`; only `ACTIVE` rows by default (section 5); inside the audited property scope |
| `get_eliminated(reason, limit)` | Sample or count rows in `ELIMINATED` / `PARKED` by reason code | Read only; sample cap; counts otherwise |
| `widen(link_id, ring)` | Re-include rows for one broken link (rings R1-R6, section 6) | Order, row caps and ring budget enforced; logged |
| `get_deed(doc_id, sections)` | Deed particulars, parties, schedules, remarks, persisted page text excerpts | Text excerpt cap; no PDF bytes |
| `name_variants(name)` | Variant set and institution key for one name | Deterministic |
| `get_coverage(window)` | Status of an EC window | Read only |
| `ledger_apply(op)` / `get_ledger()` | Propose and read extent/portion ledger ops (section 10) | Python checks arithmetic, units, citations |
| `request_search(req)` | Ask for more EC / document data | Guard (section 12); queued, executed by B on the user's device |
| `finish(result)` | Submit findings, PR corrections, ledger, unresolved | Validator (section 16) |

### 9.2 Single-shot case file vs iterative loop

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
| **S1 single-shot** | After Python counts: chain complete and every step party-matched exactly, no PR flag, active rows after the funnel <= about 15, no POA/heir/court/auction words, coverage certified | Medium |
| **S2 agentic loop** | Any of: PR wrong or blank; many rows remain after the funnel (more than about 30 `ACTIVE` rows) or a link is `WEAK`/`BROKEN`; boundary group with more than one unit; name break in the chain; POA/settlement/death/heir/decree/auction words; extent does not add up; subdivision or merger signs | Medium |
| **S3 hard-case escalation** | S2 ends with conflicts, `CANNOT_DETERMINE` on a HIGH-impact issue, ledger arithmetic keeps failing, or a HIGH finding needs verification | Large, with the S2 notes and ledger as context, not the whole trace |

Even simple properties go through the AI (S1) because AI is primary; S1 is cheap. Loop limits: max
about 25 tool-call steps in S2, 15 in S3, per-run token cap, at most 2 search rounds (the loop **pauses**
while Engine B executes requests on the device, then resumes with the saved state).

---

## 10. Extent / portion ledger

The AI maintains the ledger through `ledger_apply`; Python stores the state, converts units and checks
arithmetic. The model never sums areas itself. The ledger lives outside the prompt; only a compact
summary is shown after each change.

### 10.1 Structure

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

### 10.2 Operations (each needs citations; Python validates)

| Op | Meaning | Python check |
|----|---------|--------------|
| `OPEN` | Start from an earliest documented holding (a root deed or earliest EC row) | extent and parcel present |
| `SPLIT` | A portion divided (sub-division, layout plots, partition) into children | sum(children) <= parent within tolerance; remainder computed by Python |
| `CONVEY` | Portion (or share) moves from owner(s) to owner(s) by a deed | seller matches current owner cluster (else flagged `OWNER_MISMATCH`, AI must explain with a link) |
| `MERGE` | Two or more portions combined into one (later deed describes combined survey/extent or outer boundaries; amalgamation or patta-merge recital) | merged extent within tolerance of the sum; adjacency evidence cited, else `MERGE_UNPROVEN` |
| `UDS_ALLOCATE` | Apartment/flat receives UDS from a parent land portion | sum of UDS <= parent land; unit built-up vs UDS not confused (kind) |
| `RETAIN` | Seller retains a remainder | non-negative remainder |
| `NOTE` | Free note (for example "boundary changed") | citation |

### 10.3 Checks (Python, hard)

`NEGATIVE_REMAINDER` / over-sale (children exceed parent), `EXTENT_MISMATCH` beyond tolerance (default
band to be set per unit type, for example +/-3 percent for built-up, wider for old agricultural
land with rounded extents; Q8), `OWNER_MISMATCH`, `UNIT_AMBIGUOUS`, `DATE_ORDER` (seller acquires
after selling). A failed check does not abort; it becomes a visible finding such as `OVERSOLD_PORTION`,
and the AI must either fix an error in its own proposal or explain it with a citation.

### 10.4 Scenarios it handles

- **Sub-division sold in portions:** parent OPEN -> SPLIT into portions -> CONVEY each -> RETAIN remainder; the target portion is traced to its own parent.
- **Two portions bought, later merged:** CONVEY A (from S1), CONVEY B (from S2), later deed -> MERGE(A,B) with extent about equal to A+B; if the later deed's schedule lists the combined extent but no merge document exists, status `MERGE_UNPROVEN` and a requisition (patta/amalgamation proof).
- **Partition among co-owners:** SPLIT by shares; sum of shares must equal the whole.
- **Apartment complex:** parent land -> builder (sale or development agreement + POA) -> `UDS_ALLOCATE` per flat.
- **Over-description:** target deed sells more than the holder had -> `OVERSOLD_PORTION`.

---

## 11. Apartment and layout disambiguation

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
   within the parent extent (ledger, section 10); look for unit-specific encumbrances (mortgage by
   flat) and group-wide ones (mortgage of the whole land by the promoter, released unit-by-unit or not).
6. Report `UNIT_AMBIGUOUS` when two units fit equally (for example missing flat number); requisition
   instead of picking one.

**Token effect:** the AI sees group summaries and the target unit's rows, not hundreds of sibling
units; sibling-unit rows are fetched only if a parent-level question needs them (for example total UDS
check), and then as counts and sums computed by Python.

---

## 12. Additional-search loop and guard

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

## 13. Token strategy and budget

AI-led reasoning costs more than v1. The strategy is to keep the **context small while the search
space is large**.

| Technique | Effect |
|-----------|--------|
| **Python elimination funnel** (section 5): certain non-matches never reach the model; chain-proper properties drop by roughly 90 percent (estimate, section 6.5) | Largest single saving; widening re-adds only what a broken link needs |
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
to tune on the golden set (section 17) before pricing.

---

## 14. Where it sits: Engine D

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

## 15. Output to Engine C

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

## 16. Hard rules, validator, hallucination guards, privacy

### 16.1 Hard rules (unchanged from v1)
1. Every finding cites an EC serial/page or a deed page (plus a verbatim quote).
2. The AI can never mark a title CLEAR alone.
3. Searches only through the guard (section 12) and within the request budget.
4. No secrets and no needless PII leave the device.

### 16.2 Citation rule
Citation kinds: `EC_ROW {serial, source_pdf, page, document_id, quote}`, `DEED_PAGE {document_id, page,
field, quote}`, `COVERAGE {window_start, window_end, status}`. A finding resting on something **not
found** must cite a certified `COVERAGE` window. No citation -> `advisory_unvalidated`.

### 16.3 Validator (Python, hard gate, runs on `finish` and on each ledger op)
- **Retrieval provenance:** a citation must point to a row or deed that the tool-call trace actually
  returned in this run. The AI cannot cite what it never retrieved.
- `quote` is a normalised substring of the persisted source text; ids, serials, dates exist.
- Enums closed (with `OTHER` + description); dates re-parsed and order recomputed; extent arithmetic
  and unit conversion done by Python; ledger checks (section 10.3).
- Absence statements need certified-window citations; `link_basis` required on every owner link.
- Output schema validated; one repair retry; then `AI_ERROR` (Engine C unaffected).

### 16.4 Other hallucination guards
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

### 16.5 Privacy and PII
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

## 17. Golden test set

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
| G39 | **Funnel safety:** plot renumbered (layout regularised), same boundaries, extent equal | Row NOT eliminated (PARKED at worst); recovered by ring R3 |
| G40 | Funnel safety: flat numbering scheme differs (A-101 vs 101) | KEEP/PARK, not eliminated |
| G41 | Funnel safety: neighbour changed on one boundary side after a sale | Boundary alone never eliminates |
| G42 | Funnel safety: row on parent survey before sub-division | Kept (survey tree) |
| G43 | Funnel safety: missing plot/flat/boundary field | Kept (`FIELD_MISSING_KEPT`) |
| G44 | **PR blank:** unanchored mode finds the previous deed via executant-as-claimant (R1, R4) | `PR_BLANK_CANDIDATE_FOUND`; chain `NOT_ANCHORED` until confirmed |
| G45 | Chain `PROPER` vs `BROKEN` on the same ledger | Active-row count shrinks for PROPER, widens by ring for BROKEN; stop rule fires |
| G46 | Tripwire: chain owner's name appears only on an eliminated row | `TRIPWIRE_HIT`, row re-included |
| G47 | Encumbrance on parent land with different unit key | Never eliminated by unit key (KEEP-ALWAYS 5) |
| G48 | Same-unit second sale after the chain's sale | Kept; `DOUBLE_SALE` found |

**Funnel safety metric (hard gate):** zero relevant rows in `ELIMINATED` on the whole golden set; `PARKED` relevant rows must be recovered by a ring; reduction ratio (`active / ledger`) reported per chain status. Catalogue coverage: every issue in section 7 has at least one golden case or an explicit "not testable" reason.

**Metrics per release:** citation validity (target 100 percent), seeded-issue recall, false alarms on
clean controls, PR-correction top-1 and top-3 accuracy, ledger correctness (exact on seeded cases),
run-to-run stability (3 runs), steps and tokens per property, and advocate rating of requisitions.
**Process:** mock-model tests for validator and guards (no model needed); live model on golden set
nightly; shadow mode (AI output ignored by Engine C) until recall and false-alarm targets are met.
Regression invariant: with D off, Engine C output equals today's.

---

## 18. Failure modes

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

## 19. Build order

Because this is the issue-collection phase, the **catalogue review comes first and gates everything**.

| WP | Work | Model? | Gate |
|----|------|--------|------|
| P-1 | **Review and extend the issue catalogue (section 7)** with Bala and Claude; agree rules for PR compulsory / blank / `ROOT_DECLARED` | No | Catalogue frozen for v1 scope (issues in scope vs deferred) |
| P0 | Prerequisites: export `ec_serial`, `source_page`; persist deed/EC page text; stable `rid`; single classifier (tracer); lender key map file; village/survey alias data | No | Engine C baseline unchanged |
| P1 | Data-prep layer: row cards, indices (survey tree, boundary group, unit key, extent, names), name-variant generator, unit converter, redaction | No | Retrieval unit tests on golden ledgers |
| P1b | **Elimination funnel** (T0-T3), chain-link status (PROPER/WEAK/BROKEN), `ec_elimination_log.json`, tripwire scan, widening rings and stop rules | No | Funnel safety metric: zero relevant rows `ELIMINATED` on G01-G48; reduction ratio measured on the real 203-row EC for 1579/2021 |
| P2 | Tool server (`get_overview`, `get_rows`, `get_deed`, `get_eliminated`, `widen`, `name_variants`, `get_coverage`), extent ledger with checks, validator, guard, trace store, mock model | Mock only | Validator/guard/ledger tests |
| P3 | S1 and S2 live in **shadow mode** (AI output ignored by C), golden set + advocate set | Yes | Recall, false-alarm, token targets |
| P4 | `request_search` loop (2 rounds) wired to B; S3 escalation | Yes | Guard tests; live run only on owner approval |
| P5 | Engine C reads validated findings; dossier section; PR-correction hand-off to Engine A | Yes | Regression: D off = today |
| P6 | Playbook governance, monthly `OTHER` and catalogue review, pricing from measured tokens | Optional | Later |

No live portal call and no live AI call is part of P-1 to P2 (P1b included).

---

## 20. Open questions for Claude

1. **Deed text:** is there a free public route to the full deed body or scan so death, POA and court
   recitals can be read? If not, is `CANNOT_DETERMINE` plus requisitions acceptable for those issues in v1?
2. **AI-led, Python-guarded:** do you agree with this split? Which checks must stay in Python even in an
   AI-led design (we propose: arithmetic, units, citations, search guard, CLEAR ban)?
3. **Agentic loop design:** are the tools in section 9.1 the right set, and are the step caps (25 / 15)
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
    PR-correction accuracy gates moving from shadow mode to production? Are G01-G48 the right scenarios;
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

**Added in v3 (funnel, widening, catalogue):**

15. **PR compulsory:** is the interpretation right: missing/blank/unconfirmed PR is **blocking** (no better than `INCONCLUSIVE` / conditional with a requisition) until a PR is confirmed or a root is declared? Who may declare `ROOT_DECLARED` (AI proposal + user, or advocate only)?
16. **Certain vs probable:** do you agree with the C1 definition (both fields present, same qualifiers, no exception, hard discriminator or rule of two)? Is the rule of two for boundaries right, or should four-boundary mismatch never eliminate and only park?
17. **Plot/flat elimination:** the rule needs reliable qualifiers (layout, ward, block). Where do we get the layout name reliably, and what is the fallback when only a plot number exists?
18. **Sibling sub-divisions:** park only (our proposal) or eliminate when the chain is `PROPER`? What evidence makes sibling elimination safe (survey sub-division dates, UDR data)?
19. **Rings:** are R1-R6, the break-type ordering, delta of 6 months, 60 rows per ring and 150 per link sensible? Should widening be fully automatic for a `BROKEN` link, or require AI justification?
20. **Tripwire:** is a name-variant and cited-doc scan over the eliminated pool enough as a safety net, or should a sampled AI audit of eliminated rows run in production (cost vs safety)?
21. **Reversibility / audit:** is an append-only elimination log plus deterministic re-run enough for advocate-level audit? Should the user-facing report list eliminated counts by reason?
22. **Catalogue scope:** which of the 81 issues are in v1 scope, which are detect-and-requisition only, and which are deferred? What is missing (for example NRI, HUF, Tamil Nadu-specific tenures, temple lands, mutations/patta mismatches)?
23. **Counsel input:** which catalogue rows depend on statute or case law (HR&CE, assignment/Panchami, ceiling, acquisition, probate territory rules, minors, 47A)? Who gives the authoritative rule text to put in the playbook?
24. **Data sources outside the EC:** patta/chitta, UDR/TSLR maps, SRO jurisdiction history, village alias lists, e-courts, DRT, DTCP/CMDA approvals: which can we legally and technically use, and which stay as requisitions only?
25. **Measured reduction:** may we run the funnel offline on the real 203-row 1579/2021 EC and the 192-row ledger to measure the reduction ratio before freezing the thresholds (no portal or AI call needed)?
