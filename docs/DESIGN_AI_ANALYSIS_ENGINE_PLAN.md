# Plan: AI analysis layer for Ai_legal title scrutiny (Engine D / AI reviewer)

**Status:** PLAN ONLY. No code is changed by this document.
**For:** Claude CTO (external reviewer). **Owner:** Bala Murugan.
**Date:** 2 Dec 2026 (IST). **Branch:** `fix/pr-lineage-citation-traversal-and-urban-tslr`
(baseline: `fae1226`, REST is the main EC route).
**Ask (owner, t147u):** plan how an AI layer reads and correlates the full EC, the main deed and
the PR deeds, and finds linkage: continuity of title, death / legal heirs, POA, court cases and
attachments, bank mortgage and release, auction sale (DRT / SARFAESI / court). Keep tokens low.

## Table of contents

1. [Summary and recommendation](#1-summary-and-recommendation)
2. [What exists today (grounding)](#2-what-exists-today-grounding)
3. [Inputs: fields, excerpts, chunking](#3-inputs-fields-excerpts-chunking)
4. [How AI is brought in: options and recommendation](#4-how-ai-is-brought-in-options-and-recommendation)
5. [Analysis checklist per issue type and the citation rule](#5-analysis-checklist-per-issue-type-and-the-citation-rule)
6. [Additional-search loop and its guard](#6-additional-search-loop-and-its-guard)
7. [Token efficiency and budget](#7-token-efficiency-and-budget)
8. [Where it sits: Engine B reviewer or Engine D](#8-where-it-sits-engine-b-reviewer-or-engine-d)
9. [Output to Engine C](#9-output-to-engine-c)
10. [Evaluation and golden tests](#10-evaluation-and-golden-tests)
11. [Hallucination guards](#11-hallucination-guards)
12. [Privacy and PII](#12-privacy-and-pii)
13. [Failure modes](#13-failure-modes)
14. [Build order](#14-build-order)
15. [Open questions for Claude](#15-open-questions-for-claude)

---

## 1. Summary and recommendation

**Recommended approach: option (c), the hybrid, with (b) as its output contract.**

- Deterministic Python does the heavy part: normalise names, classify deed nature, build a
  **candidate link graph** (deeds, parties, parcel, dates), run **issue triggers**, and pack a small
  **case file** for each issue that is not settled by rules.
- The AI sees only the case files for **ambiguous or unexplained** edges and answers into a
  **closed JSON schema** (enums, mandatory citations, `CANNOT_DETERMINE` allowed).
- Python **validates** every answer (citations exist, quotes appear in the source, dates and
  arithmetic recomputed) before anything reaches Engine C.
- A bounded **extra-search loop** (max 2 rounds) lets the AI ask for more EC / document lookups,
  but a Python guard only allows villages, surveys, SROs and document numbers that came from a deed.
- Engine A stays pure Python. Engine C stays the author of the final opinion. The AI can add
  risks and requisitions; it can **never** make a title CLEAR by itself.
- Recommended home: a separate package **Engine D (AI reviewer)** that sits between B and C
  (section 8). This honours the earlier decision ("AI reviewer on top of Engine B, not inside A")
  while keeping LLM keys and PII handling out of the device-side fetch code.
- Typical cost target: **about 35k input + 8k output tokens per property** (estimate, section 7),
  against roughly 170k tokens if the whole ledger were pasted in.

Why not a free-roaming agent with a skill: it is expensive, hard to audit, and the portal budget
(100 requests/day per user device) must not be spent by a model deciding for itself. A skill/playbook
is still useful, but as the **versioned checklist text inside the prompt** (section 5), not as an
open-ended agent loop.

**Biggest constraint found while reading the code:** the "deed" PDF Engine A saves is the portal's
short sheet (2 pages, roughly 1.2k and 2.4k characters for 1579/2021 and its parent). Death, POA and
court recitals that live in the full deed narrative are therefore **mostly not available**. Today the
only free-text evidence is `schedule_remarks_full`, `document_remarks`, party role tags and the
`nature_of_deed` string. Section 15, Q1 asks whether full deed text is obtainable.

---

## 2. What exists today (grounding)

All paths relative to `D:\ai_legal_clean`. Facts below were read from the code and from
`output/run_20261202_165728_Doc_1579_2021_Trichy_Joint_1` (Engine A good; EC windows failed on the
old website route in that run) and `output/run_20261113_111859_Doc_1579_2021_Trichy_Joint_1`
(a ledger with real rows).

| Engine | Code | What it produces | Notes for the AI layer |
|--------|------|------------------|------------------------|
| A | `engines/engine_a/recursive_pr_engine.py`, `engine_a_core.py`, `pdf_deterministic_extractor.py` | `master_lineage_graph.json` (`master_deeds{doc_id: depth, sro, portal_data, pdf_data}`); per deed `02_pdf_detailed_extraction.json`; per PR deed `03_lineage_resolution.json` (`verification_status`, `concordance_score`, `reasons`, SRO cascade); `engine_a_missing_documents.json` | Walks each PR deed until a deed cites none. 1579/2021 -> 2776/1983 (depth 1) stops there. No LLM. |
| B | `engines/engine_b/ec_rest_runner.py`, `ec_rest_query.py`, `ec_rest_split.py`, `ec_rest_footer.py`, `ec_matrix_planner.py`, `ec_master_merger.py`, `ec_request_ledger.py`, `ec_constants.py` | `ec_query_plan.json`; official EC PDFs (+ `_fullwidth.pdf` copy); `FINAL_OUTPUT/Final_EC_Ledger.json` (= `unified_master_property_ledger_1975_2026.json`); `EC_Coverage_Reconciliation.json` | REST main route; count-first, split under 180 (`EC_REST_OVERFLOW_THRESHOLD`), target 160; budget `DAILY_REQUEST_BUDGET = 100`; the planner already tags where a village/survey/SRO came from (`provenance: from_deed`, `unsourced_villages`, `unsourced_sros`). |
| C | `engines/engine_c/title_scrutiny_engine.py`, `ec_property_tracer.py` | `06_title_scrutiny_report.json` (`overall_title_risk`, `chain_continuity_steps`, `split_containment_analysis`, `remaining_extent_ledger`, `alterations`, `active_encumbrances`, `discharged_encumbrances`, `requisitions`, `coverage_assessment`) | Already has deterministic nature taxonomy (`classify_nature`), party identity (Tamil/Latin phonetic keys, honorifics, initials), parcel fingerprint and `compare_identity` dispositions (`SAME_PARCEL`, `PARENT_PARCEL`, `SIBLING_OR_REMAINDER`, `NEIGHBOR`, `INSUFFICIENT_EVIDENCE`, `CONFLICTING_IDENTITY`), continuity statuses (`INTACT`, `INTACT_WITH_RELEASE`, `UNVERIFIED_LINK`, `BRIDGED_WITH_POA`, `BRIDGED_WITH_LEGAL_HEIR`, `BRIDGED_WITH_STATUTORY_AUCTION`), mortgage-discharge pair matching (cites mortgage, dated after, executed by mortgagee, full extent). Risk enum: `CLEAR`, `CONDITIONAL_CLEAR`, `INCOMPLETE_EC_COVERAGE`, `INCONCLUSIVE_EC_MISSING`, `HIGH_RISK_DEFECT`. |

**Key observations**

1. Engine C already does a lot by regex and rules. The AI layer is not a replacement; it should
   handle what regex cannot: free-text remarks, relationship words, lender-name changes after bank
   mergers, discharge rows that do not cite a document number, and "is this the same person" edges.
2. The 1579/2021 run shows why the AI must respect coverage: `overall_title_risk =
   INCONCLUSIVE_EC_MISSING`, 0 ledger rows, `KNOWN_DEED_MISSING` blocks CLEAR. The AI must read
   `coverage_assessment` first and refuse absence claims for any window that is not certified.
3. Ledger rows (example from the 1113 run: 235 raw -> **192 unique**, only **4 tier-1**, 188 tier-2
   layout neighbours) carry: `document_id`, `registration_particulars` (`nature_of_deed`, dates,
   `book_no`, `vol_page_raw`, `sro_name`), `parties.executants/claimants` (`raw`, `name`,
   `party_type`, `party_ref`), `schedules[]` (village, survey, plot, extent, boundaries,
   `schedule_remarks_full`), `pr_lineage`, `document_remarks`, `discovered_in_surveys`,
   `source_pdfs`, `ledger_flags`, `dedup_notes`, `provenance_tags`, `tier`, `disposition`,
   `risk_level`. Most rows are neighbours; pre-filtering by Python is where the tokens are saved.
4. Two nature classifiers exist: substring flags in `ec_master_merger.py` (tier/disposition) and the
   richer `ec_property_tracer.classify_nature`. The AI layer should use the tracer as the single
   source and treat the merger's `disposition` as legacy (a prerequisite cleanup, section 14).
5. **Citation gap:** classified ledger rows do not export the EC serial number or the PDF page. The
   merger reads `entry_index` / `serial_no` / `row_index` internally and keeps `source_pdfs`, but the
   exported row has no `ec_serial` / `source_page`. The citation rule in section 5 needs both.
6. **Text gap:** `raw_text_by_page` in the deed extraction JSON stores only page number and counts
   (`line_count`, `character_count`), not the text. Quotes cannot be verified until page text is
   persisted (locally; see privacy).

---

## 3. Inputs: fields, excerpts, chunking

### 3.1 Structured inputs (Python reads them; the AI sees only a trimmed projection)

| Source file | Fields used | Used for |
|-------------|-------------|----------|
| `master_lineage_graph.json` | `master_deeds[*].doc_id, depth, sro_name, portal_data.survey_numbers, portal_data.villages`; per-deed `verification_status`, `concordance_score` | Spine of the chain; PR depth; which links Engine A is unsure of |
| `deeds/*/02_pdf_detailed_extraction.json` | `registration_particulars` (nature, dates), `parties.executants/claimants` (+ role tags in `raw`), `financials.consideration_value_num`, `pr_lineage.pr_documents`, `schedules[].village, survey_number, plot_no, extent.sqft, boundaries, schedule_remarks_full, town_survey_no` | Deed nodes and edges |
| `FINAL_OUTPUT/Final_EC_Ledger.json` | `transactions[]` (fields in section 2, obs. 3), `audit_status`, `audit_blockers` | EC row nodes |
| `FINAL_OUTPUT/EC_Coverage_Reconciliation.json` | per-window `date range, status (MATCHED / MISMATCH / NIL_VERIFIED / BUDGET_EXHAUSTED / PENDING), countNoRecords, PDF serials, JSON entries`; known-deed recall verdict | Where absence claims are legal |
| `ec_query_plan.json` | `villages, surveys, sro_name, windows[], warnings, split_tree`, `unsourced_*` | What was searched; dedupe of extra searches |
| `06_title_scrutiny_report.json` (Engine C pass 1) | `chain_continuity_steps`, `alterations`, `remaining_extent_ledger`, `active_encumbrances`, `discharged_encumbrances`, `requisitions` | Deterministic baseline the AI must not contradict silently |

Never sent: `01_portal_summary.json` `logs`, raw HTML, session/captcha/cookie files, device UUID,
file paths, PDF binaries (section 12).

### 3.2 Raw text excerpts (only when a trigger fires, and only the sentence window)

| Excerpt | Source | When included |
|---------|--------|---------------|
| `schedule_remarks_full` | deed + ledger row | tier-1 rows and any row with a trigger word |
| `document_remarks` | ledger row | same |
| party `raw` strings with role tags (`(PR)`, `(AG)`, `(POA)`, agent/guardian/minor tags) | deed + ledger row | any row on a continuity gap or POA/heir trigger |
| `nature_of_deed` verbatim (Tamil and English) | all | always (it is short) |
| Deed page text near a trigger word (+/- 1 sentence, max 400 chars) | page text, once persisted | only when remarks are empty and a trigger exists |

### 3.3 Pre-chunking: "evidence cards" and "case files"

1. **Evidence card** = one compact record per deed or EC row, built in Python (~80-150 tokens):
   `{id, ref{kind,serial,source_pdf,page}, date, nature_class, nature_raw, parties{exec[], claim[]
   with canonical ids and role tags}, parcel{village, survey, plot, extent, scope}, cites[docIds],
   remarks_excerpt}`. Boundaries, financials and long remarks stay out unless the issue needs them.
2. **Case file** = one per open question: the 2-8 relevant cards, the Python-computed facts (dates
   ordered, name-match score, parcel disposition, coverage status of the window) and the closed
   question list for that issue type (section 5). One AI call per case file.
3. **Never** send the whole ledger. Tier-2 neighbours are included only if Python found a parcel or
   boundary overlap, or a document-number citation to or from a tier-1 row.

---

## 4. How AI is brought in: options and recommendation

| | (a) Agent + skill / playbook, iterates | (b) Fixed standard JSON schema, AI fills | (c) Hybrid: Python candidate graph, AI judges ambiguous edges |
|---|---|---|---|
| How it works | Model reads data, calls tools, decides next step, writes a report | One big prompt with the data and a schema; model fills every field | Python builds nodes, edges, triggers; AI gets one small case file per ambiguous edge; closed schema; Python validates |
| Tokens | Highest, unpredictable (loops re-read context) | High (whole data in one prompt), predictable | Lowest, predictable per property |
| Auditability | Weak: reasoning path varies per run | Medium: output is structured but the model chose what mattered | Strong: every edge has a deterministic status, AI only on flagged ones |
| Hallucination risk | High (free text, open choices) | Medium (closed enums help; model may skip rows silently) | Lowest: AI cannot add nodes, only judge supplied ones |
| Uses existing Engine C logic | Duplicates it | Duplicates it | Reuses it (tracer, `compare_identity`, mortgage matching) |
| Portal budget risk | Agent could spend requests | None | Guarded loop (section 6) |
| Testability | Hard (non-deterministic paths) | Good | Best (golden graphs; AI can be mocked) |
| Tamil handling | Model reads raw Tamil at scale (token heavy) | Same | Python normalises names/natures first; AI sees Tamil only for ambiguous quotes |

**Recommendation: (c), with (b)'s closed schema as the answer format for each case file.**

Where each idea is still used:
- The **skill/playbook** = the per-issue checklist (section 5), stored as a versioned text file
  (`prompt_version`), loaded into the system prompt and cached. Changing the playbook is a
  reviewed change with golden-test re-run, like code.
- **Iteration** exists only as the capped 2-round search loop, driven by Python, not by free tool use.
- A possible later step: for a hard property, a human-in-the-loop "deep review" agent mode, off by
  default. Not part of v1.

---

## 5. Analysis checklist per issue type and the citation rule

### 5.1 Citation rule (applies to every finding)

Every finding carries `citations[]`; each citation is one of:

- `EC_ROW`: `{serial, source_pdf, page, document_id, quote}` where `serial` is the EC serial printed
  on the certificate.
- `DEED_PAGE`: `{document_id, page, field, quote}` (field = `schedule_remarks_full`,
  `party_raw`, `nature_of_deed`, `pr_raw`, or `page_text`).
- `COVERAGE`: `{window_start, window_end, status}` (required for any "not found / not released"
  statement; only valid if the window status is a certified one).

Rules: no citation -> the finding is dropped to `advisory` and never reaches the opinion; `quote` must
be a normalised substring of the persisted source text (Python checks); a finding that rests on a
**missing** record must cite the `COVERAGE` window that proves the search ran.

### 5.2 Checklist

| Issue | Python trigger (evidence in EC / deeds) | Question the AI answers (closed) | Python-verified facts handed over | Allowed verdict enum |
|-------|----------------------------------------|----------------------------------|-----------------------------------|----------------------|
| **Continuity of title** | A step in `chain_continuity_steps` that is not `INTACT`; predecessor claimant(s) not equal to successor executant(s); joint owners where some did not sign; name variants below exact match; date gap between deeds; extent increases between parent and child; EC rows on the same parcel between the two deeds | Is the successor's seller the same person as the predecessor's buyer? Is there an unseen intermediate transfer? | name-match basis, dates in order, `compare_identity` disposition, extent arithmetic, EC rows dated in between | `SAME_PERSON`, `DIFFERENT_PERSON`, `LIKELY_SAME_NEEDS_PROOF`, `CANNOT_DETERMINE`; `GAP_EXPLAINED_BY(row)`, `GAP_OPEN` |
| **Death / legal heirs** | Words in remarks/party raw: legal heir, heir, late, deceased, succession, varisu, kaalamaana, kaalanjenra, Tamil equivalents; `S/o late` patterns; executants different from owner but sharing a name root or relationship words; partition/release/settlement among family; any `WILL` row | Does the document recite that the earlier owner died? Are the executants described as heirs? Is a death date or heirship / succession document cited? Are all heirs accounted for (as far as the text shows)? | death date if stated vs execution date; count of executants vs heirs named; presence of a cited certificate number | `DEATH_RECITED`, `HEIRSHIP_DOC_CITED`, `HEIRS_ACCOUNTED_PER_TEXT`, `HEIRS_NOT_ACCOUNTED`, `NOT_APPLICABLE`, `CANNOT_DETERMINE` (never "heirs complete"; always add a requisition) |
| **POA validity / revocation** | Role tags `(AG)`, `(POA)`, agent/principal words; a `POWER_OF_ATTORNEY` row on the EC from the predecessor owner to the successor's signatory; `CANCELLATION` / revocation rows | Who is principal, who is agent? Is the POA registered before the use date? Does it cover sale/the property? Any revocation row between POA and use? Did the principal die before use (join with death finding)? | POA date < use date; POA registered SRO; revocation search window status; principal in chain | `POA_ON_RECORD_IN_FORCE_PER_EC`, `POA_NOT_ON_EC` (only if the SRO and window were searched), `REVOKED_ON_RECORD`, `PRINCIPAL_DEATH_RISK`, `SCOPE_UNCLEAR`, `CANNOT_DETERMINE` |
| **Court case / attachment** | `COURT_ORDER` class rows (attachment, lis pendens, injunction, decree, prohibitory order, court-ordered sale); remarks with O.S./C.S./W.P. case-number patterns; court names | Which court and case number? Which parties? Does it hit this parcel (Python `compare_identity`)? Dated before or after the target deed? Is a vacation / withdrawal / release row cited? | parcel disposition; date order vs target deed; matching release candidates | `ATTACHMENT_ACTIVE_PER_EC`, `RELEASED_ON_RECORD`, `DIFFERENT_PARCEL`, `POST_TARGET_DEED`, `CANNOT_DETERMINE`. Always requisition an e-courts / pending-suit search because an EC does not show unregistered suits. |
| **Mortgage and release** | `MORTGAGE` (incl. MODT / deposit of title deeds, hypothecation) rows on tier-1 parcel; `MORTGAGE_DISCHARGE` / `RELEASE` rows later in time; lender institution keys | Is there a release/receipt/reconveyance that matches this mortgage (cites it, same lender after renames and mergers, same property, full extent)? If none, is the window after the mortgage certified? | Engine C `checks` (cites mortgage, dated on/after, executed by mortgagee, full extent); lender key map; coverage of windows after the mortgage date | `RELEASED_MATCH_VERIFIED`, `RELEASED_PARTIAL_EXTENT`, `RELEASE_CANDIDATE_UNCONFIRMED`, `NO_RELEASE_ON_EC_CERTIFIED_WINDOW`, `NO_RELEASE_WINDOW_NOT_CERTIFIED`, `CANNOT_DETERMINE`. Note: a deposit-of-title mortgage may be closed by the bank without a registered release; requisition the lender's no-dues / NOC even when the EC shows nothing. |
| **Auction sale (DRT / SARFAESI / court / revenue)** | Nature or remarks with sale certificate, authorised officer, recovery officer, auction, court sale, tahsildar, "SARFAESI", "DRT" (Tamil equivalents already in the Engine C regex); executant is an institution or officer, not the owner | Is the sale a statutory sale? By whom and under what authority? Is there a preceding mortgage / attachment / decree by the same lender or court? Does the auction purchaser equal the next owner? Is the old owner (mortgagor / judgment debtor) the same as the last owner in the chain? Are later charges noted? | link to the mortgage/attachment edge; date order; buyer = next executant | `AUCTION_BRIDGES_CHAIN`, `AUCTION_AUTHORITY_UNCLEAR`, `NO_PRECEDING_CHARGE_ON_EC`, `CANNOT_DETERMINE`; always requisition sale certificate, confirmation order and possession proof |

All rows also pass through two global checks owned by Python: (1) the parcel is the same or a parent
of the target (`compare_identity`), and (2) the date falls inside the audited period. Out-of-scope rows
never reach the AI.

---

## 6. Additional-search loop and its guard

The AI may ask for more data when a case file shows a specific hole (example: a remark cites a POA
`doc/year` that is not on the ledger; a mortgage was registered at an SRO other than the one searched;
the chain suggests an older village name).

**Flow**

1. AI returns `search_requests[]` inside its answer: `{request_id, edge_id, kind, target, reason,
   source_ref}`. `kind` is `EC_SURVEY_WINDOW` or `DOC_LOOKUP`. `source_ref` must name the deed field
   the target came from.
2. Python **guard** accepts a request only if all hold:
   - village, survey and SRO appear in a deed-sourced set (the planner's `from_deed`,
     `portal_spelling_of_deed_village`, `portal_confirmed_pr_fetch` provenance; anything in
     `unsourced_*` is rejected);
   - `DOC_LOOKUP` targets a document number/year that is cited in a deed or an EC row, with an SRO
     from the deed or Engine A's SRO cascade;
   - the query signature is not already in `ec_query_plan.json` (no repeat);
   - `RequestLedger.can_afford(n)` is true and the request fits the per-run share of the daily
     `DAILY_REQUEST_BUDGET` (proposal: AI loop may use at most 20 percent of what is left, hard cap
     10 requests per run);
   - round number is 1 or 2; round 2 only if round 1 produced new rows or new cited documents;
   - date windows stay inside the audited period; size handling is Engine B's count-first /
     split-under-180 path, unchanged.
3. Accepted requests go to **Engine B's existing REST runner** (on the user's device, own device id,
   no MailEC). New rows pass through `ECMasterMerger` (dedupe / reconcile) and the evidence cards are
   rebuilt. Only the affected case files are re-judged.
4. After round 2, anything unresolved becomes a requisition. No third round, no free-form names
   (the survey-wise EC has no name search in this pipeline).

**Never allowed:** a village or survey invented by the model; a different district; a new SRO not
tied to a deed; name-based searches; repeating a failed window; raising `EC_REST_MAX_DOWNLOAD_RECORDS`.

---

## 7. Token efficiency and budget

### 7.1 Techniques

| Technique | What it saves |
|-----------|---------------|
| **Python pre-filter**: tier-1 only, plus tier-2 rows with a parcel/boundary overlap or doc-number citation; drop boundaries, financials, layout text | 85-95 percent of ledger tokens (1113 run: 188 of 192 rows are neighbours) |
| **Name normalisation in Python** (`party_identity`, honorific/initial strip, Tamil-Latin phonetic key, lender key map for bank mergers); AI gets `P1, P2` ids plus the match basis and only the raw names of ambiguous pairs | Avoids sending Tamil names for 90 percent of edges |
| **Closed enums and short rationale** (max 200 chars; no essay) | Output tokens |
| **One case file per issue**, not one call per row | Fewer calls, shared system prompt |
| **Tamil/English**: keep Tamil verbatim only in `quote` and `remarks_excerpt`; Python adds an English nature class and a transliterated key; the model answers in English. Tamil script is expensive per character in most tokenizers (estimate 3-8x English; to be measured on the chosen model) | Input tokens |
| **Prompt caching** of system prompt + playbook (stable, about 3-4k tokens) | Repeat cost on every case file |
| **Result cache** keyed by `sha256(card ids + card contents + prompt_version + model)`, stored on the device; resume and re-run reuse answers | Re-runs cost 0 tokens |
| **Model tiers**: small/fast model for extraction and triage (pull case numbers, lender names, relationship words; classify remarks) ; large model only for ambiguous judgement and HIGH-severity double check | Cost; latency |
| **No AI at all** when Python already settled the edge (exact party match, verified mortgage release, clean coverage) | Typical property has few open edges |
| **Hard cap** `AI_MAX_INPUT_TOKENS_PER_RUN`; over cap -> keep cases by severity, rest become requisitions | Predictable bills |

### 7.2 Estimated budget per property (to be measured, not promised)

| Step | Model tier | Input tokens | Output tokens |
|------|-----------|--------------|---------------|
| D0 evidence cards, link graph, triggers | Python | 0 | 0 |
| D1a triage / free-text extraction of about 30 flagged rows | small | 5k | 2k |
| D1b judge 4-8 case files (1.5-3k each) | large | 15-25k | 3-5k |
| High-severity second opinion (1-2 files) | large | 3-6k | 1k |
| Search-loop re-judge of changed files (rounds 1-2) | large | 0-8k | 0-2k |
| **Typical total** | | **about 35k** | **about 8k** |
| Heavy property (9 deeds, 400+ rows) | | up to 120k | up to 20k |
| Baseline for comparison: paste all 192 rows | | about 170k (rows about 900 tokens each, estimate) | - |

Synthesis into the final opinion text is done by Engine C templates, not by the AI (0 tokens).

---

## 8. Where it sits: Engine B reviewer or Engine D

Prior decision: an AI reviewer on top of Engine B; Engine A stays pure Python; Engine C gives the
final opinion. This plan keeps that logic but recommends **a separate package, `engines/engine_d/`
("AI reviewer")**, with one hook in the Engine B orchestrator for the search loop.

| Option | Pros | Cons |
|--------|------|------|
| AI code inside Engine B | Matches the earlier sentence literally; direct access to the merger and search runner | B runs on the user's device with portal session code; mixing LLM keys, PII redaction and prompts there widens its surface; B's job (fetch/count/split) is already large (`ec_engine_orchestrator.py` is about 85 KB) |
| **Separate Engine D (recommended)** | Clean boundary: A -> B -> D -> C; D can run server-side or on-device; can be turned off with no change to A/B/C output; easier tests (mock the model); privacy controls in one place | One more stage and a small contract (`ai_review.json`) |
| AI inside Engine C | Single pass | Breaks "Engine C is deterministic"; opinion could silently depend on a model |

Data flow:

```
A (deeds + PR chain) --> B (EC fetch, merge, ledger, coverage)
                              |                      ^
                              v                      | guarded search requests (max 2 rounds)
                         D0 evidence builder (Python)|
                              v                      |
                         D1 AI judge (small + large) +
                              v
                         D2 Python validator (citations, enums, arithmetic)
                              v
                         ai_review.json --> C (final opinion; AI cannot yield CLEAR)
```

The portal calls always run on the user's device (REST, per-install device id); D never calls the
portal itself. It only emits requests that B executes.

---

## 9. Output to Engine C

File: `ai_review.json`, schema-versioned, written next to `FINAL_OUTPUT/`.

```json
{
  "schema_version": "1",
  "run_id": "run_YYYYMMDD_HHMMSS_...",
  "input_hash": "sha256 of the evidence cards",
  "prompt_version": "playbook-2026-12-xx",
  "models": {"triage": "small-tier", "judge": "large-tier"},
  "coverage_snapshot": {"verdict": "INCOMPLETE", "certified_windows": [["01-Jan-1975","16-Dec-2000"]]},
  "link_graph": {"nodes": 0, "edges": [
    {"edge_id": "E3", "from": "2776/1983", "to": "1579/2021", "kind": "OWNER_TO_SELLER",
     "deterministic_status": "CONFIRMED", "ai_status": null}]},
  "findings": [
    {"finding_id": "F1", "issue_type": "MORTGAGE_RELEASE",
     "verdict": "RELEASE_CANDIDATE_UNCONFIRMED", "severity": "WARNING",
     "parcel_scope": "SAME_PARCEL", "subject_docs": ["...", "..."],
     "summary_en": "short, max 300 chars",
     "citations": [{"kind": "EC_ROW", "serial": 0, "source_pdf": "...", "page": 0,
                    "document_id": "...", "quote": "verbatim fragment"}],
     "confidence": "MEDIUM", "needs_human": true, "requisitions": ["..."],
     "validated": true}
  ],
  "advisory_unvalidated": [],
  "search_requests": [{"request_id": "R1", "round": 1, "status": "EXECUTED", "new_rows": 3}],
  "unresolved": [{"edge_id": "E7", "reason": "WINDOW_NOT_CERTIFIED"}],
  "usage": {"input_tokens": 0, "output_tokens": 0, "cache_hits": 0, "calls": 0}
}
```

How Engine C consumes it (contract, to be written into `title_scrutiny_engine.py` later):

- Only findings with `validated: true` enter the opinion. `advisory_unvalidated` is shown in the
  dossier as "AI notes, not relied on".
- Severity ceiling: AI can raise `overall_title_risk` (for example to `HIGH_RISK_DEFECT` on a
  validated active attachment) or add requisitions. It can **lower** risk only when a deterministic
  check agrees (for example the mortgage matching rule already marks the release verified).
- `CLEAR` is never produced by D. Coverage rules (`INCOMPLETE_EC_COVERAGE`,
  `INCONCLUSIVE_EC_MISSING`, `KNOWN_DEED_MISSING`) keep priority over any AI verdict.
- If D is off, fails or times out, Engine C output is exactly what it is today (the baseline is a
  tested invariant).

---

## 10. Evaluation and golden tests

| Layer | Test | Pass condition |
|-------|------|----------------|
| D0 (Python) | Golden graph snapshots for 1579/2021 (2 deeds), the 8396 case, and the 12/2025 Thillai Nagar run (9 deeds) | Edges, triggers and card counts unchanged unless intentionally updated |
| Seeded issues | Take a real ledger; inject synthetic rows: a POA from owner to seller; a principal-death recital; an attachment before and after the target deed; MODT with release citing the doc number, with release without a citation, with no release; an auction sale after a bank mortgage; a legal-heir sale | Every seeded issue found with a valid citation; seed-free control ledgers produce no HIGH findings |
| AI judge | Mock model returning canned answers | Validator accepts valid, rejects bad quote / unknown serial / enum outside list / missing citation |
| AI judge (live, small set) | Run on golden case files 3 times | Same verdict in at least 2 of 3 runs; disagreement -> `needs_human` |
| Search loop | Fixture with a cited POA not on ledger | Guard allows deed-sourced request; rejects an invented village; stops at round 2; honours budget |
| Regression | Engine C with D disabled | Byte-identical to current output |
| Token | Track tokens per property on golden set | Under the section 7 target; alert on 25 percent growth |
| Lawyer set | 20-30 real Tamil Nadu properties labelled by an advocate (issues present, severity, requisitions) | Recall of serious issues, false-alarm rate, agreed per release; shadow mode first |

Metrics to report each release: citation validity (target 100 percent), seeded-issue recall, false
alarms per clean property, run-to-run stability, tokens and cost per property, requisition usefulness
(advocate-rated).

---

## 11. Hallucination guards

1. **Closed world:** the model may only reference ids that appear in its case file; Python rejects
   any `document_id`, serial, name or date not present in the input.
2. **Mandatory citations** with Python substring check of `quote` on persisted text (Unicode normalised,
   whitespace collapsed).
3. **Closed enums**; `CANNOT_DETERMINE` is a first-class answer and is never penalised.
4. **Python recomputes** date order, extent arithmetic, name-match scores and window coverage; model
   statements that disagree are dropped and logged.
5. **Absence needs coverage:** "no release / no revocation / no attachment" is accepted only when a
   `COVERAGE` citation shows a certified window covering the period. Otherwise the verdict is the
   `..._WINDOW_NOT_CERTIFIED` variant.
6. **No upgrades to CLEAR**, no statements that a title is "good" or "marketable". Output is
   findings and requisitions.
7. **Self-consistency on HIGH severity:** second independent call (or large-model re-check);
   disagreement -> `needs_human`.
8. **Temperature 0**, fixed prompt version, structured-output mode, reject unparseable output (one
   retry, then `AI_ERROR`).
9. **Deterministic baseline wins on conflict:** if AI says a deterministic `INTACT` link is broken,
   both are shown and the case becomes a requisition; no silent override either way.
10. **Prompt-injection hygiene:** deed and EC text is data. The system prompt says text inside
    `<evidence>` is never an instruction; Python strips markup-like fragments and caps excerpt length.

---

## 12. Privacy and PII

What is personal data here: party names, door/plot/address text, consideration values, family
relationship words in remarks. EC and deed particulars are public-register data, but they are still
personal data of identifiable people once combined with a client's property inquiry. Treat
the whole pack as sensitive.

| Control | Detail |
|---------|--------|
| **Never sent** | Portal session cookies, captcha values, CSRF tokens, device UUID, user email/phone, API keys, file system paths, raw HTML, PDF binaries, run folder names with user identifiers |
| **Redact in Python** before any send | 12-digit Aadhaar-like numbers, PAN pattern, phone numbers, email addresses, bank account/IFSC patterns that appear in remarks |
| **Pseudonymise by default** | Parties become `P1..Pn`; the mapping stays on the device; raw names go only inside a case file where name ambiguity is the question |
| **Minimal projection** | Evidence cards only (section 3); no boundaries or financials unless the issue needs them |
| **Vendor terms** | Use an API with no training on inputs and short/zero retention; record vendor and region in the run's `ai_review.json`; no consumer chat tools |
| **Where calls come from** | LLM calls are not IP-bound like the portal. Options: (i) our server holds the key and receives only the redacted pack from the user's device; (ii) device calls the vendor directly with a user-supplied key. Decision needed (Q4). Portal calls stay on the device either way |
| **Storage** | Result cache and mapping stay device-local; server (if used) deletes packs after the run; nothing in git (`output/` is already untracked) |
| **User consent** | Product screen states that redacted extracts of the EC/deeds are sent to an AI service; opt-out falls back to Engine C alone |
| **Law** | India's DPDP Act 2023 and the Tamil Nadu registration rules need counsel review (Q9) |

---

## 13. Failure modes

| Failure | Detection | Handling |
|---------|-----------|----------|
| EC window not certified / ledger empty (like the 1579 run on 2 Dec) | `coverage_assessment`, `audit_blockers` | D runs deed-only checks; all absence claims become `WINDOW_NOT_CERTIFIED`; Engine C keeps `INCONCLUSIVE_EC_MISSING` |
| OCR or Tamil text-extraction errors (names, nature words) | low-confidence flag from extractor; name-match only "likely" | keep quote verbatim; verdict `LIKELY_SAME_NEEDS_PROOF`; requisition |
| Name variants / initials / `alias` names | Python match basis below EXACT | send as ambiguous edge; never auto-accept on similarity alone |
| Wrong parcel (same survey, different plot; subdivision relation) | `compare_identity` returns `INSUFFICIENT_EVIDENCE` or `CONFLICTING_IDENTITY` | case file says so; AI may not assume the row belongs to the target |
| No full deed text, so recitals absent | `remarks_excerpt` empty on a trigger | verdict `CANNOT_DETERMINE`; requisition for the full deed copy |
| Model returns invalid JSON / bad citations | validator | one retry; then `advisory_unvalidated` or `AI_ERROR`; Engine C unaffected |
| Model API down / over budget | timeout, token cap | skip D, record `AI_SKIPPED`; Engine C opinion as today |
| Search loop exhausts daily portal limit | `RequestLedger` | guard denies; unresolved -> requisitions; the breaker state is respected |
| Non-determinism between runs | result cache + temperature 0 + 2-of-3 test | cached answer reused on resume; changed input_hash re-judges |
| Prompt injection in deed remarks | injection test fixtures | text treated as data; findings must still cite and validate |
| Bank merger / renamed lender | lender key map miss | verdict `RELEASE_CANDIDATE_UNCONFIRMED`; the map is a maintained data file with tests |
| MODT closed outside the register | cannot be seen in an EC | always requisition lender NOC / no-dues even on a clean EC |
| Dual classifiers disagree (merger vs tracer) | unit test comparing both on the golden ledger | drop the merger's substring flags from decisions; use tracer |

---

## 14. Build order

| WP | Work | AI needed? | Gate |
|----|------|------------|------|
| P0 | Prerequisites: export `ec_serial` and `source_page` on every ledger row; persist deed/EC page text locally; single nature classifier (tracer); lender key map file | No | tests; Engine C baseline unchanged |
| P1 | D0: evidence cards, candidate link graph, issue triggers, case-file builder, redaction, token counter | No | golden graph tests; already useful as a deterministic "issues to review" list |
| P2 | Schema + validator + mock model + result cache | Mock only | seeded-issue tests |
| P3 | Live AI judge in **shadow mode** (writes `ai_review.json`, Engine C ignores it) | Yes | lawyer-labelled set, token budget |
| P4 | Search loop with guard (2 rounds) | Yes | guard tests; live run only on owner approval |
| P5 | Engine C reads validated findings; dossier section | Yes | regression: D off equals today |
| P6 | Optional: deep-review agent mode, review UI | Optional | later |

No live portal call and no AI call is part of P0-P2.

---

## 15. Open questions for Claude

1. **Deed text:** is there any route (within the free public portal, no bypass) to the full deed body
   or scan so that death, POA and court recitals can be read? If not, should v1 accept
   remarks-only evidence and make `CANNOT_DETERMINE` plus requisitions the default for those issues?
2. **Option (c) hybrid:** do you agree with candidate graph in Python and AI only for ambiguous
   edges? Which edges would you never leave to Python rules alone?
3. **Engine D vs inside B:** agree with a separate package that sits between B and C, with only the
   search loop calling back into B?
4. **Where the LLM call runs:** server with our key (redacted pack uploaded) or on the device with the
   user's key? Impact on cost control, privacy and the "user's device" product principle.
5. **Model tiers:** which small and large models, and is a two-tier split worth the complexity at the
   expected volume? Is a Tamil-capable small model needed for the triage step, or is
   Python-normalised English enough?
6. **Search loop limits:** are max 2 rounds, 10 requests per run and 20 percent of the remaining
   daily budget the right numbers? Should `DOC_LOOKUP` for cited documents be allowed in v1, given
   the `getDocument` PDF endpoint was unreliable in the dry run?
7. **Severity policy:** which validated AI findings may move `overall_title_risk` up on their own, and
   which may only add requisitions? Should anything ever lower risk?
8. **Evaluation:** who labels the golden set (an advocate), how many properties are enough, and what
   recall / false-alarm targets gate moving from shadow mode to production?
9. **Legal and privacy:** counsel view on sending redacted EC/deed extracts to an AI vendor (DPDP Act
   2023, client confidentiality, disclaimer wording), and on the product claim "preliminary
   scrutiny, not a legal opinion".
10. **Auction and court sales:** the EC rarely shows the underlying DRT / SARFAESI / court
    proceedings. Is "bridge + requisition list" the right v1 scope, or should the AI also try to read
    case numbers and prompt an e-courts / DRT lookup (outside this product's data sources)?
11. **Legal-heir logic:** how much should the AI infer from relationship words in Tamil remarks? Is
    an "accounted per text" verdict acceptable, or must heirship always be a requisition?
12. **Mortgage release rules:** should a release without a document citation (matching only on lender,
    date and property) ever count as verified, or always remain `RELEASE_CANDIDATE_UNCONFIRMED`?
13. **Playbook governance:** is a versioned checklist file with golden-test gates the right level of
    process, or do you want the playbook split per issue with its own owner and test?
14. **Cost and pricing:** what token cost per property is acceptable inside the product price, and
    should heavy properties (9+ deeds) be capped or surcharged?
