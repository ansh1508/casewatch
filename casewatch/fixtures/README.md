# Fixtures

Only real portal responses go here, with tokens, captcha ids and party names redacted.

| File | Source | Redactions |
|---|---|---|
| ecourts/token/default.json | Browser reply to `POST ?p=casestatus/getCaptcha`, 2026-12-07 | `app_token` replaced with 64 zeros; captcha id replaced; audio/refresh markup after the `<img>` trimmed |
| ecourts/token/invalid_request.json | Reply to the Python replay of getCaptcha, 2026-12-07 | none needed |
| ecourts_hc/history/UKHC010000012024.html | **Raw** live reply to `o_civil_case_history.php` (Python, 2026-12-07) | Party, advocate and IA-party names replaced; CNR, case and filing numbers replaced; order-PDF `filename` tokens replaced. Otherwise byte-for-byte, including the unclosed hearings table. Judges' names kept (public office). |
| ecourts_hc/search/party.json | **Raw** live reply to `showRecords` (party-name search, Python, 2026-12-07) | All real top-level keys kept (`con`, `court_code`, `Error`, `totRecords`, ...); `con` cut from 55 records to 2, with names, `orderurlpath`, CNRs and case numbers replaced. |
| ecourts_hc/landing/default.html | **Raw** live `main.php` reply, cut to the High Court `<select id="sess_state_code">` element (bytes unchanged) | none needed: public list of courts |
| ecourts_hc/case_types/default.txt | **Raw** live `fillCaseType` reply for the Delhi High Court (Python, 2026-12-09), bytes unchanged | none needed: public list of case types |
| ecourts_hc/bench/15.txt | **Raw** live reply to `fillHCBench` for state 15 | none needed (note the leading UTF-8 BOM) |

An earlier version of the history fixture came from the browser's DOM. The browser had silently repaired the HTML, so the parser passed its tests and then crashed on the first live reply. Fixtures must be raw replies.

Still missing: `ecourts/search/<CNR>.json`, a real searchByCNR reply. It needs a human to solve the captcha in a browser (see docs/HAR_NOTES.md).
