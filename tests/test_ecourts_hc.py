"""High Court adapter against real replies captured in a browser 2026-12-07 (redacted, see fixtures/README.md)."""
import json

import pytest

from casewatch.adapters import ECourts, ECourtsHC, for_cnr
from casewatch.adapters.base import FIXTURES, NotCaptured, PortalError
from casewatch.handlers import api

FX = FIXTURES / "ecourts_hc"
HC_CNR = "UKHC010000012024"


@pytest.fixture(scope="module")
def case():
    return ECourtsHC(mode="sandbox").lookup_case(HC_CNR)


def test_case_details(case):
    assert case["cnr_number"] == HC_CNR
    assert case["registration_number"] == "WPMS /1/2024" and case["filing_date"] == "08-04-2024"
    assert case["case_stage"] == "ORDERS ON APPLICATIONS -22"
    assert case["bench_type"] == "Single Bench" and case["district"] == "Haridwar"
    assert case["next_hearing_date"] is None  # portal shows ":&nbsp;-"
    assert case["first_hearing_date"] is None


def test_parties_and_advocates(case):
    assert case["petitioners"] == ["PETITIONER ONE"]
    assert case["petitioner_advocates"] == ["ADVOCATE A", "ADVOCATE B"]
    assert case["respondents"] == ["RESPONDENT ONE", "RESPONDENT ONE-A", "RESPONDENT ONE-B"]
    assert case["respondent_advocates"] == ["ADVOCATE C", "ADVOCATE D"]  # second one sits on a ',D' line


def test_tables(case):
    assert case["acts"] == [{"act": "Under Article 227 of the Constituion of India", "section": "227"}]
    assert [i["status"] for i in case["ia"]] == ["Disposed", "Pending", "Pending"]
    assert case["ia"][0]["classification"] == "STAY APPLICATION" and case["ia"][1]["next_date"] is None
    assert len(case["hearings"]) == 3 and case["hearings"][2]["hearing_date"] == "01-06-2026"
    assert case["hearings"][0]["business_date"] is None  # empty link text
    assert [o["date"] for o in case["orders"]] == ["09-04-2024", "16-04-2024"]
    assert case["orders"][0]["pdf"].startswith("cases/display_pdf.php?")


def test_unexpected_page_is_portal_error():
    with pytest.raises(PortalError, match="no case details"):
        ECourtsHC.parse_history(b"<html><span id='errSpan'>Record not found</span></html>")


def test_search_results():
    rows = ECourtsHC.parse_search((FX / "search" / "party.json").read_bytes())
    assert rows[0] == {"cnr": HC_CNR, "case_no": "202200000012024", "case": "WPMS/1/2024",
                       "petitioner": "PETITIONER ONE", "respondent": "RESPONDENT ONE",
                       "extra_party": None, "decided_on": None}
    assert rows[1]["extra_party"] == "EXTRA PARTY" and rows[1]["petitioner"] is None
    with pytest.raises(PortalError):
        ECourtsHC.parse_search(b'{"something": "else"}')


def test_benches():
    assert ECourtsHC.parse_benches((FX / "bench" / "15.txt").read_bytes()) == {"1": "High Court of Uttarakhand"}


def test_live_refused_until_replayed():
    with pytest.raises(NotCaptured, match="live"):
        ECourtsHC(mode="live").lookup_case(HC_CNR, ref={"state_code": "15"})


def test_for_cnr_routes_by_prefix():
    assert isinstance(for_cnr(HC_CNR, mode="sandbox"), ECourtsHC)
    assert isinstance(for_cnr("MHAU010000012024", mode="sandbox"), ECourts)


def test_api_serves_hc_case_from_sandbox(monkeypatch):
    monkeypatch.setenv("CASEWATCH_MODE", "sandbox")
    r = api.handler({"httpMethod": "GET", "resource": "/case", "queryStringParameters": {"cnr": HC_CNR}}, None)
    assert r["statusCode"] == 200 and json.loads(r["body"])["case_stage"] == "ORDERS ON APPLICATIONS -22"
