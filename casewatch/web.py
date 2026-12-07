"""Local web app: pick a court and state, search (you type the captcha), read the case, keep a list of cases.

Runs on 127.0.0.1 only. Same adapters, same rules: nothing unconfirmed is guessed, nothing is submitted.
"""
import json
import re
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


class App:
    """One portal session at a time: a local app for one person."""

    def __init__(self, store=None, new_adapter=None):
        self.store = store or FileStore()
        self.new_adapter = new_adapter or (lambda: ECourtsHC(mode="live"))
        self.hc = None

    def session(self):
        if self.hc is None:
            raise BadInput("pick a High Court first")
        return self.hc

    def states(self):
        self.hc = self.new_adapter()  # fresh portal session: new cookies, new captcha
        return self.hc.states()

    def benches(self, q):
        return self.session().benches(need(q.get("state"), r"\d{1,3}", "state"))

    def captcha(self):
        return self.session().call("captcha")

    def search(self, b):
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
        if any(i["cnr"] == cnr for i in self.store.all()):  # keep a watched case's saved copy current
            self.store.save_state(cnr, details)
        return details

    def watch(self, b):
        cnr, ref = need(b.get("cnr"), CNR.pattern[1:-1], "CNR"), b.get("ref")
        if not valid_ref(ref) or not isinstance(b.get("details"), dict):
            raise BadInput("case ref and details are required")
        self.store.add(cnr, ref)
        # shortcut: saves the details the page just showed; the next `check` replaces them from the portal.
        self.store.save_state(cnr, b["details"])
        return {"watching": cnr}

    def cases(self):
        return self.store.all()

    def unwatch(self, q):
        return {"removed": self.store.remove(need(q.get("cnr"), CNR.pattern[1:-1], "CNR"))}


ROUTES = {
    ("GET", "/api/states"): lambda app, q, b: app.states(),
    ("GET", "/api/benches"): lambda app, q, b: app.benches(q),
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
    # Other websites open in your browser can send requests to localhost. A custom header forces a CORS
    # preflight we never answer, and the Host check stops DNS rebinding.
    if headers.get("X-CaseWatch") != "1" or headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
        return 403, "application/json", b'{"error": "forbidden"}'
    try:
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


def serve(port=8765, app=None):
    app = app or App()

    class Handler(BaseHTTPRequestHandler):
        def handle_any(self):
            u = urlparse(self.path)
            n = int(self.headers.get("Content-Length") or 0)
            code, ctype, data = dispatch(app, self.command, u.path, parse_qs(u.query), self.rfile.read(n),
                                         {k: self.headers.get(k) for k in ("X-CaseWatch", "Host")}, port)
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = do_DELETE = handle_any

        def log_message(self, *args):  # quiet: URLs carry party names
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)  # local only, never 0.0.0.0
    return httpd
