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
3. Engine A (fetch the deed) and Engine B (EC) both use the official-app REST route by default, so normally no security code is needed. Only if REST is unreachable and the website fallback is used does the browser show a security code for the person to type (never automated).
4. Downloads the customer-facing report (HTML or PDF). Only the report is shown; technical files stay in the case folder.

## Test mode (`AI_LEGAL_WEBAPP_DEV=1`, set by the .bat file)

- "Open a saved case" re-runs the analysis offline on a **copy** of an earlier run folder. No portal call is made.
- A technical log is available for each case.
- Saved-case folders searched: `output/`, `D:\ai_legal_clean\output`, or `AI_LEGAL_SAVED_RUN_DIRS` (`;`-separated).

## How the captcha reaches the browser (fallback only)

The pipeline runs with `AI_LEGAL_CAPTCHA_MODE=manual` and `AI_LEGAL_CAPTCHA_RELAY_DIR=<case>/relay`. The portal captcha image is written there, the browser shows it, and the typed code is written back and then deleted. The code is never logged. Wait time is 300 seconds.

## Limits of this version

- Engine A route: `--doc-route rest` is the default (Book 1 only; website fallback only when REST is unreachable or erroring, never on daily limit 1015). Force the old route with `AI_LEGAL_DOC_ROUTE=website`.
- Engine B uses the office number from the official SRO list when the search plan has only the office name, then loads that office's village list over REST before searching. The search end date is never today or a future day. The search then runs in tiers. Tier 0 checks office, villages, dates and the daily hit budget before any call. Tier 1 asks for the whole period (start date to yesterday) first. If that reply holds fewer than 180 records and its certificate header shows the dates we asked for, the same reply is the download. If not (180 or more, or an overflow reply), it is not kept and the period is cut into two halves, left then right, and each half goes through the same check (Tier 2). A single day that is still over the limit stops the case loudly; it is never returned as partial (Tier 3). Tier 4 confirms the kept windows cover the full period with no gap or overlap and totals the entries. Each search is counted against the daily budget, with a pause (`AI_LEGAL_EC_REST_COOLDOWN_S`, default 3 s plus up to 2 s) between searches. `AI_LEGAL_EC_ROWS_FIRST=1` restores one website search per survey.
- Uploaded files are stored with the case (type and size checked) but are **not read or used** in the report yet.
- The Patta / revenue-records engine is on hold and is not part of this report.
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
