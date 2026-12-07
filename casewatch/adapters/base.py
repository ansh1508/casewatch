"""Shared portal adapter: endpoints come from config, each marked verified or pending_capture.

Adding a portal = add its endpoints to config/portals.json + a subclass that parses responses.
Nothing here ever invents a response: unverified endpoints raise NotCaptured (HTTP 501).
"""
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

import requests

PKG = Path(__file__).resolve().parent.parent
CONFIG = PKG / "config" / "portals.json"
FIXTURES = PKG / "fixtures"


def portal_status(config_path=CONFIG):
    """{portal: {endpoint: status}} straight from config. Never touches a portal."""
    cfg = json.loads(Path(config_path).read_text(encoding="utf-8"))
    return {p: {n: e["status"] for n, e in c["endpoints"].items()} for p, c in cfg.items()}


class NotCaptured(Exception):
    """Endpoint or response shape not confirmed from a real capture. Maps to HTTP 501."""


class PortalError(Exception):
    """Portal was reached but did not answer usefully (blocked, timeout, bad captcha). Maps to 502."""


@dataclass
class Endpoint:
    name: str
    status: str  # "verified" | "captured" | "pending_capture"
    method: str = "GET"
    url: str = ""
    headers: dict = field(default_factory=dict)
    form: dict = field(default_factory=dict)  # values may hold {placeholders} filled from call() params
    json: dict = field(default_factory=dict)  # JSON body, same placeholders (Angular portals post JSON)
    note: str = ""


class PortalAdapter:
    portal = ""

    def __init__(self, mode=None, session=None, config_path=CONFIG, fixtures_dir=FIXTURES, allow_captured=False):
        self.mode = mode or os.environ.get("CASEWATCH_MODE", "sandbox")
        if self.mode not in ("sandbox", "live"):
            raise ValueError(f"mode must be sandbox or live, got {self.mode!r}")
        cfg = json.loads(Path(config_path).read_text(encoding="utf-8"))[self.portal]
        self.timeout = cfg.get("timeout_s", 20)
        self.endpoints = {n: Endpoint(name=n, **e) for n, e in cfg["endpoints"].items()}
        self.fixtures_dir = Path(fixtures_dir) / self.portal
        self.session = session or requests.Session()
        self.session.headers.update(cfg.get("headers", {}))
        # Only the interactive CLI sets this, to replay captured requests once and promote them to verified.
        self.allow_captured = allow_captured
        self.raw = {}  # last reply per endpoint, for saving a capture

    def endpoint(self, name):
        """verified = replayed outside the browser; captured = real reply saved, request not replayed yet.
        Sandbox runs on either; live only on verified."""
        ep = self.endpoints.get(name)
        allowed = ("verified",) if self.mode == "live" and not self.allow_captured else ("verified", "captured")
        if ep is None or ep.status not in allowed:
            status = ep.status if ep else "unknown"
            raise NotCaptured(f"{self.portal}.{name} is {status}, not usable in {self.mode} mode")
        return ep

    def call(self, name, fixture_key="default", **params):
        """Return raw response bytes: from a saved fixture in sandbox mode, from the portal in live mode."""
        ep = self.endpoint(name)
        if self.mode == "sandbox":
            hits = sorted((self.fixtures_dir / name).glob(f"{fixture_key}.*"))
            if not hits:
                raise NotCaptured(f"no sandbox fixture {self.portal}/{name}/{fixture_key}.*")
            return hits[0].read_bytes()

        def fill(d):
            return {k: str(v).format(**params) for k, v in d.items()}

        try:
            body = {"json": fill(ep.json)} if ep.json else {"data": fill(ep.form) or None}
            r = self.session.request(
                ep.method, ep.url.format(**params), headers=fill(ep.headers), timeout=self.timeout, **body,
            )
        except requests.RequestException as e:
            # Exception text can carry the full URL; keep only the type.
            raise PortalError(f"{self.portal}.{name}: {type(e).__name__}") from None
        if r.status_code != 200:
            raise PortalError(f"{self.portal}.{name}: HTTP {r.status_code}")
        self.raw[name] = r.content
        return r.content

    def lookup_case(self, cnr: str) -> dict:
        raise NotImplementedError
