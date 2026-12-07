"""Watchlist list/remove, /status, calendar export, and named change alerts. All offline."""
import copy
import json
from datetime import datetime, timezone

import pytest

from casewatch.adapters import ECourtsHC
from casewatch.handlers import api, checker
from casewatch.ics import court_dates, fold, to_ics, ymd

HC_CNR = "UKHC010000012024"


@pytest.fixture(scope="module")
def hc_case():
    return ECourtsHC(mode="sandbox").lookup_case(HC_CNR)


class Store:
    def __init__(self, items):
        self.items = {i["cnr"]: i for i in items}

    def all(self):
        return list(self.items.values())

    def remove(self, cnr):
        self.items.pop(cnr, None)


def call(method, path, store=None, **query):
    r = api.handler({"httpMethod": method, "resource": path, "queryStringParameters": query or None}, None, store=store)
    return r["statusCode"], r


# --- API ---

def test_status_lists_every_portal_without_network():
    code, r = call("GET", "/status")
    body = json.loads(r["body"])
    assert code == 200 and body["portals"]["ecourts"]["landing"] == "verified"
    assert body["portals"]["ecourts_hc"]["history"] == "verified"
    assert body["portals"]["ecourts"]["search"] == "pending_capture"


def test_watch_list_and_remove(hc_case):
    store = Store([{"cnr": HC_CNR, "added_at": "t0", "last_state": hc_case}, {"cnr": "MHAU010000012024"}])
    code, r = call("GET", "/watch", store)
    rows = json.loads(r["body"])["watching"]
    assert code == 200 and rows[0]["case"] == "WPMS /1/2024" and rows[0]["stage"] == "ORDERS ON APPLICATIONS -22"
    assert rows[1]["case"] is None  # never checked yet

    assert call("DELETE", "/watch", store, cnr=HC_CNR.lower())[0] == 200 and HC_CNR not in store.items
    assert call("DELETE", "/watch", store, cnr=HC_CNR)[0] == 200  # idempotent
    assert call("DELETE", "/watch", store, cnr="bad")[0] == 400


def test_calendar_route_uses_saved_state_only(hc_case):
    store = Store([{"cnr": HC_CNR, "last_state": hc_case}, {"cnr": "MHAU010000012024"}])
    code, r = call("GET", "/calendar", store)
    assert code == 200 and r["headers"]["Content-Type"].startswith("text/calendar")
    assert r["body"].count("BEGIN:VEVENT") == 12 and "MHAU" not in r["body"]


# --- calendar ---

def test_court_dates_from_real_fixture(hc_case):
    dates = court_dates(hc_case)
    assert len(dates) == 12 and min(dates) == "20240409" and max(dates) == "20260601"
    assert dates["20240409"] == "FRESH CASES FOR ADMISSION -3 (hearing)"
    assert dates["20260427"] == "ORDERS ON APPLICATIONS -22 (business on date)"


def test_next_hearing_date_wins():
    dates = court_dates({"next_hearing_date": "05-01-2027", "case_stage": "ADMISSION",
                         "hearings": [{"hearing_date": "05-01-2027", "purpose": "x"}]})
    assert dates == {"20270105": "Next hearing: ADMISSION"}


def test_bad_dates_ignored():
    assert ymd("31-02-2026") is None and ymd("2026-01-05") is None and ymd(None) is None


def test_ics_is_valid_shape_and_has_no_party_names(hc_case):
    out = to_ics({HC_CNR: hc_case}, now=datetime(2026, 12, 7, tzinfo=timezone.utc))
    assert out.startswith("BEGIN:VCALENDAR\r\n") and out.endswith("END:VCALENDAR\r\n")
    assert "DTSTART;VALUE=DATE:20240409" in out and "DTSTAMP:20261207T000000Z" in out
    assert "PETITIONER" not in out and "RESPONDENT" not in out
    assert all(len(line.encode()) <= 75 for line in out.split("\r\n"))


def test_ics_escaping_and_folding():
    out = to_ics({"X": {"registration_number": "A,B;C\\D", "next_hearing_date": "01-01-2027"}})
    assert "SUMMARY:Court date: A\\,B\\;C\\\\D" in out
    long = fold("DESCRIPTION:" + "न्याय" * 40)  # multi-byte text must fold on character boundaries
    parts = long.split("\r\n ")
    assert len(parts) > 1 and all(len(p.encode()) <= 75 for p in parts)
    assert "".join(parts) == "DESCRIPTION:" + "न्याय" * 40


# --- named alerts ---

def test_alert_names_new_order_and_ia_change(hc_case):
    new = copy.deepcopy(hc_case)
    new["orders"].append({"number": "3", "case": "WPMS/1/2024", "judge": "Hon'ble Judge", "date": "05-01-2027", "pdf": "x"})
    new["ia"][1]["status"] = "Disposed"
    new["case_stage"] = "ADMISSION"
    text = checker.describe_change(HC_CNR, hc_case, new)
    assert "case_stage: ORDERS ON APPLICATIONS -22 -> ADMISSION" in text
    assert "New order: 3, WPMS/1/2024, Hon'ble Judge, 05-01-2027" in text and "pdf" not in text
    assert "IA update: IA/2/2024" in text and "Disposed" in text


def test_alert_reports_removals_and_caps_length():
    assert "orders: 1 entries removed" in checker.describe_change("X", {"orders": [{"n": 1}]}, {"orders": []})
    old, new = {}, {f"k{i}": i for i in range(30)}
    text = checker.describe_change("X", old, new)
    assert text.count("\n") == checker.MAX_LINES + 1 and text.endswith("...and 10 more")


# --- HC polling switch ---

class AnyAdapter:
    def lookup_case(self, cnr, ref=None):
        return {"stage": "x"}


def test_checker_skips_hc_cases_unless_polling_is_on(monkeypatch):
    items = [{"cnr": HC_CNR, "ref": {}}, {"cnr": "MHAU010000012024"}]
    monkeypatch.delenv("HC_POLLING", raising=False)
    counts = checker.handler({}, None, adapter=AnyAdapter(), store=MemStore(items), notify=print, pace_s=0)
    assert counts["skipped"] == 1 and counts["checked"] == 1
    monkeypatch.setenv("HC_POLLING", "on")
    counts = checker.handler({}, None, adapter=AnyAdapter(), store=MemStore(items), notify=print, pace_s=0)
    assert counts["skipped"] == 0 and counts["checked"] == 2


class MemStore:
    def __init__(self, items):
        self.items = [dict(i) for i in items]

    def all(self):
        return self.items

    def save_state(self, cnr, state):
        pass

