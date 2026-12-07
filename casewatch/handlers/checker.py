"""Daily EventBridge job: re-check every watched case, alert on change, then save the new state."""
import logging
import os
import time

from casewatch import alerts, secretstore as secrets
from casewatch.adapters.base import NotCaptured, PortalError
from casewatch.adapters import for_cnr
from casewatch.store import DynamoStore

secrets.setup_logging()
log = logging.getLogger("casewatch.checker")


LIST_LABELS = {"orders": "New order", "hearings": "New hearing entry", "ia": "IA update"}
MAX_LINES = 20  # Telegram caps a message at 4096 chars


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


def telegram_notify(text):
    alerts.send_telegram(text, secrets.load(os.environ["ALERT_SECRET_NAME"]))


def handler(event, context, adapter=None, store=None, notify=None, pace_s=None):
    store = store or DynamoStore()
    notify = notify or telegram_notify
    # shortcut: fixed pause between portal hits keeps load low; move to SQS fan-out past ~50 cases (Lambda timeout).
    pace_s = float(os.environ.get("PACE_S", 3)) if pace_s is None else pace_s
    counts = {"checked": 0, "changed": 0, "failed": 0, "skipped": 0}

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
        if new == old:
            continue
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

    log.info("done %s", counts)
    return counts
