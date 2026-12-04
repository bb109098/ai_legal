# TNREGINET mobile-app HAR captures

Drop HTTP Toolkit (or similar) exports of the official **TNREGINET Android
app** here, on the owner's PC:

`D:\ai_legal_clean\captures\raw\`

This folder is for the **mobile app** path (package `com.tnreginet.tnigrs`).
Browser / DevTools HARs of the website still go in `_capture/` and use the
same sanitizer. Nothing from a raw HAR is committed, pasted into chat, or
copied into `docs/logs/`.

Confirmed identity (public Play Store, 2 Dec 2026):

- App name: TNREGINET
- Package: `com.tnreginet.tnigrs`
- Developer: Tamilnadu Registration Department
- Play Store: https://play.google.com/store/apps/details?id=com.tnreginet.tnigrs
- Install only from Google Play. Before capturing, open App info and
  confirm the package and developer names above.

The owner reported that the app is public, free, has no login, and can
generate a document and an EC without a captcha. Treat that as a working
assumption and record what the HAR actually shows (including any captcha,
OTP, or session header that appears anyway).

## Layout

```
captures/
  README.md          this file (committed)
  raw/               raw HAR / HTTP Toolkit exports (gitignored)
  sanitized/         redacted copies after the sanitizer (gitignored until reviewed)
```

Create `raw\` and `sanitized\` on the PC if they are missing. A suggested
filename:

```
raw/tnreginet_android_1579_2021_ec_and_document_YYYYMMDD.har
```

## Sanitization checklist (do this before anything leaves the PC)

Run, from `D:\ai_legal_clean`:

```
python engines/engine_b/ec_har_sanitize.py captures\raw\<file>.har captures\sanitized\<file>.har
```

The tool writes `[REDACTED]` over cookies, `Authorization`, CSRF, captcha,
session, password, and `otp` keys. It was built for browser HARs. After the
first mobile capture, check whether these are also present and extend the
tool if they are not already redacted:

Strip or confirm redacted:

- [ ] `Authorization`, `Proxy-Authorization`, and any `X-Api-Key` / `X-Auth-Token`
- [ ] All `Cookie` and `Set-Cookie` values (names may stay)
- [ ] CSRF / session tokens in headers, query strings, and JSON or form bodies
- [ ] Device identifiers: `deviceId`, `device_id`, `android_id`, `androidId`,
      IMEI, IMSI, advertising id / GAID, IDFA, serial, MAC, `pushToken`,
      Firebase / instance ids
- [ ] Phone numbers and MSISDNs (`mobile`, `mobileNo`, `phone`, `msisdn`)
- [ ] OTPs, passwords, and any one-time codes
- [ ] Captcha images and captcha text (if a captcha appears despite the
      no-captcha report)
- [ ] Precise GPS if present (not expected from the published permission
      list, but check)
- [ ] Authorization codes in URL paths or fragments

Then do a manual pass on the sanitized file: search for the owner's phone
number, any 15-digit IMEI-like value, and any token-looking string that the
key-name rules missed. If a value is a secret, redact it and add the key
name to `SECRET_KEYS` / `SECRET_HEADERS` in
`engines/engine_b/ec_har_sanitize.py`, with a unit test, before a second
run.

Even a sanitized HAR stays **local** until a reviewer has opened it and
confirmed it is clean. Do not commit `*.har` files. If we need a durable
record, write a short markdown inventory (hosts, path patterns, methods,
whether a PDF came back) with **no header values**.

## HTTP Toolkit on Windows + an Android phone over USB

Taken from the official docs
([Intercepting Android HTTP](https://httptoolkit.com/docs/guides/android/)
and [The Intercept page](https://httptoolkit.com/docs/reference/intercept-page/)).
Prefer the ADB path below. The phone and the PC must be able to reach each
other on the local network; allow HTTP Toolkit's proxy port through the
Windows firewall if prompted.

### A. One-time setup

1. On the Windows PC, install [HTTP Toolkit](https://httptoolkit.com/)
   (the desktop app). Start it.
2. On the Android phone: Settings → About phone → tap Build number seven
   times, then enable **Developer options** → **USB debugging**.
3. Connect the phone to the PC with a USB cable. Accept the "Allow USB
   debugging" prompt on the phone (tick "Always allow from this computer"
   if you trust this PC).
4. Optional check in PowerShell: `adb devices` should list the phone as
   `device`. If `adb` is missing, install
   [platform-tools](https://developer.android.com/tools/releases/platform-tools)
   or let Android Studio / HTTP Toolkit provide it.
5. In HTTP Toolkit, choose **Android device connected via ADB**. This is
   only enabled when a device is visible to ADB. HTTP Toolkit will try to:
   - install the HTTP Toolkit Android companion if needed,
   - start interception (the phone will ask to allow a VPN),
   - on a **rooted** phone or many emulators, temporarily inject its CA
     as a system certificate (gone after reboot).
6. On a normal unrooted phone, the CA is only a **user** certificate.
   Many Play Store apps refuse user CAs, so you may see failed HTTPS or
   opaque `CONNECT` tunnels. That is expected; use section C.

### B. What to do in the TNREGINET app (one session)

1. Confirm the installed app is `com.tnreginet.tnigrs` from Tamilnadu
   Registration Department (Play Store / App info).
2. In HTTP Toolkit, open the View page and keep it recording. Do not filter
   so tightly that you drop the first few calls (app start often loads
   config, village lists, or a session).
3. In the TNREGINET app, without leaving the intercepted session:
   - one **document-wise** lookup (standing example: document 1579, year
     2021, Trichy Joint 1), through to the document image or PDF if the
     app offers it;
   - one **EC-wise** lookup for the same property, through to the EC PDF
     if the app offers a download.
4. If a captcha, OTP, or login appears, complete it yourself. Do not
   paste the code or a screenshot of the code into chat or into the repo.
5. In HTTP Toolkit, export the session as a HAR into
   `D:\ai_legal_clean\captures\raw\`. Then run the sanitizer (checklist
   above) before sending a copy anywhere.

### C. If HTTPS from the app is not visible

This is a third-party government app, so we will not rebuild it to trust
a user CA. Official options, in order:

1. **Android emulator** (Android Studio AVD) on the same PC, with the
   official app installed from the Play Store (or the Play-enabled
   emulator image). HTTP Toolkit's ADB intercept can often inject a
   temporary **system** CA on emulators. Repeat section B on the emulator.
2. **Rooted device**, still over ADB: the same "Android device connected
   via ADB" option injects a temporary system CA.
3. **Android app via Frida** (HTTP Toolkit labels this experimental).
   It requires a **rooted** device on ADB, then lets you pick
   `com.tnreginet.tnigrs`. The official docs say this injects into the
   app and disables most certificate pinning. Use this only if 1 and 2
   still show pinned or opaque HTTPS.

Do not install unofficial APKs to "make capture easier." Do not disable
Play Protect to side-load a modified app. Do not call the app's hosts
from this repository or from a script until a sanitized HAR has been
reviewed and the owner has approved a live run.

### D. After the export

1. Run the sanitizer and the manual search in the checklist.
2. Tell the project (in chat is enough) that a sanitized HAR is in
   `captures\sanitized\`, and roughly how many requests, which hosts
   (names only), and whether a document PDF and an EC PDF came back.
   Do not paste URLs that contain tokens, and do not attach the raw file.
3. Code work that builds a Python client waits until that inventory is
   in hand (investigation log §33.7).

## What this folder must never contain in git

Raw or sanitized HARs, APKs, screenshots of captchas or OTPs, cookie
dumps, device identifiers, phone numbers, or exported Charles / mitmproxy
flows. The `.gitignore` rules under `captures/` and `_capture/` are there
for that reason; do not force-add them.
