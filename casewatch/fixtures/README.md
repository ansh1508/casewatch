# Fixtures

Only real portal responses go here, with tokens, captcha ids and party names redacted.

| File | Source | Redactions |
|---|---|---|
| ecourts/token/default.json | Browser reply to `POST ?p=casestatus/getCaptcha`, 2026-12-07 | `app_token` replaced with 64 zeros; captcha id replaced; audio/refresh markup after the `<img>` trimmed |
| ecourts/token/invalid_request.json | Reply to the Python replay of getCaptcha, 2026-12-07 | none needed |
| ecourts_hc/history/UKHC010000012024.html | Browser reply to `o_civil_case_history.php`, 2026-12-07 | Party, advocate and IA-party names replaced; CNR, case and filing numbers replaced; order-PDF `filename` token replaced; history cut to 3 rows and orders to 2; `<style>` block and scripts dropped. Judges' names kept (public office). |
| ecourts_hc/search/party.json | Browser reply to `index_qry.php?action_code=showRecords` (party-name search), 2026-12-07 | Kept 2 of the records; names, `orderurlpath`, CNRs and case numbers replaced. The capture was cut off after `con`, so other top-level keys aren't reproduced. |
| ecourts_hc/bench/15.txt | Browser reply to `fillHCBench` for state 15 | none needed |

Still missing: `ecourts/search/<CNR>.json`, a real searchByCNR reply. It needs a human to solve the captcha in a browser (see docs/HAR_NOTES.md).
