# Ai_legal — EC fetch design, for external review

**Repo:** <https://github.com/bb109098/ai_legal> · branch `fix/pr-lineage-citation-traversal-and-urban-tslr` · PR #1
**Written:** 30 Nov 2026, evening (all times Asia/Calcutta, IST, UTC+5:30)
**Code state described:** commit `c0b7784` (two-phase count then download), 256 tests passing
**Who it's for:** the project owner, reviewing the design with Claude. It is meant to stand on its own, so you don't need the code open.

> No passwords, cookies, CSRF tokens, captcha values or session ids appear in this document. Raw portal HTML stays in the local run folders on the Windows PC and is never committed.

Evidence sources this document summarises (all in the repo):
- `docs/PROJECT_OVERVIEW.md`: the living map.
- `docs/logs/2026-11-30_ec_portal_investigation.md`: the dated portal log, sections 1–16.
- `docs/logs/2026-11-30_1579_run_165050_diagnosis.md`: why the 16:50 run produced no PDF.
- `PROJECT_RULES_TNREGINET_360.md`, `ABOUT_ME_AND_HOW_TO_RUN.md`.
- Code: `run_scrutiny_pipeline.py`, `ai_legal_app.py`, `engines/engine_b/*`, especially `ec_portal_client.py`, `ec_count_first.py`, `ec_matrix_planner.py`, `ec_engine_orchestrator.py`, `ec_master_merger.py`, `ec_pdf_identity.py`, `ec_print_payload.py`, `ec_request_ledger.py`, `ec_browser_fetch.py`, `ec_final_output.py`, `ec_constants.py`, and `pdf_deterministic_extractor.py`.

---

## 1. Purpose and scope

Ai_legal turns one registered Tamil Nadu deed into a **preliminary** title-scrutiny dossier, using only public data from TNREGINET (tnreginet.gov.in). It is plain deterministic Python with **no LLM at runtime**. It has three engines:

| Engine | Job |
|---|---|
| **A** | Fetches the target deed, extracts its particulars, follows the prior (PR / parent) deeds it cites, and gathers old surveys, old villages and old SROs. |
| **B** | Plans and runs the encumbrance-certificate (EC) searches, downloads the **certified EC PDFs**, converts them to JSON, merges and de-duplicates them, and reconciles the results against the portal's own counts. |
| **C** | Title scrutiny and opinion. |

**Current goal (user decision, 30 Nov):** get Engine B right. That means fetching **every** EC record, downloading the certified PDFs, and converting them into **correct JSON**. Title scrutiny (Engine C) is **deferred** and will be tuned later as a separate second engine. This review is about Engine B and its inputs from Engine A.

Rules that hold everywhere (`PROJECT_RULES_TNREGINET_360.md`):
- A missing or failed search is **never** treated as "no records". It is `NOT_CHECKED`.
- A title is never marked CLEAR just because the chain looks continuous.
- The output is preliminary scrutiny only.
- Never invent or "fill in" an entry to make counts match. A mismatch is recorded as a discrepancy.
- No credentials or secrets go into code, docs or chat.

---

## 2. Inputs

### 2.1 What the user gives

Entered in the desktop form (`START_AI_LEGAL.bat` → `ai_legal_app.py`), or on the command line (`run_scrutiny_pipeline.py`):

| Field | CLI flag | Notes |
|---|---|---|
| Doc No | `--doc` | Target document number, e.g. `1579`. |
| Year | `--year` | Registration year, e.g. `2021`. |
| SRO | `--sro` | Picked from a searchable list of all 638 offices in `sro_hierarchy.json`. |
| SRO ID | `--sro_id` | Filled in automatically from that list, e.g. `20445:1`. |
| Plot / Flat | `--plot` | Optional. If it's blank, the plot or flat is read from the deed's schedule remarks. It is never defaulted. |
| Max EC searches | `--ec-max-searches` | Search cap for this run (form default 30). |
| Fetch mode | `--fetch-mode` | `direct`, `browser` or `auto` (default `auto`). |
| Resume existing run | `--resume_run <folder>` | Continues a saved run without repeating finished work. |
| (advanced) | `--ec-max-records` | Window cap; the default is 190 (`AI_LEGAL_EC_MAX_RECORDS`). |
| (advanced) | `--final-output-only` | Rebuilds `FINAL_OUTPUT/` offline with no portal calls. |
| (defaults) | `--district_id 20034`, `--book_no 1` | |

### 2.2 What Engine A derives (no typing by the user)

1. **The target deed PDF**, fetched by doc no, year and SRO, then saved as `Deed_<doc>_<year>.pdf`.
2. **Its schedule:** survey number and subdivisions (e.g. `173/2`, `173/2H`), village, extent, the four boundaries, and the flat/plot/ward/block/town-survey taken from the remarks (e.g. 8396 → flat **C-1319**, ward **AJ**, block 2, T.S. 19; 1579 → plot **26**, ward **AG**, block 14, T.S. 13).
3. **The PR / parent deeds** it cites (e.g. 1579/2021 → 2776/1983; 8396/2022 → 3086/2007), followed across boundary and name changes, and accepted only on concordance.
4. **Old surveys, old village names and old SROs** from the parent deeds' portal data (e.g. 3086/2007 → **Piratiyur**, **Piratiyur(East)**, while the target uses **WARD -AJ (Piratiyur East)**).
5. **Urban TSLR identity** (ward / block / town-survey number). This becomes a separate ward/block-wise EC search, because the survey-wise search does not cover it.

---

## 3. The TNREGINET portal: what it needs and how it behaves

These are all observed facts, each with evidence. The section numbers (§) refer to the dated investigation log.

| # | Behaviour | Evidence / notes |
|---|---|---|
| 3.1 | **No login** is needed for an EC search or print. Each session is anonymous: cookies plus a captcha. | All runs. |
| 3.2 | **A captcha is needed per session.** Our OCR sometimes takes several tries (e.g. "verified on attempt 3"). A real captcha rejection is shown **only** by visible text in `#incCaptcha`. The JS string `Please Enter Valid Captcha` is always in the page source, so it is **not** a rejection signal. | §4 (12:11 false positive), `a3ae891`. |
| 3.3 | **Search transport:** a POST with the form fields on the **query string** and an **empty body**. `Referer` = the EC search page, plus AJAX headers. This mirrors the official `updateContainer(url, "", …)` call. | `ca95dc8`; proven by the 12:58 validation that returned the known 98-record page. |
| 3.4 | **The `getVillageDetails` prelude** must be POSTed before every search (official `searchDocDtlsYearWise` does `await getVillageDetails()`). An empty `<#>` reply means allowed (`validVillage=1`). A "Data Availability Period for Village …" reply also means allowed (`validVillage=2`). Any other warning means the search is rejected, and that is **never a nil**. | `31c6f31`; the 12:58 prelude returned 215 bytes with `validVillage=2`. |
| 3.5 | `CommonAjaxLib.js`, where `updateContainer` is defined, is commented out on the live page and returns **404**. We copy the **call sites**, not the library. | §4 (12:27–12:35). |
| 3.6 | **Up to 3 villages per search; survey rows are unlimited.** Surveys are added one at a time via `#txt_SurveyNo` + `#btn_AddSurvey`. | Planner rule; the portal form. |
| 3.7 | **Print limit of about 200 records** per certificate. **We use 190** as a safety margin (`EC_OVERFLOW_THRESHOLD`). | User decision (t65u), `879e6b8`. |
| 3.8 | **`countNoRecords`** (a hidden field on the result page) is the portal's own count for the window. **It is available before any PDF is made.** | All result pages. |
| 3.9 | **Three outcomes look alike and must be told apart:** (a) **real results**: `#DocPropertyDesc` table with data rows, non-zero count, `btn_ApplyEC` present. (b) **Genuine nil**: count is present and equals 0, no rows, and the submitted surveys are **echoed** in `#multiAddSurveyReadOnly` (or the table is header-only). (c) **Bounced or blank form**: count 0 or missing, no table, **no echo**, which is `UNRENDERED_SEARCH` (a failure, never a nil). Note: on both (a) and (b) the visible inputs are empty, and the DisplayTag banner can say "No items found." even on a 98-row result. | §4 validation table; `a3ae891`. |
| 3.10 | **Error-page PDFs.** A failed print still returns a PDF-like file, e.g. `Please try after sometime EC No Of Records:: 206`. The record count printed on it is **stale or fake** and must never drive splitting or be trusted. | §6, §15. |
| 3.11 | **"Try after sometime"** can appear on a search or (more often) on the print. It has been treated as a transient, retryable error, but see 3.14: in our runs it was actually caused by our session misuse. | §13–§15. |
| 3.12 | **Print flow:** `generatePdf()` → `printEC()` → POST `webHP?requestType=ApplicationRH&actionVal=directPrintDwnLoad&screenId=700786&_csrf=…`, with the serialized `#EncumbranceCertificateForm` **in the body** (unlike a search), `tmpltMstID=8400004` (`8400003` is only a preview), and `backUrl` pointing back to the year-wise search. The response links to the PDF download. | §11.1, §14.1, `879e6b8`. |
| 3.13 | **`appTransId`:** every search response injects a **new** hidden `appTransId` (e.g. `671749366`). The browser sends it back on Print. We used to send `0`. It is now overlaid from the result page (non-empty hidden fields only; never empty `txt_*` / `cmb_*`). | §14.2 row 1. |
| 3.14 | **KEY FINDING (17:36 IST live test): a session prints its *first* search.** Inside one session, we searched 1975–2026 (count **206**, overflow, not printed), then searched 1975–2000 (count **83**) and clicked Print. The print carried the 83-search's own `appTransId` and count, yet the portal answered `Please try after sometime EC No Of Records:: 206`. A later 123-record print in the same session gave the same 206 error. A human never hits this, because they search a window that fits and print it straight away. **Conclusion:** after an overflow search, that session is "poisoned" for printing. | §15; this drove `db6ee26` and then the two-phase design in `c0b7784`. |
| 3.15 | **There is no pre-PDF raw data.** `#DocPropertyDesc` is a 10-row × 6-column first-page index only (doc no/year, SRO, district, village, survey, property type), with `pagelinks` of "1" and no further pages. The hidden `jsonString` / `previewECWisePdf` is **empty** at search time. No JSON/XML results endpoint was found in the page JS. **The certified PDF is the only complete source.** | §11.1. |
| 3.16 | **The PDF is iText 7.0.4 with a real text layer.** It has no annotations and no attachments. `pdfplumber.extract_tables()` is the path of record, and `extract_text()` is the cross-check. | §11.1. |
| 3.17 | **Portal count vs PDF can differ.** The 1579 Job 02 page said `countNoRecords=194`, but the certified PDF has **191** unique serials (1–191, no gaps). We record this; we don't invent entries. | §11.1. |
| 3.18 | **Daily request limit.** No account is involved. The portal is known to show a page reading "Maximum Limit of 100 request (for 1 day has been exceeded)", which the client detects and stops on (`PORTAL_DAILY_LIMIT`, never "no records"). **We have never actually hit it.** Since there's no login, it is presumably per IP or per session (unconfirmed). Our ~100/day cap is **self-imposed** and conservative: a persistent request ledger counts every application hit and stops before 100. We have also seen TLS resets and timeouts (11:29) when the portal itself was unhealthy. | `ec_constants.py`, `ec_portal_client.py`, §1, §4, §7. |
| 3.19 | **SRO bifurcations and old names.** Offices have been split and renamed over the decades, and villages renamed (Piratiyur → WARD -AJ (Piratiyur East)). The same land can be indexed under an old village or an old SRO in older years. A nil under the **new** name does not prove a nil under the old one (8396: parent 3086/2007 sits inside a WARD -AJ window that is `NIL_VERIFIED`). | §6. |
| 3.20 | **Volume can be large.** 8396/2022 is a flat in an apartment complex (SIS Agropolis). The survey-wise search returns **1374** records, all on or after 30-Dec-2017: every sale in the complex. | §6. |

---

## 4. How we handle it, end to end

### 4.1 Flow diagram

```mermaid
flowchart TD
    U[User: doc no, year, SRO, SRO ID, optional plot, max searches, fetch mode, optional resume folder] --> A[Engine A: fetch target deed + cited PR/parent deeds]
    A --> H[Harvest union: surveys + subdivisions, villages incl. old names, old SROs, TSLR ward/block/TS]
    H --> P[ec_matrix_planner: one union query per SRO, max 3 villages each, unlimited surveys, 01-Jan-1975 .. today]
    P --> R{Resume folder?}
    R -- yes --> L[Load ec_query_plan.json: reuse counts, NIL_VERIFIED, CERTIFIED; add only uncovered queries]
    R -- no --> C1
    L --> C1
    subgraph Phase1[Phase 1 - COUNT only, one session reused, no printing]
      C1[getVillageDetails prelude + search, read countNoRecords] --> V{Response type}
      V -- bounced form / captcha / prelude reject --> F1[UNRENDERED / SESSION_REJECTED - never nil]
      V -- count = 0 + surveys echoed --> N[NIL_VERIFIED with nil_evidence]
      V -- count > 190 --> S[Halve date range, count each half; children must sum to parent]
      S --> C1
      V -- 0 < count <= 190 --> K[COUNTED leaf saved to plan]
    end
    K --> D1
    subgraph Phase2[Phase 2 - DOWNLOAD, one brand-new session per leaf]
      D1[New cookies + new captcha] --> D2[Exactly ONE search for this window]
      D2 --> D3[Print immediately: directPrintDwnLoad, screenId 700786, template 8400004, appTransId from this result]
      D3 --> I{Real certificate? identity matches? serials vs Phase-1 count?}
      I -- yes --> OK[CERTIFIED]
      I -- count differs --> MM[INCOMPLETE_PDF_COUNT_MISMATCH - flagged]
      I -- error page / wrong identity --> RT{Retries left? 30s, 2m, 5m, 10m}
      RT -- yes, new fresh session --> D1
      RT -- no --> PF[PRINT_FAILED - never date-split; retried on resume]
    end
    OK --> X[PDF to JSON: tables, page-break stitching, boundaries, parties, remarks identity]
    MM --> X
    X --> M[Merge + dedupe: SRO+doc+year+book; doc-less rows kept and flagged]
    M --> FO[FINAL_OUTPUT: Master EC PDF, Final_EC_Ledger.json, coverage reconciliation, deeds, README]
    N --> FO
    PF --> FO
    F1 --> FO
```

### 4.2 Query planning (`ec_matrix_planner.py`)

- **The union of everything Engine A found:** surveys and subdivisions, villages (current **and** old names, taken from both deed PDFs **and** the portal metadata of every verified PR deed; fixed in `1fbaf2a`), and old SROs, each with its first-seen year.
- **One combined query per SRO.** All surveys go into one search. Villages are batched **3 per query**. For a fresh 8396 plan, that's one query with WARD -AJ + Piratiyur + Piratiyur(East) and surveys 71/2, 94/1, 95/1.
- The old per-survey jobs are marked `COVERED_BY_UNION_QUERY`. **Urban TSLR jobs (ward/block/TS) still run separately** and share the same search cap (`1fbaf2a`).
- **Date range:** from 01-Jan-1975 to **today**, so the as-on date is always the run date.
- **35-year policy** (`AI_LEGAL_EC_POLICY_YEARS`, default 35): Engine C counts coverage as complete within policy unless a cited parent deed is older. Engine B still **schedules** from 1975, so older years are searched (cheaply, as nil counts) but don't block when they fail and no parent falls in them.
- On resume, `queries_for_resume` keeps the saved queries (so earlier nils and split trees are reused) and **adds** queries only for villages not yet covered (e.g. the Piratiyur query for 8396).

### 4.3 The two-phase design (`ec_count_first.py`, commit `c0b7784`)

This was confirmed by the user (t70u) after the 3.14 finding.

**Phase 1: COUNT** (`user.log`: `Phase 1: counting...`)
1. Search the full period **without printing** and read `countNoRecords`.
2. If the count is **over 190**, halve the date range and count each half. The children must add up to the parent (if not, `SPLIT_COUNT_SUM_MISMATCH` is raised as a coverage warning). The minimum span is 31 days; a window still over 190 at that span becomes `OVERFLOW_AT_MIN_SPAN`.
3. A count of 0 with evidence becomes `NIL_VERIFIED`, and is **not downloaded**.
4. A count of 1–190 becomes a `COUNTED` leaf.
5. One portal session may be reused for all counts, because nothing is printed, so "poisoning" doesn't matter.
6. Every count is saved in `ec_query_plan.json` and **reused on resume**, never re-counted.

**Phase 2: DOWNLOAD** (`user.log`: `Phase 2: downloading window i/N`)
1. Each leaf with 0 < count ≤ 190 gets a **brand-new session** (new cookies, new captcha).
2. **Exactly one search** for that window is made, then **Print straight away** in the same session. A second search never runs in a download session.
3. A retry of the same window is **another fresh session** (one search + one print), with backoff of 30 s / 2 min / 5 min / 10 min (5 attempts, `PRINT_BACKOFF_S`). After that the window is `PRINT_FAILED`, and `--resume_run` retries just that window.
4. **A print failure never causes a date split** (that was the 16:50 bug).
5. Each PDF is checked against the **Phase-1** count, not a new HTML count.

**Expected portal use for 1579/2021** (206 → 83 + 123), one clean pass: **3 count searches** in 1 session, then **2 download searches + 2 prints** in 2 fresh sessions. That's roughly 20–25 HTTP hits including session setup, `getVillageDetails` and downloads.

**Known gap:** urban TSLR leftover jobs still use the older per-job fetch path, not the two-phase runner.

### 4.4 Building the print request (`ec_print_payload.py`, `879e6b8`)

Every rule here mirrors `printEC()`:
- `appTransId` and the other non-empty result-state hidden fields are overlaid from **this** search result.
- Empty fragment inputs never overwrite the filled search values.
- Same AJAX headers as a search, plus `Referer` = the EC page and `Origin` = `https://tnreginet.gov.in`.
- Template **8400004 only**.
- Rejected print bytes are kept in `_debug/rejected_prints/` for diagnosis.

### 4.5 Checking each PDF (`ec_pdf_identity.py`)

After each save, `identify_ec_pdf` checks:
- It is a real certificate, not an error page.
- The header **SRO**, the **village(s)** and the **survey numbers** match the request.
- The **date range** matches the Search Period. Some genuine certificates show a blank period (`- - -`), and that is not treated as a mismatch.
- The **unique serial count** matches the Phase-1 `countNoRecords`.

A wrong identity gives `IDENTITY_MISMATCH` (rejected and retried). A wrong count gives `INCOMPLETE_PDF_COUNT_MISMATCH` (kept, but flagged).

### 4.6 PDF → JSON (`pdf_deterministic_extractor.py`, `identity_utils.py`; `a90d46c`, `491ea45`, `bc8638c`)

- `pdfplumber` table extraction, with the text layer as a cross-check.
- **Page-break stitching.** When iText splits a row across pages, the continuation row is detected (`_is_continuation_row`) and its cells are joined to the right column (`_stitch_continuation_cell`): dates, nature, parties, volume/page, or the open schedule. The real 1579 Job 02 certificate (96 pages, 191 entries) is used as a regression test, covering for example:
  - the 995/1983 last boundary side on the next page;
  - the 5434/1983 dates split across pages;
  - 4889/1982, where the extent is on one page and the property type and village are on the next.
- **The four boundaries** are kept as East/West/North/South in the certificate's own Tamil/English. A truly empty boundary on the certificate is flagged `EMPTY_ON_CERTIFICATE`, not "missed".
- **Parties.** Wrapped names are joined without splitting a full name (company suffixes, surname commas). `(முக.)` = **power agent**, `(முத.)` = **authorised signatory**. These are role tags, not separate parties.
- **Identity from the schedule remarks:** flat, plot, ward, block, town survey and floor. These come from the remarks only, never from neighbouring plots named in the boundaries, and are never defaulted (the old "plot 26" default was removed).
- Fields kept per entry: serial, document number/year, execution, presentation and registration dates, nature, parties (executants/claimants), consideration and market value, schedule, survey, extent, boundaries, volume/page, PR references, and remarks.

### 4.7 Merge, dedupe and reconcile (`ec_master_merger.py`, `e968484`)

- **Dedupe key:** `SRO + document number + year + book number`. Overlapping windows and repeated downloads collapse to one entry. A deed certificate with no SRO merges only into a unique doc/year/book match.
- **Entries with no document number or year are kept, never dropped.** They get the key `NODOC|<source-pdf>|<serial>` and the flag `NO_DOC_NUMBER_KEPT_FOR_REVIEW`. Two doc-less rows are merged only when they come from overlapping windows **and** have the same date, nature and parties text (with a `dedup_note`).
- Entries are sorted by date. Undated doc-less rows go at the end of their source window.
- Reconciliation for each window covers the portal count, PDF serials, JSON entries and status (`MATCHED` / `MISMATCH` / `NIL_VERIFIED` / `PRINT_FAILED` / `BUDGET_EXHAUSTED` / `PENDING` / `PORTAL_DAILY_LIMIT` …), plus totals for duplicates removed and doc-less rows kept.
- **Deed copies are never merged into the Master EC** (`1fbaf2a`). If no certified EC exists, no Master EC file is written.

### 4.8 Output layout (`ec_run_layout.py`, `ec_final_output.py`)

```
output\run_<date>_<time>_Doc_<no>_<year>_<SRO>\
  FINAL_OUTPUT\
    README.txt                         <- plain summary; says INCOMPLETE and what remains
    Master_Property_EC_<from>_to_<to>.pdf   <- certified EC PDFs joined in date order (only if any)
    Final_EC_Ledger.json               <- de-duplicated ledger
    EC_Coverage_Reconciliation.json / .txt
    Target_Deed_<doc>_<year>.pdf
    Parent_Deed_<doc>_<year>.pdf       <- one per PR/parent deed fetched
  user.log                             <- one line per window + end summary
  ec_query_plan.json                   <- split tree, counts, statuses (resume state)
  _debug\                              <- full debug.log, gui.log, search HTML, window PDFs, rejected prints
```

Resume still reads the legacy `ec_engine_full_trace/` folder from older runs.

### 4.9 Request ledger (`ec_request_ledger.py`)

`output\ec_request_ledger.json` tracks each IST day. It counts session inits, `getVillageDetails`, searches, prints and downloads separately, and refuses any hit that would take the day past the budget (100 by default, `AI_LEGAL_EC_DAILY_REQUEST_BUDGET`). `--ec-max-searches` is a second, per-run cap.

### 4.10 Fetch modes (`ec_browser_fetch.py`)

- `direct` uses HTTP requests that mirror the portal JS. This is the main path.
- `browser` uses Playwright to drive the portal's own page:
  - zone, district, SRO and village are picked from the **loaded dropdown lists by value or code**, never typed;
  - surveys are typed only into `#txt_SurveyNo` and added with `#btn_AddSurvey`;
  - each step waits for its AJAX call to finish;
  - Print is clicked via `#divGeneratePdf a[onclick*="generatePdf"]`;
  - the captcha appears in a visible window when a human has to type it.
- `auto` tries direct first and switches to the browser after a print failure (`AUTO_BROWSER_AFTER_PRINT_FAILURES = 1`).
- **Playwright is not installed on the PC yet, and browser mode has never been run live.**
- `ec_har_sanitize.py` strips cookies, CSRF, captcha and auth values from a manual HAR capture placed in `D:\ai_legal_clean\_capture\` (which is gitignored).

### 4.11 Desktop app (`ai_legal_app.py`, `344962c`)

Double-click `D:\ai_legal_clean\START_AI_LEGAL.bat` to open a Tk form with:
- the input fields from 2.1;
- Run, Stop and Open output folder buttons;
- a live log (Tamil-safe), which is also saved to `_debug/gui.log`.

The app itself never calls the portal. It starts `run_scrutiny_pipeline.py`.

---

## 5. Timeline of issues and fixes

| When (IST) | Issue found | Fix | Commit |
|---|---|---|---|
| 12 Nov | Error-page PDFs were accepted as certificates, and windows were marked covered when they weren't. | Reject error-page PDFs; report coverage honestly per window. | `bc8638c` |
| 12 Nov | Transient portal errors caused date splits; EC table → JSON lost fields. | Retry transient errors without splitting; field fidelity. | `491ea45` |
| 14 Nov | Too many per-survey searches. | Count-first union query, daily-limit stop, 35-year policy. | `836a92f` |
| 30 Nov 11:29 | TLS resets and timeouts. | None needed: it was a portal outage, and no run was started. | — |
| 30 Nov 12:11 | Search fields were posted in the body (official JS uses the query string); a captcha false positive came from the JS source text. | Query-string POST with empty body; only visible `#incCaptcha` counts. | `ca95dc8` |
| 30 Nov 12:27 | The official JS calls `getVillageDetails` before searching. | Prelude added; a rejection is never a nil. | `31c6f31` |
| 30 Nov 12:58 | A genuine nil (user confirmed by hand) was classed as a failed search. | Verified-nil rule based on echoed surveys and `nil_evidence`. | `a3ae891` |
| 30 Nov 13:05 | 8396 run: parent villages were missing from the union; the TSLR job bypassed the search cap; a deed copy was published as the "Master EC". | Harvest PR portal villages; shared budget; relabel deed copies. | `1fbaf2a` |
| 30 Nov 13:49 | Reading errors: rows cut at page breaks, boundaries spilling onto the next page, party wraps, plot default 26. | Page-break stitching, remarks identity, party repair; raw-source investigation (no pre-PDF source). | `a90d46c` |
| 30 Nov 16:35 | The merger dropped entries with no document number; output was scattered. | Keep and flag doc-less rows; add the `FINAL_OUTPUT` pack. | `e968484` |
| 30 Nov 16:37 | A second copy of the target deed was labelled as the parent. | Fixed. | `a86bf8e` |
| 30 Nov 16:46 | No easy way to start a run. | Desktop form app. | `344962c` |
| 30 Nov 16:50 | 1579 run: count 206 → 83 OK, but every print failed. The runner then **split the 83 window** down to 1-record shards, using 30 searches and 20 captcha sessions in 3 minutes, and produced 0 PDFs and 79 files. | Diagnosis written. | `881dc1f` |
| 30 Nov 17:27 | Print request differed from the browser's (`appTransId=0`, no Referer, 8400003 fallback); print failure caused splits; clutter; no request ledger. | Mirror `printEC`, cap of 190, no split on print failure, backoff, identity check, clean layout, ledger, browser mode, HAR sanitizer. | `879e6b8` |
| 30 Nov 17:36 | Live test: correct `appTransId`, but the portal still printed the **206 overflow** search, because a session prints its first search. | Rotate the session after an overflow or a failed print. | `db6ee26` |
| 30 Nov 18:19 | The user asked for strict separation (t70u). | **Two-phase:** count-only Phase 1, then one fresh session per window with one search + immediate print. | `c0b7784` |

---

## 6. Known gaps and risks

1. **The two-phase download has not yet run live.** `c0b7784` is tested offline only (256 tests). The next live test is 1579/2021 with a cap of about 10 searches. Expected: 3 count searches + 2 download searches + 2 prints.
2. **1579 count mismatch: portal 194 vs PDF 191** (Job 02, 12 Nov certificate). It is unexplained. Possible causes: entries the portal counts but leaves off the certificate, such as cancelled or "not to be shown" entries, or a different counting basis.
3. **No village-to-SRO history table yet.** Old SROs and bifurcations come only from what deeds happen to cite. A property whose older years sit under a since-split SRO, or under an old village name that no deed mentions, could be missed. (A proposal is waiting for the user's approval.)
4. **The 8396 parent deed 3086/2007 PDF is missing.** It was accepted on portal metadata only, so the chain link is `UNVERIFIED_LINK`. Its year falls inside a WARD -AJ `NIL_VERIFIED` window, so the old-name search (Piratiyur / Piratiyur(East)) must run.
5. **Playwright is not installed or tested** on the PC. The browser selectors come from saved HTML, not a live click-through.
6. **The request ledger was not back-filled** for the earlier runs on 30 Nov (it started fresh at 17:36), so that day's real total is only estimated (about 80–100+ application hits before 17:00).
7. **`updateContainer` JS was never obtained** (it 404s). The print headers are inferred from the search XHR. One sanitized HAR of a manual search + print would confirm them.
8. **`validVillage` in the payload:** the form showed 1 even when the prelude returned 2. It hasn't caused problems so far; we need to confirm what the browser sends.
9. **8396 apartment volume:** 1374 records from 30-Dec-2017, so about 8+ certificates, roughly 20–45 searches and maybe 2 days under the cap. Almost all entries are other flats; filtering to this flat's chain is deliberately left to the scrutiny engine, **after** download.
10. **Min-span overflow:** a 31-day window can still hold more than 190 records (busy apartment launches, bulk registrations). It becomes `OVERFLOW_AT_MIN_SPAN` and **cannot be fully certified** under the current design.
11. **The captcha in browser mode** needs either OCR or a human. A fully unattended background job would depend on OCR accuracy.
12. **Urban TSLR jobs** still use the older per-job fetch path, not two-phase. They are cap-shared and skipped if already nil or certified.
13. **Engine B still schedules from 1975**, while Engine C's policy is 35 years. That's extra (cheap) nil counts, but more searches.
14. **The 13 Nov certified PDFs** for 8396 (e.g. a 98-record certificate) were deliberately not mixed into the 30 Nov run. They haven't been compared or reused.
15. **Engine C coverage summary under-counts blockers** (4 reported vs 9 actual on the 16:50 run). This is deferred along with scrutiny.

---

## 7. Questions for Claude to review

1. **Two-phase correctness.** Is "Phase 1 counts in one reused session; Phase 2 does one fresh session per window, with one search + immediate print" a sound and minimal design given finding 3.14? Is there any case where Phase 1 counts could differ from the Phase 2 search for the same window (new registrations landing between the phases, as-on-date windows ending today), and how should that be handled?
2. **Session semantics.** Is "the session prints its first search" the most likely explanation, or could it be "the session prints the *largest* / *last overflowed* search", or something tied to `appTransId` sequencing? What one cheap live experiment would tell these apart (e.g. two small windows searched in a row in one session, then print)?
3. **Counting in a reused session.** Could an overflow count in Phase 1 affect later **counts** in the same session, not just prints? Should Phase 1 also rotate the session after an overflow?
4. **More than 190 records in under 31 days.** What should happen when a single month, or a single day, has more than 190 records? Options: split below 31 days down to 1 day; split by survey number instead of by date; split by village; accept a partial certificate and flag it. Which keeps "never miss a record" true?
5. **Multi-SRO and bifurcated SROs.** How should the planner pick which SRO(s) to search for each era? Is a static village → SRO history table (with valid-from/valid-to years) the right approach, and how should it be built and validated from public data?
6. **Old village names.** Is unioning old village names from parent-deed portal data enough? What other sources (village rename notifications, town-survey conversion) should feed old names? How should a nil under the new name be weighed against a parent deed that exists in that period?
7. **Is our nil check enough?** Nil = count field present and 0, no rows, surveys echoed, no captcha, no limit page. Is that enough to call a window "no records", or should a nil also need a second search, or a print that also says nil?
8. **Count vs serial mismatch** (194 vs 191). How should a mismatch be classed and shown? Is a tolerance ever acceptable? Should the window be re-downloaded or split to find the missing entries?
9. **Dedupe key.** Is `SRO + doc no + year + book` right? What about the same document appearing in two SROs after a bifurcation, rectification or cancellation deeds that reuse a number, or entries with a different book (Book 1 vs Book 4)? Is the doc-less merge rule (overlapping window + same date, nature and parties) safe?
10. **JSON schema.** Review the per-entry fields in 4.6. What is missing for downstream scrutiny (e.g. separate executant and claimant objects, extent units, normalised money, original-language and transliterated name pairs, a raw-text field for audit)? Should the JSON keep page/row provenance for every field?
11. **PDF parsing robustness.** Is `pdfplumber` table extraction plus text cross-check the right primary method for iText certificates? Are there better checks for page-break stitching (e.g. serial monotonicity, matching the column count)?
12. **Identity check.** Is matching header SRO, village, surveys, dates and count enough to be sure a downloaded PDF belongs to the requested window? Any spoof or mix-up cases (e.g. a cached PDF from an earlier session)?
13. **Retry policy.** Is a backoff of 30 s / 2 m / 5 m / 10 m with 5 attempts sensible, given that each retry is a new session and costs about 4–6 requests? Should a print failure on one window pause the whole run?
14. **Request budget.** The 100/day limit is not tied to an account. Is it likely per IP or per session? Is a self-imposed 100/day cap the right level, and should we count static or 404 hits too?
15. **Direct vs browser.** Should browser mode be the main path (most human-like) or only a fallback (faster, fewer moving parts)? What are the risks of headless detection?
16. **Performance and product UX.** A deed today needs several minutes of portal time. For a product, should runs be background jobs (queue, then "report ready" notification), with a per-day scheduler that respects the cap and resumes automatically? How should progress and partial coverage be shown to a non-technical user?
17. **Caching and re-use.** Can certified window PDFs be shared across deeds on the same survey and village (e.g. many flats in one complex) and only "topped up" from the last certified date to today? Are there risks of stale data?
18. **Apartment complexes.** For 1374-record complexes, is downloading everything and then filtering to the flat's chain the right order? Is there any safe way to narrow the search (e.g. a document-wise EC for the specific flat's chain) without risking a missed entry on the undivided land?
19. **35-year policy vs 1975 scheduling.** Should Engine B start at today − 35 years unless a parent is older, to save searches, or keep 1975 as the default?
20. **Testing.** What live-test plan (smallest number of portal hits) would best validate the two-phase design, the print payload and the identity checks?

---

## 8. Glossary

| Term | Meaning |
|---|---|
| **TNREGINET** | Tamil Nadu Registration Department portal (tnreginet.gov.in). |
| **EC** | Encumbrance Certificate: the list of registered transactions on a property over a period. |
| **SRO** | Sub-Registrar Office. A registration office; offices have been split (bifurcated) and renamed over time. |
| **Survey number / subdivision** | Revenue land parcel id, e.g. `173/2`, subdivision `173/2H`. |
| **TSLR / T.S. No.** | Town Survey Land Register: urban ward / block / town-survey numbering, searched separately. |
| **PR deed / parent deed** | A prior registered deed that the target deed cites as its source of title. |
| **Union query** | One EC search with all surveys and up to 3 villages for one SRO. |
| **Window** | A date range searched as one EC. |
| **`countNoRecords`** | Hidden field on the result page: the portal's count of records in the window. |
| **Phase 1 / Phase 2** | Count-only splitting / one fresh session per window for search + print. |
| **Leaf** | A final window after splitting (count 0–190). |
| **NIL_VERIFIED** | A window with count 0 and evidence that the search really ran. |
| **UNRENDERED_SEARCH** | The portal bounced the form; the search did not run. This is a failure, not a nil. |
| **CERTIFIED** | A certified PDF was downloaded, its identity matches, and its serials match the count. |
| **PRINT_FAILED** | The print kept failing after retries; it is retried on resume and never split. |
| **OVERFLOW / OVERFLOW_AT_MIN_SPAN** | Count over 190 / still over 190 at the 31-day minimum span. |
| **`appTransId`** | Transaction id the portal issues with each search result, sent back on Print. |
| **`directPrintDwnLoad`** | The portal action that generates the certified EC PDF (screen 700786, template 8400004). |
| **`getVillageDetails`** | Prelude call that checks village data availability before a search. |
| **Error-page PDF** | A PDF the portal returns on failure ("Please try after sometime …") with a fake record count. |
| **Master EC** | All certified window PDFs for a run joined in date order. |
| **Ledger** | The de-duplicated JSON list of all EC entries (`Final_EC_Ledger.json`). |
| **Request ledger** | Per-day count of portal hits, used to stay under the cap. |
| **`(முக.)` / `(முத.)`** | Role tags on parties: power agent / authorised signatory. |
| **UDS** | Undivided share of land attached to an apartment. |
| **HAR** | Browser network recording, used (sanitized) to copy a manual run exactly. |
| **Resume** | `--resume_run <folder>`: continue from `ec_query_plan.json` without redoing finished windows. |


---

## 9. Accepted review items (AL-6, 30 Nov 2026, IST)

Implemented offline after the review of this document, with the follow-up
tightenings. No live portal calls. Details and measurements: investigation
log §17. Follow-up (Job 05 forensic, `PDF_EXCEEDS_COUNT`, orchestrated live plan): log §18–§19.

| Item | Decision / implementation |
|---|---|
| **Q8 / property rows** | Measured on every available certified EC. Job 02 family: 191 unique serials, 194 property rows = portal 194 (holds). Job 05 PARENT_SF_173_2: 42 serials, 44 property rows, portal **23** (does **not** hold). The 8396 98-record window has no certified PDF. **The property-row rule is not adopted.** Identity and CERTIFIED still compare unique serials to `countNoRecords`, with no tolerance, and test code was not retuned to make Job 02 agree. Property rows are reported as a diagnostic. |
| **Known-deed recall** | Target + every verified PR/parent must appear in the final ledger. A known deed in a NIL window is `CONTRADICTED_NIL`; a miss in a certified window is `KNOWN_DEED_MISSING`. A contradiction **blocks any CLEAR** and feeds back to the planner to widen villages, surveys and SROs (not just a warning). Shown in the reconciliation report and README. |
| **Optimistic first contact** | Fresh session, search the full period; if the portal count is ≤190, print immediately in that same session. Only overflow goes to the Phase 1 counting tree (the overflow search is the root count) and Phase 2 fresh-session downloads. 190 stays a portal-count cap. |
| **Proportional split** | `k = ceil(C/160)` date-proportional pieces; recurse only while a piece is still over 190. Children must still sum to the parent. |
| **Minimum span** | Stay at 31 days first, then escalate: below 31 days down to 1 day, then survey-row split, then `OVERFLOW_AT_MIN_SPAN` as a visible hole. |
| **Retries / breaker** | At most 3 print attempts per window. Circuit breaker pauses the run after 2 consecutive **search/print** failures (`PORTAL_UNHEALTHY`, resumable). Captcha OCR retries do not trip it. Breaker state (reason + earliest retry time) is persisted in the request ledger so resume/restart honours it. Cheap health GET and 2–5 s jitter before a session. Budget counts application POSTs and captcha fetches, not static/404. Log the ledger hit total when the 100-limit page first appears. |
| **`as_on_date`** | Pinned in IST at run start and saved in `ec_query_plan.json`. On resume, keep the old as-on for certified immutable windows (those ending before it). Re-count the tail under the new as-on and mark `TAIL_GREW` when extra serials/rows are dated after the old as-on. |
| **Survey hierarchy** | The planner already unioned surveys harvested from deeds (including cited parents and bare surveys) but did **not** automatically derive `173/2` and `173` from `173/2H`. It does now. Expansion-only rows are tagged `scope=BROADER_PARENT_SURVEY` with `provenance=hierarchy_expansion` (cited ones stay `from_deed`) and are shown in the report. |
| **PDF guards** | SHA-256 every PDF and reject an identical hash across different windows; flag serial monotonicity issues; flag entries whose registration date sits outside the requested window. |
| **`PDF_EXCEEDS_COUNT` / `OUT_OF_WINDOW_EXTRA`** | Certify on **in-window unique serials == Phase-1 count**. Extra entries dated outside the requested window are `OUT_OF_WINDOW_EXTRA` (kept for dedupe, not counted) and do not block CERTIFIED — Job 05 is 23 in-window + 19 later extras, and those 23 match the portal 23. `PDF_EXCEEDS_COUNT` only when the *in-window* set is larger than the count (not certified). Split-and-refetch only when in-window unique ≥ 190, capped at 2 exceed-splits per query, so a print that ignores the window cannot loop on the same tail. Certificates examined (Job 02, Job 05) are date-sorted, so a ~200 print limit would truncate the tail. Log §18–§19. |
| **Survey hierarchy (caveat)** | Expanding `173/2H` → `173/2` and `173` is still warranted for older parent-only citations. A 173/2 parent search already returns some child-subdivision deeds (Job 05 in-window: 173/2H including 1579/2021, and 173/2V), so the expansion will likely duplicate those records and inflate counts. The Job 05 42-vs-23 gap itself is print end-date overshoot, not the expansion. |
| **Experiments** | The next live run is `scripts/ec_live_experiment.py` (dry-run default; live needs `--go` and `AI_LEGAL_EC_LIVE_EXPERIMENT=1`). A health probe runs first; "try after sometime" is `INCONCLUSIVE_PORTAL_BUSY` (reschedule, not session evidence). Order: 0 control (1579 window 01-Jan-1975 .. 15-Dec-2000, known count 83 of 206; record header period and min/max entry dates; `WINDOW_RESPECTED` vs `PRINT_IGNORES_WINDOW`) → 1 session test (A then B then print-only of B's form state) → 2 reload test → 3 full 1579 run only if step 0 respected the window and 1 and 2 behave sensibly. If step 0 shows the print ignoring the window, skip step 3. Hit budget 10+12+10+25 = **57** total (step 3 unspent if skipped). |

**Deferred** (noted, not implemented as product changes; wait until session behaviour is known from the orchestrated live experiment):

- Content-fingerprint dedupe (review item H): key match + fingerprint differ → flag, no merge; fingerprint match + SRO differ → `CROSS_SRO_DUPLICATE_SUSPECTED`.
- Village → SRO history table, and `getVillageDetails` SRO-history probes.
- JSON schema enrichment (Q10), a PyMuPDF second extractor, caching certified windows across flats, and queue UX.

**Expected hits for 1579/2021** (206 → two leaves, e.g. 83+123): still **3 count searches + 2 download searches + 2 prints**, plus 1 count session and 2 download sessions, because the first contact overflows and is reused as the Phase 1 root count.

## 10. 1 Dec 2026 offline increment (print step-1, village variants, auto captcha)

No live portal calls were made for this note. Implementation details and
the later live command are in `docs/logs/2026-11-30_ec_portal_investigation.md` §21.

- **Two-step print:** `directPrintDwnLoad` is step 1 (acknowledgement HTML).
  The red "Click here" `dwnLoadPdf` request is step 2. Sanitized step-1 HTML
  and the href pattern are saved on every print. "Acknowledgement received"
  is logged only when visible text contains "PDF has been generated successfully".
  Download URLs are joined with `urljoin` (no `/portal/portal/` doubling).
  `onclick` and form actions are parsed as well as hrefs. Failures are
  classified as `PORTAL_ERROR_AT_GENERATE`, `PORTAL_ERROR_AT_DOWNLOAD`, or
  `ACK_MISSING`. Shared helpers live in `ec_print_download.py` and are used
  by Engine B and Engine A deed download.
- **Village variants:** a Ward form such as `Ward -AG (K.Abishekapuram)` also
  queries `K.Abishekapuram` and `K-Abishekapuram`. A bare revenue name does
  not invent a Ward form. Applied consistently to the harvested envelope and
  `deed_villages`.
- **Captcha:** `AI_LEGAL_CAPTCHA_MODE=auto` (default) tries OCR first (5
  fresh images + `checkCaptcha`), then a typed Tk/CLI prompt. `ocr` and
  `manual` skip the other half. No display/TTY → `CAPTCHA_UNSOLVED`.
  Captcha retries never trip the search/print breaker.
- **Mirror-manual:** `scripts/ec_live_experiment.py --mirror-manual` is a
  single-row isolation query (Ward -AG, survey 173, blank subdiv,
  01-Nov-2005..30-Nov-2026, Trichy Joint 1, budget 5). Dry-run by default;
  live still needs `--go` and `AI_LEGAL_EC_LIVE_EXPERIMENT=1`. Not run live
  in this increment.
