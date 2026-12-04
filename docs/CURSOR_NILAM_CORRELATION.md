# Cursor note — Nilam rural↔urban survey correlation

**Status:** contract mapped; follow-up probed 4 Dec 2026 (17:14–17:16 and 17:25 IST, Asia/Calcutta). **Do not wire a product helper.** No successful mapping payload was captured (26 live calls across both passes).

This note is for the person (or Cursor agent) working in `D:\ai_legal_clean` or `D:\Cursor_Workspace\ai_legal`, branch `fix/pr-lineage-citation-traversal-and-urban-tslr`.

Evidence: `docs/logs/2026-12-04_tn_nilam_calling_method.md` §11–§12. Raw probe bodies stay under the gitignored folders `output/nilam_correlation_probe_20261204/` and `output/nilam_correlation_followup_20261204/` and **must not be committed**.

## 1. Goal

Can a **rural revenue survey** resolve the matching urban **town / ward / block / town-survey**, and the reverse, using the TN Nilam mobile correlation APIs — without a captcha?

Short answer:

- **Survey number alone is not enough** in either direction.
- The APIs are **public POST form endpoints, no login, no cookie, no captcha field**.
- The **parameter contract is now known**. A live **success list was not obtained** in this 20-call cap (urban submit returned `Invalid Data Found`; rural-side loaders on the urban host are currently erroring in the server database layer).
- **Do not wire** a correlation helper until one call returns `Result` other than `-1` / `0` with a real `<Correlation>` list (or a clearly documented success code) and the XML field names are recorded.

## 2. How it works

Single urban host, HTTPS, `POST application/x-www-form-urlencoded`, browser User-Agent. No auth.

| Item | Value |
|---|---|
| Base URL | `https://urbantamilnilam.tn.gov.in/mobileurbantamilnilam/` |
| Method | `POST` |
| Body | `application/x-www-form-urlencoded` |
| Auth | none. No `Set-Cookie` on any call in this pass |
| Captcha | **No.** None of these paths have a captcha parameter in the WADL (unlike `getTSLRExtractWithCaptcha`) |
| Public contract | `GET …/application.wadl` (Jersey 1.1.5.1) lists every method and form field. Safe to re-read; it is documentation, not an extract |
| Tamil | There are **no** `getCorrelation_t` twins. The same paths take `lang` (try `en` / `E` / Tamil equivalent). The app's Tamil menus post to these same URLs and use Tamil combo loaders (`getDistrict_t`, …) where a combo is needed |

Response wrapper (observed on the three submit paths):

```xml
<UrbanCorrelation>
  <Result>0</Result>
  <CorrelationList>
    <Correlation>Invalid Data Found</Correlation>
  </CorrelationList>
</UrbanCorrelation>
```

| `Result` | `<Correlation>` text | Meaning in this pass |
|---|---|---|
| `-1` | `Server Error` | Required fields missing (empty body, or urban submit without `flag` / `lang`) |
| `0` | `Invalid Data Found` | Fields accepted; this input was rejected (wrong `flag`, no mapped row, or codes not valid for correlation) |
| other | *(not seen)* | A real list is expected here. Exact child tags are **unknown** until a success is captured. Dart identifiers include `rdistrict`, `rtaluk`, `rvillage`, `rsurveyno`, `rsubdivno`, `CorrelationList`, `UrbanCorrelation` |

Do not parse this wrapper as the urban combo `<urban><response name=… value=…/></urban>` shape.

## 3. Endpoints and minimum inputs

All paths are under the base URL above. `lang` is listed on every correlation method in the WADL. `flag` exists only on `getCorrelationUrban` (the app uses that same path for both **Urban to Rural** and **Resurvey of Town** — `flag` is almost certainly the discriminator; only `flag=0` was tried).

| Path | Role | POST fields (from WADL) | Captcha | Live result this pass |
|---|---|---|---|---|
| `getRuralTaluk` | Rural taluk list for the Rural→Urban form | `district`, `lang` | No | Empty body: HTTP 500 NPE. With `district=15` and `lang=en` or `lang=E`: HTTP 500, Postgres `column index is out of range: 1, number of columns: 0`. **Loader looks broken on the server.** |
| `getRuralVillage` | Rural village list | `district`, `taluk`, `lang` | No | Empty body: HTTP 500 NPE. No fielded call after the taluk loader failed. |
| `getTalukCombine` | Combined-form taluk list | `district`, `lang` | No | Empty / no `lang`: HTTP 500 NPE. With `district=15` + `lang=en` (17:25 IST): HTTP 500, Postgres `syntax error at or near "as"`. **Server SQL bug.** |
| `getTownVillageCorrelation` | Town↔village pairing for the combined form | `district`, `taluk`, `lang` | No | Empty body and `district`+`taluk` without `lang`: HTTP 500 NPE. Not retried with `lang` (cap). |
| `getTownVillage` | Related town/village combo (not in the correlation menu submit, but in the WADL) | `district`, `taluk`, `lang` | No | **Not probed.** |
| `getCorrelation` | **Rural → urban** statement | `rdistrict`, `rtaluk`, `rvillage`, `rsurveyno`, `rsubdivno`, `lang` | No | Empty body: HTTP 200, `Result=-1`, `Server Error`. Fielded 17:25 IST with `173`/`2H` + `lang=en` then `E`, but **`rvillage` was a false match** (`312` K.Sathanoor Osouth, not Abishekapuram): same `Result=-1`, `Server Error`. This parcel’s rural village was not found on `:8080`, so rural→urban is still unproven. |
| `getCorrelationUrban` | **Urban → rural** (and resurvey) | `district`, `taluk`, `town`, `ward`, `block`, `surveyno`, `subdivno`, `flag`, `lang` | No | Empty / missing `flag`+`lang`: HTTP 200, `Result=-1`, `Server Error`. Known Trichy sample + `lang=en` and **`flag=0` or `flag=1`**: both HTTP 200, `Result=0`, `Invalid Data Found`. No mapping list. |
| `getCorrelationCombine` | Combined statement | `district`, `taluk`, `townvillage` (not `town`), `ward`, `block`, `surveyno`, `subdivno`, `lang` | No | Empty body and urban sample **without** `townvillage` / `lang`: HTTP 200, `Result=-1`, `Server Error`. |

Worked sample used on `getCorrelationUrban` (same parcel as the captcha-free TSLR PDF; old survey on that certificate is **173-2H**):

`district=15`, `taluk=01`, `town=002`, `ward=017`, `block=0014`, `surveyno=13`, `subdivno=0`, `flag=0`, `lang=en`.

## 4. Can a survey resolve the other side's place codes?

**No — not from a survey number alone, and not for this sample with the inputs we could prove.**

### Rural survey → urban ward / block / town-survey

Minimum inputs, from the WADL and the app's Rural-to-Urban form:

1. Rural **district**, **taluk**, and **village** codes.
2. Rural **survey** and **sub-division** (`rsurveyno`, `rsubdivno`).
3. `lang`.

Rural place codes should be resolved on the proven `:8080` cascade, not `getRuralTaluk` / `getRuralVillage` on the urban host (those 500). `VillageEnglish` keys are now live-proven: `DistrictCode` + `TalukCode`.

For the known Trichy parcel (urban ward **AG K. ABISHEKAPURAM (P)**, old survey **173-2H**):

- Tiruchirappalli East (`TalukCode=11`) returned only **Alathur (`047`)**.
- Srirengam (`07`) returned 58 villages and **no Abishekapuram**.
- The TSLR PDF names urban taluk **Tiruchirappalli West** and that ward; it does not print a rural village code. There is no rural “Tiruchirappalli West” taluk on `:8080`.

Without a real `rvillage`, `getCorrelation` could not be tested on this parcel. A mistaken call with Srirengam village `312` + `173`/`2H` returned `Result=-1`, `Server Error` (`lang=en` and `lang=E`). That does not establish whether the endpoint would work with the correct village.

### Urban survey → rural village / rural survey

Minimum inputs: full urban place chain (`district`…`subdivno`) plus **`flag`** and **`lang`**. An urban survey without ward / block still cannot jump to a rural village.

The known sample with `flag=0` and again with `flag=1` (both `lang=en`) returned `Result=0`, `Invalid Data Found`. No rural codes were returned. Either this parcel has no row in the correlation table, or some other unproven flag / format is required.

### SRO

Still unused. These APIs do not take an SRO code.

### Partial alternative already in hand

The captcha-free urban TSLR PDF for this sample already prints old survey **173-2H**. That is a text-level rural survey hint from the extract itself, **not** a ward/block/village code lookup, and it only appears after you already have the urban codes.

## 5. What Cursor should (not) build

- **Do not** add a production correlation helper yet.
- **Do** keep using the proven urban combo + `getTSLRExtractPdf` path (`docs/CURSOR_NILAM_TSLR_CAPTCHA_FREE.md`) when urban codes are already known.
- If a follow-up probe captures a success XML, a small offline helper is then reasonable: inputs = the minimum field set above; output = parsed `UrbanCorrelation` rows; no captcha, no session. Reuse the urban TSLR HTTP helper's browser UA and form POST style. Unit-test against a saved XML fixture; do not hit the live host from CI.
- Workaround for rural place codes: rural `:8080` combo, not `getRuralTaluk` (currently 500).

## 6. Open questions

1. What `flag` values other than `0` and `1` might mean (both of those returned `Invalid Data Found` on this sample).
2. What does a successful `<UrbanCorrelation>` list look like (child tag names, codes vs names)? Still unseen.
3. Are `getRuralTaluk` / `getTalukCombine` / `getTownVillageCorrelation` failing for everyone (server SQL bugs), or only for some `lang` / district forms? `getTalukCombine` with `lang=en` is a confirmed SQL syntax error.
4. Where is the rural `rvillage` for a fully urbanised panchayat ward such as AG K. Abishekapuram — a historical code, a different taluk, or simply absent from current VillageEnglish?

## 7. Side observation (not probed, do not call in this pass)

The same WADL also advertises captcha-less **GET path-style** extracts on this host, for example `getChittaExtract/{district}/{taluk}/{village}/{pattano}` and `getAregExtract_pojo/{district}/{taluk}/{village}/{surveyno}/{subdivno}`. These were **not** hit. They are a later inventory item only — do not treat them as proven just because they appear in the WADL.

## 8. Suggested next step

A helper is **not** worth wiring yet: we still have no success XML to parse, `getCorrelationUrban` rejected the known sample for both `flag=0` and `flag=1`, and this parcel has no current rural village on the `:8080` lists we checked.

If correlation is still wanted later, pick a **different** parcel that still appears as a rural village on `VillageEnglish`, then send one `getCorrelation` with the real `r*` codes. Do not spray remaining Trichy taluks for this ward unless there is a new lead on `rvillage`. Re-read the WADL only if the contract may have changed. Same rules: no captcha solving, no Frida / HTTP Toolkit / TLS decrypt, browser UA, low call cap, save XML under `output/` only.

Evidence of this follow-up: `docs/logs/2026-12-04_tn_nilam_calling_method.md` §12.
