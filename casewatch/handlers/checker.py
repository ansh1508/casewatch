"""Daily EventBridge job: re-check every watched case, alert on change, then save the new state."""
import logging
import os
import time
from datetime import date, datetime, timedelta, timezone

from casewatch import alerts, secretstore as secrets
from casewatch.adapters.base import NotCaptured, PortalError
from casewatch.adapters import for_cnr
from casewatch.ics import ymd
from casewatch.store import DynamoStore

secrets.setup_logging()
log = logging.getLogger("casewatch.checker")


LIST_LABELS = {"orders": "New order", "hearings": "New hearing entry", "ia": "IA update"}
MAX_LINES = 20  # Telegram caps a message at 4096 chars
IST = timezone(timedelta(hours=5, minutes=30))


def item_text(x):
    return ", ".join(str(v) for k, v in x.items() if v and k != "pdf") if isinstance(x, dict) else str(x)


def describe_change(cnr, old, new):
    lines = []
    for k in sorted(set(old) | set(new)):
        a, b = old.get(k), new.get(k)
        if a == b:
            continue
        if isinstance(a, list) or isinstance(b, list):
            added = [x for x in (b or []) if x not in (a or [])]
            lines += [f"{LIST_LABELS.get(k, 'New ' + k)}: {item_text(x)}" for x in added]
            gone = sum(x not in (b or []) for x in (a or []))
            if gone and not added:
                lines.append(f"{k}: {gone} entries removed")
        else:
            lines.append(f"{k}: {a} -> {b}")
    if len(lines) > MAX_LINES:
        lines = lines[:MAX_LINES] + [f"...and {len(lines) - MAX_LINES} more"]
    return f"Case {cnr} changed\n" + "\n".join(lines)


def reminder(cnr, state, today, days):
    """Text for a hearing 0..days away, else None."""
    d = ymd(state.get("next_hearing_date"))
    if not d:
        return None
    left = (date(int(d[:4]), int(d[4:6]), int(d[6:])) - today).days
    if not 0 <= left <= days:
        return None
    when = "today" if left == 0 else "tomorrow" if left == 1 else f"in {left} days"
    stage = f"\nStage: {state['case_stage']}" if state.get("case_stage") else ""
    return f"Case {cnr}: hearing {when} ({state['next_hearing_date']}){stage}"


def telegram_notify(text):
    alerts.send_telegram(text, secrets.load(os.environ["ALERT_SECRET_NAME"]))


def handler(event, context, adapter=None, store=None, notify=None, pace_s=None, today=None, remind_days=None):
    store = store or DynamoStore()
    notify = notify or telegram_notify
    # shortcut: fixed pause between portal hits keeps load low; move to SQS fan-out past ~50 cases (Lambda timeout).
    pace_s = float(os.environ.get("PACE_S", 3)) if pace_s is None else pace_s
    today = today or datetime.now(IST).date()
    remind_days = int(os.environ.get("REMIND_DAYS", 1)) if remind_days is None else remind_days
    counts = {"checked": 0, "changed": 0, "reminded": 0, "failed": 0, "skipped": 0}

    for n, item in enumerate(store.all()):
        if n and pace_s:
            time.sleep(pace_s)
        cnr, old = item["cnr"], item.get("last_state")
        if cnr[2:4] == "HC" and os.environ.get("HC_POLLING") != "on":
            # The HC details request needs no captcha; polling it daily skips the captcha the portal puts on
            # searches. Off until that is a deliberate decision (docs/HAR_NOTES.md).
            log.info("%s: skipped, HC_POLLING is off", cnr)
            counts["skipped"] += 1
            continue
        try:
            new = (adapter or for_cnr(cnr)).lookup_case(cnr, ref=item.get("ref"))
        except (NotCaptured, PortalError) as e:
            log.warning("%s: %s", cnr, e)
            counts["failed"] += 1
            continue
        counts["checked"] += 1
        if new != old:
            if old is not None:  # first check only records a baseline
                try:
                    notify(describe_change(cnr, old, new))
                except Exception as e:
                    # Don't save: next run sees the same change and retries the alert.
                    log.error("alert failed for %s: %s", cnr, e)
                    counts["failed"] += 1
                    continue
                counts["changed"] += 1
            store.save_state(cnr, new)
        text = reminder(cnr, new, today, remind_days)
        if text and item.get("reminded") != new["next_hearing_date"]:  # once per hearing date
            try:
                notify(text)
                store.set_reminded(cnr, new["next_hearing_date"])
                counts["reminded"] += 1
            except Exception as e:
                log.error("reminder failed for %s: %s", cnr, e)
                counts["failed"] += 1

    log.info("done %s", counts)
    return counts
