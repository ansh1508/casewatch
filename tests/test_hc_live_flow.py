"""The live High Court flow, run offline through a fake session.

Checks the exact requests against what main.php's JS sends. Reply bodies are the redacted raw live replies.
"""
import json

import pytest

from casewatch.adapters.base import FIXTURES, NotCaptured, PortalError
from casewatch.adapters.ecourts_hc import ECourtsHC

FX = FIXTURES / "ecourts_hc"
H = "https://hcservices.ecourts.gov.in/hcservices/"
SEARCH = json.loads((FX / "search" / "party.json").read_text())


class Resp:
    def __init__(self, content, code=200):
        self.content, self.status_code = content, code


class Portal:
    """Answers by URL like the portal did in the browser."""

    def __init__(self, search=SEARCH):
        self.headers, self.calls, self.search = {}, [], search

    def request(self, method, url, headers=None, data=None, timeout=None):
        self.calls.append((method, url, data, headers))
        if url.endswith("main.php"):
            return Resp(b"<html>main</html>")
        if "securimage_show.php" in url:
            return Resp(b"\x89PNG fake")
        if url.endswith("index_qry.php") and data.get("action_code") == "fillHCBench":
            return Resp((FX / "bench" / "15.txt").read_bytes())
        if url.endswith("action_code=showRecords"):
            return Resp(self.search if isinstance(self.search, bytes) else json.dumps(self.search).encode())
        if url.endswith("o_civil_case_history.php"):
            return Resp((FX / "history" / "UKHC010000012024.html").read_bytes())
        return Resp(b"", 404)


def test_full_flow_sends_what_the_portal_js_sends():
    s = Portal()
    hc = ECourtsHC(mode="live", session=s, allow_captured=True)
    assert hc.start() == b"\x89PNG fake"
    assert hc.benches("15") == {"1": "High Court of Uttarakhand"}
    rows = hc.search_party("15", "1", "Some Name", "2024", "ab12c", status="Both")
    case = hc.lookup_case(rows[0]["cnr"], ref=rows[0]["ref"])

    assert [c[1].replace(H, "") for c in s.calls] == [
        "main.php", "securimage/securimage_show.php", "cases_qry/index_qry.php",
        "cases_qry/index_qry.php?action_code=showRecords", "cases_qry/o_civil_case_history.php"]
    # funShowRecords() for CSpartyName, field for field
    assert s.calls[3][2] == {"court_code": "1", "state_code": "15", "court_complex_code": "1",
                             "caseStatusSearchType": "CSpartyName", "captcha": "ab12c", "f": "Both",
                             "petres_name": "Some Name", "rgyear": "2024"}
    # viewHistory()
    assert s.calls[4][2] == {"court_code": "1", "state_code": "15", "court_complex_code": "1",
                             "case_no": "202200000012024", "cino": "UKHC010000012024", "appFlag": ""}
    assert s.calls[3][3]["X-Requested-With"] == "XMLHttpRequest"
    assert rows[0]["ref"] == {"state_code": "15", "court_code": "1", "court_complex_code": "1", "case_no": "202200000012024"}
    assert case["case_stage"] == "ORDERS ON APPLICATIONS -22"
    assert set(hc.raw) == {"landing", "captcha", "benches", "search", "history"}


def test_verified_endpoints_run_live_without_opt_in():
    assert ECourtsHC(mode="live", session=Portal()).start().endswith(b"PNG fake")


def test_wrong_captcha_reply_is_shown_not_guessed():
    hc = ECourtsHC(mode="live", session=Portal(search=b"<span>Invalid Captcha</span>"), allow_captured=True)
    with pytest.raises(PortalError, match="Invalid Captcha"):
        hc.search_party("15", "1", "Some Name", "2024", "wrong")


def test_missing_court_code_stops_before_history():
    s = Portal(search={"con": SEARCH["con"], "Error": ""})
    hc = ECourtsHC(mode="live", session=s, allow_captured=True)
    row = hc.search_party("15", "1", "Some Name", "2024", "ab12c")[0]
    with pytest.raises(PortalError, match="court_code"):
        hc.lookup_case(row["cnr"], ref=row["ref"])
    assert not any("o_civil_case_history" in c[1] for c in s.calls)
