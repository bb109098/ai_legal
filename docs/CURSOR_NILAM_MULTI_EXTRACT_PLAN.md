# Cursor note — TN Nilam multi-extract inventory (FMB, patta, A-register, rural, natham, urban)

**Status:** APK inventory complete. Light live probes on 4 Dec 2026, 14:08–14:11 IST (Asia/Calcutta). **Draft for discussion. Do not wire production Engine A/B or AI_Patta in this pass.** Helper modules + fixture tests only, and only for routes already proven captcha-free.

This note is for the person (or Cursor agent) applying work in `D:\ai_legal_clean` or `D:\Cursor_Workspace\ai_legal`, branch `fix/pr-lineage-citation-traversal-and-urban-tslr`.

Related:

- Calling-method log (including this pass): `docs/logs/2026-12-04_tn_nilam_calling_method.md` §8
- Proven urban TSLR helper: `docs/CURSOR_NILAM_TSLR_CAPTCHA_FREE.md`

Personal extract PDFs stay under gitignored `output/` and **must not be committed**.

## 1. Goal

Find whether each Nilam-related extract the official TN Nilam app exposes has a **captcha-free** route, the same way urban TSLR does via `getTSLRExtractPdf`. Inventory every product, probe lightly, and tell Cursor how each one works and which inputs it needs.

## 2. What the app actually offers

TN Nilam (`com.phonegap.TAMILNILAM` 15.1.3) is a Flutter app. All extract URLs come from `assets/flutter_assets/assets/json/config.json` (pulled APK under gitignored `captures/raw/nilam_apk/`). There is **no separate “Patta” menu** and **no separate “Natham extract” endpoint**.

English menus (Tamil twins exist for each):

| App menu | Product in our terms | Host |
|---|---|---|
| Town Survey Land Register Extract | Urban TSLR | `urbantamilnilam.tn.gov.in` |
| TSLR Sketch | Urban block / TSLR map PDF | `collabland-tn.gov.in` (urban) |
| A-Register Extract | Rural A-register | `tamilnilam.tn.gov.in:8080` |
| Chitta Extract | Rural patta / chitta (Patta No **or** Survey No) | `tamilnilam.tn.gov.in:8080` |
| Type of Land (Rural) | Government / private land-type (A-register variant) | `tamilnilam.tn.gov.in:8080` |
| FMB Sketch | Rural FMB / approved map PDF | combo on `:8080`, PDF on `collabland-tn.gov.in` |
| Correlation, Resurvey, Application Status | Lookups / status, not extracts | urban and/or rural hosts |

**Natham** is a **filter on rural geography**, not its own document API. Chitta’s LGD display includes `nathamRural`. Taluk XML from the rural combo includes a `natham_enabled` attribute (`Y` or `null`). The app strings include `Select Rural/Natham`, `ruralNatham`, `natham_enabled`. Use the same A-register / Chitta / FMB endpoints; choose Rural vs Natham when listing villages.

**Rural patta** in this app **is Chitta Extract**.

## 3. Inventory (from the APK, then probed)

Method is `POST` `application/x-www-form-urlencoded` unless noted. Combo and extract responses on both Nilam hosts are XML (`text/xml` or `application/xml`). No login and no `Set-Cookie` were seen on any probe in this pass. Use an ordinary **browser** User-Agent.

| Product | Host + path | Method | Captcha in name/config? | Captcha-free? | Notes |
|---|---|---|---|---|---|
| Urban combo loaders | `https://urbantamilnilam.tn.gov.in/mobileurbantamilnilam/getDistrict` (and `getTaluk`, `getTown`, `getWard`, `getBlock`, `getSurveyNo`, `getSubDivNo`; Tamil `*_t` twins) | POST | No | **Yes** (already proven) | Keys: `district`, `taluk`, `town`, `ward`, `block`, `surveyno`, `subdivno`. Empty body is enough for `getDistrict`. |
| Urban TSLR extract | `…/getTSLRExtractPdf` then GET `Fileurlpath` | POST + GET | No (this path) | **Yes** (already proven) | Main route. Sample PDF: `output/nilam_tslr_probe_20261204_135122/TslrExtractMobile_15_01_002_017_0014_13_0.pdf` (gitignored). |
| Urban TSLR extract (captcha) | `…/getTSLRExtractWithCaptcha`, `…/getTSLRExtract_t` + `…/getCaptchaNew` | POST | **Yes** | **No** | Fallback only, off by default. Same `captcha=false` XML without a captcha. |
| Urban TSLR sketch | `https://collabland-tn.gov.in/CollabLandServiceUrban/BlockMap/ViewMap/pdf` | GET? (unproven) | Form still shows “Enter Captcha” and points `Land_urban` at `getTSLRExtractWithCaptcha`; `PDF_URL` is this CollabLand path | **Unproven** | Bare URL and a path built from the known survey 13/0 codes both returned HTTP 404. Param contract not yet known. |
| Rural combo loaders | `http://tamilnilam.tn.gov.in:8080/tnilam_MobileApp_Captcha/DistrictEnglish` (and `TalukEnglish`, `VillageEnglish`, `getSubDivNo`; Tamil twins) | POST | Path contains `Captcha`, but loaders have no captcha field | **Yes** (proven this pass) | **Keys are PascalCase: `DistrictCode`, not `district`.** `DistrictEnglish` with an empty body returns all 38 rural districts as XML, no cookie. `TalukEnglish` + `DistrictCode=15` returns Trichy taluks, each with `natham_enabled`. |
| Rural A-register | `…/AregisterEnglish` (Tamil: `AregisterTamil`) | POST | **Yes** (`Captcha` + `getCaptcha`) | **No** on this path | Empty body **and** a body with fields but no captcha both return `<captcha><response name='Captcha' value='false'/></captcha>`. No PDF. |
| Rural A-register Pdf twin | `…/AregisterEnglishPdf` and `http://tamilnilam.tn.gov.in:8080/tnilam_MobileApp/AregisterEnglish` | POST | n/a | **Not found** | Both HTTP 404. There is no `tnilam_MobileApp` sibling context (without `_Captcha`) and no `*Pdf` twin on the obvious names. |
| Rural Chitta / patta | `…/ChittaExtractEnglish` (Tamil: `ChittaExtractTamil`) | POST | **Yes** (`Captcha` + `getCaptcha`) | **No** on this path (same gate as A-register) | Empty body: `captcha=false`. A-register already showed the same gate with fields, so Chitta was not re-hit with fields. Inputs: Patta No **or** Survey No, plus District/Taluk/Village and optional Rural/Natham. |
| Type of land (rural) | `…/AregisterGovPriEnglish` (Tamil: `AregisterGovPriTamil`) | POST | **No captcha field** in the form | **Inconclusive** | Empty body and a body with fields both returned HTTP 500 (generic Tomcat page, no useful message). Do not treat as proven, and do not keep retrying. |
| Rural FMB sketch | Combo on `:8080`; submit `https://collabland-tn.gov.in/CollabLandService/ApprovedMap/ViewMap/pdf` | GET/POST unproven | **No captcha field** on the FMB form | **Unproven** | Bare URL, trailing slash (in libapp), path `/15/…/1/0`, and query `?district=&taluk=&village=&surveyno=&subdivno=` all HTTP 404. Public host, but the working parameter contract is not yet known. |
| Correlation / resurvey | `https://urbantamilnilam.tn.gov.in/mobileurbantamilnilam/getCorrelation`, `getCorrelationUrban`, `getCorrelationCombine` | POST | No | **Contract known; success list not captured** (4 Dec 2026, §11) | Rural→urban needs `rdistrict` `rtaluk` `rvillage` `rsurveyno` `rsubdivno` `lang`. Urban→rural needs the urban TSLR chain plus `flag` and `lang`. Survey alone is not enough. See `docs/CURSOR_NILAM_CORRELATION.md`. |
| Application status | Rural `ApplStatusEnglish` / `ApplStatusTamil`; urban `getApplicationStatus` | POST | No captcha in form | **Not probed** this pass | Input: application id. Not an extract. |
| Splash / about | `https://tnlandsurvey.tn.gov.in/` | GET | — | n/a | About-us only. |

**Live call count this pass: 22** (slightly over the ~15–20 cap). The extra confirmation was required after `district=15` failed on the rural combo (`Enter valid DistrictCode`) and `DistrictCode=15` succeeded. No further cascade, no further extracts, and no captcha was fetched or solved.

## 4. How each product works

### 4.1 Urban TSLR (main route — already specified)

Follow `docs/CURSOR_NILAM_TSLR_CAPTCHA_FREE.md`. HTTPS, short lowercase keys, `getTSLRExtractPdf` → GET `Fileurlpath`. Ward **code** is required when `getWard` omits the name. Captcha endpoints stay fallback-only, off by default.

Sample codes (Trichy, already used): district `15`, taluk `01`, town `002`, ward `017`, block `0014`, survey `13`, subdiv `0` (old survey 173-2H).

### 4.2 Rural combo (open, no captcha)

Base: `http://tamilnilam.tn.gov.in:8080/tnilam_MobileApp_Captcha/`

Walk `DistrictEnglish` → `TalukEnglish` → `VillageEnglish` → `getSubDivNo`. POST form-urlencoded. HTTP 200, `text/xml`, no cookie.

Title row: `name='00'` or `name='Title'` with a `--Select …--` or error value. Data rows: `name` is the **code**, `value` is the **display name**.

**Request keys are not the urban ones.** `TalukEnglish` with `district=15` returns `Enter valid DistrictCode`. `TalukEnglish` with `DistrictCode=15` returns the taluk list. Use:

| Step | Path | POST fields (proven or strongly inferred) |
|---|---|---|
| 1 | `DistrictEnglish` | _(empty body is enough — proven)_ |
| 2 | `TalukEnglish` | `DistrictCode` (**proven**) |
| 3 | `VillageEnglish` | almost certainly `DistrictCode` + `TalukCode` (not live-confirmed; do not guess in production) |
| 4 | `getSubDivNo` | almost certainly those plus `SurveyNo` or `surveyno` (not live-confirmed) |

Trichy rural district code is also **15** (same number as urban, different host). Example taluks from `DistrictCode=15`: Lalgudi `02`, Manachanallur `06`, Manapparai `03`, Marungapuri `10`, Musiri `04`, Srirengam `07`, Thiruverumbur `09`, Thottiam `08`, Thuraiyur `05`, Tiruchirappalli East `11`. Most of these have `natham_enabled='Y'`; Tiruchirappalli East has `natham_enabled='null'`.

HTTP only, port **8080**. There is no proven HTTPS twin on this context. Product code should treat this as a cleartext hop and not log response bodies that contain owner names.

Tamil loaders (`DistrictTamil`, …) should return the same codes with Tamil names. English is enough for v1.

### 4.3 Rural A-register and Chitta / patta (captcha required on the named paths)

Both official extract paths live under `tnilam_MobileApp_Captcha` and behave like urban `getTSLRExtractWithCaptcha`: without a captcha they return HTTP 200 and

```xml
<landrecords><captcha><response name='Captcha' value='false'/></captcha></landrecords>
```

No PDF, no cookie. The same response appears with an empty body and (for A-register) with fields and no captcha, so the gate runs first.

Likely POST fields (from form labels + libapp identifiers; **not all live-confirmed**):

- A-register: `DistrictCode`, `TalukCode`, `VillageCode`, `SurveyNo` (or `surveyno`), subdivision (`SubDivision` / `SubdivisionNo` / `subdivno`), `captcha`
- Chitta: the same, plus `PattaNo` (or `pattaNo` / `pattaNoh`). Patta number **or** survey number. Optional Rural/Natham filter (`ruralNatham` / `nathamRural`).

`getCaptcha` issues the captcha. Do not call it from CI. Do not OCR. Do not log captcha images or answers.

**No captcha-free twin was found** on the obvious names (`AregisterEnglishPdf`, sibling context `/tnilam_MobileApp/`). Do **not** point any Engine A/B fetch at `AregisterEnglish` or `ChittaExtractEnglish` as a main route. If a later pass finds a Pdf-style twin (as with `getTSLRExtractPdf`), that becomes the main route and these stay fallback.

### 4.4 Type of land (rural)

`AregisterGovPriEnglish` has **no captcha control** in the form, which is why it was worth probing. Both empty and fielded POSTs returned HTTP 500. Status: inconclusive. Do not keep hitting it until we have a fixture or a one-shot owner-approved retry with confirmed combo codes and confirmed field names.

### 4.5 FMB and urban TSLR sketch (CollabLand)

The app does **not** use the eServices token API (`/APIServices/rest/Collabland/FMBReportToken`, OTP + bearer). It points straight at:

- Rural: `https://collabland-tn.gov.in/CollabLandService/ApprovedMap/ViewMap/pdf` (libapp also has a trailing slash)
- Urban sketch: `https://collabland-tn.gov.in/CollabLandServiceUrban/BlockMap/ViewMap/pdf`

The FMB form has no captcha field; urban TSLR sketch still shows a captcha box because it also references `getTSLRExtractWithCaptcha`.

Light probes (OPTIONS, GET bare, GET trailing slash, GET path segments, GET query string, and urban path `/15/01/002/017/0014/13/0` for the known survey 13/0) all returned **HTTP 404**. So:

- The host is public (TLS, no login wall on these 404s).
- The **working parameter contract is not proven**. Do not invent path or query shapes in production code.
- A later pass should reconstruct the URL from libapp more carefully, or watch **one** owner-started FMB/sketch action (pktmon / approved capture, no HTTP Toolkit, no unpinning) and then probe once.

eServices FMB (`ltype` = `R` rural or `N` natham, plus OTP) is a different product path. Out of scope until the mobile ViewMap contract is known.

### 4.6 Natham

Do **not** build a separate Natham client. There is no Natham host and no Natham extract path in this APK.

- Chitta: show a Rural/Natham selector (`nathamRural` in LGD display).
- Rural combo: read `natham_enabled` on taluk (and likely village) rows; if `null`/`N`, do not offer Natham for that place.
- Then call the same Chitta / A-register / FMB endpoint.

If a future property is Natham and Chitta still demands a captcha, that is the same captcha problem as rural patta, not a missing host.

## 5. Inputs per product (for helpers)

| Product | Required inputs | Optional / notes |
|---|---|---|
| Urban TSLR | District, taluk, town, **ward code**, block, survey, subdiv (names or codes) | Ward **code** required when the ward list omits the name. |
| Urban TSLR sketch | Same urban codes, once the CollabLand contract is known | Do not implement until a PDF is proven. |
| Rural A-register | District, taluk, village, survey, subdiv | Blocked on captcha on the known path. |
| Rural Chitta / patta | District, taluk, village, **and** (patta number **or** survey [+ subdiv]) | Rural vs Natham filter. Blocked on captcha on the known path. |
| Type of land | District, taluk, village, survey | Inconclusive (HTTP 500). |
| Rural FMB | District, taluk, village, survey, subdiv | Combo is open; PDF contract unproven. |
| Natham | Not a separate input set | A Rural/Natham flag on the rural products above. |

Resolve names to codes the same way as the TSLR note: exact match, then unique fuzzy; fail if ambiguous. After a PDF, parse the certificate header and check it against the requested codes.

## 6. Recommended helper modules (first patch)

Do **not** turn any of this on in an orchestrator or in the Patta Map extension until the owner says so.

| Module (proposed) | Scope now |
|---|---|
| `engines/engine_b/nilam_urban_tslr_client.py` + fixture tests | Already specified in `CURSOR_NILAM_TSLR_CAPTCHA_FREE.md`. This is the only extract that may be implemented as a main route. |
| `engines/engine_b/nilam_rural_combo.py` + fixture tests | Rural `DistrictEnglish` / `TalukEnglish` (proven keys), village/subdiv once confirmed. Parse `natham_enabled`. **No live calls in CI.** |
| `engines/engine_b/nilam_rural_extract.py` | **Stub only.** Document A-register / Chitta / type-of-land URLs and the captcha XML. Raise a clear “captcha-free route not found” error. Do not call `getCaptcha`. |
| `engines/engine_b/nilam_fmb.py` | **Stub only** until ViewMap/pdf returns a real PDF. |
| Shared HTTP helper | Browser UA, no secrets in logs, gitignored output folder, header checks, XML title-row skip. |

Fixture tests should use saved combo XML (redact nothing sensitive in district/taluk lists; do **not** check in extract PDFs or captcha images). The district list and the `DistrictCode=15` taluk list from this pass may be copied into `tests/fixtures/nilam/` if stripped of any later village-level owner data (these two files have none).

## 7. Standing rules

- No HTTP Toolkit, Frida, or certificate unpinning.
- Never log captcha answers, cookies, tokens, or captcha images.
- Browser User-Agent. Minimal live hits. No live calls in CI.
- Install tools only on the D drive.
- Personal PDFs stay in gitignored `output/`. Commit docs only. No force-push.
- Rural traffic is HTTP on port 8080 (include 8080 if a later pktmon is needed).
- MailEC remains permanently out of the product.

## 8. Open questions

1. Is there a captcha-free A-register / Chitta path we have not named (another context, another host, or a `Fileurlpath` style hidden behind a different method)? If not, does the product wait, or may a later user-typed captcha fallback be used? Default: fail closed, no OCR.
2. Confirm `VillageEnglish` / `getSubDivNo` request keys (`TalukCode`, `VillageCode`, `SurveyNo` vs `surveyno`) with one owned cascade — not in this pass.
3. What request body does `AregisterGovPriEnglish` actually need, and does it return a PDF or only a land-type flag when it is not a 500?
4. What is the working CollabLand `ViewMap/pdf` contract (path, query, POST, or token)? Reconstruct from libapp or one owner-started FMB action?
5. For Natham, is the filter sent as `ruralNatham`, `nathamRural`, `ltype=N`, or only used to choose the village list?
6. Should rural combo run over cleartext HTTP in production, or do we first look for an HTTPS front door?
7. Application status and correlation: in scope for v1 helpers, later, or out of scope?
8. AI_Patta packaging: share these modules with the Patta Map extension now, or keep them under `engine_b` and import later?
9. Website TSLR / eServices OTP FMB: leave unused until the mobile routes are settled?

## 9. Ask before a full wire-up

This pass stops at this note and the log update. After any helper + fixture tests are in, ask before:

- turning a Nilam route on in an orchestrator or the Patta Map extension;
- implementing a captcha fallback, a rural extract live call, or a CollabLand live call;
- adding a live Nilam hit in CI or a default pipeline run;
- committing any real extract PDF as a fixture.
