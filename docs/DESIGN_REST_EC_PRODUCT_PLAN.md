# Ai_legal — Briefing for CTO review: captcha-free REST as the main EC route

**Audience:** external CTO review (Claude).  
**Date:** 2 Dec 2026, Asia/Calcutta.  
**Status:** CTO review received (`docs/AI_LEGAL_REST_EC_PLAN_v1.md`). Owner overrides are in `docs/AI_LEGAL_REST_EC_PLAN_v1_OWNER_NOTES.md` (no MailEC; official-app multi-bean JSON). WP-1–WP-5 are done. **WP-6 (2 Dec 2026):** captcha-free REST is now the default Engine B EC route (`--ec-route website` or `AI_LEGAL_EC_ROUTE=website` forces the old path). Website+captcha is fallback only when REST is unreachable or keeps erroring. Overflow / empty HTTP 200 is date-split, never MailEC. Official REST PDFs that draw past the A4 landscape MediaBox get a non-destructive `*_fullwidth.pdf` sibling (official file untouched). No new live TNREGINET calls in the WP-6 pass.

**Repo:** `github.com/bb109098/ai_legal`, branch `fix/pr-lineage-citation-traversal-and-urban-tslr`. Working copy: `D:\ai_legal_clean` on DESKTOP-CDU07D5.  
**Product:** deterministic Python title-scrutiny pipeline for Tamil Nadu TNREGINET records. No LLM at runtime. Engine A = deed + PR lineage. Engine B = EC fetch and resolution. Engine C = scrutiny opinion. Intended delivery: website, PWA, Chrome extension, Play Store, and App Store.

This note has three jobs:

1. Describe **what already exists**.
2. Describe **what we want to build next** (REST as the main EC path, no captcha in the happy path).
3. List **open questions and suggestions** we want the reviewer to answer before we touch the engines.

---

## 1. What we want the reviewer to do

Please read this as a design briefing, not as a request to write code. We especially want a view on:

- Whether the proposed REST “combine → count → date-split under 180 → download” flow is the right main path.
- How to do **count-first** on REST, given that the dry run returned a PDF (count only in the footer) and had no `countNoRecords` field.
- What the **website + captcha fallback** should do when the combined count is over 180, knowing that website *print* ignores date windows.
- Whether the **device identity / multi-surface** plan is sound for a real product (so we do not burn one shared daily limit).
- Any risks we are underestimating (ToS, UUID format, multi-village REST payload, overflow-without-MailEC, `getDocument`).

Specific questions are in **§6**.

---

## 2. Product in one page

A user (or our desktop tool) starts from a registered document — for example Sale deed **1579/2021** at Trichy Joint 1. The pipeline should:

1. Download that deed and every **parent / PR deed it cites**, then every PR those parents cite, until each branch ends (no further PR, or the 1975 horizon, or the safety depth cap). This is Engine A. The number of deeds is **not fixed**.
2. From **all deeds in that chain**, collect every village name and every survey number **verbatim**. Those, plus the current search SRO, are the only legal inputs to an EC search. We do not invent neighbouring wards or hierarchy-expanded subdivisions.
3. Run an encumbrance (EC) search on that combined set, get a complete official EC, convert it to JSON, and later give a title opinion (Engine C). Engine C is out of scope for this briefing except that it needs a certified EC.

The bottleneck has been Engine B on the **website**: captcha, a print path that ignores date windows, and a practical cap around 190 records per printed certificate. On 2 Dec 2026 we found that the official public Android app calls a **different path on the same host** — `https://tnreginet.gov.in/portal/rest/` — with **no captcha**. A live dry run returned a valid EC PDF in about 2.5 seconds. We now want that REST path to be the **main** EC route, and the website path to become the **secondary fallback**.

---

## 3. What exists today

### 3.1 Engine A — recursive PR lineage (not a two-deed system)

Implementation: `engines/engine_a/recursive_pr_engine.py` (`RecursivePREngine`). Pure Python, no LLM.

It starts from the **main / root deed** the user named. It reads the PR / parent citations on that deed, fetches each cited parent, reads *that* deed’s PR citations, and continues **breadth-first** until each branch stops. This is the general rule. A given property may have two deeds or many.

Stops when:

- a deed cites no further PR;
- a cited deed is at or before the **1975** title horizon (`EARLIEST_YEAR_HORIZON = 1975`) and is marked as an ancestral root;
- depth reaches **`MAX_RECURSION_DEPTH = 6`** (safety cap);
- a cited parent cannot be downloaded or confirmed (listed in `engine_a_missing_documents.json` for later EC cross-check, not silently dropped if it was explicitly cited).

Parent SRO order (already in code): try the child deed’s SRO first, then any SRO named in the child’s remarks. An older “mother SRO / district cascade” remains only as a clearly marked `cascade_fallback` and is never treated as verbatim-confirmed.

Concordance uses survey overlap, village overlap, geographic anchor, chain-of-title party continuity, and district identity. A deed **explicitly cited** in a child’s PR field is not dropped merely because village or survey notation changed (for example rural village → urban ward). It is kept and flagged if geography is unconfirmed, and its own PRs are still queued.

Examples already on disk (same pipeline, different properties):

| Run | Root | Deeds discovered | Lineage depth | Why it stopped |
|---|---|---|---|---|
| `run_20261202_165728_Doc_1579_2021_Trichy_Joint_1` (16:57 IST) | 1579/2021 @ Trichy Joint 1 | **2** | 1 | Parent 2776/1983 cited no further PR |
| `run_20261201_182040_Doc_12_2025_Thillai_Nagar` | 12/2025 @ Thillai Nagar | **9** | 5 | Longer PR chain (12/2025 → 2064/2024 → 1856/2023 → 1858/2015 → 666/2013, plus 1331/1975, 1912/1978, 2216/1979, 2217/1979) |

So: **1579/2021 having two deeds is a fact about that title, not the engine’s design.** The next property can be much longer. EC planning must assume a variable-length chain.

### 3.2 How Engine A hands villages and surveys to Engine B

The planner harvests a `harvested_envelope` (see `ec_query_plan.json` and `_debug/ec_engine_full_trace/01_ec_search_matrix_plan.json`).

**EC inputs must be the union, across the whole chain, of:**

- every schedule **village** on the root deed and on every fetched PR / parent deed (`provenance: from_deed`);
- official portal **spellings of those same deed villages** when the dropdown label differs slightly (`portal_spelling_of_deed_village`) — only if that exact label exists in the official list;
- every schedule **survey / subdivision** on those deeds (`FROM_DEED`);
- the **current search SRO** (existing policy: search the latest / current office; do not open a second search at predecessor offices; the portal includes linked old SROs).

**Must not be invented:**

- other dropdown villages that merely share a place name (for the 1579 case: not `WARD - AA (K.Abishekapuram)`, not `WARD -AK (K.Abhishekapuram)`);
- hierarchy-expanded subdivisions that do not appear on a deed schedule;
- plot / flat filters used to shrink the portal search.

Urban TSLR tuples (ward / block / town-survey) are harvested from deed remarks when present. They are supplementary (a ward-block search using only those verbatim values), not a licence to add extra villages.

Worked envelope for **1579/2021** (short chain, for illustration only):

| Source deed | Village (verbatim) | Survey (verbatim) | SRO |
|---|---|---|---|
| Root 1579/2021, Sale 11-Mar-2021 | `Ward -AG (K.Abishekapuram)` | `173/2H` | Trichy Joint 1, `20445:1` |
| Parent 2776/1983, Sale registered 27-Apr-1983 | `K-Abishekapuram` | `173/2` | Trichy Joint 1, `20445:1` |

Optional TSLR from root remarks only: ward `AG`, block `0014`, TS `13`.

A longer chain would simply add more rows to the same kind of table. Engine B should combine **all** of them.

### 3.3 Engine B today — website EC

Implementation: `engines/engine_b/` (`ec_portal_client.py`, `ec_count_first.py`, `ec_matrix_planner.py`, `ec_constants.py`, captcha modules). Path family: `https://tnreginet.gov.in/portal/webHP` plus `SimpleCaptcha`.

What it already does, and should keep as the fallback:

- Builds a **union query**: all verbatim surveys and villages, current SRO, default period 01-Jan-1975 to an as-on date pinned at run start.
- **Count-first:** search and read `countNoRecords` *before* trying to print a PDF.
- If the count is within the cap, search and print (today’s cap in code is **190**, with a split *target* of **160**).
- If the count is over the cap, **split the date range** and count again, recursively, aiming for slices under the cap.
- Device-local daily request ledger (self-imposed budget **~100 hits/IST day**, because of the portal’s “Maximum Limit of 100 request” banner). Circuit breaker after consecutive print failures. Session rules: fresh website session per print window (the website print was shown to bind to first contact / ignore the later window).

**Known website failure (investigation log §§31–32, and later 1579 runs):** the website **print / download ignores the search date window** and emits the full-period certificate (or an error page such as 206 / 606 citing the full-period count). So date-split can shrink a *count*, but it often **cannot shrink a website print**. That is why 1579/2021 could be *counted* as 206 (then 83 + 123) and still never yielded a certified Master EC PDF on the website path. Survey-row split was explored and then rejected by the owner (“split by survey will not work,” because the same deed repeats under each survey).

Owner direction for the new main path (t140u): **combine all surveys and villages, find the number of records first, keep each download below 180, separate by date, split, then download.** On REST this is viable because REST **honours the date window** (see §3.5). On the website print path, that same date-split is still unreliable. That is a fallback-design question for the reviewer (§6).

Current code still uses overflow threshold **190**. The owner has now said **below 180**. We propose to adopt **180 as the new download cap for the REST main path** (download only when count is strictly below 180; split when count ≥ 180), and to ask the reviewer whether to keep 160 as the split *target* so slices land comfortably under 180.

### 3.4 Captcha OCR (website path only)

Website sessions require a captcha. Confirmed format: **exactly 5 characters**, uppercase **A–Z** and digits **0–9**, any mix including all letters or all digits; characters may repeat. Look: grid background, coloured warped letters, a strike line.

Current pipeline (`ec_captcha_ocr.py`): refresh and **discard the first captcha image**, then capture a fresh one; remove the grid first; several preprocess variants; RapidOCR with an A–Z0–9 whitelist; consensus / confidence gates; up to **5** submitted attempts, then a manual prompt. Codes are never logged. OCR is for the local/desktop website fallback. It should not be the default in store / extension builds if a user-typed captcha is still needed there.

The REST main path should make captcha the exception, not the rule.

### 3.5 Official-app REST — what we already proved (log §§38–39)

Static analysis of the official public Android app `com.tnreginet.tnigrs` version 1.3, plus one owner-approved live dry run at **19:31 IST on 2 Dec 2026**. No TLS intercept, no pinning bypass, no HTTP Toolkit in the successful analysis. No hardcoded API key. The word “captcha” does not appear in the app’s EC flow.

**Transport**

- Base: `https://tnreginet.gov.in/portal/rest/` (same host as the website, different path family).
- `POST` JSON, `Content-Type: application/json`.
- Public EC headers: `Content-Type` + runtime **`deviceUUID`** (from Capacitor `Device.getId()` in the official app; not a compiled secret) + a normal browser **User-Agent**.
- The default Python-requests User-Agent was **dropped with no HTTP status**. A Chrome-on-Windows UA worked.
- No captcha field. No login. A JWT `Authorization` header exists in the app only **after login**; public EC does not use it.

**Endpoints already identified**

| Purpose | Path |
|---|---|
| Districts / SROs / villages | `ECViewRest/loadAllDistrict`, `loadSro`, `loadVillage` (plus zone / revenue / town / ward / block loaders) |
| Survey-wise EC | `ECViewRest/surveyWise` |
| Ward-block EC | `ECWardBlockViewRest/wardBlockWise` |
| Document search | `ECRestController/getDocSearchPropBean` |
| Document / deed PDF | `ECRestController/getDocument` (**HTTP 500** on the first live try; do not depend on it yet) |
| Email when in-app size limit exceeded | `ECViewRest/MailEC` |

**Survey-wise body (field names):** `langId` (1 = English); `sroId` (dropdown value split on `:`; Trichy Joint 1 is `"20445:1"` → send `"20445"`); `regSroName`; `ecPeriodStartDate` / `ecPeriodEndDate` as `dd-MMM-yyyy` (default start 1 Jan 1975; official app caps the end date at **yesterday**); `frmECSurveyBeans[]` with `surVillageId`, `villageName`, `surveyNo`, `surveySubDiv`; flags `isWardBlockWise`, `isPlotFlatWise`, `isRevenueVillage`.

**Result codes**

| Signal | Meaning |
|---|---|
| HTTP 200, `{base64String}` | Official EC PDF (decode; entry count is in the PDF footer, not in the JSON) |
| `1000001` / `1002` | No documents (genuine nil) |
| `1015` | Daily search limit — hard stop for that install for the IST day |
| `serviceStatus === 1000002` | Size overflow — app asks for name + email and posts `MailEC` instead of a PDF |

**Dry run result (Ward AG only, not the full Engine A union):** `surveyWise` for `Ward -AG (K.Abishekapuram)`, surveys 173/2 and 173/2H, 01-Jan-1975 to 01-Dec-2026 (yesterday). HTTP 200 in 2.56 s, valid 22-page PDF, **42 entries**, including 1579/2021. Date window **honoured**. No `1015`, no `1000002`. Document search for 1579/2021 also worked. `getDocument` returned HTTP 500.

The same website union (both Engine A villages + both surveys) had earlier been **counted as 206**. The 42-entry PDF is therefore the REST result for **one** of the two deed villages, not proof that 42 is the full title set. Under the owner’s rule we will combine **both** villages (and, on a longer chain, every village and survey in the chain), count, and date-split if needed.

We have **not** yet live-tested: a multi-village `frmECSurveyBeans` payload in one `surveyWise` call; a dedicated count-only REST method (none was seen in the APK notes); `MailEC`; or a combined search that would have produced ~206 entries.

---

## 4. What we are trying to build

### 4.1 Routing

- **Main route:** official public REST (`/portal/rest/`), no captcha, no login, no JWT. The search JSON matches the official app: the user (or Engine A union) adds village+survey pairs, then one `surveyWise` POST with every pair in `frmECSurveyBeans`.
- **Secondary fallback:** existing website `/portal/webHP` + captcha engines, clearly marked, not removed until REST is proven on more than one live case.
- Engine A deed PDF download stays on the current website path until `getDocument` is re-checked.
- Engine A lineage logic stays as it is: follow every PR until the branch ends. We only change how Engine B fetches the EC.

### 4.2 EC inputs

From the finished Engine A graph, take **all** villages and **all** survey numbers on the main deed and every PR / parent deed in the chain (verbatim + official spellings of those same names). Combine them into **one logical EC query** at the current search SRO, period 01-Jan-1975 to yesterday (REST rule). Do not invent villages. Depth is whatever Engine A actually discovered (2, 9, or otherwise).

### 4.3 Proposed EC flow (the owner’s rule)

1. **Combine** every chain village and every chain survey into one search set.
2. **Count first** — learn how many records that combined set has for the full period.
3. If the count is **below 180**, download that official EC PDF once.
4. If the count is **180 or more**, **separate by date and split**, count each slice, and download only slices that are below 180. Recurse until every slice is under the cap (or a documented minimum span is reached). Do **not** split by survey (same deed would repeat under each survey).
5. Merge and dedupe the downloaded windows into one certified ledger.
6. If a slice still cannot be returned as a PDF (`1000002` or a footer count still ≥ 180) after date-split down to a 1-day window or the depth cap, **fail loud**. MailEC is not used. See §4.6.
7. If REST itself is unreachable or repeatedly unhealthy, use the website fallback (§4.4).

On REST, date-split is the right tool because the dry run showed the certificate **honours** `ecPeriodStartDate` / `ecPeriodEndDate`. That is the important difference from website print.

**Count-first on REST is an open implementation question.** The website exposes `countNoRecords` before print. The REST dry run returned only `base64String` (count in the PDF footer). Overflow arrived in the official app as `1000002` (mail the EC) rather than as a pre-count. We do not yet have a confirmed count-only REST endpoint. See §6, questions 2 and 3. Until the reviewer comments, our working idea is:

- Try the combined `surveyWise` for the full period.
- If a PDF comes back and the footer count is below 180, we are done (the “count” and the “download” are the same response).
- If the footer count is 180 or more, date-split and request again (possible, because the window is honoured).
- If the server returns `1000002` and no PDF, we have no count; date-bisect the period until PDFs (and footer counts) appear, then refine. MailEC is not used. A 1-day window still overflowing, or a depth-cap hit, fails loud.

### 4.4 Website fallback

Use the existing captcha website path when REST cannot be reached, the User-Agent / protocol is rejected after one careful retry, or `surveyWise` itself returns repeated unexpected errors.

**Do not rely on website print to finish a job that REST already told us is over the cap.** Website print still ignores date windows. Preferred fallback policy (please confirm or replace in §6): if REST is down *and* a previous count (or a website count-only search) is already below 180, a website print may be attempted; if the combined count is ≥ 180, stay on REST date-split (fail loud if the cap still cannot be met), and do not expect the website to print the full period safely.

### 4.5 Device identity, tokens, and product surfaces

This is unchanged in substance from the previous internal plan, and is in scope for the review.

**`deviceUUID`** is not a login token and not a compiled secret. It is the install’s identity for the portal’s daily limit (code `1015`). We must assume the cap can apply per UUID and/or per IP.

**JWT:** not required for public EC. We will not collect TNREGINET usernames, passwords, or portal tokens.

**Rules for every client**

1. One **stable UUID per install**, created on first run, persisted on that device, reused later (like the official app).
2. **Never** one shared UUID in our backend, repo, or a config shipped to all customers (that would put every user on a single cap).
3. **Never** mint a new UUID per request to slip past `1015`.
4. **Never** log, commit, chat, or write the UUID value into the investigation log. Gitignore the local store. Redact HAR and crash reports.
5. **Portal HTTP runs on the user’s device and the user’s IP.** Our server may plan queries and parse PDFs the device uploads. It must not hold the UUID or call the portal “on behalf of” customers.

The portal does **not** send `Access-Control-Allow-Origin` for our origin. That decides who can call REST directly:

| Client | `deviceUUID` | Who calls `tnreginet.gov.in` |
|---|---|---|
| Desktop Python (first build target) | Persistent per-machine id in a gitignored local file | Local process, user’s IP, ordinary desktop browser User-Agent |
| Chrome extension | `chrome.storage.local` | Extension `fetch` with `host_permissions` for `https://tnreginet.gov.in/*` (not bound by page CORS) |
| Android / iOS apps | Install / vendor id in app private storage | Native HTTP (OkHttp / `URLSession`), not a hidden WebView scrape |
| Website and PWA in a normal browser tab | Must not be a server-wide UUID | **Cannot** `fetch` the portal (CORS). **Do not** proxy the portal through our backend. UI + report + PDF upload, or hand-off to the extension or native app |

Recommended delivery order after the desktop REST client is proven: Chrome extension, then Play Store, then App Store. Website / PWA remain the scrutiny UI.

If two of the same user’s installs share one public IP, they may still share an IP-level cap. That is acceptable; it is still far better than every customer sharing one cloud IP and one UUID.

### 4.6 Overflow (no MailEC), daily limit, security

- Honour official **`1015`** as a hard stop for that install for the IST day. Keep the device-local hit ledger. Keep a conservative safety ceiling (today’s ~100 website-hit budget can remain until we know more). **Do not probe** the official cap.
- **Overflow code `1000002`:** the official app would offer MailEC. **This product does not use MailEC** (owner t143u). Date-split and count again. If a 1-day window is still over the cap, or the bisection depth cap is hit, fail loud and leave the job incomplete.
- TLS verify on. No pinning bypass, no HTTP Toolkit, no Frida. No TNREGINET login collection. Never commit captcha values, cookies, JWTs, or raw unsanitized HARs.
- Legal / ToS (not legal advice): we intend to use the same public REST endpoints as the official public app, from the user’s device. That is not a legal clearance. A lawyer should review portal terms and store / extension rules before a store release. No data-centre farming, no shared UUID, no UUID rotation to evade 1015.

---

## 5. Suggested rollout (subject to this review)

1. Desktop REST client in Engine B, REST primary / website fallback, consuming the full Engine A chain envelope. Tests from recorded fixtures; no live portal calls until an explicit go.
2. One approved live confirmation on 1579/2021: **combined** Ward AG + `K-Abishekapuram`, both surveys, end date yesterday, count / date-split under 180, merge. Explain 42 vs 206. Optional TSLR ward-block after that.
3. If that is sound, make REST the default on the desktop pipeline; keep website fallback.
4. Later: re-check `getDocument`; portable HTTP contract for the extension, then Android, then iOS; website / PWA hand-off only.
5. Report “time until EC is ready” in chat / run logs only, not on the front end (already agreed).



### 5.1 WP-6 implementation note (2 Dec 2026, Asia/Calcutta)

REST is now wired as Engine B's main route in `ECEngineOrchestrator.run_for_engine_a_output` (and `--ec-route` on `run_scrutiny_pipeline.py`). Inputs are the planner's union queries from the full Engine A PR chain. Combined `frmECSurveyBeans` is the only search shape. Website-only spellings that are not on REST `loadVillage` (for example `K.Abishekapuram`) are skipped, not invented. A per-install `deviceUUID` lives in gitignored `data/rest_device_uuid` and is never logged. Tests and `simulate_live_portal` do not construct a live REST client unless one is injected.

**REST EC page cut (t145u):** official REST PDFs are already A4 landscape (842 × 595 pt) with MediaBox = CropBox. On the WP-5 1975–16-Dec-2000 slice, table rules and the "Vol.No & Page." header are drawn out to about x = 912, past the box, so viewers clip the columns after Name of Claimant. The glyphs are in the file (pypdf / pdfplumber extract them). The 17-Dec-2000–01-Dec-2026 slice fitted inside the box. The official-app JS (`4015.*.js` `getECAndSurveyWiseEC`) posts only `viewECModel` plus `frmECSurveyBeans` — there is no page / orientation / format field to request a wider layout; that was not live-probed. Fix: `ec_rest_pdf_fit.write_fullwidth_copy` expands MediaBox / CropBox (and Trim / Bleed / Art if present) onto a `*_fullwidth.pdf` sibling and never overwrites the official PDF. Engine B/C `extract_tables` first widens the pdfplumber page so overflow columns are parsed even from the official file.

Out of scope for the first wiring: Engine C changes; the parked Engine B AI reviewer; switching deed PDF download to REST before `getDocument` works; official IGR helpdesk API; any intercept or decrypt.

---

## 6. Open questions and suggestions we want the reviewer to answer

Please answer these directly. Where you disagree, propose a concrete alternative we can implement.

1. **Combine-then-date-split.** The owner wants one combined set of all chain surveys and villages, count first, then date-split so each download is below 180. An earlier internal draft had suggested one REST call per village to avoid a 206-row overflow. We now treat that as wrong for the main path. Do you agree with combine + date-split as the primary design? Any case where per-village calls should still be used (for example if the REST API rejects mixed `surVillageId` in one `frmECSurveyBeans` array)?

2. **Count-first on REST.** We have not found a count-only REST endpoint. A successful `surveyWise` returns a PDF whose footer has the count; overflow may be `1000002` with no PDF and no count. Is the working idea in §4.3 (try full period → use footer count, or bisect on `1000002`) acceptable, or should we spend a short, approved static/live pass to look for a count API before wiring Engine B?

3. **The 180 cap.** Code today uses 190, with a split target of 160. The owner now says keep each download **below 180**. We propose: download only when count ≤ 179; split when count ≥ 180; keep a split *target* around 160 so slices are not tight against the cap. Please confirm or adjust those numbers.

4. **Website fallback when count ≥ 180.** Website print ignores date windows, so it cannot be the overflow valve. Do you accept the policy in §4.4 (website print only when REST is down *and* the count is already below 180)?

5. **Multi-village REST payload.** The dry run sent two survey rows for **one** village. The official beans each have their own `surVillageId`. Should the first live wiring attempt a single `surveyWise` with beans for every chain village, and only change shape if the server rejects it? Any safer payload pattern you have seen on similar government APIs?

6. **DeviceUUID format and stability.** Per-install, stable, never shared, never rotated to evade `1015`, never logged. Should we mimic a UUID4 / Capacitor-style id, or does the server likely accept any non-empty opaque string? Any other header the public app sent that we should treat as mandatory beyond User-Agent and `deviceUUID`?

7. **Website / PWA.** We will not put a server-side portal proxy in front of TNREGINET. Extension + native apps do the fetch; the website accepts upload or hand-off. Is that the right product split, and is “extension second, stores third” the right order after desktop Python?

8. **MailEC.** Closed by the owner (t143u): MailEC is not in the product path. Overflow is date-split, then fail loud. (The copied CTO review still discusses MailEC consent; that is superseded.)

9. **`getDocument` HTTP 500.** Leave Engine A deed download on the website path until a later approved dry run. Agree?

10. **TSLR / ward-block.** Keep it as an optional second REST call using only verbatim remark values, after the combined survey-wise EC, not mixed into the survey-wise beans. Agree?

11. **Engine A horizon and depth.** The owner’s rule is “follow each PR until the oldest deed.” Code already does that, with a 1975 horizon and a depth cap of 6. Should we keep those safety stops, or follow citations older than 1975 when they are explicitly named? (Existing EC coverage policy also says a 30–35 year EC is enough unless Engine A actually found an older parent.)

12. **Risks and ToS.** Anything in this plan you would not ship, or would ship only behind a lawyer review? Anything we should measure on the first live combined run besides 42 vs 206 and date-window honouring?

13. **Any better suggestion** we have not listed — including a different main/fallback split, a different overflow strategy, or a phased rollout we should adopt before writing code.

---

## 7. Standing constraints for anyone implementing after approval

- No live portal calls without an explicit go. There is a practical daily hit limit.
- Credentials, captcha values, cookies, tokens, and `deviceUUID` values are never pasted in chat, docs, logs, or commits.
- Fine-tune the existing engines; do not rebuild from scratch.
- No force-push. Docs and code land on `D:\ai_legal_clean`, then commit and push.
- Engine A stays deterministic Python. Any later AI reviewer sits on top of Engine B, not inside Engine A.

---

## Appendix A — REST dry-run standing-case values (already confirmed live)

For reviewers only; future code must still resolve ids from combo loaders, not hard-code them as the only path.

- Trichy district `optionValue`: `20034`
- Trichy Joint 1 `optionValue`: `20445:1` → REST `sroId` `20445`
- `Ward -AG (K.Abishekapuram)` `optionValue`: `700545855`
- `K-Abishekapuram` is present on the same `loadVillage` list (exact label). `K.Abishekapuram` was a website spelling and was **not** listed as a bare REST dropdown option in the dry run. `WARD - AA` and `WARD -AK` were listed and must **not** be used unless a deed in the chain actually names them.

## Appendix B — Pointers

- Investigation log: `docs/logs/2026-11-30_ec_portal_investigation.md`, especially §§31–32 (website print vs date window), §38 (static REST contract), §39 (live dry run), §40 (earlier internal plan), §41–§42 (CTO briefing and WP-1–WP-4), §43 (WP-5 live combined run), and §44 (WP-6 default route and REST PDF page-cut).
- CTO review (verbatim copy): `docs/AI_LEGAL_REST_EC_PLAN_v1.md`. Owner overrides (no MailEC; multi-bean JSON): `docs/AI_LEGAL_REST_EC_PLAN_v1_OWNER_NOTES.md`.
- Offline REST fixtures (WP-1): `tests/fixtures/ec_rest/` (see that folder's README). The official 22-page dry-run PDF is not committed; it stays gitignored under `captures/raw/rest_dryrun_20261202/`.
- WP-5 live combined run (2 Dec 2026, section 43): `tests/fixtures/ec_rest/wp5_combined_1579_note.json`. Official PDFs (83 + 120 entries) are only under `D:\ai_legal_clean\output\rest_wp5_1579_2021_20261202\` (gitignored). A full-period combined call returned empty HTTP 200; date-split of the same 4-bean body succeeded. MailEC was not used.
- Query model, footer parser, date-split / merge, REST client / runner, PDF fit: `engines/engine_b/ec_rest_query.py`, `ec_rest_footer.py`, `ec_rest_split.py`, `ec_rest_http.py`, `ec_rest_device_id.py`, `ec_rest_runner.py`, `ec_rest_pdf_fit.py`. Tests: `tests/test_ec_rest_query.py`, `test_ec_rest_footer.py`, `test_ec_rest_split.py`, `test_ec_rest_http.py`, `test_ec_rest_device_id.py`, `test_ec_rest_runner.py`, `test_ec_rest_pdf_fit.py`. REST download cap constants live in `ec_constants.py` and do not change the website 190 path. Default Engine B route is REST (WP-6).
- Prior device / CORS matrix: `docs/DESIGN_DEVICE_SESSION_EC.md` §3 (still valid for who can call the portal; captcha becomes fallback-only under this plan).
- Website EC design (count-first, 190-cap history): `docs/DESIGN_EC_FETCH_FOR_REVIEW.md`.
