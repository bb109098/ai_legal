# Cursor note — wire official-app REST document-wise download

**Status:** live-proven on 3 Dec 2026 (11:40 IST, Asia/Calcutta); wired as the default route for Engine A document-wise lookup (`DOC_ROUTE_DEFAULT = "rest"` in `engines/engine_b/ec_constants.py`, Book 1 only, website+captcha fallback on unreachable/error — never on daily limit `1015`), matching Engine B (`EC_ROUTE_DEFAULT = "rest"`).

This note is for the person (or Cursor agent) applying the code change in `D:\ai_legal_clean` or `D:\Cursor_Workspace\ai_legal`, branch `fix/pr-lineage-citation-traversal-and-urban-tslr`.

## 1. What was proven (one live call)

`POST https://tnreginet.gov.in/portal/rest/ECRestController/getDocument` works without a captcha when the body is the official-app **document-wise form model**, not a search-result list row.

Standing case: deed **1579/2021**, SRO **20445** (Trichy Joint 1), `docTypeId` `"1"` (Regular Document), `langId` 1, `isPrDocWise` false.

| Item | Result |
|---|---|
| HTTP | **200** |
| `Content-Type` | `application/json;char=utf-8; charset=utf-8` |
| JSON keys | `base64String` only (173,648-byte response body) |
| Decoded file | valid PDF 1.7, **130,217 bytes**, **2 pages**, A4 landscape 842 × 595 pt, iText 7 (Registration Department) |
| What the PDF is | **Certificate of Encumbrance on Property** (document-wise EC) |
| Header facts | Date 03-Dec-2026; S.R.O. Trichy Joint 1; Document No. & Year 1579/2021; Property Type Plot With Building; Village Ward -AG (K.Abishekapuram); Survey 173/2H |
| Footer | `Number of Entries: 1` |
| Error codes | no `1015`, no `1000002`, no captcha, not an HTML error page |

The PDF was saved only under the gitignored folder `output/rest_doc_probe_20261203_114039/` and must not be committed. Evidence is in `docs/logs/2026-11-30_ec_portal_investigation.md` §45.

## 2. Why the earlier getDocument call returned HTTP 500

§39.4 (2 Dec 2026) posted the **getDocSearchPropBean list item** plus `langId: 1`, thinking that was `downloadEC(t)`. That shape exists only on the **survey-wise** page (`4015.*.js`): `downloadEC(t)` stringifies the list row `t` after setting `t.langId`. It was not retried today.

The **document-wise** page (`3520.f9c41b2f3dcd65d1.js`) is different:

```js
// onSearchClick — list the property / document
const r = {...viewECModel};
r.isPrDocWise = ("1" != viewECBy);
postAPIWithLoader(JSON.stringify(r), endPoints.getDocumentWiseEC);
// getDocumentWiseEC = ECRestController/getDocSearchPropBean

// downloadEC() — no list-item argument; Download EC button
const r = {...viewECModel};
r.isPrDocWise = ("1" != viewECBy);
postAPIWithLoader(JSON.stringify(r), endPoints.getDocumentWiseDoc);
// getDocumentWiseDoc = ECRestController/getDocument
// success: response.base64String saved as temp.pdf
```

`viewECModel` fields actually set by the form: `langId`, `sroId`, `docNO`, `regYear`, `docTypeId`, plus `isPrDocWise`. The model constructor also has `ecSurveyList: []`. `name` / `mailId` exist on the form but are not required for this download. Dropdown `sroId` must be the value before `:`, as already implemented by `split_sro_id` (`20445:1` → `"20445"`).

The successful live body (same field set as the already-proven §39.4 search) was:

```json
{
  "sroId": "20445",
  "docNO": "1579",
  "regYear": "2021",
  "docTypeId": "1",
  "langId": 1,
  "isPrDocWise": false
}
```

Headers (already in `ec_rest_http.rest_headers`): `Content-Type: application/json`, ordinary browser `User-Agent` (stock Python-requests UA is closed with no status), and `deviceUUID` from `load_or_create_device_uuid` (never log, print, or commit it).

## 3. What this is (and what it is not)

- **Not a certified copy or scan of the sale deed.** There is no full "Schedule of Property" deed scan and the PDF title is the **Certificate of Encumbrance on Property** (document-wise EC). Do not treat `getDocument` as a certified deed-copy scan when full deed recitals are required.
- No other public "download the registered document" REST path was found in the official-app endpoint table in `main.*.js`. (The website path `EngineACore.fetch_portal_document` → `/portal/webHP` `viewECDocWise=true` also extracts property schedule rows and downloads the document-wise EC PDF, though it also supports Book 4.)
- **Not a substitute for survey-wise EC.** This document-wise EC has **1 entry** (the named deed). The chain's history still comes from `ECViewRest/surveyWise` (`EC_ROUTE_DEFAULT = "rest"`, website+captcha fallback).
- The survey-wise `downloadEC(listItem)` shape was **not** re-tested (one-call budget used on the form-model path). Leave it parked.

## 4. Wired architecture (current policy: REST default, website+captcha fallback)

Both Engine A document-wise lookup and Engine B survey-wise EC use the official-app REST route by default, with website+captcha as fallback only when REST is unreachable or errors:

1. **Helper (`engines/engine_b/`):**
   - `engines/engine_b/ec_rest_query.py` — `document_wise_body(...)` (no I/O).
   - `engines/engine_b/ec_rest_http.py` — constants `ENDPOINT_GET_DOCUMENT` / `ENDPOINT_DOC_SEARCH`, and `RestEcClient.get_document` / `get_doc_search` that reuse `post()` + `classify_response` (already decodes `base64String`).
2. **Engine A default route (`DOC_ROUTE_DEFAULT = "rest"`):** `EngineACore.fetch_portal_document` calls `fetch_portal_document_rest` (`ECRestController/getDocument`, Book 1 only) by default and parses schedules / prior-registration citations from the 1-entry document-wise EC PDF. On unreachable or HTTP/extract error (`fallback_allowed=True`), it falls back to the website+captcha path (`/portal/webHP`). Daily limit `1015`, genuine nil (`1002`), and non-Book-1 (`REST_BOOK1_ONLY`) do **not** fall back to website.
3. **Engine B default route (`EC_ROUTE_DEFAULT = "rest"`):** `ECEngineOrchestrator.run_for_engine_a_output` uses `ECViewRest/surveyWise` by default (`normalize_ec_route`), with website+captcha (`run_website_union`) as fallback only on `STATUS_FALLBACK` (unreachable/repeated errors), never on daily limit `1015` or overflow.
4. **Feature flags / overrides:** `--doc-route` / `AI_LEGAL_DOC_ROUTE` (`rest` default; `website` forces website+captcha; `AI_LEGAL_REST_DOCWISE=1` also selects `rest`) and `--ec-route` / `AI_LEGAL_EC_ROUTE` (`rest` default; `website` forces website+captcha).

## 5. Function signatures (suggested)

```python
# ec_rest_query.py

def document_wise_body(
    *,
    sro_id: str,
    doc_no: str,
    reg_year: str,
    doc_type_id: str = "1",
    lang_id: int = 1,
    is_pr_doc_wise: bool = False,
) -> Dict[str, Any]:
    """JSON body for getDocSearchPropBean and getDocument (3520.js viewECModel)."""
    if not str(doc_no).strip() or not str(reg_year).strip():
        raise ValueError("doc_no and reg_year are required")
    return {
        "sroId": split_sro_id(sro_id),
        "docNO": str(doc_no).strip(),          # official spelling is docNO, not docNo
        "regYear": str(reg_year).strip(),
        "docTypeId": str(doc_type_id).strip() or "1",
        "langId": int(lang_id),
        "isPrDocWise": bool(is_pr_doc_wise),
    }
```

```python
# ec_rest_http.py

ENDPOINT_GET_DOCUMENT = "ECRestController/getDocument"
ENDPOINT_DOC_SEARCH = "ECRestController/getDocSearchPropBean"

class RestEcClient:
    def get_doc_search(self, body: Dict[str, Any]) -> ClassifiedRestResponse:
        return self.post(ENDPOINT_DOC_SEARCH, body)

    def get_document(self, body: Dict[str, Any]) -> ClassifiedRestResponse:
        return self.post(ENDPOINT_GET_DOCUMENT, body)
```

Response handling is already in `classify_response`: HTTP 200 + `base64String` → `KIND_PDF` with decoded `pdf_bytes`; `errorcode` 1015 → `KIND_DAILY_LIMIT`; `serviceStatus` 1000002 → `KIND_OVERFLOW` (date-split only; **MailEC is never called**); 1000001 / 1002 → `KIND_NIL`; HTTP 500 HTML → `KIND_UNREACHABLE`. After a PDF is saved, read the footer count from the PDF (it is not in the JSON), the same way survey-wise already does.

`getDocSearchPropBean` returns a **JSON array** of property beans (`docIndexId`, `RegDocNo`, `conveyanceMetro`, `regSroId`, `regSroName`, `regVillageName`, `surveyNos`, …), not a `base64String`. `classify_response` will currently label a successful list as `KIND_ERROR` ("unclassified REST response") with `json_keys` empty (because the payload is a list, not a dict). If Cursor adds `get_doc_search`, extend classification (or a thin wrapper) to accept a list of dicts as `KIND_DOC_LIST` / similar, **with tests**, before any live use of the list endpoint. Today's live proof was `getDocument` only; do not add a new live `getDocSearchPropBean` call unless the owner approves one.

## 6. Tests to add (fixtures only, no live portal)

In `tests/test_ec_rest_query.py` (and a short classify test if a list-kind is added):

- `split_sro_id` already covered; `document_wise_body(sro_id="20445:1", doc_no="1579", reg_year="2021")` equals the JSON above with `sroId == "20445"`.
- `docNO` spelling (not `docNo`); `isPrDocWise` default false; `is_pr_doc_wise=True` when previous-document-wise is requested.
- Empty `doc_no` or `reg_year` raises.
- `classify_response` already covers `base64String` → PDF, 1015, 1000002, 1002, empty 200, raw `%PDF`, HTTP 500. Reuse `tests/fixtures/ec_rest/footer_count_42.pdf` — **do not** add the personal 1579/2021 PDF as a fixture.
- Transport is injected; tests must never construct `RequestsTransport` or call the portal.
- A redaction test already exists: `deviceUUID` must not appear in logs or exception text.

## 7. Concrete patch (helper only — apply this first)

Do not touch `ec_engine_orchestrator.py`, `engine_a_core.py`, or `run_scrutiny_pipeline.py` in the first patch.

### `engines/engine_b/ec_rest_query.py`

At the end of the file (before or after `VillageCrosscheckError` is fine), add `document_wise_body` as in §5.

### `engines/engine_b/ec_rest_http.py`

Next to the existing endpoint constants:

```diff
 EC_REST_BASE = "https://tnreginet.gov.in/portal/rest/"
 ENDPOINT_SURVEY_WISE = "ECViewRest/surveyWise"
 ENDPOINT_LOAD_VILLAGE = "ECViewRest/loadVillage"
 ENDPOINT_LOAD_SRO = "ECViewRest/loadSro"
 ENDPOINT_LOAD_DISTRICT = "ECViewRest/loadAllDistrict"
+ENDPOINT_GET_DOCUMENT = "ECRestController/getDocument"
+ENDPOINT_DOC_SEARCH = "ECRestController/getDocSearchPropBean"
```

At the end of `RestEcClient`:

```diff
     def survey_wise(self, body: Dict[str, Any]) -> ClassifiedRestResponse:
         return self.post(ENDPOINT_SURVEY_WISE, body)

     def load_village(self, body: Dict[str, Any]) -> ClassifiedRestResponse:
         return self.post(ENDPOINT_LOAD_VILLAGE, body)
+
+    def get_doc_search(self, body: Dict[str, Any]) -> ClassifiedRestResponse:
+        return self.post(ENDPOINT_DOC_SEARCH, body)
+
+    def get_document(self, body: Dict[str, Any]) -> ClassifiedRestResponse:
+        return self.post(ENDPOINT_GET_DOCUMENT, body)
```

### `tests/test_ec_rest_query.py`

```python
from ec_rest_query import document_wise_body

def test_document_wise_body_matches_official_app_form_model():
    body = document_wise_body(sro_id="20445:1", doc_no="1579", reg_year="2021")
    assert body == {
        "sroId": "20445",
        "docNO": "1579",
        "regYear": "2021",
        "docTypeId": "1",
        "langId": 1,
        "isPrDocWise": False,
    }

def test_document_wise_body_previous_document_flag():
    body = document_wise_body(
        sro_id="20445", doc_no="2776", reg_year="1983", is_pr_doc_wise=True
    )
    assert body["isPrDocWise"] is True
    assert body["docNO"] == "2776"
    assert body["regYear"] == "1983"

def test_document_wise_body_requires_doc_and_year():
    import pytest
    with pytest.raises(ValueError):
        document_wise_body(sro_id="20445", doc_no="", reg_year="2021")
    with pytest.raises(ValueError):
        document_wise_body(sro_id="20445", doc_no="1579", reg_year="")
```

## 8. Standing rules (do not relax)

- Never print, log, commit, or paste `deviceUUID`, cookies, tokens, captcha values, credentials, or personal deed/EC PDF bytes.
- Official personal PDFs stay gitignored (`output/`, `captures/`). Do not add the 1579/2021 probe PDF to `tests/fixtures/`.
- MailEC is permanently out. Overflow is date-split only.
- Do not rotate `deviceUUID` to evade daily limit `1015`.
- No live portal call unless the owner has given an explicit go. Today's live proof is done; Cursor should not add another live `getDocument` / `getDocSearchPropBean` call while applying this helper.
- No HTTP Toolkit, Frida, unpinning, or TLS intercept.
- No force-push.
- Installs only on D when a package is required.
- Record any future approved live hit in `docs/logs/2026-11-30_ec_portal_investigation.md`.

## 9. Current boundaries (ask before expanding)

Engine A document-wise REST (`DOC_ROUTE_DEFAULT = "rest"`, Book 1, website+captcha fallback) and Engine B survey-wise REST (`EC_ROUTE_DEFAULT = "rest"`, website+captcha fallback) are both active defaults. Ask before:

- treating `getDocument` as a certified deed-PDF scan (it is a 1-entry document-wise EC);
- a live re-check of the survey-wise `downloadEC(listItem)` shape;
- a new live `getDocSearchPropBean` call.

