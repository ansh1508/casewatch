"""GST taxpayer search (services.gst.gov.in), public pre-login search by GSTIN.

Flow from the portal's own JS: landing page (cookies) -> captcha image -> POST {gstin, captcha}.
Every endpoint is pending_capture until a real reply is saved, so nothing here guesses a reply's shape.
"""
import json
import re

from .base import PortalAdapter, PortalError

CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
# The portal's own pattern (directives2.0.js), anchored and limited to 15 characters.
GSTIN = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z][Z1-9A-J][0-9A-Z]$")
ERRORS = {
    "SWEB_9000": "wrong captcha",
    "SWEB_9032": "invalid GSTIN",
    "SWEB_9035": "invalid GSTIN",
    "SWEB_9034": "GSTIN and captcha are both required",
}


def check_char(first14):
    """Check character, the same mod-36 sum as the portal's checkGstn()."""
    factor, total = 2, 0
    for ch in reversed(first14):
        digit = factor * CHARS.index(ch)
        factor = 1 if factor == 2 else 2
        total += digit // 36 + digit % 36
    return CHARS[(36 - total % 36) % 36]


def valid_gstin(gstin):
    g = (gstin or "").strip().upper()
    return bool(GSTIN.match(g)) and g[14] == check_char(g[:14])


class GST(PortalAdapter):
    portal = "gst"

    def start(self) -> bytes:
        """Open a session and return the captcha image for a person to read."""
        self.call("landing")
        return self.call("captcha")

    def search(self, gstin, captcha) -> dict:
        gstin = gstin.strip().upper()
        if not valid_gstin(gstin):
            raise PortalError("gst: not a valid GSTIN (format or check character)")  # never sent to the portal
        return self.parse_search(self.call("search", fixture_key=gstin, gstin=gstin, captcha=captcha))

    def lookup_case(self, cnr, ref=None):
        raise NotImplementedError("GST has taxpayers, not cases: use search()")

    @staticmethod
    def parse_search(raw: bytes) -> dict:
        """The portal's JSON as it is. Field names get mapped only once a real reply is saved."""
        try:
            data = json.loads(raw)
        except ValueError:
            text = " ".join(re.sub(r"<[^>]+>", " ", raw.decode("utf-8", "replace")).split())[:160]
            raise PortalError(f"gst search: unexpected reply: {text or 'empty'}") from None
        if not isinstance(data, dict):
            raise PortalError("gst search: unexpected reply shape")
        code = data.get("errorCode")
        if code:
            raise PortalError(f"gst search: {ERRORS.get(code, 'portal error')} ({code})")
        return data
