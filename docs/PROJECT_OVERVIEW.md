# Ai_legal — project overview

Living overview of the Tamil Nadu TNREGINET title-scrutiny pipeline
(`https://github.com/bb109098/ai_legal`, branch
`fix/pr-lineage-citation-traversal-and-urban-tslr`). Dated investigation logs
live under `docs/logs/`. This file is the map; the logs are the evidence.

**No tokens, passwords, captcha codes, CSRF values, cookies, or session
secrets belong in these docs.** Raw portal HTML from live runs may contain
those values and must stay in the local run folder, uncommitted.

## What this project is

Three deterministic Python engines (no runtime LLM) that turn a registered
Tamil Nadu deed into a *preliminary* title-scrutiny dossier:

| Engine | Role |
|--------|------|
| **A** | Fetch the root deed from TNREGINET, extract particulars, walk cited prior (PR) deeds, record concordance, old surveys, old villages, and old SROs. |
| **B** | Plan and run encumbrance-certificate (EC) searches, download official PDFs, combine, dedupe, and reconcile counts against the portal's `countNoRecords`. |
| **C** | Trace the title, assess EC coverage, and issue a preliminary opinion. A missing search is never a negative. Title is never CLEAR just because the chain looks continuous. A gap is `NOT_CHECKED`. |

Standing product rules are in `PROJECT_RULES_TNREGINET_360.md`. How to run a
scrutiny is in `ABOUT_ME_AND_HOW_TO_RUN.md` and `README.md`.

The live portal is reachable from the Windows workstation
(`D:\ai_legal_clean` on DESKTOP-CDU07D5), not from the shared agent box.
The box holds the git checkout used to develop and test.

## Current goal (as of 30 Nov 2026, 13:49 IST (Asia/Calcutta))

The pipeline's **current** goal is to **fetch and download every EC entry**
and to convert the official certificate **PDF to JSON faithfully**. Engine C
title scrutiny is deferred and will be fine-tuned later as a separate stage.

That means: every serial on the certified PDF is captured; rows and the four
boundaries that wrap onto the next page are stitched; document number, year,
dates, nature, parties, schedule, survey, extent, and boundaries are kept in
the certificate's own Tamil and English; and the HTML 10-row extract is only
a first-page cross-check, not the source of the ledger.

### Raw EC data before the PDF (offline investigation)

Saved search-result HTML and the portal's own EC view/download JavaScript
were inspected. **No live searches were made.** The box cannot reach
TNREGINET; no static JS was fetched from the portal either.

| Source | What it actually carries | Vs the certified PDF |
|--------|--------------------------|----------------------|
| `#DocPropertyDesc` on the search result page | At most **10 rows × 6 columns** (a DisplayTag first page): typically document number/year, SRO, district, village, survey, property type. `pagelinks` is just `"1"`; client pagination never fires on the saved pages. | Index only. Missing parties, dates, nature, extent, boundaries, remarks, volume/page, PR. Not the full entry list when `countNoRecords` > 10. |
| Sibling `*_records.json` | The same 10×6 first-page extract, written by the client from that HTML table. | Same limits. Not the ledger. |
| Hidden `countNoRecords` | The portal's count for the window (e.g. 1579 Job 02 = **194**). | The Job 02 PDF has **191** unique serials 1–191, no gaps. The 3-count gap is a **source discrepancy**, not three dropped table rows. Record it; do not invent entries. |
| Hidden `jsonString` / `previewECWisePdf` | Present on the search form, **empty at search time** on the saved pages. | Not a hidden full-entry JSON payload. |
| DisplayTag `pagebanner` | May say "No items found." even when rows and a non-zero count are present. | Ignore as a nil signal. |
| Portal JS (`printEC` / `generatePdf`) | `generatePdf()` just calls `printEC()`. `printEC` posts `actionVal=directPrintDwnLoad`, `screenId=700786`, template `8400004`. No JSON/XML results endpoint for the search rows was found in the saved scripts. | This is the endpoint that **renders the official PDF**. |
| Official EC PDF (iText 7.0.4) | Text layer (selectable text). No annotations and no embedded file attachments were found. `pdfplumber` table extraction is the path of record; the text layer is available as a cross-check. | **Complete source** for every entry in the window that the certificate actually contains. |

**Recommendation:** keep the certified PDF as the complete source of EC JSON.
Use the HTML 10-row / 6-column extract only as a first-page cross-check
(and keep `countNoRecords` as the portal's own count to reconcile against).
Do not treat the search-result HTML as a substitute for the certificate.
After each download, extract every PDF entry to JSON and compare the unique
serial / document-id count with `countNoRecords`; a mismatch is a documented
discrepancy, not a licence to invent rows.

Page-break stitching lives in `PDFDeterministicExtractor._is_continuation_row`
and `_stitch_continuation_cell`, locked by tests on the real 1579 Job 02
certificate (96 pages) plus the sampled-row fixture. Schedule remarks are
harvested by `engines/identity_utils.py` so flat/plot/ward/block/town-survey
come from the remarks text (e.g. 8396 unit **C-1319**, ward **AJ**; 1579 plot
**26**, ward **AG**, block **14**, TS **13**) and are never defaulted to plot
26. Party wraps and `(முக.)` / `(முத.)` role tags are repaired without
splitting a full name.

### Never drop a PDF row, and one FINAL_OUTPUT folder

As of 16:34 IST (Asia/Calcutta) on 30 Nov 2026 (user-approved, offline):

- The merger **no longer silently drops** certificate rows that have no
  document number or registration year. Each is kept under a unique key
  (`source PDF` + serial / row index), flagged
  `NO_DOC_NUMBER_KEPT_FOR_REVIEW`, sorted by date when one is present
  (otherwise at the end of its source window), and counted in the
  reconciliation totals. Two doc-less rows are collapsed only when they
  come from **overlapping date windows** and share the same execution /
  registration date, nature, and parties text (a `dedup_note` is recorded).
- At the end of Engine B, and on `--resume_run` / `--final-output-only`,
  the run writes `<run_dir>/FINAL_OUTPUT/` with only what you need:
  `Master_Property_EC_<from>_to_<to>.pdf` (merged **certified survey EC
  PDFs only** — never a deed copy; the file is omitted if none exist),
  `Final_EC_Ledger.json`, `EC_Coverage_Reconciliation.json` + `.txt`
  (per-window portal count, PDF serials, JSON entries, status
  MATCHED / MISMATCH / NIL_VERIFIED / BUDGET_EXHAUSTED / PENDING, plus
  totals for duplicates removed and doc-less rows kept), clearly named
  copies of the target and parent/PR deeds, and a `README.txt` that
  states plainly if coverage is **INCOMPLETE** and what remains.
  Trace folders are left untouched.

Details: the dated log, section 12.

## EC search design (Engine B)

The goal is a flawless title EC search: no missed survey, old survey, old
village, or old SRO, while staying inside the portal's daily limit
(the page text is "Maximum Limit of 100 request") and doing as few *actual
certificate* downloads as possible.

### Union query (count-first, default since `836a92f`)

1. Harvest the union of surveys, villages, old villages, and old SROs from
   the root deed **and** every PR deed Engine A verified.
2. Emit **one combined query per SRO** (`union_queries` in the search plan).
   All surveys for that SRO go in the same search (survey rows are
   unlimited). **At most 3 villages per search**; extra villages are batched.
3. **Phase 1 — count only** (`user.log`: `Phase 1: counting...`): POST the
   official search (`searchDocYearWise`) *without* generating a certificate
   PDF, and read `countNoRecords`. One portal session may be reused for
   every count, including after an overflow split (no print happens here,
   so the report buffer cannot poison a later download).
4. If the count is **190 or fewer** (`EC_OVERFLOW_THRESHOLD`; override with
   `--ec-max-records` / `AI_LEGAL_EC_MAX_RECORDS`), the window is saved in
   `ec_query_plan.json` as `COUNTED` (or `NIL_VERIFIED` when the count is
   0). Counts are reused on `--resume_run`; they are not searched again.
5. If the count is **over 190**, bisect the date range and repeat Phase 1
   (minimum span 31 days). Do not download a certificate for an overflowing
   window.
6. **Phase 2 — download** (`user.log`: `Phase 2: downloading window i/N`):
   for each counted leaf with 0 < count ≤ 190, open a **brand-new** portal
   session (new cookies, new captcha), do **exactly one** search for that
   period, and print immediately in that session. A second search is never
   run in a download session. A same-window retry opens another fresh
   session (backoff 30s / 2m / 5m / 10m) and is never date-split. The
   printed PDF is identified (SRO, villages, surveys, dates) and its
   serial count is checked against the **Phase-1** count, not the Phase-2
   HTML count. `--fetch-mode auto|direct|browser` selects HTTP print, a
   Playwright click of the portal's own Print link, or auto fallback.
   This supersedes the earlier db6ee26 “rotate after overflow, then
   search+print in the new session” policy: counting and downloading are
   now strictly separate phases.
   For 1579/2021 (206 → 83 + 123) the expected hits are **3 count searches
   + 2 download searches + 2 prints**, plus 1 count session and 2 download
   sessions.
7. Combine downloaded certificates, dedupe records, and reconcile PDF /
   HTML counts against each window's `countNoRecords` (the Phase-1 count). Any mismatch or
   undownloaded window is `NOT_CHECKED`, never "no encumbrance".
8. Persist the split tree and every final window in `ec_query_plan.json`.
   A later `--resume_run` reuses Engine A output and already-verified
   windows (`CERTIFIED` / `NIL_VERIFIED`) and retries `PRINT_FAILED`
   windows without splitting them again. New runs write traces under
   `_debug/`, `user.log` at the run root, and `FINAL_OUTPUT/` on top.
   Deeds are saved as `Deed_<doc>_<year>.pdf`. Portal hits are counted
   in a per-day request ledger (stop before 100).

Legacy per-survey jobs (`MASTER_SRO_BATCH`, `PRIMARY_SURVEY`,
`PARENT_SURVEY`, `LAYOUT_AUXILIARY`) are marked `COVERED_BY_UNION_QUERY`
when count-first runs. **Urban TSLR (ward / block / town-survey) jobs are
not covered by the survey-wise union** and still run afterwards. As of
30 Nov 2026, `--ec-max-searches` caps only the count-first runner, not
the leftover TSLR job.

### 35-year coverage policy

User rule: a **30–35 year** EC (default 35, `AI_LEGAL_EC_POLICY_YEARS`) is
enough, **unless Engine A cites a parent deed older than that window**.
Engine C applies this when judging coverage (`COMPLETE_WITHIN_POLICY` vs
`INCOMPLETE`). Engine B's planner still *schedules* searches from
`01-Jan-1975` to today, so older-than-policy years may still be queried
and, if they fail, Engine C can treat them as non-blocking when no cited
parent falls in them.

### Portal protocol the client now follows

Official page JS (`searchDocDtlsYearWise`) does, in order:

1. `await getVillageDetails()` — POST, parameters on the query string,
   empty body. `surveyNumber=0` / `subDivisionNumber=0` for non-revenue
   villages. An empty `<#>` payload allows the search (`validVillage=1`).
   A "Data Availability Period for Village …" payload allows the search
   (`validVillage=2`). Any other warning **rejects** the search and is
   never a nil.
2. `updateContainer(url, "", 'searchComponentSection')` — the form is
   serialized onto the **query string**, body is empty, `Referer` is the
   EC search page.

`updateContainer` itself is defined in `CommonAjaxLib.js`, which is
HTML-commented out on the live page and 404s at
`/portal/script/CommonAjaxLib.js`. The client therefore mirrors the
*call sites*, not a fetched copy of that library.

Captcha: only a **visible** `#incCaptcha` text is a server rejection.
The JS source string `Please Enter Valid Captcha` is not.

Nil vs failure (corrected `a3ae891`, 30 Nov 2026):

- **Verified nil**: `countNoRecords` is present and equals 0, no result
  rows, no visible captcha, not a daily-limit page, **and** the portal
  echoed the submitted surveys in `#multiAddSurveyReadOnly` (or returned
  a header-only `#DocPropertyDesc` table). Recorded as `NIL_VERIFIED`
  with `nil_evidence`.
- **Failed / unrendered**: missing count, or count 0 with **no** echoed
  surveys and no results table. Stays `UNRENDERED_SEARCH`. **Never
  recorded as nil.**
- **Real results**: `#DocPropertyDesc` data rows and a non-zero
  `countNoRecords`. The pagebanner may still say "No items found."
  (portal quirk, confirmed on a 98-row page).

## How to resume the 8396/2022 run (current work)

On 30 Nov 2026 the count-first run for **8396/2022, Trichy Joint 1**
stopped cleanly when `--ec-max-searches 12` was reached, so the remaining
portal budget for that day was not exhausted against the 100-request
limit. The plan is in:

`D:\ai_legal_clean\output\run_20261130_Doc_8396_2022_Trichy_Joint_1_countfirst\ec_query_plan.json`

Resume (Windows workstation, after `git pull --ff-only`):

```text
cd D:\ai_legal_clean
$env:PYTHONIOENCODING='utf-8'
python -u run_scrutiny_pipeline.py --doc 8396 --year 2022 --sro "Trichy Joint 1" --sro_id "20445:1" --ec-max-records 200 --ec-max-searches 20 --resume_run "D:\ai_legal_clean\output\run_20261130_Doc_8396_2022_Trichy_Joint_1_countfirst" --no_browser
```

Adjust `--ec-max-searches` to the day's remaining budget. A realistic
finish estimate for 8396 is **about 45–75 searches** (see the dated log):
the remaining WARD -AJ windows (1374 post-2017 records still uncertified)
plus a new count-first query for Piratiyur + Piratiyur(East). That may
need two days under the ~100-request limit. The leftover TSLR job (already
NIL_VERIFIED) is skipped and shares the same cap. No portal calls were
made after the 13:05 run on 30 Nov.

Details, numbers, and open questions: `docs/logs/2026-11-30_ec_portal_investigation.md`.

## Offline fixes later on 30 Nov 2026 (no portal calls)

After the user's review of the 8396 gaps, planner/harvest changes were
logged in section 10 of the dated log. A later offline pass the same
afternoon (no portal calls) focused on EC PDF→JSON fidelity, remarks
identity, party repair, and the raw-source investigation above. Details:
the dated log, section 11. A further offline pass the same afternoon
keeps doc-less ledger rows and writes a per-run `FINAL_OUTPUT/` pack
(section 12).


| Hash | What |
|------|------|
| `1fbaf2a30e624ed7ec28a61a651500609e848c9c` | Planner harvests PR/parent **portal** villages, surveys and old SROs (3086/2007 → Piratiyur + Piratiyur(East) join WARD -AJ in the union; 3 villages can be one search). Resume adds those as **additional** count-first queries and does not redo WARD -AJ `NIL_VERIFIED` windows. Leftover TSLR shares `--ec-max-searches` and opens no session after the cap, and a prior NIL/CERTIFIED TSLR is skipped. A Master EC built only from the Engine A deed copy is relabelled `Deed_Document_Copy_NOT_an_EC.pdf`. Tests: 209 passed. |
| `a90d46c017db76229ad95f85fd3542f8a5f5c322` | EC PDF→JSON: page-break row stitching locked on the real 1579 Job 02 certificate; remarks identity (8396 unit C-1319 / ward AJ; 1579 plot 26 / ward AG / block 14 / TS 13); party wrap repair; merger no longer defaults plot 26. Offline raw-source investigation (HTML 10×6 index only; certified PDF is the complete source). Tests: 222 passed. |
| `e9684844b7af8d900a291e397f2e46360b3693b7` | Keep doc-less EC rows (flagged `NO_DOC_NUMBER_KEPT_FOR_REVIEW`; collapse only on overlapping windows + identical date/nature/parties). Write `<run>/FINAL_OUTPUT/` (certified Master EC only if any exist, ledger, coverage reconciliation, deed copies, README stating INCOMPLETE when needed). `--final-output-only` is offline. Tests: 232 passed. |

The existing 8396 `ec_query_plan.json` is updated on `D:\ai_legal_clean` with the extra village query (status `PENDING`) before resume.

## Code commits that affect the portal client (Nov 2026)

| Hash | What | Kept / refined? |
|------|------|-----------------|
| `836a92f` | Count-first union query, daily-limit stop, 35-year policy hook in Engine C | Kept |
| `ca95dc8` | POST search fields on the query string, empty body; visible-captcha guard; first `UNRENDERED_SEARCH` guard | **Query-string POST kept** (validated 30 Nov). The "blank form is never a nil" half was **refined** in `a3ae891`. |
| `31c6f31` | Call `getVillageDetails` before each search, matching official JS | Kept (prelude returned `validVillage=2` on the validation search) |
| `a3ae891` | Genuine nil recognised only with evidence; failed searches stay failed; tests 200 passed | Kept |

Do not force-push this branch.

## Dated logs

- [2026-11-30 — Two-phase count then per-window fresh-session download (section 16)](logs/2026-11-30_ec_portal_investigation.md#16-two-phase-count-then-per-window-fresh-session-download-no-live-portal)
- [2026-11-30 — 1579/2021 17:36 IST live test (section 15): print payload was correct; overflow session poisoned later prints](logs/2026-11-30_ec_portal_investigation.md#15-15792021-1736-ist-live-test--print-payload-correct-session-poisoned-after-overflow)
- [2026-11-30 — Print request vs the browser, 190-record cap, production-grade fetch (section 14)](logs/2026-11-30_ec_portal_investigation.md)
- [2026-11-30 — 1579/2021 16:50 run diagnosis (no certified EC PDF; print failed, budget burned on splits)](logs/2026-11-30_1579_run_165050_diagnosis.md)
- [2026-11-30 — EC portal investigation, validation, guard correction, 8396 count-first run](logs/2026-11-30_ec_portal_investigation.md)
