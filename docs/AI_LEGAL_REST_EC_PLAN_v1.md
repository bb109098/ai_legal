# Ai_legal: REST-as-main-EC-route — CTO review and build plan

*Date: 2 Dec 2026 (IST). Written by the reviewing CTO. Owner: Bala.*
*Input reviewed: `DESIGN_REST_EC_PRODUCT_PLAN.md` (full file, 315 lines).*
*Audience: the Grok build agent, and Bala. No code has been run or written in this review; no live TNREGINET call was made.*

---

## 0. Verdict

**GO WITH CHANGES**, in the order in §5, under the constraints in §4. Do not wire Engine B to REST as the default path yet. The design is sound in shape (combine → count → date-split → download, REST main / website fallback) but has four gaps that must close first: no proven multi-village payload, no proven count method, an unverified daily-cap assumption, and a "same API the official app uses" legal question that is not a request-shape question. None of these need new live calls to start closing — they need fixtures, a merge-safety test, and one short written question for counsel. The single already-approved live call (§3.5) stands as evidence; no further live call happens without a new, separate approval naming exactly what will be sent.

---

## 1. What I checked and what I did not

**Checked (from the file only):** the routing logic, the field names and result codes claimed for the REST endpoints, the merge/split arithmetic, the device-identity table, the standing constraints, and the gap between what one dry run proved (42 entries, one village) and what the design needs (the full combined chain, which a different path already counted at 206).

**Not checked, because this review makes no live calls:** whether `surveyWise` actually accepts more than one `surVillageId` in `frmECSurveyBeans`; whether a count-only REST method exists; what the real REST daily cap is, per UUID or per IP; whether `getDocument` works with different parameters; the portal's Terms of Service; store policy for an extension or app that calls a government portal's internal API. Items of this kind stay **[UNKNOWN]** in this plan. Do not fill them from memory, and do not proceed past the point where a WP depends on one until it is answered by a fixture, a controlled test, or counsel.

---

## 2. Decision register — answers to §6

| # | Question | Answer |
|---|---|---|
| **1** | Combine-then-split as the primary design? | **Agree**, with one change: build the payload code so a **single call with all chain villages** is attempted first, but design the data structure (§3.1) so that **falling back to one call per village is a one-line change**, not a rewrite. Per-village calls are the fallback if the server rejects a mixed array (400/500/empty) — test this explicitly (WP-2) before deciding which is "the" path. Do not pick between them from reading the field names; the beans array having one `surVillageId` per bean suggests multi-village is supported, but that is a guess until tried. |
| **2** | Count-first on REST — is §4.3's approach acceptable? | **Acceptable as the starting method, with two required additions:** (a) treat the PDF-footer count as **parsed, untrusted text**, not a trusted field — write a parser with its own unit tests against saved fixture PDFs before it gates any download decision (§3.2); (b) the bisection on `1000002` needs a **termination rule** (minimum window, e.g. 1 calendar day, and a recursion/iteration cap) or it can loop or mis-split at a boundary (§3.3). A short separate pass to look for an undocumented count-only endpoint is worth **one** extra approved dry-run call (a plausible guess such as `.../count` or a `countOnly` flag observed nowhere in the APK notes is not worth guessing blind) — spend 30 minutes reading the APK's other controllers for anything that returns only a number before deciding there is none. |
| **3** | The 180 cap and 160 target | **Confirmed:** download when count ≤ 179; split when count ≥ 180; keep ~160 as the split target so slices are not tight against the boundary. Make both numbers named constants in one file (`ec_constants.py`), not re-typed anywhere. |
| **4** | Website fallback policy | **Agree with §4.4 as written**, plus one precision: "a previous count is already below 180" must mean a count taken **on the same combined query the job is trying to finish**, not a stale or partial count from an earlier run. Stamp every count with the exact query it was for (villages, surveys, date window) and its timestamp; never reuse a count across a different query shape. |
| **5** | Multi-village payload | Attempt the single combined call first (per #1); **before the first live attempt**, write down exactly what you expect each of the three outcomes (accept-and-return, reject-with-error, silently-drop-extra-villages) to look like, so a successful-looking response that silently dropped a village is not mistaken for a correct 200. A government REST API that validates loosely can return 200 while quietly honouring only the first bean — this is the most dangerous failure mode here because it looks like success. **Mandatory check (WP-4):** the merged entry count and the villages actually present in the returned PDF text must be cross-checked against the requested set every time, in code, not by eye. |
| **6** | DeviceUUID format and headers | Use a standard UUID v4 string (matches what Capacitor's `Device.getId()` typically returns), generated once per install with a cryptographically-fine RNG, stored in a gitignored local file, never regenerated. Do not invent a custom format. On headers: **you only confirmed User-Agent and `deviceUUID` as load-bearing in one dry run; that is not "the full set."** Before the first multi-village or count-related live call, capture the **complete header set the official app sends** from the existing static APK analysis (you already have it from log §38) and send exactly that set, not a reduced guess — missing an innocuous header (Accept, Accept-Language) is unlikely to break things but costs nothing to match and reduces the chance of being treated as anomalous traffic. |
| **7** | Website/PWA split: no server proxy; extension second, stores third | **Agree.** This is the correct order and the correct CORS-driven split (pack §4.5's table is sound). Add one rule: the website/PWA may show the **engine's working status and results**; it must never attempt to reach `tnreginet.gov.in` itself, directly or via our backend, even for a "quick check" feature. Any future request to add a convenience proxy is a **stop-and-ask** (§4.1 here). |
| **8** | MailEC | Agree with date-split first, MailEC to the end user's own email only, ingest on upload. **Add:** log that a MailEC was triggered (job id, date, no document content) so a stuck job is visible in run logs; **do not auto-retry MailEC** if the user doesn't upload the result — surface it to them instead. Confirm with counsel whether posting MailEC "in the user's name" needs an explicit consent string shown to the user at that moment (not just at account signup) — add this to the counsel question list (§6). |
| **9** | `getDocument` HTTP 500 — leave deed download on website path | **Agree.** Do not spend build time here now. One permitted action: during the next approved live pass, send **one** more `getDocument` call with a parameter set read fresh from the APK's actual request construction (not guessed), to confirm whether the 500 is a real server fault or a malformed request on our side, and record the result. If it is still 500, leave it alone until a later pass. |
| **10** | TSLR / ward-block stays separate, verbatim remarks only | **Agree.** Keep it out of the survey-wise beans; it answers a different question (urban ward/block identity) and mixing it into the chain's village/survey set would be exactly the kind of invented input the plan already forbids (§3.2, "must not be invented"). |
| **11** | Engine A horizon (1975) and depth cap (6) | **Keep both as safety stops**, with one addition: when the depth cap is the reason a branch stopped (not a real "no further PR" or horizon stop), **log it as a distinct, visible event** (`depth_cap_truncated`, not folded into the generic "stopped" reason), because a depth-cap truncation can silently under-collect villages/surveys for a long chain, which then under-collects the EC search set — a correctness risk, not just a performance guard. The existing worked example (9 deeds, depth 5) is inside the cap of 6 with only one spare level; that is a reasonable margin today but should be monitored, not assumed permanent, as more properties are run. |
| **12** | Risks and ToS; what else to measure on the first combined live run | See §6 (expanded risk register) and §3.4 below for the measurement list. |
| **13** | A better suggestion not listed | **Build the merge/dedupe logic and test it against the website's own 206-count example before writing any REST network code.** Everything in this plan — combine, count, split, download, merge — is a data-handling pipeline that can be built and proven with fixtures (recorded responses, including the one 42-entry PDF and the known 206 count) before it ever needs the portal to be reachable. This also de-risks the "silently dropped a village" failure mode in #5: a merge function with its own unit tests, built first, is what catches that failure the moment the real response comes in. |

---

## 3. Specific technical risks found in the design (not in the §6 list, but load-bearing)

### 3.1 The payload-shape fork needs one data model, not two code paths
If the single combined call is rejected, the fallback is "one call per village." Both paths then need the **same** downstream count/split/merge logic. Design the internal representation as **a list of (village, surveys[]) query units**, and let a single `request_ec(units, date_window)` function decide internally whether to send one call or N calls. This avoids duplicating the split/merge logic for the two cases, which is where bugs hide.

### 3.2 Count-by-footer-parsing is a text-extraction problem with a correctness tax
The plan currently plans to gate a download decision on text pulled from a PDF footer. Before this gates anything:
* Save the one confirmed 42-entry PDF and any other PDFs obtained as **fixtures**.
* Write a parser with its own test: given the fixture PDF bytes, return the integer. Test it on at least 2 known examples (42, and ideally a second count from a later approved call) before it is trusted in the pipeline.
* Decide now what happens if the parser cannot find a count (ambiguous footer text, multi-page count summary, OCR-free but format changed): it must **fail loud and stop**, never silently default to "under cap" or "over cap."

### 3.3 Date-bisection needs a hard termination rule and boundary-safe merging
"Bisect on `1000002`" needs:
* A minimum window (propose **1 calendar day**) below which the code stops bisecting and treats the slice as a hard overflow to route to MailEC (§4.6), not an infinite loop.
* A maximum bisection depth as a second safety stop (propose **10** splits), logged loudly if hit.
* **Dedupe by document registration number (and SRO), not by date-window membership**, when merging slices — a document registered exactly on a boundary date must not appear twice (if windows are inclusive on both ends) or be silently dropped (if windows are exclusive on one end and the boundary logic is wrong). Write this as a named merge step with its own test using two overlapping fixture slices before the real splitting code exists.

### 3.4 What to measure on the next approved combined live run (beyond 42 vs 206 and date-window honouring)
* Whether the returned PDF text actually contains entries attributable to **both** chain villages, not just the one already proven.
* The exact header set sent and received (status, any new header in the response worth noting).
* Timing, to get a second data point beyond the single 2.56 s run (for later rate-limit/UX planning, not for deciding anything today).
* Whether the response for an intentionally large combined query (if one is tried) comes back as `1000002`, a plain PDF with a large footer count, or something else not yet seen (document this as a new case, do not assume it matches either known pattern).

---

## 4. Rules for the build agent (same discipline as the pack's own standing constraints, made explicit)

### 4.1 Stop-and-ask triggers
* Any live call not explicitly named and approved in advance (what endpoint, what exact body, what you expect back).
* Any attempt to add a server-side proxy to the portal, for the website, PWA, or "just for testing."
* Any header, field, or endpoint not already documented in §3 or §4 of the design file, discovered only by trial.
* Any result code not in the known table (§3.5 of the design file): record it and stop, do not guess its meaning and branch on the guess.
* Any change to Engine A's lineage logic "to make the EC search set bigger/smaller" — Engine A's job is to report what the deeds say; it is never adjusted to fit Engine B's convenience.
* A merge/dedupe test that fails, or produces a count that does not match a known fixture total.

### 4.2 Evidence per work package
Each WP below ends with a short evidence note: what was built, what fixtures it was tested against, the test output, and what is explicitly **not** covered yet. No live network call counts as "testing" the split/merge/count logic — fixtures do.

### 4.3 Never
* Shared UUID across installs; UUID rotation to evade `1015`; logging/committing/chatting a UUID, cookie, JWT, or captcha value.
* Probing the real daily cap on purpose.
* Treating a 200 response as fully correct without the village/survey cross-check in §2 item 5.
* Shipping website-path captcha OCR as the default in any store or extension build (per the existing rule); OCR stays a desktop fallback behind an explicit choice.

---

## 5. Build sequence (fixtures and logic first; live calls are separate, named, approved events)

| WP | Task | Live call? | Exit evidence |
|---|---|---|---|
| **1** | Save the existing proof as fixtures: the 42-entry PDF, the known 206 website count, the `1000002`/`1015`/`1000001`/`1002` examples seen so far (as text descriptions if no raw body was kept). Create `tests/fixtures/ec_rest/`. | No | Fixture files exist and are referenced by path in the design doc's Appendix B update. |
| **2** | Build the unified query-unit data model (§3.1) and the two send-shapes (combined / per-village) behind one function, **unit-tested against fixtures only** (no network). | No | Tests pass for both shapes using recorded/fabricated sample bodies; no assertion depends on a live server. |
| **3** | Build and test the PDF-footer count parser (§3.2) against the saved fixture PDF(s). | No | Parser returns 42 on the known fixture; fails loud (raises, does not guess) on a malformed/missing-count fixture you construct on purpose. |
| **4** | Build and test the date-bisection controller (§3.3): termination rule, depth cap, and the dedupe-by-document-number merge, using synthetic overlapping fixture slices (you construct these by hand from the known examples; they do not need to be real portal output to test the logic). | No | Unit tests show: correct merge with no duplicates on an overlapping-boundary case; bisection stops at the minimum window; depth cap triggers a loud log, not a crash or a silent "done." |
| **5** | One approved live call: the single combined `surveyWise` for **both** 1579/2021 chain villages and both surveys, full period to yesterday. Capture full request/response (minus any secret) into a new fixture. Run the WP-2/3/4 logic against the real result. Check the village cross-check from §2 item 5. | **Yes — the one already-contemplated confirmation call in the design's own §5 item 2.** Needs Bala's explicit go immediately before sending, naming the exact body. | Evidence note states: did the server accept the mixed-village array or not; parsed count vs expectation; village cross-check result; whether this matches 42, something near 206, or neither. |
| **6** | Decide, from WP-5's actual result (not from guessing), whether the combined-call shape is the default or the per-village fallback is. Update `ec_constants.py` with 180/160. Wire Engine B's routing (REST main, website fallback per §4.4 of the design, with the "same-query" precision from §2 item 4 here). | No | Routing code + tests; no behaviour change to Engine A. |
| **7** | A second, separately approved live confirmation, chosen to probe one specific open question from §2 (count-method search, or a deliberately larger combined query to see the overflow behaviour) — not a repeat of WP-5. | **Yes, separately approved**, naming the exact call and what question it answers. | Evidence note; update the "known unknowns" list either way. |
| **8** | Only after WP-5 to WP-7 are clean: wire the device-identity rules (§4.5 of the design) into whichever client is first (desktop Python per the design's own order), with the UUID generation and storage rules in §2 item 6 here. | No (identity code only; it is exercised by the next live call, not this WP) | Unit test: UUID persists across two runs of the process, is never regenerated, is absent from any log output. |
| **9** | Counsel question list sent (not blocking WP-1 to WP-8, but blocking anything that ships to a store or to real customers): portal ToS for calling the same REST endpoints the official app uses, from a different client; consent wording for posting MailEC in a user's name; any data-residency or retention question for EC PDFs once downloaded. | No | Question list sent; answers logged when received. |
| **10** | `getDocument` single re-check per §2 item 9, with a freshly-read request shape from the APK (not guessed). | **Yes, separately approved**, one call. | Evidence note: still 500, or works; either way recorded and left alone until the next planned pass. |

**Exit gate for "REST is the default main path":** WP-1 to WP-6 clean, at least one combined-query live result cross-checked successfully, and the merge/split logic has passing tests against both fixtures and the one real combined result. Until then REST stays an explicitly-flagged experimental path and the website fallback remains the one actually relied upon for real jobs.

---

## 6. Expanded risk register

| # | Risk | Why it matters | Mitigation already in this plan |
|---|---|---|---|
| 1 | **Silent partial acceptance** of a multi-village payload (200 OK, but only one village actually searched) | Looks like success; produces an EC that is missing a title branch — the worst kind of error for a legal product | §2 item 5, §3.1, WP-5 cross-check |
| 2 | **Footer-count parsing breaks** on a layout change or a different PDF generator path | Silent wrong download/split decision | §3.2, WP-3 |
| 3 | **Date-boundary double-count or drop** when merging split slices | Wrong EC content delivered as "certified" | §3.3, WP-4 |
| 4 | **Unverified daily-cap assumption** (the ~100/day figure is from the *website* banner, not measured for REST) | Could trip `1015` far earlier or later than planned, mid-job, for a real customer | Do not probe; treat the website figure as unverified for REST; keep a conservative self-imposed ceiling and raise only with evidence |
| 5 | **ToS / app-identity question**: calling the same endpoints the official app uses, from a desktop client or browser extension, is a different legal question from "is the request shape correct" | Could be a terms violation even if technically it works every time | WP-9, flagged explicitly to counsel, not assumed clear by the design doc's own "not legal advice" line |
| 6 | **Depth-cap or horizon-cap silently truncating** a real chain | Under-collected EC search set, same class of harm as risk 1 | §2 item 11, distinct log event |
| 7 | **Store/extension review risk** if a government-portal-calling extension is seen as scraping or circumventing an intended UI flow | Could block the "extension, then stores" rollout the plan already wants | Counsel question in WP-9 before any store submission, not after |
| 8 | **MailEC consent gap** | Posting an official request in a user's name needs clear, timed consent, not just a signup checkbox | §2 item 8 |
| 9 | **Multi-surface load adding up** even with separate UUIDs, if many installs share one IP (e.g., an office) | Could trip an IP-level control nobody has confirmed exists | Already acknowledged as acceptable risk in the design; keep as a known, accepted risk, not a surprise later |
| 10 | **Treating one 2.5-second, one-village success as proof the design works** | A single data point is not a tested system | WP-5/6/7 require a real combined-query result before calling REST the default |

---

## 7. What is explicitly out of scope here (confirmed, not re-opened)

Engine C; the parked Engine B AI reviewer; switching Engine A's deed download to REST before `getDocument` is confirmed working; the official IGR helpdesk API; any TLS intercept, pinning bypass, or decrypt tooling; website captcha automation becoming the default anywhere outside the desktop fallback.

---

*End of plan. Work package evidence goes next to the fixtures in `tests/fixtures/ec_rest/` and the existing investigation log. Any live call not named in §5 is a stop-and-ask event per §4.1.*
