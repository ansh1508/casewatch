"""GST taxpayer search. Check characters were compared with the portal's own checkGstn() (directives2.0.js)."""
import json

import pytest

from casewatch.adapters.base import CONFIG, NotCaptured, PortalError, portal_status
from casewatch.adapters.gst import GST, check_char, valid_gstin

# Expected values computed by the portal's JS function, run under node on 2026-12-07.
PORTAL_JS = ["27AAPFU0939F1ZV", "07AAACR5055K1Z9", "33ABCDE1234F2Z6", "09ZZZZZ9999Z9ZY",
             "01AAAAA0000A1ZG", "29AABCT1332L1ZA"]


@pytest.mark.parametrize("gstin", PORTAL_JS)
def test_check_char_matches_portal(gstin):
    assert check_char(gstin[:14]) == gstin[14] and valid_gstin(gstin.lower())


def test_invalid_gstins():
    assert not valid_gstin("27AAPFU0939F1ZA")  # wrong check character
    assert not valid_gstin("27AAPFU0939F1Z")  # too short
    assert not valid_gstin("27AAPFU0939F1ZVX")  # too long
    assert not valid_gstin("2XAAPFU0939F1ZV") and not valid_gstin(None)


class Recorder:
    def __init__(self, reply=b"{}"):
        self.headers, self.calls, self.reply = {}, [], reply

    def request(self, method, url, **kw):
        self.calls.append((method, url, kw))
        return type("R", (), {"status_code": 200, "content": self.reply})()


def live_gst(reply=b"{}"):
    s = Recorder(reply)
    return GST(mode="live", session=s, allow_captured=True), s


def test_all_endpoints_pending_until_a_reply_is_saved():
    assert set(portal_status()["gst"].values()) == {"pending_capture"}
    with pytest.raises(NotCaptured):
        live_gst()[0].start()


def test_bad_gstin_never_reaches_portal():
    g, s = live_gst()
    with pytest.raises(PortalError, match="not a valid GSTIN"):
        g.search("27AAPFU0939F1ZA", "123456")
    assert s.calls == []


def test_search_posts_json_like_the_portal(tmp_path):
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    cfg["gst"]["endpoints"]["search"]["status"] = "captured"
    (tmp_path / "p.json").write_text(json.dumps(cfg))
    s = Recorder(b'{"sts": "Active"}')
    g = GST(mode="live", session=s, allow_captured=True, config_path=tmp_path / "p.json")
    assert g.search(" 27aapfu0939f1zv ", "123456") == {"sts": "Active"}
    method, url, kw = s.calls[0]
    assert (method, url) == ("POST", "https://services.gst.gov.in/services/api/search/tp")
    assert kw["json"] == {"gstin": "27AAPFU0939F1ZV", "captcha": "123456"} and "data" not in kw


@pytest.mark.parametrize("code,msg", [("SWEB_9000", "wrong captcha"), ("SWEB_9035", "invalid GSTIN"), ("SWEB_1", "portal error")])
def test_error_codes(code, msg):
    with pytest.raises(PortalError, match=msg):
        GST.parse_search(json.dumps({"errorCode": code}).encode())


def test_unexpected_reply_shows_portal_text():
    with pytest.raises(PortalError, match="Access Denied"):
        GST.parse_search(b"<html><h1>Access Denied</h1></html>")
