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


def short(v):
    return f"{len(v)} entries" if isinstance(v, list) else v


def describe_change(cnr, old, new):
    lines = [f"{k}: {short(old.get(k))} -> {short(new.get(k))}" for k in sorted(set(old) | set(new)) if old.get(k) != new.get(k)]
    return f"Case {cnr} changed\n" + "\n".join(lines)


def telegram_notify(text):
    alerts.send_telegram(text, secrets.load(os.environ["ALERT_SECRET_NAME"]))


def handler(event, context, adapter=None, store=None, notify=None, pace_s=None):
    store = store or DynamoStore()
    notify = notify or telegram_notify
    # shortcut: fixed pause between portal hits keeps load low; move to SQS fan-out past ~50 cases (Lambda timeout).
    pace_s = float(os.environ.get("PACE_S", 3)) if pace_s is None else pace_s
    counts = {"checked": 0, "changed": 0, "failed": 0}

    for n, item in enumerate(store.all()):
        if n and pace_s:
            time.sleep(pace_s)
        cnr, old = item["cnr"], item.get("last_state")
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
