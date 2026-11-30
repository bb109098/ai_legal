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
