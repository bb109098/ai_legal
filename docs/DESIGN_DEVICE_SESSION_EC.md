# Device-side TNREGINET session for full EC generation

**Date:** 1 Dec 2026 (Asia/Calcutta)
**Status:** design notes, not yet committed. Based on a read-only review of `D:\My_Projects\Ai_legal` against our tree at `93f668c`. No live portal hits were made for this note.
**Scope:** Engine B only — certified EC PDF fetch and PDF → JSON. Engine C scrutiny is out of scope.
**Product constraint:** the portal session (cookies, captcha, search, print, PDF download) must run on the **end user's device**, so the portal's ~100 request/day limit and IP reputation attach to that user, not to our servers.

No passwords, cookies, CSRF tokens, captcha values or session ids appear in this document.

---


## Implementation status (1 Dec 2026, Asia/Calcutta)

Implemented on `fix/pr-lineage-citation-traversal-and-urban-tslr` (fine-tune on `93f668c`). No live portal hits were made for this work. Cookies, CSRF, and captcha answers are not written to docs, logs, or commits.

| Item | Status | Where |
|---|---|---|
| This design document | committed | `docs/DESIGN_DEVICE_SESSION_EC.md` |
| Pluggable captcha solver; default auto (OCR then Tk/CLI); official image shown for typed fallback | done | `engines/engine_b/ec_captcha.py`, hooked in `ECPortalClient.init_ec_session`; desktop note in `ai_legal_app.py` |
| Device-local hit ledger (used / 100, refuse to exceed) | done | `ec_request_ledger.py` (`record` refuses over budget, `status_line`); shown in the desktop app |
| Certified-window cache (`date_end` < `as_on_date`, in-window CERTIFIED only, sha256) | done | `engines/engine_b/ec_window_cache.py`, used by `ec_count_first.py` |
| PDF extractor: ZWSP, `pdf_sha256`, `parse_quality`, NIL/இல்லை PR empty | done | `pdf_deterministic_extractor.py` (engines A/B/C copies kept in sync) |
| Ingest user-downloaded EC PDFs with window dates + Phase-1 counts | done | `engines/engine_b/ec_ingest.py`, CLI `scripts/ec_ingest_client_pdfs.py` |
| Merge certified window PDFs into `FINAL_OUTPUT/Master_Property_EC_*.pdf` + `Final_EC_Ledger.json` | already present; ingest now calls it | `ec_final_output.write_final_output` |
| Request jitter | already present | `ec_timing.sleep_jitter` (used before a new session in the orchestrator) |
| Skip Engine B if the root deed was not fetched | already present | `run_scrutiny_pipeline.py` exits before Engine B when the deed fetch fails |

Default captcha mode is **auto**: OCR first (fresh official image + `checkCaptcha`, up to 5 attempts), then the typed prompt (Tk when a display is available, otherwise a CLI prompt). After 5 failed OCR attempts, if there is no display and no interactive terminal, the session fails cleanly as `CAPTCHA_UNSOLVED`. Set `AI_LEGAL_CAPTCHA_MODE=ocr` for OCR only, or `manual` to skip OCR and go straight to the typed prompt. A process-level `set_captcha_solver()` lets an extension or mobile shell supply its own prompt later. Captcha retries never trip the search/print circuit breaker; logs record attempt counts only. The cookie jar stays in the local process; nothing is relayed to a server.

## 1. Captcha-flow verdict (the other folder)

Bala saw the official TNREGINET captcha image in a front-end box and typed the code. That UX is real. It does **not** move portal traffic onto the user's IP.

### 1.1 What he actually ran (v2 UI — the working path)

Files: `engines/engine_a/engine_a_v2_ui.html`, `engines/engine_a/engine_a_api.py` (`/api/dev/captcha`, `/api/dev/verify_captcha`).

Exact flow:

1. The browser calls **our** server `GET /api/dev/captcha`.
2. **Our server** opens a `requests.Session` to `tnreginet.gov.in` (`EngineACore.create_session()`: GET the document-search page, scrape CSRF from the page JS).
3. **Our server** GETs `https://tnreginet.gov.in/portal/SimpleCaptcha` on that same session (this is when `JSESSIONID` is set — on the **server** cookie jar).
4. The server base64-encodes the image and returns `{ pre_session_id, captcha_image: "data:image/png;base64,…" }`. The official image is shown in `<img id="captchaImg">`. The user types the code.
5. The browser POSTs `{ pre_session_id, captcha_code }` to **our** server `POST /api/dev/verify_captcha`.
6. **Our server** POSTs `actionVal=checkCaptcha` (query string includes `captcha_val`, body has `_csrf`) and looks for `#true` in the response.
7. On success the server copies that session's cookies into `TNRSessionManager` and returns a `session_key`. Cookies, CSRF and the live `requests.Session` stay in **server process memory** (25-minute TTL).
8. `POST /api/extract` and the Engine B two-phase run then use that **server-side** session. `POST /api/ec/download_raw_pdf` does not even take a `session_key`: `RawECDownloader` opens **new** portal sessions from the server (and our / their `ECPortalClient.init_ec_session` still auto-solves captchas with RapidOCR).

Where each secret lives in this path:

| Item | Lives on |
|---|---|
| Captcha **image** | Fetched by server, displayed in the browser as a data URL |
| User's captcha **answer** | Typed in the browser, submitted to our server, then to the portal by the server |
| `JSESSIONID` / other cookies | Server cookie jar only. Never in the browser for the v2 path |
| CSRF | Scraped and stored on the server |
| `appTransId` | Produced later on the server when it runs the EC search/print (not part of the captcha step) |

**Verdict:** this is a **server proxy with a human captcha front-end**. Every portal hit — captcha fetch, captcha check, `getVillageDetails`, count search, `generatePdf` / `printEC`, PDF download — originates from **our server's IP**. The ~100/day limit and IP reputation stay on us. The front end only displays an image and collects keystrokes.

The comment on `/api/dev/captcha` even calls it a "Local test helper". It is not a device-side session.

### 1.2 The intended "browser relay" (incomplete, and still a proxy)

Files: `engines/engine_a/engine_a_ui.html` (`initCaptchaFlow` / `submitCaptcha`), `POST /api/init_session`, `session_manager.py`.

Intended idea:

1. The page sets `<img src="https://tnreginet.gov.in/portal/SimpleCaptcha?…">` directly (cross-origin image).
2. The page POSTs `csrf_token`, `cookies` (e.g. `JSESSIONID`) and `captcha_solved` to `/api/init_session`.
3. The server builds a `requests.Session` from those cookies and uses it for later extract/EC calls.

Why this does not achieve the product goal:

- **`window._tnr_csrf` and `window._tnr_cookies` are never assigned** in this HTML or in any JS/extension in that folder. The submit falls back to `csrf_token: "pending"` and `cookies: {}`. `/api/init_session` would reject `"pending"` against its CSRF format check, or would store an empty cookie jar. There is no Chrome-extension content script in the tree that injects those values.
- A normal web page / PWA **cannot read** `tnreginet.gov.in` cookies (`HttpOnly`, different origin). Loading the captcha as a third-party `<img>` may display pixels, but the session cookie is set on the portal origin and is not usable by our page's `fetch`.
- Even if an extension did copy cookies to our server, **all subsequent search/print traffic would still leave from our server** (cookie replay). That keeps the limit on our IP. The portal may also bind a session to the client IP / User-Agent, so replay from a different IP can fail.
- `/api/init_session` **does not** re-check the captcha with the portal. It just stores whatever cookies the client sent.

### 1.3 The one endpoint that does *not* hit the portal from the server

`POST /api/ec/ingest_client_pdfs` accepts already-downloaded certified PDFs, hashes them (SHA-256), and runs `ECMasterMerger` + `write_final_output`. Comment in the file: "ZERO server portal hits." This split is the right *shape* for an optional cloud parse step. As written it is not enough: it does not take Phase-1 counts, window dates, or identity metadata, and so cannot apply our in-window certification rules.

### 1.4 Security issues (do not copy as-is)

- Default API key `dev-key-change-me` is hardcoded in the v2 UI (`window.ENGINE_A_API_KEY || "dev-key-change-me"`) and is accepted if `ENGINE_A_API_KEYS` is unset. Download links append `?api_key=` (leaks into logs and Referer).
- Server listens on `0.0.0.0`. CORS lists placeholder origins and `allow_credentials=True`.
- All portal calls use `verify=False` (TLS certificate checks disabled).
- Cookies, CSRF and captcha answers are posted to and held in server memory. A server breach or log would expose live portal sessions.
- `/api/init_session` trusts client-supplied cookies without proving a captcha was solved on a session that those cookies belong to.
- `EngineACore.solve_captcha` (RapidOCR, up to 10–12 automated attempts) remains on the default Engine A / Engine B path. That is captcha circumvention, not a user-typed flow, and is unsuitable as the product default.
- `request_throttle.PortalResponseCache` writes 72-hour caches of portal responses under `.portal_cache/` — easy to commit or to reuse a stale error page.

`request_throttle.py` itself is only jitter + retry + that cache. It is not part of the captcha relay.

---

## 2. Shortlist: what to take for full EC generation

Only items that help **two-phase count-then-print, fresh session per window, certified PDF, in-window certification, PDF → JSON**, and a **device-side** session. Ranked for cherry-picks onto `93f668c`, not for a wholesale merge of `D:\My_Projects\Ai_legal`.

### Must-take (ideas / small modules; rewrite onto our tree, with tests)

| Item | Why |
|---|---|
| **Human captcha UI pattern** (the box Bala used): show the official `SimpleCaptcha` image, user types the code, we POST `checkCaptcha` and look for `#true`. | Required for a store/PWA/extension product. Take the *UX*, not the `/api/dev/captcha` server proxy. Hook it into `ECPortalClient.init_ec_session` as the default, with OCR only as a lab flag if we keep it at all. |
| **Device-owned HTTP session** (cookie jar stays on the device). | This is the actual requirement. Do not relay cookies to our servers. |
| **`/api/ec/ingest_client_pdfs` shape**, upgraded: client sends PDFs **plus** window dates, Phase-1 `countNoRecords`, survey/village/SRO, and SHA-256; server or local lib certifies in-window and merges. | The only other-folder API that correctly avoids server portal hits. Must be rewired to our `93f668c` certification (`in-window unique`, `OUT_OF_WINDOW_EXTRA`, split cap), not a naive merge. |
| **`ec_window_cache.py` idea**: cache *certified* windows whose `date_end` is strictly before today, keyed by `(sro, villages, surveys, start, end)`, and reuse the PDF (0 portal hits). | Saves the user's 100-hit budget when several plots share a survey. Safe only after our in-window certification, and the cache must live **on the device**. |
| **PDF extractor additions** already unique to the other tree: strip ZWSP (`U+200B/C/D`, BOM), compute `pdf_sha256` at extract time, `parse_quality` flags (parties / PR / extent / boundaries), treat NIL / இல்லை / "none" PR text as empty. | Improves PDF → JSON, no portal impact. Small, testable diffs on our extractor. |

### Nice (after the must-takes, still in EC scope)

| Item | Why |
|---|---|
| **`raw_ec_downloader.py` as a device-side orchestrator** (merge certified window PDFs into one `RAW_FULL_EC_….pdf`). | Useful output for the user. Keep two-phase + `93f668c` rules; inject a device HTTP/captcha port instead of `ECPortalClient.create_session()` on a server. |
| **Request jitter** (1.2–2.5 s, backoff on timeout) from `request_throttle.py`. | Be kind to the portal; we already have some timing — unify it on the device client. **Skip** the 72-hour response cache unless error pages and unrendered searches are excluded. |
| **Skip triggering EC when the deed/portal fetch failed** (their `engine_a_server.py` guard). | Avoids wasting the user's daily hits. |
| **Books 2/3/5/6 → `NOT_FOUND_ONLINE`.** | Product honesty, not needed for survey-wise EC itself. |

### Skip (for this phase)

| Item | Why |
|---|---|
| `/api/dev/captcha` + `/api/dev/verify_captcha` + `TNRSessionManager.create_from_client` | Server-side portal session. Defeats the IP-limit goal. |
| `/api/init_session` cookie relay | Incomplete, and still a proxy. Security hazard. |
| RapidOCR as the **product** default | ToS / legal risk; also fails silently and burns hits. Lab-only at most. |
| Their `ec_count_first.py`, `recursive_pr_engine.py`, initial-commit `title_scrutiny_engine.py` | Would undo in-window certification, PR citation traversal, and Engine C tracer. Overlay broke 62 of our tests. |
| `digital_scrutiny_engine` crawler / HTML EC / 200-entry split / auto-assigned "closest prior deed" as PR | Different, outdated EC path; not certified-PDF two-phase; can hammer the portal. |
| `testing_lab/` scratch scripts | Stale copies; some contain hardcoded captcha literals. Do not commit. |
| FastAPI "production" server as the place that talks to TNREGINET | Wrong tier. A server may later *parse* uploaded PDFs, never fetch them. |

---

## 3. Requirements for a device-side session architecture

### 3.1 Non-negotiable split

**Must run on the end-user device** (the process that holds the cookie jar and whose public IP the portal sees):

1. HTTP client with a cookie jar, TLS verification **on**, a normal browser User-Agent, and the official Referer / AJAX headers we already mirror.
2. Session start: GET the EC search page, extract CSRF, GET `SimpleCaptcha` on that same jar, **display the official image to the user**, accept their typed code, POST `checkCaptcha`, accept only a real `#true` (and only a visible `#incCaptcha` as a rejection — see our existing portal facts).
3. Phase 1: `getVillageDetails` prelude + count-only searches in **one** session (reused), no print.
4. Phase 2: **one brand-new session per window** (new cookies, new user-typed captcha), exactly one search, then `generatePdf` → `printEC` → `actionVal=directPrintDwnLoad` with the **result page's** `appTransId` (never `0`, never a previous window's id).
5. PDF download to local storage; SHA-256 of the bytes; reject error-page PDFs.
6. Persistent request ledger and circuit breaker on the device (IST day, budget ~100, captcha retries do not trip the breaker).
7. Optional device-local cache of **certified, immutable past** windows (`ec_window_cache` idea).

**May run in a shared library on the device, or (optional) on a server that never calls the portal:**

1. Query planner (union query, 3 villages, `k = ceil(C/160)` splits, min span, survey-row split, child-sum check).
2. PDF → JSON deterministic parser (`pdfplumber` / our extractor), identity guards, in-window classification.
3. Certification (`in-window unique == Phase-1 count`; `OUT_OF_WINDOW_EXTRA` kept for dedupe; `PDF_EXCEEDS_COUNT` only when the in-window set exceeds the count; split cap 2).
4. Master merge, FINAL_OUTPUT pack, coverage report.
5. UI for progress, resume, and "type this captcha".

If a server is used at all, the contract is: **device uploads PDFs + window metadata + hashes; server returns JSON / ledger.** No cookies, no CSRF, no captcha answers, no portal HTTP from the server.

### 3.2 Captcha UX on device (product)

- Every new portal session needs a captcha (Phase 1 once; Phase 2 once per print window). A 5-window property may ask the user to type 6 codes. Show a clear progress line: "Window 3 of 5 — enter the code from the official image."
- Never send the image or the code to our servers.
- Captcha OCR must not be the default in Play Store / App Store / extension / PWA builds.
- Resume must reuse the plan and only re-captcha sessions that are still needed (certified windows stay immutable).

### 3.3 Platform matrix

The portal does **not** send `Access-Control-Allow-Origin` for third-party sites. Cookies are `HttpOnly` on `tnreginet.gov.in`. That, not our code, decides what each shell can do.

| Shell | Can the portal session run on the user's IP? | Constraint | How we should talk to the portal |
|---|---|---|---|
| **Desktop Python** (our current app / a local helper) | **Yes.** `requests.Session` already does. | Must switch `init_ec_session` to a user-typed captcha UI (Tk or a small local window). TLS verify on. | First target. Same two-phase runner we have, with a captcha callback. |
| **Chrome extension** (Manifest V3) | **Yes**, if `host_permissions` include `https://tnreginet.gov.in/*`. Extension-context `fetch` is not bound by page CORS. | Service-worker lifetime; large PDFs; captcha UI in a popup/side panel. Do not inject cookies into a website our company hosts. | Port the HTTP adapter to JS/TS; planner/certifier as a shared module; keep PDFs in extension storage or downloaded files. |
| **Android (Play Store)** | **Yes**, via a native HTTP stack (OkHttp / Cronet) with its own cookie jar. | Do **not** rely on a WebView to scrape the portal (cookie and redirect fragility). Show captcha in a native `ImageView`. | Native adapter implementing the same HTTP port. Parse on device later, or upload PDFs to a parse-only service. |
| **iOS (App Store)** | **Yes**, via `URLSession` + `HTTPCookieStorage` in the app. | `WKWebView` + ITP is a poor cookie host. Prefer native `URLSession`, not a hidden WebView. | Same as Android: native adapter, captcha in-app. |
| **PWA / ordinary mobile or desktop browser tab** | **No.** A page on our origin cannot `fetch` `tnreginet.gov.in` (CORS) and cannot read its cookies. A third-party `<img>` of `SimpleCaptcha` does not give us a usable session. | A PWA can still **display plans, progress, and JSON**, and can **accept PDFs the user already has**. | Do not claim "PWA-only EC fetch." Offer: (a) manual / share-sheet PDF upload into the ingest path, or (b) PWA UI talking to a companion extension or native app that owns the session. A Trusted Web Activity that is only a UI over a native HTTP stack is an Android app, not a PWA. |

### 3.4 Portable core

Keep a **hexagonal** split:

- **Domain (portable):** planner, prelude/search/print *protocol description* (URLs, query-string vs body, `appTransId` overlay, count parsing, nil vs unrendered vs overflow), in-window certification, ledger rules, PDF → JSON.
- **Port (per platform):** `HttpClient` (cookie jar, TLS), `CaptchaPrompt` (show image bytes, return user text), `FileStore`, `Clock` (IST).

Language plan:

1. **Python remains the reference implementation** (what we already have at `93f668c`). Desktop and a local helper use it directly.
2. Extract a narrow **HTTP port** around `ECPortalClient` so `init_ec_session` takes `solve_captcha: Callable[[bytes], str]` instead of calling RapidOCR internally.
3. For extension / later mobile, port the **protocol + planner + certifier** to TypeScript (one codebase for the extension and for a future React Native shell). The PDF parser is the heavy piece: first milestone may parse on desktop Python, or on a parse-only service that only receives PDFs; a JS/WASM port of the extractor is a later milestone, not a blocker for "PDFs land on the device."
4. Do **not** introduce a central Python service that holds portal cookies "on behalf of" the app.

### 3.5 Recommended first target

**Desktop Python app on the user's PC**, with:

- the existing two-phase Engine B (`93f668c`) unchanged in rules;
- a visible captcha prompt (official image, user types the code) as the default session init;
- device-local request ledger + optional certified-window cache;
- output: window PDFs, SHA-256, certified JSON ledger, optional merged raw full EC PDF.

This already puts the limit on the user's IP. It is the same machine Bala uses today. A Chrome extension with `host_permissions` is the second target (covers "it should work in a browser" without pretending a PWA can cross-origin the portal). Play Store / App Store are the third, reusing the same protocol once the HTTP port is stable.

Playwright `browser` mode (already sketched in `ec_browser_fetch.py`, never run live) is a **desktop fallback**, not a multi-platform core.

### 3.6 Legal / ToS caution (not legal advice)

TNREGINET is a government portal. Its terms typically restrict automated access, misuse of sessions, and captcha circumvention. This design aims at a **user-driven assistant on the user's own device**: the user sees the official captcha and types it; requests come from their IP, within a conservative daily budget; we do not farm sessions in a data centre and we do not auto-solve captchas in store builds. That is closer to a careful personal tool than to a hosted scraper, but it is **not** a legal clearance. A lawyer should review the current portal ToS and app-store rules before a Play Store / App Store / extension release. Until then: no server-side portal traffic, no credential or cookie collection, no OCR in the product default, no commits of captcha values, cookies, or raw HARs.

---

## 4. Pointers into the other tree (read-only)

| Path | Role in this note |
|---|---|
| `engines/engine_a/engine_a_v2_ui.html` | Captcha box UX; calls `/api/dev/captcha` |
| `engines/engine_a/engine_a_api.py` | `/api/dev/*` proxy; `/api/init_session`; `/api/ec/ingest_client_pdfs`; `/api/ec/download_raw_pdf` |
| `engines/engine_a/session_manager.py` | Server-side cookie pool (do not copy) |
| `engines/engine_a/request_throttle.py` | Jitter useful; 72h cache not as-is |
| `engines/engine_a/engine_a_ui.html` | Incomplete browser-relay UI |
| `engines/engine_a/engine_a_core.py` | `create_session`, `CAPTCHA_URL`, RapidOCR `solve_captcha` |
| `engines/engine_b/ec_window_cache.py` | Certified past-window cache idea |
| `engines/engine_b/raw_ec_downloader.py` | Merge-window-PDFs wrapper |

Our reference remains `docs/DESIGN_EC_FETCH_FOR_REVIEW.md` and Engine B at `93f668c`.
