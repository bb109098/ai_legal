# Cursor note — eservices.tn.gov.in integrated land records API (rural + urban)

**Status:** static / public-JS discovery on 4 Dec 2026 (16:07–16:45 IST, Asia/Calcutta). **Draft for review. Do not wire into Engine A/B, AI_Patta, or any background fetch in this pass.** Do not mint tokens, do not solve captchas, and do not call extract endpoints.

This note is for the person (or Cursor agent) working in `D:\ai_legal_clean` or `D:\Cursor_Workspace\ai_legal`, branch `fix/pr-lineage-citation-traversal-and-urban-tslr`.

Evidence: `docs/logs/2026-12-04_tn_nilam_calling_method.md` §10. Discovery was from the public website HTML/JS only, plus one unauthenticated `GET /api/menu/open?id=8` that returns a redirect path. No cookies, JWTs, OTPs, phone numbers, captcha answers, or `secretKey` values are recorded here.

This portal is **not** a captcha-free twin of the urban TSLR PDF route in `docs/CURSOR_NILAM_TSLR_CAPTCHA_FREE.md`. Every land extract on this site is gated by a mobile OTP, a captcha, or both.

## 1. What this site is

Citizen land-records portal at `https://eservices.tn.gov.in` (nginx). Unauthenticated `/` redirects to `/login/CitizenServices.html` (“Government Portal - Citizen Services”).

One HTML form, `/login/ViewChitta.html` (title: “Patta / Chitta Form”), is reused for every extract type listed below — rural patta/chitta, A-register, FMB, urban TSLR, **Integrated Land Record (ILR, rural + urban on one form)**, verify, poramboke, patta order copy, application status, and F-line. The page script `/login/js/dropdown.js` (~117 KB) holds the API client. A sibling script `ViewChitta.js` is referenced but returned HTTP 404 at discovery time; the live logic is in `dropdown.js`.

The same tree also exists under `/eservices_demo/` (same `dropdown.js` hash). `GET /api/menu/open?id=8` returned a redirect path of `null/eservices_demo/login/ViewChitta.html` — the `null` prefix is a missing base-URL on the server, not a real host. The working pages are:

- `https://eservices.tn.gov.in/login/ViewChitta.html`
- `https://eservices.tn.gov.in/eservices_demo/login/ViewChitta.html`

The typo host `tneservices.tn.gov.in` did not complete TLS (unexpected EOF). Use `eservices.tn.gov.in`.

Apply Online Patta Transfer on the landing page is a plain link out to `https://tamilnilam.tn.gov.in/citizen/` (separate site, not this `/api` surface).

## 2. How a service is opened

Landing-page cards call `openMenu(id)`, which is:

`GET https://eservices.tn.gov.in/api/menu/open?id={id}` with `credentials: include` and **no** Bearer header in the JS.

A 200 JSON envelope looks like `{ statusCode: true, message: "Success", status: 200, path: "/api/menu/open", data: { redirectUrl: "…" } }`. The browser then goes to `data.redirectUrl`. The call sets session cookies (not recorded). `ViewChitta.html` then calls `GET /api/menu/current` (cookies, no Bearer in the JS). If that fails or the id is not in `1..11`, the page redirects to `error.jsp`. On success it sets `#formType`, `#actionid`, and which form blocks are visible, then loads the district dropdown.

| Menu id | Landing-page label | `#formType` | `#actionid` | Rural / urban |
|---|---|---|---|---|
| 1 | View Patta / Chitta / FMB (Rural / Natham) | `Chitta` | `AC01` | Rural / Natham |
| 2 | View A-Register Extract (Rural / Natham) | `Areg` | `AC02` | Rural / Natham |
| 3 | Verify Patta / Chitta (Rural / Natham) | `V_Chitta` | `AC07` | By reference number (not a location cascade) |
| 4 | Verify Government/Private Land (Rural / Natham) | `Poramboke` | `AC11` | Rural / Natham |
| 5 | FMB Sketch (Rural / Natham) | `fmb` | `AC03` | Rural / Natham |
| 6 | TSLR Extract | `TSLR` | `AC04` | Urban |
| 7 | TSLR Sketch - Urban | `TSLR_map` | `AC05` | Urban |
| 8 | Integrated Land Record | `ilr` | `AC08` | **Both** (see §5) |
| 9 | Application Status | `application_status` | `AC09` | Application id, not a survey |
| 10 | View Patta Order Copy | `p_copy` | `AC06` | Application id |
| 11 | F-Line Sketch | `fline` | `AC10` | Application id |

## 3. Auth flow (high level — no secret values)

Every “logged-in looking” call after the menu open uses the same three layers. Describe them; do not implement a helper that mints a session.

1. **CSRF.** `GET /csrf` (or `/csrf/` after a 301) with `credentials: include`. The JS first reads `data.token` from the JSON body, then overwrites the in-page value with the `XSRF-TOKEN` cookie. Subsequent POSTs send header `X-XSRF-TOKEN` with that cookie value.

2. **General Bearer.** `GET /api/auth/token` with `credentials: include` and a **static `secretKey` header that is embedded in the public JS** (same value in `/login/js/dropdown.js` and `/login/js/feesdetails.js`). The JSON field `data.token` is cached in page memory and sent as `Authorization: Bearer …`. This is a short-lived guest JWT, not a citizen password. **Do not copy, log, or commit the `secretKey` or any minted JWT.**

3. **Replay headers.** Protected calls also send `timestamp` (JS `Date.now()`) and `nonce` (`Date.now() + '-' + Math.random().toString(36).substring(2, 15)`). Some FormData bodies repeat `timestamp` and `nonce`. Cookie jar is included (`credentials: include`).

**OTP mint (only for OTP-gated services).** After the citizen enters a mobile number, the page calls `POST /api/auth/otp-token` with the **general** Bearer plus FormData `mobileno` (and timestamp/nonce). The body returns `json.data.otpToken`. That value is used as the Bearer **only** on `POST /api/getotp` and `POST /api/VerifyOtp`. After a successful verify (`json.data.verifyStatus === "true"` and `statusCode === true`), extract calls go back to the **general** Bearer. The verified OTP value is sent in the extract body as `ono` (JSON) or `otpno` (order-copy FormData). `ono` is the OTP, not an order number.

The site `Referrer-Policy: strict-origin` is why a DevTools capture of `POST /api/getIlrLandDetails` can show `Referer: https://eservices.tn.gov.in/` with no path.

## 4. Endpoint table

Base: `https://eservices.tn.gov.in/`. Unless noted, authenticated calls use the general Bearer + `X-XSRF-TOKEN` + `timestamp` + `nonce`. Field names only; never put real mobile numbers, OTPs, or tokens in code, tests, or logs.

| Method | Path | Body / query (field names) | UI gate before the call | Notes |
|---|---|---|---|---|
| GET | `/csrf` | — | None | Public CSRF bootstrap. |
| GET | `/api/auth/token` | header `secretKey` (static, in public JS) | None in the JS | Mints the general Bearer. Do not call from our tooling. |
| POST | `/api/auth/otp-token` | FormData: `timestamp`, `nonce`, `mobileno` | Mobile number entered | Mints the OTP-scoped Bearer. Uses general Bearer. |
| POST | `/api/getotp` | FormData: `timestamp`, `nonce`, `dist`, `tlk`, `vill`, `sur`, `sub`, `mobileno`, `action_id`, `lang`, `formtype` | Location (or ref) fields + mobile; **Bearer is the otp-token** | Sends the SMS. Errors include `lim_exce`, `mobno_fal`. 2-minute resend timer in the UI. |
| POST | `/api/VerifyOtp` | FormData: `timestamp`, `nonce`, `mobileno`, `otp_no`, `action_id` | OTP typed; **Bearer is the otp-token** | `verifyStatus`: `true`, `otp_false`, `limit_exe`, `mobno_fal`. |
| POST | `/api/CaptchaArith` | FormData: `timestamp`, `nonce`, and either `identifier` or `mobileno` | After OTP for Chitta/Areg/order-copy; on load for poramboke / status / F-line | Image is `data.statusCode` (base64 PNG). Store key in `data.captchaKey`. |
| POST | `/api/getAudioCaptcha?identifier=` | query `identifier` | Captcha already loaded | Audio twin. HTTP 410 when the cached captcha expired. |
| GET | `/api/menu/open?id=` | query `id` | None in the JS | Returns `redirectUrl`. Unauthenticated in the JS. Called once in this pass for id `8`. |
| GET | `/api/menu/current` | — | Session cookie from menu/open | Selects formType. Failure → `error.jsp`. |
| POST | `/api/data` | FormData cascade: `lang`, `timestamp`, `nonce`, `form_type`, plus the parents already chosen: `dist`, `tlk`, `vill`, `ward`, `block`, `sur`, `ltype`, `area_flag` (subset depends on the step) | General Bearer + CSRF only **in the JS** (no OTP, no captcha) | Master data: districts, taluks, villages/towns, wards, blocks, survey nos, subdivs. **Not live-tested** (would require minting a Bearer). Unknown whether the server also requires the menu session cookie. |
| POST | `/api/getIlrLandDetails` | JSON, `Content-Type: application/json`. Fields in §5 | **OTP required.** No captcha in this submit path | Menu 8 only. Success body is **not** JSON (UI treats non-JSON as success and opens a result window). Failure is JSON `{ statusCode: false, message }`. An owner-observed 200 had `content-type: text/plain;charset=UTF-8`. **Do not call.** |
| POST | `/api/getLandDetails` | JSON. Shared by Chitta, Areg, FMB, TSLR, TSLR_map, Poramboke. Fields in §6 | Chitta/Areg: **OTP + captcha**. FMB/TSLR/TSLR_map: **OTP, no captcha**. Poramboke: **captcha, no OTP** | HTML/text result opened in a new window, except FMB / TSLR_map (CollabLand token, §7) and Poramboke (JSON, then `verify_poramboke_result.jsp`). |
| POST | `/api/getLandDetailsNameWise` | JSON: `district`, `taluk`, `village`, `ltype`, `opt_type`, `survey`, `subdiv`, `pattano`, `name`, `lang`, `ono`, `mobileno` | OTP (Chitta search-by-name pre-step) | Returns a list of owner / patta-no rows; citizen then submits one row to `getLandDetails`. |
| POST | `/api/VerifyPattaChittaTSLR` | JSON: `formtype`, `refno`, `lang`, `ono`, `mobileno` | **OTP, no captcha** | Menu 3 (`V_Chitta`). |
| POST | `/api/getOrderCopy` | FormData: `timestamp`, `nonce`, `applicationid`, `mobileno`, `otpno`, `captEntr`, `identifier`, `lang` | **OTP + captcha** | Menu 10. Opens a PDF in a new tab. |
| POST | `/api/getApplicationStatus` | FormData: `timestamp`, `nonce`, `applicationid`, `captEntr`, `identifier`, `lang` | **Captcha, no OTP** | Menu 9. |
| POST | `/api/getFieldBoundaryMap` | FormData: `timestamp`, `nonce`, `applicationid`, `captEntr`, `identifier`, `lang` | **Captcha, no OTP** | Menu 11 (F-line). |
| POST | `/api/getFeeDetails` | FormData: `timestamp`, `nonce`, `type`, `dist`, `tlk`, `month`, `year`, `servicetype`, optional `landtype`, `lang` | General Bearer + CSRF; no OTP in the JS | Fee table on `/login/feedetails.html`, not an extract. `type` is rural vs urban. |
| POST | `/api/getUrbanTaluks` | FormData: `timestamp`, `nonce`, `dist`, `lang` | General Bearer + CSRF | Fees page urban taluk list (separate from `/api/data`). |
| GET | `/api/downloadCircular?file=` | query `file` | Fees/landing JS: either a plain navigation or a Bearer GET | Circular PDF. The authenticated variant uses the same four headers as other APIs. |
| GET | `/dashboard/` | — | None observed | Returns a **PostgREST** OpenAPI document (swagger 2.0, “standard public schema”), not the citizen UI. Schema includes an SMS/OTP log table and an RPC `gettaluk`. **This is not the land-records API. No rows were fetched. Do not query it.** Treat as accidental exposure. |

`HEAD /api/getIlrLandDetails` without a session returned **403** (expected). `HEAD /api/` returned 403. `HEAD /api/auth/token` and `HEAD /api/menu/open` (no query) returned 500. `robots.txt` / `sitemap.xml` returned 403.

## 5. `POST /api/getIlrLandDetails` field meanings

JSON body built by `getFormIlr(formtype)` in `dropdown.js`. `formtype` is `"ilr"`.

| Field | Meaning |
|---|---|
| `district` | District code from `#district` |
| `taluk` | Taluk code from `#taluk` |
| `village` | Village **or** town code. For menu 8 the dropdown value is `{code}/{R\|U}`; the request sends only the code (split on `/`) |
| `area_flag` | `"R"` rural or `"U"` urban, copied from the village value suffix into `#areaflag` when the village changes |
| `ltype` | Rural only: selected `landtype` radio (rural vs natham). Empty for urban |
| `opt_type` | Rural: hard-coded `"sur"` (survey-wise). Empty for urban |
| `survey` | Rural: `#surveyno`. Urban: `#surveyno_urb` |
| `subdiv` | Rural: `#subdvnno`. Urban: the part before `:` in `#subdvnno_urb` |
| `ward` | Urban only: `#wardno`. Empty for rural |
| `block` | Urban only: `#blockno`. Empty for rural |
| `reg_flag` | Urban only: the part after `:` in `#subdvnno_urb`. Empty for rural |
| `formtype` | `"ilr"` |
| `mobileno` | Citizen mobile (placeholder in any example: `<MOBILE>`) |
| `lang` | `"en"` or `"ta"` |
| `ono` | The verified OTP value (placeholder: `<OTP>`). **Not an order number.** |

Rural vs urban on this one form: after districts → taluks → villages, a menu-8 village option carries `R` or `U`. `R` shows land-type + rural survey/subdiv. `U` shows ward → block → urban survey → urban subdiv, and does not ask for land type.

Submit happens only after Get OTP → Verify OTP. Captcha is **not** shown for menu 8 and is **not** sent on this request.

## 6. Other extract body shapes (`/api/getLandDetails`)

Shared endpoint; `formtype` selects the product.

**Chitta** (`getFormapi`): `district`, `taluk`, `village`, `ltype`, `opt_type` (`sur` / `pt` / `name`), `survey`, `subdiv`, `pattano`, `name`, `formtype`, `lang`, `ono`, `mobileno`, `captcha` (from `#captEntr`), `identifier` (captcha key). Search-by-name first calls `getLandDetailsNameWise` (no captcha fields), then this endpoint with a chosen `pattano`.

**Areg:** same location fields + `ltype`, `formtype`, `lang`, `ono`, `mobileno`, `captcha`, `identifier` (no `opt_type` / `pattano` / `name`).

**FMB:** `district`, `taluk`, `village`, `ltype` (`N` if the FMB natham box is checked, else `R`), `survey`, `subdiv`, `formtype`, `lang`, `ono`, `mobileno`. No captcha. Success is handled as a CollabLand map token (§7).

**TSLR / TSLR_map (urban):** `district`, `taluk`, `village` (town), `ward`, `block`, `survey`, `subdiv`, `formtype`, `reg_flag`, `lang`, `ono`, `mobileno`. No captcha. `TSLR` opens an HTML/text result window; `TSLR_map` is a CollabLand token (§7).

**Poramboke:** `timestamp`, `nonce`, `district`, `taluk`, `village`, `ltype`, `survey`, `subdiv`, `captcha`, `identifier`, `language` (not `lang`), `formtype: "Poramboke"`. No `ono` / `mobileno`.

## 7. CollabLand from this portal (different from the TN Nilam app)

For `formtype` `fmb` and `TSLR_map`, `getLandDetails` is expected to return a token (plain text or JSON `data` / `data.token`). The page opens a new tab:

- Rural FMB default: `https://collabland-tn.gov.in/APIServices/rest/Collabland/FMBReportToken?state=33&token=…`
- Urban TSLR sketch: `https://collabland-tn.gov.in/CollabLandUrban/rest/Collabland/FMBReportToken?state=33&token=…`

`state=33` is hard-coded (Tamil Nadu). The token itself must not be logged or committed.

This is **not** the contract used by the official TN Nilam Android app (see log §9.4), which points at `/CollabLandService/ApprovedMap/ViewMap/pdf/` and does **not** call this `FMBReportToken` API. Do not mix the two.

## 8. What is and is not captcha / OTP free

| Surface | OTP | Captcha | Use as a background helper? |
|---|---|---|---|
| Menu open / current, CSRF bootstrap | No | No | Path discovery only |
| `GET /api/auth/token` | No | No | Do not mint from our code |
| `POST /api/data` (and fees `getUrbanTaluks` / `getFeeDetails`) | No in the JS | No in the JS | Master-data / fee tables only. Not proven without a Bearer. Still not an extract |
| ILR `getIlrLandDetails` | **Yes** | No | **No** |
| FMB / TSLR / TSLR_map / Verify (`V_Chitta`) | **Yes** | No | **No** |
| Chitta / A-register / patta order copy | **Yes** | **Yes** (after OTP) | **No** |
| Poramboke / application status / F-line | No | **Yes** | **No** (not a patta/ILR extract in any case) |

There is **no** captcha-free, OTP-free path here to a patta, chitta, A-register, ILR, TSLR extract, or FMB sketch.

## 9. Open questions

1. Does `POST /api/data` accept a freshly minted general Bearer alone, or does the server also require the `menu/open` session cookie? Not tested.
2. Exact success payload of `getIlrLandDetails` (HTML, XML, or some other text). Owner-observed `content-type` was `text/plain;charset=UTF-8`. We did not fetch a body.
3. Whether `ono` is checked server-side as a just-verified OTP bound to `mobileno` + `action_id` (the UI clearly intends that).
4. Why `/login/ViewChitta.js` 404s; confirm it stays unused.
5. Whether `/login/` vs `/eservices_demo/` can drift, given the `null/eservices_demo/…` redirect prefix.
6. Daily / per-mobile limits (`lim_exce` / `limit_exe` exist in the JS). Numeric caps are unknown.
7. Rural ILR `ltype` values beyond what the radios send, and the meaning of urban `reg_flag` (the subdiv dropdown suffix).
8. `/dashboard/` PostgREST exposure — for the portal operator, not for us to probe.

## 10. Recommended next step

**Do not wire `getIlrLandDetails` (or the other extract POSTs) into the product.** This portal is a citizen OTP (and sometimes captcha) flow, not a captcha-free government data API.

If ILR from this site is needed later, it would be a **user-operated** browser flow (the citizen enters the mobile OTP), not a background helper. That would need an explicit go and a separate design.

The useful leftover from the Nilam watch (AL-18) is still the **FMB CollabLand ViewMap parameter contract**, which is a different path from the eServices `FMBReportToken` URL. Leave Chitta / FMB as-is until that contract is known, or until the owner picks a different source.

## 11. What was and was not called in this pass

**Called (public, low volume):** homepage and linked CSS/JS; `/login/ViewChitta.html` (and the demo twin); `dropdown.js`, `feesdetails.js`, `common.js`; a handful of HEAD path probes; one `GET /api/menu/open?id=8` (redirect path only).

**Not called:** `/api/auth/token`, `/api/auth/otp-token`, `/api/getotp`, `/api/VerifyOtp`, `/api/CaptchaArith`, `/api/data`, `POST /api/getIlrLandDetails`, `/api/getLandDetails` and the other extract POSTs, any `/dashboard/` table or RPC, and nothing that solves a captcha or submits an OTP.
