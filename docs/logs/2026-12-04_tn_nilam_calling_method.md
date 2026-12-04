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
