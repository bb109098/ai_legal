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

## 9. Rural Chitta + FMB capture (14:21–14:26 IST, 4 Dec 2026)

Status: observed. Draft notes, not a live integration. Timezone: Asia/Calcutta (IST, UTC+5:30).
No HTTP Toolkit, no Frida, no TLS decryption. No cookies, tokens, captcha images, captcha answers, or query/body values are recorded here. Capture files stay gitignored under `captures/raw/` and were not committed.

Bala ran **both** a rural Chitta (patta) entry and an FMB entry in TN Nilam 15.1.3 on emulator TN_API34_PLAY (emulator-5554), and expected FMB to go to CollabLand.

### 9.1 Capture

Host-side pktmon, cloned from the earlier Nilam scripts with port **8080** added (rural base is `http://tamilnilam.tn.gov.in:8080/...`). Filters: TCP/UDP **53, 80, 443, 8080**. Snapshot 256 bytes (DNS names, TLS SNI, HTTP request line / Host; not a full payload log).

- Start: 14:21:06 IST — `captures/raw/nilam_chitta_host_20261204_142106.etl`
- Stop: 14:26:48 IST (elevated `nilam_chitta_pktmon_stop.ps1`; UAC approved).
- Converted: `captures/raw/nilam_chitta_host_20261204_142106.pcapng` (18,576,424 bytes, **129,780** packets).
- Packet times: 14:21:06.376–14:26:47.848 IST. All packets fall inside the requested 14:21–14:26 window.
- 77,868 frames had no IP (Wi-Fi management / non-IP). Traffic is NAT'd on the PC, so emulator vs host cannot be split by source IP. Separation is by DNS name, TLS SNI, HTTP Host/path, and timing.
- HTTP Host headers and some SNI values are sometimes truncated by the 256-byte snapshot (`tamilnilam.tn.gov.` vs `tamilnilam.tn.gov.in`, `collabland-tn.gov` vs `collabland-tn.gov.in`). Destination IPs and DNS answers resolve the full names.
- Unique HTTP events often appear as four identical copies at the same timestamp (likely multi-interface pktmon). Counts below quote unique events unless stated as packet totals.

### 9.2 Live hosts in the window

#### (1) Rural Chitta — confirmed on `tamilnilam.tn.gov.in:8080`, HTTP

| What | Value |
|---|---|
| DNS | `tamilnilam.tn.gov.in` (4 queries at 14:22:09, resolver 192.168.1.1) |
| HTTP | **HTTP (not HTTPS)**, port **8080** |
| Destination | **164.100.134.73:8080** (NIC address space). DNS A: `tamilnilam.tn.gov.in` → 164.100.134.73 |
| Packets / SYNs | 340 packets, 40 TCP SYNs |
| TLS / port 443 to this host | **none** in this session |

Unique HTTP POSTs to `http://tamilnilam.tn.gov.in:8080/tnilam_MobileApp_Captcha/…` (path only; no query or body values):

| IST time | Path | Role |
|---|---|---|
| 14:22:09 | `/tnilam_MobileApp_Captcha/getCaptcha` | Chitta form captcha image |
| 14:22:10 | `/tnilam_MobileApp_Captcha/DistrictEnglish` | Rural district combo |
| 14:22:21 | `/tnilam_MobileApp_Captcha/TalukEnglish` | Taluk combo |
| 14:22:32 | `/tnilam_MobileApp_Captcha/VillageEnglish` | Village combo |
| 14:23:00 | `/tnilam_MobileApp_Captcha/getSubDivNo` | Sub-division combo |
| 14:23:59 | `/tnilam_MobileApp_Captcha/getSubDivNo` | Sub-division combo again (likely after survey entry) |

**`/tnilam_MobileApp_Captcha/ChittaExtractEnglish` (and the Tamil twin) was not seen on the wire.** All 40 HTTP-looking copies to :8080 in the first cascade are accounted for by the six events above. So this session shows the combo + captcha fetch, not a completed extract POST. That does not remove the extract endpoint from the APK; it was simply not observed here.

A second combo cascade started at 14:24:22 (no `getCaptcha` this time), then CollabLand traffic began. That second cascade is the FMB form, which reuses the same rural combo endpoints and has no captcha field in config.

#### (2) FMB — confirmed on `collabland-tn.gov.in:443`, HTTPS

Bala’s expectation is **confirmed**.

| What | Value |
|---|---|
| DNS | `collabland-tn.gov.in` (44 queries, first at 14:25:12, then 14:25:13, 14:25:19, 14:25:29) |
| TLS SNI | `collabland-tn.gov.in` (and truncated `collabland-tn.gov` on the same IP) |
| Destination | **103.59.65.167:443**. DNS A: `collabland-tn.gov.in` → 103.59.65.167 |
| Packets / SYNs | 436 packets, 48 TCP SYNs |
| HTTP port 80 / 8080 to CollabLand | **none** |
| Protocol | **HTTPS only**, port **443** |
| First TLS | 14:25:20, again 14:25:29 |

The FMB PDF path itself is not visible on the wire (TLS, 256-byte snapshot, no decryption). The APK config and `libapp.so` give the URL; see §9.4.

FMB combo loaders before that TLS burst (same rural HTTP host as Chitta):

| IST time | Path |
|---|---|
| 14:24:22 | `/tnilam_MobileApp_Captcha/DistrictEnglish` |
| 14:24:32 | `/tnilam_MobileApp_Captcha/TalukEnglish` |
| 14:24:40 | `/tnilam_MobileApp_Captcha/VillageEnglish` |
| 14:24:52 | `/tnilam_MobileApp_Captcha/getSubDivNo` |

#### Other government hosts

None. No `urbantamilnilam.tn.gov.in`, TNGIS, TNREGINET, or `tnlandsurvey.tn.gov.in` in this capture.

#### Emulator / PC noise (separated out)

Not TN Nilam. Same-PC Cursor sessions, Play services, and Chrome component downloads:

- Cursor: `api2.cursor.sh`, `api3.cursor.sh`, `downloads.cursor.com`, and `*.us12.cursorvm.com` pods. Truncated SNI values `ap` and `do` sat on Cursor addresses (same artefact as §2).
- Google / Android (emulator): `www.google.com`, `www.googleapis.com`, `accounts.google.com`, `update.googleapis.com`, `mtalk.google.com`, `android.googleapis.com`, `safebrowsing.googleapis.com`, `clientservices.googleapis.com`, `optimizationguide-pa.googleapis.com`, `lh3.googleusercontent.com`, `voilatile-pa.googleapis.com`, `connectivitycheck.gstatic.com`, and HTTP GETs of `edgedl.me.gvt1.com` Chrome component `.crx3` files on port 80.
- Microsoft: `assets.msn.com`
- Local DNS resolver: 192.168.1.1:53

Highest packet counts in the window were Cursor (`api2.cursor.sh` on several AWS IPs), not the government hosts.

### 9.3 Chitta request shape, and whether a captcha-free twin exists

**Captcha-free Chitta twin: no.** Not in this capture, and not in the APK catalogue.

From `assets/flutter_assets/assets/json/config.json` (Form[3] English / Form[19] Tamil) and `libapp.so` strings:

- Rural patta in this app **is** Chitta Extract.
- Base: `http://tamilnilam.tn.gov.in:8080/tnilam_MobileApp_Captcha/`
- Combo: `DistrictEnglish`, `TalukEnglish`, `VillageEnglish`, `getSubDivNo` (Tamil twins: `DistrictTamil`, `TalukTamil`, `VillageTamil`). These loaders have no captcha field and were already shown to be open when called with PascalCase keys (`DistrictCode`, and almost certainly `TalukCode` / `VillageCode`) — see §8.
- Captcha: `getCaptcha`. This session **did** call it at 14:22:09, as soon as the Chitta form opened, before the district combo.
- Extract: `ChittaExtractEnglish` / `ChittaExtractTamil`. The form has a first-class `Captcha` control. English LGD display is `district`, `taluk`, `nathamRural`, `village`. Extra inputs: **Patta No or Survey No**.
- Body/field names seen in config and `libapp.so` (names only): `DistrictCode`, `TalukCode`, `VillageCode`, `SurveyNo` / `surveyno`, `SubDivision` / `SubdivisionNo` / `subdivno`, `PattaNo` / `pattaNo` / `pattaNoh`, `ruralNatham` / `nathamRural` / `Natham`, `captcha`. Do not log values.
- There is no `ChittaExtractPdf`, no `getChittaExtractPdf`, and no sibling context `http://tamilnilam.tn.gov.in:8080/tnilam_MobileApp/` (that twin 404'd in §8). All official rural extract paths live under `tnilam_MobileApp_Captcha`.
- An earlier empty-body POST to `ChittaExtractEnglish` returned the same captcha gate as A-register (`captcha=false` XML, no PDF). This session adds the live `getCaptcha` call. It does not add a captcha-free extract route.

App strings such as `getchittapdf`, `Inside get chitta pdf`, and `chitta_pdf` refer to rendering or opening a PDF **after** the captcha extract, not to a separate captcha-free PDF endpoint.

Do **not** point Engine A/B or AI_Patta at `ChittaExtractEnglish` as a main route.

### 9.4 FMB / CollabLand path and params (from APK; path not visible on the wire)

Live traffic confirms only the host, scheme, and port: **`https://collabland-tn.gov.in:443`**. The path and parameters stay encrypted.

From config Form[17] (English) / Form[24] (Tamil) and `libapp.so`:

- Rural FMB submit: `https://collabland-tn.gov.in/CollabLandService/ApprovedMap/ViewMap/pdf`  
  `libapp.so` also stores a trailing slash: `…/ViewMap/pdf/`
- Urban TSLR sketch (not used in this session): `https://collabland-tn.gov.in/CollabLandServiceUrban/BlockMap/ViewMap/pdf` (also with a trailing-slash twin)
- Rural FMB combos use the same `:8080` Tamil Nilam loaders as Chitta. The FMB form has **no captcha field** and only one extra input: **Survey No**.
- Nearby Dart strings used when building the map URL (names only, contract unproven): `DistrictCode` / `rdistrict`, `TalukCode` / `rtaluk`, `VillageCode` / `rvillage` / `village_code`, `SurveyNo` / `surveyno` / `rsurveyno`, `SubdivisionNo` / `subdivno` / `rsubdivno`. `encodeQueryComponent` is present in `libapp.so`, and `url_launcher` appears next to the rural ViewMap URL, which is consistent with opening a constructed HTTPS PDF link rather than a token API.
- The app does **not** use the eServices token API (`/APIServices/rest/Collabland/FMBReportToken`).

Earlier light probes (§8) of the bare ViewMap URL, the trailing-slash URL, a codes-in-the-path guess, and a lowercase query `?district=&taluk=&village=&surveyno=&subdivno=` all returned HTTP 404. The working parameter contract is still not known. This capture confirms the host and HTTPS; it does not unlock the path. Do not keep probing CollabLand until the constructor (or one approved live FMB URL, path only, no owner identifiers in the log) is known.

### 9.5 Takeaway

- **Chitta host:** `http://tamilnilam.tn.gov.in:8080` (`164.100.134.73`). **Captcha-free extract: no.**
- **FMB host:** `https://collabland-tn.gov.in:443` (`103.59.65.167`). **CollabLand: yes.** Path in the APK is `/CollabLandService/ApprovedMap/ViewMap/pdf/`; query/path params are not yet proven.
- Rural combo loaders on :8080 are shared by Chitta and FMB and were visible on the wire. FMB then leaves that host and calls CollabLand over HTTPS.
- No application code was changed in this pass.

## 10. eservices.tn.gov.in public API map (16:07–16:45 IST, 4 Dec 2026)

Status: observed from public HTML/JS only. Draft notes, not a live integration. No tokens, cookies, OTPs, phone numbers, captcha answers, or `secretKey` values are recorded here. No HTTP Toolkit, no Frida, no TLS decryption.

Bala pointed at `eservices.tn.gov.in` (first mentioned as `tneservices.tn.gov.in/api`) as an integrated rural + urban patta platform and later shared a DevTools outline of `POST /api/getIlrLandDetails` (method, status 200, `text/plain;charset=UTF-8`, Bearer + XSRF + nonce + timestamp headers) plus the **field names** of the JSON body. Those live header/body values are **not** copied into this log. The work below is a static read of the public site, to list endpoints and gates.

The typo host `tneservices.tn.gov.in` did not complete TLS (unexpected EOF). The live site is `https://eservices.tn.gov.in`.

### 10.1 What was fetched

- `GET /` → 302 `/login/CitizenServices.html` (citizen landing page).
- Linked public JS/CSS, including `/login/js/common.js`, `/login/js/feesdetails.js` (~35 KB, fee pages), `/login/js/dropdown.js` (~117 KB, the extract client).
- Related public pages: `/login/feedetails.html`, land-mutation stats pages, help.
- `/login/ViewChitta.html` and `/eservices_demo/login/ViewChitta.html` (same length; only a server-rendered clock string differed). Title: “Patta / Chitta Form”. This is the single form used for ILR and the other extracts.
- `ViewChitta.js` is referenced next to that HTML but returned **HTTP 404**. Live logic is in `dropdown.js`.
- A few HEAD probes of likely paths (`/api/`, `/api/getIlrLandDetails`, `/csrf`, `/robots.txt`, guessed HTML names). `HEAD /api/getIlrLandDetails` without a session returned 403. `HEAD /api/` returned 403.
- One unauthenticated `GET /api/menu/open?id=8` (no Bearer). HTTP 200 JSON with `data.redirectUrl` pointing at `null/eservices_demo/login/ViewChitta.html`. The `null` prefix is a missing server base URL. The working pages are `/login/ViewChitta.html` and `/eservices_demo/login/ViewChitta.html`.

**Not called:** `/api/auth/token`, `/api/auth/otp-token`, `/api/getotp`, `/api/VerifyOtp`, captcha endpoints, `POST /api/data`, `POST /api/getIlrLandDetails`, the other extract POSTs, or any `/dashboard/` table/RPC.

### 10.2 How the portal is organised

Landing-page service cards call `GET /api/menu/open?id={1..11}`, then the browser follows `redirectUrl`. `ViewChitta.html` calls `GET /api/menu/current` (session cookie) and sets `#formType` / `#actionid`. Menu 8 is **Integrated Land Record**, `formType=ilr`, `actionid=AC08`, and is the only card that covers **both rural and urban** on one form. Menus 1–2 and 5 are rural/natham (Chitta, A-register, FMB). Menus 6–7 are urban TSLR extract / TSLR sketch. Apply Online Patta Transfer is a plain link to `https://tamilnilam.tn.gov.in/citizen/`, not this `/api` surface.

The shared base in `common.js` is `var url = "https://eservices.tn.gov.in/"`.

### 10.3 Auth pattern (high level)

1. `GET /csrf` — JSON token, then the `XSRF-TOKEN` cookie is used as header `X-XSRF-TOKEN`.
2. `GET /api/auth/token` with a **static `secretKey` header embedded in the public JS** (same value in `dropdown.js` and `feesdetails.js`) returns a short-lived general Bearer (`data.token`). **The key and any minted JWT stay out of this log and out of the repo.**
3. Protected calls also send `timestamp` and `nonce` headers (`Date.now()` and `Date.now() + '-' + random base36`). Cookies are included.
4. For OTP-gated extracts, `POST /api/auth/otp-token` (general Bearer + `mobileno`) mints an OTP-scoped token used only on `POST /api/getotp` and `POST /api/VerifyOtp`. After verify, extract POSTs go back to the general Bearer and put the OTP value in the body field **`ono`** (order-copy uses FormData **`otpno`**). `ono` is the OTP, not an order number.

DevTools `Referer: https://eservices.tn.gov.in/` with no path matches the site’s `Referrer-Policy: strict-origin`.

### 10.4 Endpoints found in the public JS

Land extracts (all require a general Bearer). **None of these is both OTP-free and captcha-free:**

| Method | Path | Used for | Gate in the UI |
|---|---|---|---|
| POST | `/api/getIlrLandDetails` | Menu 8 ILR, rural + urban, JSON body | **OTP, no captcha** |
| POST | `/api/getLandDetails` | Chitta, Areg, FMB, TSLR, TSLR_map, Poramboke | Chitta/Areg: **OTP + captcha**. FMB/TSLR/TSLR_map: **OTP**. Poramboke: **captcha only** |
| POST | `/api/getLandDetailsNameWise` | Chitta search-by-name pre-step | OTP |
| POST | `/api/VerifyPattaChittaTSLR` | Menu 3 verify by ref no | **OTP, no captcha** |
| POST | `/api/getOrderCopy` | Menu 10 patta order copy | **OTP + captcha** |
| POST | `/api/getApplicationStatus` | Menu 9 | **Captcha, no OTP** |
| POST | `/api/getFieldBoundaryMap` | Menu 11 F-line | **Captcha, no OTP** |

Supporting:

| Method | Path | Role | Gate in the JS |
|---|---|---|---|
| GET | `/csrf` | CSRF bootstrap | None |
| GET | `/api/auth/token` | General Bearer | Static `secretKey` header |
| POST | `/api/auth/otp-token` | OTP-scoped Bearer | Mobile number |
| POST | `/api/getotp` | Send SMS | OTP-scoped Bearer |
| POST | `/api/VerifyOtp` | Confirm OTP | OTP-scoped Bearer |
| POST | `/api/CaptchaArith` | Arithmetic captcha image | After OTP for some menus; on load for others |
| POST | `/api/getAudioCaptcha?identifier=` | Audio captcha | Captcha already loaded |
| GET | `/api/menu/open?id=` | Service redirect | None in the JS |
| GET | `/api/menu/current` | Current menu id | Session cookie |
| POST | `/api/data` | District / taluk / village / ward / block / survey / subdiv lists | General Bearer + CSRF only (not live-tested) |
| POST | `/api/getFeeDetails` | Fee table (`/login/feedetails.html`) | General Bearer; no OTP |
| POST | `/api/getUrbanTaluks` | Urban taluks on the fees page | General Bearer; no OTP |
| GET | `/api/downloadCircular?file=` | Circular PDF | Plain GET or Bearer GET, depending on the page |

ILR JSON field names (menu 8): `district`, `taluk`, `village`, `ltype`, `opt_type`, `survey`, `subdiv`, `formtype` (`ilr`), `ward`, `block`, `area_flag` (`R`/`U`), `reg_flag`, `mobileno`, `lang`, `ono`. For ILR, village dropdown values look like `{code}/{R|U}`; `area_flag` is taken from that suffix. Urban subdiv values look like `{subdiv}:{reg_flag}`. Rural ILR sends `opt_type=sur` and a land-type radio; urban ILR sends ward + block and no land type. An owner-observed 200 on this endpoint confirmed that field set (body not copied here) and `content-type: text/plain;charset=UTF-8`. The UI treats a non-JSON success body as the extract and a JSON `{ statusCode: false }` as an error.

### 10.5 CollabLand from this portal

FMB and urban TSLR sketch (`formtype` `fmb` / `TSLR_map`) still POST `/api/getLandDetails` (OTP-gated). A success token is opened as:

- Rural FMB: `https://collabland-tn.gov.in/APIServices/rest/Collabland/FMBReportToken?state=33&token=…`
- Urban TSLR sketch: `https://collabland-tn.gov.in/CollabLandUrban/rest/Collabland/FMBReportToken?state=33&token=…`

`state=33` is hard-coded. This is a **different** contract from the official TN Nilam app, which uses `/CollabLandService/ApprovedMap/ViewMap/pdf/` and does not call `FMBReportToken` (§9.4).

### 10.6 Other host note

`GET /dashboard/` returned a PostgREST OpenAPI document (swagger 2.0), not a citizen dashboard. The schema names an SMS/OTP log table and an RPC `gettaluk`. This is **not** the land-records API. No rows were fetched. Do not query it.

### 10.7 Takeaway

- **eservices.tn.gov.in is a real integrated rural + urban patta/ILR web API**, centred on `POST /api/getIlrLandDetails` for menu 8 and `POST /api/getLandDetails` for the older single-area extracts.
- **It is not captcha-free in the TNREGINET REST / urban TSLR-PDF sense.** ILR, FMB, and TSLR require a mobile OTP. Chitta and A-register require OTP and then a captcha. Master-data `/api/data` has no OTP/captcha in the JS but still needs the general Bearer and was not live-tested; it is not an extract.
- **Do not wire these extract endpoints into the product** in this pass. Full field list, auth flow, and open questions: `docs/CURSOR_ESERVICES_ILR_API.md`.
- No application code was changed in this pass.


## 11. Rural↔urban correlation APIs (17:14–17:16 IST, 4 Dec 2026)

Asked: can a revenue survey resolve urban ward / block (and the reverse) via the Nilam correlation endpoints that were listed but not probed in §8?

Sources: official app `config.json` + Dart string table (`rural_urban.dart`, `urban_rural.dart`, `correlation.dart`, `resurvey.dart`); public `GET https://urbantamilnilam.tn.gov.in/mobileurbantamilnilam/application.wadl`; 20 live POSTs from the owner's PC with a browser User-Agent. No login, no captcha solved, no TLS decrypt. Raw bodies only in gitignored `output/nilam_correlation_probe_20261204/`.

### 11.1 Contract (APK + WADL)

All submits are `POST application/x-www-form-urlencoded` on `https://urbantamilnilam.tn.gov.in/mobileurbantamilnilam/`. No captcha parameter. Tamil menus use the **same** paths plus a `lang` field (no `*_t` twins for these submits).

| Path | Role | POST fields |
|---|---|---|
| `getRuralTaluk` | Rural taluk combo | `district`, `lang` |
| `getRuralVillage` | Rural village combo | `district`, `taluk`, `lang` |
| `getTalukCombine` | Combined-form taluk combo | `district`, `lang` |
| `getTownVillageCorrelation` | Town↔village pairing | `district`, `taluk`, `lang` |
| `getCorrelation` | Rural → urban | `rdistrict`, `rtaluk`, `rvillage`, `rsurveyno`, `rsubdivno`, `lang` |
| `getCorrelationUrban` | Urban → rural, and resurvey | `district`, `taluk`, `town`, `ward`, `block`, `surveyno`, `subdivno`, `flag`, `lang` |
| `getCorrelationCombine` | Combined statement | `district`, `taluk`, `townvillage`, `ward`, `block`, `surveyno`, `subdivno`, `lang` |

`flag` is the extra field that Urban-to-Rural and Resurvey share the same submit path. Only `flag=0` was tried. Observed wrapper: `<UrbanCorrelation><Result>…</Result><CorrelationList><Correlation>…</Correlation></CorrelationList></UrbanCorrelation>`. Combo responses are not this shape.

### 11.2 Live results (20 calls, cap reached)

Host sanity: `POST getDistrict` empty still returns the urban district list (HTTP 200 XML, no cookie). The WADL GET was HTTP 200, 33,787 bytes, no cookie.

| Call | Result |
|---|---|
| Empty POST of the four loaders (`getRuralTaluk`, `getRuralVillage`, `getTalukCombine`, `getTownVillageCorrelation`) | HTTP 500, `NullPointerException` in `nic.otc.GetServices` (missing `lang` / fields) |
| Those loaders with `district` / `DistrictCode` but no `lang` | Same HTTP 500 NPE (body ignored or still missing `lang`) |
| `getRuralTaluk` + `district=15` + `lang=en` or `lang=E` | HTTP 500, Postgres: `The column index is out of range: 1, number of columns: 0` at `getRuralTaluk`. The method is reached; the server query looks broken. |
| Empty POST `getCorrelation`, `getCorrelationUrban`, `getCorrelationCombine` | HTTP 200 XML, `Result=-1`, `Server Error` |
| `getCorrelationUrban` with the known Trichy urban sample but **no** `flag` / `lang` | Same `Result=-1`, `Server Error` |
| `getCorrelationUrban` with `district=15 taluk=01 town=002 ward=017 block=0014 surveyno=13 subdivno=0 flag=0 lang=en` | HTTP 200 XML, **`Result=0`, `Invalid Data Found`**. No captcha, no cookie. Fields are accepted; this row was not returned as a mapping. |
| `getCorrelation` fielded with the `r*` keys | **Not sent** — rural village was not resolved after the urban-host rural loaders failed. |
| `getCorrelationCombine` with the urban sample, no `townvillage` / `lang` | `Result=-1`, `Server Error` |

No captcha gate appeared. Call count: 20 (WADL + `getDistrict` sanity included).

### 11.3 Takeaway

- **A survey number alone cannot resolve the other side's ward / block / village.** Rural→urban needs rural district + taluk + village + survey + subdiv + `lang`. Urban→rural needs the full urban chain already used for TSLR (`district`…`subdivno`) plus `flag` and `lang`. SRO is not an input.
- The endpoints are **captcha-free and public**, but a **successful mapping XML was not captured**. `getCorrelationUrban` on the known sample with `flag=0` returned `Invalid Data Found`. Rural loaders on this host currently 500.
- Practical workaround for rural place codes: the already-proven `:8080` `DistrictEnglish` / `TalukEnglish` / `VillageEnglish` cascade (§8), then `getCorrelation` with the `r*` keys. That fielded submit is the next short probe (`docs/CURSOR_NILAM_CORRELATION.md`).
- **Do not wire a correlation helper** until a success payload is in hand. No application code was changed in this pass.


## 12. Correlation follow-up (17:25 IST, 4 Dec 2026)

Bala approved the short follow-up in `docs/CURSOR_NILAM_CORRELATION.md` §8. Six live POSTs, browser UA, no login, no captcha, no TLS decrypt. Raw bodies in gitignored `output/nilam_correlation_followup_20261204/`.

### 12.1 Rural village lookup (`:8080` combo)

Taluk codes were already proven (`TalukEnglish` + `DistrictCode=15`): Tiruchirappalli East `11`, Srirengam `07`. Those two `TalukEnglish` calls were not repeated.

| # | Call | Result |
|---|---|---|
| 1 | `POST VillageEnglish` `DistrictCode=15` `TalukCode=11` | HTTP 200, `text/xml`, no cookie. Keys **confirmed**. Only one data row: `name='047' value='Alathur'`. No Abishekapuram. |
| 2 | `POST VillageEnglish` `DistrictCode=15` `TalukCode=07` | HTTP 200, 58 villages, no cookie. **No Abishekapuram / AG K. name.** (A first-pass name matcher wrongly treated `312` `K.Sathanoor Osouth` as a hit because of the `K.` prefix; that is not this parcel.) |

The saved TSLR certificate for urban `13/0` only names the **urban** taluk (Tiruchirappalli West) and ward **AG K. ABISHEKAPURAM (P)**. It does not print a rural village code. Rural `VillageEnglish` has no “Tiruchirappalli West” taluk (only East `11`, which now lists a single village). The panchayat-named ward is likely fully urbanised and is not on the current rural village lists for East or Srirengam.

### 12.2 Submit and combine-loader results

| # | Call | Result |
|---|---|---|
| 3 | `getCorrelation` with `rdistrict=15`, `rtaluk=07`, `rvillage=312`, `rsurveyno=173`, `rsubdivno=2H`, `lang=en` | HTTP 200 XML, `Result=-1`, `Server Error`. **Wrong village** (see above), so this is not a valid test of the 173-2H parcel. |
| 4 | Same as #3 with `lang=E` | Same `Result=-1`, `Server Error`. |
| 5 | `getCorrelationUrban` known Trichy sample + `flag=1` + `lang=en` | HTTP 200 XML, `Result=0`, `Invalid Data Found`. Same outcome as `flag=0` in §11. No mapping list. No captcha, no cookie. |
| 6 | `getTalukCombine` `district=15` `lang=en` | HTTP 500. Postgres `syntax error at or near "as"` — a **server SQL bug**, not a missing-field NPE. Same family as the `getRuralTaluk` 500 in §11. |

No captcha gate. Follow-up call count: **6** (under the 5–8 cap). No further village-taluk spray; Abishekapuram was not in the two most likely rural taluks and the TSLR gives no rural village code to chase.

### 12.3 Takeaway

- **No rural↔urban mapping list was returned.** Child tags of a success payload remain unknown.
- `VillageEnglish` is captcha-free and uses `DistrictCode` + `TalukCode` (now live-proven). It did not yield a village for this parcel.
- `flag=1` does not unlock `getCorrelationUrban` for this sample; both `0` and `1` return `Invalid Data Found`.
- Rural-side urban-host loaders (`getTalukCombine`, and `getRuralTaluk` from §11) are failing in the database layer. Do not depend on them.
- **Still do not wire a correlation helper.** A later pass would need a parcel whose rural village still appears on `:8080` VillageEnglish, or another way to obtain `rvillage`. No application code was changed in this pass.
