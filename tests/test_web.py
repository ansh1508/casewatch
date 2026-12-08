"""Local web app, driven through dispatch() with a fake portal that answers with the real redacted replies."""
import json

from casewatch.adapters.base import FIXTURES
from casewatch.adapters.ecourts_hc import ECourtsHC
from casewatch.store import FileStore
from casewatch.web import App, dispatch

from .test_hc_live_flow import Portal, Resp

OK = {"X-CaseWatch": "1", "Host": "127.0.0.1:8765"}
LANDING = (FIXTURES / "ecourts_hc" / "landing" / "default.html").read_bytes()


class WebPortal(Portal):
    def request(self, method, url, **kw):
        if url.endswith("main.php"):
            self.calls.append((method, url, kw.get("data"), kw.get("headers")))
            return Resp(LANDING)
        return super().request(method, url, **kw)


def make(tmp_path):
    portal = WebPortal()
    app = App(FileStore(tmp_path / "w.json"), lambda: ECourtsHC(mode="live", session=portal))
    def call(method, path, body=None, query=None, headers=OK):
        code, ctype, data = dispatch(app, method, path, query or {}, json.dumps(body).encode() if body else b"", headers)
        return code, (data if ctype == "image/png" else json.loads(data))
    call.app = app
    return call, portal


def test_parse_states_from_raw_landing():
    states = ECourtsHC.parse_states(LANDING)
    assert len(states) == 25 and states["15"] == "High Court of Uttarakhand" and "0" not in states


def test_full_journey(tmp_path):
    call, portal = make(tmp_path)
    assert call("GET", "/api/states")[1]["15"] == "High Court of Uttarakhand"
    assert call("GET", "/api/benches", query={"state": ["15"]})[1] == {"1": "High Court of Uttarakhand"}
    assert call("GET", "/api/captcha") == (200, b"\x89PNG fake")
    code, rows = call("POST", "/api/search", {"state": "15", "bench": "1", "party": "Some Name", "year": "2024",
                                              "captcha": "ab12c", "status": "Pending"})
    assert code == 200 and rows[0]["cnr"] == "UKHC010000012024"
    code, case = call("POST", "/api/case", {"cnr": rows[0]["cnr"], "ref": rows[0]["ref"]})
    assert code == 200 and len(case["hearings"]) == 10
    assert call("POST", "/api/watch", {"cnr": rows[0]["cnr"], "ref": rows[0]["ref"], "details": case})[0] == 200
    [mine] = call("GET", "/api/cases")[1]
    assert mine["ref"] == rows[0]["ref"] and mine["last_state"]["case_stage"] == case["case_stage"]
    assert call("DELETE", "/api/watch", query={"cnr": ["UKHC010000012024"]})[1] == {"removed": True}
    assert call("GET", "/api/cases")[1] == []
    # the search went out exactly as the portal's own form sends it
    search = next(c for c in portal.calls if c[1].endswith("showRecords"))
    assert search[2]["petres_name"] == "Some Name" and search[2]["f"] == "Pending"


def test_bad_input_never_reaches_portal(tmp_path):
    call, portal = make(tmp_path)
    call("GET", "/api/states")
    n = len(portal.calls)
    for body in ({"state": "15", "bench": "1", "party": "x", "year": "2024", "captcha": "a"},
                 {"state": "15; rm", "bench": "1", "party": "Some Name", "year": "2024", "captcha": "a"},
                 {"state": "15", "bench": "1", "party": "Some Name", "year": "24", "captcha": "a"}):
        assert call("POST", "/api/search", body)[0] == 400
    assert call("POST", "/api/case", {"cnr": "UKHC010000012024", "ref": {"state_code": "x"}})[0] == 400
    assert call("POST", "/api/watch", {"cnr": "bad"})[0] == 400
    assert len(portal.calls) == n


def test_session_needed_first(tmp_path):
    call, _ = make(tmp_path)
    assert call("GET", "/api/captcha")[0] == 400


def test_requests_from_other_sites_are_refused(tmp_path):
    call, portal = make(tmp_path)
    assert call("GET", "/api/states", headers={"Host": "127.0.0.1:8765"})[0] == 403  # no custom header
    assert call("GET", "/api/states", headers={"X-CaseWatch": "1", "Host": "evil.example:8765"})[0] == 403  # rebinding
    assert portal.calls == []


def test_portal_errors_map_to_502(tmp_path):
    call, portal = make(tmp_path)
    call("GET", "/api/states")
    portal.search = b"<span>Invalid Captcha</span>"
    code, body = call("POST", "/api/search", {"state": "15", "bench": "1", "party": "Some Name", "year": "2024", "captcha": "zz"})
    assert code == 502 and "Invalid Captcha" in body["error"]


def test_page_and_unknown_route(tmp_path):
    call, _ = make(tmp_path)
    code, ctype, page = dispatch(None, "GET", "/", {}, b"")
    assert code == 200 and b"Which court is the case in?" in page
    assert call("GET", "/api/nope")[0] == 404


def hosted(tmp_path):
    portal = WebPortal()
    app = App(new_adapter=lambda: ECourtsHC(mode="live", session=portal), public=True)
    def call(method, path, sid, body=None, query=None):
        h = {"X-CaseWatch": "1", "Host": "casewatch.example", "X-CaseWatch-Session": sid}
        code, ctype, data = dispatch(app, method, path, query or {}, json.dumps(body).encode() if body else b"", h)
        return code, (data if ctype == "image/png" else json.loads(data))
    return app, call


A, B = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"


def test_hosted_visitors_get_their_own_sessions_and_no_server_watchlist(tmp_path):
    app, call = hosted(tmp_path)
    assert call("GET", "/api/info", A) == (200, {"hosted": True})
    assert call("GET", "/api/states", A)[0] == 200
    assert call("GET", "/api/benches", B, query={"state": ["13"]})[0] == 400  # B never opened a session
    assert call("GET", "/api/benches", A, query={"state": ["13"]})[0] == 200
    assert len(app.sessions) == 1
    for method, path in (("GET", "/api/cases"), ("POST", "/api/watch"), ("DELETE", "/api/watch")):
        assert call(method, path, A, body={} if method == "POST" else None, query={"cnr": ["X"]})[0] == 400
    assert app.store is None


def test_hosted_needs_a_session_id_and_the_header(tmp_path):
    app, call = hosted(tmp_path)
    assert call("GET", "/api/states", "not-a-uuid")[0] == 400
    code, _, _ = dispatch(app, "GET", "/api/states", {}, b"", {"Host": "casewatch.example", "X-CaseWatch-Session": A})
    assert code == 403


def test_hosted_sessions_are_capped_and_expire(tmp_path, monkeypatch):
    import casewatch.web as web
    monkeypatch.setattr(web, "MAX_SESSIONS", 1)
    app, call = hosted(tmp_path)
    assert call("GET", "/api/states", A)[0] == 200
    assert call("GET", "/api/states", B)[0] == 400  # full
    app.sessions[A] = (app.sessions[A][0], 0)  # A went idle long ago
    assert call("GET", "/api/states", B)[0] == 200
    assert list(app.sessions) == [B]


def test_case_types_parse_the_raw_live_reply():
    raw = (FIXTURES / "ecourts_hc" / "case_types" / "default.txt").read_bytes()
    types = ECourtsHC.parse_benches(raw)
    assert len(types) > 100 and "0" not in types
    assert any(n.startswith("W.P.(C)") for n in types.values())


def test_case_number_search_sends_the_portals_own_fields(tmp_path):
    call, portal = make(tmp_path)
    call("GET", "/api/states")
    body = {"by": "number", "state": "26", "bench": "1", "case_type": "140", "number": "1234", "year": "2024", "captcha": "ab12"}
    for bad in ({"number": "12a"}, {"case_type": "x"}, {"year": "24"}):
        assert call("POST", "/api/search", {**body, **bad})[0] == 400
    code, rows = call("POST", "/api/search", body)
    assert code == 200 and rows and rows[0]["ref"]["court_complex_code"] == "1"
    sent = [c for c in portal.calls if c[1].endswith("showRecords")][-1][2]  # exactly what funShowRecords() sends
    assert sent == {"court_code": "1", "state_code": "26", "court_complex_code": "1", "caseStatusSearchType": "CScaseNumber",
                    "captcha": "ab12", "case_type": "140", "case_no": "1234", "rgyear": "2024",
                    "caseNoType": "new", "displayOldCaseNo": "NO"}


def test_official_page_opens_without_a_new_search_and_runs_no_portal_script(tmp_path):
    import casewatch.web as web
    call, portal = make(tmp_path)
    call("GET", "/api/states")
    rows = call("POST", "/api/search", {"state": "15", "bench": "1", "party": "Some Name", "year": "2024", "captcha": "ab12c"})[1]
    case = call("POST", "/api/case", {"cnr": rows[0]["cnr"], "ref": rows[0]["ref"]})[1]
    url = case["official_url"]
    assert url.startswith("/official/") and len(url) > 40
    before = len(portal.calls)
    # open the link the way a browser does: no custom headers, no session id
    code, ctype, page = dispatch(call.app, "GET", url, {}, b"", {})
    assert code == 200 and ctype.startswith("text/html") and len(portal.calls) == before  # no new portal request
    html = page.decode()
    assert "<script" in html and html.count("<script") == 1 and web.PRINT_JS in html  # only our print line
    assert "xmlhttp.js" not in html and " onclick=" not in html.lower()
    assert f'<base href="{web.PORTAL_BASE}"' in html and "Official eCourts case page" in html
    assert "UKHC01" in html or "Case History" in html
    assert dispatch(call.app, "GET", "/official/not-a-real-token", {}, b"", {})[0] == 404
    assert "sandbox" in web.OFFICIAL_CSP and "script-src 'sha256-" in web.OFFICIAL_CSP
