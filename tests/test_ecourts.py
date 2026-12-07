"""eCourts adapter against real (redacted) fixtures and the portal's documented reply envelope."""
import json

import pytest

from casewatch.adapters.base import FIXTURES, NotCaptured, PortalError
from casewatch.adapters.ecourts import FLOW, ECourts

FX = FIXTURES / "ecourts"


@pytest.fixture
def ec():
    return ECourts(mode="sandbox")


def test_config_covers_flow(ec):
    for step in FLOW:
        ep = ec.endpoints[step]
        assert ep.status in ("verified", "captured", "pending_capture")
        if ep.status == "verified":
            assert ep.url.startswith("https://services.ecourts.gov.in/")


def test_token_from_real_browser_reply(ec):
    assert ec.parse_token((FX / "token" / "default.json").read_bytes()) == "0" * 64


def test_token_real_invalid_request_reply(ec):
    with pytest.raises(PortalError, match="Invalid Request"):
        ec.parse_token((FX / "token" / "invalid_request.json").read_bytes())


def test_non_json_is_portal_error(ec):
    with pytest.raises(PortalError, match="not JSON"):
        ec.parse_token(b"<html>blocked</html>")


# Search replies below follow the envelope read from searchByCNR.js; they are not captured replies.
def test_search_captcha_rejected(ec):
    with pytest.raises(PortalError, match="captcha rejected"):
        ec.parse_case(json.dumps({"status": 0, "app_token": "a" * 64}).encode())


def test_search_found_html_still_pending(ec):
    with pytest.raises(NotCaptured):
        ec.parse_case(json.dumps({"status": 1, "casetype_list": "<table></table>"}).encode())


def test_lookup_refuses_while_flow_pending(ec):
    with pytest.raises(NotCaptured, match="search"):
        ec.lookup_case("ABCD010000012024")
