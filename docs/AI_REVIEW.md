# What I did not trust from the AI agent

This scaffold was written with Claude Code. Below is what I checked or rejected, and why. Add your own entries as you go: this is the file the interview's Claude Code round asks about.

| Where | What the agent did or could have done | Why it's wrong or risky | What I did |
|---|---|---|---|
| `config/portals.json` | Could have filled in eCourts captcha and search URLs and form fields from memory. | Not confirmed from a capture. The code would *look* finished and fail on a customer's request. | Left them `pending_capture`. `lookup_case` returns 501 until I capture them. |
| `adapters/ecourts.py` `parse_case` | Could have written a BeautifulSoup parser for a table layout it guessed. | A guessed response shape is exactly the fabrication the job posting warns about. | Raises `NotCaptured` until a real, redacted fixture exists. |
| `alerts.py` | The obvious `r.raise_for_status()`. | The error message includes the URL, and the URL contains the Telegram bot token, so it would end up in CloudWatch. | Errors carry only the status code or exception type. Test: `test_telegram_error_hides_token`. |
| `adapters/base.py` | `raise PortalError(...) from e` | The chained exception's text can include the full URL with query parameters. | `from None`, and only the exception type is kept. |
| `handlers/api.py` CNR regex | 4 letters + 12 digits. | Based on public descriptions, not checked against real CNRs. | Marked `shortcut:`. Confirm it against real CNRs. |
| Captcha | Could have added automatic solving (ddddocr). | Whether to automate a government portal's captcha is a decision for me (and the portal's terms), not the agent. | Only `ManualSolver` (you type the captcha). Live Lambda lookups stop with "no captcha solver" until I decide. |
| `portals.json` token step | The agent's first guess was that `app_token` sits in the landing page HTML (it reads `#app_token`). | The Python replay showed that field is **empty** on load. The token actually arrives in the getCaptcha JSON. | Rewired the flow to landing → token → captcha → search. Added a test against the real browser reply. |
| getCaptcha replay | After "Invalid Request", the agent started adding browser headers one at a time against the live portal. | That's trial and error against a government site's request checks. The agent's own safety check stopped it. | Marked the step `pending_capture`. The next step is comparing against a browser HAR offline. |
| Captcha | Asked to "do it yourself", the agent refused to solve the captcha. | Solving captchas for a user is a hard line for the agent. It's also a decision for the person running the scraper. | A human solves it (`ManualSolver`, or in the browser). |
| High Court details | The agent could have polled `o_civil_case_history.php` straight away, because it needs no captcha. | That gets around the captcha the portal puts in front of searches. Whether that's acceptable is a policy decision, not a coding one. | Kept at `captured` (sandbox only). Written up in HAR_NOTES as a question for Claw. |
| `endpoint()` statuses | "verified" covered both "seen in the browser" and "works from Python". | Those are different claims. Merging them would let live mode run requests nobody has replayed. | Added `captured`: sandbox may use it, live may not. Test: `test_captured_endpoint_sandbox_only`. |
| HC fixture | Saving the raw reply was the easy option. | It held real party and advocate names, case numbers and order-PDF tokens. | Redacted in the browser before it left the page. Every redaction is listed in `fixtures/README.md`. |
| `POST /watch` `ref` | The quick version stores whatever `ref` the client sends. | That's untrusted input that later gets formatted into portal requests. | `valid_ref`: exactly 4 keys, digit strings only. Tested. |

