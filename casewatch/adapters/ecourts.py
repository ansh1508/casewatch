"""eCourts district-court case status by CNR. Read-only: public case status only.

Flow (from the portal's own JS, see config/portals.json notes):
  landing (session cookies) -> token (getCaptcha: first app_token) -> captcha image -> search
Each search reply carries a new app_token; every reply is JSON with an optional errormsg.
"""
import json
import re
from pathlib import Path

from .base import NotCaptured, PortalAdapter, PortalError

FLOW = ("landing", "token", "captcha", "search")
TOKEN = re.compile(r"[0-9a-f]{64}")


class ManualSolver:
    """Human in the loop: saves the captcha image and asks you to type it. CLI only."""

    def __init__(self, path="captcha.png"):
        self.path = Path(path)

    def solve(self, image: bytes) -> str:
        self.path.write_bytes(image)
        return input(f"captcha saved to {self.path}, type it: ").strip()


def envelope(raw: bytes, step: str) -> dict:
    """Decode an ajaxCall reply; surface the portal's own error text."""
    try:
        j = json.loads(raw)
    except ValueError:
        raise PortalError(f"ecourts {step}: reply is not JSON (blocked or changed?)") from None
    if not isinstance(j, dict):
        raise PortalError(f"ecourts {step}: unexpected JSON type")
    if j.get("errormsg"):
        text = re.sub(r"<[^>]+>", " ", j["errormsg"])
        raise PortalError(f"ecourts {step}: portal said: {' '.join(text.split())[:120]}")
    return j


class ECourts(PortalAdapter):
    portal = "ecourts"

    def __init__(self, *args, solver=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.solver = solver

    def lookup_case(self, cnr, ref=None):  # ref unused: district lookup is by CNR alone
        for step in FLOW:  # fail fast with 501 before touching the portal
            self.endpoint(step)
        if self.mode == "live":
            if self.solver is None:
                raise PortalError("ecourts: no captcha solver configured")
            self.call("landing")  # sets SERVICES_SESSID / JSESSION
            token = self.parse_token(self.call("token"))
            code = self.solver.solve(self.call("captcha"))
            raw = self.call("search", cnr=cnr, captcha=code, token=token)
        else:
            raw = self.call("search", fixture_key=cnr)
        return self.parse_case(raw)

    def parse_token(self, raw: bytes) -> str:
        tok = envelope(raw, "token").get("app_token", "")
        if not TOKEN.fullmatch(tok):
            raise PortalError("ecourts token: no app_token in reply")
        return tok

    def parse_case(self, raw: bytes) -> dict:
        j = envelope(raw, "search")
        if j.get("status") == 0:  # searchByCNR.js: status 0 -> clears form, new captcha
            raise PortalError("ecourts search: captcha rejected")
        # status 1 = found, case details in j["casetype_list"] (HTML). Shape not captured yet.
        raise NotCaptured(f"ecourts search: status {j.get('status')!r} reply HTML not captured yet")
