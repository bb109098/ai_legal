# Owner notes on the CTO review (`AI_LEGAL_REST_EC_PLAN_v1.md`)

**Date:** 2 Dec 2026, Asia/Calcutta.  
**Status:** these notes override the copied CTO review where they conflict. The review file itself is an unchanged copy of `C:\Users\acer\Downloads\AI_LEGAL_REST_EC_PLAN_v1.md`.

Bala's directions after reading the review (t143u), applied before WP-1–WP-4 were built:

## 1. MailEC is not required — remove it from the product path

Do **not** post `ECViewRest/MailEC`, do not collect a name or email for overflow, and do not route a hard overflow to a company or user inbox.

The official app still uses `serviceStatus 1000002` as a size-overflow signal. We treat that only as **overflow without a count**: date-split and count again. If a 1-day window is still over the cap, or the bisection depth cap is hit, **fail loud** and stop. That job is incomplete, not mailed.

Counsel questions in the CTO review that are only about MailEC consent wording are therefore out of scope unless MailEC is later re-opened by the owner.

## 2. Official-app add / add / one search JSON

In the official app the user adds one village + survey number, taps Add, adds another pair, and then searches. The submitted JSON is **one** `surveyWise` body whose `frmECSurveyBeans` array holds every added pair.

Engine B must send that same combined multi-bean payload first (WP-2 `shape=combined`). The per-village shape stays behind the same function as a one-line fallback if a later approved live call shows the server rejecting a mixed-village array. We do not invent extra dropdown villages.

## 3. Count, then date-split, then count again, until under the limit

Flow: combine all chain villages and surveys → check the total record count → if it is 180 or more, split by date → check each slice again → split again if needed → download only windows whose count is **below 180** (count ≤ 179). Split target remains ~160. Do not split by survey.

How row counts should behave is implemented and tested in `engines/engine_b/ec_rest_split.py` (see the module docstring): preferred splits are contiguous and non-overlapping (`[start, mid]` and `[mid+1, end]`); merge still dedupes by `(document number, year, SRO)`; if a known parent count C and the merged unique count disagree, fail loud; MailEC is not an escape hatch.

## 4. What was built in this pass (WP-1 through WP-4, offline only)

See `tests/fixtures/ec_rest/README.md` and the tests `tests/test_ec_rest_query.py`, `tests/test_ec_rest_footer.py`, `tests/test_ec_rest_split.py`.

**Not done in this pass (as the CTO review required):** no live portal calls; REST is **not** made the Engine B default (that is WP-6, after an approved combined live call); no deviceUUID wiring; no `getDocument` retry.
