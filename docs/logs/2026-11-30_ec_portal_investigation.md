# 2026-11-30 — TNREGINET EC portal investigation

All times are **Asia/Calcutta (UTC+5:30)**. No tokens, captcha codes, CSRF
values, cookies, or credentials are recorded here. Raw response bodies from
live calls stay in the local Windows run folders and are not committed.

This log is for a later detailed review. It covers: why a 13 Nov count of 98
was first misread; what the user confirmed manually; the validation search on
a known-positive window; the `UNRENDERED_SEARCH` guard correction; every
portal finding today; every related commit; the budgeted 8396/2022
count-first run; and open questions.

## 1. Starting point

- Repo: `https://github.com/bb109098/ai_legal`, branch
  `fix/pr-lineage-citation-traversal-and-urban-tslr`.
- Windows working tree: `D:\ai_legal_clean` on DESKTOP-CDU07D5. The shared
  agent box cannot reach TNREGINET; live calls run on that PC.
- Daily portal limit: on the order of 100 application requests ("Maximum
  Limit of 100 request"). Standing instruction: stop before roughly 90
  requests for the day; the query plan is saved so work can resume tomorrow.
- The PC had been offline since the 13 Nov 8396/2022 and 1579 runs. It came
  back today. Code was fast-forwarded to `836a92f`, then to the client
  protocol commits below.

## 2. Where the 13 Nov "count of 98" actually came from

An untracked probe script (`_probe_ec_session.py`, never committed) used:

- Village: **K-Abishekapuram**
- Surveys: **173/2H** and **173/2** (defaults taken from the **1579** deed)
- Dates: **30-Jul-2019 to 20-May-2020**
- A comment that this window was a "known HTML count=98" live result

That comment was **wrong**. The date window was copied from an 8396 job, not
from a 173/2H result.

The HTML file that actually has `countNoRecords=98` is:

`D:\ai_legal_clean\output\run_20261113_113542_Doc_8396_2022_Trichy_Joint_1\ec_engine_full_trace\downloaded_ec_pdfs\EC_JOB_02_MASTER_SRO_PRIMARY_Trichy_Joint_1_B01_Trichy_Joint_1_30-Jul-2019_to_20-May-2020.pdf.search_resp.html`

It is **JOB_02_MASTER_SRO_PRIMARY** from the 13 Nov **8396/2022** run:

- SRO: Trichy Joint 1 (`20445:1`)
- Village: **WARD -AJ (Piratiyur East)** (portal id later confirmed as `700546089`)
- Surveys: **71/2, 94/1, 95/1**
- Dates: 30-Jul-2019 to 20-May-2020
- `countNoRecords=98`, `#DocPropertyDesc` present with 10 first-page rows
  (first documents 4627/2019 …), `#multiAddSurveyReadOnly` listing 71/2,
  94/1, 95/1
- Pagebanner still says "No items found." (portal quirk)

The 1579 deed (K-Abishekapuram, 173/2H and parent 173/2) is a different
property. Today's probes searched that 1579 identity over the 8396 MASTER
dates.

## 3. User's manual confirmation (t49u)

The user checked manually: **173/2H, K-Abishekapuram, 30-Jul-2019 to
20-May-2020 has no registered documents.**

So a live response of `countNoRecords=0` and no `#DocPropertyDesc` for that
query may be the portal's genuine nil, not a failed search. That is what
had to be proved (or disproved) with a known-positive window before
changing the guard.

## 4. Timeline of portal findings today

### ~11:29 — TLS / connection resets

The first probe folder `_probe_ec_session_20261130_112921` failed at session
init with `ConnectionResetError` 10054. DNS and TCP 443 were fine; the TLS
handshake was reset after about 19.6 seconds. PowerShell HTTPS to the
homepage timed out. Python `requests` to the homepage and the EC search
page were reset. This was a **portal / path outage**, not a client-code
bug. No pipeline was started.

### ~12:11–12:12 — Homepage recovered; first probe (body POST)

After the user said the portal was working, a Python GET of the homepage
returned **200** in about 10.9 seconds (301, then 302).

Probe `_probe_ec_session_20261130_121226` established a session, solved
captcha, and ran **three searches** on the 173/2H / K-Abishekapuram window
(the mismatched query). All three returned HTTP 200, `countNoRecords=0`,
no `#DocPropertyDesc`. A second and third search were flagged
`captcha_required` — a **false positive**: a regex matched the JS source
string `Please Enter Valid Captcha`, not a visible `#incCaptcha` message.

At the time this was read as "search is broken / blank form." Two other
facts later changed that reading: the query was the empty 173/2H window,
and official result pages also leave SRO / date / survey **inputs empty**.
They differ by having a results table and a non-zero count.

Two accidental GETs to `/portal/scripts/` and `/portal/js/` (looking for
`updateContainer`) returned the homepage HTML (~725 KB). Those count as
application hits.

### ~12:24 — Query-string POST probe (commit `ca95dc8` already applied)

Offline comparison with the 13 Nov good HTML showed the official JS appends
the serialized form to the **query string** and calls `updateContainer`
with an **empty body**. The client was posting fields in the body.

Commit **`ca95dc8`** (`fix(ec): post search fields on the query string; blank form is never a nil`):

- `post_ec_search` / `build_ec_search_url`: fields on the query string,
  empty body, `Referer` set, URL not logged (it contains the form).
- `UNRENDERED_SEARCH` guard: a blank form with default count 0 and no
  table was treated as a failed search, never a nil.
- Visible `#incCaptcha` only.
- Orchestrator session-reuse retry also fires on unrendered.
- Tests: 191 passed (was 182 + 9).
- Pushed `836a92f..ca95dc8`. PC pulled fast-forward.

Live probe `_probe_ec_session_20261130_122448` (query-string POST) still
returned count 0 / no table on the 173/2H window. The new guard stopped
after one search (budget protection).

**Why the query-string change was kept:** it matches official JS, and the
later 12:58 validation on a known-positive window returned a real 98-row
result page using this method. The "blank form is never a nil" half was
later refined (`a3ae891`), not the transport.

### ~12:27–12:35 — `CommonAjaxLib.js` 404 and `getVillageDetails`

`updateContainer` is defined in `CommonAjaxLib.js`. On the live page that
script tag is HTML-commented out, and `GET /portal/script/CommonAjaxLib.js`
is **404**. The definition is therefore not fetched from the live site.
Call sites still use an empty string body for search, or `serializeArray()`
for other flows.

Official sequence: `searchDocDtlsYearWise()` does `await getVillageDetails()`
**before** the search POST.

Commit **`31c6f31`** (`fix(ec): call getVillageDetails before each search, matching official JS`):

- Prelude POST, `parse_village_details_response`, `validVillage` copied
  into the search payload.
- A prelude **rejection is never a nil**.
- Tests: 194 passed (191 + 3).
- Pushed `ca95dc8..31c6f31`. PC pulled fast-forward.

Live probe `_probe_ec_session_20261130_123511`: prelude did not block;
search still came back count 0 / no table on 173/2H; guard stopped after
one search. Village K-Abishekapuram id 17908, SRO Trichy Joint 1
`20445:1`. This probe did not yet save the raw `getVillageDetails` body
(later validation does).

**Why this commit was kept:** the official JS requires the prelude, and
the 12:58 validation prelude returned HTTP 200, 215 bytes, `allowed=true`,
`validVillage=2` ("Data Availability Period for Village …").

### Hypotheses that were still open after 12:35 (before the user's nil confirmation)

If a *known-positive* window had also come back count 0, the client would
still have been broken. Remaining ideas at that point (several are now
downgraded):

- `getVillageDetails` body might be HTML without `<#>` (treated as allowed).
- `updateContainer` might be GET, or POST with both body and query.
- The live page comments out `jquery.js` and `CommonAjaxLib.js`; a browser
  Search might also be broken unless a cached copy is used.
- Captcha encoding, CSRF refresh, or `X-Requested-With` on a session GET.

The user's manual nil, plus the 12:58 validation, made "the client never
returns results" the wrong diagnosis for the 173/2H probes.

### 12:58 — Validation search on the known-positive 8396 MASTER window

Approved by the user (t51u). One count-only search, every raw response
saved, including `getVillageDetails`.

Output folder (local, contains session material, **not committed**):

`D:\ai_legal_clean\output\_validate_positive_20261130_125833`

Query (the real 13 Nov count-98 window):

- SRO: Trichy Joint 1 (`20445:1`), zone Trichy, district 20034
- Village requested: `WARD -AJ (Piratiyur East)` and `Piratiyur East`
- Matched: **WARD -AJ (Piratiyur East)**, id **`700546089`**
- Surveys: **71/2, 94/1, 95/1**
- Dates: **30-Jul-2019 to 20-May-2020**
- Expected count: 98

Results:

| Step | Outcome |
|------|---------|
| Session | Established; captcha verified on attempt 3 |
| `getVillageDetails` | HTTP 200, 215 bytes, starts `<?xml …?><#>Data Availability Period for Village WARD -AJ (Piratiyur East)… From 30-Jul-2019 To 20-May-2020`. Parsed `allowed=true`, `validVillage=2`. |
| Search | HTTP 200, **87,012 bytes**, **`countNoRecords=98`**, `#DocPropertyDesc` **present**, **10 data rows**, first documents 4627/2019 … 4946/2019 (survey field `71/2,94/1,95/1`, last row `95/1PART`). Matches the 13 Nov page. |
| `#multiAddSurveyReadOnly` | Header + 71/2, 94/1, 95/1 |
| Pagebanner | "No items found." (same quirk as 13 Nov) |
| Pagelinks | "1" |
| `btn_ApplyEC` | Present (not present on the genuine nil pages) |
| Visible captcha | None |
| Daily-limit page | No |
| Client verdict | `success=true`, `nil=false`, `portal_record_count=98`, `pdf_status=COUNT_ONLY` |
| Then-current unrendered guard | `false` (correct for a results page) |

**The client works.** A real result page differs from a genuine nil as
follows (both leave SRO / date / survey *inputs* empty):

| Feature | Genuine nil (173/2H probes, ~81–82 KB) | Real results (validation, 87,012 bytes) |
|---------|----------------------------------------|-----------------------------------------|
| `countNoRecords` | present, **0** | present, **98** |
| `#DocPropertyDesc` | absent | present, 10 data rows |
| `#multiAddSurveyReadOnly` | **populated** with 173/2H (or 173/2, or both) | **populated** with 71/2, 94/1, 95/1 |
| Pagebanner / pagelinks | empty | "No items found." / "1" |
| `btn_ApplyEC` | absent | present |
| `isECValid` | N | N |
| `validVillage` in the form | 1 | 1 (even when the prelude returned 2) |

The echoed `#multiAddSurveyReadOnly` rows are the evidence that the search
**executed**. A bounced pre-search form has the default count 0, no
results table, and **no** echoed surveys (it may have an empty
`#multiAddSurvey` editor table, which is ignored).

## 5. Guard correction (`a3ae891`)

`is_unrendered_search_response` had treated "no `#DocPropertyDesc` and
count 0 (or missing) and blank form fields" as `UNRENDERED_SEARCH`. Official
result pages *and* genuine nil pages both have blank form fields, so the
173/2H nil was misclassified as a failure. Downstream already knew how to
record `NIL_VERIFIED` when a zero count passed the guard; the guard fired
first.

Correction (never treat a failure as nil):

- New helpers: `echoed_search_surveys`, `nil_search_evidence`,
  `is_verified_nil_search_response`.
- **Verified nil** requires all of: `countNoRecords` present and 0; no
  result data rows; no visible `#incCaptcha`; not a daily-limit page; and
  either echoed surveys in `#multiAddSurveyReadOnly` **or** a header-only
  `#DocPropertyDesc`.
- A **missing count field is never a nil**, even if surveys were echoed.
- A bounced blank form (count 0 or missing, no table, no echoed surveys)
  stays `UNRENDERED_SEARCH`.
- `execute_ec_search` returns `nil_evidence` on a nil. The non-count-only
  path no longer treats a missing count as nil.

Tests added in `tests/test_ec_search_guards.py`: genuine nil →
`NIL_VERIFIED`; count-only nil; captcha on a nil-shaped page stays
`SESSION_REJECTED`; missing count + echoed surveys stays unrendered / not
nil; the live `getVillageDetails` "Data Availability Period" body allows
the search (`validVillage=2`). Existing blank-form tests still require
`UNRENDERED_SEARCH` and `FAILED`.

**Full suite: 200 passed** (194 previous + 6 new).

```text
commit a3ae891a44f4c8b4a71499a1b9ae2cca77f14182
fix(ec): recognise a genuine portal nil; keep failed searches failed
```

Pushed (no force) to `origin/fix/pr-lineage-citation-traversal-and-urban-tslr`.
`D:\ai_legal_clean` fast-forwarded `31c6f31..a3ae891`.

The untracked probe script was not committed. Its "known count=98" comment
should be treated as incorrect if the file is reused.

## 6. 8396/2022 count-first run (same day, after validation)

### Why the command was not a naïve re-fetch

The original brief command would have re-fetched Engine A (root deed + PR
lineage) from the portal and then run Engine B with the default search
budget of 60. That would have spent a large part of today's remaining
limit before any new EC count, and could have overrun 90 requests.

Instead, Engine A was **reused** from the 13 Nov run (already complete:
8396/2022 and cited parent **3086/2007**, both at Trichy Joint 1). A clean
folder was copied *without* the old Engine B traces:

`D:\ai_legal_clean\output\run_20261130_Doc_8396_2022_Trichy_Joint_1_countfirst`

Absolute paths in JSON were rewritten. `--ec-max-searches 12` was set so
the day would stop cleanly inside the plan, not on the portal's 100-request
page. `--ec-max-records 200 --no_browser` as in the original brief.

Started **13:05:36** Asia/Calcutta, PID 24492. Plan `updated_at`
**2026-11-30T13:06:47**. Pipeline then finished Engine C on the partial
results and exited.

Command actually used:

```text
python -u run_scrutiny_pipeline.py --doc 8396 --year 2022 --sro "Trichy Joint 1" --sro_id "20445:1" --ec-max-records 200 --ec-max-searches 12 --resume_run "D:\ai_legal_clean\output\run_20261130_Doc_8396_2022_Trichy_Joint_1_countfirst" --no_browser
```

### Engine A lineage (what the union should have covered)

| Deed | Role | SRO | Villages in portal data | Surveys |
|------|------|-----|-------------------------|---------|
| 8396/2022 | Root sale, registered 05-Dec-2022, consideration Rs. 3,87,050, UDS 384 sqft | Trichy Joint 1 (`20445:1`) | WARD -AJ (Piratiyur East) | 19, 71/2, 94/1, 95/1. Remarks also give **new ward AJ, new block 2, new T.S. No. 19**. |
| 3086/2007 | Cited parent, `CONCORDANCE_CONFIRMED` (score 150) | Trichy Joint 1 | **Piratiyur**, **Piratiyur(East)** (two schedules) | 71/2, 94/1, 95/1 |

No other SRO appears. Depth 1, two verified deeds. **3086/2007 has no
retained official PDF**: `pdf_data` is empty,
`deeds/02_PR_Doc_3086_2007/02_pdf_detailed_extraction.json` is 2 bytes,
`official_pdf_retained` is empty. Concordance used portal search
metadata only.

### What the planner actually emitted

Offline (and again in the live run) `ECMatrixPlanner.plan_from_engine_a_run`
produced:

- **harvested_envelope villages:** only `WARD -AJ (Piratiyur East)`.
  Parent names **Piratiyur** and **Piratiyur(East)** were **not**
  harvested. Likely cause: the planner is driven by PDF schedules, and
  3086 has no PDF extraction.
- **primary surveys:** 71/2, 94/1, 95/1. Bare **19** correctly treated as
  Town Survey (TSLR entry ward AJ, block 2, T.S. 19), not as a survey-wise
  number.
- **parent_surveys / layout_surveys:** empty.
- **sros_by_era:** Trichy Joint 1 only, first/last seen 2022 (parent year
  2007 not reflected in that era list).
- **union_queries (the count-first query):** one query,
  `UQ_01_Trichy_Joint_1`, village `WARD -AJ (Piratiyur East)`, surveys
  71/2 + 94/1 + 95/1, dates **01-Jan-1975 to 30-Nov-2026**.
- **Legacy jobs (5):** TSLR ward/block TS 19; MASTER batch; three
  per-survey jobs. After count-first, the survey-wise jobs are marked
  `COVERED_BY_UNION_QUERY`. The TSLR job still runs.

This is a real coverage gap relative to the design ("union of … old
villages … from the deed and PR deeds"). See open questions.

### Count-first splits (12 searches, threshold 200)

Plan file:
`…/run_20261130_Doc_8396_2022_Trichy_Joint_1_countfirst\ec_query_plan.json`

Signature `b7790051b2d936e6`. Settings: threshold 200, min span 31 days,
max_searches 12. Status: **INCOMPLETE**. `searches_used_total=12`,
`final_windows=9`, `ok_windows=4` (all nil). `resumed_windows=0`.

Split tree (authoritative HTML `countNoRecords`):

| Dates | Depth | Count | `pdf_status` |
|-------|-------|-------|--------------|
| 01-Jan-1975 .. 30-Nov-2026 | 0 | **1374** | OVERFLOW |
| 01-Jan-1975 .. 15-Dec-2000 | 1 | **0** | NIL |
| 16-Dec-2000 .. 30-Nov-2026 | 1 | **1374** | OVERFLOW |
| 16-Dec-2000 .. 08-Dec-2013 | 2 | **0** | NIL |
| 09-Dec-2013 .. 30-Nov-2026 | 2 | **1374** | OVERFLOW |
| 09-Dec-2013 .. 04-Jun-2020 | 3 | **366** | OVERFLOW |
| 09-Dec-2013 .. 07-Mar-2017 | 4 | **0** | NIL |
| 08-Mar-2017 .. 04-Jun-2020 | 4 | **366** | OVERFLOW |
| 08-Mar-2017 .. 21-Oct-2018 | 5 | **128** | PORTAL_TRANSIENT_ERROR (error-page PDF 2×; HTML count 128 used; then split) |
| 08-Mar-2017 .. 29-Dec-2017 | 6 | **0** | NIL |
| 30-Dec-2017 .. 21-Oct-2018 | 6 | **128** | PORTAL_TRANSIENT_ERROR (error-page PDF 2×; split again) |
| 30-Dec-2017 .. 26-May-2018 | 7 | **23** | PORTAL_TRANSIENT_ERROR (error-page PDF 2× even at count 23; split queued, budget ended) |

Final windows:

| Dates | Status | Count |
|-------|--------|-------|
| 01-Jan-1975 .. 15-Dec-2000 | **NIL_VERIFIED** | 0 |
| 16-Dec-2000 .. 08-Dec-2013 | **NIL_VERIFIED** | 0 |
| 09-Dec-2013 .. 07-Mar-2017 | **NIL_VERIFIED** | 0 |
| 08-Mar-2017 .. 29-Dec-2017 | **NIL_VERIFIED** | 0 |
| 30-Dec-2017 .. 13-Mar-2018 | **BUDGET_EXHAUSTED** | not searched |
| 14-Mar-2018 .. 26-May-2018 | **BUDGET_EXHAUSTED** | not searched |
| 27-May-2018 .. 21-Oct-2018 | **BUDGET_EXHAUSTED** | not searched |
| 22-Oct-2018 .. 04-Jun-2020 | **BUDGET_EXHAUSTED** | not searched |
| 05-Jun-2020 .. 30-Nov-2026 | **BUDGET_EXHAUSTED** | not searched |

The guard correction worked live: early windows were recorded as
`NIL_VERIFIED` with `countNoRecords=0`, not as `UNRENDERED_SEARCH`.

All **1374** survey-wise hits for this village + 71/2, 94/1, 95/1 sit
**on or after 30-Dec-2017** in the portal's WARD -AJ index. That does
**not** prove there are no earlier documents under the parent village
names (Piratiyur / Piratiyur(East)). Parent **3086/2007** falls inside a
`NIL_VERIFIED` WARD -AJ window — a contradiction unless the 2007 deed is
indexed under a different village, a different survey writing, or a
period the portal does not serve for WARD -AJ. Treat those early nils as
nil **for the village that was searched**, not as "the parent deed does
not exist."

Implied remaining counts (unverified until children are searched):
366 in 08-Mar-2017 .. 04-Jun-2020, of which 128 in 30-Dec-2017 ..
21-Oct-2018 (23 of those in 30-Dec-2017 .. 26-May-2018); and
1374 − 366 = **1008** in 05-Jun-2020 .. 30-Nov-2026. Several more
halves will be needed tomorrow to get every leaf to 200 or below, then
certificate downloads.

Warnings recorded: three `ADAPTIVE_SPLIT_ON_ERROR_PAGE` (including one at
count 23, well under 200) and four `SPLIT_COUNT_SUM_UNVERIFIED` (children
not yet counted). The client correctly ignored the error-page PDF's fake
"1374 records" text and used the HTML count.

### PDF count vs search count

- **Certified survey-wise EC PDFs saved today: 0.**
- Three `*_records.json` files (10 HTML first-page rows each, same first
  document 778/2018, village WARD -AJ, survey field
  `19,71,71/2,94,94/1,95,95/1`, property type Flats) were saved from
  windows that then failed certificate generation. They are **not** a
  complete certificate and were **not** merged as certified coverage.
- Log: "No multi-page survey EC PDFs downloaded during current live run."
- The file named `Master_Property_EC_1975_2026.pdf` (2 pages, 134,605
  bytes) was compiled by merging the Engine A root file
  `official_encumbrance_certificate.pdf` (the 8396/2022 document copy,
  misnamed as an EC during the 13 Nov deed fetch). The unified ledger's
  **1 transaction** is that root sale, not a survey EC harvest.
- Reconcile: portal says 1374 survey-wise records in 1975–today; we have
  certified **0** of them. Remaining windows are `NOT_CHECKED`.

### Leftover TSLR job (not capped by `--ec-max-searches`)

After the 12 count-first searches, Engine B still ran
`JOB_01_TSLR_WAJ_B2_TS19` (ward/block wise, Ward AJ, Block 2, T.S. 19,
01-Jan-1975 to 30-Nov-2026). It opened **two further sessions** (the
search-budget cap does not apply to this leftover job) and the search
was recorded as **nil for the full 51-year span**. That nil is only for
the ward/block/TS search, not for the survey-wise union (which already
has 1374 hits after Dec 2017). Extra portal requests were consumed
after the intended stop. This cap leak should be fixed or the leftover
job should share the same budget.

The portal daily-limit page was **not** seen.

### Engine C verdict

- **Coverage:** `INCOMPLETE` (Engine B `INCOMPLETE_UNRESOLVED_PARCEL`).
- **5 blockers**, all `EC_WINDOW_NOT_CERTIFIED` / `BUDGET_EXHAUSTED`,
  from 30-Dec-2017 to 30-Nov-2026 (inside the 35-year policy window).
- `window_count` reported as 14 (plan windows plus related outcomes).
- Policy block: 35-year rule, cited parent **3086/2007**,
  `policy_exempt_windows` empty, `blocking_count_before_policy` 10.
  The incomplete windows are **not** older than policy, so they stay
  blocking. Correct.
- **Chain:** 3086/2007 → 8396/2022, status **`UNVERIFIED_LINK`**
  (parties not on record; parent extent not on record — consistent with
  the missing parent PDF and the parent not appearing in the partial
  ledger).
- **Title risk / opinion:** `INCOMPLETE_EC_COVERAGE`. Title **cannot**
  be certified clear. A missing search is not evidence of no
  transaction. This is the required behaviour.
- Target identity used: Doc 8396/2022, plot 26, SF 19, 71/2, 94/1, 95/1,
  384 sqft UDS, class `LAYOUT_PLOT`, village WARD -AJ (Piratiyur East).
  (`canonical_plot` 26 and fingerprint `ward: "esa"` look like parse
  oddities to re-check; they did not drive the coverage verdict.)
- Active mortgages: 0 (on the single ledger record only; unsearched
  periods are unknown).

Report paths (local):

- `…/06_title_scrutiny_report.json`
- `…/06_title_scrutiny_dossier.html`
- `…/ec_query_plan.json`
- `…/_pipeline.log` (may contain captcha codes and portal URLs; do not
  commit)

## 7. Request budget used on 30 Nov 2026

Exact portal accounting is not published by TNREGINET. Below is a
conservative reconstruction of **application** hits (homepage, EC page,
captcha, village combo, `getVillageDetails`, search POST, certificate
print / PDF). Static JS and 404s, and failed TLS handshakes, may or may
not count toward the 100; they are listed separately.

| Cluster (Asia/Calcutta) | What | Approx. application hits |
|-------------------------|------|---------------------------|
| ~11:29 | TLS resets (homepage, EC page, first probe). May not have counted. | several failed handshakes |
| ~12:11–12:16 | Homepage GET 200; two accidental homepage-sized GETs to `/portal/scripts/` and `/portal/js/`; first probe: session + captcha attempts + village match + **3 searches** | ~15 |
| ~12:24 | Second probe: new session + captcha + **1 search** (stopped by unrendered guard) | ~8 |
| ~12:27–12:35 | Static JS GETs (~16 × 200) and ~10 404s including `CommonAjaxLib.js`; third probe: session + captcha + **1 getVillageDetails** + **1 search** | ~8 app + ~26 static/404 |
| 12:58 | Validation: new session, captcha ×3, village match, **1 getVillageDetails**, **1 count-only search** (known-positive window) | ~10–12 |
| 13:05–13:07 | 8396 count-first: first session (captcha ×5), village match, **12 searches** each preceded by `getVillageDetails`, several certificate print/PDF attempts (error pages), **two mid-run new sessions**, then leftover TSLR job with **two more sessions** and **1 ward/block search** (nil) | ~40–60 |

**Order-of-magnitude total: about 80–100 application-side hits**, plus
static/404 and morning resets. The portal **did not** return the
"Maximum Limit of 100 request" page, so the stop at `--ec-max-searches 12`
did what it was meant to do for count-first. The uncapped TSLR job
afterwards was an extra, unplanned spend.

Tomorrow: use `--resume_run` on the same folder, pick a search cap that
fits the new day's budget, and expect many more count splits plus
certificate downloads for the 1374 post-2017 records.

## 8. Open questions

1. **Old villages not in the union.** Parent 3086/2007 portal data has
   villages Piratiyur and Piratiyur(East), but the planner harvested only
   WARD -AJ (Piratiyur East) from the root PDF. Should the planner also
   union `portal_data.villages` from every verified PR deed? Until that
   is done, a `NIL_VERIFIED` on WARD -AJ for 2000–2013 must not be used
   to explain away 3086/2007.
2. **Missing parent PDF.** Engine A accepted 3086/2007 on portal metadata
   but did not retain an official PDF. Engine C therefore has an
   `UNVERIFIED_LINK`. Worth a targeted re-fetch of that one deed, on a
   day with budget, rather than re-running all of Engine A.
3. **`--ec-max-searches` does not cap leftover TSLR jobs.** The 12-search
   stop still allowed a full-span ward/block search and two new sessions.
   The leftover job should share the same budget (or be deferred to
   resume).
4. **Engine B still schedules 01-Jan-1975 even though Engine C applies a
   35-year policy.** Today that cost four nil counts on pre-2017 halves
   (useful information, but they spent budget). A future optimisation is
   to start count-first at `today − 35 years` unless a cited parent is
   older, while still allowing an explicit 1975 run when needed.
5. **Certificate error pages at counts well below 200** (128 and even
   23). The adaptive split is correct and must continue; certificate
   generation may need a smaller practical download cap than 200, or a
   different print template / retry, to actually obtain PDFs.
6. **HTML first-page extracts (10 rows) vs certificate PDF.** For 128-
   and 23-count windows the HTML extract was saved but the PDF was an
   error page. Those 10 rows must not be treated as the full window.
7. **Master PDF naming.** `official_encumbrance_certificate.pdf` in the
   Engine A deed folder is the root *deed* copy. When no survey EC PDF
   is downloaded, the merger still folds that file into
   `Master_Property_EC_1975_2026.pdf`. That can look like an EC harvest
   when it is not.
8. **`validVillage` in the search form stayed 1** even when the prelude
   returned 2. Did not block results today; confirm the client copies the
   prelude value into the payload as intended.
9. **Identity parse oddities** in Engine C for 8396/2022: `canonical_plot`
   26, fingerprint `ward: "esa"`. Re-check against the Tamil remarks
   (new ward AJ, block 2, T.S. 19, and the flat / plot wording).
10. **Did the 13 Nov run already download certified survey ECs** for some
    post-2017 slices (it had a 98-row certificate for 30-Jul-2019 ..
    20-May-2020)? Those files were deliberately not mixed into today's
    clean folder. Resume should obtain official PDFs under the new
    count-first windows; a later audit may compare them to the 13 Nov
    PDFs without silently merging the two plans.

## 9. Resume recipe (for the next session)

```text
cd D:\ai_legal_clean
git pull --ff-only origin fix/pr-lineage-citation-traversal-and-urban-tslr
$env:PYTHONIOENCODING='utf-8'
python -u run_scrutiny_pipeline.py --doc 8396 --year 2022 --sro "Trichy Joint 1" --sro_id "20445:1" --ec-max-records 200 --ec-max-searches <N> --resume_run "D:\ai_legal_clean\output\run_20261130_Doc_8396_2022_Trichy_Joint_1_countfirst" --no_browser
```

`<N>` should be chosen from that day's remaining request budget. Already
verified nil windows will be skipped. The five `BUDGET_EXHAUSTED`
windows, and any leftover TSLR behaviour, are the work. Consider fixing
open questions 1 and 3 before a long resume if old-village coverage and
budget accounting need to be exact.

Validation evidence (known-positive 98) and 13 Nov raw HTML remain on the
PC only. Do not commit them.

## 10. Offline fixes later on 30 Nov 2026 (no further portal calls)

The user asked for four code fixes before tomorrow's resume, with no more
TNREGINET calls today. All work below is offline. Commit `1fbaf2a30e624ed7ec28a61a651500609e848c9c`. Tests after the changes:
**209 passed** (was 200 + 9 new).

### (a) Planner harvests PR/parent portal data — why

Open question 1 was real: `plan_from_engine_a_run` only accepted a portal
summary when it had a `document_id` field, and then only if that deed was
not already in the PDF list. Engine A's `01_portal_summary.json` uses
`doc_no` / `year`, not `document_id`, so **3086/2007 was dropped**. Even a
correct load would have been skipped whenever a PDF entry existed for the
same id. The parent villages **Piratiyur** and **Piratiyur(East)** never
reached the union.

Change: always merge `01_portal_summary.json` and
`master_lineage_graph.json` `portal_data` (villages, surveys, SRO / SRO
id) into the harvest, including when a PDF already exists (the root may
use a later name such as WARD -AJ while the parent is still indexed under
the old village). An earlier first-seen year and an old SRO are kept.

For a *fresh* 8396 plan the union is now one query, Trichy Joint 1, three
villages (WARD -AJ + Piratiyur + Piratiyur(East) — at the 3-village cap),
surveys 71/2, 94/1, 95/1 (T.S. 19 stays on the TSLR track). Trichy Joint 1
`first_seen_year` is 2007.

### (b) Leftover TSLR shares `--ec-max-searches` — why

Open question 3: the cap applied only to `ECCountFirstRunner`. After 12
searches the leftover ward/block job still opened two sessions. Now a
shared `search_budget` is checked *before* `create_session` /
`init_ec_session` in leftover jobs, each leftover search increments the
same counter, and a leftover job whose previous `window_outcomes` already
show `NIL_VERIFIED` or `CERTIFIED` is skipped with no session (so
tomorrow will not redo today's TSLR nil).

### (c) Misnamed Master EC — why

Open question 7: with no survey EC PDFs, the merger concatenated the
Engine A file `official_encumbrance_certificate.pdf` (the 8396/2022
*deed* copy) and published it as `Master_Property_EC_1975_2026.pdf` and
`03_Full_Raw_Encumbrance_Certificate_1975_2026.pdf`. The ledger's one
transaction was that sale, not an EC harvest.

Change: only authentic survey EC PDFs go into a Master EC. Deed copies
are never merged into it. If a Master EC exists and there are no survey
ECs, it is relabelled `Deed_Document_Copy_NOT_an_EC.pdf` (run root:
`03_Deed_Document_Copy_NOT_an_EC.pdf`) with a short `.txt` explanation.
The ledger merger ignores `Deed_Document_Copy*` / `NOT_an_EC` files.

### (d) Existing 8396 plan: additional queries, WARD -AJ nils kept — why

A new union of all three villages would have a new query signature and
would re-search the WARD -AJ `NIL_VERIFIED` windows (and mix counts).
`queries_for_resume` instead:

- keeps the saved WARD -AJ query (same dates, same surveys) so the four
  nil windows and the overflow split tree are reused;
- adds a **second** count-first query for the missing villages only
  (**Piratiyur** + **Piratiyur(East)**), same surveys, 01-Jan-1975 to
  30-Nov-2026, status `PENDING`.

`apply_uncovered_queries_to_saved_plan` writes that second query into
`ec_query_plan.json` without touching existing windows. The 8396 plan on
`D:\ai_legal_clean` is updated offline as part of this work.

### Tomorrow's search-count estimate (to finish 8396)

No new portal counts were taken. Figures use today's split tree.

**WARD -AJ remaining (1374 records, all on or after 30-Dec-2017):**

- Overflow nodes already counted above 200 (1374, 366) are reused and not
  re-counted.
- Error-page nodes at 128 and 23 are *below* the 200 threshold, so resume
  may spend 2–4 counts re-reading them if they split again.
- Still uncounted siblings: ~105 in 27-May-2018..21-Oct-2018 (1 count +
  1 download if ≤200); ~238 in 22-Oct-2018..04-Jun-2020 (about 5 counts /
  downloads after one split); ~1008 in 05-Jun-2020..30-Nov-2026 (about
  6 certificate leaves, roughly 11–13 counts + downloads).
- **Subtotal if PDFs generate at ≤200: about 20–30 searches.** If the
  portal keeps returning error-page certificates at low counts (already
  seen at 23 and 128), plan on **30–45**.

**New query, Piratiyur + Piratiyur(East), same surveys, 1975–today:**

- Unknown until the first count. If the index looks like WARD -AJ (~1374
  dense modern records, plus possibly 3086/2007 and earlier hits the
  WARD -AJ search missed), treat it as another **20–40** searches.
- If the count is small (parent deed plus a few), it may be **2–8**.

**TSLR:** already `NIL_VERIFIED` for 1975–2026; skipped, 0 new searches.

**Combined planning figure: about 45–75 searches** in the similar-density
case, or ~25–40 if the new villages are sparse. That can exceed one day's
safe budget (~60–80 application hits once sessions, `getVillageDetails`,
and certificate print/PDF are included). Use `--ec-max-searches` to stop
cleanly and resume again. Suggested first resume cap: 25–35 if starting a
fresh 100-request day, then another cap the following day if needed.

Open questions 1, 3 and 7 from section 8 are addressed by this commit.
Questions 2 (missing 3086 PDF), 4 (Engine B still schedules 1975), 5
(error pages below 200), 8 (`validVillage`) and 10 (comparing 13 Nov PDFs)
remain. Question 6 (HTML 10-row extracts) and question 9 (identity parse)
are addressed in section 11 of this log.

## 11. Offline afternoon — raw EC sources, PDF→JSON stitches, identity (no portal)

Times are Asia/Calcutta (UTC+5:30). This pass used only saved run-folder
files (1579 Job 02 certificate and search HTML, 8396 search HTML / 10-row
extracts and deed remarks). **No portal searches. No static JS GETs** (the
shared box cannot reach TNREGINET; the JS already embedded in the saved
search HTML was read instead).

### 11.1 Can we get RAW EC data before the PDF is rendered?

**Short answer: not a complete substitute, from anything saved today.**

Evidence from the 1579 Job 02 search page
(`…/EC_JOB_02_MASTER_SRO_PRIMARY_…_01-Jan-1975_to_12-Nov-2026.pdf.search_resp.html`,
86,688 bytes) and its sibling `*_records.json` (10 rows, 2,714 bytes),
and from the same layout on the 13 Nov / 30 Nov 8396 search HTML:

- `#DocPropertyDesc` is a DisplayTag table of **11 rows (header + 10)** and
  **6 columns**. The sibling `_records.json` keys are
  `doc_raw`, `doc_no`, `year`, `sro_name`, `district`, `village`,
  `survey_no`, `property_type`. That is a **first-page discovery index**,
  not the certificate.
- DisplayTag `pagelinks` is `"1"`. There are no further page links on the
  saved result pages, so the HTML never already carries every entry when
  `countNoRecords` is above 10. The client `d-` / `-p=` pagination never
  fires on these pages.
- Hidden `jsonString` (used by `previewECWisePdf`) is **present but empty**
  at search time. It is not a full-entry JSON/XML payload sitting in the
  result HTML.
- The inline EC script defines `printEC`, `generatePdf`, `previewPdfFun`,
  `applyOnlineEC`, `searchDocYearWise`, `getVillageDetails`.
  `generatePdf()` simply calls `printEC()`. `printEC` submits
  `actionVal=directPrintDwnLoad`, `screenId=700786`, template `8400004`.
  That is the endpoint that **generates the official PDF**. No separate
  JSON or XML results endpoint for the same entries was found in the saved
  scripts.
- `countNoRecords=194` on that 1579 Job 02 HTML. The certified PDF has
  **191 unique serials, 1–191, no gaps** (extractor and ledger agree). The
  three-count difference is a **portal-count vs certificate discrepancy**,
  not three missed table rows. Do not invent entries to close it. After
  each download, extract all PDF entries and compare the unique count to
  `countNoRecords`, and record any gap.
- The PDF is produced by **iText 7.0.4**. It has a **text layer**
  (selectable text). Annotations were empty; no embedded file attachments
  were found. `pdfplumber.extract_tables()` is the path of record for
  Engine B JSON; `extract_text()` is useful as a cross-check where a table
  cell looks empty (some empty boundary cells are genuine
  `-, -, -, -` or `East:, West:, North:, South:` labels with no values on
  the certificate itself, flagged in earlier audits as
  `EMPTY_ON_CERTIFICATE`).

**Recommendation:** HTML-table-first is **not** viable as the primary
source. Keep the **certified PDF as the complete source** of EC JSON, use
the HTML 10×6 extract only as a first-page cross-check, and keep the PDF
as the certified evidence. Improve table stitching and remarks identity
rather than trying to replace the certificate with search HTML.

The 30 Nov 8396 count-first run still has **no certified survey EC PDF**
(budget exhausted / leftover windows uncertified). Its search HTML and
10-row extracts were used only for this source comparison. 8396 remarks
identity was taken from the Engine A deed extract (unit C-1319, ward AJ,
block 2, TS 19), not from an EC certificate.

### 11.2 Page-break-aware row stitching

Rows that the iText table splits across a page boundary are already
joined by `_is_continuation_row` + `_stitch_continuation_cell` (unlabelled
continuation row, column mapped back onto dates / nature / parties /
volume-page or the open schedule). Tests now lock this against the **real**
1579 Job 02 PDF (96 pages, path under the saved run folders / box uploads)
as well as the sampled-row fixture:

- 191 unique document ids, serials `entry_index` 1–191 with no gaps
- 995/1983 — last boundary sides on the next page
- 5434/1983 — dates split across pages
- 4889/1982 — schedule details / extent on one page, property type +
  village on the next
- wrapped `STREET NAME(ABISHEKAPURAM)` kept as one value
- 1579/2021 — full remarks, four sides present, identity harvested as
  plot **26**, ward **AG** (ஏஜி, not AJ / "esa"), block **14**, town
  survey **13** (from `டி எஸ் எல் ஆர் சர்வே எண் 13`)

Many "empty" boundaries in this certificate are genuine empty values on
the PDF (`1873/1978`, `52/1983`, `2775/1983` trailing `-`; `6000/1989`
empty `East:,West:,North:,South:` labels). Those are not missed stitches.

### 11.3 Remarks identity and party repair (kept from the earlier 8396 review)

`engines/identity_utils.py` is now shared by the three
`pdf_deterministic_extractor.py` copies and `ec_master_merger.py`.

- Prefer explicit flat/plot/ward/block/TS/floor from **schedule remarks**
  (remarks only — never neighbouring plots named in the boundary text).
- Strip leaked labels (`Plot No 26` → `26`).
- The merger **no longer defaults** a missing target plot to `"26"`. It
  harvests C-1319 from 8396-style remarks, or leaves the target empty.
- `_split_party_cell` stitches unnumbered wraps (company suffix `LTD`,
  surname comma, `(முக.)` / `(முத.)` role tags). `repair_party_list`
  keeps already-formatted `party_ref` / unicode-normalized names when no
  stitch is needed, and does not treat `(முக.)` as a separate party.
  `(முக.)` = POWER_AGENT, `(முத.)` = AUTHORIZED_SIGNATORY.

Engine C apartment/UDS mode and the containment-HTML tick were **not**
implemented (scrutiny is deferred). Existing containment HTML in
`title_scrutiny_engine.py` was left untouched.

Open question 9 (identity parse) from section 8 is addressed for remarks
flat/plot/ward/block/TS and party wrapping. Questions 2, 4, 5, 6, 8 and
10 remain. Question 6 is now sharper: the HTML 10-row extract is an index
page, not a missed pagination bug on these saved results.

## 12. Offline afternoon — keep doc-less rows; FINAL_OUTPUT pack (no portal)

Times are Asia/Calcutta (UTC+5:30). Approved by the user (t61u / pt61u).
No portal calls.

### 12.1 Why doc-less rows were being lost

`ECMasterMerger.compile_from_pdf_list` used a composite key of
SRO + document number + year + book. A certificate row with no
`document_number` or `registration_year` hit `continue` and vanished.
That conflicts with "never miss a record": a wrap, a truncated table
cell, or a poorly printed serial can leave those fields blank even
though the rest of the entry (dates, nature, parties, schedule) is
on the page.

Change: keep every such row. Give it a unique key
`NODOC|<source-pdf>|<serial-or-row-index>`, flag
`ledger_flags: ["NO_DOC_NUMBER_KEPT_FOR_REVIEW"]`, set
`document_id` to `NO_DOC:<pdf>:<serial>`, include it in the
chronological sort (by execution/registration date when present;
otherwise at the end of the source PDF's date window, or the end of
the ledger), and count `doc_less_entries_kept` and
`duplicates_removed` on the ledger and in the FINAL_OUTPUT
reconciliation.

Two doc-less rows are collapsed only when they come from
**overlapping certificate windows** (date range parsed from the
source PDF name) **and** have identical execution date, registration
date, nature, and parties text. A `dedup_note` records the collapse.
Non-overlapping windows, or any field mismatch, keeps both rows.
Numbered (doc/year) dedupe is unchanged.

### 12.2 FINAL_OUTPUT folder

The run folder and `ec_engine_full_trace/` still hold the working
tree (plans, HTML extracts, sessions, intermediate JSON). What the
user actually needs is now copied into `<run_dir>/FINAL_OUTPUT/` at
the end of Engine B, on `--resume_run`, or offline with
`--final-output-only` (no portal calls):

| File | Role |
|------|------|
| `Master_Property_EC_<from>_to_<to>.pdf` | Concatenated authentic survey EC certificates only. **Not written** when none have been downloaded. Never a deed copy. |
| `Final_EC_Ledger.json` | Deduplicated unified ledger, including flagged doc-less rows. |
| `EC_Coverage_Reconciliation.json` / `.txt` | Per window: dates, SRO, surveys, villages, `countNoRecords`, PDF serial count, JSON entry count, status (`MATCHED` / `MISMATCH` / `NIL_VERIFIED` / `BUDGET_EXHAUSTED` / `PENDING`, plus other raw statuses such as `PORTAL_DAILY_LIMIT`). Totals include duplicates removed and doc-less rows kept. |
| `Target_Deed_<doc>_<year>.pdf` | Root / target registered document. |
| `Parent_Deed_<doc>_<year>.pdf` | Each parent / PR deed Engine A fetched. |
| `README.txt` | Explains every file and states clearly if coverage is INCOMPLETE and what remains. |

The existing 8396/2022 count-first run is used as the first offline
proof: 0 certified survey EC PDFs, so no Master EC file, ledger empty,
coverage INCOMPLETE, pending / budget-exhausted windows listed in the
README.

`--final-output-only` is a short-circuit in `run_scrutiny_pipeline.py`
that writes this folder from an existing `--resume_run` directory and
exits before any SRO resolve or portal session.

## 13. 1579/2021 live run at 16:50 IST — no certified EC PDF (diagnosis only)

The user ran the new desktop app on **1579/2021 Trichy Joint 1**
(max searches 30). Folder
`D:\ai_legal_clean\output\run_20261130_165050_Doc_1579_2021_Trichy_Joint_1`.
The pipeline had already finished at 16:54:08; it was not killed. No
further portal calls were made for the review.

**Short version:** Engine A succeeded (root 1579/2021, parent 2776/1983).
The first EC count was 206 (correct overflow). The left half counted
**83** (≤ 200) and even saved a valid 10-row extract starting at
4761/1975. `directPrintDwnLoad` then returned a transient error page
on every window that needed a certificate. The runner **split those
already-legal windows** down to 18-day count=1 shards, spent all 30
searches and **20 captcha sessions** in three minutes, and stopped in
mid-1976. Zero certified EC PDFs were saved. `FINAL_OUTPUT` is
honestly INCOMPLETE and has no Master EC. 79 files in the run folder,
of which about 6 are user-facing and the rest are traces or duplicate
deed copies (the 1579 deed is stored five times, including as
`official_encumbrance_certificate.pdf`).

Full timeline, counts, quotes, clutter classification, and a ranked
production-grade design (stop splitting on print failure; quiet log;
`_debug/` layout; persistent request budget; print-only resume;
Playwright only as a print fallback):
`docs/logs/2026-11-30_1579_run_165050_diagnosis.md`.

This is the live instance of open question 5 (certificate error pages
at counts already below 200).


## 14. Print request vs the browser, 190-record cap, and production-grade fetch (no live portal)

Approved after the 16:50 IST 1579/2021 diagnosis (section 13), with two
changes from the user: the window cap is **190 records** (one constant,
`EC_OVERFLOW_THRESHOLD` in `engines/engine_b/ec_constants.py`), and a
manual browser download of the same EC “comes smooth and fine every
time,” so the `directPrintDwnLoad` “try after sometime” page was treated
as **our request differing from the browser**, not as a down printer.

No portal calls were made for this work. A first live test still needs
the user’s approval.

### 14.1 What the saved JS and result HTML show

`printEC()` (inline in every saved search page; `generatePdf()` just
calls it) does **not** navigate a full form POST. It:

1. Sets `tmpltMstID=8400004`, `backUrl` back to the year-wise EC search,
   `requestType=ApplicationRH`, `actionVal=directPrintDwnLoad`,
   `screenId=700786` on `#EncumbranceCertificateForm`.
2. Calls `updateContainer(url, $("#EncumbranceCertificateForm").serializeArray(), "pageContent")`
   where the URL is `webHP?requestType=ApplicationRH&actionVal=directPrintDwnLoad&screenId=700786&_csrf=…`.
   Fields go in the **POST body** (unlike a search, whose official JS puts
   fields on the **query string** and sends an empty body).

The search response is an **AJAX fragment**, not a full page. It does not
contain `#EncumbranceCertificateForm` (that form stays on the parent
page). It does inject hidden fields, especially a new **`appTransId`**
(e.g. `671749366` on the 83-count 1579 window, `651894481` on the
count-98 validation page, a different id on every search). Visible date
and survey inputs in the fragment are **empty** and must not overwrite
the filled parent-form values.

The Print control a human clicks is
`#divGeneratePdf a[onclick*="generatePdf"]`
(“Click here to generate Encumbrance Certificate”).

`updateContainer` itself is in an unsaved shared JS file, so its exact
XHR headers were inferred from the official search XHR (which we already
matched): `X-Requested-With: XMLHttpRequest`,
`Content-Type: application/x-www-form-urlencoded; charset=UTF-8`,
`Referer` = the EC search page, `Origin` = `https://tnreginet.gov.in`.
A sanitized HAR of one manual search+print will confirm this.

### 14.2 Differences found (our print vs the browser) and what we changed

| # | Browser (printEC / saved HTML) | What we used to send | Fix |
|---|-------------------------------|----------------------|-----|
| 1 | `appTransId` is the **new id on the result page** (never `0`) | The original search payload, usually `appTransId=0` | Overlay result-state hidden fields (`appTransId`, `countNoRecords`, `loggedInGuest`, `validVillage`, …) onto the search payload before print. This is the most likely reason a browser print always worked and ours returned the error page. |
| 2 | Empty date/survey fields in the fragment are **not** used; the parent form still holds the search values | We did not harvest the result, so this particular wipe did not happen — but a naive “serialize the fragment” would have wiped them | Allowlist: only overlay non-empty result-state hidden fields; never copy empty `txt_*` / `cmb_*` from the fragment. |
| 3 | AJAX headers + `Referer` = EC search page | Print POST used the session default and **no Referer** | `print_ajax_headers()` now sets the same AJAX/Referer/Origin headers as a search. |
| 4 | Template **8400004 only** (`8400003` is `previewPdfFun`, a different GET preview) | We retried the same window with template 8400003 when no `dwnLoadPdf` link appeared | Stopped the 8400003 fallback. |
| 5 | Same session, immediately after the search, no new captcha | Print was in-session, but **any** print attempt (including a failure) forced a fresh captcha for the next search | Rotate the captcha only after a **successful** print or a real session rejection. Failed prints keep the session so we can retry. |
| 6 | User waits, then clicks Print once | On a print error we **date-split** a window already ≤ the cap, burning the budget (the 16:50 run) | No date-split on print failure when count ≤ 190. Retry the same window with backoff 30s / 2m / 5m / 10m (5 attempts), then `PRINT_FAILED`. Resume retries that same window. |
| 7 | One click, one download | Rejected print bytes were discarded | Saved under `_debug/rejected_prints/`. |
| 8 | The human can see it is the right certificate | We accepted any authentic-looking PDF | After every save, `identify_ec_pdf` checks SRO, village(s), survey numbers and (when the header has a Search Period) the date range, and compares serials to `countNoRecords`. A mismatch is rejected and logged. Some genuine certificates have a blank Search Period (`- - -`); that is not treated as a date mismatch. |

Still unknown without a HAR (see §14.5): whether `updateContainer` adds
any extra header we did not infer, and whether the CSRF token in the
query string must be exactly `getAjaxSecurityToken()` vs the form’s
`_csrf` (they have been the same on every saved page we have).

### 14.3 Production-grade behaviour now in the code

- **Cap = 190** (`EC_OVERFLOW_THRESHOLD`; env `AI_LEGAL_EC_MAX_RECORDS`).
  Download when count ≤ 190; split when count > 190.
- **Fetch mode** `--fetch-mode direct|browser|auto` (desktop app control
  too). `auto` = HTTP print first, Playwright fallback after print
  failures. The browser path selects zone / district / SRO / village
  **from the portal’s loaded option lists by value/code, never by
  free-typing**; waits for AJAX/page load before the next click; types
  survey numbers only into `#txt_SurveyNo` and clicks `#btn_AddSurvey`
  (that control is not a dropdown); clicks the portal’s own generate
  link; captcha stays as today (headed window if a human must type it).
  **No live Playwright run was started.**
- **Quiet `user.log`** (one line per window + end summary) at the run
  root; **`_debug/debug.log`** for the full trace; the GUI buffer is
  saved to `_debug/gui.log`.
- **Layout:** `FINAL_OUTPUT/` on top; traces, downloads, rejected prints
  under `_debug/`. Deeds are saved as `Deed_<doc>_<year>.pdf`, never as
  `official_encumbrance_certificate.pdf`. Resume still reads the legacy
  `ec_engine_full_trace/` folder.
- **Request ledger** `output/ec_request_ledger.json`, Asia/Calcutta days,
  counts session / getVillageDetails / search / print / download
  separately, stops before 100.
- **HAR sanitizer** `engines/engine_b/ec_har_sanitize.py` strips
  cookies, CSRF, captcha and auth before anything is stored or
  committed. Drop a manual capture in `D:\ai_legal_clean\_capture\`
  (gitignored). See `_capture/README.md`.

Tests: full suite **254 passed** (print payload, identity, ledger, HAR
sanitizer, selectors, count-first no-split, 190 cap, app CLI).

## 15. 1579/2021 17:36 IST live test — print payload correct; session poisoned after overflow

Fresh run (no resume of the 16:50 folder), commit `879e6b8`, `--ec-max-searches 10 --fetch-mode direct`:

`D:\ai_legal_clean\output\run_20261130_173653_Doc_1579_2021_Trichy_Joint_1`

Engine A succeeded (deed PDFs `Deed_1579_2021.pdf` and `Deed_2776_1983.pdf` downloaded). Engine B:

| Window | HTML count | appTransId | Print result |
|---|---|---|---|
| 01-Jan-1975 .. 30-Nov-2026 | 206 | 671844354 | OVERFLOW (no print, as designed) |
| 01-Jan-1975 .. 15-Dec-2000 | 83 | 671845593 | five print attempts, all failed |
| 16-Dec-2000 .. 30-Nov-2026 | 123 | 671859834 | first print failed; run stopped early |

83 + 123 = 206. `print_meta` on the 83-record window recorded `app_trans_id=671845593` and `count_no_records=83` (the child search, not the overflow). The portal still returned a PDF whose text was:

`Please try after sometime EC No Of Records:: 206`

The later 123-record print in the same session said the same 206-record error. Subsequent retries of the 83-record window returned a shorter generic error PDF (`HTML_CONTENT`). One attempt was a `RemoteDisconnected`.

This run's request ledger (started fresh; earlier 30 Nov runs were not back-filled): session 1, getVillageDetails 3, search 3, print 6, download 5, total 18. No certified EC PDF. No `FINAL_OUTPUT` (the pipeline was stopped after the first window's `PRINT_FAILED` so later searches would not burn the daily budget). HTML first-page extract for the 83-record window had **10** JSON rows (first result page only).

**Fix (code, no further live call):** rotate the portal session after an overflow (and after a failed print) before the next window's search+print. Print retries of the same window still use the current session.

## 16. Two-phase count, then per-window fresh-session download (no live portal)

User t70u confirmed the design after the 17:36 IST live test (section 15): first
take counts and bifurcate, then run an **individual fresh session for each
period**. This supersedes the db6ee26 “rotate the session after overflow, then
search+print the child in the new session” policy.

**Phase 1 COUNT** (`user.log`: `Phase 1: counting...`): count-only searches (no
print). One session may be reused across overflow splits. Split until every
leaf is ≤ 190 (or `OVERFLOW_AT_MIN_SPAN`). Every count is saved in
`ec_query_plan.json` and reused on resume.

**Phase 2 DOWNLOAD** (`user.log`: `Phase 2: downloading window i/N`): for each
counted leaf with 0 < count ≤ 190, open a brand-new portal session (new
cookies, new captcha), do exactly **one** search for that window, and print
immediately. A second search is never run in a download session. A same-window
retry is a new fresh session (one search + one print). The PDF is identified
against the **Phase-1** count.

Expected portal hits for 1579/2021 (206 → 83 + 123), one successful pass:

| Step | Hits |
|---|---|
| Phase 1 counts | 3 searches (full 206 + left 83 + right 123) in 1 session |
| Phase 2 downloads | 2 searches + 2 prints, each in its own fresh session |
| **Total** | **3 count searches + 2 download searches + 2 prints** (plus 1 count session, 2 download sessions, and typically 1 `getVillageDetails` during Phase 1) |

No live portal call was made for this change.



## 17. AL-6 review tightenings (offline, 30 Nov 2026 evening, IST)

No portal calls were made for this section. Work is on branch
`fix/pr-lineage-citation-traversal-and-urban-tslr`, continuing from the two-phase
fetch (`c0b7784`) and the design note at `f6a7829`.

### Q8 — property rows vs `countNoRecords` (do not adopt the invariant)

Every available certified survey EC PDF was measured with
`PDFDeterministicExtractor._extract_survey_ec_entries` and
`extract_from_pdf` (both agreed). Companion `countNoRecords` came from the
saved `*.pdf.search_resp.html`.

| Certificate | Bytes | Unique serials | Property rows (schedules) | Portal `countNoRecords` | rows == portal? |
|---|---:|---:|---:|---:|---|
| 1579 Job 02, 12 Nov 2026 (214255 / 221335), 01-Jan-1975 to 12-Nov-2026 | 577125 | 191 (serials 1–191, no gaps) | 194 | 194 | yes |
| 1579 Job 02, 12 Nov 2026 (222543), same window | 570100 | 191 | 194 | 194 | yes |
| 1579 Job 02, 13 Nov 2026, 01-Jan-1975 to 13-Nov-2026 | 577124 | 191 | 194 | 194 | yes |
| 1579 Job 05 PARENT_SF_173_2, 13 Nov 2026, 01-Jan-1975 to 31-Dec-2021 | 249759 | 42 (serials 1–42, no gaps) | 44 | **23** | **no** |

Job 02 has three double-schedule deeds (serials 150 = 93/2018, 182 = 369/2025,
187 = 6932/2025). Distinct `(serial, schedule index)` = 194, which equals the
portal count on every Job 02 copy. Distinct `(serial, survey, village)` = 192,
so the Job 02 match is schedule/property rows, not survey+village.

Job 05 is a real 1–42 certificate sitting next to a search HTML whose
`countNoRecords` is 23. Unique serials (42) and property rows (44) both
disagree with the portal field. The 13 Nov 8396/2022 “98-record cert” has
**no certified survey EC PDF** in
`output/run_20261113_113542_Doc_8396_2022_Trichy_Joint_1` (or the later
count-first folder): only `*.search_resp.html` and first-page
`*_records.json` (~10 rows). That window could not be measured.

**Decision:** the property-row rule does **not** hold on every available
certificate, so it is **not** adopted as the reconciliation invariant.
Identity and CERTIFIED keep comparing **unique serials** to the portal
count, with **no tolerance**. A mismatch stays a mismatch; test code was
not retuned to make Job 02 “agree” (existing
`tests/test_ec_pdf_identity.py` already asserts `portal_count=194` is a
COUNT mismatch and `unique == 191`). Property-row counts are reported as a
diagnostic only.

### Known-deed recall

A known deed whose registration date falls in a `NIL_VERIFIED` window is
`CONTRADICTED_NIL` (search specification suspected wrong). A miss in a
certified window is `KNOWN_DEED_MISSING`. Either finding **blocks any
CLEAR / COMPLETE verdict** and writes planner feedback to widen villages,
surveys and SROs (not just a warning). Shown in
`EC_Coverage_Reconciliation` and `FINAL_OUTPUT/README.txt`.

### Fetch behaviour (AL-6)

- 190 remains a **portal-count** (`countNoRecords`) cap, not a property-row cap.
- Optimistic first contact: a fresh session searches the full period and, if
  the count is ≤190, prints immediately in that same session. Only overflow
  continues into the Phase 1 counting tree (the overflow search is the root
  count; it is not recounted) and Phase 2 fresh-session downloads.
- Date split is proportional: `k = ceil(C/160)` contiguous pieces. Children
  must still sum to the parent (coverage warning if not).
- Minimum span stays **31 days**, then escalates: below 31 days down to 1
  day, then a survey-row split, then `OVERFLOW_AT_MIN_SPAN` as a visible hole.
- Print attempts cap at 3. Circuit breaker trips after 2 consecutive
  **search/print** failures (captcha OCR retries do not count), and the
  reason + earliest retry time are persisted in `ec_request_ledger.json` so
  resume/restart honours the pause. A cheap health GET and 2–5 s jitter
  (disabled in tests via `AI_LEGAL_EC_JITTER_S=0`) run before a new session.
  The budget counts application POSTs and captcha fetches, not static/404.
  When the “Maximum Limit of 100 request” page first appears, the ledger
  hit total is logged.
- `as_on_date` is pinned in IST at run start and saved in
  `ec_query_plan.json`. On resume, certified windows ending before the old
  as-on stay immutable; the tail is re-counted under the new as-on and marked
  `TAIL_GREW` when extra records appear after the old as-on.
- Survey hierarchy: `173/2H` now also searches `173/2` and `173`. Levels
  added only by expansion are tagged `scope=BROADER_PARENT_SURVEY` with
  `provenance=hierarchy_expansion`; cited/harvested pairs stay
  `from_deed`. Previously the planner only unioned surveys harvested from
  deeds (primary, cited parents, layout, bare) and did **not** derive
  ancestors automatically. Shown in the reconciliation report.

### Deferred (noted, not implemented as product changes)

- Content-fingerprint dedupe (H): key match + fingerprint differ → flag, no
  merge; fingerprint match + SRO differ → `CROSS_SRO_DUPLICATE_SUSPECTED`.
- Village → SRO history table, and `getVillageDetails` SRO-history probes.
- JSON schema enrichment (Q10), a PyMuPDF second extractor, caching certified
  windows across flats, and queue UX.

These wait until session behaviour is known from exp1 / exp2.

### Experiments (prepared, not run)

- `scripts/exp1_ec_session_semantics.py` — one session: search small window A,
  then small window B, then print; record which certificate prints.
- `scripts/exp2_ec_session_reload.py` — validated session, GET the search page
  again, search+print, does it need a new captcha?

Each script states expected outcomes up front, has a hit budget, stops at the
first anomaly, uses 1579 windows with known saved counts, and writes sanitised
results plus ledger hits per step. They are dry-run unless `--go` and
`AI_LEGAL_EC_LIVE_EXPERIMENT=1` are both set. **Run order when approved:
exp1 → exp2 → only then a 1579 end-to-end.** Combined budget about 15 hits.

### Expected hits for 1579/2021 (206 → two leaves, e.g. 83+123)

Unchanged from AL-5 if the optimistic first contact overflows and is reused
as the Phase 1 root count: **3 count searches + 2 download searches + 2
prints**, plus 1 count session and 2 download sessions (typically one
`getVillageDetails` per search). A later ≤190 property would be 1 search + 1
print in a single session.

## 18. Job 05 forensic, PDF_EXCEEDS_COUNT, and the orchestrated live plan (offline, 30 Nov 2026 evening, IST)

No portal calls were made for this section. The Job 05 certificate, its companion
`search_resp.html`, the first-page `_records.json`, and
`01_ec_search_matrix_plan.json` were read from the 13 Nov 2026 1579 run
`output/run_20261113_111859_Doc_1579_2021_Trichy_Joint_1` (certificate date
13-Nov-2026, Asia/Calcutta). The 42-vs-23 mismatch goes the other way from
Job 02 (portal 194, PDF 191 unique / 194 rows): here the PDF holds nearly
double the portal count. That matters because the 190 safety margin and the
160-piece split both assumed the portal count was an upper bound on the
certificate. If a count can understate, a window counted at 150 could print
250 entries, hit the ~200 print limit, and a truncated short certificate
could still pass an identity check.

### Job 05 request (the plan)

`JOB_05_PARENT_SF_173_2`, track `PARENT_SURVEY`, search mode `SURVEY_WISE`:

| Field | Value |
|---|---|
| SRO | Trichy Joint 1 |
| Village | Ward -AG (K.Abishekapuram) only |
| Survey | 173/2 (`survey_no` 173, `subdivision_no` 2) |
| Dates | 01-Jan-1975 to 31-Dec-2021 |
| Rationale | Parent land verification on Survey 173/2 before subdivision |

The plan's window outcome was recorded as `CERTIFIED` / portal 23. That
outcome is wrong given the PDF (see below) and should not be trusted.

### Certificate header (same request, not a previous job)

22-page PDF, 249759 bytes. Header:

- S.R.O: Trichy Joint 1
- Date of issue: 13-Nov-2026
- Village: Ward -AG (K.Abishekapuram)
- Survey Details: 173/2
- Data Availability Period: From 01-Jan-1975 To 31-Dec-2021
- Search Period: `- - -` (blank)

This matches the Job 05 request, not Job 02 (Job 02 used more villages, included
173/2H, and ran through 13-Nov-2026).

### Companion search HTML (the count of 23)

`EC_JOB_05_...pdf.search_resp.html`: `countNoRecords=23`,
`appTransId=651813602`. The first-page `_records.json` (10 rows) is, in
order: 440/2019, 2726/2019, 6901/2019, 6902/2019, 1979/2020, 1980/2020,
1990/2020, 2251/2020, 2918/2020, 3252/2020 — all village Ward -AG, surveys
173/2 (last row `173/2,7`). Those ten documents are exactly the first ten
unique serials in the PDF. (A naive regex over the raw HTML can pick
`1/1979` out of book/doc/year strings such as `புத்தகம் 1/1979/2020`;
the records JSON is the authoritative first page.)

So the printed certificate is the same search that produced the count of 23,
not a previous-job print and not first-search pinning of a different session.

### All 44 property rows (42 unique serials)

Registration date is the date used for the window test. Requested window:
01-Jan-1975 .. 31-Dec-2021. Every row's village is Ward -AG (K.Abishekapuram).
Serials 33 (369/2025) and 38 (6932/2025) have two schedules.

| Ser | Sch | Document | Registration date | In requested window? | Survey (schedule) |
|---:|---:|---|---|---|---|
| 1 | 1 | 440/2019 | 25-Jan-2019 | yes | 173/2 |
| 2 | 1 | 2726/2019 | 07-May-2019 | yes | 173/2 |
| 3 | 1 | 6901/2019 | 18-Nov-2019 | yes | 173/2 |
| 4 | 1 | 6902/2019 | 18-Nov-2019 | yes | 173/2 |
| 5 | 1 | 1979/2020 | 04-Jun-2020 | yes | 173/2 |
| 6 | 1 | 1980/2020 | 04-Jun-2020 | yes | 173/2 |
| 7 | 1 | 1990/2020 | 04-Jun-2020 | yes | 173/2 |
| 8 | 1 | 2251/2020 | 19-Jun-2020 | yes | 173/2 |
| 9 | 1 | 2918/2020 | 24-Jul-2020 | yes | 173/2 |
| 10 | 1 | 3252/2020 | 17-Aug-2020 | yes | 173/2, 7 |
| 11 | 1 | 3255/2020 | 17-Aug-2020 | yes | 173/2, 7 |
| 12 | 1 | 3264/2020 | 17-Aug-2020 | yes | 173/2, 7 |
| 13 | 1 | 3616/2020 | 31-Aug-2020 | yes | 173/2, 7 |
| 14 | 1 | 3617/2020 | 31-Aug-2020 | yes | 173/2, 7 |
| 15 | 1 | 3635/2020 | 31-Aug-2020 | yes | 173/2, 7 |
| 16 | 1 | 9525/2020 | 07-Dec-2020 | yes | 173/2 |
| 17 | 1 | 6314/2020 | 11-Dec-2020 | yes | 173/2 |
| 18 | 1 | 6315/2020 | 11-Dec-2020 | yes | 173/2 |
| 19 | 1 | 6342/2020 | 11-Dec-2020 | yes | 173/2 |
| 20 | 1 | 1579/2021 | 11-Mar-2021 | yes | 173/2H |
| 21 | 1 | 1583/2021 | 11-Mar-2021 | yes | 173/2H |
| 22 | 1 | 3897/2021 | 22-Jul-2021 | yes | 173/2V |
| 23 | 1 | 15491/2021 | 20-Dec-2021 | yes | 173/2 |
| 24 | 1 | 1333/2022 | 28-Feb-2022 | **no** | 173/2 |
| 25 | 1 | 3802/2022 | 01-Jun-2022 | **no** | 173/2 |
| 26 | 1 | 4415/2022 | 24-Jun-2022 | **no** | 173/2, 175/3 |
| 27 | 1 | 4416/2022 | 24-Jun-2022 | **no** | 173/2, 175/3 |
| 28 | 1 | 2238/2023 | 28-Mar-2023 | **no** | 173/2, 78 |
| 29 | 1 | 5055/2023 | 25-Jul-2023 | **no** | 173/2, 20 |
| 30 | 1 | 5349/2023 | 07-Aug-2023 | **no** | 17, 173/2 |
| 31 | 1 | 83/2024 | 04-Jan-2024 | **no** | 13, 173/2H |
| 32 | 1 | 583/2024 | 30-Jan-2024 | **no** | 173/2, 7 |
| 33 | 1 | 369/2025 | 24-Jan-2025 | **no** | 173/2 |
| 33 | 2 | 369/2025 | 24-Jan-2025 | **no** | 173/2, 4 |
| 34 | 1 | 2411/2025 | 21-Apr-2025 | **no** | 173/2, 58 |
| 35 | 1 | 2529/2025 | 24-Apr-2025 | **no** | 173/2 |
| 36 | 1 | 5725/2025 | 30-Aug-2025 | **no** | 173/2, 58 |
| 37 | 1 | 6245/2025 | 18-Sep-2025 | **no** | 173/2, 38 |
| 38 | 1 | 6932/2025 | 16-Oct-2025 | **no** | 10, 173/2 |
| 38 | 2 | 6932/2025 | 16-Oct-2025 | **no** | 10, 173/2 |
| 39 | 1 | 7089/2025 | 24-Oct-2025 | **no** | 173/2, 7 |
| 40 | 1 | 7092/2025 | 24-Oct-2025 | **no** | 173/2, 7 |
| 41 | 1 | 8218/2025 | 05-Dec-2025 | **no** | 173/2, 7 |
| 42 | 1 | 3627/2026 | 11-Jun-2026 | **no** | 173/2, 177/2, 9 |

In-window (serials 1–23): 23 unique documents, 23 property rows — equal to
`countNoRecords=23`. Last in-window deed is 15491/2021 on 20-Dec-2021.
Out of window (serials 24–42): 19 unique documents, 21 property rows, from
1333/2022 (28-Feb-2022) through 3627/2026 (11-Jun-2026). The certificate
date is 13-Nov-2026, so the print ran on to present / as-on, not to the
requested 31-Dec-2021. The blank Search Period on the header is consistent
with that: the availability line shows the request, but the body was not
clipped to it.

In-window surveys: exact 173/2 (serials 1–9, 16–19, 23); compound `173/2, 7`
(10–15); **child subdivision 173/2H** (20–21 = 1579/2021, the target deed,
and 1583/2021); **child subdivision 173/2V** (22 = 3897/2021). No other
village appears in any of the 44 rows. Compound schedules that also name
175/3, 78, 20, 17, 13, 4, 58, 38, 10, 177/2, 9 still include 173/2 or 173/2H
and are the same village — ordinary multi-survey schedules, not a wider
search.

### Conclusion

The 42-vs-23 gap is a **date-range overshoot on print**, not a wider survey
or village scope in the request, and not a different-session / previous-search
print. The search that produced `countNoRecords=23` honoured 31-Dec-2021
(23 in-window serials). The print did not: it continued through 11-Jun-2026.
The count is therefore **not a safe upper bound** on the certificate.

Implication for the survey hierarchy expansion (173/2H → 173/2 and 173)
just built: a parent search on 173/2 already returns some child-subdivision
deeds (173/2H, including the target 1579/2021, and 173/2V). Expanding those
levels remains useful for older parent-only citations that a child-subdiv
search would miss, but the same child-subdiv records will likely be
**duplicated** and will inflate counts when both the child and the parent
are searched. That overlap is real, but it is **not** what caused 42 vs 23.
The 42-vs-23 finding is about print end-date behaviour and is why
`PDF_EXCEEDS_COUNT` is required.

### `PDF_EXCEEDS_COUNT` rule

If any PDF size metric (unique serials, property rows, rows, entries) is
greater than the Phase-1 / portal count, the window is marked
`PDF_EXCEEDS_COUNT` and is **not** certified. It is treated as possible
truncation or wrong-scope print (the Job 05 case: the print ran past the
requested end). If any metric is ≥ the 190 overflow threshold, the window
is demoted and re-split, and the children are re-counted, using the
*reported PDF size* for `k = ceil(C/160)`. At the 1-day / one-survey floor
the status stays `PDF_EXCEEDS_COUNT` (no further split). This check runs
before `TAIL_GREW`. Hash collision across windows is still first. The
status is reusable as a counted parent (`COUNTED_REUSE_STATUSES`) but is
not in `OK_STATUSES` and is not retried with a plain re-print
(`DOWNLOAD_RETRY`).

### Orchestrated live experiment (prepared, not run)

`scripts/ec_live_experiment.py` is dry-run by default. Live execution
requires both `--go` and `AI_LEGAL_EC_LIVE_EXPERIMENT=1`. It supersedes
running `scripts/exp1_ec_session_semantics.py` and
`scripts/exp2_ec_session_reload.py` as separate live sessions (those
scripts remain as the standalone form of each test).

Steps, with expected outcomes written to `expected_outcomes.json` *before*
any live step; each has its own hit budget; stop at the first anomaly; no
retries of a failed step; sanitised response + ledger snapshot after every
step; PC kept awake with `SetThreadExecutionState` on Windows:

| Step | Budget | What |
|---:|---:|---|
| 0 control | 10 | Fresh session, one search of window A (known count 83, 01-Jan-1975 .. 15-Dec-2000) and print immediately (optimistic path). If this fails, stop. A PDF with more entries than the known count is `PDF_EXCEEDS_COUNT` (anomaly). |
| 1 session | 12 | Fresh session: count-only search A, count-only search B (16-Dec-2000 .. 30-Nov-2026, implied count 123), then **one print-only POST using B's form state** (no third search). Findings: `H1_FIRST_SEARCH_PINNING` (print is A) or `LAST_SEARCH_PRINTED` (print is B). A mix/error is an anomaly. |
| 2 reload | 10 | Validated session, GET the search page, search+print A. Either print succeeds without a new captcha, or the portal clearly demands a new captcha (`RELOAD_REQUIRES_NEW_CAPTCHA`, a finding, not automatically an anomaly). |
| 3 full 1579 | 25 | Only if 1 and 2 both PASS with an unambiguous finding: a new `--fetch-mode direct` 1579/2021 Trichy Joint 1 run (do not resume the 16:50 or 17:36 folders). Also checks known-deed recall for 1579/2021 and 2776/1983. |

Total hit budget: **57**. Window B's 123 is an implied remainder (206−83),
not an independently saved leaf; override on the CLI if a later plan has a
saved count.

Exact command, from `D:\ai_legal_clean`, PowerShell, only after explicit
approval (do not start as part of this work):

```
$env:AI_LEGAL_EC_LIVE_EXPERIMENT = "1"
python scripts/ec_live_experiment.py --go --out output/ec_live_experiment_1579
```

## 19. Job 05 print payload, date sort, and the refined certify rule (offline, 30 Nov 2026 evening, IST)

No portal calls were made for this section. The 13 Nov 2026 Job 05 certificate
and its companion search HTML were already measured in §18. This section
answers what the print *payload* sent, whether certificates are date-sorted,
and how that changes the certify / split rule and tomorrow's step 0.

### Search Period on the Job 05 (and Job 02) header

Confirmed: the Job 05 header Search Period is blank, written as `- - -`
(`Search Period /ேதடுதல் காலம்: - - -`). That is not a wider period, and it
is not unique to Job 05. The 12 Nov Job 02 master certificate (full period
01-Jan-1975 to 12-Nov-2026, 191 unique serials) has the same blank Search
Period. A blank Search Period is how these genuine certificates are issued;
identity already treats that as *not* a date mismatch.

What *is* filled is Data Availability Period. Job 05 shows
`From 01-Jan-1975 To 31-Dec-2021` — the **requested** end, not the
certificate date (13-Nov-2026) and not the last body entry (11-Jun-2026).
Job 02 shows `From 01-Jan-1975 To 12-Nov-2026`, matching its requested end.
So the portal received the requested window at least well enough to print
it on the availability line, but Job 05's **body** was not clipped to that
end.

### What the 13 Nov print payload sent vs the search

The Job 05 run was `run_20261113_111859_...` (certificate date 13-Nov-2026,
Asia/Calcutta). The last commit on the branch before that run is `491ea45`
(12 Nov 2026, 22:59 IST). `scripts/ec_print_payload.py` and fragment overlay
did not exist yet (they landed on 30 Nov in `879e6b8`). There was no
`print_meta` on that path, and no saved print-body dump was found in the
12 Nov run copies on this box. The code path of that era is the evidence:

1. Search built the form and set `txt_PeriodStartDt` / `txt_PeriodEndDt` to
   the window (`01-Jan-1975` / `31-Dec-2021` for Job 05).
2. Print did `print_payload = list(payload)` and only overwrote
   `actionVal=directPrintDwnLoad`, `screenId=700786`, `tmpltMstID=8400004`,
   `backUrl`, and `_csrf`. It did **not** harvest the result fragment at all.
3. Therefore the print POST of that era sent the **same from/to dates as
   the search**. Empty fragment inputs could not have dropped the to-date,
   because they were never copied onto the print payload.

The result fragment of that era does contain empty date inputs — confirmed
on the 12 Nov `*.search_resp.html` files (same client, same form), where
`txt_PeriodStartDt` and `txt_PeriodEndDt` are `""` while
`countNoRecords` and `appTransId` are filled. Those empties live in the
AJAX fragment; the filled dates stay on the parent form (and, in our 13 Nov
client, in the in-memory search payload that print reused).

The Job 05 header's Data Availability Period ending 31-Dec-2021 is
independent confirmation that the requested end date was communicated to
the portal. The body still continued to 11-Jun-2026.

**Conclusion:** this is not a dropped/empty to-date in the 13 Nov payload.
The print was given the searched window and still returned the 23
in-window entries plus 19 later ones. The portal print **ignores the
window for the certificate body** (it may still echo the requested period
as Data Availability). Job 05 was not a previous-search print (see §18).

### What current code (`3eba56e` / this follow-up) sends

Search still sets `txt_PeriodStartDt` and `txt_PeriodEndDt`.
`build_print_payload` copies the search payload, overlays only result-state
fields (`appTransId`, `countNoRecords`, …), and lists
`txt_PeriodStartDt` / `txt_PeriodEndDt` in `DO_NOT_OVERLAY_FROM_FRAGMENT`
so empty fragment inputs cannot wipe them. `print_meta` now records the
two date fields actually sent, so tomorrow's control print can be inspected
offline. Current code would send the same window dates Job 05 sent.

If tomorrow's control print of 1975–2000 (count 83 of 206) still comes back
with later extras, that confirms the portal ignores the window under the
*current* payload too, and the full 1579 run must be skipped.

### Certificates are date-sorted

Job 02 (12 Nov, 191 unique serials, 01-Jan-1975 to 12-Nov-2026):
registration dates are strictly non-decreasing in serial order, 0
inversions, serial 1 = 4761/1975 on 22-Aug-1975, serial 191 = 3627/2026 on
11-Jun-2026.

Job 05 (13 Nov, 42 unique / 44 rows): also strictly non-decreasing, serial
1 = 440/2019 on 25-Jan-2019, serial 23 = 15491/2021 on 20-Dec-2021 (last
in-window), serial 24 = 1333/2022 on 28-Feb-2022 (first extra), serial 42 =
3627/2026 on 11-Jun-2026. 0 inversions in the §18 table.

So a ~200-entry print limit would truncate the **tail**. For a short window
whose in-window set sits at the front (Job 05: 23 of 23 match the portal
count; extras are the later tail), a truncated certificate can still hold
a complete in-window set. The 194 vs 191 Job 02 gap (property rows vs
unique serials) stays a separate open question; Job 05's first 23 entries
matching count 23 suggests the portal count is right for in-window unique
serials.

### Refined rule

- Certify when **in-window unique serials == Phase-1 / portal count**.
- Extra entries dated outside the requested window are flagged
  `OUT_OF_WINDOW_EXTRA`, kept for dedupe, and **not** counted against the
  window. The window may still be `CERTIFIED`.
- `PDF_EXCEEDS_COUNT` only when **in-window** unique serials exceed the
  count (possible understatement / truncation of the in-window set). Not
  certified.
- Split-and-refetch only when **in-window unique ≥ 190**. A long
  out-of-window tail must not trigger a split (if print ignores the
  window, every child would print the same tail and burn the quota).
- Exceed-splits are capped at `MAX_EXCEED_SPLITS = 2` per query. At the
  1-day / one-survey floor the status stays `PDF_EXCEEDS_COUNT`.

### Dedupe / provenance

When the same deed appears on a subject-survey certificate and a
parent-survey certificate, `_merge_source_tags` keeps **both**
`provenance_tags`. `from_deed` wins for
`recorded_directly_on_subject_survey`. The scrutiny report may say
"Recorded directly on the subject survey." only when that flag is set; a
broader-search-only entry is worded as found on a parent-survey search, not
as direct.

### Tomorrow's live script (still not run)

`scripts/ec_live_experiment.py` step 0 uses the 1579 window
01-Jan-1975 .. 15-Dec-2000 (known count 83 of 206). A health probe runs
first. "Try after sometime" on the probe or in step 0 is
`INCONCLUSIVE_PORTAL_BUSY`: stop, report, do not draw session conclusions.

After the control print, the script records the header Search Period and
the min/max registration dates, then decides:

- only 83 in-window and no extras → `WINDOW_RESPECTED` (continue; step 3
  may run if 1 and 2 behave)
- extras (later tail) → `PRINT_IGNORES_WINDOW` (run steps 1–2, **skip
  step 3**; splitting would not shrink the certificate)

Same command as §18; total hit budget still 57 (10+12+10+25). Step 3 is
skipped when the print ignores the window, so the 25-hit full run is not
spent in that case.

## 20. 1579/2021 live production run — 1 Dec 2026, 12:07–12:11 IST

Approved by the user (t83u / pt83u) to run the normal production
pipeline (Engine A deed + Engine B two-phase EC fetch, same command
shape as the desktop app) for **1579/2021 Trichy Joint 1**, leave the
deed-session question for later, and write a reviewable
`FINAL_OUTPUT` folder. Code was `2e35375` on
`fix/pr-lineage-citation-traversal-and-urban-tslr` in
`D:\ai_legal_clean` on DESKTOP-CDU07D5. Already at that commit;
`git pull --ff-only` was a no-op. The user was remote, so
`AI_LEGAL_CAPTCHA_MODE=ocr` (RapidOCR already installed; no Tk
prompt). Cap `--ec-max-searches 30`, `--fetch-mode auto`,
`--no_browser`. No retries beyond the built-in print backoffs
(30 s then 120 s, three Phase-2 sessions). The circuit breaker did
not open. No live credentials, cookies, CSRF, or captcha values are
recorded here.

Command (working directory `D:\ai_legal_clean`):

```
set AI_LEGAL_CAPTCHA_MODE=ocr
python -u run_scrutiny_pipeline.py --doc 1579 --year 2021 --sro "Trichy Joint 1" --sro_id "20445:1" --plot 26 --ec-max-searches 30 --no_browser --fetch-mode auto
```

Run folder (Asia/Calcutta):

`D:\ai_legal_clean\output\run_20261201_120758_Doc_1579_2021_Trichy_Joint_1`

### 20.1 Result in one paragraph

The pipeline finished at **12:11:55 IST** with process exit 0, but
**no certified EC PDF was downloaded**, so **no Master EC PDF was
written**. `FINAL_OUTPUT` is honestly `INCOMPLETE`. Phase 1 counted
**134** records for one window, 01-Jan-1975 .. 01-Dec-2026 (as-on
01-Dec-2026), under the 190-record cap, so there was no date split.
Every certificate print — first-contact plus three Phase-2 fresh
sessions — returned the portal **Error Page** HTML (~8440–8442
bytes, visible text: “Sorry! An error has occurred / We are unable
to process your request due to some error / Please retry after some
time”), classified `NOT_A_PDF`. The built-in retries stopped there.
`--fetch-mode auto` did **not** start a Playwright / browser print
(no such log line). Unique ledger entries: **0**. Duplicates
removed: **0**. Known-deed recall for 1579/2021 and 2776/1983 did
**not run** (no deed PDFs were available to load). Engine B portal
hits recorded in the request ledger: **21 / 100** (79 remaining).

### 20.2 FINAL_OUTPUT

Path:
`D:\ai_legal_clean\output\run_20261201_120758_Doc_1579_2021_Trichy_Joint_1\FINAL_OUTPUT`

Files written (12:11:55 IST):

| File | Size | Notes |
|---|---|---|
| `Final_EC_Ledger.json` | 1089 bytes | Empty ledger; `audit_status=INCOMPLETE_UNRESOLVED_PARCEL`; 0 transactions |
| `EC_Coverage_Reconciliation.json` | 1630 bytes | One window, status `PRINT_FAILED` |
| `EC_Coverage_Reconciliation.txt` | 930 bytes | Same in plain language |
| `README.txt` | 2338 bytes | Explains that the Master EC is omitted when no certified survey PDF exists |

**Not written:** `Master_Property_EC_*.pdf`, `Target_Deed_*.pdf`,
`Parent_Deed_*.pdf`. No fake Master EC was created.

### 20.3 Engine A (deed) — recorded, not re-opened

The document search succeeded: 1 row, village **Ward -AG
(K.Abishekapuram)**, survey **173/2H**, SRO Trichy Joint 1, Book 1.
OCR captcha succeeded on attempt 1. The official deed PDF
(`directPrintDwnLoad`) was **not** returned (“Government portal did
not return a valid PDF binary”). Extraction JSON is empty (2 bytes).
Lineage stopped at the root: 1 deed, depth 0, no edges, parent
**2776/1983 not fetched**. Engine B still ran; the “skip Engine B if
the root deed was not fetched” guard did not fire because the HTML
search was marked `success: true` / `error: null`. Per the user,
the deed-session question is left for later. This only records that
today’s deed-PDF print failed in the same “no valid PDF” class as
the EC prints.

The Engine B search envelope therefore came from the HTML schedule
plus survey-hierarchy expansion, not from a parsed deed PDF:
villages `Ward -AG (K.Abishekapuram)`; surveys `173/2H`, `173/2`,
`173`.

The persistent request ledger still showed **0 / 100** when Engine B
started, so Engine A’s document-search / deed-print calls were
**not** counted in `output\ec_request_ledger.json`. The 21 hits
below are Engine B only; today’s true portal load is at least 21
plus those uncounted Engine A calls.

### 20.4 Engine B windows and counts

One count-first query, one window (no overflow, no split):

| Window | Dates | Phase-1 `countNoRecords` | Status | PDF serials | JSON entries |
|---|---|---|---|---|---|
| UQ_01_Trichy_Joint_1_B01 | 01-Jan-1975 .. 01-Dec-2026 | **134** | `PRINT_FAILED` | 0 | 0 |

- As-on date pinned: **01-Dec-2026**.
- Threshold 190, so 134 stayed a single leaf. First contact tried
  to print immediately (count ≤ 190), got the error page, then
  deferred to Phase 2.
- Print overlay on the last attempt carried
  `txt_PeriodStartDt=01-Jan-1975`, `txt_PeriodEndDt=01-Dec-2026`,
  `countNoRecords=134`, template 8400004, and an `appTransId` was
  present (value not recorded here). The search result page had a
  `#DocPropertyDesc` table (10 first-page rows + header). The 134
  figure is the portal’s own count on the print overlay, not an
  invented number.
- Compared with 30 Nov 2026, when the first 1579 count was **206**
  and overflowed the cap: today’s query used the three-survey
  envelope above and as-on 01-Dec-2026. The difference is noted;
  it was not re-probed (no extra live hits).
- `OUT_OF_WINDOW_EXTRA`: none (no certificate was downloaded, so
  in-window certification never ran).
- Certified: **no**.
- The run-summary line “Windows: 3” does not match the plan (1
  window / 1 blocker); the reconciliation file is the accurate
  count.

### 20.5 Step-0-type finding (does print respect the window?)

**Inconclusive — no certificate was issued.** This is not a
`WINDOW_RESPECTED` or `PRINT_IGNORES_WINDOW` result. The print
*request* included the searched window dates and `countNoRecords=134`.
What came back was the same “Please retry after some time” HTML
error page on four prints (first-contact + three Phase-2 fresh
sessions, OCR captchas solved each time, including one that needed
7 attempts). Because no iText certificate arrived, we cannot see
whether a successful print would have been limited to
01-Jan-1975 .. 01-Dec-2026 or would have overshot (the Job 05 /
§19 question). Treat this the same way §19 already described a
busy portal: `INCONCLUSIVE_PORTAL_BUSY` for the print step.

No Playwright fallback ran after the direct prints failed, even
though `--fetch-mode auto` was set.

### 20.6 Recall, duplicates, hits

- **Known-deed recall:** not evaluated. Reconciliation records
  `known_deed_recall.ok=true` with empty findings because “no known
  target/parent deeds were loaded.” That is a missing-input skip,
  not a confirmation that 1579/2021 or 2776/1983 appear in the EC.
  Both would have required a certified PDF (and a fetched parent
  deed for 2776).
- **JSON unique entries:** 0.
- **Duplicates removed:** 0.
- **Doc-less entries kept:** 0.
- **Engine B ledger (IST 2026-12-01):** session=5,
  getVillageDetails=4, search=4, print=4, download=4, captcha=0
  (captcha attempts are still not a ledger category increment),
  **total 21 / 100**, remaining 79. Circuit breaker closed. Daily
  limit not reached. Search budget used: 4 of 30 (plan:
  “searches so far 4”).

### 20.7 What Bala can open

The review folder is already on the PC:

`D:\ai_legal_clean\output\run_20261201_120758_Doc_1579_2021_Trichy_Joint_1\FINAL_OUTPUT`

There is no Master EC PDF to open in this run. `Final_EC_Ledger.json`
is the empty, honest ledger. The rejected error-page bytes and
search HTML remain under the run’s `_debug\` tree and are **not**
committed. A later `--resume_run` of that folder, on a day when the
portal will issue certificates, can retry the counted window without
re-counting.

## 21. Offline two-step print hardening, village variants, auto captcha, and mirror-manual (1 Dec 2026, Asia/Calcutta)

No live portal calls were made for this work. Cookies, CSRF, captcha values,
and session ids are not recorded here.

This follows the 1 Dec check-only comparison (§20 / t85u) and implements
the agreed first increment (t86u) plus the captcha default change (t88u)
in the same commit.

### 21.1 Two-step print / download (Engine B and Engine A)

Root gap on the 1 Dec 1579 run: step-1 `directPrintDwnLoad` HTML was never
saved, and any `dwnLoadPdf` href was logged as "Acknowledgement received".
Today's 8442-byte rejected file was the **download** step's Error Page, not
a misclassified acknowledgement.

Changes:

- Shared helpers in `engines/engine_b/ec_print_download.py` (used by Engine B
  print and by Engine A `download_official_ec_pdf`; both `engine_a_core.py`
  copies stay in sync).
- Every print saves a **sanitized** step-1 HTML file
  (`{stem}.print_step1_{n}.html`) and a sanitized href-pattern file
  (`{stem}.download_href_{n}.txt`). Secret query/input values (`_csrf`,
  captcha, cookie, token fields) are redacted.
- "Acknowledgement received" is logged only when visible text contains
  "PDF has been generated successfully".
- Download URLs are joined with `urljoin` against the portal origin / base
  so a href that already starts with `/portal/` is not doubled to
  `/portal/portal/`. `onclick` and form `action` are parsed as well as
  `href`.
- Classification:
  - `PORTAL_ERROR_AT_GENERATE` — step-1 is a portal error page; the
    download link is **not** followed.
  - `PORTAL_ERROR_AT_DOWNLOAD` — step-2 body is an error page / not a
    certificate.
  - `ACK_MISSING` — no acknowledgement phrase and no download link.
  - `LINK_WITHOUT_ACK_PHRASE` — a `dwnLoadPdf` target is still followed
    (so existing bare-link fixtures keep working) but is not logged as an
    acknowledgement.
- Window outcome stays `FAILED` for these cases; `pdf_status` keeps the
  specific code (no longer collapsed to a bare `PRINT_FAILED`).

### 21.2 Village name variants

`expand_village_name_variants` restores names already implied by the deed
or a prior harvest:

- `Ward -AG (K.Abishekapuram)` also queries `K.Abishekapuram` and
  `K-Abishekapuram`.
- A bare revenue name does **not** invent a Ward form.
- A trailing qualifier such as `Piratiyur(East)` does **not** become a
  village called `East`.

Applied to the planner's harvested envelope and `deed_villages` (and the
`master_dossier.json` fallback) so both sides of a union query stay
consistent. Hierarchy expansion rows stay tagged as before. This is the
best explanation of the 30 Nov count 206 (two village names) vs the 1 Dec
count 134 (only the Ward form).

### 21.3 Captcha: auto first, human fallback (t88u)

`AI_LEGAL_CAPTCHA_MODE` is now `auto` (default) | `ocr` | `manual`.
Aliases: `human` → `manual`; `human_then_ocr` → `auto`.

- **auto:** up to 5 OCR attempts, each a **fresh** official SimpleCaptcha
  image verified with `checkCaptcha`. After 5 failed OCR attempts, the
  typed prompt is shown (Tk in the desktop app, CLI otherwise). If there
  is no display and no interactive terminal (and no installed solver),
  the session fails cleanly as `CAPTCHA_UNSOLVED` — it does not hang.
- **ocr:** OCR only; `CAPTCHA_UNSOLVED` if those attempts fail.
- **manual:** typed prompt only, fresh image per attempt.

The same pluggable `solve_and_verify_session_captcha` path is used by
Engine B (`init_ec_session`) and Engine A (`fetch_portal_document`).
An installed `set_captcha_solver()` is honoured as the typed-prompt
solver (tests, later extension/mobile). Captcha retries call
`note_captcha_retry` and **never** increment the search/print circuit
breaker. Logs record attempt counts only; captcha values, cookies, and
CSRF are never logged.

### 21.4 Mirror-manual isolation script (not run live)

`scripts/ec_live_experiment.py --mirror-manual` plans a single-row query
matching Bala's 1 Dec manual Survey Wise fill:

- SRO: Trichy Joint 1
- Village: `Ward -AG (K.Abishekapuram)` only (no automatic
  `K-Abishekapuram` in this isolation test)
- Survey 173, blank subdivision
- Dates: 01-Nov-2005 .. 30-Nov-2026
- Hit budget: 5

Dry-run by default. Live execution still requires both `--go` and
`AI_LEGAL_EC_LIVE_EXPERIMENT=1`. **Not run in this increment.**

Dry-run:

```
python scripts/ec_live_experiment.py --mirror-manual --out output/mirror_manual_ward_ag_173
```

Later live command (PowerShell, after explicit approval), from
`D:\ai_legal_clean`:

```
$env:AI_LEGAL_EC_LIVE_EXPERIMENT = "1"
python scripts/ec_live_experiment.py --mirror-manual --go --out output/mirror_manual_ward_ag_173
```

### 21.5 Still not in this increment

Live 1579 retry, remaining 8396 windows, parent deed 3086/2007, a
village-to-SRO table, Playwright install, Engine C scrutiny, and running
`--mirror-manual` live.

## 22. Live mirror-manual and 1579/2021 run — 1 Dec 2026, 15:33–15:58 IST

All times are **Asia/Calcutta (UTC+5:30)**. No tokens, captcha codes, CSRF
values, cookies, or credentials are recorded here. Raw response bodies and
the downloaded PDFs stay in the local Windows run folders and are not
committed.

Approved at 15:32 IST (t89u). Checkout at the start was `49d5366`. After a
live crash in the first mirror-manual attempt, an offline fix was committed
as `7599687` and the PC was fast-forwarded before the second attempt. Engine
B was stopped at 15:58:25 during the full 1579 run once Phase-2 downloads
returned the same class of error page as this morning (see below). No
front-end timing UI was added; times come from `Get-Date` wrappers and
timestamped console logs.

Ledger at the start of this afternoon: **21 / 100** (morning 1579 run).
At the end: **53 / 100**. The search/print breaker was not tripped
(`consecutive_search_print_failures` stayed 1). Captcha image fetches are
still not incremented in the ledger `captcha` category (it stayed 0);
Engine A hits are also historically under-counted. Treat 53 as a lower
bound on portal traffic today.

### 22.1 Step 2 — mirror-manual live test

Query (as typed in the manual Survey Wise fill): Trichy Joint 1, village
`Ward -AG (K.Abishekapuram)` only, survey 173, blank subdivision,
01-Nov-2005 .. 30-Nov-2026. Hit budget 5. Captcha mode `auto`.

**Attempt 1** (`output/mirror_manual_ward_ag_173`), 15:33:33–15:42:59,
wall **566.4 s**, exit 1.

- Session 1: OCR failed 5/5, then five typed-prompt attempts were not
  accepted (~9 minutes of this wall time was the prompt). The Tk window
  title was `TNREGINET captcha`.
- Session 2: OCR accepted on attempt 2/5.
- The script then crashed: `TypeError: match_villages_with_dual_registry()
  got an unexpected keyword argument 'sro_info'`.
- Hits: ledger 21 → **22** (one `session` recorded). No PDF.

Offline fix (same afternoon, no further portal calls for the fix itself):
`scripts/ec_live_experiment.py` now calls the matcher with `sro_id` +
`deed_villages`, and caps mirror-manual session init at one attempt.
Tests 304 passed. Commit **`7599687`**, pushed, PC fast-forwarded.

**Attempt 2** (`output/mirror_manual_ward_ag_173_2`), 15:45:36–15:46:48,
wall **71.9 s**, script exit 1 because of an identity COUNT mismatch — but
the two-step print **worked**.

- OCR accepted on attempt 4/5 (no typed prompt). Captcha solve time about
  26 s.
- Search + `directPrintDwnLoad` + `dwnLoadPdf`: acknowledgement **was**
  received (“PDF has been generated successfully” present in the sanitized
  step-1 HTML). A real certificate was downloaded.
- PDF: `%PDF-1.7`, **439,949 bytes**, **61 pages**, authentic
  (`inspect_ec_pdf` reason OK). Header SRO Trichy Joint 1, village
  `Ward -AG (K.Abishekapuram)` (and `K.Abishekapuram` in the text; not
  `K-Abishekapuram`). Not an Error Page.
- Portal HTML `countNoRecords=134`. Identity check: unique serials **101**,
  property rows **134**, mismatches `COUNT`. Search-period header on the
  PDF is `- - -` (blank). Extracted registration dates on the unique set
  run 27-Feb-2018 .. 02-Jul-2026 (`out_window_unique=0` against the
  requested 2005–2026 window). The file was therefore not kept as
  certified; it is
  `output/mirror_manual_ward_ag_173_2/rejected/mirror_manual_EC.pdf.identity_fail.pdf`.
- Hits used by this attempt: **5** (budget exactly 5). Ledger 22 → **27**.

Conclusion of step 2: the generate/download path is fixed enough to return
a real EC PDF. The 1 Dec morning 8442-byte Error Page is not what this
narrow query received. Proceeded to step 3 as approved.

### 22.2 Step 3 — full 1579/2021 live pipeline

Command (from `D:\ai_legal_clean`):

```
python -u run_scrutiny_pipeline.py --doc 1579 --year 2021 --sro "Trichy Joint 1" --sro_id "20445:1" --no_browser --output_dir output --fetch-mode direct
```

Run folder:

`D:\ai_legal_clean\output\run_20261201_154853_Doc_1579_2021_Trichy_Joint_1`

Timing log: `output/_timing_1579_20261201_154853/`.

Started 15:48:53, stopped 15:58:25, wall **572.8 s** (~9.5 min, of which
about 5.5 min was waiting on a typed captcha). Ledger 27 → **53**.

**Engine A (deed + parent) succeeded**, including the parent deed that
failed in the morning run:

- 15:48:53–15:48:58 — Doc 1579/2021: OCR accepted 2/5; acknowledgement
  received; `Deed_1579_2021.pdf` 132,995 bytes (~5 s including captcha).
- 15:48:59–15:49:06 — a second 1579 fetch (root-deed folder): OCR accepted
  5/5; acknowledgement received; `deeds/01_Root_Doc_1579_2021/Deed_1579_2021.pdf`
  147,327 bytes.
- 15:49:06–15:49:13 — parent **2776/1983**: OCR accepted 2/5;
  acknowledgement received; `deeds/02_PR_Doc_2776_1983/Deed_2776_1983.pdf`
  128,995 bytes.
- Planner villages: `K.Abishekapuram`, `K-Abishekapuram`, and
  `Ward -AG (K.Abishekapuram)`. Surveys: 173/2H, 173/2, plus hierarchy
  bare 173. Portal matcher used 2 village rows in one batch (the two
  hyphen/dot spellings are one portal option; the Ward form is the other).
- Engine A elapsed **20 s**.

**Engine B count-first (Phase 1)** — first contact needed a second session
(typed captcha):

- 15:49:13 Engine B start; 73 requests left on the ledger.
- 15:49:20–15:49:24 first EC session, OCR accepted 3/5 (~4 s).
- 15:49:30 a further session; OCR failed 5/5; typed prompt from 15:49:36;
  accepted 15:55:10 (~5 min 34 s wait).
- 15:55:10–15:55:13 first contact 01-Jan-1975 .. 01-Dec-2026:
  **count=606**, overflow (threshold 190). This is much higher than the
  30 Nov full-period 206 (two villages, two surveys) and the morning 134
  (one village, three survey rows).
- Proportional split of 606, then one overflowing piece of 270 split
  again. Count phase after the captcha: **13 s** (15:55:10–15:55:23).
  Five leaves, children sum to 606:

  | Window | Phase-1 count |
  |---|---|
  | 01-Jan-1975 .. 24-Dec-1987 | 90 |
  | 25-Dec-1987 .. 16-Dec-2000 | 69 |
  | 17-Dec-2000 .. 09-Dec-2013 | 177 |
  | 10-Dec-2013 .. 05-Jun-2020 | 151 |
  | 06-Jun-2020 .. 01-Dec-2026 | 119 |

**Engine B Phase 2 (download) failed on window 1/5** and was then stopped:

- 15:55:23 Phase 2 started on 01-Jan-1975 .. 24-Dec-1987 (count 90).
- 15:55:29–15:55:43 new session, typed captcha accepted (~14 s).
- 15:55:43–15:55:46 search + generate: acknowledgement received, then
  `PORTAL_ERROR_AT_DOWNLOAD` — 12,617-byte Error Page whose text says
  **606 records** (HTML window count was 90). Same “print ignores the
  requested window and tries to emit the full 606” behaviour as the older
  206-record error pages.
- 15:56:21–15:56:27 a fresh session (OCR accepted 2/5) retried the same
  window; same acknowledgement, same 12,617-byte Error Page citing 606.
- 15:58:25 the process was stopped so the remaining four leaves would not
  spend more of today’s budget on the same error. Those four windows stay
  `COUNTED` in `ec_query_plan.json` and can be resumed another day. There
  is **no** `FINAL_OUTPUT` and **no** Master EC PDF or deduplicated JSON
  from this run.

### 22.3 Timing table (until we stopped; no Master EC yet)

| Stage | Start (IST) | End (IST) | Duration | Notes |
|---|---|---|---|---|
| Mirror-manual attempt 1 | 15:33:33 | 15:42:59 | 566.4 s | OCR+typed failed; then crash after OCR success |
| Offline matcher fix | — | — | — | commit `7599687`; 304 tests; no portal |
| Mirror-manual attempt 2 (captcha) | 15:45:36 | ~15:46:02 | ~26 s | OCR accepted 4/5 |
| Mirror-manual attempt 2 (search + generate + download) | ~15:46:02 | 15:46:04 | ~2 s | Ack received; real 61-page PDF |
| Mirror-manual attempt 2 (identity check + wrap-up) | 15:46:04 | 15:46:48 | ~44 s | COUNT mismatch; file kept under `rejected/` |
| Mirror-manual attempt 2 **total** | 15:45:36 | 15:46:48 | **71.9 s** | PDF in hand, not certified |
| Engine A deed 1579/2021 | 15:48:53 | 15:48:58 | ~5 s | OCR 2/5; ack; 132,995-byte PDF |
| Engine A root-folder 1579 fetch | 15:48:59 | 15:49:06 | ~7 s | OCR 5/5; ack; 147,327-byte PDF |
| Engine A parent 2776/1983 | 15:49:06 | 15:49:13 | ~7 s | OCR 2/5; ack; 128,995-byte PDF (morning had failed) |
| Engine A **total** | 15:48:53 | 15:49:13 | **20 s** | 2 unique deeds resolved |
| Engine B session + first-contact wait | 15:49:13 | 15:55:10 | 5 min 57 s | includes ~5 min 34 s typed-captcha wait |
| Engine B Phase 1 counts / splits | 15:55:10 | 15:55:23 | **13 s** | 606 → five leaves |
| Engine B Phase 2 window 1, two print attempts | 15:55:23 | 15:56:27 | 64 s | ack both times; Error Page both times (text says 606) |
| Idle then stop | 15:56:27 | 15:58:25 | 118 s | stopped to save hits |
| Step 3 pipeline **total** | 15:48:53 | 15:58:25 | **572.8 s** | no Master EC |
| Afternoon **start to stop** | 15:33:33 | 15:58:25 | **24 min 52 s** | includes the failed first attempt and typable-captcha waits |

Captcha solves that **accepted** (values never logged): Engine A ×3 (OCR);
mirror-manual attempt 2 ×1 (OCR); Engine B ×4 (two OCR, two typed). Several
failed OCR/typed attempts are in the logs as counts only.

Parse / merge / dedupe of a Master EC: **not reached**.

### 22.4 Hits used 1 Dec 2026 (ledger, lower bound)

| Point | Ledger total | Notes |
|---|---|---|
| After the morning 1579 run | 21 | session 5, getVillageDetails 4, search 4, print 4, download 4 |
| After mirror-manual attempt 1 | 22 | +1 session |
| After mirror-manual attempt 2 | 27 | + session, getVillageDetails, search, print, download |
| After step 3 (stopped) | **53** | session 11, getVillageDetails 14, search 14, print 7, download 7, captcha 0 |

Remaining on the ledger: **47 / 100**. The portal’s own cap may be tighter
than this because captcha fetches and Engine A calls are under-counted.

### 22.5 What this means

- The two-step print hardening works for a **narrow** query: we received
  the official acknowledgement and a real 61-page EC PDF in 72 s (26 s of
  that was OCR). Identity then rejected it on unique-serials 101 vs portal
  count 134 (property rows were 134). The PDF search-period header was
  blank (`- - -`).
- The **full combined** 1579 query (two portal villages, surveys 173/2 +
  173/2H + 173, 1975–today) counts **606** and overflows. Printing a 90-row
  leaf still makes the portal return an Error Page whose text says 606
  records — the print is not honouring the leaf window. That is why there
  is no Master EC today. Resume of the five `COUNTED` windows should wait
  until that print-window behaviour is understood; repeating Phase 2 on
  the same combined query is likely to burn hits the same way.


## 23. Offline diagnosis of 606-on-90, date-split session guards, identity/dedupe, and verbatim survey rows (1 Dec 2026, Asia/Calcutta)

Offline only. No portal hits. Work done on `/workspace/ai_legal` at the
request of t90u (do not split by survey; date-split only, one clean
session per window) and t91u (never invent survey numbers).

### 23.1 Why Phase 2 leaf 1 (90 records, 1975–1987) printed 606

Evidence from `output/run_20261201_154853_Doc_1579_2021_Trichy_Joint_1`
(logs, sanitized search HTML, step-1 acknowledgement, rejected download)
and from the code:

- Phase 2 **did** open a fresh `requests.Session` (new cookie jar) and a
  new captcha, twice: 15:55:29 (typed) and 15:56:21 (OCR).
  `_make_download_fn` already called `_new_cf_session()` before the leaf
  search. The first-contact 606 search lived in an earlier Phase-1
  session (15:55:10) and overflow-returned **without** printing.
- In each Phase 2 session the first (and only) `searchDocYearWise` was
  the leaf window `01-Jan-1975 .. 24-Dec-1987`, 6 survey items. Saved
  leaf `search_resp` has `countNoRecords=90`, a later `appTransId` than
  the 606 first-contact page, and table years 1975–1978. `getVillageDetails`
  ran immediately before that search **with the same leaf dates**, not
  the full period. There was no extra count-only or full-period search
  first in those sessions.
- Print payload construction already copies the search dates
  (`txt_PeriodStartDt` / `txt_PeriodEndDt`) and overlays result
  `appTransId` / `countNoRecords`. The result HTML inputs are empty
  (the portal fills dates in JS after inject, then **disables** them;
  official `serializeArray()` would omit disabled date fields). The
  leaf result JS itself contains `$('#txt_PeriodStartDt').val('01-Jan-1975')`
  and the matching end date, so the search the portal rendered was the
  90-row window.
- Availability / `validVillage`: leaf and first-contact pages both have
  `validVillage='1'`. Availability text is present as a JS string only;
  it does not by itself explain a 606 print.
- Step-1 acknowledgement is a normal Success page: “Your PDF has been
  generated successfully! The Email has been sent successfully! Click
  here to download PDF.” The **same visible text** is on the working
  mirror-manual 134-record acknowledgement. The leaf step-1 page has
  **no** visible 90 or 606 and no `countNoRecords` field, so a
  pre-download count check of that page alone would not have caught this.
- The rejected download is a 12,617-byte PDF whose text is
  `Please try after sometime EC No Of Records:: 606`.

**Root cause (what we can say from this evidence):** HTTP session
isolation and the leaf search itself were already correct. The generate
acknowledgement looked like a normal success, then the **download**
was the 606-record error page — the print/download was not bound to the
90-row search just made in that new cookie jar. That is consistent with
a portal-side print context that still follows the **first search of a
longer-lived login/IP working set** (this run's first-contact 606 at
15:55:10), and/or with a print payload difference versus a browser
`serializeArray()` (we send disabled date/captcha fields; the official
JS would not). It is **not** explained by Phase 2 reusing the Phase-1
cookie jar, by a full-period search running first in the Phase-2
session, or by availability dates rewriting the leaf search (the leaf
HTML count really is 90).

The earlier “a session prints the FIRST search made in it” still
holds as a product fact; “session” here may be broader than one
`JSESSIONID`. The 15:45 mirror-manual query (survey 173 only,
2005–2026) produced a real 61-page PDF **before** this run's 606
first-contact; its search-period header was blank (`- - -`), which is
also consistent with print not always carrying the requested dates.

### 23.2 Code changes (offline)

- Phase 2 still: brand-new session, captcha, then the window search
  (all verbatim survey rows + both village spelling variants in one
  form), then print. `_new_cf_session` now **closes** the previous
  cookie jar first. `execute_ec_search(..., require_fresh_session=True)`
  refuses a second search on the same jar (`SESSION_ALREADY_SEARCHED`).
  `getVillageDetails` is the official prelude to that one search, not
  a prior search. Date-split only; no per-survey print split.
- After generate and before download, parse the acknowledgement /
  available HTML for a record count (`countNoRecords` or
  `EC No Of Records:: N`). If it disagrees with the window count,
  abort with `ACK_COUNT_MISMATCH` and do not download. If the
  subsequent error-page PDF shows a disagreeing count (e.g. 606 vs 90),
  also abort and **do not retry** that window. A count-less transient
  error page may still be retried.
- Identity: portal count may match **property rows OR unique serials**
  (or the in-window versions). The same deed listed once per survey
  row no longer fails COUNT.
- Master EC merge/dedupe key is `(doc no, year, SRO)`; registration /
  execution date is the tie-break (earlier date kept). Book is no
  longer part of the key.
- Survey search rows: hierarchy expansion is **disabled**. Only
  survey/subdivision strings that appear verbatim on a harvested deed
  are searched. Each row's provenance (document id, role, field,
  snippet) is written into `survey_meta` on the matrix plan and
  `ec_query_plan.json`. Village spelling variants of the same village
  remain allowed.

### 23.3 Where today's 173/2, 173/2H, and 173 came from

From the saved 154853 extracts (no secrets; schedule fields only):

| Search row | Verdict | Source |
|---|---|---|
| **173/2H** | Keep | 1579/2021 schedule `Survey No./புல எண்` and `survey_number.raw` are literally `173/2H`. Also cited in that deed's remarks as `173/2எச்`. |
| **173/2** | Keep | 2776/1983 schedule `Survey No./புல எண்` and `survey_number.raw` are literally `173/2`. The 1579 remarks also cite `சர்வே எண் 173/2-க்கு உட்பிரிவின்படி`. |
| **173** (bare) | **Remove** | Not a standalone survey on either deed. `bare_surveys` in the matrix plan was empty. Added only by `annotate_survey_hierarchy` (`provenance=hierarchy_expansion`). |

Final search rows for 1579/2021 (with parent 2776/1983): **173/2H**
(from 1579/2021) and **173/2** (from 2776/1983). TSLR “சர்வே எண் 13”
in the 1579 remarks stays a town-survey identifier, not a rural search
row. Village rows stay the portal spelling variants of the same village
(K.Abishekapuram / K-Abishekapuram and Ward -AG).

Because Phase 1 of run `154853` counted **606** (and the five leaves)
against the three-row query that included invented `173`, those saved
counts are not valid for a two-row verbatim query. Phase 2 of that
folder should not be resumed as-is.

### 23.4 Identity re-check of the mirror-manual PDF (offline)

File:
`output/mirror_manual_ward_ag_173_2/rejected/mirror_manual_EC.pdf.identity_fail.pdf`

Ran on the PC against the extractor already on disk. Results:

- Portal count **134**, property rows **134**, unique serials **101**.
- Header: SRO Trichy Joint 1; village Ward -AG (K.Abishekapuram);
  search period blank (`- - -`, not a date mismatch).
- Previous rule: `IDENTITY_MISMATCH: COUNT` (unique 101 ≠ 134).
- New rule: **would certify** (134 property rows = portal 134).

### 23.5 Tests, and what not to run yet

Full suite: **310 passed**.

Do not hit the portal until the user says go. The exact command, after
`git pull` in `D:\ai_legal_clean`, for a **new** count-first run with
only the verbatim survey rows (recommended; do not `--resume_run` the
154853 plan, which still contains bare 173 and the 606 splits):

```
python -u run_scrutiny_pipeline.py --doc 1579 --year 2021 --sro "Trichy Joint 1" --sro_id "20445:1" --no_browser --output_dir output --fetch-mode direct
```

Expected hit cost, with about **47 / 100** left on the 1 Dec ledger
(lower bound; captcha fetches and Engine A are under-counted):

- Engine A (if the new folder re-fetches 1579 and 2776): a few session
  + print + download hits (this afternoon those three PDFs cost on the
  order of a handful of uncounted Engine A requests).
- Phase 1: one new session + `getVillageDetails` + first-contact search;
  if the two-survey count still overflows (30 Nov was 206 with two
  surveys), several further counts on the same session (last time, after
  captcha, the split counts took 13 s and about seven searches).
- Phase 2: one fresh session per leaf: session + `getVillageDetails` +
  search + print + download. Five leaves at 5 ledger hits each = **25**
  if every window certifies; fewer leaves if the new count is smaller.
  If a window's generate/download still shows the wrong count, the new
  guard aborts **without** the download hit and without a second
  session.

A budget of ~30–40 ledger hits for a clean 1579 run is realistic if
Phase 1 still splits into several windows; it fits in the remaining 47
only if Engine A is modest and Phase 2 is not retried on mismatches.
If the portal print is still bound to a 606 first-contact made earlier
today, Phase 2 may trip `ACK_COUNT_MISMATCH` immediately — in that
case stop and wait for a fresh portal day rather than spending the
rest of the budget.

## 24. Verbatim-only villages and SROs (1 Dec 2026, Asia/Calcutta)

Offline only. No portal hits. Owner rule t92u / pt92u: apply the same
verbatim-only logic already used for survey rows (t91u, §23) to
**village** and **SRO**. EC search uses only villages and SROs that
appear on the PR deed and the parent deeds in the lineage. No inferred,
mapped, or guessed offices or villages, except mapping a deed-written
village name to the portal dropdown spelling of that **same** village.

Work was in `/workspace/ai_legal` and then fast-forwarded into
`D:\ai_legal_clean`. No CloudAgent. Leftover probe files were left
untracked.

### 24.1 Audit: where the planner used to get village(s) and SRO(s)

There is **no** separate village-to-SRO lookup table inventing offices.

Village sources that were in play:

- Deed schedules (`schedules[].village`) and the schedule table column
  “Village & Street”.
- Remarks text (name matches).
- `expand_village_name_variants`: a Ward form also yields the inner
  revenue name and hyphen/dot punctuation variants. A bare revenue name
  does **not** invent a Ward form.
- Portal summaries and `master_lineage_graph.json` were previously
  **merged** into the deed list (`merge_portal_deed_entry`), so a parent
  with an empty PDF could still contribute portal-listed villages
  (e.g. Piratiyur on 8396-style fixtures).
- The hardcoded master-dossier fallback could invent
  `Ward -AG (K.Abishekapuram)` from any “Abishekapuram” keyword and
  `Piratiyur` from “Piratiyur”.

SRO sources that were in play:

- `registration_particulars.sro_name` when the extractor parsed it from
  the deed header (the document-wise 1579 and 2776 PDFs have a **blank**
  `S.R.O /சா.ப.அ:` line; particulars stay empty).
- `document_metadata.sro_name` filled from the Engine A CLI
  `--sro "Trichy Joint 1"` fallback when the header was empty. The
  extractor did not previously record that this was a fallback.
- `01_portal_summary.json` and `master_lineage_graph.json` also carry
  that CLI SRO and `sro_id` `20445:1`. The planner used to merge those
  into PDF entries when particulars were blank.
- Timeline inheritance: a deed with a missing SRO inherited the office
  from another deed in the chain.
- CLI `--sro` / `--sro_id` at Engine A invocation. That is still needed
  to *open* the portal, but it is not deed text.

### 24.2 1579/2021 (parent 2776/1983): each search row and its source

From the saved run `output/run_20261201_154853_Doc_1579_2021_Trichy_Joint_1`
extracts and document-wise PDFs (no secrets; schedule/header fields
only). Re-planned offline with the new planner against those facts.

**Surveys** (unchanged from t91u):

| Search row | Verdict | Source |
|---|---|---|
| **173/2H** | Keep | 1579/2021 schedule `Survey No./புல எண்` and `survey_number.raw` are literally `173/2H`. Also in that deed's remarks as `173/2எச்`. |
| **173/2** | Keep | 2776/1983 schedule `Survey No./புல எண்` and `survey_number.raw` are literally `173/2`. The 1579 remarks also cite `சர்வே எண் 173/2-க்கு உட்பிரிவின்படி`. |
| **173** (bare) | Already dropped in t91u | Hierarchy expansion; not a standalone survey on either deed. |

**Villages** (all three stay; all are the same village, now provenanced):

| Search village | Provenance | Source |
|---|---|---|
| **Ward -AG (K.Abishekapuram)** | `from_deed` | 1579/2021 `schedules[].village` / table “Village & Street”. Snippet: `Ward -AG (K.Abishekapuram),`. |
| **K-Abishekapuram** | `from_deed` | 2776/1983 `schedules[].village` / table “Village & Street”. Snippet: `K-Abishekapuram,`. |
| **K.Abishekapuram** | `portal_spelling_of_deed_village` | Portal dropdown spelling of the same village. Supported by 2776’s `K-Abishekapuram` and by the parenthetical revenue name already written inside 1579’s `Ward -AG (K.Abishekapuram)`. The plan records both deed names, their snippets, and the matched portal option. |

Nothing village-wise was dropped for 1579 itself. The planner no longer
invents a Ward form from a bare revenue name, and no longer invents
Abishekapuram / Piratiyur from dossier keywords.

**SROs:**

| Name / id | Verdict | Source |
|---|---|---|
| **Trichy Joint 1** | **Dropped**, flagged `UNSOURCED_SRO` | Not in extractable PDF text of 1579/2021 or 2776/1983 (`S.R.O /சா.ப.அ:` is blank). `document_metadata.sro_name` was filled from CLI `--sro`. Also present on `01_portal_summary.json` and `master_lineage_graph.json` from that same fallback. |
| **20445:1** | **Dropped** | Came with the portal/lineage/CLI merge, not from deed text. |

`sros_by_era` is therefore empty. The union query has `sro_name` `""`.
That is intentional: the CLI value is not sneaked back in. A parent
deed in a *different* office is included only when that deed itself
names the office (particulars or header text), not by inheritance.

**Live-run implication (do not run yet):** a TNREGINET EC search cannot
be submitted without an SRO. The verbatim plan for these two
document-wise PDFs has no sourced SRO, so a new 1579 count-first run
must not proceed on this plan until a deed that actually names the
office is in the harvest, or the operator makes a later, explicit
decision about another deed-text source. Do not treat `--sro` or
portal_summary as that source.

### 24.3 Code changes

- `pdf_deterministic_extractor.py` (engines A, B, and C): after the
  header parse, set `document_metadata.sro_name_provenance` to
  `deed_header` when a name was parsed, or `cli_fallback` when
  `--sro` filled an empty header.
- `ec_matrix_planner.py`:
  - Search villages and SROs are harvested only from deed text
    (PR + parents): schedules, table Village & Street, remarks, and
    registration particulars / a header-parsed metadata SRO.
  - CLI-fallback and unverified metadata SROs are flagged
    `UNSOURCED_SRO` and are not searched.
  - Timeline no longer inherits a missing SRO from another deed.
  - `plan_from_engine_a_run` no longer merges portal summaries or the
    lineage graph into PDF deeds. Names that appear only there are
    collected as candidates and flagged `UNSOURCED_VILLAGE` /
    `UNSOURCED_SRO`.
  - `expand_village_name_variants` may still add a missing portal
    spelling of a deed-written village, tagged
    `portal_spelling_of_deed_village`, with the deed snippet and the
    matched portal option (and every supporting deed name).
  - The master-dossier fallback no longer invents Ward -AG or
    Piratiyur from keyword hits.
  - The plan envelope and each union query record `village_meta`,
    `sro_meta`, `unsourced_villages`, and `unsourced_sros`. Those
    fields are also written through to `ec_query_plan.json`.
- `ec_count_first.py`: copies the new provenance fields onto saved
  and resume query records, alongside `survey_meta`.

### 24.4 Tests, and what not to run yet

Full suite: **313 passed** (was 310; added
`tests/test_ec_village_sro_provenance.py` and a parent-deed-PDF SRO
case; rewrote the 8396-style portal-harvest tests so portal-only
Piratiyur / Woraiyur are asserted as `UNSOURCED_*`, not as search
rows).

Do not hit the portal until the user says go. Do not `--resume_run`
the 154853 plan (invented bare 173, unsourced SRO, and counts against
the three-row query). A new count-first command is not recommended
until the SRO gap in §24.2 is resolved.

## 25. Multi-office EC periods, current-SRO search, and Engine A missing-documents handoff (1 Dec 2026, Asia/Calcutta)

Offline only (t93u–t96u; steered mid-work by t95u then t96u). No portal
hits. The user-attached Pandamangalam survey-15 EC was used as a parse
fixture only: its text was extracted locally and is not committed (the
PDF lists 54 parties' names and amounts). Probe leftovers
(`_probe_ec_session.py`, `engines/engine_b/ec_content_fingerprint.py`)
were left untracked.

### 25.1 What the Pandamangalam EC actually shows

Header: `S.R.O /சா.ப.அ: Urayur,Thillai Nagar`. Search period
01-Nov-2010 to 30-Nov-2026, village Pandamangalam, zone/district Trichy.
54 entries, serials 1–54 complete. Per-entry SRO is the block header,
never the combined header:

- **Urayur**: 51 entries, serials 1–51 (last is 642/2023).
- **Thillai Nagar**: 3 entries, serials 52–54 (1118/2023, 1353/2023,
  2040/2026).

Parsed `sro_periods` (t95u semantics):

```
village: Pandamangalam
district / zone: Trichy
search_period: 01-Nov-2010 – 30-Nov-2026
periods:
  - Urayur        from 01-Nov-2010 to 28-Jun-2023
                  from_bounded_by_search_start=true  role=earliest
                  (this From is the search start, not Urayur's founding)
  - Thillai Nagar from 29-Jun-2023 to 30-Nov-2026
                  from_bounded_by_search_start=false role=current
                  effective_from=29-Jun-2023  predecessor=Urayur
splits:
  - new_sro=Thillai Nagar  effective_from=29-Jun-2023  predecessor=Urayur
current_sro: Thillai Nagar
```

Searching the latest/current SRO is enough: the portal already includes
the linked predecessor (the serial 51/52 office change is the evidence).
The planner therefore never adds predecessor offices by hand.

### 25.2 Device-local office history (t96u a)

Availability periods are persisted incrementally to
`data/sro_history.json` (gitignored; overridable via
`AI_LEGAL_SRO_HISTORY`), keyed by district/village. Each office record
holds from, to, source EC run, `from_bounded_by_search_start`, and
`to_bounded_by_search_end` when the To is a certificate/search end.
Sources: `ec_header` after a successful survey-EC extract, and
`getVillageDetails` when the availability popup is present.

Merge rules: never overwrite a sourced value with a less-sourced one.
A real (unbounded) From or To beats a search-bounded value. Two
bounded Froms keep the earlier From (a 1975-bounded start is near-true
but still flagged bounded). Two search-end Tos keep the later To.
Conflicting sourced dates leave the existing value and note the
conflict. Tests isolate history to a temp file.

### 25.3 Engine A missing-documents handoff (t96u b)

Item 5 (Engine C/B EC lookup, FOUND_IN_EC, `resolved_sro`) was **dropped**.
Instead Engine A writes `engine_a_missing_documents.json` in the run
folder and puts the same list on `lineage_package["missing_documents"]`.
`plan_from_engine_a_run` copies it onto the plan, the harvested
envelope, and each union query (`plan["missing_documents"]`). Engine B
will read it later; this increment only writes and passes it through.

One record per deed that was not generated: document number and year,
the SRO(s) tried, `referenced_by` (child deed + snippet), reason
(`NOT_GENERATED_INTERNALLY` / `DOWNLOAD_FAILED` /
`MISMATCH_SURVEY_VILLAGE` / `POSSIBLE_WRONG_PR_NUMBER`), remarks, and
the hint `possible SRO split; check in full EC`. The PR/root number
itself is included if its fetch fails or mismatches.

Parent fetch tries only the child deed's SRO, then an office named in
the remarks (`R/<office>/புத்தகம்|Book`). Same-office spelling aliases
only (உறையூர் / Uraiyur / Woraiyur → Urayur, தில்லைநகர் → Thillai
Nagar); official portal name/id comes from
`tnreginet_official_sro_master.json`. No district-sweep and no
guessed split table. A parent is accepted only on actual survey or
village overlap. Same-SRO score bumps and on-disk homonym fallbacks
were removed.

### 25.4 1579/2021 plan SRO (resolves the §24.2 gap)

Document-wise PDFs for 1579/2021 and 2776/1983 still have a blank
`S.R.O /சா.ப.அ:` header, so `deed_header` remains empty. A successful
Engine A download of the PR/root from an office may now source that
office as `portal_confirmed_pr_fetch`. That upgrades a CLI `--sro`
fallback for the root only (not parent portal summaries).

For 1579, when `01_Root_*` (or the run-root portal summary) shows the
deed was actually downloaded from Trichy Joint 1 (`20445:1`), that
office becomes the plan's `search_sro`. `sro_search_policy` is
`current_latest_only`. Predecessor deed-sourced offices stay in
`sros_by_era` and are listed in `predecessor_sros_not_searched`; they
are not added as union-query or search-job offices.

Villages and surveys are unchanged from §24.2 (173/2H, 173/2;
Ward -AG (K.Abishekapuram), K-Abishekapuram, and the portal spelling
K.Abishekapuram).

### 25.5 Code changes

- New `engines/sro_availability.py`: availability / certificate-header
  / block-SRO parsers, remarks-office extraction, official name/id
  resolve, and history load/merge/persist.
- `pdf_deterministic_extractor.py` (engines A, B, and C): attach
  `sro_periods` / `sro_names` / `sro_header_raw`; walk table rows
  with a `current_block_sro` that updates on every Zone/S.R.O
  header; never copy a combined multi-office header onto an entry;
  each entry gets its block `sro_name` and `serial_no`.
- `ec_portal_client.py`: parse Data Availability lines from
  getVillageDetails; persist and attach `sro_periods` on count-only,
  NIL, overflow, and success results.
- `ec_master_merger.py`: do not copy a comma-separated metadata SRO
  onto an entry; persist header periods after a successful extract.
- `ec_matrix_planner.py`: `portal_confirmed_pr_fetch`;
  `select_search_sro`; search jobs and union queries iterate
  `search_sro_list` only (including parent-survey / layout jobs that
  previously used the earliest `sros_by_era` office); envelope fields
  `search_sro`, `sro_search_policy=current_latest_only`,
  `predecessor_sros_not_searched`; pass through
  `missing_documents`.
- `recursive_pr_engine.py`: `_build_parent_sro_candidates` (child SRO
  + remarks-cited offices) replaces the live use of
  `_build_sro_cascade`; writes the missing-documents handoff; stubs
  also go into `master_deeds` / lineage edges with
  `verification_status=NOT_GENERATED_INTERNALLY`.
- `.gitignore`: `data/sro_history.json`. Tests autouse a temp history
  file via `AI_LEGAL_SRO_HISTORY`.

### 25.6 Tests, and what not to run yet

Full suite: **322 passed** (was 313). New
`tests/test_sro_availability_and_history.py` (header split, t95u
flags, getVillageDetails parse, history merge, Tamil remarks →
Urayur, dedupe key Urayur ≠ Thillai Nagar, optional e2e against the
attachment path which is skipped if absent). Added 1579
`portal_confirmed_pr_fetch` and missing-documents passthrough tests;
rewrote district-sweep / homonym cascade tests to the new contract
(the git-loaded baseline abort test is unchanged); urban-planner
benchmark now compares rural/master jobs for the *current* SRO only
and asserts predecessor offices are not searched.

Do not hit the portal until the user says go. Do not `--resume_run`
the 154853 plan. A new 1579 count-first run is still not started in
this increment.

## 26. 12/2025 Thillai Nagar run: blank search SRO and inconclusive Engine C (1 Dec 2026, Asia/Calcutta)

Offline diagnosis of
`D:\ai_legal_clean\output\run_20261201_182040_Doc_12_2025_Thillai_Nagar`
(started 18:20:40 IST, Engine B at 18:22:42 IST). No portal hits in this
increment. The process started on commit `0f46688` (t92u), before/while
`eb9b792` was being synced; Engine A/B/C therefore ran the verbatim-SRO
planner without `portal_confirmed_pr_fetch`.

### 26.1 Root cause

Every document-wise PDF in the chain has a blank `S.R.O /சா.ப.அ:` header.
The extractor filled `document_metadata.sro_name` from the CLI/app
`--sro` and tagged it `cli_fallback`. t92u correctly refused to search
a CLI fallback, so `sros_by_era` was empty, the union query was
`UQ_01_SRO` with `sro_name: ""`, and all 9 search jobs also had a blank
SRO (6 PARENT_SURVEY, 2 URBAN_TSLR, 1 MASTER_SRO_BATCH).

Count-first then called the SRO resolver with `''` (score 0.00), fell
back to the per-job plan, and emitted **9 identical**
`UNRESOLVED_SRO` blockers (`deed_sro: ''`). The search track paused.
Hits stayed at 53/100 (no EC window was searched). Engine C then ran
on a 0-record ledger and issued `HIGH_RISK_DEFECT` / `BROKEN` from
deed-chain name mismatches as if they were a final title conclusion,
plus an active-mortgage alert for 1856/2023 that had not been checked
against any EC.

`engine_a_missing_documents.json` was **not written** (this Engine A
was pre-t96u). All cited deeds were in fact downloaded, via the older
mother-SRO cascade for the Joint III parents.

Replaying the current planner offline on this same folder now yields
`search_sro = Thillai Nagar (22594:1)`, `sro_search_policy =
current_latest_only`, and union query `UQ_01_Thillai_Nagar`. That is
the t93u–t96u `portal_confirmed_pr_fetch` path, which this live run
did not have in memory.

### 26.2 SRO each deed was actually downloaded from

Confirmed from each deed's `01_portal_summary.json` (and
`03_lineage_resolution.json`):

| Deed | Fetched from | Portal id | Notes |
|---|---|---|---|
| **12/2025** (PR/root) | Thillai Nagar | 22594:1 | CLI/app office; official PDF saved |
| **2064/2024** | Thillai Nagar | 22594:1 | Child SRO |
| **1856/2023** | Thillai Nagar | 22594:1 | Child SRO |
| **1858/2015** | Trichi Joint III | 20440:1 | Old Tier-2 mother-SRO cascade (not remarks-only) |
| **666/2013** | Trichi Joint III | 20440:1 | Child was already Joint III |
| **1331/1975** | Trichi Joint III | 20440:1 | Same |
| 1912/1978, 2216/1979, 2217/1979 | Trichi Joint III | 20440:1 | Extra PR citations also fetched |

EC search should use only the current office **Thillai Nagar**; the
portal includes linked predecessors. A fresh Engine A (post-t93u) that
retries 1858/2015 only at Thillai Nagar may list it in
`engine_a_missing_documents.json` unless remarks name Joint III. Prefer
`--resume_run` on this folder so the already-fetched deeds are reused.

### 26.3 Code changes

- Planner: if the PR fetch confirms the current office, that is the
  search SRO (`portal_confirmed_pr_fetch` upgrade is also applied when
  particulars already carry a CLI name). If no sourced search SRO
  exists, the plan records one `UNKNOWN_SEARCH_SRO` blocker with a
  clear reason. Jobs may still be planned, but a blank name is not
  treated as a resolvable office.
- Orchestrator: never calls `resolve_sro_hierarchy` with `''`. Blank
  or unresolvable names become one `UNKNOWN_SEARCH_SRO` /
  `UNRESOLVED_SRO` blocker. Identical blockers are deduped. Subsequent
  deed fetches also refuse a blank SRO (no silent fallback to 20445:1).
- Engine C: when coverage is INCOMPLETE and the EC ledger has 0
  records, the opinion is `INCONCLUSIVE_EC_MISSING` (not
  `HIGH_RISK_DEFECT`). Published chain status is also
  `INCONCLUSIVE_EC_MISSING`, not `BROKEN`. Deed-chain name mismatches
  are kept as unverified observations. A mortgage found only on the
  deed set is kept but marked `UNVERIFIED_NO_EC_SEARCH`.

### 26.4 Tests, and what not to run yet

Full suite: **326 passed** (was 322). Added a 12/2025-shaped
portal-confirmed plan test, an UNKNOWN_SEARCH_SRO flag test, blocker
dedupe / blank-resolver unit tests, and an Engine C empty-ledger
inconclusive test.

Do not hit the portal until the user says go. The exact resume command
(Engine A reused; Engine B will search the EC and will use portal hits)
is in the increment report.

## 27. t100u: marked mother-SRO fallback; accuracy-first, refresh-first, uppercase captcha

Offline only. No portal calls were made.

### 27.1 Engine A: the mother-SRO cascade is kept, as a marked LAST-RESORT fallback

Owner decision: keep it; best practice is ours to choose. Parent-deed
SRO candidates are now tried in this order, each tagged with `source`:

1. `remarks_named`: office cited by the deed's own `R/<office>/Book` remark.
2. `child_sro`: the referencing deed's own office.
3. `cascade_fallback`: the district mother SRO (`find_district_sros`). Tried
   only below the root (`depth > 0`), after the two sourced offices, and
   never twice (a name or id already tried is skipped).

Rules for anything found by step 3:

- A deed is accepted only on a real survey or village overlap, exactly as
  before. Existing-record alone is not enough (test added).
- Its extraction metadata is stamped `sro_name_provenance =
  "cascade_fallback"`. The planner treats that as `UNSOURCED_SRO`; it is
  never verbatim-confirmed, never becomes the EC search SRO and is left out
  of `sros_by_era`.
- `03_lineage_resolution.json`, `master_deeds` and the lineage edges carry
  `sro_source`, `verbatim_sro_confirmed` (false) and `fallback_note`
  ("found via fallback SRO cascade in <SRO>; not named in remarks; verify in
  full EC").
- `engine_a_missing_documents.json` gains a parallel `fallback_resolved`
  list (document, found_in_sro, referenced_by, source, remarks, hint). It
  is copied by the planner onto the plan, the harvested envelope and every
  union query, so Engine B and the report can show "found, but unverified".
- `tried_sros` entries in missing-document records now include `source`.

Quirk found, not changed: `find_district_sros` picks the mother SRO with
`"joint i" in name`, which matches "Trichi Joint III" (20440:1) before
"Trichy Joint 1" (20445:1) in the Trichy list. That accidental choice is why
the 12/2025 run found 1858/2015 and 1331/1975 at Joint III. Selection is
left as is so that behaviour is preserved; the fallback label keeps it honest.
It should be replaced by an explicit mother-SRO table when the user says so.

### 27.2 Captcha: what changed and why

Baseline from the 12/2025 `gui.log` (counts only): 29 OCR attempts, 8
accepted (about 28% per submitted attempt); 3 of about 11 sessions fell back
to typing after 5 failures. The old OCR read the image once with three
crude variants (fixed threshold 120), kept lowercase and digits, and
submitted whatever came back, wasting a `checkCaptcha` on every wrong guess.

New flow (`ec_captcha.py`, new `ec_captcha_ocr.py`, `ec_captcha_stats.py`):

1. **Refresh first.** Before the first solve, one extra `SimpleCaptcha` GET
   is made and discarded (what the page's refresh button does); the next
   fresh image is the one that is solved or shown. This applies in every mode,
   including the typed prompt. Test: the page-load image is never passed to
   the solver.
2. **Uppercase.** Everything is forced to capitals (`sanitize_captcha_text`,
   the OCR decode, `verify_captcha`). The typed prompt says to type capitals.
3. **Charset whitelist, A-Z.** No repo evidence exists on digits: no
   captcha image exists anywhere in the repo, `D:\Ai_legal\testing_lab`,
   `D:\Clone_testing lab\testing_lab_12nov26` or `D:\ai_legal_clean`, and the
   live log never records codes. So default is A-Z only. It widens to A-Z0-9
   when `AI_LEGAL_CAPTCHA_CHARSET=alnum` is set, or automatically as soon as
   one portal-accepted code with a digit is recorded in the local stats file.
4. **Multi-variant preprocessing** (8 variants): upscale x3 / x4; grayscale;
   channel-minimum (coloured lines drop out); median denoise; background
   flattening (divide by a morphological-close estimate); Otsu and adaptive
   Gaussian thresholds; thin-line removal (morphological opening plus one
   geodesic dilation to restore glyph corners); speck removal (connected
   components); closing; polarity normalisation; white padding; 3-channel
   output.
5. **Restricted CTC decode.** The raw RapidOCR recognition probabilities are
   decoded so that the lowercase twin and the classic confusables are merged
   into the uppercase letter (0->O, 1->I, 5->S, 8->B, 2->Z, 6->G, `|`->I)
   when the charset is letters only. Forbidden glyphs act as "no character",
   not as noise letters. Every character keeps its own confidence. If an
   installed RapidOCR does not expose its internals, the public API is used
   with the same post-filter.
6. **Consensus.** Vote the length first, then each position (confidence
   weighted) across variants.
7. **Gates.** A read is not submitted when its length is not allowed, any
   character is under 0.45, the mean is under 0.70, per-position agreement is
   under 0.5, or a lone surviving read is under 0.90. A rejected read costs
   one image GET and no `checkCaptcha`. After 8 gated rejects the confidence
   gates are relaxed (length and charset stay enforced) so the flow ends.
   Submitted attempts are still capped at 5, then the typed prompt. Length is
   4-8 by default; it is learned (>=8 accepted codes, >=85% share) or set
   with `AI_LEGAL_CAPTCHA_LENGTH`.
8. **Local stats.** `data/captcha_stats.jsonl` (gitignored; override or
   disable with `AI_LEGAL_CAPTCHA_STATS`): per attempt, fetch / solve /
   verify milliseconds, outcome, gate reason, confidences, variant counts. For
   an accepted code only its length and has-digit flag are kept. No code, no
   cookie, no CSRF. `ec_captcha_stats.summarize()` gives the rates.
9. **Opt-in labelled samples** (`AI_LEGAL_CAPTCHA_COLLECT=1`, default off):
   portal-accepted images are saved under `data/captcha_samples/<LABEL>_<hash>`
   (gitignored). `scripts/captcha_eval.py <folder>` reports gate-pass rate and
   exact-match accuracy as counts only. This is the data a later small
   template/CNN classifier would be trained on (not built; not cheap enough to
   build without real samples).

Do refreshes cost a search hit? In code, no: captcha GETs and `checkCaptcha`
are not recorded in `RequestLedger` (only session, getVillageDetails,
search, print and download are; the live ledger showed `captcha=0`).
Whether the portal counts captcha GETs on its side cannot be proven offline.
The earlier remark in this log that captcha fetches count against the budget
(around line 1072) is not what the code does.

### 27.3 Honest limits

- Real accuracy is unmeasured. No captcha sample exists offline, and the
  gate thresholds above are starting values, not tuned values.
- The gates raise the accuracy of what is SUBMITTED and spare wrong
  submissions, but cannot make the portal's own distortion readable; the
  chance a given image is solvable is what bounds it. Refreshing until the
  read is confident is the main gain: the 5 submitted tries are spent on
  reads the model is sure about.
- Expect, as a plausible range rather than a measured figure, a submit
  success rate meaningfully above the 28% baseline. Measure it from the stats
  file after a few sessions and tune `AI_LEGAL_CAPTCHA_MIN_*`.
- If real captchas contain digits, the A-Z whitelist costs those images
  until the first typed/accepted code with a digit is recorded (or alnum is
  set).
- `PROJECT_RULES_TNREGINET_360.md` says "never bypass CAPTCHA". The owner
  authorised automatic solving (t88u, pt100u) and it was already in the code;
  the typed fallback stays. This conflict is flagged for the owner.

### 27.4 Tests

New: `tests/test_captcha_accuracy.py` (uppercase, charset learning, CTC
decode, consensus, gates, preprocessing on a synthetic image, refresh-first,
reject cap, no forever-loop, stats without codes); updated Engine A order /
cascade / `fallback_resolved` tests and two planner tests. Captcha tests
use a faked recogniser and synthetic images only; no real captcha literal is
committed.

## 28. t104u: live run 1579/2021 Trichy Joint 1, stopped at the captcha (Wed 2 Dec 2026, 16:24 IST)

Authorised by the owner (t104u). PC checkout at HEAD 55037ad, fresh run
`run_20261202_162446_Doc_1579_2021_Trichy_Joint_1` (the old 154853 run was
not resumed). Command: `run_scrutiny_pipeline.py --doc 1579 --year 2021
--sro "Trichy Joint 1" --sro_id "20445:1" --no_browser --output_dir output
--fetch-mode direct`, captcha mode auto.

### 28.1 Result

Engine A never got past the portal session captcha. No deed, PDF, EC or
Engine C output was produced, so the Engine A verdict is still open. The
run was stopped at the typed-prompt fallback, which a remote shell cannot
complete (instruction: stop and report).

### 28.2 Captcha measurements (from `data/captcha_stats.jsonl`; counts only, no codes)

| | |
|---|---|
| Refresh-first | worked (one discarded image, then fresh captures) |
| Images fetched / OCR calls | 9 (plus 1 for the typed prompt) |
| Gated, not submitted | 4 (1 low_confidence, 3 wrong_length: reads of 2 to 3 chars) |
| Submitted to checkCaptcha | 5 (the cap) |
| Accepted | **0 / 5** |
| Read length of submitted reads | 5, 5, 4, 4, 4 (mean conf 0.80 to 0.91, min 0.45 to 0.78) |
| Per-attempt time | fetch 95 to 205 ms; preprocess about 50 ms; OCR about 165 ms; check about 90 ms (one 1.4 s) |
| First call | 1.65 s (cold model load) |
| Time to give up on OCR | about 5 s (16:24:50 to 16:24:54) |

### 28.3 What this says

- The gates did not stop confident-looking wrong reads: all five
  submitted reads had mean confidence 0.80+ and were rejected. High
  confidence is therefore not predictive yet.
- Read lengths sit at 2 to 5 and the length rejects are short (2 to 3).
  Under the A-Z whitelist a digit glyph is treated as "no character", so
  digit-bearing captchas come out short. This is consistent with the
  captcha containing digits (or with the model simply being weak on this
  font); it is not proof. The cheap test is to repeat with
  `AI_LEGAL_CAPTCHA_CHARSET=alnum` plus `AI_LEGAL_CAPTCHA_COLLECT=1`.
- With no labelled sample, the thresholds cannot be tuned. The first typed
  success under COLLECT=1 yields the first labelled image for
  `scripts/captcha_eval.py`.

### 28.4 Hits

The request ledger recorded nothing for 2026-12-02 (captcha GETs and
checkCaptcha POSTs are not ledgered; the session init happened before any
record). Actual portal traffic: 1 session init, 10 captcha GETs
(1 refresh, 9 fetches) + 1 for the typed prompt, 5 checkCaptcha POSTs. No
search, print or download requests. Nothing was left running.

### 28.5 Not done

Engine A verdict (chain depth, cascade_fallback use, survey/village/SRO
provenance, `fallback_resolved`), EC search, and Engine C: all pending a
solved captcha. No code was changed in this run.

## 29. t105u-t109u: captcha OCR rebuilt for the confirmed format (offline)

Supersedes parts of §27.2. The owner confirmed the format from two screenshots (the labels are not
recorded anywhere in the repo, logs or tests): **exactly 5 characters, each A-Z or 0-9; all 36 glyphs
can occur, including O/0, I/1, S/5, B/8; all letters, all digits or any mix is valid** (the
"at least one letter and one digit" rule was dropped on t108u). Look: yellow/grey page, regular thin
grey grid, thick dark characters in navy / green / maroon, slightly warped, one dark thick diagonal
strike line across the right-hand characters. The assistant that wrote this could not open the two
screenshots (private attachments), so the look above is from the owner's description only.

Why §28 failed (0/5 accepted, reads of 2-5 chars): the A-Z-only whitelist turned every digit into
"no character", digit-to-letter folding invented letters, and the grid and strike line went into the
OCR untouched.

### 29.1 Changes (`ec_captcha_ocr.py`, `ec_captcha.py` unchanged apart from what §27 did)

- Charset **A-Z0-9** by default; length **5** by default (env overrides
  `AI_LEGAL_CAPTCHA_CHARSET`, `AI_LEGAL_CAPTCHA_LENGTH`). The stats-driven
  charset/length learning is gone: the format is known.
- **No digit-to-letter folding.** Only lowercase mass is merged into its uppercase twin. O/0, I/1,
  S/5, B/8 are decided by probability at each of the 5 positions and by averaging across variants.
  (Look-alike pairs are used only to avoid cutting one blurry glyph into two segments.)
- **Grid removal is step 1 of every variant**; the raw image is never sent to the OCR.
  Character masks come from two independent views (an "ink" channel that ignores the page's weakest
  colour channel, so yellow pages work; and Lab colour distance from the median page colour), then:
  Otsu, long horizontal/vertical line removal (a line pixel is kept where a thick stroke crosses it, so
  stems crossing the grid survive), 1-2 px line opening, speck removal, closing.
- **Strike line:** a rotated 1-px line-kernel opening finds the single long thin diagonal (angle with most
  surviving pixels, at least 0.99 x image height long, at least 5:1 elongated); glyph strokes are shorter
  and are not touched. Hard-erasing it was measured as the worst option on synthetic images, so the
  variants **inpaint** it (cv2 Telea) or keep it.
- 9 variants: colour / gray characters on pure white, ink and Lab masks (strike kept), ink / Lab /
  colour inpainted (x3), ink / Lab inpainted (x4).
- **Per-position decode:** raw CTC probabilities are cut into character segments, fitted to exactly 5
  (weak noise segments dropped; one doubled-glyph run split, since CTC collapses "55"), each
  segment keeps a 36-way probability vector, vectors are averaged over variants and the best glyph at
  each position wins. An optional composition rule (`AI_LEGAL_CAPTCHA_REQUIRE_MIXED=1`, default off) uses an
  exact dynamic programme.
- Gates as before (length 5, per-char confidence, mean confidence, agreement); a gated reject
  refreshes the image and costs no portal check. Refresh-first is unchanged.
- **Debug images** (gitignored): `AI_LEGAL_CAPTCHA_DEBUG=1` writes `data/captcha_debug/grid_free_*.png`
  (the cleaned characters-only image) and `variants_*.png` (every variant) so the cleaning can be checked
  by eye. These are real captchas when run live; do not commit or share them.

### 29.2 Measured (SYNTHETIC images only; real accuracy still unmeasured)

`scripts/captcha_synth.py` draws 5-char labels in the described style (yellow/grey page, 10 px grey
grid, warped navy/green/maroon glyphs, dark diagonal strike). On the PC (RapidOCR 1.4.4, raw-CTC path
active), 60 images: **39/60 exact (65%) with gates off, 92% per character**; 49 passed the gates and 37 of
those were exactly right. About 380 ms per solve. Per-variant exact on 40 images: raw-colour 21,
ink/Lab strike kept 17, inpainted x3 25-26, inpainted x4 28-29 (hard-erased strike: 9-10, dropped).
Most remaining errors are O/0 and I/1 (and O/Q), which are close to indistinguishable in the synthetic
bold font; per-position probability and voting cannot beat a glyph the model cannot separate. Do
not read 65% as the portal figure: the real font, warp and strike differ. The old pipeline's real-portal
result was 0/5 and 28% per attempt in the earlier live logs.

### 29.3 Not done / next

- No real captcha images exist on the PC (no `data/captcha_samples`, none in run folders) and the two
  screenshots were not readable here, so nothing was evaluated on real images. If those two screenshots
  are cropped and saved as `<LABEL>_x.png` under `data/captcha_samples/` on the PC, `scripts/captcha_eval.py`
  scores them. Set `AI_LEGAL_CAPTCHA_COLLECT=1` on the next run to collect labelled images (accepted
  codes) automatically.
- Gate thresholds remain untuned until real samples exist.
- A small CNN trained on collected samples is the next step if O/0 and I/1 dominate.

## 30. t111u: live 1579/2021 Trichy Joint 1 with the rebuilt captcha OCR (Wed 2 Dec 2026, 16:57 IST)

PC `D:\ai_legal_clean` at d1ca875, run `run_20261202_165728_Doc_1579_2021_Trichy_Joint_1`, env
`AI_LEGAL_CAPTCHA_COLLECT=1`, `AI_LEGAL_CAPTCHA_DEBUG=1`, `--fetch-mode direct`, captcha auto. Started
16:57:28, pipeline finished 16:58:30 (62 s). The typed prompt was never needed. No code changed.

### 30.1 Captcha: the rebuild works on the real portal

8 captcha sessions in this run (1 Engine A root, 1 Engine A PR, 6 Engine B). All 8 were solved by OCR.

| | |
|---|---|
| Images read | 22 |
| Submitted to checkCaptcha | 13 |
| Accepted | **8** (62% per submitted attempt; was 0/5 in §28 and about 28% in the Dec-2025 log) |
| Held back by the gates (no check POST) | 9 (8 low confidence, 1 weak agreement) |
| Sessions accepted on the first submission | 5 of 8; three needed 2 submissions; one needed 4 |
| Typed fallback | 0 |
| Accepted codes | all 5 characters; **7 of 8 contained a digit** (confirms the format and that digits occur) |
| Per attempt | fetch 170 ms; solve 790 ms avg (includes the cold first call); check 104 ms |
| Accepted-read mean confidence | 0.80 to 0.94; portal-rejected reads 0.76 to 0.84 (gates still cannot tell them apart) |

`data/captcha_samples/` now holds 8 labelled images and `data/captcha_debug/` the cleaned
(grid-free) images (all gitignored; real captchas, not to be shared). Caveat: the samples are accepted
reads only, so scoring them with `scripts/captcha_eval.py` would be biased; the unbiased figure is the
per-attempt acceptance above.

### 30.2 Engine A (root + recursive PR lineage): complete

- Root 1579/2021 fetched from Trichy Joint 1 (20445:1). Chain depth 1: 1579/2021 -> **2776/1983**,
  found at the child's own office (Trichy Joint 1), triangulation 190% (parent registered at child SRO,
  survey and village match, same district, chain-of-title party continuity). Total 2 deeds.
- `engine_a_missing_documents.json`: **0 missing, 0 fallback-resolved**. The mother-SRO fallback was not
  needed (mother SRO resolves to "Trichi Joint III", 20440:1, the known quirk of §27.1).
- Surveys (verbatim, from deeds): 173/2H (root) and 173/2 (parent 2776/1983). Villages: K-Abishekapuram
  (parent deed), K.Abishekapuram (portal spelling of the same village) and Ward -AG (K.Abishekapuram)
  (root). Urban TSLR reference: ward/block TS13 on the root deed.
- Search SRO: Trichy Joint 1 / 20445:1, provenance `portal_confirmed_pr_fetch`, policy
  `current_latest_only`. The planner flags the parent's header SRO as `UNSOURCED_SRO` (blank header, CLI
  fallback), which is correct and not a blocker.
- Timing: root fetch, deed extraction and the PR hop took about 14 s (to 16:57:42).

### 30.3 Engine B (EC): not certified, stopped on the known print binding

- Plan: 5 jobs; the count-first query for the two surveys x villages ran. First contact over
  01-Jan-1975..02-Dec-2026 counted **206** (> 190 cap), so it split proportionally at 16-Dec-2000:
  **83** and **123** (4 survey items, one batch, one SRO). 83 + 123 = 206.
- Phase 2, window 1 (83 records): new session, captcha accepted, search count 83, print generated, but
  the download was an error page that says **206 records** against a window count of 83:
  `ACK_COUNT_MISMATCH` (PORTAL_ERROR_PAGE, 12,776 bytes). The window was aborted without a second
  download, marked `PORTAL_UNHEALTHY`; window 2 was not attempted. This is the "print is bound to the
  first-contact search" behaviour of §23: even a brand-new session printed the first-contact (206) query.
  Only one mismatch occurred, so the budget stop rule was not triggered, but a rerun would repeat it.
- The TSLR ward/block job (TS13) returned **nil encumbrance** for 1975-2026. Remaining jobs were not run.
- Result: **0 certified windows, 0 EC PDFs, dedup ledger 0 entries**, multi-office split n/a (single SRO).
  Coverage `INCOMPLETE [INCOMPLETE_UNRESOLVED_PARCEL]`; blockers: 2 x `EC_WINDOW_NOT_CERTIFIED`
  (PORTAL_UNHEALTHY).
- Engine C: `INCONCLUSIVE_EC_MISSING` (0 ledger records; chain INTACT on deeds only: 2776/1983 -> 1579/2021
  with the remaining-extent check WITHIN_PARENT_EXTENT, 2,340 of 18,295 sqft; active mortgages 0). This is
  the designed behaviour from §26.

### 30.4 Hits and timing

Ledger today: session 3, getVillageDetails 4, search 4, print 1, download 1 = **13**. Engine A's direct
fetches are not ledgered: about 2 sessions, 3 searches and 3 print+download pairs on top, so the true
total is roughly 24 of the ~40 allowed. Captcha image GETs and check POSTs (22 images, 13 checks, plus one
refresh per session) are not counted as hits. Time: Engine A ~14 s; EC count-first 16:58:02-16:58:15 (3 searches); first print failure
16:58:24; end 16:58:30.

### 30.5 Findings / bugs

1. The 206 total is only 16 above the 190 cap, which is exactly why the first contact could not print in
   place. Raising the cap for this property (`AI_LEGAL_EC_MAX_RECORDS`, e.g. 210) would let the first
   contact print immediately in the same session; whether the portal prints 206 records in one PDF is
   not yet proven. The 190 cap is the owner's setting, so it is not changed here.
2. Misleading log line: "Retrieved 10 official encumbrance records ..." printed after the failed print.
   It counts the first result-page rows, not a certified EC. Cosmetic.
3. Label inconsistency: `verbatim_sro_confirmed` is true for the `child_sro` tier (PR deed found at the
   child's office) while the planner marks the same SRO `UNSOURCED_SRO` (the deed header is blank). The
   office is portal-confirmed, not verbatim; the field should read "portal-confirmed fetch" there. Not
   changed in this run.
4. Console lines print twice (callback and print). Harmless.

## 31. Why the "fresh session" window print returned the 206 error page — and the print-scope fix (offline, 2 Dec 2026, Asia/Calcutta)

Owner question (t112u): session 1 counts only; after the split, one separate fresh session per EC call
(search + print); why did window 1 of the 16:57 run (83 records) still print the 206 error page? Offline
only, no portal call. Cap stays **190** (owner setting; unchanged).

### 31.1 The five checks, against the 16:57 run (`run_20261202_165728_Doc_1579_2021_Trichy_Joint_1`)

1. **Was the window session fresh?** In code, yes: `_new_cf_session()` closes the previous `requests.Session`,
   builds a brand-new one (`ECPortalClient.create_session()`, empty cookie jar, new connection pool), does a
   health GET, GETs the EC page and solves a new captcha. Nothing is shared with the count session except
   the fixed User-Agent/Accept headers. **Unproven at cookie level**: the run kept no cookie/HAR trace, so we
   cannot show the JSESSIONID changed or that no load-balancer cookie came back. (Fixed for next time, §31.4.)
2. **Login/user context?** None. Guest only: every saved result page has `loggedInGuest` true/false, never a
   user id; no login POST exists anywhere in Engine B.
3. **Order in the window session** (from the log + saved HTML): health GET → EC page → captcha refresh/OCR →
   `getVillageDetails` → ONE `searchDocYearWise` with the window dates → result page count **83**, appTransId
   `674216798` → `directPrintDwnLoad` → acknowledgement "generated successfully" → download = **12,776-byte
   error PDF "EC No Of Records:: 206"**. The print did **not** rely on server state alone: `print_meta`
   in `ec_query_plan.json` shows it sent `appTransId=674216798`, `countNoRecords=83`,
   `txt_PeriodStartDt=01-Jan-1975`, `txt_PeriodEndDt=16-Dec-2000`, template 8400004.
4. **Hidden fields/tokens reused from session 1?** No. Only constants are common (`docCreateAppId=8400001`
   on every EC search page in every run, `validVillage`, the office hdn fields). `appTransId`/`countNoRecords`
   are per-search and were the window's own (first-contact search was `674219957`/206; the print sent
   `674216798`/83). authToken/csrf came from the new session's own EC page.
5. **Versus the successful print** (mirror-manual, 1 Dec 15:45, real 61-page PDF, count 134): that was the
   session's first and only search, count ≤ cap, printed immediately. The window print here differs in only
   one relevant way — the *criteria* (SRO + villages + both survey rows) have a **full-period** count of 206.

### 31.2 Root cause (strongest explanation; part of it proven, part not)

Every failing print, in every run, cites **the full-period count of the same criteria**, not the window:

| Run | window searched (count) | print error / output |
|---|---|---|
| 13 Nov Job 05 (success) | 1975..2021 (23) | certificate with **42** rows: 19 rows dated after the window end, up to 2026 (§18/§19) |
| 30 Nov 17:37–17:46 | 83 and 123 | error pages "EC No Of Records:: **206**" (first contact 206) |
| 1 Dec 15:55 | 90 (of 606) | error page "…Records:: **606**", twice |
| 2 Dec 16:58 | 83 (of 206) | error page "…Records:: **206**" in a brand-new session |

Reading: the print/download emits **all records of the criteria (SRO + villages + survey rows) for the
full period**, ignoring the window dates in the request; when that number exceeds the portal's print limit
(somewhere between 191 and 206) it returns the "Please try after sometime EC No Of Records:: N" page with N =
the full-period count. The 13-Nov success is the proof for the *end date*: that session's own first search was
the windowed one (23), yet the certificate ran to 2026. So **the window end date is ignored by print — proven**.
That the *start* date is also ignored is consistent with every row above but **not proven** (no print with a
late start and a count ≤ cap has ever been seen).

This explains the symptom without any session story: the first contact's 206 was just the first time the
full-period number was seen. Session freshness, cookies and "first search pinning" are not needed to explain
any observation (the competing "print pinned to the first/oldest search of an IP/guest working set" idea,
§23.1, also fits the numbers and is **not ruled out** — the plan below is built to be correct under both).
The 1 Dec 12:08 prints (134 records, generic "Sorry! An error has occurred" page, 8.4 KB) are a different,
transient portal error, not this one.

So the date-split design cannot work for this property: splitting 1975..2026 into 83 + 123 shrinks the
*count* but not the *print*, which is 206 every time. "Fresh session per call" was correctly implemented and is
not the bug; the planning assumption (a smaller window gives a smaller print) is.

### 31.3 Fix (offline; cap not raised)

* **Print scope = full period** (`AI_LEGAL_EC_PRINT_SCOPE`, default `full_period`; `window` restores the old
  behaviour for a future proof that the portal honours windows). An over-cap query is split by **verbatim
  survey row** (never an invented row; village spellings stay together), not by date. A single row that is
  still > cap becomes a visible `OVERFLOW_AT_MIN_SPAN` hole with a "needs another criterion split" reason; no
  date probes are burned on it.
* **Rows first** (`AI_LEGAL_EC_ROWS_FIRST`, default on, only when > 1 survey row): the combined full-range
  (usually over-cap) count is **skipped**. Each row is counted over the full period; the first row is the
  optimistic first contact (printed immediately in its own fresh session if ≤ cap); later rows are counted in
  a count session and printed in **one fresh session each** (new `requests.Session`, one search, print). The
  first search of the day is therefore never an over-cap search, and no over-cap transaction exists that
  could be the "oldest/first search" under the competing hypothesis.
* **Latent bug fixed**: the old survey-row split (`_split_surveys`) never told the portal transport which rows
  to search — `search_fn` got no `surveys` argument — so both halves would have re-searched the full set.
  The runner now passes `surveys` for strict-subset leaves and the orchestrator builds the portal items from
  it. Row leaves share the same dates, so their PDF file names (`..._R<hash>_...`), window-cache keys, resume
  keys (`done`, `_prev_split`) now include the survey rows; previously one row leaf could overwrite or stand
  in for another.
* **Print-scope detection** for the legacy `window` mode: when a print fails citing a record count > cap while
  the window counted ≤ cap, the window gets `PRINT_SCOPE_FULL_PERIOD` (reason + warning) and the remaining
  windows of that query are skipped with no hits spent.
* **Session freshness trace** (`ec_session_trace.jsonl` in the run folder + a console line per session):
  cookie **names** only, count of cookies before init, a short one-way hash of JSESSIONID and whether it is
  new in this run. Never values. This settles check 1 on the next live run.
* Tests: `tests/test_ec_print_scope.py` (10 tests; fake portal models print = full period) and conftest
  keeps legacy tests in `window` mode. Full suite **373 passed** (was 363).

### 31.4 Run plan and hit estimate (no live run done; waiting for the owner's go)

1579/2021 Trichy Joint 1 with the two verbatim rows (173/2H, 173/2; full period 206 in total, 83 + 123 by the
16:58 window counts — the per-row full-period counts are not known yet):

* Engine B, expected path: village-matching session (session + getVillageDetails = 2) → row 1 first contact in
  a fresh session (session, getVillageDetails, search, print, download = 5) → row 2 count (session,
  getVillageDetails, search = 3) → row 2 print in a fresh session (5) ≈ **15 ledger hits**; TSLR job ≈ 3–5;
  Engine A fetches (not ledgered) ≈ 6–10. Total ≈ **25–30 of ~40** allowed today, captcha GETs not counted.
* If a row is itself > 190: it is counted (3 hits) and recorded as a hole, nothing more is spent on it.
* Stop rules unchanged: stop on a second `ACK_COUNT_MISMATCH`/error PDF; ledger budget 100.
* What the run will teach us either way: if row 2's print (fresh session) returns an error that cites 206 or
  row 1's count, the print is bound to something other than the criteria it just searched (the competing
  hypothesis) and the next step is a wait-for-fresh-day / criteria experiment, not another code change; if both
  rows print with their own counts, print-scope = full period is confirmed and the 61-page style certificates
  are obtainable per row.
* Optional cheap discriminator (≈5 hits, only on request): a fresh session, search 17-Dec-2000..today (123, end
  = today so the end-date issue is moot) and print — a 123-entry PDF means the start date is honoured; the
  206 error page means both dates are ignored.

### 31.5 Not changed / open

* Village-spelling split (K.Abishekapuram / Ward -AG variants) as a further criterion split is not implemented;
  only survey rows split.
* Cosmetic items from §30.5 (misleading "Retrieved 10 official records" line, label inconsistency, double
  console lines) are still open.

## 32. Start-date probe — 17-Dec-2000 .. 02-Dec-2026, both survey rows, one fresh session (live, 2 Dec 2026, 17:25 IST)

Approved by the user (t112s444). Offline diagnosis in §31 left the start date unproven. This was the cheap discriminator only: one fresh session, both verbatim rows together (173/2 and 173/2H), villages as the 16:57 run, Trichy Joint 1 (`20445:1`), search 17-Dec-2000 .. today (02-Dec-2026), then print/download in that same session. The full pipeline and the survey-row split were not run. The 190 cap was not raised. No captcha values or cookie values are recorded here.

Output folder (Asia/Calcutta): `D:\ai_legal_clean\output\start_date_probe_20261202_172501`

### 32.1 What ran

- Brand-new `requests.Session` (empty jar). Health GET on that session, then `init_ec_session`, captcha OCR (accepted on submitted attempt 2/5 after one gated reject; no typed prompt), `match_villages_with_dual_registry`, official `getVillageDetails`, one `searchDocYearWise`, then `directPrintDwnLoad` + download. `print_attempts=1` (no retry).
- Matched villages (same ids as 16:57): K-Abishekapuram (`17908`), Ward -AG (K.Abishekapuram) (`700545855`). Deed string `K.Abishekapuram` collapsed to the first option, as before. Four search items (2 villages × 2 rows).
- Session trace (`ec_session_trace.jsonl`, cookie names + optional JSESSIONID hash only):

| seq | step (IST) | cookies | names | jsid_hash |
|---:|---|---:|---|---|
| 1 | create_session 17:25:01 | 0 | (none) | — |
| 2 | after_health_get 17:25:03 | 1 | `PORTALJSESSIONID` | — |
| 3 | after_init_ec_session 17:25:06 | 1 | `PORTALJSESSIONID` | — |
| 4 | after_search_or_print 17:25:11 | 1 | `PORTALJSESSIONID` | — |

The jar started empty. The portal set a single cookie, `PORTALJSESSIONID`, on the health GET; it stayed the only cookie through print. No `JSESSIONID`, and no load-balancer / login cookies (`ROUTEID`, `BIGip`, `TS*`, `AWSALB`). The current fingerprint helper only hashes a cookie named `JSESSIONID`, so `jsid_hash` is null and cannot be compared with an earlier run (no prior trace existed anyway; this is the first). Freshness is shown by the empty jar at create, a new process, and a single session cookie with no other names.

### 32.2 Result

- **Search `countNoRecords`: 123** (count field present). This is the same late-window count as the 16:58 Phase-1 leaf for 17-Dec-2000 .. 02-Dec-2026. **The search honours the start date.**
- Print payload: window dates `17-Dec-2000` .. `02-Dec-2026`, `countNoRecords=123`, new `appTransId=674262073` (usable), template 8400004. Acknowledgement phrase present; the generate page itself had no record count (`ack_record_count` null).
- Download: **not a certificate**. 12,776-byte, 1-page error PDF, `PORTAL_ERROR_PAGE`, text **“EC No Of Records:: 206”**, classified `ACK_COUNT_MISMATCH` against the window count 123. Saved under the probe folder `rejected/`. No second download.

### 32.3 Hits

Ledger 2 Dec 2026 (Asia/Calcutta), `output/ec_request_ledger.json`: **13 → 18** (+5). This probe: session 1, getVillageDetails 1, search 1, print 1, download 1. Captcha image GETs/checks and the village-combo lookup are not ledgered. Health GET is not ledgered. Remaining **82 / 100**. Wall time 17:25:01–17:25:11 IST.

### 32.4 Conclusion and recommended split

**Print does not honour the start date.** Search of a late window returns 123; printing that search, in the same brand-new session, tries to emit **206** — the full-period count of these criteria (SRO + the two villages + both survey rows). Together with Job 05 (§18: a 23-count 1975–2021 search printed 42 rows running to 2026, so the *end* date is ignored) this is enough to treat print scope as the **full period**. A date split cannot shrink a print for this property.

Residual caveat, stated so it is not over-claimed: this machine already had a 206 first-contact search for the same criteria earlier today (16:58). A “print is pinned to the first/oldest same-day transaction” story would also return 206 here. Job 05 already showed a window-ignoring *certificate* without an over-cap prior search, so the unifying explanation remains “print emits the full period.” A first-probe-of-the-day on a later date could close the residual point; it is not required to choose the split design.

**Recommended design (already in `491998f`, cap stays 190):** do not date-split this query. Split by verbatim survey row (173/2H and 173/2 separately) so each print’s *full-period* count can fall under the cap (83 and 123 if those leaf counts hold per row). Rows-first: skip the combined over-cap count; print each row immediately in its own fresh session. A single row that is itself > 190 is a visible hole, not a date split. The next useful live run, when the owner says go, is that per-row plan (§31.4), preferably as the first Engine B searches of that portal day.

No code change in this section (log only). The fingerprint helper should also recognise `PORTALJSESSIONID` if a later change is wanted; not done here.

## 33. Official TNREGINET Android app — public OSINT only (2 Dec 2026, 17:42 IST)

Offline / web research only. No live portal calls, no app traffic, and no APK
download (including from unofficial stores). This section records what is
publicly published about the official mobile app, so a later HTTP Toolkit
capture (owner-operated, on the owner's device) can be compared against a
clean baseline. No tokens, cookies, device identifiers, OTPs, phone numbers,
or captcha values belong in this log or in any commit.

Trigger: the owner (t114u, t116u) reported that the TNREGINET Android app
can generate both a document and an EC without a captcha, is public and
free, and does not require a login. That is an owner observation from using
the app, not a claim printed on the store listing.

### 33.1 Identity (from the Google Play listing, fetched 2 Dec 2026)

| Field | Value | Source |
|---|---|---|
| App name | TNREGINET | [Play Store](https://play.google.com/store/apps/details?id=com.tnreginet.tnigrs) |
| Package / application id | `com.tnreginet.tnigrs` | Play Store `id=` parameter; confirmed on the listing |
| Developer | Tamilnadu Registration Department | Play Store |
| Category on Play | Government (listing also grouped under Everyone) | Play Store, 2 Dec 2026 |
| Version name | 1.3 | Play Store; chrome-stats / other aggregators agree |
| Last updated | 6 Mar 2026 (Play Store wording: "Updated on 6 Mar 2026") | Play Store. chrome-stats says 2026-03-06 |
| Installs | "1L+" (100,000+) on Play | Play Store. chrome-stats reported 404,324 downloads as of 2026-12-02 — an aggregator figure, not an official count |
| First published | 8 May 2023 | chrome-stats / Peekly (aggregators, not independently verified on Play's "Released" field) |
| Support email | `igrchennai2@gmail.com` | Play Store "App support" |
| Developer address | Office of the Inspector General of Registration, 100 Santhome High Road, Chennai-28 / 600028, Tamil Nadu, India | Play Store |
| Support phone on Play | +91 88606 24166 | Play Store. The official website also lists 044-24640160 for the IGR office; these are public contact numbers, not used here |

Version-code conflict in aggregators, not resolved from the Play page text:
chrome-stats listed version code **40** and size **11.87 MB** (data ingested
2026-12-02); an older APKCombo snippet listed version 1.3 (**37**) and an
update around 1 Mar 2026. Treat Play as authoritative for the name, version
**1.3**, and 6 Mar 2026 update. Do not take a version code from this log
until the installed app's Settings / Play Store listing is read on the
device, or a later public source agrees.

Published permissions (chrome-stats, "Source: Google Play Store"; may be
incomplete):

- `android.permission.INTERNET`
- `android.permission.ACCESS_NETWORK_STATE`
- `android.permission.READ_EXTERNAL_STORAGE`
- `android.permission.WRITE_EXTERNAL_STORAGE`
- `android.permission.VIBRATE`
- `com.tnreginet.tnigrs.DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION`

Play Data safety (developer-declared, fetched from
`https://play.google.com/store/apps/datasafety?id=com.tnreginet.tnigrs`):

- Collects **Device or other IDs** (purpose: app functionality).
- Shares **Device or other IDs** with third parties (purpose: app functionality).
- Security practices declaration: **"Data isn’t encrypted" / "Your data isn’t transferred over a secure connection."**
- "Data can’t be deleted."

The encryption declaration is **self-reported on the Data safety form** and
is often filled in incorrectly. It is a reason to look carefully at the
scheme (HTTP vs HTTPS) in a later HAR, not a proven fact that the API is
plaintext. Device IDs appearing in requests would match this form and
**must be stripped** before a HAR is stored or committed (see
`captures/README.md`).

Store features listed on Play (paraphrase, not a full paste): Encumbrance
Certificate (EC) search and view; guideline-value search by street or
survey; searches for marriage, society, partnership firm, chit funds,
document writers, and stamp vendors; jurisdiction locator for the
Sub-Registrar Office; document-status tracking by temporary id, document
number, or pending number; a building-valuation calculator. English and
Tamil. "How to get started" says: download the app, pick a service (EC
search, guideline value, etc.), enter district / sub-registrar / survey
number, and view or download on the device. The listing does **not**
state "no login" or "no captcha."

### 33.2 iOS counterpart (public, for comparison only)

An official iOS app exists: [TNREGINET on the App Store](https://apps.apple.com/us/app/tnreginet/id6446497477),
Apple id `6446497477`. Seller: The Inspector General of Registration.
Developer name: Tamilnadu Registration Department. Listed as free, 4+,
Finance, 56 MB, requires iOS 15.6 or later. The fetched page listed
version **1.3.10** (version history also has 1.0 on 9 May 2023, 1.1 on
9 Jun 2023, 1.2 on 21 Jul 2023, 1.3 on 6 Jan, 1.3.10 on 11 Feb; the later
two dates did not show a year on the fetched page).

The iOS description additionally names **Certified Copies** ("view and
request certified copies of registered documents"), a stamp-duty and fee
calculator, and document-status tracking. The iOS privacy nutrition label
says **"Data Not Collected,"** which **conflicts** with the Android Data
safety form (device IDs collected and shared). Record the conflict; do
not assume either form is complete. This research did not cover an iOS
capture.

### 33.3 Official website and published API surface

- Official portal: `https://www.tnreginet.gov.in/` and
  `https://tnreginet.gov.in/portal/`. The homepage fetched on 2 Dec 2026
  is maintained by Tata Consultancy Services Limited (footer). A web
  search of `site:tnreginet.gov.in` for the Android app / Play Store /
  TNIGRS did not return a dedicated official app page.
- A legal / privacy page exists on the portal
  (`actionVal=openLegalInformation`); it was not re-fetched in this
  pass (no live portal session). The Play Store already names the IGR
  office as the privacy contact.
- Helpdesk email published on the homepage uses the domain
  `tnreginet.net` (written there as `helpdesk[at]tnreginet[dot]net`).
  That is an **email domain**, not evidence of an API host.
- **No official public API documentation** was found for mobile EC or
  document endpoints: no OpenAPI/Swagger, no published base URL, no
  government developer portal describing JSON routes, and no official
  "mobile API" guide.

Known **website** hosts and paths already documented in earlier sections
of this log (the desktop portal, not confirmed as the app's backend):

- `tnreginet.gov.in` / `www.tnreginet.gov.in`
- Portal paths under `/portal/` (for example `web`, `webHP`, search and
  print actions such as `directPrintDwnLoad`, `countNoRecords`). Those
  remain website findings. Whether the Android app reuses them, or talks
  to a different host or a different print/count contract, is **unknown
  until a sanitized HAR arrives**.

### 33.4 Reverse-engineering writeups, VirusTotal, APK notes

Searches on 2 Dec 2026 for `com.tnreginet.tnigrs` / `tnigrs` together
with API, base URL, Retrofit, certificate pinning, and GitHub terms
found **no public write-up** that lists the app's API hosts, request
paths, or pinning configuration.

- VirusTotal's public search page for `com.tnreginet.tnigrs` did not
  return a usable file / behaviour report or contacted-domain list in
  this unauthenticated fetch. No APK was submitted or downloaded. No
  contacted-host inventory can be quoted from VT in this section.
- APKPure did not appear in the search results as a usable metadata
  page. An APKCombo URL returned 404 when fetched. Unofficial APK
  stores were not used as a download source.
- No DEX/string dump, network-security-config extract, or certificate-
  pin list is in this repository, and none was created here.

A 2025 Medium post about exposed credentials on `tnreginet.gov.in`
(website URLs, not the Android app) exists. **Do not copy, store, or
reuse any credentials or URL-embedded secrets from that article.** It
is mentioned only so a later reviewer does not treat it as an app-API
write-up.

Third-party commercial wrappers (for example a paid "Encumbrance
Certificate API for Tamil Nadu" on a private real-estate site) are
**not** official Registration Department APIs and are out of scope for
Engine A / Engine B.

### 33.5 What is still unknown (must come from a capture, not from guessing)

- The app's actual base URL(s) and path layout (same `/portal/` as the
  website, a mobile-specific host, or both).
- Whether document-wise and EC-wise calls are JSON, form posts, or PDF
  streams; whether a record-count / print split exists; whether print
  honours date windows (the website print does not — §32).
- Whether a captcha, OTP, or hidden login is used on some flows even if
  the owner did not see one on the flows they tried.
- Certificate pinning / user-CA trust (this decides whether USB + user
  CA is enough, or whether an emulator / system CA / Frida intercept is
  needed).
- Daily hit limits and whether they share the website's ~100-request
  budget.
- Exact request fields for SRO, village, survey, dates, and document
  number / year.

Do not invent survey numbers, villages, offices, or hosts. Do not call
any live endpoint from this box or from CI.

### 33.6 Capture plan and docs added in this change

A drop folder and sanitization checklist were added at
`captures/README.md` (raw HARs gitignored). The older browser-HAR
folder `_capture/` is unchanged and now points at the new folder for
mobile captures. The existing sanitizer is
`engines/engine_b/ec_har_sanitize.py`; it already redacts cookies,
Authorization, CSRF, captcha, session, password, and `otp` keys. It
does **not** yet name typical mobile keys (`deviceId`, `android_id`,
IMEI, advertising ids, `mobileNo`, and similar). Extending it is a
first code step once a raw HAR is on the PC, before any file is copied
into git.

HTTP Toolkit steps (Windows PC + Android phone over USB), taken from
the official docs at `https://httptoolkit.com/docs/guides/android/` and
`https://httptoolkit.com/docs/reference/intercept-page/`, are written
out in `captures/README.md`. Preferred intercept: **"Android device
connected via ADB"**. Fallback if HTTPS from this third-party app is
opaque: official Android emulator or a rooted device (temporary system
CA), then the experimental **"Android app via Frida"** option, which
requires a rooted device on ADB and is designed to defeat most
certificate pinning. Install the TNREGINET app only from Google Play,
and confirm the package is `com.tnreginet.tnigrs` and the developer is
Tamilnadu Registration Department, before capturing.

Suggested first capture (owner-operated, when they are ready; not run
in this section): one **document** search and one **EC** search for a
known property (1579/2021, Trichy Joint 1, is the standing example),
through to the PDF if the app offers a download, with HTTP Toolkit
"Preserve" / export as HAR into `D:\ai_legal_clean\captures\raw\`.

### 33.7 Next code steps (only after a sanitized HAR is in hand)

1. Sanitize the raw HAR on the PC with the existing tool, then extend
   the sanitizer for any new secret key or header names actually seen
   (device ids, phone numbers, OTPs). Re-run. Keep the raw file local
   and gitignored.
2. Hand-write a hosts-and-paths inventory in a short markdown note
   (method, host, path pattern, whether a captcha or session header
   appeared, whether a PDF came back). No header values, cookies, or
   identifiers in that note.
3. Compare the app's EC count / print / date-window behaviour with the
   website findings in §31–§32. The open question is whether the app
   can return a certified EC for a window or a survey set whose
   full-period website print exceeds 190 records.
4. If the contract is clear and stays inside the public, no-login
   flows the owner described, add a small Python client and use it as
   the first path for Engine A (document) and Engine B (EC), with the
   existing website client as fallback. Reuse the same verbatim
   survey / village / SRO rules, dedupe, count checks, and the daily
   hit ledger.
5. Do not ship the client until the sanitizer covers the new secret
   names and a dry run on the owner's device has been approved.

No portal or app traffic was generated for this section. No commit
contains an APK, a HAR, or a secret.

## 34. Website vs app calling — desktop status, no pinning bypass (2 Dec 2026, 18:35 IST)

Owner (t128u, t129u) asked only to compare how the public website and the
official TNREGINET app call the same public EC / document data. Officials
told the owner that companies use the app for this public check. This
section is a status and comparison note. No Frida, no SSL unpinning, and
no certificate-pinning bypass were used. No APK was pulled, installed, or
committed. No live portal or app API calls were made in this pass.

### 34.1 Desktop inventory (DESKTOP-CDU07D5, checked 18:29 IST)

- `D:\Android` is present (SDK, JDK 17, AVD, tmp). Marker
  `D:\Android\DO_NOT_DELETE.txt` is dated 18:22 IST. Nothing from this
  setup was left on C:.
- AVD `TN_API34_GAPIS` (Android 14 / API 34, Google APIs x86_64, Pixel 6
  profile, `PlayStore.enabled = no`) was **still running** at the check:
  `emulator.exe` started 18:19:59 IST, `qemu-system-x86_64`, `adb`
  `emulator-5554`. Boot completed. `adb` on the emulator is root, so a
  later HTTP Toolkit "Android device via ADB" intercept can install a
  **system CA** on this virtual phone without Frida.
- The official app `com.tnreginet.tnigrs` is **not** installed on the
  emulator. `D:\Android\apps\tnreginet` is an empty folder. The only
  system image on disk is `android-34;google_apis;x86_64` — there is
  **no Google Play image**, so the official app cannot be installed from
  Play Store on this AVD as it stands.
- HTTP Toolkit is installed at `D:\tools\HTTPToolkit` (`HTTP Toolkit.exe`).
  It was **not running** at 18:29 IST.
- The Moto Edge 60 Pro was still visible to `adb` (`ZA2235NDT6`) with
  `com.tnreginet.tnigrs` installed. Do not start Intercept against the
  phone; that would put a user CA back on it.

### 34.2 What the phone capture already showed (earlier today)

A USB + HTTP Toolkit "Android device via ADB" session on the physical
phone did not decrypt, and almost did not see, app traffic. The View
list had a single HTTP Toolkit `/config` row, then no `tnreginet`
rows after a repeat with the app force-closed and reopened. No HAR was
saved; `captures/raw/` is still empty. That is consistent with the app
ignoring a **user** CA (common on current Android, and possible
pinning). It is **not** a completed app-API inventory. Plaintext
(non-TLS) app traffic also did not appear in that View list.

### 34.3 Website calling (from this repo; not from a new live session)

Host: `https://tnreginet.gov.in` (also `www.tnreginet.gov.in`). All
engine traffic goes through `/portal/webHP` with
`requestType=ApplicationRH`, plus `/portal/SimpleCaptcha`. CSRF and a
session cookie are required. Document and EC searches use a captcha
(`checkCaptcha`). Published daily portal cap is "Maximum Limit of 100
request".

Document (Engine A):

- Open page: `actionVal=openDocumentSearch` (`screenId=8400001`,
  `menuCode=8400008`)
- Search: `actionVal=searchDocPropertyDtls` (Book 1, then Book 4
  fallback)
- Official PDF: `actionVal=directPrintDwnLoad` (`screenId=700786`,
  `tmpltMstID=8400004`)

EC (Engine B):

- Open page: `actionVal=openEncumbranceCertSearch`
- Village prelude: `actionVal=getVillageDetails`
- Search: `actionVal=searchDocYearWise` (or `searchWardBlockDetails`)
- Count field: `countNoRecords`. A window is printed only when the
  count is <= 190
- Print: same `directPrintDwnLoad` / `700786` / `8400004` as above

Proven on the website (log section 32): print ignores the search date
window and emits the full-period criteria. Date-splitting cannot shrink
the printed EC.

No official public mobile API document was found (log section 33).

### 34.4 App calling (still unknown at the wire)

From the Play listing and the owner's use of the app (log section 33):
package `com.tnreginet.tnigrs`, developer Tamilnadu Registration
Department, public EC and document flows, owner-reported no login and
no captcha. Play Data safety self-reports collection of device IDs and
"data isn't encrypted"; that form is often filled in incorrectly and
is only a reason to inspect the URL scheme in a later HAR, not proof of
plaintext. The app's hosts, paths, count/print contract, and whether
it shares the website's 190-record print bind or 100-request budget
are **still unknown**.

### 34.5 Allowed next capture (no Frida)

Preferred path: on the **emulator only**, HTTP Toolkit "Android device
via ADB" (system CA, no Frida option). That can only be tried after the
official app is on a Play Store-enabled AVD (new image
`android-34;google_apis_playstore;x86_64` under `D:\Android\Sdk`, then
install TNREGINET from Play). If View then shows decrypted app
requests, export a HAR to `captures/raw/` and sanitize it. If the app
still fails or stays opaque, stop — that would mean pinning or another
block, and we will not bypass it.

Fallback: a Chrome HAR of the public website (F12, Network, Preserve
log) plus any plaintext or already-visible app rows, compared against
section 34.3. No APK pull for reverse-engineering.

## 35. Play Store virtual phone on D, prepared for a normal capture (2 Dec 2026, 18:45 IST)

No Frida, no SSL unpinning, no pinning bypass, no APK pulled, no phone intercept, no live portal calls.

- Installed `system-images;android-34;google_apis_playstore;x86_64` into `D:\Android\Sdk` (sdkmanager, temp in `D:\Android\tmp`, log `D:\Android\tmp\play_image_install.log`).
- Created AVD `TN_API34_PLAY` in `D:\Android\avd` (Pixel 6, 3 GB RAM, 8 GB data, `PlayStore.enabled=yes`). `ANDROID_USER_HOME` / `ANDROID_AVD_HOME` / `TEMP` pointed at D for the work.
- The old non-Play AVD `TN_API34_GAPIS` was no longer running when I went to stop it. It was left in place, not deleted.
- `TN_API34_PLAY` booted visibly at `emulator-5554` (WHPX), `com.android.vending` and `com.google.android.gms` present. Build is `user` / `release-keys`; `adb root` is refused ("adbd cannot run as root in production builds").
- Consequence: HTTP Toolkit cannot install a SYSTEM CA on this image, only a user CA. Apps that ignore user CAs (the usual case on Android 7+), or that pin, will show no decrypted rows — the same result as on the Moto. If that happens it is a stop condition, not something to bypass.
- HTTP Toolkit launched from `D:\tools\HTTPToolkit\HTTP Toolkit.exe`. Intercept was NOT started. The Moto is still plugged in and visible to adb (`ZA2235NDT6`); it must be unplugged (or not chosen) before Intercept.

## 36. Emulator built-in packet capture (no HTTP Toolkit) — session opened (2 Dec 2026, 18:43 IST)

Owner (t130u, t131u) asked to watch the official app's calling method from the
Play Store emulator, without HTTP Toolkit. HTTP Toolkit was closed and is
not used. No Frida, no SSL unpinning, no certificate injection, and no
pinning bypass. No live website portal calls were made.

- AVD `TN_API34_PLAY` was restarted visibly with the emulator's own
  `-tcpdump` flag. Packet file (gitignored, not to be committed):
  `D:\ai_legal_clean\captures\raw\tnreginet_app_20261202_184219.pcap`.
- Host DNS was left as the default (no `-dns-server` override), so the
  pcap will show the emulator's real DNS queries.
- A short connectivity check (three ICMP pings to `8.8.8.8` from the
  emulator at 18:43 IST) confirmed the pcap was writing (file grew from
  a 24-byte header to about 15 KB). Those pings are setup traffic, not
  app traffic, and should be ignored in the later analysis.
- Play Store (`com.android.vending`) is present. Official TNREGINET is
  not installed yet. Capture is running and waiting for the owner to
  sign in to Play, install `com.tnreginet.tnigrs` from Play (developer
  Tamilnadu Registration Department), and do the EC and document
  searches listed in the user taps.
- The Moto remains visible to adb if still plugged in. It is not being
  intercepted. The pcap records only the emulator's virtual network.
- Analysis of DNS, TLS SNI, IPs, ports, HTTP vs HTTPS, and any plaintext
  paths will be written in a follow-up to this section after the owner
  says the searches are done. The emulator should stay running until
  then so the pcap is flushed completely.

### 36.2 Owner said done (t133u) — passive pcap read (2 Dec 2026, 18:54 IST)

The live file `D:\ai_legal_clean\captures\raw\tnreginet_app_20261202_184219.pcap`
was checked first at 18:54:01 IST: **34,465 bytes**, last written **18:51:40
IST**. It had been about 34,339 bytes since ~18:47, then grew by only 126
bytes to 18:51:40, and did not grow after that even though the emulator was
still running and the owner had already used the app. The file is gitignored
(`captures/raw/`) and was not staged or committed. A working copy was read
from `D:\Android\tmp\` only.

Pcap timestamps in the file are 5 hours 30 minutes behind the host clock
(a Windows emulator quirk: `mktime(gmtime())`-style). After correcting to
Asia/Calcutta they line up with the file mtime and the boot time (first
packet 18:43:08 IST, last packet 18:51:39 IST).

**What the 131 packets actually contain (no TLS decryption):**

- Interface captured: the legacy slirp network `10.0.2.15` talking to the
  emulator DNS `10.0.2.3`, plus IPv6 link-local and mDNS. Snaplen 65536,
  Ethernet, 34,465 bytes total, 510 seconds of *file* span but almost all
  bytes are in the first two minutes.
- Per minute (IST): 18:43 = 117 packets / 26,803 bytes; 18:44 = 9 / 3,608;
  18:45 = 3 / 1,714; 18:47 = 1 / 110; 18:51 = 1 / 110. The last two packets
  are IPv6 router advertisements only.
- DNS (4 queries, 4 answers), all at 18:43:09 IST, all to `10.0.2.3`:
  `connectivitycheck.gstatic.com` A/AAAA and `www.google.com` A/AAAA.
- TLS SNI (one ClientHello, not decrypted): `www.google.com` on
  `142.251.156.119:443`.
- Plaintext HTTP (paths and param names only; no values): one
  `GET /generate_204` to `connectivitycheck.gstatic.com` on
  `142.251.150.120:80`, response `204`. No query parameters.
- Also: repeated TCP SYNs from `10.0.2.15` to `10.0.2.3:853` (DNS-over-TLS
  to the emulator resolver, retries, no useful payload); IPv6 ICMP and
  mDNS (UDP 5353). A successful guest ping to `8.8.8.8` done as a write
  check at 18:43 IST is **not** in this pcap.
- Keyword search of DNS/SNI/Host: **no** `tnreginet`, `tnigrs`, `gov.in`,
  `portal`, `webhp`, or `nic.in`. Public IPs seen are only the two Google
  addresses above (plus Google A/AAAA answers that were not then contacted
  on this interface).

**Comparison with the website:** none is possible from this file. The
website client uses `https://tnreginet.gov.in/portal/webHP` and
`/portal/SimpleCaptcha` (log §34.3). Those hosts and paths do not appear
here. This is not evidence that the app uses a different API; the capture
did not see the app's traffic.

**Why the app session is missing:** `-tcpdump` is attached to the legacy
10.0.2.x user-mode (slirp) path. This AVD's guest internet goes through
**netsim Wi-Fi** (the boot log already said "Successfully initialized
netsim WiFi"). Play Store installed the official app at 18:50:47 IST
(multi-megabyte download) and the app wrote a PDF at 18:53 IST, but the
pcap barely moved and has no Play or TNREGINET hosts. The file did not
simply fail to flush: after 18:45 IST it only recorded two 110-byte IPv6
RAs. So the app's calling method is still unknown at the wire.

**Harmless adb (no root, no APK pull), device times as shown:**

- Package `com.tnreginet.tnigrs` is installed. `versionName=1.3`,
  `versionCode=40`, `minSdk=32`, `targetSdk=36`, installer
  `com.android.vending` (Play Store). `firstInstallTime` /
  `lastUpdateTime` = 2026-12-02 18:50:47.
- Requested permissions match the Play listing (INTERNET, VIBRATE,
  ACCESS_NETWORK_STATE, READ/WRITE_EXTERNAL_STORAGE). Runtime storage
  permission was not granted, which is why nothing landed in Download.
- The app is a WebView / Cordova-style package (`MainActivity`;
  `io.github.pwlin.cordova.plugins.fileopener2.FileProvider`; it has
  interacted with `com.google.android.webview`). That is an architecture
  clue only, not a host or path.
- Shared storage `Download/` is empty. App-private
  `.../Android/data/com.tnreginet.tnigrs/files/` is empty.
  `.../cache/temp.pdf` exists, **461,319 bytes**, mtime **18:53 IST**.
  The file was not opened or copied; name, size and time only. That
  timestamp is after the pcap's last packet, which fits "the EC ran, but
  not on the interface `-tcpdump` was watching".

**Proposed next capture (not run in this section):** do not use HTTP
Toolkit, Frida, a user or system CA, or any TLS decrypt. Keep the pcap
on D and gitignored. A host-side capture of the traffic that already
leaves `qemu-system-x86_64.exe` on Windows will see DNS and TLS SNI
regardless of netsim vs slirp, without touching the guest:

1. Unplug the Moto so the trace is only the emulator.
2. In an elevated Command Prompt, write under D only, for example:
   `pktmon filter add -p 53`, `pktmon filter add -p 443`, then
   `pktmon start --capture --pkt-size 256 --file-name D:\ai_legal_clean\captures\raw\emu_host.etl`.
   A 256-byte snapshot is enough for DNS names and TLS SNI and avoids
   storing application payload values.
3. Repeat the same official-app EC and document steps on `TN_API34_PLAY`.
4. `pktmon stop`, then
   `pktmon pcapng D:\ai_legal_clean\captures\raw\emu_host.etl -o D:\ai_legal_clean\captures\raw\emu_host.pcapng`.
5. The same passive read as above (DNS, SNI, IPs, ports, plaintext
   paths/param names only). If SNI shows `tnreginet.gov.in` (or another
   host) we can compare it with `/portal/webHP`; HTTPS paths inside TLS
   will still not be visible, and we will not decrypt them.

A guest-side fallback, also not run here, would be to try to put the
AVD's internet onto the slirp path that `-tcpdump` already records.
That is less reliable on API 34 + netsim Wi-Fi than a host pktmon, and
it is not required if the host trace works. No website live calls were
made for this comparison.

## 37. Host pktmon capture — official app called tnreginet.gov.in (2 Dec 2026, 19:03 IST)

Owner (t134u) said the EC in the official app (and possibly document
1579/2021) was done. The approved host-side pktmon capture was stopped
at 19:03:33 IST, converted on D, and read passively. No HTTP Toolkit,
no certificate, no Frida, and no TLS decryption. Capture files stay
gitignored under `captures/raw/` and were not staged or committed.

### 37.1 Capture mechanics

- Started 18:59:48 IST, stopped 19:03:33 IST (Asia/Calcutta). Duration
  224 seconds. Filters: ports 53, 80, 443. Snapshot 256 bytes, NICs
  only. 0 events lost, 0 drops.
- Final counters (Intel Wi-Fi 6 AX101): Rx 7,728 packets / 4,617,311
  bytes, Tx 4,966 / 1,216,939.
- Files: `D:\ai_legal_clean\captures\raw\emu_host_20261202_185943.etl`
  (1,278,488 bytes after flush) and
  `...emu_host_20261202_185943.pcapng` (1,865,152 bytes, 11,305
  packets). Converted with `pktmon pcapng`.
- Pcapng timestamps matched the host clock (18:59:48.690–19:03:33.068
  IST). Frames are 802.11 + LLC SNAP + IPv4, all NAT'd as
  `192.168.1.4`, so emulator vs PC process cannot be split by source
  IP. Separation is by DNS name, TLS SNI, and timing.
- The 256-byte snapshot truncated large ClientHellos (one TNREGINET
  hello was 589 bytes on the wire, 256 captured). The SNI still sat
  early enough to read.

A connectivity check (`dns.google` / `www.example.com`) at 19:00:14 IST
is setup traffic, not app traffic.

### 37.2 What the official-app session called

In the window after the capture was reported live (19:00:20–19:03:33
IST), one new HTTPS connection stood out:

- TLS SNI **`tnreginet.gov.in`** (not `www.tnreginet.gov.in`).
- Destination **`103.59.65.24:443`**. TCP SYN at **19:00:51.769 IST**,
  ClientHello SNI at **19:00:51.856 IST**, last packet to that IP at
  **19:03:00.690 IST**. One connection (`192.168.1.4:51952`), 77
  packets, about 157,201 bytes of original frame length, all TCP/443.
- ALPN in the truncated ClientHello begins `http/` (length 8), which
  matches `http/1.1`.
- No UDP/53 DNS query for `tnreginet.gov.in` was in this file (the
  name was probably already cached from the earlier 18:50 Play-Store
  install / 18:53 app use, or went over encrypted DNS). SNI is enough
  to name the host.
- No plaintext HTTP on port 80. No hostname or path string for
  `/portal/webHP` or `/portal/SimpleCaptcha` appears, as expected
  inside TLS. Those paths cannot be confirmed or ruled out from this
  capture.
- No other government or mobile-API hostname appeared (`tnigrs`,
  other `*.gov.in` / `*.nic.in`, or a separate app backend). Four
  tiny TCP/443 packets to `164.100.134.195` (an Indian NIC address
  range) at 19:00:30–19:01:15 have no visible hostname and look like
  keep-alives; they are not treated as the EC API.

### 37.3 Background traffic (not the app)

Most of the 11,305 packets are the PC and ordinary Google/Android
noise, present before and after the EC:

- Cursor (`api2.cursor.sh`, `api3.cursor.sh`, `downloads.cursor.com`)
  — the large majority of packets, throughout the capture.
- Google / Android (`content-autofill.googleapis.com`,
  `people-pa.googleapis.com`, `signaler-pa.clients6.google.com`,
  `accounts.google.com`, plus UDP/443 to `142.250.66.10`, likely QUIC).
- `mcp-for-docs.appwrite.io` (this bot's docs connector) at 19:01:18.
- The pre-session test lookups `dns.google` and `www.example.com`.

None of those hosts is the Registration Department service.

### 37.4 Comparison with the website

The website engines use `https://tnreginet.gov.in/portal/webHP` and
`https://tnreginet.gov.in/portal/SimpleCaptcha` (`PORTAL_ORIGIN` /
`BASE_URL` in `ec_constants.py` and `engine_a_core.py`). The official
app, in this EC session, opened HTTPS to the **same host**:
`tnreginet.gov.in` on port 443.

**Conclusion:** the app is not calling a different public API host in
this session. It uses the same registration-portal hostname as the
website. What we still cannot see, and will not decrypt, is whether
the paths and parameters are the same (`/portal/webHP`,
`searchDocYearWise`, `directPrintDwnLoad`, `SimpleCaptcha`, and so
on), whether a captcha is requested on that host, and whether the
app's EC print honours date windows or the 190-record bind. Those
remain open. A later official HAR from the department, or a
documented API, would be needed for the path-level contract.

Pktmon was stopped and its filters were removed. The emulator was
left running. No live website portal calls were made for this
comparison.

## 38. Static analysis of the official app — how EC is posted without a captcha (2 Dec 2026, 19:25 IST)

Owner-approved static read only of the Play-installed official app
`com.tnreginet.tnigrs` (version 1.3 / versionCode 40, see §36.2). The APK
was pulled from `emulator-5554` with `adb pull` into
`D:\ai_legal_clean\captures\app_apk\` (gitignored). No runtime intercept,
no TLS decrypt, no certificate work, and no pinning bypass. No live REST
calls were made in this section. No secrets are written here.

### 38.1 What was opened, and where it lives

- `base.apk` only (12,156,190 bytes, SHA-256
  `86757A3C18356B590AD2483BC7A8ABF2F5580209481494857EF3D137DF359538`).
  Language/density splits were not needed for the JS and config.
- Tools installed under D only: JADX 1.5.7 at `D:\Android\tools\jadx`,
  apktool 3.0.3 at `D:\Android\tools\apktool_3.0.3.jar`. JDK 17 on D.
  JADX wrote `captures/app_apk/jadx_out/` (exit 3, sources still
  produced). The web bundle was also read directly from the APK zip.
- The app is a Capacitor / Ionic / Angular package with leftover
  Cordova plugins (`capacitor.config.json`: appId `com.tnreginet.tnigrs`,
  webDir `www`). The interesting logic is in
  `assets/public/main.6fccd684a239f47d.js` (environment and HTTP
  gateway), `assets/public/4015.e96959ff83352487.js` (survey / ward-block
  View EC page), and `assets/public/3520.f9c41b2f3dcd65d1.js`
  (document-wise EC). HTTP is `cordova-plugin-advanced-http`.

### 38.2 Captcha

The word "captcha" does not appear in any extracted `.js`, `.json`,
`.xml`, or `.html` from the APK. There is no captcha field, no
`/portal/SimpleCaptcha` URL, and no captcha header in the HTTP gateway.
Public EC and document calls are built without a captcha parameter.

### 38.3 How a request is posted (no captcha)

Base URL, production environment:

`https://tnreginet.gov.in/portal/rest/`

That is the **same host** as the website (`tnreginet.gov.in`, matching
§37 SNI), but a **different path family** from the website engines'
`/portal/webHP` and `/portal/SimpleCaptcha`.

The shared gateway `postAPIWithLoader(body, endpoint)` (in `main.js`):

- Method: **POST**
- URL: `apiBaseUrl + endpoint`
- Body: JSON (`JSON.stringify(...)`), `Content-Type: application/json`
- Headers when the user is **not** logged in (the public EC case):
  `Content-Type: application/json`, plus a **`deviceUUID`** header set
  from Capacitor `Device.getId()` at runtime (not a compiled secret).
- Headers when logged in: the same, plus `Authorization` set to a
  **JWT issued after login**. That token is not hardcoded. Public EC
  does not take this branch.
- GET helpers on the same base URL send only `Content-Type` (no
  `deviceUUID`). EC search and PDF download use the POST-with-loader
  path.

No hardcoded API key, client secret, or static token was found in the
web bundle or in the app's own JADX sources. A Cordova WebView bridge
secret exists in stock Apache code (`CordovaBridge.java`); it is
generated at runtime for JS-to-native calls and is not sent to the
portal.

### 38.4 EC and document endpoints (field names only)

All under `https://tnreginet.gov.in/portal/rest/`:

- Survey-wise EC: `ECViewRest/surveyWise`
- Ward-block-wise EC: `ECWardBlockViewRest/wardBlockWise`
- Document-wise property/EC search: `ECRestController/getDocSearchPropBean`
- Official PDF (document-wise, and also used to download a listed
  deed): `ECRestController/getDocument`
- Email when the in-app limit is exceeded: `ECViewRest/MailEC`
- Combo loaders used first: `ECViewRest/loadAllDistrict`,
  `loadDistrict`, `loadSro`, `loadVillage`, `loadZone`, plus revenue /
  town / ward / block loaders (`loadRevenueDistrict`,
  `loadRevenueTaluk`, `loadRevenueVillage`, `loadTownFromRegVillage`,
  `loadWardFromTown`, `loadBlockFromTown`,
  `loadRegVillageFromRevVillage`)

Survey / ward-block search (`4015…js`, `getECAndSurveyWiseEC`): POST
JSON copied from `viewECModel`, then:

- `langId`
- `sroId` (the dropdown value is split on `":"`; `regSroName` is filled
  from the selected label)
- `districtId`, `regZoneId` (when searching by registration office)
- `ecPeriodStartDate`, `ecPeriodEndDate` (strings as `dd-MMM-yyyy`;
  default start is 1 Jan 1975; the end date is capped at yesterday)
- `frmECSurveyBeans[]` with `surVillageId`, `villageName`, `surveyNo`,
  `surveySubDiv` (empty string if missing), and, for ward-block mode,
  `surRevTownId`, `surRevWardId`, `surBlockId` (and `townIds` /
  `wardNos` / `blockNos` arrays built in `updateParams`)
- flags: `isWardBlockWise`, `isPlotFlatWise`, `isRevenueVillage`,
  optional `plotNos` / `flatNos`

On success the PDF arrives as `base64String` and is saved as
`temp.pdf` (this matches the 18:53 IST cache file in §36.2). Error
`1015` is shown as a daily search limit. `serviceStatus === 1000002`
is "limit exceeded": the app then asks for `name` and `mailId` and
POSTs `ECViewRest/MailEC` instead of showing a PDF. That is the app's
counterpart to the website's over-190-record print bind. Codes
`1000001` / `1002` are "no documents".

Document-wise (`3520…js`): POST the model plus `isPrDocWise` to
`getDocSearchPropBean` (returns a list; fields include `docNO`,
`regYear`, `docTypeId`, `sroId`, `langId`). A listed or direct
download POSTs `ECRestController/getDocument` and again expects
`base64String`. Same `1015` daily-limit handling. No captcha field.

### 38.5 Can we call this from Python without a captcha?

From the static contract: **yes, the official public EC path is a
JSON POST to `/portal/rest/…` with no captcha parameter.** It is not
the website form post to `/portal/webHP`. A Python client could
mirror `postAPIWithLoader`: POST JSON, `Content-Type:
application/json`, and a `deviceUUID` header.

That has not been live-tested in this section. Open points before any
engine switch:

- Whether the server requires a well-formed `deviceUUID`, and whether
  it is rate-limited per device.
- The daily-limit code `1015`, and the email overflow `1000002` (a
  206-record survey like 1579/2021 may still not return a PDF).
- Exact dropdown values for `sroId` / village IDs (often loaded from
  the combo endpoints first; `sroId` may arrive as `value:extra`).
- Login JWT is irrelevant for the public, no-login EC flow the owner
  described.

Do not ship a Python REST client until an owner-approved dry run on
their PC has confirmed a PDF or a documented limit/error, with the
same count checks and daily hit ledger as the website path. The
website `/portal/webHP` client remains the fallback.

## 39. Live REST dry run — captcha-free EC PDF for 1579/2021 (2 Dec 2026, 19:31 IST)

Owner approved one careful live dry run from DESKTOP-CDU07D5 (t138u /
widget Yes): call the official app's public REST path for the standing
case (Trichy Joint 1, surveys 173/2 and 173/2H, K.Abishekapuram /
Ward -AG, 01-Jan-1975 to yesterday), record status codes, and do not
switch the website engines over yet.

Ran from the PC at 19:31 IST on 2 Dec 2026 with Python `requests`
2.32.5, TLS verified (`verify=True`), `POST` JSON to
`https://tnreginet.gov.in/portal/rest/…`, `Content-Type:
application/json`, and a runtime-generated `deviceUUID` header (value
not logged, not written to disk, not committed). No captcha, no login,
no JWT, no hardcoded secret. HTTP Toolkit was not used. The dry-run
script and any PDF live under the gitignored folder
`captures/raw/rest_dryrun_20261202/`.

### 39.1 User-Agent is required

The first POST of `ECViewRest/loadAllDistrict` at 19:31:01 IST, using
the default Python-requests `User-Agent`, was closed by the server
with no HTTP response (`Connection aborted` /
`RemoteDisconnected`). A GET of `https://tnreginet.gov.in/` in the
same minute returned HTTP 200. Repeating the same JSON POST with a
normal Chrome-on-Windows `User-Agent` (this dry run is from a Windows
PC) returned HTTP 200 and the district list.

A future client must send an ordinary browser `User-Agent`. The
official Android app will send whatever `cordova-plugin-advanced-http`
sends; the server rejected the stock Python-requests UA.

### 39.2 Combo loaders (HTTP 200)

`langId` was sent as the number `1` (English). All three combo calls
returned a JSON array of `{optionValue, optionText}` objects. No
`serviceStatus` field.

- `ECViewRest/loadAllDistrict` `{langId: 1}` — HTTP 200, 0.58 s, 56
  districts. Trichy is `optionValue` `20034` (`optionText` `"Trichy"`).
- `ECViewRest/loadSro` `{langId: 1, districtId: "20034"}` — HTTP 200,
  0.08 s, 14 SROs. Trichy Joint 1 is `optionValue` `"20445:1"`
  (`optionText` `"Trichy Joint 1"`). Following the app, `sroId` is
  the part before the colon: `"20445"`. `regSroName` is the label.
- `ECViewRest/loadVillage` `{sroId: "20445", langId: 1}` — HTTP 200,
  0.08 s, 92 villages.

Village names that mention Abishekapuram (verbatim):

- `K-Abishekapuram`
- `WARD - AA (K.Abishekapuram)`
- `Ward -AG (K.Abishekapuram)` — `optionValue` `700545855` (used for
  this dry run; this is the standing-case ward)
- `WARD -AK (K.Abhishekapuram)`

### 39.3 Survey-wise EC — PDF returned, no overflow

`POST ECViewRest/surveyWise` at 19:31:47 IST, 2.56 s, HTTP 200,
333,031-byte JSON, `Content-Type: application/json;char=utf-8; charset=UTF-8`.
The JSON body had a single key, `base64String` (333,012 characters).
No `serviceStatus`, no `countNoRecords`, no error `1015`, no
`1000002` / `LIMIT_EXCEED` / MailEC. The decoded file is a valid
unencrypted PDF 1.7 (magic `%PDF-1.7`), 249,757 bytes, 22 pages, A4
landscape (842 × 595 pts), produced by the Registration Department's
licensed iText 7. Creation time on the PDF is 19:31:48 IST on 2 Dec
2026. Saved as
`captures/raw/rest_dryrun_20261202/surveyWise_173_2_and_173_2H.pdf`
(gitignored).

Request body (field values only):

- `langId`: 1
- `sroId`: `"20445"`
- `regSroName`: `"Trichy Joint 1"`
- `ecPeriodStartDate`: `"01-Jan-1975"`
- `ecPeriodEndDate`: `"01-Dec-2026"` (yesterday as of this run)
- `isWardBlockWise`: false
- `isPlotFlatWise`: false
- `isRevenueVillage`: false
- `frmECSurveyBeans`: two rows, `surveyNo` `"173"` with
  `surveySubDiv` `"2"` and `"2H"` (the app validates `surveyNo` as a
  positive whole number and keeps the subdivision in `surveySubDiv`),
  `surVillageId` `"700545855"`, `villageName`
  `"Ward -AG (K.Abishekapuram)"`, `surveyId` 1 and 2

The PDF is a `Certificate of Encumbrance on Property` that **honours
the date window** (unlike the website print path in §§31–32):

- S.R.O: Trichy Joint 1
- Village: Ward -AG (K.Abishekapuram)
- Survey Details: 173/2,173/2H
- Certificate date: 02-Dec-2026
- Data Availability Period / Search Period: 01-Jan-1975 to 01-Dec-2026
- Footer: `Number of Entries/பதிவுகளின் எண்ணிக்கை: 42`
- Standing deed 1579/2021 is in the list (Sale deed, 11-Mar-2021)

42 entries is well under the website print cap of 190, so this path
produced a complete on-screen PDF for the same surveys and 1975–today
window that the website could only count (206) and could not print.
The 42-versus-206 difference is not explained by this one call. The
website search may have used a broader village (the same SRO list
also has `K-Abishekapuram`, `WARD - AA (K.Abishekapuram)` and
`WARD -AK (K.Abhishekapuram)`), or a different match rule. That
should be checked before treating 42 as the full title set, but it is
not an overflow and it is not a daily-limit miss.

### 39.4 Document-wise 1579/2021

`POST ECRestController/getDocSearchPropBean` with `{sroId: "20445",
docNO: "1579", regYear: "2021", docTypeId: "1", langId: 1,
isPrDocWise: false}` (`docTypeId` `"1"` is the bundled English
dropdown `"Regular Document"`) returned HTTP 200 in 0.10 s. The body
was a one-element JSON array (again no `serviceStatus` wrapper):

- `docIndexId`: 205631677
- `conveyanceMetro`: Sale deed
- `natureOfDeed`: Regular Document
- `propertyTypeName`: Plot With Building
- `regDate`: 2021-03-11 00:00:00.0
- `regSroId`: 20445
- `regSroName`: Trichy Joint 1
- `regVillageName`: Ward -AG (K.Abishekapuram)
- `surveyNos`: 173/2H
- `districtName`: Trichy
- `RegDocNo`: the official Book 1 / 1579 / 2021 label

That confirms the same ward, SRO, and survey as the EC PDF.

`POST ECRestController/getDocument` was then tried with that list
item plus `langId: 1` (the app's `downloadEC(t)` shape). It returned
HTTP 500 in 0.09 s: a generic portal HTML "Error Page" (8,763 bytes),
not a JSON error and not a PDF. It was not retried. The exact live
payload for a deed PDF from `getDocument` is still unconfirmed. MailEC
was not called.

No daily-limit `1015` appeared on any call in this session.

### 39.5 What to put in the code (next pass; not done here)

The official public EC path works from the PC without a captcha:

1. Send a normal browser `User-Agent`. A missing / Python-default UA
   is closed with no status code.
2. Generate a fresh `deviceUUID` header at runtime. Do not hard-code
   or log it.
3. `POST` JSON, `Content-Type: application/json`, to
   `https://tnreginet.gov.in/portal/rest/` + the §38 endpoints.
4. Resolve IDs from the combo loaders (do not hard-code them as the
   only path, but the standing-case values above are confirmed live).
   Split `sroId` on `":"`.
5. For survey-wise, put the main number in `surveyNo` and the
   subdivision in `surveySubDiv`; cap `ecPeriodEndDate` at yesterday
   (`dd-MMM-yyyy`).
6. On HTTP 200, if the only key is `base64String`, decode and save
   the PDF; read the footer count from the PDF (it is not in the
   JSON). Treat `1015` as the daily search limit and `serviceStatus
   1000002` as MailEC overflow (neither was seen today).
7. Document-wise list via `getDocSearchPropBean` is confirmed. Do not
   rely on `getDocument` until its payload is re-checked; the first
   list-item-plus-`langId` attempt returned HTTP 500.

The website `/portal/webHP` engines were not switched in this pass.

## 40. Product plan for REST as the main EC route (2 Dec 2026, 19:45 IST)

Plan only. No engine code was changed, and no new live portal calls were made in this section. The owner asked (t139u) for the build plan first: use only villages and surveys from the main deed and PR deed entries, make the official-app REST path the main EC route, keep the website captcha path as fallback, and explain device identity / tokens across website, PWA, Chrome extension, Android, and iOS so customers do not share one daily limit.

The plan is in `docs/DESIGN_REST_EC_PRODUCT_PLAN.md`.

Engine A source for the standing case: `output/run_20261202_165728_Doc_1579_2021_Trichy_Joint_1` (16:57 IST, Asia/Calcutta). Lineage is two deeds, no missing documents.

- Root 1579/2021 at Trichy Joint 1 (`20445:1`): village `Ward -AG (K.Abishekapuram)`, survey `173/2H`.
- Parent 2776/1983 at the same SRO: village `K-Abishekapuram`, survey `173/2`.
- Optional TSLR from the root deed remarks only: ward AG, block 0014, TS 13. Not a reason to add other Abishekapuram wards.

The §39 dry run searched only Ward AG and got a 42-entry PDF. The website earlier counted 206 for both Engine A villages together. The plan is to search those two villages only (one REST call per village, all deed surveys in each call), not `WARD - AA` or `WARD -AK`.

Product rules recorded in the plan: per-install stable `deviceUUID` (never logged or committed, never shared, never rotated to evade code 1015); public EC needs no JWT; portal calls stay on the user's device and IP; website and PWA cannot cross-origin the portal, so they hand off to an extension or native app or accept an uploaded official PDF; MailEC only to the user's own email after date-split fails; website `/portal/webHP` remains the fallback. Wiring waits on owner approval of that plan.

## 41. CTO-review briefing rewritten (2 Dec 2026, 20:00 IST)

Docs only. No engine code and no live portal calls. The owner (t140u) corrected two points in the §40 / `DESIGN_REST_EC_PRODUCT_PLAN.md` draft: (1) Engine A lineage is not fixed at two deeds — from the main deed it follows each PR / parent until that branch ends, and EC inputs are all villages and surveys collected across that whole chain; 1579/2021 happening to have two deeds is a property fact, not the design (a 12/2025 Thillai Nagar run on disk has 9 deeds, depth 5). (2) EC must combine all of those surveys and villages, get the record count first, keep each download below 180, and split by date (not by survey). REST remains the main path because it honours date windows; website print still does not, and stays the fallback. DeviceUUID / per-install / no shared server proxy / website-PWA hand-off / MailEC / 1015 notes are kept.

`docs/DESIGN_REST_EC_PRODUCT_PLAN.md` was rewritten as an external CTO-review briefing: what exists today, what we want to build, and the questions we want answered before coding. Section 40 remains as the earlier internal draft; where they differ, this briefing governs.

## 42. WP-1 to WP-4 built offline; MailEC removed from the product path (2 Dec 2026, 20:45 IST)

CTO review copied verbatim from the owner's Downloads file to `docs/AI_LEGAL_REST_EC_PLAN_v1.md`. Owner overrides (t143u) are in `docs/AI_LEGAL_REST_EC_PLAN_v1_OWNER_NOTES.md`: MailEC is not used; the official-app add/add/one-search JSON (`frmECSurveyBeans`) is the combined payload; count, then date-split, then count again until each window is below 180; fail loud at a 1-day overflow or the depth cap.

Offline only — no live portal calls, and REST is not the Engine B default yet.

- WP-1: `tests/fixtures/ec_rest/` (42-count footer excerpt and synthetic PDFs, website union count 206, result-code descriptions, recorded Ward-AG request, overlap slices). The official 22-page dry-run PDF stays gitignored (personal title records).
- WP-2: `engines/engine_b/ec_rest_query.py` — one data model, combined and per-village shapes.
- WP-3: `engines/engine_b/ec_rest_footer.py` — footer count parsed as untrusted text; fails loud if missing or ambiguous.
- WP-4: `engines/engine_b/ec_rest_split.py` — date-split planner, `(doc, year, SRO)` merge, parent-count mismatch fails loud. REST cap constants (180 / 179 / 160) added to `ec_constants.py` without changing the website 190 path.

## 43. WP-5 live combined surveyWise for 1579/2021 — both villages, no MailEC (2 Dec 2026, 21:02 IST)

Owner approved (t144u) one combined `ECViewRest/surveyWise` for Trichy Joint 1 (`sroId` `20445`): villages `Ward -AG (K.Abishekapuram)` and `K-Abishekapuram`, surveys 173/2 and 173/2H on both (four `frmECSurveyBeans`), 01-Jan-1975 to yesterday (01-Dec-2026). Browser User-Agent and a runtime `deviceUUID` (not recorded). MailEC is permanently out.

The full-period combined call returned **HTTP 200, official JSON content-type, 0-byte body** (21:01:13 and again 21:02:29 IST). That is a new overflow outcome, not JSON `1000002`. The same 4-bean body was then date-split (no mail):

- `01-Jan-1975` to `16-Dec-2000`: official PDF, 40 pages, footer **83**, header lists both villages and 173/2,173/2H, date window honoured, village cross-check PASS.
- `17-Dec-2000` to `01-Dec-2026`: official PDF, 60 pages, footer **120**, same header villages/surveys, date window honoured, includes 1579/2021, village cross-check PASS.

Together **83 + 120 = 203** entries, both slices under 180. The mixed-village payload is valid; the full-period call failed only on size. The earlier website union count was 206 (as-on 02-Dec-2026, and a `K.Abishekapuram` spelling in the website envelope). Official PDFs are only on D at `output/rest_wp5_1579_2021_20261202/` (not committed). Sanitized fixture note: `tests/fixtures/ec_rest/wp5_combined_1579_note.json`.

## 44. WP-6 — REST is the default Engine B route; REST PDF page-cut (2 Dec 2026, 21:30 IST)

No new live portal calls. Official WP-5 PDFs were only measured locally and were not committed.

### Default route

Captcha-free official-app REST is now the main Engine B EC path (`normalize_ec_route`, default `rest`; `--ec-route website` or `AI_LEGAL_EC_ROUTE=website` keeps the website+captcha path). Inputs are the planner union queries built from Engine A's full PR chain (verbatim official village labels + all chain surveys). One combined `frmECSurveyBeans` body. Empty HTTP 200 and official `1000002` are overflow-without-count and are date-split under 180 by `ec_rest_split.plan_windows`. MailEC is never called. A per-install `deviceUUID` is stored in gitignored `data/rest_device_uuid` and is never logged. Official PDFs land in the run's `_debug/downloaded_ec_pdfs/` folder and feed the existing merger / Engine C path. Website+captcha runs only when REST is unreachable or keeps erroring, not for overflow and not for daily-limit `1015`. Tests and `simulate_live_portal` do not construct a live REST client unless one is injected.

### Why the REST EC looks cut off

Measured `output/rest_wp5_1579_2021_20261202/slice_01Jan1975_to_16Dec2000.pdf` (40 pages): every page is already A4 landscape, MediaBox = CropBox = TrimBox = BleedBox = ArtBox = `[0, 0, 842, 595]`, no rotation. The server drew the entry table slightly wider than that box: pdfplumber chars go to x1 ≈ 911.9 (579 glyphs with x1 > 842; 501 with x0 ≥ 842), and table rules go to ≈ 909.7. The glyphs sitting past the right edge on page 1 are the rest of the "Vol.No & Page. No / தொகுதி எண் மற்றும் பக்க எண்" header after "Name of Claimant". pypdf `extract_text` and pdfplumber `extract_tables` already see those columns on the official file (last-column volume/page values such as `3623, 425` are present). Viewers clip at the MediaBox, which is what looks like a page cut. The later slice `slice_17Dec2000_to_01Dec2026.pdf` maxes out at x1 ≈ 775.4 and does not overflow.

This is a server layout that is wider than the page box, not a truncated download and not a missing column in the file.

The official-app bundle `4015.e96959ff83352487.js` (`getECAndSurveyWiseEC`) posts `{...viewECModel, frmECSurveyBeans}`. The model fields are district / zone / SRO / revenue ids, dates, langId, mailId, and name. There is no page-size, orientation, or paper-format field on that request. Landscape hits elsewhere in the APK are Ionic UI orientation, not PDF paper. That was not live-probed.

### Non-destructive fix

`engines/engine_b/ec_rest_pdf_fit.py` writes a sibling `*_fullwidth.pdf` with MediaBox / CropBox (and Trim / Bleed / Art if present) expanded to the content width plus a margin. The official PDF is refused as a destination and is left byte-for-byte untouched. Engine B/C `PDFDeterministicExtractor.extract_tables` widens the pdfplumber page first so overflow columns are parsed even when only the official file is present. The REST runner writes the official PDF into the run folder, then a fullwidth copy when overflow is detected.

## 45. Live REST getDocument re-check — document-wise 1579/2021 (3 Dec 2026, 11:40 IST)

Owner approved one live document-wise download via the official-app captcha-free REST path (t152u), and a Cursor wiring note if it worked. This section is that re-check. No engine production path was switched in this pass.

### 45.1 Fresh APK read (payload not guessed)

The §39.4 `getDocument` attempt posted a `getDocSearchPropBean` **list item** plus `langId: 1`, described then as the app's `downloadEC(t)` shape, and received HTTP 500 (generic HTML Error Page, 8,763 bytes). That shape is the **survey-wise** page (`4015.e96959ff83352487.js`): `downloadEC(t)` sets `t.langId` and POSTs the list row. It was not retried today.

A fresh read of the **document-wise** page (`3520.f9c41b2f3dcd65d1.js`) shows a different `downloadEC()` with no list-item argument. Both search and download post `{...viewECModel, isPrDocWise}`:

- Search: `endPoints.getDocumentWiseEC` = `ECRestController/getDocSearchPropBean` (already HTTP 200 in §39.4 for 1579/2021).
- Download EC button: `endPoints.getDocumentWiseDoc` = `ECRestController/getDocument`, and the app saves `base64String` as `temp.pdf`.

Form fields on that model: `langId`, `sroId` (split on `":"`), `docNO`, `regYear`, `docTypeId`, plus `isPrDocWise` (`false` when the radio is Document-wise / `"1"`). That is the same body already proven for the search call. Endpoint names were confirmed in `main.6fccd684a239f47d.js`. No captcha field. No other public "certified copy of the deed" REST endpoint was found in that endpoint table.

### 45.2 One live POST

Ran from DESKTOP-CDU07D5 at **11:40:39 IST** on 3 Dec 2026 (Asia/Calcutta). Python `requests` 2.32.5, TLS verified (`verify=True`), browser Chrome-on-Windows `User-Agent`, `Content-Type: application/json`, and a per-install `deviceUUID` header loaded or created via `load_or_create_device_uuid` into gitignored `data/rest_device_uuid` (value not printed, not logged, not committed). No captcha, no login, no JWT, no hardcoded secret. HTTP Toolkit was not used. One POST only; no retry.

`POST https://tnreginet.gov.in/portal/rest/ECRestController/getDocument`

Body (field values only):

- `sroId`: `"20445"`
- `docNO`: `"1579"`
- `regYear`: `"2021"`
- `docTypeId`: `"1"` (Regular Document)
- `langId`: 1
- `isPrDocWise`: false

### 45.3 Result — HTTP 200, document-wise EC PDF

Finished at 11:40:48 IST. HTTP **200**. `Content-Type: application/json;char=utf-8; charset=utf-8`. JSON body 173,648 bytes with a **single key**, `base64String`. No `serviceStatus`, no `errorcode` `1015`, no `1000002`. The decoded file is a valid unencrypted PDF 1.7 (magic `%PDF-1.7`), **130,217 bytes**, **2 pages**, A4 landscape (842 × 595 pt), produced by the Registration Department's licensed iText 7. Saved only as `output/rest_doc_probe_20261203_114039/docwise_1579_2021.pdf` (gitignored; not committed).

The PDF is a **Certificate of Encumbrance on Property**, not a certified copy or scan of the sale deed (no "Schedule of Property"):

- Date: 03-Dec-2026
- S.R.O.: Trichy Joint 1
- Document No. & Year: 1579/2021
- Property Type: Plot With Building
- Village: Ward -AG (K.Abishekapuram)
- Survey No.: 173/2H
- Footer: `Number of Entries: 1`
- The named deed appears as a Sale deed in that one entry

So `getDocument` with the official document-wise form body **does download a PDF, captcha-free**. It is a **1-entry document-wise EC** for that deed. It does not replace Engine B's combined survey-wise EC, and it does not give Engine A the full deed recitals. The earlier HTTP 500 is explained as a malformed (list-item) payload, not as a dead endpoint.

### 45.4 What was not done

- No second live call (including no retry of the 4015.js list-item `downloadEC(t)` shape, and no new `getDocSearchPropBean` call).
- No MailEC.
- No change to Engine A `fetch_portal_document` or to the Engine B orchestrator in this pass.
- The Cursor-ready helper patch (offline `document_wise_body` + `RestEcClient.get_document`, fixture tests, and the "do not treat this as a deed PDF" rule) is in `docs/CURSOR_REST_DOCUMENT_DOWNLOAD.md`. Full pipeline wire-up waits for an explicit go.

## 46. TN Nilam one-entry calling method (4 Dec 2026, 13:15–13:26 IST)

Owner (t154u / t156u) asked us to watch TN Nilam (not TNREGINET) on TN_API34_PLAY and say whether it calls TNGIS, another host, REST, or the web. Host pktmon (ports 53/80/443, 256-byte snapshot, no HTTP Toolkit, no Frida, no TLS decrypt) ran 13:15:24–13:26:20 IST. Files stay gitignored under captures/raw/.

The only government host on the wire was **urbantamilnilam.tn.gov.in** (DNS 13:16:21, TLS SNI 13:16:28–13:19:51) at **164.100.134.41:443**. No TNGIS, no TNREGINET, no port 80. The app is Flutter (com.phonegap.TAMILNILAM 15.1.3). Bundled config.json lists REST-style paths under https://urbantamilnilam.tn.gov.in/mobileurbantamilnilam/… (including TSLR extract and captcha), a rural HTTP base http://tamilnilam.tn.gov.in:8080/tnilam_MobileApp_Captcha/… (not seen in this entry; port 8080 was not in the pktmon filter), and map-PDF hosts on collabland-tn.gov.in. Exact paths used in the live entry cannot be known without decryption, which was not done.

Full write-up: docs/logs/2026-12-04_tn_nilam_calling_method.md.
