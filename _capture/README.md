# Manual EC HAR captures

Drop a DevTools HAR of one **manual** TNREGINET EC search + Print/Download here
(for example `D:\ai_legal_clean\_capture\manual_ec.har`).

Before anything from a HAR is stored in the repo or committed, run:

```
python engines/engine_b/ec_har_sanitize.py _capture/manual_ec.har
```

The sanitizer writes `_capture/sanitized/manual_ec.har` with cookies, CSRF,
captcha, and auth tokens replaced by `[REDACTED]`. Raw HARs are gitignored.

Do not include login passwords or captcha images in notes.

For the official **Android app** (`com.tnreginet.tnigrs`), use `captures/`
instead: drop the HTTP Toolkit HAR in `captures/raw/` and follow the
sanitization checklist in `captures/README.md`. Same sanitizer:

```
python engines/engine_b/ec_har_sanitize.py captures/raw/<file>.har captures/sanitized/<file>.har
```

Still never commit the raw file. Extend the sanitizer if the mobile HAR
introduces device-id or phone-number keys that this script does not yet
redact.
