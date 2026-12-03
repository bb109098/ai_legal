# Session Meeting Notes — AI Legal Title Scrutiny Engine

- **Date:** Thursday, 3 December 2026
- **Time Window:** 11:43 IST – 17:51 IST (Asia/Calcutta, UTC+5:30)
- **Repository:** `D:\Cursor_Workspace\ai_legal`
- **Branch:** `cursor/rest-docwise-helper-e00b` (pushed to `origin`, HEAD `2c0f881`)
- **Test Suite Status at Close:** `599 passed, 10 skipped, 0 failed` (100% offline, zero network calls)

---

## 1. Commercial & Product Strategy Decisions

| Topic | Decision | Rationale / Notes |
| --- | --- | --- |
| **Base Product Tier (`BASE_199`)** | **₹199 deterministic title scrutiny bundle** | Core deliverable shipped in `FINAL_OUTPUT/` (`Scrutiny_Report.html/.json`, `Title_Tree.html/.json`, `ec_elimination_log.json`, `Final_EC_Ledger.json`, `EC_Coverage_Reconciliation.json`, `Bundle_Manifest.json`). Zero LLM cost per run; deterministic, auditable, and repeatable. |
| **Feature Sequencing: Patta before LLM** | **Build Patta / revenue-record integration before Engine D (AI/LLM)** | Patta / TSLR / FMB checks directly close real verification gaps in Tamil Nadu title scrutiny with hard authoritative data and zero hallucination risk; AI reasoning comes after. |
| **Go-to-Market Path** | **Controlled pilot before public launch** | Validate across multiple real property types (plots, apartments/flats, urban TSLR, layouts, mortgages/discharges) in a controlled pilot before opening publicly. |
| **₹3,000 Deep-Analysis Tier** | **Deferred** | Postponed until the ₹199 base tier + Patta layer are proven in pilot and the AI/LLM reasoning layer (Engine D) is built. |
| **Advocate / Lawyer Verification Tier** | **No lawyer tier for now** | Do not build a human-advocate marketplace or sign-off workflow in this phase. Keep the report explicitly framed as a Preliminary Title Scrutiny Report (with clear Advocates Act, 1961 disclaimer). |
| **Tamil Party Names in Report** | **Keep verbatim Tamil script in deterministic base tier** | Names such as `பாலமுருகன்` and `பேங்க் ஆப் பேராடா` remain verbatim from TNREGINET extracts. Inventing deterministic English transliterations risks introducing factual errors not sourced from the deed. Optional side-by-side romanized names are deferred to the future AI/LLM layer. |

---

## 2. Standing Rules & Operational Guardrails Confirmed

1. **No `MailEC` — ever.** Never invoke, wire, or fall back to `MailEC`.
2. **No live TNREGINET portal calls without explicit approval.** All engineering, testing, and `--analyze-only` workflows run strictly offline (`blocked_network()` enforces exit code `3` on any attempted socket/DNS call; unit tests enforce zero network access). Engine A's REST document-wise route stays feature-flagged off by default (`website+captcha` default) until a live REST test is explicitly approved.
3. **Installs and scratch workspaces on `D:` drive only.** Keep `C:` clean; all scratch runs, tools, and dependencies stay under `D:`.
4. **No secrets or local scratch probes in commits.** Never commit credentials, tokens, API keys, or untracked local probe scripts (`_probe_*.py`, `_run_*_once.py`).
5. **Zero invented values (Strict Grounding Rule).** Every displayed field, date, survey number, extent, party name, and EC search period must originate from extracted deeds/ECs. Legacy prototype unsafe defaults (synthetic `VALID_ANCESTRAL_ROOT`, guessed `-15`-year dates, hardcoded `CLEAR` ignoring EC coverage, treating `0.0` extent as congruent, default-retaining ambiguous records into pedigree) are explicitly prohibited.

---

## 3. Architectural & Technical Decisions

- **Engine A REST Document-Wise Route (Book 1 only):** Implemented behind `--doc-route rest` / `AI_LEGAL_DOC_ROUTE=rest` / `AI_LEGAL_REST_DOCWISE=1`, falling back to website only on unreachable/error (never on daily limit `1015`). Default remains `website` until live-approved.
- **Single Shared Extractor:** Consolidated duplicate `pdf_deterministic_extractor.py` copies across `engine_a`, `engine_b`, and `engine_c` into one canonical shared module (`engines/pdf_deterministic_extractor.py`) with `source_page`, `source_page_end`, and `ec_serial` provenance.
- **Deterministic Elimination Funnel (18 Canonical Audit Codes):** Classifies every EC transaction into `ACTIVE`, `PARKED`, or `ELIMINATED` (never deleting eliminated rows — all persisted in `ec_elimination_log.json`), backed by a Hard Safety Tripwire, 6-condition Boundary Rule of Two, and orientation-shift (rotation/swap) guard.
- **Frozen Engine C -> Engine D Handoff Contract:** Deterministic `HND-001..` candidate IDs, pinned sort key, and frozen per-reason `summary_facts` schema so the future AI/LLM layer plugs in cleanly without breaking base-tier outputs.
- **Verified Title Tree + Integrity Gate:** `Title_Tree.json` runs a 13-check deterministic self-verifier (`verify_title_tree`). If the tree fails to build, verify, or write, `overall_title_risk` is forced to `INCONCLUSIVE_TREE_VERIFICATION_FAILED` (never silently `CLEAR` or `CONDITIONAL_CLEAR`).
- **Two-Output HTML Split:**
  - `FINAL_OUTPUT/Scrutiny_Report.html` — Customer-facing 9-section advocate narrative report with inline SVG flow chart, official full TNREGINET SRO/district names (`engines/sro_official_names.py` backed by `data/tnreginet_official_sro_master.json`), EC search-period disclosure, and zero internal jargon / enum strings / filenames / QA counts.
  - `FINAL_OUTPUT/Title_Tree.html` — Clearly framed as an **Internal Technical Audit Trail** for advocate/QA review.
- **Single Source of Truth for EC Coverage:** `FINAL_OUTPUT/EC_Coverage_Reconciliation.json` (written by Engine B's `write_final_output`) is now authoritative for both Engine C (`load_coverage`) and `Bundle_Manifest.json`, eliminating coverage disagreements on legacy and `--ec-window` runs.

---

## 4. Chronological Work Log & Completed Work Packages (3 Dec 2026, IST)

| Time (IST) | Commit | Work Package / Scope | What Was Built |
| --- | --- | --- | --- |
| **11:43** | `0329fc3` | REST Doc-Wise Discovery | Documented verified captcha-free `ECRestController/getDocument` POST returning 2-page document-wise EC PDF for `1579/2021` (explaining prior HTTP 500 was a list-item payload). |
| **11:58** | `310a94f` | Engine B REST Helpers | Added REST document-wise query/client helpers and offline tests in Engine B. |
| **12:19** | `bd29ef2` | Engine A REST Route | Added feature-flagged REST document-wise route in Engine A (Book 1 only; fallback on unreachable/error, never on daily limit `1015`). |
| **12:55** | `59b7ae3` | **WP-1: Extractor Consolidation & Provenance** | Consolidated duplicate extractors into shared `engines/pdf_deterministic_extractor.py` (-5,862 duplicate lines) and added `source_page`, `source_page_end`, and `ec_serial` provenance. |
| **13:04** | `a814179` | **WP-2: Merger Taxonomy & Extent Units** | Unified nature taxonomy across `ec_master_merger.py`, carried provenance through merger, upgraded composite extent parsing in `ec_property_tracer.py`, and audited REST EC outputs. |
| **13:31** | `912ced3` | **WP-3: EC Elimination Funnel** | Built `engines/engine_c/ec_elimination_funnel.py` with 18 canonical audit codes, road/OSR local-body gift exclusion, Hard Safety Tripwire, Rule-of-Two boundary exclusion, and append-only `ec_elimination_log.json`. |
| **13:53** | `82f3434` | WP-3 Review Fix | Tightened Master POA companion guard against plot-typo boundary matches. |
| **14:11** | `8a8a711` | **WP-4: Conveyancing Rules & Handoff Contract** | Hardened `title_scrutiny_engine.py`: cancellation/rectification escalation, post-target adverse sweep, over-conveyance checks, orientation-shift guard, and frozen `llm_handoff_candidates` contract. |
| **15:07** | `6301a5e` | WP-4 Review Fix | Pinned deterministic `HND` sort key and frozen per-reason `summary_facts` schema. |
| **15:18** | `c2b56db` | **WP-5: Deterministic Verified Title Tree** | Built `engines/engine_c/title_tree_builder.py` producing `07_title_tree.json` and `FINAL_OUTPUT/Title_Tree.{json,html}` with 13-check deterministic self-verification. |
| **15:44** | `f01f43a` | WP-5 Review Fixes | Centralized single-source helpers (`tx_provenance`, etc.) in `ec_property_tracer.py`, added `DISPLAY_ANCHOR` / no-chain-basis accounting, and enforced Title Tree integrity gate on `overall_title_risk`. |
| **15:53** | `3986506` | **WP-6: Base-Tier Bundle & Offline CLI** | Built `engines/engine_c/scrutiny_bundle.py`, `analyze_only.py`, and `offline_guard.py`; wired `--analyze-only`, `--flat`, `--door`, `--ec-window` into `run_scrutiny_pipeline.py`; wrote `Bundle_Manifest.json` with SHA-256 hashes and strict consistency checks. |
| **16:01** | `868a865` | WP-6 Review Fixes | Enforced single survey-label gate (`clean_survey_raw` — field labels never pass as values), carried forward saved audit blockers on recompile, and published CLI contract in `docs/SCRUTINY_BUNDLE_CLI.md`. |
| **16:01** | `fce9805` | Backlog Doc | Logged stale saved extent (`83/2024` `13.0 sqft`) into WP-7 backlog. |
| **16:04** | `09853fb` | Survey Gate Refinement | Upgraded `clean_survey_raw` to strip `Sy.No.` / `S.No.` / `Field` / `Plot` / Tamil label prefixes instead of rejecting valid survey values, plus broader tests. |
| **16:34** | `51fc75b` | **WP-6.5: Visual Polish & Flow Chart** | Added plain-English badges, four-boundaries display, mortgage amounts, full deed particulars, inline SVG flow chart, and provenance fixes to `Title_Tree.html`. |
| **17:14** | `c68d1be` | **Customer Report Split + Tamil Glyph Fix** | Fixed `U+0BC0` (`ீ`) coordinate-overhang glyph reordering in `pdf_deterministic_extractor.py` + idempotent Unicode repair; added `engines/sro_official_names.py` official TNREGINET SRO/district lookup; created `engines/engine_c/customer_report_builder.py` splitting clean customer `Scrutiny_Report.html` from internal `Title_Tree.html` audit trail, with forbidden-token regression tests. |
| **17:23** | `fedb4f6` | Ward Phonetic Fix | Fixed `வார்டு ஏஜி` phonetic corruption (`Ward esa` -> `Ward AG`) via `normalize_ward` in `ec_property_tracer.py` and eliminated duplicate ward strings in customer report location. |
| **17:50** | `2c0f881` | **WP-7: Coverage SSoT, EC Period, `--refresh-ledger`, Blockers & Extents** | Completed all 5 WP-7 backlog items + EC search-period disclosure + `Ward -AG` -> `Ward AG` cleanup: unified EC coverage SSoT, unified funnel provenance (`T.tx_provenance` + `entry_index` fallback), added offline `--refresh-ledger`, added date-window blocker re-evaluation (preserving `PARCEL_UNRESOLVED`), synced root `04_` ledger in `ingest_client_windows` and `--refresh-ledger`, repaired stale extents (`13.0` -> `2340.0 sqft`), updated docs, and added `tests/test_wp7_coverage_and_refresh.py`. |

---

## 5. Key Findings & Bugs Caught During Review

1. **Tamil Combining Vowel-Sign Reordering (`U+0BC0` `ீ` Overhang):**
   - *Symptom:* Extracted PDF text showed transposed marks (`விஸ்தர்ீ ணம்`, `பேங்க் ஆப் பேரா டா`, `பா லமுருகன்`).
   - *Root Cause:* In TNREGINET PDFs, zero-width / overhanging Tamil combining vowel signs (`ீ`) had `x0` shifted left of the base consonant in `pdfplumber` character coordinates; naive clamping of positive-width spacing vowel signs (`ா`) also created phantom spaces.
   - *Fix (`c68d1be`):* Surgically clamped only zero-width/overshooting combining marks in `_fix_tamil_combining_glyph_coords(page)` while preserving positive-width spacing signs, plus added idempotent `repair_displaced_tamil_marks(text)` for already-extracted ledgers so valid Tamil (`பேங்க் ஆப் பேராடா`, `கெட்டி மெத்தை`, `வள்ளியம்மை`) is never double-swapped.

2. **Phonetic Ward Corruption (`Ward esa` instead of `Ward AG`) & Formatting (`Ward -AG`):**
   - *Symptom:* Tamil `வார்டு ஏஜி` was passed through `phonetic_key` and mangled to `Ward esa`; village strings also carried `Ward -AG (K.Abishekapuram)` and duplicated the ward.
   - *Fix (`fedb4f6`, `2c0f881`):* Replaced `phonetic_key` on ward codes with `normalize_ward` (`engines/identity_utils.py`), extracted explicit ward codes when `ward_no` is empty, deduplicated ward in Property Location, and normalized `Ward -AG` -> `Ward AG`.

3. **Survey Field Labels Captured as Data Values:**
   - *Symptom:* Legacy extraction occasionally captured Tamil/English headers (`புல எண்`, `survey no.`) into survey number fields; strict rejection initially risked dropping real values with prefixes (`Sy.No. 173/2H`).
   - *Fix (`868a865`, `09853fb`):* Routed all survey values through one gate (`clean_survey_raw`), stripping prefixes to keep real numbers while flagging label-only captures as `NOT_ON_RECORD` (`LABEL_REJECTED`), surfaced in `extraction_integrity` and enforced by the Title Tree verifier.

4. **Customer Report Internal-Data Leakage & Abbreviated SRO Names:**
   - *Symptom:* Earlier single HTML dossier mixed customer narrative with internal QA/audit enums, filenames, `Tier 1 / Tier 2` counts, and abbreviated SRO labels (`Trichy Joint 1`).
   - *Fix (`c68d1be`):* Split customer-facing `Scrutiny_Report.html` from internal `Title_Tree.html`, added official TNREGINET SRO/district full-name expansion (`Sub-Registrar's Office, Tiruchirappalli Joint I`), and locked down a forbidden-token test suite.

5. **Missing EC Search Period Disclosure:**
   - *Symptom:* Customer report disclaimer said *"examined for the period covered"* without stating the actual dates searched.
   - *Fix (`2c0f881`):* Surfaced real `search_period` from reconciled coverage artefacts into Section 2 (`Encumbrance Certificate Period: 01-01-1975 to 30-11-2026`) and Section 8 Disclaimer (falling back cleanly only if no dates are recorded — never invented).

6. **EC Coverage Dual Source of Truth Disagreement:**
   - *Symptom:* Engine C read `01_ec_search_matrix_plan.json` + ledger while Engine B reconciled `ec_query_plan.json`, causing legacy runs (like saved `1579/2021`) to report coverage disagreement and mark `Bundle_Manifest.json` `INCOMPLETE`.
   - *Fix (`2c0f881`):* `EC_Coverage_Reconciliation.json` is now the single source of truth; Engine C reads it first and agrees with Engine B.

7. **Stale Saved Ledger Extent (`83/2024`: `13.0 sqft` vs `2340.0 sqft`):**
   - *Symptom:* Legacy saved `1579/2021` ledger recorded `sqft: 13.0` for `83/2024` from `'விஸ்தர்ீ ணம்: 13, 173/2H - 2340.0 SQUARE FEET'`.
   - *Fix (`2c0f881`):* Added `_repair_stale_schedule_extents` in `ec_final_output.py` using `ec_property_tracer.extent_sqft`, repairing `83/2024` to `2340.0 sqft` (`217.39 sq_meters`) in both `Final_EC_Ledger.json` and synced root `04_` ledgers.

8. **Master POA Companion Guard Edge Case:**
   - *Symptom:* Plot-typo boundary matches could slip past the companion guard.
   - *Fix (`82f3434`):* Tightened Master POA companion guard in `ec_elimination_funnel.py`.

9. **Blocker Survival vs Covered Window Clearance:**
   - *Symptom:* Recompiling a ledger risked either dropping critical parcel blockers (`PARCEL_UNRESOLVED`) or leaving stale date-window blockers stuck forever after `--ec-window` certification.
   - *Fix (`868a865`, `2c0f881`):* Recompile carries forward prior blockers; `_reconcile_prior_blockers` clears only date-window blockers fully covered by contiguous `MATCHED`/`NIL_VERIFIED` windows while strictly preserving `PARCEL_UNRESOLVED`, `KNOWN_DEED_MISSING`, and `CONTRADICTED_NIL`.

---

## 6. End-of-Day Verification Snapshot

- **Automated Tests:** `599 passed, 10 skipped, 0 failed` (`.\.venv\Scripts\python.exe -m pytest tests -q`).
- **Golden Offline Run (`1579/2021` via `--analyze-only --refresh-ledger` on scratch copy):**
  - Exit code: `0` (zero network attempts).
  - `Bundle_Manifest.json`: `complete: true`, `problems: []`, `title_tree_verification_passed: true`, `records_displayed_without_chain_basis: 0`.
  - `ec_coverage_agreement`: `{'scrutiny_report': 'INCOMPLETE', 'reconciliation': 'INCOMPLETE', 'agree': True}`.
  - `ledger_consistency`: `191 / 191` (`match: true`).
  - `83/2024` extent repaired to `2340.0 sqft` (`217.39 sq_meters`).
  - `FINAL_OUTPUT/Scrutiny_Report.html`: discloses `01-01-1975 to 30-11-2026` in Property Description and Disclaimer, renders `Ward AG (K.Abishekapuram)` (zero `Ward -AG`, zero `Ward esa`), clean Tamil script (`பேங்க் ஆப் பேராடா`), and official SRO name (`Sub-Registrar's Office, Tiruchirappalli Joint I`).

---

## 7. Pending Items & Next Steps

1. **Multi-Property Testing (Next Immediate Step):**
   - Run the complete base-tier pipeline (`BASE_199`) across a diverse set of real Tamil Nadu properties (apartments/flats with UDS & door/flat overrides, urban TSLR parcels, subdivided layout plots, multi-hop chains, discharged vs active mortgages, POA/settlement/legal-heir links) to surface edge cases before pilot.
2. **Patta / Revenue-Record Integration (Before LLM):**
   - Design and implement Patta / Chitta / TSLR / FMB integration into the deterministic scrutiny flow prior to building Engine D.
3. **Live Approval Gate for Engine A REST Document-Wise Route:**
   - Currently feature-flagged off (`website` default); schedule an explicitly approved single live verification when ready.
4. **Controlled Pilot (Pre-Launch):**
   - Run a small controlled pilot of the ₹199 tier (+ Patta) with real customer cases before public launch.
5. **Deferred (Post-Pilot):**
   - **Engine D (AI/LLM reasoning layer)** consuming the frozen `llm_handoff_candidates` contract (and optionally adding side-by-side English transliterations of Tamil party names).
   - **₹3,000 deep-analysis tier.**
   - **Advocate / lawyer verification tier** (explicitly not planned for now).
