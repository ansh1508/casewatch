"""Web app: pick a court and state, search (you type the captcha), read the case, keep a list of cases.

Local mode (default) runs on 127.0.0.1 for one person and keeps My cases in the watchlist file.
Hosted mode (--public) serves many visitors: each browser tab gets its own portal session, and
My cases stays in the visitor's own browser; the server stores nothing about anyone.
Same adapters, same rules: nothing unconfirmed is guessed, nothing is submitted.
"""
import base64
import hashlib
import json
import re
import secrets
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from bs4 import BeautifulSoup

from .adapters.base import NotCaptured, PortalError
from .adapters.ecourts_hc import ECourtsHC
from .handlers.api import CNR, valid_ref
from .handlers.checker import IST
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


PORTAL_BASE = "https://hcservices.ecourts.gov.in/hcservices/cases_qry/"
PRINT_JS = 'if (location.search.indexOf("print=1") >= 0) addEventListener("load", function () { print(); });'
# The portal's page is shown in a sandbox (its own blank origin, no access to the app), and only our one
# print line may run: the portal's own scripts are removed and would be blocked anyway.
OFFICIAL_CSP = ("sandbox allow-scripts allow-modals allow-popups; default-src 'none'; "
                f"style-src 'unsafe-inline' {PORTAL_BASE}; img-src {PORTAL_BASE} data:; form-action 'none'; "
                "script-src 'sha256-" + base64.b64encode(hashlib.sha256(PRINT_JS.encode()).digest()).decode() + "'")
MAX_PAGES = 200


def official_page(raw: bytes, fetched: datetime) -> bytes:
    """The case page exactly as the portal sent it, minus its scripts, plus a line saying where it came from."""
    soup = BeautifulSoup(raw, "html.parser")
    for t in soup.find_all(["script", "iframe", "object", "embed", "base", "form"]):
        t.unwrap() if t.name == "form" else t.decompose()  # keep a form's contents, drop the form itself
    for t in soup.find_all(True):
        for a in [a for a in t.attrs if a.lower().startswith("on")]:
            del t[a]
    for m in soup.find_all("meta", attrs={"http-equiv": re.compile("refresh", re.I)}):
        m.decompose()
    head = soup.head or soup.new_tag("head")
    if not soup.head:
        (soup.html or soup).insert(0, head)
    head.insert(0, soup.new_tag("base", href=PORTAL_BASE))
    script = soup.new_tag("script")
    script.string = PRINT_JS
    head.append(script)
    note = soup.new_tag("p", style="font:12px sans-serif;color:#555;border-bottom:1px solid #ccc;padding:6px 0;margin:0 0 8px")
    note.string = (f"Official eCourts case page, as hcservices.ecourts.gov.in returned it on "
                   f"{fetched.astimezone(IST):%d-%m-%Y %H:%M} IST (fetched through CaseWatch). "
                   "Links on it need an eCourts session and may not open.")
    (soup.body or soup).insert(0, note)
    return str(soup).encode("utf-8")


SESSION = re.compile(r"[0-9a-f-]{36}")  # crypto.randomUUID() from the page
MAX_SESSIONS, IDLE_SECONDS = 300, 30 * 60


class App:
    """One portal session per browser tab, keyed by the tab's random id. Local mode is the same with one tab."""

    def __init__(self, store=None, new_adapter=None, public=False):
        self.public = public
        self.store = None if public else (store or FileStore())
        self.new_adapter = new_adapter or (lambda: ECourtsHC(mode="live"))
        self.sessions, self.lock, self.pages = {}, threading.Lock(), {}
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
        hc = self.session()
        details = hc.lookup_case(cnr, ref=ref)
        if not self.public and any(i["cnr"] == cnr for i in self.store.all()):  # keep a watched case's saved copy current
            self.store.save_state(cnr, details)
        raw = hc.raw.get("history")
        return {**details, "official_url": self.keep_page(raw) if raw else None}

    def keep_page(self, raw):
        """Keep the portal's own page for 30 minutes behind a secret link, so it opens without a new search."""
        token, now = secrets.token_urlsafe(24), time.time()
        page = official_page(raw, datetime.now(IST))
        with self.lock:
            for k in [k for k, (_, t) in self.pages.items() if now - t > IDLE_SECONDS]:
                del self.pages[k]
            while len(self.pages) >= MAX_PAGES:
                del self.pages[next(iter(self.pages))]  # oldest first
            self.pages[token] = (page, now)
        return f"/official/{token}"

    def page(self, token):
        with self.lock:
            hit = self.pages.get(token)
        return hit[0] if hit and time.time() - hit[1] <= IDLE_SECONDS else None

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
    if method == "GET" and path.startswith("/official/"):
        # A secret, short-lived link (no headers possible on a link). Served with OFFICIAL_CSP by serve().
        page = app.page(path[len("/official/"):])
        if page is None:
            return 404, "text/html; charset=utf-8", "<p>This official copy has expired. Open the case in CaseWatch again.</p>".encode()
        return 200, "text/html; charset=utf-8", page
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
        code, out = 501, {"error": "this search hasn't been confirmed against the live eCourts site yet, so CaseWatch "
                                   "won't send it. Use party-name search for now.", "detail": str(e), "status": "pending_capture"}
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
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")  # secret links stay out of Referer headers
            if u.path.startswith("/official/"):
                self.send_header("Content-Security-Policy", OFFICIAL_CSP)
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = do_DELETE = handle_any

        def log_message(self, *args):  # quiet: URLs carry party names
            pass

    # Local mode never listens beyond this computer; hosted mode sits behind the host's HTTPS proxy.
    httpd = ThreadingHTTPServer(("0.0.0.0" if public else "127.0.0.1", port), Handler)
    return httpd
