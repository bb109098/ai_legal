# Captcha-free REST EC — product plan (before any code change)

**Status:** plan only. No engine code is changed in this pass, and no live TNREGINET calls are made here.

**Date:** 2 Dec 2026, Asia/Calcutta.

**Case used as the worked example:** Engine A run `output/run_20261202_165728_Doc_1579_2021_Trichy_Joint_1` (started 16:57 IST). Official-app REST dry run is recorded in the investigation log §§38–39 (19:25–19:31 IST).

This plan answers three owner decisions:

1. Engine B may search only villages and survey numbers that already appear in the **main deed and PR / parent deed entries** (what Engine A already extracts). Nothing is invented from the SRO village dropdown.
2. The official public REST path (`https://tnreginet.gov.in/portal/rest/`) becomes the **main** EC route. The existing website path (`/portal/webHP` + captcha) becomes the **secondary fallback**.
3. Before any wiring: how `deviceUUID` and tokens work as a product across desktop, website, PWA, Chrome extension, Android, and iOS, so customers do not all share one device identity and burn one daily limit.

---

## 1. Decision summary

- **Primary EC fetch:** JSON POST to the official public REST API, no captcha, no login, no JWT.
- **Fallback EC fetch:** the website engines already in the repo (captcha, `/portal/webHP`).
- **Inputs:** only the Engine A harvested envelope (verbatim deed villages, official spellings of those same deed villages, verbatim surveys, current search SRO).
- **Calls run on the user's device**, with a **per-install** `deviceUUID`, from the **user's IP**. Our servers must not call the portal on behalf of customers, and must not reuse one shared UUID.
- **Do not rotate the UUID on every request** to dodge the daily limit. That would be abuse of a public government cap. One stable id per install, like the official app.
- For 1579/2021, Engine A cites **two villages and two surveys at one SRO**. The REST dry run searched only one of those villages and got 42 entries. The website earlier counted 206 for both villages together. The next live check (after this plan is approved) should search **both Engine A villages**, not Ward AA / Ward AK or any other Abishekapuram row.

---

## 2. Input contract (Engine A → Engine B)

Engine B does not pick villages or surveys itself. It consumes the envelope Engine A already writes (`harvested_envelope` / `ec_query_plan` / `01_ec_search_matrix_plan.json`).

### 2.1 Fields Engine B may use

| Field | Rule |
|---|---|
| Search SRO | `search_sro.sro_name` and `search_sro.sro_id` (example: `Trichy Joint 1`, `20445:1`). On REST, split `sroId` on `:` and send the left part (`20445`). `regSroName` is the label. |
| Villages | Every village with provenance `from_deed` or `portal_spelling_of_deed_village`. Each must be matched to an official `loadVillage` option by **exact label**. If a documented portal spelling is not in the REST dropdown, skip that spelling (do not guess a neighbour ward). |
| Surveys | Every `FROM_DEED` pair `[surveyNo, surveySubDiv]` from the root and parent / PR schedules. Put the main number in `surveyNo` and the subdivision in `surveySubDiv` (empty string if none). |
| Date window | Default start `01-Jan-1975` (`dd-MMM-yyyy`). End date is **yesterday** (official-app rule), not "today". |
| Language | `langId` = `1` (English), unless a later product setting says otherwise. |

### 2.2 Fields Engine B must not invent

- Other dropdown villages that merely contain the same place name (for this case: not `WARD - AA (K.Abishekapuram)`, not `WARD -AK (K.Abhishekapuram)`).
- Hierarchy-expanded subdivisions that are not on a deed schedule (`hierarchy_expanded_surveys` is empty in the current envelope and must stay unused).
- A second SRO that is not the current search SRO. Predecessor offices stay unsearched (existing policy: the portal includes linked old SROs).
- Plot / flat filters as a way to shrink the portal search (`isPlotFlatWise` stays false unless a later, separately approved rule says otherwise). Plot No. 26 is scrutiny context, not an extra village.

### 2.3 Supplementary urban TSLR (not a new village)

The root deed remarks already yielded a TSLR tuple in the same envelope: ward `AG`, block `0014`, TS `13` (document 1579/2021). That is not a schedule village, and it is not an invented row. Keep it as an **optional second** `ECWardBlockViewRest/wardBlockWise` call, using only those verbatim values, after the survey-wise PDFs. It does not authorise extra Abishekapuram wards.

### 2.4 Grouping

- Group by current SRO.
- Prefer **one REST call per village**, with **all of that village's deed surveys** in `frmECSurveyBeans`. Do not combine every village into a single `surveyWise` call if that can push the result over the official overflow threshold (see §4 and §9). The website's "up to 3 villages in one search" rule was a website-print constraint; on REST, per-village calls give a clean count and a PDF in hand.
- Unlimited surveys per village call, same as today's planner.

---

## 3. Exact Engine A list for 1579/2021 (latest run)

Source: `D:\ai_legal_clean\output\run_20261202_165728_Doc_1579_2021_Trichy_Joint_1`, generated 16:57 IST on 2 Dec 2026 (Asia/Calcutta). Lineage depth 1; no missing documents; no further parent after 2776/1983.

### Root (main) deed — 1579/2021, Sale, 11-Mar-2021

- SRO: Trichy Joint 1, id `20445:1` (source: root / portal-confirmed).
- Village (schedule, verbatim): `Ward -AG (K.Abishekapuram)`
- Survey (schedule, verbatim): `173/2H` (survey `173`, subdivision `2H`)
- Also on the schedule, not used as extra villages: street Indian Bank Colony (including David Colony); plot 26; ward AG; block 14; property type Plot With Building; 2340 sq ft.
- PR cited: 2776/1983.

### Parent / PR deed — 2776/1983, Sale, execution 23-Apr-1983, registration 27-Apr-1983

- SRO: Trichy Joint 1, id `20445:1` (resolved as child-deed SRO; concordance confirmed; no further PR cited).
- Village (schedule, verbatim): `K-Abishekapuram`
- Survey (schedule, verbatim): `173/2` (survey `173`, subdivision `2`)
- Also on the schedule, not used as extra villages: street ABDULKABOORSTREET; property type Agricultural Land; 0.42 acre.

### Official spelling of a deed village (already in the envelope, not invented)

- `K.Abishekapuram` is recorded as a **website** portal spelling of the deed villages above. The REST `loadVillage` list for this SRO, from the 19:31 IST dry run, showed `K-Abishekapuram` and `Ward -AG (K.Abishekapuram)` as exact labels, and did **not** list a bare `K.Abishekapuram`. REST matching should therefore use the two exact dropdown labels. Do not add `WARD - AA` or `WARD -AK` just because they also mention Abishekapuram (one of those even uses a different spelling, `K.Abhishekapuram`).

### What Engine B should actually search for this case

| # | Village label to resolve in `loadVillage` | Surveys in that call | Why |
|---|---|---|---|
| 1 | `Ward -AG (K.Abishekapuram)` | 173/2 and 173/2H | Root village; both deed surveys |
| 2 | `K-Abishekapuram` | 173/2 and 173/2H | PR village; both deed surveys |
| Optional | ward-block AG / block 0014 / TS 13 | wardBlockWise | Root-deed TSLR remarks only |

SRO for both: Trichy Joint 1, REST `sroId` `20445`, `regSroName` `Trichy Joint 1`. Period: `01-Jan-1975` to yesterday.

---

## 4. Why 42 is not yet the full title set (and 206 is not a third village)

The 19:31 IST dry run posted `surveyWise` for **only** `Ward -AG (K.Abishekapuram)` with surveys 173/2 and 173/2H, dates 01-Jan-1975 to 01-Dec-2026. It returned a valid 22-page PDF, 42 entries, including 1579/2021. No daily-limit code, no MailEC overflow. The date window was honoured (unlike the website print path).

The website count-first plan for the **same run family** searched **both** `K-Abishekapuram` and `Ward -AG (K.Abishekapuram)` with both surveys, and counted **206** for the full period (then split 83 + 123). That 206 was never printed.

So:

- 42 is the complete REST result for the **root village only**.
- 206 is the website count for **both Engine A villages together**.
- The gap is very likely the PR village `K-Abishekapuram`, plus any overlap once the two PDFs are merged and deduped.
- It is **not** a reason to chase `WARD - AA` or `WARD -AK`.
- After approval, one live confirmation run should fetch village 2 (`K-Abishekapuram`) the same way, then merge. Until that is done, do not treat 42 as the full EC for this title.

---

## 5. Primary REST client behaviour

Mirror the official public app (`postAPIWithLoader`). This is the same host as the website, a different path family.

### 5.1 Transport

- Base URL: `https://tnreginet.gov.in/portal/rest/`
- Method: POST, body JSON, `Content-Type: application/json`
- TLS verify on
- Headers: `Content-Type`, a per-install `deviceUUID` (see §7), and a **normal browser User-Agent**. The dry run showed that the default Python-requests User-Agent is dropped with no HTTP status. A Chrome-on-Windows UA worked from the PC. Native apps should send an ordinary mobile UA, not a script UA.
- No captcha parameter, no login, no `Authorization` / JWT for public EC.
- No hardcoded API key exists in the official app, and we will not invent one.

### 5.2 Sequence for one property

1. `ECViewRest/loadAllDistrict` `{langId: 1}` → pick the district (`Trichy` was `20034` in the dry run; still resolve live, do not freeze ids as the only path).
2. `ECViewRest/loadSro` `{langId: 1, districtId}` → pick the Engine A SRO; split `optionValue` on `:`.
3. `ECViewRest/loadVillage` `{sroId, langId: 1}` → match Engine A village labels exactly.
4. For each matched village, `ECViewRest/surveyWise` with all deed surveys in `frmECSurveyBeans` (`surVillageId`, `villageName`, `surveyNo`, `surveySubDiv`, flags `isWardBlockWise` / `isPlotFlatWise` / `isRevenueVillage` false).
5. If the optional TSLR tuple is present, `ECWardBlockViewRest/wardBlockWise` with only those verbatim ward / block / TS values (combo loaders for town / ward / block as the app does).
6. On HTTP 200 with a `base64String` key: decode, save the official PDF, SHA-256 it, parse to JSON, read the entry count from the PDF footer (the JSON has no `countNoRecords`).
7. Document-wise list (`ECRestController/getDocSearchPropBean`) is confirmed and can stay available for deed/EC cross-check. **Do not** depend on `ECRestController/getDocument` yet: the first live attempt returned HTTP 500. Engine A keeps the current website deed-PDF download until that payload is re-checked.
8. End date is always yesterday. If a single village still overflows, **date-split on REST** (this path honours the window) and retry those slices. Do not split by survey (same deed would repeat under each survey).

### 5.3 Result codes (from the official app and the dry run)

| Signal | Meaning | Product behaviour |
|---|---|---|
| HTTP 200, body `{base64String}` | Official EC PDF | Decode, certify, keep |
| HTTP 200, `serviceStatus` / codes `1000001` or `1002` | No documents | Genuine nil for that village / window; keep as certified empty, do not invent another village |
| Code `1015` | Daily search limit | Hard stop for that install for the IST day; tell the user; do not rotate the UUID; do not burn the website fallback just to dodge it unless the user explicitly retries and the ledger says the website path is still allowed |
| `serviceStatus === 1000002` | In-app size overflow (MailEC) | See §9. Prefer date-split first |
| Connection aborted / no status | Often a bad User-Agent | Retry once with a known-good ordinary UA, then fallback |
| Unexpected HTML / HTTP 5xx | Unhealthy | Retry once, then website fallback (except `getDocument`, which is already known-unreliable) |

Hit accounting: every combo load and every `surveyWise` / `wardBlockWise` / document call counts against the local daily ledger. This path is cheap (typically a handful of calls per property, versus many captcha sessions on the website).

---

## 6. Fallback (website + captcha)

Keep the existing `/portal/webHP` + `SimpleCaptcha` engines as a clearly marked **secondary** route.

Use them when:

- REST cannot be reached from that client (blocked UA after retry, TLS or DNS failure, unexpected payload);
- REST returns a repeated server error on `surveyWise` itself;
- a given client cannot legally or technically call REST (see website / PWA in §8).

Do **not** use the website print path as the answer to REST overflow (`1000002`). Website print still ignores the date window and cannot certify a 206-row set. Date-split on REST is the right overflow tool.

Do not remove the captcha website path until REST has been proven on more than one live case.

Engine A deed download stays on the current website path until `getDocument` is re-checked.

---

## 7. Device identity and tokens

### 7.1 What `deviceUUID` is

It is **not** a login token and **not** a compiled secret. The official app sets a `deviceUUID` header from Capacitor `Device.getId()` at runtime. Public EC works with that header and no JWT.

We should treat it as **the install's identity for the portal's daily limit**. The exact server-side key (UUID, IP, or both) is not published. Product design assumes the conservative case: the cap can apply per UUID **and** per IP.

### 7.2 What a JWT is (and is not)

A JWT appears in the official app only **after a user logs in**, in the `Authorization` header. Public EC does not take that branch. Our product will **not** ask for TNREGINET usernames or passwords, will not store a portal JWT, and does not need one for survey-wise or ward-block EC.

### 7.3 Rules that every client must follow

1. **One stable UUID per install**, created on first run, persisted on that device, reused for later searches. This matches the official app.
2. **Never one shared UUID** in our backend, in the repo, or in a config file shipped to every customer. That would put every user on a single daily cap.
3. **Never mint a new UUID per request** to slip past code `1015`.
4. **Never log, print, commit, or put in the investigation log or chat** the value of `deviceUUID`. Store it in a gitignored, user-local location. Redact it from HAR, debug dumps, and crash reports.
5. **Portal HTTP runs on the user's device and the user's IP.** Our server may plan queries and parse PDFs that the device uploads. It must not hold the cookie jar, the UUID, or a portal session "on behalf of" customers.
6. For today's local Python tool on Bala's PC: one persistent UUID in a user-local gitignored file on D, created once, never printed.

---

## 8. How this works on each product surface

The portal does not send `Access-Control-Allow-Origin` for our origin. That, not our preference, decides who can call REST directly. This is the same constraint already recorded in `docs/DESIGN_DEVICE_SESSION_EC.md` §3.3, now applied to REST (which no longer needs a captcha, but still cannot be called cross-origin from an ordinary web page).

| Client | Who generates `deviceUUID` | Who calls `tnreginet.gov.in` | Notes |
|---|---|---|---|
| **Desktop Python** (current Engine B on the user's PC) | Persistent per-machine id in a gitignored local file | The local Python process, user's IP | First implementation target after this plan is approved. Ordinary desktop browser User-Agent. |
| **Chrome extension** | Persist in `chrome.storage.local` | Extension service worker / extension `fetch` with `host_permissions` for `https://tnreginet.gov.in/*` | Extension-context fetch is not bound by page CORS. Best way to offer "it works in the browser" without a server-side portal proxy. |
| **Android (Play Store)** | Android installation id (or equivalent), stored in app private storage, sent as `deviceUUID` | Native HTTP (OkHttp / Cronet), not a hidden WebView scrape | Same public REST contract. No captcha in the happy path. |
| **iOS (App Store)** | Identifier for Vendor (or equivalent), app private storage | `URLSession`, not a hidden `WKWebView` | Same contract as Android. |
| **Website (our origin in a normal tab)** | Must **not** be a server-wide UUID | The **page cannot** `fetch` the portal (CORS). Do not proxy the portal through our backend. | Website UI plans the job, shows progress, and shows the report. EC fetch is done by a companion extension or the native app, or the user uploads an official EC PDF. |
| **PWA in a browser** | Same CORS wall as the website | Same as website: no direct portal fetch | A Trusted Web Activity that is only a UI over a native HTTP stack is an Android app, not a PWA. Offer PDF upload, or hand off to the extension / native app. |

**Recommended delivery order after the desktop REST client is proven:** Chrome extension (covers browser users without pretending a PWA can cross-origin the portal), then Play Store, then App Store. The website and PWA remain the scrutiny UI and report surface.

If two installs run on the same public IP (for example a user's phone and their PC), they may still share an IP-level cap. That is acceptable; it is still far better than every customer sharing one cloud IP and one UUID.

---

## 9. Daily-limit budget

- Honour official code `1015` as a hard stop for that install for the IST day.
- Keep the device-local hit ledger (IST day). Combo loaders and EC posts all count.
- The earlier self-imposed ~100 website-request budget can stay as a safety ceiling until we have evidence of the official 1015 threshold. **Do not probe the official cap.**
- REST should usually stay well under that ceiling: for 1579/2021, a healthy run is on the order of 3 combo calls + 2 survey-wise calls (+ optional ward-block), not a stack of captcha sessions.
- When `1015` fires, tell the user clearly, stop, and resume the next IST day. Do not silently switch UUID.

---

## 10. MailEC overflow — product choice

The official app, when `serviceStatus === 1000002`, asks for a name and email and posts `ECViewRest/MailEC`. The EC is mailed to that address instead of returning an on-screen PDF.

**Product rules:**

1. **First, avoid MailEC.** Search one village at a time. If a village still overflows, date-split (REST honours the window) until a PDF comes back.
2. **Do not mail every overflow to a company inbox.** That mixes customer title records and is the wrong recipient.
3. If a slice still returns `1000002` after a reasonable date-split: ask **that user** for their name and email, send MailEC in their name, and ingest the official PDF when they upload it (or attach it from their mailbox). Be explicit that the government office, not us, will send the file.
4. Do not call MailEC in the first desktop wiring until the per-village + date-split path has been tried on the standing case.

---

## 11. Security

- Never log, commit, or paste `deviceUUID`, cookies, JWTs, captcha values, or raw unsanitized HARs.
- Gitignore the local UUID file, APK, JADX output, and dry-run PDFs (already the rule under `captures/`).
- TLS verification stays on. No certificate pinning bypass, no HTTP Toolkit, no Frida.
- No TNREGINET login collection.
- Server-side parse is allowed only for PDFs and metadata the device already holds.
- Redact identifiers in support logs.

---

## 12. Legal / ToS caution (not legal advice)

TNREGINET is a government portal. This plan uses the **same public REST endpoints** as the official public Android app, from the **user's device**, without a captcha and without login, because that is how the official public EC flow is built. It is still not a legal clearance.

A lawyer should review the current portal terms and app-store / extension rules before a Play Store, App Store, or Chrome Web Store release. Until then: no data-centre farming, no shared UUID, no UUID rotation to evade 1015, no server-side portal traffic for customers.

---

## 13. Rollout (only after this plan is approved)

1. **Desktop REST client in Engine B**, behind a clear "REST primary / website fallback" switch, consuming only the Engine A envelope. Tests use recorded fixtures; no live portal calls until an explicit go.
2. **One approved live confirmation** for 1579/2021: both Engine A villages, end date yesterday, merge and dedupe, report 42 vs the second village vs the old 206. Optional TSLR ward-block after that. Still no `getDocument` dependency.
3. If counts and PDFs look right, make REST the default main route on the desktop pipeline; keep website fallback.
4. Re-check `getDocument` in a later, approved dry run; only then consider moving deed PDF download off the website path.
5. Extract a small portable HTTP contract (URLs, headers, body, result codes) for the Chrome extension, then Android, then iOS.
6. Website / PWA: UI + PDF upload + hand-off to extension or native app. No backend portal proxy.
7. Timing: report "time until EC is ready" in chat / run logs only, not on the front end, as already agreed.

---

## 14. Out of scope for the first wiring

- Engine C opinion changes, except that it still requires a certified EC.
- Engine B AI reviewer (already parked as a later layer on top of deterministic Engine B).
- Switching deed PDF download to REST before `getDocument` is fixed.
- Official IGR API email / helpdesk (offered earlier, not chosen).
- Any intercept, decrypt, or pinning bypass.

---

## 15. Approval needed before code

Please confirm this plan, especially:

- Per-village REST calls (not one combined 206-row call) for the two Engine A villages only.
- Per-install stable `deviceUUID`, never a shared server id, never rotated to evade the cap.
- Website / PWA do not call the portal themselves; extension and native apps do.
- MailEC only to the user's own email, and only after date-split fails.
- First live follow-up after wiring tests: search `K-Abishekapuram` as well as Ward AG, then put REST in as the main route.
