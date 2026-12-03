# Urban TSLR sample: capture sheet for a human

Why this is needed: the public TNGIS lists return an empty survey list for the urban case
(Tiruchirappalli City Corp. - Ponmalai Zone / Ward AG K. ABISHEKAPURAM (P) / Block 14).
The TSLR content sits behind the GI Viewer login. The agent does not log in, does not
type or store any password, and never automates captcha or OTP. A person captures one
redacted sample so Phase 3 can be written against real field names.

## Who and where
- Bala (or the user), in his own browser, with his own login to Patta Map / GI Viewer.
- Type the captcha and OTP (if asked) yourself. Do not share them with anyone.

## Steps
1. Sign in to Patta Map / GI Viewer yourself.
2. Choose: Tiruchirappalli > Tiruchirappalli West > Tiruchirappalli City Corp. - Ponmalai Zone >
   Ward AG K. ABISHEKAPURAM (P) > Block 14 > Survey 13 > Sub-division 0.
3. Take two screenshots: the Land Details tab and the Ownership tab.
4. Blur or black out before saving: owner name, patta number, mobile number, any ID number.
5. Do not include the address bar, cookies, tokens, session id, CSRF value, or browser dev tools.
6. If the browser Network tab shows the response, you may also save only the JSON field NAMES
   (keys) with all values replaced by `X`. Do not save raw responses.
7. Save as `tests/fixtures/engine_r/phase3b_urban_block14_redacted.png` (and `.json` for keys).

## What the sample must show (nothing else is needed)
- Land type / classification wording (patta, poramboke, government, etc.) exactly as displayed.
- Extent and its unit (sq ft, sq m, acre-cent) exactly as displayed.
- Whether co-owners appear as a list.
- Whether a sub-division field exists for urban and what the dropdown offers.

## Status
Awaiting the human capture. Until it arrives, urban cases return `NEEDS_GI_VIEWER_SESSION`
and the engine never guesses urban field meanings.

## Credential note
A test password was pasted in chat earlier. It was never used, stored or committed in this
repository. Change it after testing as already planned.
