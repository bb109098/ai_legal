# Cursor note — captcha-free urban TSLR via TN Nilam mobile API

**Status:** live-proven on 4 Dec 2026 (13:43–13:51 IST, Asia/Calcutta). **Draft for Cursor to apply. Do not wire production Engine A/B or AI_Patta in this pass.** Helper module + fixture unit tests only.

This note is for the person (or Cursor agent) applying the code in `D:\ai_legal_clean` or `D:\Cursor_Workspace\ai_legal`, branch `fix/pr-lineage-citation-traversal-and-urban-tslr`.

Evidence: `docs/logs/2026-12-04_tn_nilam_calling_method.md` §6–§7. The matching certificate was saved only under the gitignored folder `output/nilam_tslr_probe_20261204_135122/` and **must not be committed**.

## 1. Goal

Urban **Town Survey Land Register (TSLR) extract PDF** should be fetched **without a captcha**, using the official TN Nilam mobile API as the **main route**. The captcha endpoints stay as a **secondary fallback only**, and must not be called unless the PDF route fails and the owner has approved a fallback hit.

This is the Nilam equivalent of the TNREGINET REST-EC main route (`docs/CURSOR_REST_DOCUMENT_DOWNLOAD.md`). It does **not** replace survey-wise EC, and it does **not** provide a sale-deed certified copy.

## 2. How it works

Single host, HTTPS, no login, no cookies, no device UUID, no token on the proven path.

| Item | Value |
|---|---|
| Base URL | `https://urbantamilnilam.tn.gov.in/mobileurbantamilnilam/` |
| Method | `POST` (a GET of a combo path returns HTTP 405, `Allow: POST,OPTIONS`) |
| Body | `application/x-www-form-urlencoded` |
| Combo response | `text/xml;charset=utf-8`, root `<urban>`, rows `<response …/>` |
| Auth | none. No `Set-Cookie` on combo or on `getTSLRExtractPdf` |
| User-Agent | ordinary **browser** UA (do not use the stock Python-requests UA) |

Request field names are the **short** names below (`district`, `taluk`, `town`, `ward`, `block`, `surveyno`, `subdivno`). The XML attributes on the response (`district_code`, `taluk_code`, …) are **not** the POST keys. Posting `district_code=15` to `getTaluk` returns only the empty title row; posting `district=15` returns the taluk list.

### 2.1 Cascade (open, no captcha)

Walk in this order. Each step sends every parent code already resolved. HTTP 200, no captcha, no cookie.

Title row (ignore for matching): `<response name='Title' value='--Select …--'/>`. Data rows: `name` is the **code**, `value` is the **display name**, plus parent `*_code` attributes.

| Step | Path | POST fields | Proven response shape |
|---|---|---|---|
| 1 | `getDistrict` | _(empty body is enough)_ | `<response name='15' value='Tiruchirappalli' />` (36 urban districts) |
| 2 | `getTaluk` | `district` | `<response district_code='15' name='01' value='Tiruchirappalli  West' />` |
| 3 | `getTown` | `district`, `taluk` | `<response district_code='15' taluk_code='01' name='002' value='Tiruchirappalli City Corp. -Ponmalai Zone' />` |
| 4 | `getWard` | `district`, `taluk`, `town` | same pattern, `town_code` + `name`/`value`. **List can be incomplete — see §3.** |
| 5 | `getBlock` | `district`, `taluk`, `town`, `ward` | `name`/`value` are block codes (`0014`) |
| 6 | `getSurveyNo` | `district`, `taluk`, `town`, `ward`, `block` | `name`/`value` are unpadded survey numbers (`13`, not `013`) |
| 7 | `getSubDivNo` | those five plus **`surveyno`** | `name`/`value` are the sub-division (`0`). The POST key is `surveyno` (all lower, no underscore). `survey`, `survey_no`, and `surveyNo` do **not** work. |

Tamil loaders (`getDistrict_t`, `getTaluk_t`, `getWard_t`, …) exist and return the same codes with Tamil display names. English loaders are enough for the first helper. Do not call correlation / FMB endpoints in this pass.

### 2.2 Extract (PDF is captcha-free; two named extract calls are not)

| Path | POST fields | Without a captcha | Use as |
|---|---|---|---|
| **`getTSLRExtractPdf`** | `district`, `taluk`, `town`, `ward`, `block`, `surveyno`, `subdivno` | HTTP 200 XML: `<response name='Title' value='Pdf Generate'/>` plus `<response name='Fileurlpath' value='https://urbantamilnilam.tn.gov.in/Urban/pdf/TslrExtractMobile_{district}_{taluk}_{town}_{ward}_{block}_{survey}_{subdiv}.pdf' />` | **Main route** |
| `getTSLRExtractWithCaptcha` | same location fields; captcha field not proven | `<landrecords><captcha><response name='Captcha' value='false'/></captcha></landrecords>` | Fallback only |
| `getTSLRExtract_t` | same | captcha value `false` | Fallback only (Tamil extract) |
| `getCaptchaNew` | empty or with location fields | XML wrapping a PNG captcha image. No `Set-Cookie`. | Fallback only. **Never log, save, or commit the image or any token.** |

After `getTSLRExtractPdf`, **GET** the `Fileurlpath` with the same browser UA. The proven response was `Content-Type: application/pdf`, magic `%PDF-1.4`, a real TSLR certificate. The file is created by the generate call; do not invent the URL and GET it without generating first (a guessed sibling URL returned 404).

### 2.3 Proven Trichy sample (4 Dec 2026)

Use these codes as the offline fixture and as the standing test vector. **Do not add a new live portal call while applying this helper.**

| Level | Request parameter | Code | Name |
|---|---|---|---|
| District | `district` | `15` | Tiruchirappalli |
| Taluk | `taluk` | `01` | Tiruchirappalli West |
| Town | `town` | `002` | Tiruchirappalli City Corp. -Ponmalai Zone |
| Ward | `ward` | `017` | AG K. ABISHEKAPURAM (P) |
| Block | `block` | `0014` | 0014 |
| Survey | `surveyno` | `13` | 13 |
| Sub-division | `subdivno` | `0` | 0 |

Generated URL (after `getTSLRExtractPdf`, not a secret): `https://urbantamilnilam.tn.gov.in/Urban/pdf/TslrExtractMobile_15_01_002_017_0014_13_0.pdf`. Certificate printed 04-12-2026 at 13:51:22 (Asia/Calcutta), 2 pages, 75,156 bytes. Header matched ward **AG K. ABISHEKAPURAM (P)**, block **0014**, survey **13/0**, old survey **173-2H**.

Code padding observed: district/taluk 2 digits, town/ward 3 digits, block 4 digits, survey and subdiv **unpadded** (`13`, `0`). `surveyno=013` returned an empty sub-division list.

## 3. Inputs the code must accept

The helper must accept **names or codes** for district, taluk, town, ward, and block, plus **`surveyno` and `subdivno`** (required). Codes, if given, win over names.

```text
district / district_code
taluk    / taluk_code
town     / town_code
ward     / ward_code     # required — see below
block    / block_code
surveyno                 # e.g. "13"  (not "13/0")
subdivno                 # e.g. "0"
```

A single survey string like `"13/0"` may be split into `surveyno="13"` and `subdivno="0"`. Sub-division `"0"` is a real value, not "missing".

### 3.1 Ward code is required

`getWard` is **not a complete catalogue**. For town `002` (Ponmalai Zone) it returned only three wards (006, 014, 019) and **omitted** AG K. ABISHEKAPURAM (P), whose real code is **017**.

The same town + block `0014` can also have a survey `13/0` in **other wards** (004 = A.L.Ward PIRATIYUR EAST (P); 015 = X K. ABISHEKAPURAM (P)). Those are different land parcels. **Never guess the ward from survey 13/0 alone.**

Resolution rule for ward:

1. If the caller already supplies `ward` / `ward_code`, use it (normalize padding to 3 digits). Still confirm `getBlock` / `getSurveyNo` / `getSubDivNo` contain the requested block and survey when those loaders are used.
2. If only a ward **name** is supplied, match it against the `getWard` list (exact, then fuzzy — §3.2).
3. If the name is **not in the `getWard` list**, **fail loud**. Do not scan other ward codes, do not pick a neighbour with a similar name (015 vs 017), and do not call `getTSLRExtractPdf` until a unique ward code is provided. A bounded lookup may be designed later; it is not part of this helper's default path.

### 3.2 Name → code (every cascade level)

For district, taluk, town, ward, and block:

1. If a code is supplied and it appears in the loader list, use it.
2. Else **exact match** on the display name after normalisation: trim, collapse whitespace, case-fold, treat hyphen/dot/comma as optional, ignore a trailing `(P)` / `(p)` for matching but keep it on the recorded name. Example: `"Tiruchirappalli  West"` matches `"Tiruchirappalli West"`.
3. Else **fuzzy match** only if **exactly one** candidate is clearly closer than the rest (suggested: normalized name equality after removing punctuation, or a unique startswith / unique high similarity). Record the chosen name and code.
4. **Fail loud** if zero matches, or if two or more candidates remain. Raise a typed error that lists the candidates (codes + names), and do not pick silently.

Do not treat a taluk/town/ward name as a district name. Always walk the cascade with already-resolved parent codes.

## 4. Output

`fetch_tslr_pdf` should save the PDF under a gitignored output folder (for example `output/nilam_tslr_<timestamp>/`) and return:

1. **`pdf_path`** — local path to the saved file.
2. **Metadata** — codes actually used, resolved names, HTTP status, byte size, PDF page count, and print time if parseable from the certificate (English line: `The certificate was printed on DD-MM-YYYY at HH:MM:SS hrs.`). Also store the generate-call timestamp in Asia/Calcutta.
3. **Structured JSON** of key fields once `parse_tslr_pdf` has run (do not leave the product with a PDF-only result). Suggested shape:

```json
{
  "source": "nilam_mobile_getTSLRExtractPdf",
  "pdf_path": "output/nilam_tslr_…/TslrExtractMobile_15_01_002_017_0014_13_0.pdf",
  "codes": {
    "district": "15", "taluk": "01", "town": "002",
    "ward": "017", "block": "0014", "surveyno": "13", "subdivno": "0"
  },
  "names": {
    "district": "Tiruchirappalli",
    "taluk": "Tiruchirappalli West",
    "town": "Tiruchirappalli City Corp. -Ponmalai Zone",
    "ward": "AG K. ABISHEKAPURAM (P)"
  },
  "page_count": 2,
  "printed_at": "2026-12-04T13:51:22+05:30",
  "title": "EXTRACT FROM THE TOWN SURVEY LAND REGISTER",
  "rows": [
    {
      "survey": "13",
      "subdiv": "0",
      "old_survey": "173-2H",
      "locality": "",
      "extent": {},
      "owners": [],
      "remarks": "",
      "citation": ""
    }
  ],
  "warnings": []
}
```

`parse_tslr_pdf` must **check** that the header ward / block / survey / subdiv on the certificate match the codes requested. On mismatch, fail or add a hard warning; do not silently return the wrong parcel (this is how 004 / 015 were distinguished from 017).

Do not put personal owner names from the probe PDF into tests, docs fixtures, or commits. Use a synthetic / redacted fixture for parser tests.

## 5. Where it plugs in (later — not this pass)

Do **not** touch `ec_engine_orchestrator.py`, `engine_a_core.py`, `run_scrutiny_pipeline.py`, or the Patta Map extension in the first patch.

When approved later:

- **ai_legal Engine B:** after Engine A has extracted urban ward / block / town-survey from the deed schedule (`tslr_urban_parser.py` already does that from text), this helper fetches the official TSLR extract for correlation (owners, extent, old survey, remarks) with the EC and the deed chain. It does not replace survey-wise or document-wise EC.
- **ai_legal Engine A:** do not point deed-PDF fetch at this endpoint. This is a TSLR extract, not a sale deed.
- **AI_Patta / Patta Map:** the same helper can later supply the official urban TSLR PDF and parsed owner / extent fields for the map view. Keep the helper importable and free of Engine B orchestrator assumptions so both products can call it. A shared `nilam` package is optional; starting under `engines/engine_b/nilam_tslr_*.py` is enough.

**Feature flag (default off):** `AI_LEGAL_TSLR_ROUTE`

| Value | Meaning |
|---|---|
| `off` (default) | Do not call Nilam. Existing behaviour only. |
| `nilam_pdf` | Main route: `getTSLRExtractPdf` + GET `Fileurlpath`. |
| `nilam_captcha` | Fallback only, if later approved: `getCaptchaNew` + `getTSLRExtractWithCaptcha`. Not implemented in the first helper beyond a clear "not implemented / requires owner go" error. |
| `website` | Reserved for a website TSLR path. Not proven captcha-free. Do not implement now. |

**Build order:** (1) pure query + XML helpers + name resolution, fixture unit tests, no I/O; (2) HTTP client with **injected transport**, tests that never construct a live session; (3) PDF parser on a **synthetic** fixture; (4) only then, after an explicit owner go, one live end-to-end run. **No live Nilam or TNREGINET calls in CI.** No new live portal call while applying this note.

## 6. Standing rules (do not relax)

- Install tools and Python packages on the **D drive** only, not C.
- No HTTP Toolkit, Frida, unpinning, or TLS intercept.
- Never commit personal TSLR / EC / deed PDFs, captcha images, cookies, tokens, or secrets. Keep them in gitignored `output/` or `captures/`.
- Use a browser `User-Agent`. Do not log the full request URL with captcha values (fallback path).
- Be polite: small delay between cascade calls; no ward-code scanning in the default path; count any future approved live hit against a simple log. A formal daily budget for Nilam is an open question (§8).
- No force-push.
- Apply the change in `D:\ai_legal_clean` first, commit and push to GitHub, then copy the same docs (and later the same code) into `D:\Cursor_Workspace\ai_legal`. The workspace clone may be on another branch; do not switch that branch or merge as a side effect of this docs pass.
- No live portal call unless the owner has given an explicit go. This probe is already done.
- MailEC stays permanently out (EC overflow is date-split only). Unrelated to Nilam, but do not re-introduce it.

## 7. Helper sketch (apply this first)

Suggested files (new; do not rewrite `tslr_urban_parser.py` — that module parses **deed schedule text**, not the official extract PDF):

- `engines/engine_b/nilam_tslr_query.py` — bodies, XML parse, name resolution (no I/O)
- `engines/engine_b/nilam_tslr_http.py` — injectable transport client
- `engines/engine_b/nilam_tslr_parse.py` — `parse_tslr_pdf`
- `tests/test_nilam_tslr_query.py`, `tests/test_nilam_tslr_parse.py`
- `tests/fixtures/nilam_tslr/` — sanitized XML snippets only, **not** the personal probe PDF

Public signatures:

```python
# nilam_tslr_query.py

NILAM_URBAN_BASE = "https://urbantamilnilam.tn.gov.in/mobileurbantamilnilam/"

CASCADE = (
    "getDistrict",
    "getTaluk",
    "getTown",
    "getWard",
    "getBlock",
    "getSurveyNo",
    "getSubDivNo",
)

# POST field names actually proven (do not "fix" spelling):
FIELD_DISTRICT = "district"
FIELD_TALUK = "taluk"
FIELD_TOWN = "town"
FIELD_WARD = "ward"
FIELD_BLOCK = "block"
FIELD_SURVEY = "surveyno"
FIELD_SUBDIV = "subdivno"


class NilamNameError(ValueError):
    """Zero or ambiguous name matches. candidates is a list of (code, name)."""


class NilamWardUnresolvedError(NilamNameError):
    """Ward name was not in the (possibly incomplete) getWard list and no code was given."""


def parse_urban_xml(xml_text: str) -> list[dict]:
    """Return data rows as {code, name, attrs}, ignoring the Title row."""


def cascade_body(*, district=None, taluk=None, town=None, ward=None,
                 block=None, surveyno=None, subdivno=None) -> dict[str, str]:
    """Build the form body, omitting unset parents. Never emit *_code keys."""


def normalize_name(name: str) -> str:
    """Trim, collapse space, case-fold, drop punctuation and a trailing (P)."""


def match_code_or_name(
    rows: list[dict],
    *,
    code: str | None = None,
    name: str | None = None,
    kind: str,
) -> dict:
    """Exact code, then exact normalized name, then unique fuzzy. Fail loud otherwise."""


def split_survey(survey: str, subdiv: str | None) -> tuple[str, str]:
    """'13/0' + empty subdiv -> ('13', '0'). '0' is a real subdiv."""


def resolve_codes(
    inputs: dict,
    *,
    load_combo,  # (path: str, body: dict) -> str   injected, no live default
) -> dict:
    """
    Walk the cascade via load_combo. Return
    {codes: {...}, names: {...}, warnings: [...]} .
    Raise NilamWardUnresolvedError if the ward name is absent from getWard
    and inputs have no ward code.
    """
```

```python
# nilam_tslr_http.py

ENDPOINT_EXTRACT_PDF = "getTSLRExtractPdf"
# fallback, not implemented in v1 beyond a typed error:
ENDPOINT_EXTRACT_CAPTCHA = "getTSLRExtractWithCaptcha"
ENDPOINT_CAPTCHA_NEW = "getCaptchaNew"

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)


class NilamCaptchaRequiredError(RuntimeError):
    """getTSLRExtractWithCaptcha / getTSLRExtract_t returned Captcha=false."""


class NilamPdfError(RuntimeError):
    """Missing Fileurlpath, non-PDF body, or header/code mismatch."""


class NilamTslrClient:
    def __init__(self, transport, *, base: str = NILAM_URBAN_BASE, pause_s: float = 0.4):
        """transport.post(url, data, headers) -> Response-like (status, text, content, headers)."""

    def get_combo(self, path: str, body: dict) -> str:
        ...

    def fetch_tslr_pdf(
        self,
        codes: dict,
        *,
        dest_dir: str,
    ) -> dict:
        """
        POST getTSLRExtractPdf with cascade_body(**codes), parse Fileurlpath,
        GET the PDF, save under dest_dir, return {pdf_path, pdf_bytes, file_url,
        byte_size, page_count?}. Do not call captcha endpoints here.
        """
```

```python
# nilam_tslr_parse.py

def parse_tslr_pdf(pdf_bytes: bytes, *, expected_codes: dict | None = None) -> dict:
    """
    Extract title, header names (district/taluk/town/ward/block), survey/subdiv,
    old survey, print timestamp, page count, and row fields into the JSON in §4.
    If expected_codes is set, require header survey/block/ward to match.
    """
```

### Tests (fixtures only)

```python
# tests/test_nilam_tslr_query.py  (illustrative)

from nilam_tslr_query import (
    cascade_body, match_code_or_name, parse_urban_xml,
    resolve_codes, split_survey, NilamNameError, NilamWardUnresolvedError,
)

SAMPLE_TALUK = """<urban><response name='Title' value='--Select Taluk--'/><response   district_code='15'  name='03' value='Manapparai' /><response   district_code='15'  name='01' value='Tiruchirappalli  West' /></urban>"""

SAMPLE_WARD_INCOMPLETE = """<urban><response name='Title' value='--Select Ward--'/><response district_code='15' taluk_code='01' town_code='002' name='006' value='A.M Ward Piratiyur West' /><response district_code='15' taluk_code='01' town_code='002' name='014' value='Ao Panjappur (P)' /><response district_code='15' taluk_code='01' town_code='002' name='019' value='An Panjappur (P)' /></urban>"""


def test_cascade_body_uses_short_keys_not_star_code():
    body = cascade_body(district="15", taluk="01", town="002", ward="017",
                        block="0014", surveyno="13", subdivno="0")
    assert body == {
        "district": "15", "taluk": "01", "town": "002", "ward": "017",
        "block": "0014", "surveyno": "13", "subdivno": "0",
    }
    assert "district_code" not in body
    assert "survey_no" not in body


def test_split_survey_slash_form():
    assert split_survey("13/0", None) == ("13", "0")


def test_match_exact_name_collapses_spaces():
    rows = parse_urban_xml(SAMPLE_TALUK)
    hit = match_code_or_name(rows, name="Tiruchirappalli West", kind="taluk")
    assert hit["code"] == "01"


def test_ward_name_missing_from_incomplete_list_fails_loud():
    rows = parse_urban_xml(SAMPLE_WARD_INCOMPLETE)
    import pytest
    with pytest.raises(NilamWardUnresolvedError):
        match_code_or_name(rows, name="AG K. ABISHEKAPURAM (P)", kind="ward")


def test_ambiguous_name_fails_loud():
    rows = [
        {"code": "015", "name": "X K. ABISHEKAPURAM (P)", "attrs": {}},
        {"code": "017", "name": "AG K. ABISHEKAPURAM (P)", "attrs": {}},
    ]
    import pytest
    with pytest.raises(NilamNameError):
        match_code_or_name(rows, name="K. ABISHEKAPURAM", kind="ward")


def test_resolve_codes_with_injected_loader_trichy_vector():
    def load_combo(path, body):
        # return fixture XML for each path; never hit the network
        ...
    out = resolve_codes(
        {"district": "Tiruchirappalli", "taluk": "Tiruchirappalli West",
         "town": "Tiruchirappalli City Corp. -Ponmalai Zone",
         "ward": "017", "block": "0014", "surveyno": "13/0"},
        load_combo=load_combo,
    )
    assert out["codes"] == {
        "district": "15", "taluk": "01", "town": "002",
        "ward": "017", "block": "0014", "surveyno": "13", "subdivno": "0",
    }
```

Parser tests should use a **synthetic** one-page PDF (or extracted text fixture) with a header line containing a fictional ward / block / survey, plus a print-time line in the proven English format. **Do not** copy `output/nilam_tslr_probe_20261204_135122/*.pdf` into `tests/fixtures/`.

HTTP tests must inject a fake transport that returns the proven `Fileurlpath` XML and a small synthetic `%PDF-` body. Never construct `requests.Session` against urbantamilnilam in tests.

### Unified diff (new HTTP constants / client skeleton)

```diff
*** Begin Patch
*** Add File: engines/engine_b/nilam_tslr_http.py
+"""Captcha-free urban TSLR PDF client (TN Nilam mobile API). Transport is injected."""
+
+from __future__ import annotations
+
+from .nilam_tslr_query import NILAM_URBAN_BASE, cascade_body
+
+ENDPOINT_EXTRACT_PDF = "getTSLRExtractPdf"
+ENDPOINT_EXTRACT_CAPTCHA = "getTSLRExtractWithCaptcha"
+ENDPOINT_EXTRACT_T = "getTSLRExtract_t"
+ENDPOINT_CAPTCHA_NEW = "getCaptchaNew"
+
+BROWSER_UA = (
+    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
+    "AppleWebKit/537.36 (KHTML, like Gecko) "
+    "Chrome/120.0.0.0 Safari/537.36"
+)
+
+class NilamTslrClient:
+    def fetch_tslr_pdf(self, codes: dict, *, dest_dir: str) -> dict:
+        raise NotImplementedError
*** End Patch
```

(Implement the full client in the same file as §7 signatures. The patch above is the file placement; do not leave `NotImplementedError` in the applied helper.)

## 8. Open questions for Bala / Cursor

1. **Rural path.** Rural bases in the app config are `http://tamilnilam.tn.gov.in:8080/tnilam_MobileApp_Captcha/` (A-register, Chitta, `getCaptcha`). They were **not** probed. Is a captcha-free rural extract known, or does rural stay website + captcha until a separate go?
2. **Rate limits.** Urban combo and PDF calls showed no daily-limit error in this one-entry probe. What polite delay and daily budget should the product use so we do not hammer the host when users run many surveys?
3. **Rural port 8080.** A future rural capture must include port 8080 (the 4 Dec pktmon filter was 53/80/443 only). Confirm before any rural live work.
4. **FMB / collabland.** Config also has `https://collabland-tn.gov.in/CollabLandServiceUrban/BlockMap/ViewMap/pdf` (urban block map) and a rural approved-map PDF. In scope for this helper, a later pass, or out of scope?
5. **Captcha fallback.** If `getTSLRExtractPdf` is down, should the product wait, or may it use `getCaptchaNew` + `getTSLRExtractWithCaptcha`? Who types the captcha (user vs automated OCR)? Default recommendation: fail closed and do not OCR.
6. **Incomplete `getWard` at scale.** For production, should a missing ward name always require the user to type the ward code, or do we later allow an owner-approved, bounded search? Default in this helper: require the code.
7. **AI_Patta packaging.** Implement once under `engines/engine_b/nilam_tslr_*.py` and import from Patta later, or extract a small shared package now?
8. **Tamil combo / Tamil extract.** Do we need `get*_t` and `getTSLRExtract_t` in v1, or is English enough?
9. **Website TSLR.** `https://urbantamilnilam.tn.gov.in/Urban/` has a login + captcha portal (`Urban_Services`). Leave it unused until proven necessary?
10. **Engine D / scrutiny JSON.** Should parsed TSLR rows (owners, old survey, extent, remarks) be a first-class input to the later AI analysis engine, and if so in this schema or a tighter one?

## 9. Ask before a full wire-up

This pass stops at this note (and the existing investigation log). After the helper + fixture tests are in, ask before:

- turning `AI_LEGAL_TSLR_ROUTE=nilam_pdf` on in any orchestrator or the Patta Map extension;
- implementing the captcha fallback or any rural / collabland call;
- adding a live Nilam hit in CI or in a default pipeline run;
- committing any real TSLR PDF as a fixture.


## Status in this repo

Implemented in Engine R (generate and download only, NOT wired into any pipeline):

- engines/engine_r/nilam_tslr_query.py: open-cascade XML parsing, name or code resolution, strict ward rule.
- engines/engine_r/nilam_tslr_http.py: NilamTslrClient.fetch_tslr_pdf(codes, dest_dir=...) and generate_and_download(inputs, dest_dir=...).
- The captcha routes are not implemented (typed error; owner go needed). AI_LEGAL_TSLR_ROUTE defaults to off.
- Input mapping from the case into these names or codes is a later step. Tests use a fake transport only: tests/test_nilam_tslr.py.
