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
3. **Count first**: POST the official search (`searchDocYearWise`) *without*
   generating a certificate PDF, and read `countNoRecords`.
4. If the count is **200 or fewer**, download the official EC PDF for that
   window, parse it, and keep the HTML first-page extract as supporting
   evidence.
5. If the count is **over 200**, bisect the date range and repeat (minimum
   span 31 days). Do not download a certificate for an overflowing window.
6. Combine downloaded certificates, dedupe records, and reconcile PDF /
   HTML counts against each window's `countNoRecords`. Any mismatch or
   undownloaded window is `NOT_CHECKED`, never "no encumbrance".
7. Persist the split tree and every final window in `ec_query_plan.json`.
   A later `--resume_run` reuses Engine A output and already-verified
   windows (`CERTIFIED` / `NIL_VERIFIED`) and continues the rest.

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

After the user's review of the 8396 gaps, four offline changes were made.
Full narrative and reasons: the dated log, section 10.

| Hash | What |
|------|------|
| `06fc83296a426a795b87260e7527f1fef6f38ec9` | Planner harvests PR/parent **portal** villages, surveys and old SROs (3086/2007 → Piratiyur + Piratiyur(East) join WARD -AJ in the union; 3 villages can be one search). Resume adds those as **additional** count-first queries and does not redo WARD -AJ `NIL_VERIFIED` windows. Leftover TSLR shares `--ec-max-searches` and opens no session after the cap, and a prior NIL/CERTIFIED TSLR is skipped. A Master EC built only from the Engine A deed copy is relabelled `Deed_Document_Copy_NOT_an_EC.pdf`. Tests: 209 passed. |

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

- [2026-11-30 — EC portal investigation, validation, guard correction, 8396 count-first run](logs/2026-11-30_ec_portal_investigation.md)
