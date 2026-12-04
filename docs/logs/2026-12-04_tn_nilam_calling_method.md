# 2026-12-04 — TN Nilam calling method (one entry, host pktmon + APK config)

Status: observed. Draft notes for the product, not a live integration.
Timezone for every time below: Asia/Calcutta (IST, UTC+5:30).
No HTTP Toolkit, no Frida, no TLS decryption. No cookies, tokens, or payloads are recorded in this note.
Capture files stay gitignored under captures/raw/ and were not committed.

## 1. What was run

Bala did one entry in the official **TN Nilam** app on emulator TN_API34_PLAY (emulator-5554). The question was whether the app calls TNGIS, some other host, REST, or the web.

- Package: com.phonegap.TAMILNILAM (legacy PhoneGap package name).
- Version: **15.1.3** (versionCode 31), minSdk 24, targetSdk 36.
- App name in the bundled config: **TamilNilam**.
- It is a **Flutter** app (ssets/flutter_assets/, libapp.so, libflutter.so, Dart packages under package:tamilnilam_app/…). The PhoneGap package id was kept.
- Installed on the emulator at 13:02:22 IST.

Host-side pktmon (same method as §37): ports **53, 80, 443** only, 256-byte snapshot (enough for DNS names and TLS SNI; application payload is not stored).

- Start: 13:15:24 IST — captures/raw/nilam_host_20261204_131524.etl
- Stop: 13:26:20 IST (elevated pktmon stop; 0 events lost on the ETL flush).
- Converted: captures/raw/nilam_host_20261204_131524.pcapng (26,569,504 bytes, **197,520** packets formatted, **920** drops).
- Packet times: 13:15:25.065–13:26:19.439 IST.
- Requested window 13:15–13:25: 172,160 packets. After 13:25 until stop: 25,360 packets (host noise only; no government hosts).
- 118,512 frames had no IP (Wi-Fi management / non-IP). Remaining traffic is NAT'd on the PC, so emulator vs host process cannot be split by source IP. Separation is by DNS name, TLS SNI, and timing.
- **Limitation:** filters did not include port **8080**. Rural Tamil Nilam is configured on http://tamilnilam.tn.gov.in:8080. This session used the urban HTTPS host on 443, so the live call was still visible. A rural entry would have been invisible to this capture.

APK (gitignored, not committed): captures/raw/nilam_apk/base.apk (8,511,625 bytes) and split_config.x86_64.apk. Endpoint paths below come from ssets/flutter_assets/assets/json/config.json inside ase.apk (33,401 bytes, no API keys or tokens in that file).

## 2. Live hosts (13:15–13:25 IST)

### Government / TN Nilam (the only government host seen)

| What | Value |
|---|---|
| DNS | urbantamilnilam.tn.gov.in (8 queries at 13:16:21, resolver 192.168.1.1) |
| TLS SNI | urbantamilnilam.tn.gov.in (88 ClientHello SNI reads) |
| Destination | **164.100.134.41:443** (NIC address space) |
| Packets / SYNs | 1,100 packets, 96 TCP SYNs |
| HTTP port 80 | **none** (no port-80 destinations in the whole capture) |
| Time range | DNS 13:16:21; TLS 13:16:28–13:19:51, in short bursts every few seconds |

No further government DNS or SNI after 13:19:51, and none in the 13:25–13:26 tail.

### TNGIS / TNREGINET / other gov.in — live traffic

- **TNGIS match: no.** No DNS or SNI for 	ngis, 	ngis.tn.gov.in, or similar.
- **TNREGINET match: no.** No 	nreginet.gov.in or related SNI.
- No eservices, no 	amilnilam.tn.gov.in, no collabland-tn.gov.in, no 	nlandsurvey.tn.gov.in in this capture.
- The only gov.in host on the wire was urbantamilnilam.tn.gov.in.

### Emulator / PC noise (separated out)

Not TN Nilam. Same-PC Cursor and Claude sessions, plus Play services / Microsoft telemetry:

- Cursor: pi2.cursor.sh, pi3.cursor.sh, downloads.cursor.com, and a *.us12.cursorvm.com pod. Truncated SNI values p and do (256-byte snapshot) sat on the same Cloudflare / Cursor addresses and are treated as those names, not as government hosts.
- claude.ai
- Google / Android (emulator): play.googleapis.com, ccounts.google.com, safebrowsing.googleapis.com, ndroid.googleapis.com, www.gstatic.com, mtalk.google.com, mobileconfiguration-pa.googleapis.com, oilatile-pa.googleapis.com, 
cs-acs-tmo-us.jibe.google.com
- Microsoft / Office: 10.events.data.microsoft.com, 20.events.data.microsoft.com, mobile.events.data.microsoft.com, ecs.office.com
- Local: wpad.bwrouter

## 3. REST vs web (what we can and cannot say)

**Inference: HTTPS API calls from a Flutter app to one government host, not a TNGIS (or other) website loaded in a WebView.**

Why:

- A single government origin, https://urbantamilnilam.tn.gov.in, with no extra government static / CDN / map-tile hosts on the wire (a TNGIS web map would typically show 	ngis… or tile hosts).
- Many new TLS sessions to that one IP (96 SYNs) in bursts that line up with a stepwise form (district / taluk / town / ward / block / survey).
- The APK is Flutter, not a Cordova WebView wrapper, and ships a named-endpoint catalogue under /mobileurbantamilnilam/get….

What **cannot** be known without TLS decryption (and we will not decrypt):

- Which exact path was called during this one entry (getDistrict vs getTSLRExtractPdf, etc.).
- Request or response JSON, query parameters, headers, cookies, or tokens.
- Whether a captcha image was fetched on this entry (getCaptchaNew exists in config, but was not visible on the wire).
- Whether HTTP/2 multiplexed several calls on one connection; SYN counts only show new TCP handshakes.

Port 80 was unused. Urban traffic was HTTPS 443 only.

## 4. Endpoint paths from the APK config (not from the live decrypt)

	ngis and 	nreginet do not appear anywhere in config.json. Four bases are configured. Only the first was seen live in this entry.

### A. Urban — https://urbantamilnilam.tn.gov.in (seen live on 443)

Prefix /mobileurbantamilnilam/. Unique paths:

- /mobileurbantamilnilam/getDistrict and getDistrict_t
- /mobileurbantamilnilam/getTaluk, getTaluk_t, getTalukCombine
- /mobileurbantamilnilam/getTown, getTown_t, getTownVillageCorrelation
- /mobileurbantamilnilam/getWard, getWard_t
- /mobileurbantamilnilam/getBlock, getBlock_t
- /mobileurbantamilnilam/getSurveyNo, getSurveyNo_t
- /mobileurbantamilnilam/getSubDivNo, getSubDivNo_t
- /mobileurbantamilnilam/getRuralTaluk, getRuralVillage
- /mobileurbantamilnilam/getCorrelation, getCorrelationUrban, getCorrelationCombine
- /mobileurbantamilnilam/getTSLRExtractWithCaptcha, getTSLRExtractPdf, getTSLRExtract_t
- /mobileurbantamilnilam/getCaptchaNew
- /mobileurbantamilnilam/getApplicationStatus

The TSLR extract paths are the ones that matter for urban TSLR in our product. Captcha is a separate named call (getCaptchaNew), not a website widget.

### B. Rural — http://tamilnilam.tn.gov.in:8080 (not seen in this capture)

Cleartext HTTP on port 8080, prefix /tnilam_MobileApp_Captcha/. Unique paths:

- /tnilam_MobileApp_Captcha/DistrictEnglish, DistrictTamil
- /tnilam_MobileApp_Captcha/TalukEnglish, TalukTamil
- /tnilam_MobileApp_Captcha/VillageEnglish, VillageTamil
- /tnilam_MobileApp_Captcha/getSubDivNo
- /tnilam_MobileApp_Captcha/getCaptcha
- /tnilam_MobileApp_Captcha/AregisterEnglish, AregisterTamil, AregisterGovPriEnglish, AregisterGovPriTamil
- /tnilam_MobileApp_Captcha/ChittaExtractEnglish, ChittaExtractTamil
- /tnilam_MobileApp_Captcha/ApplStatusEnglish, ApplStatusTamil

Not observed live here. A future rural check should add pktmon filter port 8080 (and still must not log payloads or credentials).

### C. Other configured hosts (not seen live)

- https://collabland-tn.gov.in/CollabLandService/ApprovedMap/ViewMap/pdf (rural FMB / approved map PDF)
- https://collabland-tn.gov.in/CollabLandServiceUrban/BlockMap/ViewMap/pdf (urban block map PDF)
- https://tnlandsurvey.tn.gov.in/ (about-us link on the splash screen only)

## 5. Practical takeaway

The official TN Nilam app does **not** call TNGIS and does **not** call TNREGINET for this urban entry. It talks to its own urban API host urbantamilnilam.tn.gov.in over HTTPS, with REST-style get* paths. Rural is a separate host (	amilnilam.tn.gov.in:8080) in the same app config. Map PDFs, if used, go to collabland-tn.gov.in.

No live portal integration was added to our code in this pass. Wiring any of these hosts waits for an explicit go, and must follow the same rules as TNREGINET (no unpinning, no secret commits, owner approval for live calls).
## 6. Public combo probe (13:38 IST, 4 Dec 2026)

A dry probe of the urban combo loader only (no login, no cookies, no token, browser User-Agent). GET `https://urbantamilnilam.tn.gov.in/mobileurbantamilnilam/getDistrict` returned HTTP 405 with `Allow: POST,OPTIONS` and no auth challenge. POST to the same path with an empty form body returned HTTP 200, `Content-Type: text/xml;charset=utf-8`, and a list of 36 urban districts plus a `--Select District--` title row, as XML (`<urban><response name='code' value='name'/>`), not JSON. The response had no captcha, login, token, or Set-Cookie. The urban district combo loader is therefore open/public without auth. Extract endpoints (`getTSLRExtractWithCaptcha`, `getTSLRExtractPdf`, `getTSLRExtract_t`, `getCaptchaNew`) were not called; from the APK config names they still look captcha-gated. No code was changed.

## 7. TSLR extract probe — survey 13/0 (13:43–13:51 IST, 4 Dec 2026)

Bala corrected the survey to **13/0** (NumberO.Sur No = 13, Sub Letter = 0 on the attached Integrated Land Record; 173/2H is the old survey column). Live probe of the urban mobile API only, no login, no cookies, no captcha solved, browser User-Agent. Timezone: Asia/Calcutta (IST, UTC+5:30). No captcha image data, tokens, or cookies are recorded here.

### Cascade (open, POST form, XML)

All combo loaders accepted `application/x-www-form-urlencoded` POST with short field names (not the `*_code` attributes that appear on the XML response). HTTP 200, `Content-Type: text/xml;charset=utf-8`, no Set-Cookie, no auth challenge.

| Field | Request parameter | Code | Name returned |
|---|---|---|---|
| District | `district` | 15 | Tiruchirappalli |
| Taluk | `taluk` | 01 | Tiruchirappalli West |
| Town | `town` | 002 | Tiruchirappalli City Corp. -Ponmalai Zone |
| Ward | `ward` | 017 | AG K. ABISHEKAPURAM (P) |
| Block | `block` | 0014 | 0014 |
| Survey | `surveyno` | 13 | 13 |
| Sub-division | `subdivno` | 0 | 0 |

`getWard` for town 002 returned only three wards (006 A.M Ward Piratiyur West, 014 Ao Panjappur (P), 019 An Panjappur (P)) and **did not list** AG K. ABISHEKAPURAM (P). Ward **017** was identified by generating the extract and matching the ward name on the certificate. The same town + block 0014 can have a survey 13/0 in other wards (004 = A.L.Ward PIRATIYUR EAST (P); 015 = X K. ABISHEKAPURAM (P)), so the ward code is required and cannot be guessed from survey 13/0 alone.

### Extract endpoints (captcha not solved)

| Endpoint | Result without a captcha | Captcha required? |
|---|---|---|
| `getTSLRExtractWithCaptcha` | HTTP 200 XML: `<landrecords><captcha><response name='Captcha' value='false'/></captcha></landrecords>`. Same if an empty captcha field is sent. No PDF. | **Yes** |
| `getTSLRExtract_t` | HTTP 200 XML: captcha value `false`. No PDF. | **Yes** |
| `getCaptchaNew` | HTTP 200 XML wrapping a captcha image (PNG). No Set-Cookie. Image bytes and any token values were not saved or logged. | (issues the captcha) |
| `getTSLRExtractPdf` | HTTP 200 XML: `<response name='Title' value='Pdf Generate'/>` plus `Fileurlpath` `https://urbantamilnilam.tn.gov.in/Urban/pdf/TslrExtractMobile_15_01_002_017_0014_13_0.pdf`. A GET of that URL returned `application/pdf` (75,156 bytes, 2 pages, `%PDF-1.4`). | **No** |

### PDF check (the captcha-free `getTSLRExtractPdf` path)

Saved gitignored, not committed: `D:\ai_legal_clean\output\nilam_tslr_probe_20261204_135122\TslrExtractMobile_15_01_002_017_0014_13_0.pdf`.

Certificate title: EXTRACT FROM THE TOWN SURVEY LAND REGISTER. It matches the requested entry:

- District Tiruchirappalli, Taluk Tiruchirappalli West
- Town Tiruchirappalli City Corp. -Ponmalai Zone
- Ward **AG K. ABISHEKAPURAM (P)**
- Block **0014**
- Survey **13**, sub-division **0**
- Old survey **173-2H** (same as the attached Integrated Land Record)
- Printed 04-12-2026 at **13:51:22** (Asia/Calcutta), PDF created 13:51:24 IST

No application code was changed in this pass.

## 8. Multi-extract inventory and light probe (14:08–14:11 IST, 4 Dec 2026)

Owner request (t164u): check FMB, patta, A-register, rural patta, natham, and urban the same way urban TSLR was proven captcha-free via `getTSLRExtractPdf`.

Source: the already-pulled APK under `captures/raw/nilam_apk/` (`config.json`, `libapp.so` strings). No HTTP Toolkit, no Frida, no unpinning. Browser User-Agent. No captcha was fetched or solved. No cookies or tokens were logged. New files stayed in gitignored `output/nilam_multi_probe_20261204_140851/`. **No new extract PDF was obtained in this pass.** The earlier urban TSLR PDF remains at `output/nilam_tslr_probe_20261204_135122/TslrExtractMobile_15_01_002_017_0014_13_0.pdf`.

Cursor handoff: `docs/CURSOR_NILAM_MULTI_EXTRACT_PLAN.md`.

### What the app menus map to

There is no separate “Patta” menu and no separate “Natham extract” endpoint. **Rural patta is Chitta Extract** (Patta No or Survey No). **Natham is a Rural/Natham filter** on Chitta (`nathamRural` in LGD display) plus a `natham_enabled` attribute on rural taluk rows. FMB and urban TSLR sketch go to `collabland-tn.gov.in`. Type of Land uses `AregisterGovPriEnglish` and has no captcha field in the form.

### Live results (22 calls)

| # | Family | Result |
|---|---|---|
| 1–2 | Rural combo `DistrictEnglish` | OPTIONS 202; POST empty body HTTP 200 XML, 38 rural districts, no cookie. Tiruchirappalli is `name='15'`. **Rural combo is open and public.** |
| 3–4 | `AregisterEnglish` empty, no captcha | OPTIONS 202; POST HTTP 200 `<captcha><response name='Captcha' value='false'/></captcha>`. **Captcha required** on this path. |
| 5–6 | `AregisterGovPriEnglish` empty | OPTIONS 202; POST **HTTP 500** (generic Tomcat page). Inconclusive. |
| 7–8 | `ChittaExtractEnglish` empty, no captcha | Same `captcha=false` XML as A-register. **Captcha required** on this path. |
| 9–12 | CollabLand `ViewMap/pdf` rural + urban, no params (OPTIONS/GET) | **HTTP 404**. |
| 13 | Twin context `http://tamilnilam.tn.gov.in:8080/tnilam_MobileApp/AregisterEnglish` | **HTTP 404**. No non-`_Captcha` sibling context. |
| 14–15 | Rural `TalukEnglish` / `VillageEnglish` with urban-style key `district=15` | HTTP 200 XML: `Enter valid DistrictCode` / `Enter valid DistrictCode and TalukCode`. |
| 16 | Twin `AregisterEnglishPdf` | **HTTP 404**. |
| 17 | `AregisterGovPriEnglish` with fields, no captcha | **HTTP 500** again. Stopped this family. |
| 18 | `AregisterEnglish` with fields, no captcha | Same `captcha=false` XML. Gate runs even when fields are present. Chitta-with-fields was skipped as the same gate. |
| 19–20 | Rural FMB path `/15/Title/Title/1/0` and query string (cascade had failed, so codes were invalid) | **HTTP 404**. |
| 21 | Urban sketch path with the **known-good** survey 13/0 codes `/15/01/002/017/0014/13/0` | **HTTP 404**. Path shape is wrong, or the contract is not a simple path. |
| 22 | `TalukEnglish` with `DistrictCode=15` (confirmation after the failed lowercase key) | HTTP 200 XML, 10 Trichy taluks, no cookie. Most rows have `natham_enabled='Y'`; Tiruchirappalli East (`11`) has `natham_enabled='null'`. **Rural combo keys are PascalCase `DistrictCode`, not `district`.** |

Slightly over the ~15–20 live-call cap because call 22 was needed to confirm the rural combo key after 14–15 failed. No further village cascade or extract was run after that.

### Takeaway

- Urban TSLR via `getTSLRExtractPdf` remains the only proven captcha-free **extract PDF**.
- Rural district/taluk combo loaders are open, but use `DistrictCode` (and almost certainly `TalukCode` / `VillageCode`).
- Official rural A-register and Chitta/patta paths require a captcha. No Pdf-style twin was found on the obvious names.
- Type of land, FMB, and urban TSLR sketch are not yet proven. Do not implement live callers for them until a PDF or a clean non-500/non-404 response exists.
- Natham needs no separate host.

No application code was changed in this pass.
