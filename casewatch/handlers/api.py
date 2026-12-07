"""API Gateway (REST, proxy integration) handler.

GET /case?cnr=...       live (or sandbox) lookup
POST /watch {"cnr", "ref"?}   add to watchlist      GET /watch   list      DELETE /watch?cnr=...   remove
GET /calendar           .ics of court dates from saved state (no portal calls)
GET /status             which endpoints are verified / captured / pending, per portal
"""
import json
import logging
import os
import re

from casewatch.adapters.base import NotCaptured, PortalError, portal_status
from casewatch.ics import to_ics
from casewatch.adapters import for_cnr
from casewatch.secretstore import setup_logging
from casewatch.store import DynamoStore

setup_logging()
log = logging.getLogger("casewatch.api")

# shortcut: format from public descriptions of CNR (4 letters + 12 digits); confirm against real CNRs.
CNR = re.compile(r"^[A-Z]{4}\d{12}$")
# High Court case ref, as returned by a captcha-gated search (see adapters/ecourts_hc.py)
REF_KEYS = {"state_code", "court_code", "court_complex_code", "case_no"}


def valid_ref(ref):
    return isinstance(ref, dict) and set(ref) == REF_KEYS and all(isinstance(v, str) and v.isdigit() and len(v) <= 20 for v in ref.values())


def respond(code, body):
    return {"statusCode": code, "headers": {"Content-Type": "application/json"}, "body": json.dumps(body)}


def query_cnr(event):
    return ((event.get("queryStringParameters") or {}).get("cnr") or "").strip().upper()


def handler(event, context, adapter=None, store=None):
    route = (event.get("httpMethod"), event.get("resource") or event.get("path"))
    try:
        if route == ("GET", "/status"):
            return respond(200, {"mode": os.environ.get("CASEWATCH_MODE", "sandbox"), "portals": portal_status()})

        if route == ("GET", "/watch"):
            return respond(200, {"watching": [{
                "cnr": i["cnr"], "added_at": i.get("added_at"), "checked_at": i.get("checked_at"),
                "case": (i.get("last_state") or {}).get("registration_number"),
                "stage": (i.get("last_state") or {}).get("case_stage"),
            } for i in (store or DynamoStore()).all()]})

        if route == ("DELETE", "/watch"):
            cnr = query_cnr(event)
            if not CNR.match(cnr):
                return respond(400, {"error": "cnr must be 4 letters + 12 digits"})
            (store or DynamoStore()).remove(cnr)
            return respond(200, {"removed": cnr})

        if route == ("GET", "/calendar"):
            cases = {i["cnr"]: i["last_state"] for i in (store or DynamoStore()).all() if i.get("last_state")}
            return {"statusCode": 200, "body": to_ics(cases), "headers": {
                "Content-Type": "text/calendar; charset=utf-8",
                "Content-Disposition": "attachment; filename=casewatch.ics"}}

        if route == ("GET", "/case"):
            cnr = query_cnr(event)
            if not CNR.match(cnr):
                return respond(400, {"error": "cnr must be 4 letters + 12 digits"})
            return respond(200, (adapter or for_cnr(cnr)).lookup_case(cnr))

        if route == ("POST", "/watch"):
            try:
                body = json.loads(event.get("body") or "{}")
            except json.JSONDecodeError:
                return respond(400, {"error": "body must be JSON"})
            cnr = str(body.get("cnr", "")).strip().upper() if isinstance(body, dict) else ""
            if not CNR.match(cnr):
                return respond(400, {"error": "cnr must be 4 letters + 12 digits"})
            ref = body.get("ref")
            if ref is not None and not valid_ref(ref):
                return respond(400, {"error": f"ref must have digit-string {sorted(REF_KEYS)}"})
            (store or DynamoStore()).add(cnr, ref)
            return respond(201, {"watching": cnr})

        return respond(404, {"error": "not found"})
    except NotCaptured as e:
        return respond(501, {"error": str(e), "status": "pending_capture"})
    except PortalError as e:
        log.warning("portal error: %s", e)
        return respond(502, {"error": str(e)})
