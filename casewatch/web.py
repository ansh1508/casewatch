"""Web app: pick a court and state, search (you type the captcha), read the case, keep a list of cases.

Local mode (default) runs on 127.0.0.1 for one person and keeps My cases in the watchlist file.
Hosted mode (--public) serves many visitors: each browser tab gets its own portal session, and
My cases stays in the visitor's own browser; the server stores nothing about anyone.
Same adapters, same rules: nothing unconfirmed is guessed, nothing is submitted.
"""
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .adapters.base import NotCaptured, PortalError
from .adapters.ecourts_hc import ECourtsHC
from .handlers.api import CNR, valid_ref
from .store import FileStore

PAGE = Path(__file__).with_name("web.html")
STATUSES = {"Pending", "Disposed", "Both"}


class BadInput(Exception):
    pass


def need(value, pattern, what):
    value = str(value or "").strip()
    if not re.fullmatch(pattern, value):
        raise BadInput(f"{what} is not valid")
    return value


SESSION = re.compile(r"[0-9a-f-]{36}")  # crypto.randomUUID() from the page
MAX_SESSIONS, IDLE_SECONDS = 300, 30 * 60


class App:
    """One portal session per browser tab, keyed by the tab's random id. Local mode is the same with one tab."""

    def __init__(self, store=None, new_adapter=None, public=False):
        self.public = public
        self.store = None if public else (store or FileStore())
        self.new_adapter = new_adapter or (lambda: ECourtsHC(mode="live"))
        self.sessions, self.lock = {}, threading.Lock()
        self.req = threading.local()  # each request runs on its own thread, so its session id lives here

    def session(self):
        with self.lock:
            hit = self.sessions.get(self.req.sid)
            if hit is None or time.time() - hit[1] > IDLE_SECONDS:
                raise BadInput("pick a High Court first")
            self.sessions[self.req.sid] = (hit[0], time.time())
            return hit[0]

    def states(self):
        hc = self.new_adapter()  # fresh portal session: new cookies, new captcha
        with self.lock:
            now = time.time()
            for k in [k for k, (_, t) in self.sessions.items() if now - t > IDLE_SECONDS]:
                del self.sessions[k]
            if len(self.sessions) >= MAX_SESSIONS and self.req.sid not in self.sessions:
                raise BadInput("too many people are using CaseWatch right now, try again in a few minutes")
            self.sessions[self.req.sid] = (hc, now)
        return hc.states()

    def mine(self):
        if self.public:
            raise BadInput("on the hosted site My cases is kept in your browser")
        return self.store

    def benches(self, q):
        return self.session().benches(need(q.get("state"), r"\d{1,3}", "state"))

    def case_types(self, q):
        return self.session().case_types(need(q.get("state"), r"\d{1,3}", "state"), need(q.get("bench"), r"\d{1,5}", "bench"))

    def captcha(self):
        return self.session().call("captcha")

    def search(self, b):
        if b.get("by") == "number":
            return self.session().search_number(
                need(b.get("state"), r"\d{1,3}", "state"), need(b.get("bench"), r"\d{1,5}", "bench"),
                need(b.get("case_type"), r"\d{1,5}", "case type"), need(b.get("number"), r"\d{1,7}", "case number (digits)"),
                need(b.get("year"), r"(19|20)\d\d", "year"), need(b.get("captcha"), r"[A-Za-z0-9]{1,10}", "captcha"))
        return self.session().search_party(
            need(b.get("state"), r"\d{1,3}", "state"), need(b.get("bench"), r"\d{1,5}", "bench"),
            need(b.get("party"), r"[A-Za-z.' ]{3,60}", "party name (3-60 letters)"),
            need(b.get("year"), r"(19|20)\d\d", "year"), need(b.get("captcha"), r"[A-Za-z0-9]{1,10}", "captcha"),
            b.get("status") if b.get("status") in STATUSES else "Both")

    def case(self, b):
        cnr, ref = need(b.get("cnr"), CNR.pattern[1:-1], "CNR"), b.get("ref")
        if not valid_ref(ref):
            raise BadInput("case ref is not valid")
        details = self.session().lookup_case(cnr, ref=ref)
        if not self.public and any(i["cnr"] == cnr for i in self.store.all()):  # keep a watched case's saved copy current
            self.store.save_state(cnr, details)
        return details

    def watch(self, b):
        cnr, ref = need(b.get("cnr"), CNR.pattern[1:-1], "CNR"), b.get("ref")
        if not valid_ref(ref) or not isinstance(b.get("details"), dict):
            raise BadInput("case ref and details are required")
        self.mine().add(cnr, ref)
        # shortcut: saves the details the page just showed; the next `check` replaces them from the portal.
        self.store.save_state(cnr, b["details"])
        return {"watching": cnr}

    def cases(self):
        return self.mine().all()

    def unwatch(self, q):
        return {"removed": self.mine().remove(need(q.get("cnr"), CNR.pattern[1:-1], "CNR"))}


ROUTES = {
    ("GET", "/api/info"): lambda app, q, b: {"hosted": app.public},
    ("GET", "/api/states"): lambda app, q, b: app.states(),
    ("GET", "/api/benches"): lambda app, q, b: app.benches(q),
    ("GET", "/api/case_types"): lambda app, q, b: app.case_types(q),
    ("POST", "/api/search"): lambda app, q, b: app.search(b),
    ("POST", "/api/case"): lambda app, q, b: app.case(b),
    ("GET", "/api/cases"): lambda app, q, b: app.cases(),
    ("POST", "/api/watch"): lambda app, q, b: app.watch(b),
    ("DELETE", "/api/watch"): lambda app, q, b: app.unwatch(q),
}


def dispatch(app, method, path, query, body, headers=None, port=8765):
    """(status, content_type, bytes). Kept apart from HTTP so tests can call it."""
    if method == "GET" and path == "/":
        return 200, "text/html; charset=utf-8", PAGE.read_bytes()
    headers = headers or {}
    # Other websites open in your browser can send requests here. A custom header forces a CORS preflight
    # we never answer. Locally the Host check also stops DNS rebinding (a public site has no such risk).
    local_host = headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")
    if headers.get("X-CaseWatch") != "1" or not (app.public or local_host):
        return 403, "application/json", b'{"error": "forbidden"}'
    sid = headers.get("X-CaseWatch-Session") or ""
    if app.public and not SESSION.fullmatch(sid):
        return 400, "application/json", b'{"error": "reload the page"}'
    try:
        app.req.sid = sid if app.public else "local"
        if method == "GET" and path == "/api/captcha":
            return 200, "image/png", app.captcha()
        fn = ROUTES.get((method, path))
        if fn is None:
            return 404, "application/json", b'{"error": "not found"}'
        data = json.loads(body or b"{}") if method == "POST" else {}
        if not isinstance(data, dict):
            raise BadInput("body must be a JSON object")
        q = {k: v[0] for k, v in query.items()}
        code, out = 200, fn(app, q, data)
    except (BadInput, ValueError) as e:
        code, out = 400, {"error": str(e) if isinstance(e, BadInput) else "body is not JSON"}
    except NotCaptured as e:
        code, out = 501, {"error": str(e), "status": "pending_capture"}
    except PortalError as e:
        code, out = 502, {"error": str(e)}
    return code, "application/json", json.dumps(out, ensure_ascii=False).encode()


def serve(port=8765, app=None, public=False):
    app = app or App(public=public)

    class Handler(BaseHTTPRequestHandler):
        def handle_any(self):
            u = urlparse(self.path)
            n = int(self.headers.get("Content-Length") or 0)
            code, ctype, data = dispatch(app, self.command, u.path, parse_qs(u.query), self.rfile.read(n),
                                         {k: self.headers.get(k) for k in ("X-CaseWatch", "X-CaseWatch-Session", "Host")}, port)
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = do_DELETE = handle_any

        def log_message(self, *args):  # quiet: URLs carry party names
            pass

    # Local mode never listens beyond this computer; hosted mode sits behind the host's HTTPS proxy.
    httpd = ThreadingHTTPServer(("0.0.0.0" if public else "127.0.0.1", port), Handler)
    return httpd
