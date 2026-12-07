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
| High Court | benches `POST cases_qry/index_qry.php` (fillHCBench) | captured | Browser reply saved |
| High Court | search `POST index_qry.php?action_code=showRecords` | captured | Party-name search reply saved (captcha solved by a person) |
| High Court | **case details** `POST cases_qry/o_civil_case_history.php` | captured | Full reply saved; **`parse_history` reads every section** |
| High Court | captcha `GET securimage/securimage_show.php` | pending capture | Seen in the network log only |

**Statuses:** `verified` means replayed from Python outside the browser. `captured` means a real reply is saved as a fixture but the request hasn't been replayed yet. `pending_capture` means not seen yet. Sandbox mode runs on `verified` + `captured`; live mode runs only on `verified`.


Anything not usable in the current mode returns **501**. The code never makes up a response. See [docs/HAR_NOTES.md](docs/HAR_NOTES.md) for how an endpoint becomes verified.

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
```

## Deploy
```
aws secretsmanager create-secret --name casewatch/telegram --secret-string '{"bot_token":"...","chat_id":"..."}'
sam build && sam deploy --guided
```
Then `GET /case?cnr=...` and `POST /watch {"cnr": "..."}`, with the `x-api-key` header.

## Limits (known, on purpose)
- Captcha: only `ManualSolver` for now (from the CLI). Live lookups from Lambda stop with "no captcha solver".
- The checker pauses `PACE_S` seconds between cases. Past ~50 cases, split the work through SQS to stay inside the Lambda timeout.
- The API uses an API key and a usage plan. A truly private API needs a VPC endpoint.

## Honesty notes
[docs/AI_REVIEW.md](docs/AI_REVIEW.md) lists what the AI agent wrote that I rejected, and why.
