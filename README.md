# CaseWatch

Looks up Indian district-court and High Court case status (eCourts) by CNR as a JSON API, and alerts you when a watched case changes.
Python on AWS Lambda + API Gateway, with DynamoDB and Secrets Manager.

**Read-only by design.** It only reads public case status. It never logs in, files or submits anything.

## Status
| Portal | Endpoint | Status | Evidence |
|---|---|---|---|
| eCourts | landing `GET /ecourtindia_v6/` | **verified** | Python replay: 200, sets `SERVICES_SESSID` + `JSESSION` |
| eCourts | token `POST ?p=casestatus/getCaptcha` | captured | Browser reply saved; Python replay gets "Invalid Request" |
| eCourts | captcha `GET securimage_show.php` | **verified** | Python replay: 200 `image/png` |
| eCourts | search `POST ?p=cnr_status/searchByCNR/` | pending capture | Request from portal JS; the case HTML in the reply isn't captured yet |
| High Court | landing `GET main.php` | **verified** | Live from Python 2026-12-07 |
| High Court | benches `POST cases_qry/index_qry.php` (fillHCBench) | **verified** | Live; reply starts with a UTF-8 BOM |
| High Court | captcha `GET securimage/securimage_show.php` | **verified** | Live; a person typed it |
| High Court | search `POST index_qry.php?action_code=showRecords` | **verified** | Live: 55 cases returned for a party-name search |
| High Court | **case details** `POST cases_qry/o_civil_case_history.php` | **verified** | Live: full case read, 10 hearings, 5 orders, 3 IAs |
| GST | landing `GET /services/searchtp` | pending capture | From the portal's JS (searchtpCtrl1.0.js) |
| GST | captcha `GET /services/captcha` | pending capture | From the portal's JS (directives2.0.js); 6 digits |
| GST | taxpayer search `POST /services/api/search/tp` (JSON `{gstin, captcha}`) | pending capture | From the portal's JS; error codes mapped, success reply not saved yet |

**GST:** `valid_gstin()` checks the format and the check character with the same mod-36 sum as the portal's own `checkGstn()`, compared against it on 6 GSTINs. An invalid GSTIN is never sent. `python -m casewatch gst-live GSTIN` stops with 501 until a real reply is captured; the reply is returned as the portal's JSON, unmapped, so no field name is guessed.

**Live High Court reads work** (`python -m casewatch hc-live …`). The daily checker skips High Court cases unless `HC_POLLING=on`, because the details request needs no captcha and polling it would get around the captcha on searches. That's a policy decision, not a technical one (see docs/HAR_NOTES.md).

**Statuses:** `verified` means replayed from Python outside the browser. `captured` means a real reply is saved as a fixture but the request hasn't been replayed yet. `pending_capture` means not seen yet. Sandbox mode runs on `verified` + `captured`; live mode runs only on `verified`.


Anything not usable in the current mode returns **501**. The code never makes up a response. See [docs/HAR_NOTES.md](docs/HAR_NOTES.md) for how an endpoint becomes verified.

## API
| Route | What it does | Calls a portal? |
|---|---|---|
| `GET /case?cnr=…` | Case details as JSON (district or High Court, picked by CNR) | yes (or fixture in sandbox) |
| `POST /watch {"cnr", "ref"?}` | Add to the daily watchlist. `ref` = High Court case ref from a search | no |
| `GET /watch` | Watched cases with last-seen case number and stage | no |
| `DELETE /watch?cnr=…` | Stop watching (idempotent) | no |
| `GET /calendar` | `.ics` of every court date in the saved state, ready for Google/Outlook/phone calendars | no |
| `GET /status` | Each portal endpoint's status: verified / captured / pending | no |

The **daily alert** names what changed: `New order: 3, WPMS/1/2024, Hon'ble …, 05-01-2027`, `IA update: IA/2/2024 … Disposed`, `case_stage: X -> Y`. It's capped at 20 lines to stay under Telegram's message limit. Calendars leave out party names on purpose, because calendars get shared and synced.

## Architecture
```
API Gateway (API key, throttled) ──► api Lambda ──► ECourts adapter ──► eCourts (live)
                                         │                  └────────► fixtures/ (sandbox)
                                         └── DynamoDB watchlist
EventBridge (daily 08:00 IST) ──► checker Lambda ──► diff vs last_state ──► Telegram
```
- **Adapter pattern:** `adapters/base.py` reads endpoints from `config/portals.json`. Adding a portal means adding captured endpoints and a parser, not new request code.
- **Sandbox / live:** set with `CASEWATCH_MODE`. Sandbox serves saved real responses from `fixtures/`.
- **Stateless:** the watchlist and last-seen state live in DynamoDB, never in Lambda memory.
- **Secrets:** the Telegram token is read from Secrets Manager, and a log filter replaces any loaded secret with `***`.
- **Alerts:** if an alert fails, the new state isn't saved, so the next run retries the alert.

## Run
```
pip install -r requirements.txt pytest
pytest -q                                   # offline: no network, no AWS
python -m casewatch har capture.har         # list the request sequence in a capture
python -m casewatch lookup UKHC010000012024 # High Court: full case details from the real (redacted) fixture
python -m casewatch lookup MHAU010012342020 # district: 501 until the search reply is captured
python -m casewatch calendar UKHC010000012024 -o hearings.ics   # court dates -> calendar file
python -m casewatch status                  # endpoint statuses, no network
python -m casewatch hc-live --state 15 --party "Name" --year 2024 --save-raw captures/   # LIVE High Court read
```

`hc-live` is the one live path. It opens a session, saves the captcha image for **you** to type, then runs the party search, lets you pick a case, and reads its full details, all in one session exactly as the browser does. Endpoints still marked `captured` are tried only here, by explicit opt-in. Lambda and `/case` never use them. Once a run works, set those endpoints to `verified` in `casewatch/config/portals.json`.
```
```

## The app
```
python -m casewatch web
```
Opens CaseWatch in your browser (it runs on this computer only, at `127.0.0.1:8765`). Pick the court, then the High Court and bench, then search by party name and year. You type the captcha, pick a case, and read its summary, parties, hearings, orders and applications. **Add to My cases** keeps it on the **My cases** page, where you can open any saved case without a captcha; `check` (below) keeps those copies current and alerts you.

District courts and the case-number search show as "not available yet": their portal requests haven't been confirmed. The app only answers requests from its own page (a custom header plus a Host check), so other websites can't use it.

Search by **party name** (name, year, status) or by **case number** (case type, number, year). Both are
verified: the case-type list was replayed live (fixture saved), and the case-number search, copied from the
portal's own `funShowRecords()`, was run live on 2026-12-09 with a person typing the captcha.

A case opened from a search has **Official page** and **Download PDF** buttons. They show the eCourts case page
exactly as the portal sent it to CaseWatch (no new search, no captcha), kept 30 minutes behind a secret link.
The portal's scripts are removed and the page runs sandboxed. Download PDF opens the print dialog: choose
Save as PDF. Saved copies under My cases don't have the page; open the case from a search to get it.

## Hosting the app

`python -m casewatch web --public` runs the same app for many visitors. Each browser tab gets its own
portal session (its own cookies and captcha; idle ones are dropped after 30 minutes, at most 300 at once).
My cases is kept in each visitor's browser, so the server stores no watchlist and no names, and it logs
no requests. Alerts and `check` stay local-only.

`render.yaml` deploys it on Render's free plan: New > Blueprint > pick this repo. The free plan sleeps
when idle, so the first visit after a while takes about a minute. Not yet verified: whether the eCourts
portals answer requests from a hosting provider's servers.

## Android app

`android/` is a small Android app (Java, one screen) that opens your hosted CaseWatch in a WebView. Same rules:
you type every captcha, and My cases stays on the phone. Only the CaseWatch site opens inside the app; other
links go to the phone's browser. Official page opens on top of the app (back closes it), and Download PDF
hands the page to Android's print service, which has Save as PDF.

Build it on GitHub (nothing to install): Actions > android > Run workflow > paste your Render address. The APK
is under the run's Artifacts (casewatch-apk). It is a debug build: install it by allowing "unknown apps" on
the phone; for the Play Store you would sign a release build. In Android Studio: File > Open > `android/`, then Run. The site address is `casewatchUrl` in
`android/gradle.properties`.

## Automatic updates on your own computer
No AWS needed. The watchlist is a JSON file (`~/.casewatch/watchlist.json`, or set `CASEWATCH_WATCHLIST`). It holds case details with names, so it lives outside the repo.

```
python -m casewatch hc-live --state 15 --party "Name" --year 2024   # pick a case, answer y to watch it
python -m casewatch watch add UKHC010000012024 --ref '{"state_code":"15","court_code":"1","court_complex_code":"1","case_no":"202200000012024"}'
python -m casewatch watch list
python -m casewatch check --hc-polling              # check once: alerts on new orders, hearings, IAs, stage
python -m casewatch check --hc-polling --every 360  # keep running, every 6 hours (minimum 60)
```

Each check sends a message when a case changes, and a reminder the day before a hearing (`--remind-days N`), once per hearing date. The first check of a case only records it.

Messages go to Telegram when both variables are set, and print in the terminal either way. Create a bot with @BotFather and get your chat id from @userinfobot:
```
setx CASEWATCH_TELEGRAM_TOKEN "123:abc"
setx CASEWATCH_TELEGRAM_CHAT "your chat id"
```

To run it every morning without a terminal open (Windows Task Scheduler):
```
schtasks /create /tn CaseWatch /sc daily /st 08:00 /tr "cmd /c cd /d C:\path\to\casewatch && python -m casewatch check --hc-polling >> casewatch.log 2>&1"
```

`--hc-polling` is your decision: the High Court details request needs no captcha, so checking it automatically goes around the captcha the portal puts on its search. It reads one public page per case per run. Without the flag, High Court cases are skipped.

## Deploy
```
aws secretsmanager create-secret --name casewatch/telegram --secret-string '{"bot_token":"...","chat_id":"..."}'
sam build && sam deploy --guided
```
Then call the routes above with the `x-api-key` header.

## Limits (known, on purpose)
- Captcha: only `ManualSolver` for now (from the CLI). Live lookups from Lambda stop with "no captcha solver".
- Lambda reminders: set `REMIND_DAYS` (default 1) on the checker function.
- The checker pauses `PACE_S` seconds between cases. Past ~50 cases, split the work through SQS to stay inside the Lambda timeout.
- The API uses an API key and a usage plan. A truly private API needs a VPC endpoint.

## Honesty notes
[docs/AI_REVIEW.md](docs/AI_REVIEW.md) lists what the AI agent wrote that I rejected, and why.
