"""Offline tests. The 'demo' portal below is synthetic test scaffolding, not eCourts data."""
import base64
import json
import logging

import pytest
import requests

from casewatch import alerts, har, secretstore
from casewatch.adapters.base import NotCaptured, PortalAdapter, PortalError
from casewatch.adapters.ecourts import ECourts
from casewatch.handlers import api, checker

CNR = "ABCD010000012024"


class Demo(PortalAdapter):
    portal = "demo"

    def lookup_case(self, cnr):
        return json.loads(self.call("search", fixture_key=cnr, cnr=cnr))


@pytest.fixture
def demo_cfg(tmp_path):
    cfg = {"demo": {"endpoints": {
        "search": {"status": "verified", "method": "POST", "url": "https://demo.test/s/{cnr}",
                   "headers": {"X-Req": "{cnr}"}, "form": {"cino": "{cnr}"}},
        "orders": {"status": "pending_capture"},
    }}}
    (tmp_path / "portals.json").write_text(json.dumps(cfg))
    fx = tmp_path / "fx" / "demo" / "search"
    fx.mkdir(parents=True)
    (fx / f"{CNR}.json").write_text('{"status": "Pending"}')
    return {"config_path": tmp_path / "portals.json", "fixtures_dir": tmp_path / "fx"}


class FakeResp:
    def __init__(self, code, content=b""):
        self.status_code, self.content = code, content


class FakeSession:
    def __init__(self, resp=None, exc=None):
        self.headers, self.resp, self.exc, self.calls = {}, resp, exc, []

    def request(self, method, url, **kw):
        self.calls.append((method, url, kw))
        if self.exc:
            raise self.exc
        return self.resp


# --- adapter ---

def test_sandbox_reads_fixture(demo_cfg):
    assert Demo(mode="sandbox", **demo_cfg).lookup_case(CNR) == {"status": "Pending"}


def test_sandbox_missing_fixture_is_not_captured(demo_cfg):
    with pytest.raises(NotCaptured):
        Demo(mode="sandbox", **demo_cfg).lookup_case("ZZZZ000000000000")


def test_captured_endpoint_sandbox_only(demo_cfg, tmp_path):
    cfg = json.loads(demo_cfg["config_path"].read_text())
    cfg["demo"]["endpoints"]["search"]["status"] = "captured"
    demo_cfg["config_path"].write_text(json.dumps(cfg))
    assert Demo(mode="sandbox", **demo_cfg).lookup_case(CNR) == {"status": "Pending"}
    with pytest.raises(NotCaptured, match="live"):
        Demo(mode="live", session=FakeSession(), **demo_cfg).lookup_case(CNR)


def test_pending_endpoint_refuses_in_both_modes(demo_cfg):
    for mode in ("sandbox", "live"):
        with pytest.raises(NotCaptured):
            Demo(mode=mode, session=FakeSession(), **demo_cfg).call("orders")


def test_live_fills_placeholders(demo_cfg):
    s = FakeSession(FakeResp(200, b'{"status": "Disposed"}'))
    assert Demo(mode="live", session=s, **demo_cfg).lookup_case(CNR) == {"status": "Disposed"}
    method, url, kw = s.calls[0]
    assert (method, url) == ("POST", f"https://demo.test/s/{CNR}")
    assert kw["data"] == {"cino": CNR} and kw["headers"] == {"X-Req": CNR}


def test_live_errors_are_portal_errors_without_url(demo_cfg):
    with pytest.raises(PortalError, match="HTTP 403"):
        Demo(mode="live", session=FakeSession(FakeResp(403)), **demo_cfg).lookup_case(CNR)
    exc = requests.ConnectionError("https://demo.test/s/secret-in-url")
    with pytest.raises(PortalError) as e:
        Demo(mode="live", session=FakeSession(exc=exc), **demo_cfg).lookup_case(CNR)
    assert "secret-in-url" not in str(e.value) and e.value.__suppress_context__


def test_bad_mode_rejected(demo_cfg):
    with pytest.raises(ValueError):
        Demo(mode="prod", **demo_cfg)


def test_ecourts_refuses_until_captured():
    for mode in ("sandbox", "live"):
        with pytest.raises(NotCaptured):
            ECourts(mode=mode).lookup_case(CNR)


# --- api handler ---

class StubAdapter:
    def __init__(self, result=None, exc=None):
        self.result, self.exc = result, exc

    def lookup_case(self, cnr, ref=None):
        if self.exc:
            raise self.exc
        return self.result


def get_case(cnr, adapter):
    r = api.handler({"httpMethod": "GET", "resource": "/case", "queryStringParameters": {"cnr": cnr}}, None, adapter=adapter)
    return r["statusCode"], json.loads(r["body"])


def test_api_case_routes():
    assert get_case(CNR.lower(), StubAdapter({"status": "x"})) == (200, {"status": "x"})
    assert get_case("bad", StubAdapter())[0] == 400
    code, body = get_case(CNR, StubAdapter(exc=NotCaptured("p")))
    assert code == 501 and body["status"] == "pending_capture"
    assert get_case(CNR, StubAdapter(exc=PortalError("blocked")))[0] == 502


def test_api_watch_and_404():
    class S:
        added = []

        def add(self, cnr, ref=None):
            self.added.append((cnr, ref))

    s = S()
    post = lambda body: api.handler({"httpMethod": "POST", "resource": "/watch", "body": body}, None, store=s)["statusCode"]
    assert post(json.dumps({"cnr": CNR})) == 201 and s.added == [(CNR, None)]
    ref = {"state_code": "15", "court_code": "1", "court_complex_code": "1", "case_no": "202200000012024"}
    assert post(json.dumps({"cnr": "UKHC010000012024", "ref": ref})) == 201 and s.added[-1] == ("UKHC010000012024", ref)
    assert post(json.dumps({"cnr": CNR, "ref": {"state_code": "15; DROP"}})) == 400
    assert post(json.dumps({"cnr": CNR, "ref": dict(ref, case_no=1)})) == 400
    assert post("not json") == 400
    assert post("[1]") == 400
    assert post(json.dumps({"cnr": "x"})) == 400
    assert api.handler({"httpMethod": "GET", "resource": "/nope"}, None)["statusCode"] == 404


# --- checker ---

class MemStore:
    def __init__(self, items):
        self.items = {i["cnr"]: dict(i) for i in items}

    def all(self):
        return [dict(i) for i in self.items.values()]

    def save_state(self, cnr, state):
        self.items[cnr]["last_state"] = state


def test_checker_baseline_change_and_failures():
    store = MemStore([
        {"cnr": "A"},                                   # new: baseline, no alert
        {"cnr": "B", "last_state": {"next": "1 Jan"}},  # changed: alert + save
        {"cnr": "C", "last_state": {"next": "same"}},   # unchanged
        {"cnr": "D", "last_state": {"next": "x"}},      # portal fails
    ])
    states = {"A": {"next": "5 Jan"}, "B": {"next": "9 Feb"}, "C": {"next": "same"}}

    class A:
        def lookup_case(self, cnr, ref=None):
            if cnr == "D":
                raise PortalError("timeout")
            return states[cnr]

    sent = []
    counts = checker.handler({}, None, adapter=A(), store=store, notify=sent.append, pace_s=0)
    assert counts == {"checked": 3, "changed": 1, "reminded": 0, "failed": 1, "skipped": 0}
    assert sent == ["Case B changed\nnext: 1 Jan -> 9 Feb"]
    assert store.items["A"]["last_state"] == {"next": "5 Jan"}
    assert store.items["B"]["last_state"] == {"next": "9 Feb"}


def test_checker_failed_alert_keeps_old_state():
    store = MemStore([{"cnr": "B", "last_state": {"next": "1 Jan"}}])

    def boom(text):
        raise RuntimeError("telegram down")

    counts = checker.handler({}, None, adapter=StubAdapter({"next": "2 Jan"}), store=store, notify=boom, pace_s=0)
    assert counts["failed"] == 1
    assert store.items["B"]["last_state"] == {"next": "1 Jan"}  # retried next run


# --- secrets / alerts ---

def test_log_redaction():
    records = []

    class H(logging.Handler):
        def emit(self, r):
            records.append(r.getMessage())

    h = H()
    h.addFilter(secretstore.Redact())
    log = logging.getLogger("casewatch.test")
    log.addHandler(h)
    secretstore.register({"bot_token": "123:SECRETTOKEN", "chat_id": "42"})
    log.warning("calling %s", "https://api.telegram.org/bot123:SECRETTOKEN/sendMessage")
    log.removeHandler(h)
    assert records == ["calling https://api.telegram.org/bot***/sendMessage"]


def test_telegram_error_hides_token(monkeypatch):
    def fail(url, **kw):
        raise requests.ConnectionError(f"cannot reach {url}")

    monkeypatch.setattr(alerts.requests, "post", fail)
    with pytest.raises(RuntimeError) as e:
        alerts.send_telegram("hi", {"bot_token": "TOKEN123", "chat_id": "1"})
    assert "TOKEN123" not in str(e.value) and e.value.__suppress_context__

    monkeypatch.setattr(alerts.requests, "post", lambda url, **kw: type("R", (), {"ok": False, "status_code": 401})())
    with pytest.raises(RuntimeError, match="HTTP 401"):
        alerts.send_telegram("hi", {"bot_token": "TOKEN123", "chat_id": "1"})


# --- HAR tool (synthetic capture) ---

HAR = {"log": {"entries": [
    {"request": {"method": "GET", "url": "https://demo.test/", "headers": [], "cookies": [], "queryString": []},
     "response": {"status": 200, "cookies": [{"name": "SESSID", "value": "s3cret"}], "content": {"mimeType": "text/html", "text": "<html>"}}},
    {"request": {"method": "POST", "url": "https://demo.test/search?x=1",
                 "headers": [{"name": "Referer", "value": "https://demo.test/"}, {"name": "Cookie", "value": "SESSID=s3cret"},
                             {"name": ":authority", "value": "demo.test"}],
                 "cookies": [{"name": "SESSID", "value": "s3cret"}], "queryString": [{"name": "x", "value": "1"}],
                 "postData": {"mimeType": "application/x-www-form-urlencoded", "params": [{"name": "cino", "value": CNR}]}},
     "response": {"status": 200, "cookies": [],
                  "content": {"mimeType": "application/json", "encoding": "base64", "text": base64.b64encode(b'{"ok":1}').decode()}}},
]}}


def test_har_summary_hides_cookie_values():
    rows = har.summarize(HAR)
    assert rows[0]["sets_cookies"] == ["SESSID"] and rows[1]["sends_cookies"] == ["SESSID"]
    assert rows[1]["form"] == {"cino": CNR} and rows[1]["query"] == {"x": "1"} and rows[1]["url"] == "https://demo.test/search"
    assert "s3cret" not in json.dumps(rows)
    assert [r["i"] for r in har.summarize(HAR, "search")] == [1]


def test_har_endpoint_and_fixture(tmp_path):
    ep = har.to_endpoint(HAR, 1)
    assert ep["status"] == "pending_capture" and ep["headers"] == {"Referer": "https://demo.test/"}
    assert "s3cret" not in json.dumps(ep)
    out = tmp_path / "f" / "x.json"
    assert har.save_fixture(HAR, 1, out) == 8 and out.read_bytes() == b'{"ok":1}'
