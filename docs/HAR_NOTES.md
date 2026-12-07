# eCourts CNR search: capture notes

Fill this in from your own capture. Every claim here should point to a HAR entry number.

## How to capture
1. Chrome → DevTools → Network → tick **Preserve log**, clear the log.
2. Open the eCourts CNR search page, type a CNR, solve the captcha, search.
3. Right-click in the request list → **Save all as HAR** → `capture.har` (it's gitignored, so it never gets committed).
4. `python -m casewatch har capture.har` prints the request sequence.

## Sequence (found 2026-12-07 from the portal's own JS + network log)
| # | Method | URL | Sends | Reply | Status |
|---|--------|-----|-------|-------|--------|
| 1 | GET | `/ecourtindia_v6/` | - | HTML; sets `SERVICES_SESSID`, `JSESSION` (HttpOnly). Hidden `#app_token` is **empty** | verified (Python) |
| 2 | POST | `/ecourtindia_v6/?p=casestatus/getCaptcha` | `ajax_req=true&app_token=` + headers `delimeter: hd7934tf`, `Fgyr834: hd7934tf` | JSON `{div_captcha, app_token}`: the **first token** | browser only; Python gets `errormsg: Invalid Request` |
| 3 | GET | `/ecourtindia_v6/vendor/securimage/securimage_show.php?<id>` | session cookie | PNG | verified (Python) |
| 4 | POST | `/ecourtindia_v6/?p=cnr_status/searchByCNR/` | `cino`, `fcaptcha_code`, `ajax_req=true`, `app_token` + same headers | JSON `{status, casetype_list (HTML), div_captcha, errormsg, app_token}` | request from JS; reply HTML not captured |

Where it came from: `js/searchByCNR.js` (`funViewCinoHistory`), `js/components.js` (`ajaxCall`: adds `ajax_req`/`app_token` and the two headers, and rotates the token from every reply), `js/common_header.js` (`refreshCaptcha` → getCaptcha).

### Open problem: step 2 from Python
The browser gets a token, but Python with the same form fields and custom headers gets `Invalid Request`. Next step: export a HAR of step 2 from the browser and compare **every** request header and cookie with what Python sends. Do this by reading, not by trial and error against the live portal.

## Questions to answer
- Which cookie is the session? Which request sets it?
- Is there a CSRF or app token? Where does it first appear (HTML, JSON, header)? Does it rotate on every response?
- Is the captcha image tied to the session cookie? (Fetch it twice: does the second one invalidate the first?)
- What does the search response look like: HTML, JSON, or JSON wrapping HTML?
- What does the portal return for a wrong captcha, and for a valid captcha with an unknown CNR? Save both as fixtures.
- Which headers make a difference when you replay it (Referer, Origin, X-Requested-With, User-Agent)? Remove them one at a time and note which removal gives a 403.

## Replay log
Record each attempt: what you sent, what came back, and what you changed.

## Promoting an endpoint to `verified`
1. `python -m casewatch har capture.har --endpoint N` → paste into `casewatch/config/portals.json`.
2. Replace per-request values with `{cnr}`, `{captcha}`, `{token}`.
3. Replay it from Python until it works. Only then set `"status": "verified"`.
4. `python -m casewatch har capture.har --save-fixture N casewatch/fixtures/ecourts/search/<CNR>.html`, then **redact party names**.
5. Write `parse_case` / `parse_token` against that fixture, and add a test.

---

# High Court services (hcservices.ecourts.gov.in): found 2026-12-07

A person did one party-name search in the browser (and solved the captcha). The requests and replies below come from the network log and `main.php`'s inline JS. Base URL: `https://hcservices.ecourts.gov.in/hcservices/`, JS `caseQryURL = "cases_qry/"`.

| # | Method | URL | Sends | Reply |
|---|--------|-----|-------|-------|
| 1 | GET | `main.php` | - | HTML + captcha image |
| 2 | POST | `cases_qry/index_qry.php` | `action_code=fillHCBench&state_code=15&appFlag=web` | `0~Select Bench#1~High Court of Uttarakhand#` (`code~name#` list) |
| 3 | POST | `cases_qry/index_qry.php?action_code=showRecords` | per a JS comment: `court_code, state_code, court_complex_code, caseStatusSearchType=CSpartyName, captcha, f=Pending, petres_name, rgyear` | JSON `{"con": ["<JSON string: array of cases>"], ...}`. Each case has `cino`, `case_no` (opaque), `type_name`, `case_no2`, `case_year`, `pet_name`, `res_name`, `extra_party`, `date_of_decision`, `orderurlpath` |
| 4 | POST | `cases_qry/o_civil_case_history.php` | `court_code, state_code, court_complex_code, case_no, cino, appFlag=` (from `viewHistory()`) | HTML: case details, status, parties, acts, IA, hearings, orders, objections |

Differences from the district portal: no `app_token`, and no custom headers in these calls. The captcha is checked only on step 3.

### A judgment call (raise this with Claw, and check the portal's terms)
Step 4 sends **no captcha**. Everything it needs (`case_no`, `court_code`, ...) comes from a step-3 search that a person solved. Technically, a daily checker could call step 4 forever after one human search. That would go around the captcha gate the portal puts on searches, even though every value it uses came from a real search. CaseWatch keeps step 4 at `captured` (sandbox only) until that decision is made. It's deliberately not replayed from Python.

### Open items
- Step 3's exact request body: the field list comes from a code comment, not from the request itself (the network log here shows URLs and replies, not request bodies). Export a HAR to confirm it.
- The "CNR Number" search on this portal isn't captured yet.

### Live run from Python, 2026-12-07 (`hc-live`, captcha typed by a person)
All five steps worked from Python. What the live replies showed that the browser didn't:
- `fillHCBench` starts with a **UTF-8 BOM**. Decode it with `utf-8-sig`.
- The search reply's top-level keys are `con, totRecords, cntEst2, courtNameArr, court_code, totEstCnt, normalVArr, hide_partyname_estArr, Error`. `court_code` is a list with one entry per `con` chunk (the page reads `court_code[m]`), and the details request needs it.
- The details HTML **never closes the hearings table**, so an HTML parser nests the Orders table inside it. The browser's DOM hides this, so only a raw reply shows it.

