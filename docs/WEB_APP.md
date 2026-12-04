# Local web app (testing build)

A browser front end plus a local Python back end around the existing pipeline. It runs on your own computer only (`127.0.0.1`); nothing is exposed to the network.

## Run

Double-click `START_WEB_APP.bat`, or:

```
.venv\Scripts\python.exe -m webapp.server
```

Then open http://127.0.0.1:8765 (change the port with `AI_LEGAL_WEBAPP_PORT`).

## What the user does

1. Enters document number, year and Sub-Registrar office (SRO). Optionally attaches files.
2. Ticks the confirmation that the government portal will be contacted and presses **Start scrutiny**.
3. Engine A (document-wise EC lookup, Book 1) and Engine B (survey-wise EC) both use the official-app REST route by default (`DOC_ROUTE_DEFAULT = "rest"`, `EC_ROUTE_DEFAULT = "rest"`), so normally no security code is needed. Only if REST is unreachable or errors and the website fallback is used does the browser show a security code for the person to type (never automated).
4. Follows five customer steps while the case runs (the page shows a step rail and short "what we are doing now" lines, not a long spinner):
   1. **Confirm your property.** Only the target deed is fetched. A card shows the present title holder(s), the seller, deed type and date, document number and office, and for each property the village, taluk, district, survey number, plot number, extent, and flat or door number. Anything not readable shows "Not found on the deed"; nothing is guessed, and no technical detail is shown. The buttons are **Yes, this is the property** and **Something is wrong**. Nothing further is fetched until Yes. A "Something is wrong" answer, or no answer within 5 minutes, ends the case as **Stopped**, with no further portal calls (exit code 4).
   2. **Ownership chain.** Earlier deeds are fetched over REST and a timeline fills in as each arrives (document number, deed type, date, seller to buyer names only).
   3. **Plan record periods.** The target deed itself is fetched over REST with no captcha. Before the card is shown, the app opens the website record-count session and puts its official security code image at the end of the card. Typing it with "Yes, this is the property" lets the count start at once on that same session (it is verified when you answer, kept in memory only, and used once). Leaving the code empty, a wrong code, or an expired session is not an error: the normal route runs and asks for a code later only if needed. After the date ranges are fixed by the count, REST downloads the records; the website with a code is still the fallback when REST fails (only the property card flow changed). The page lists the periods with their record counts. This list is informational; there is no confirm button.
   4. **Collect records.** Each period is downloaded over REST, latest period first (for example 2015-2026, then 2003-2015, then 1990-2002, then 1975-1990), with one chip per period: waiting, fetching, done, or needs security code.
   5. **Your report.** If any period is missing the report says so plainly and never claims a clean title.
   When a security code is needed anyway, the page says exactly why ("We could not fetch earlier deed 235/2021 automatically. Please type the code shown." or "...the records for the period 2003 to 2015...") and shows what has been gathered so far (title holder and owners read so far).
5. Downloads the customer-facing report (HTML or PDF). Only the report is shown; technical files stay in the case folder.

## How progress reaches the page

The pipeline appends plain events (step, property card, owner-chain items, period list and status) to `<case>/progress.jsonl` (`AI_LEGAL_PROGRESS_FILE`). The question "is this your property?" uses the same hand-off folder as the captcha (`confirm_request.json`, then `confirm_answer.json` with the same id). The page reads them from `GET /api/jobs/{id}` (field `progress`), `GET /api/jobs/{id}/progress`, and answers with `POST /api/jobs/{id}/confirm` (`answer`, `confirm_id`, optional `code`). The card's security-code image is `GET /api/jobs/{id}/confirm-captcha` (`confirm_captcha` is true in the job when it is shown). Run from the command line without those variables, events are dropped and the confirmation counts as yes.

Website counts are checked for sense before they are trusted: a part can never be above its whole, and the final parts of a split must add up to the whole. If the counts do not add up, website counts are not used for that case and counting falls back to REST.

## Test mode (`AI_LEGAL_WEBAPP_DEV=1`, set by the .bat file)

- "Open a saved case" re-runs the analysis offline on a **copy** of an earlier run folder. No portal call is made.
- A technical log is available for each case.
- Saved-case folders searched: `output/`, `D:\ai_legal_clean\output`, or `AI_LEGAL_SAVED_RUN_DIRS` (`;`-separated).

## How the captcha reaches the browser (fallback only)

The pipeline runs with `AI_LEGAL_CAPTCHA_MODE=manual` and `AI_LEGAL_CAPTCHA_RELAY_DIR=<case>/relay`. The portal captcha image is written there, the browser shows it, and the typed code is written back and then deleted. The code is never logged. Wait time is 300 seconds.

## Limits of this version

- Engine A & Engine B routes: `--doc-route rest` (`DOC_ROUTE_DEFAULT = "rest"`, Book 1 only) and `--ec-route rest` (`EC_ROUTE_DEFAULT = "rest"`) are both the default; website+captcha is fallback only when REST is unreachable or erroring (never on daily limit 1015). Force the website route with `AI_LEGAL_DOC_ROUTE=website` / `AI_LEGAL_EC_ROUTE=website`.
- Engine B uses the office number from the official SRO list when the search plan has only the office name, then loads that office's village list over REST before searching. The search end date is never today or a future day. The search then runs in tiers. Tier 0 checks office, villages, dates and the daily hit budget before any call. Counting comes first and prints nothing: the public website's search page shows the number of records (without names) for a date window, so the app opens one website captcha session per query, reuses it for every count, and asks the website for the whole period (start date to yesterday) first. If that count is under 180 the period is kept. If it is 180 or more, the period is cut into two halves, left then right, and each half is counted the same way (Tier 2). A half with no records is confirmed nil and costs no REST call. Only the windows that pass are then downloaded over REST (no captcha), one call each. That REST reply must show a footer count under 180 and a header with the dates asked for, or the window is halved again over REST. If the website count cannot be read, the app counts over REST instead (`AI_LEGAL_EC_COUNT_SOURCE=rest` forces this). A single day that is still over the limit stops the case loudly; it is never returned as partial (Tier 3). Tier 4 confirms the kept windows cover the full period with no gap or overlap and totals the entries. Each search is counted against the daily budget, with a pause (`AI_LEGAL_EC_REST_COOLDOWN_S`, default 3 s plus up to 2 s) between searches. `AI_LEGAL_EC_ROWS_FIRST=1` restores one website search per survey.
- Uploaded files are stored with the case (type and size checked). A PDF whose text shows it is a land record (Town Survey Land Register, chitta/patta, A-register) is also copied to `revenue_inputs/` and read by the revenue cross-check (`AI_LEGAL_REVENUE_INPUT_DIR`); its upload row says "used in the report". Anything else (deeds, certificates, photos) is stored only. A land record that cannot be read adds no revenue section; nothing is guessed.
- Urban TSLR from the official portal (captcha-free) is fetched only when `AI_LEGAL_TSLR_ROUTE=nilam_pdf` is set (off by default), between the evidence fetch and the analysis. `engines/engine_r/nilam_urban_inputs.py` turns the deed's location into the portal request; the town and ward code come from the confirmed table (`engines/engine_r/data/nilam_ward_codes.json`) or from an answer in `AI_LEGAL_NILAM_CHOICES` (JSON: `town_code`, `ward_code`, `subdivno`). With neither, nothing is fetched and the reason is written to `revenue_fetch.json` in the case folder; there is no question card in the page yet. A downloaded certificate is used only if its header matches the request and the deed's ward; otherwise it stays in `revenue_downloads/` unused.
- Daily portal budget is shown; the app stops a run when the portal's own daily limit is hit and says so in plain words.
- One scrutiny runs at a time.
- PDF download needs Microsoft Edge or Chrome installed (`AI_LEGAL_PDF_BROWSER` to point at a specific one).
- Case data lives in `webapp_data/` (git-ignored). "Delete my case" removes it.
- The report is a "Preliminary title scrutiny", not a legal opinion.

## Settings

| Variable | Meaning |
|---|---|
| `AI_LEGAL_WEBAPP_PORT` | Port (default 8765) |
| `AI_LEGAL_WEBAPP_DATA` | Case folder (default `webapp_data/`) |
| `AI_LEGAL_WEBAPP_MAX_SEARCHES` | EC searches per scrutiny (default 30) |
| `AI_LEGAL_WEBAPP_DEV` | Test mode on/off |
| `AI_LEGAL_PDF_BROWSER` | Path to Edge/Chrome for PDF |
