"""eCourts High Court services (hcservices.ecourts.gov.in). Read-only.

Flow (from main.php's own JS, replies captured in a browser 2026-12-07):
  benches(state) -> search (captcha) -> list of cases -> history(case ref) -> case details HTML
Parsers below are written against the real, redacted replies in fixtures/ecourts_hc/.
"""
import json
import re

from bs4 import BeautifulSoup

from .base import PortalAdapter, PortalError

EMPTY = {"", "-", "--"}


def clean(text):
    t = " ".join((text or "").split()).lstrip(":").strip()
    return None if t in EMPTY else t


def snake(label):
    return re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")


def rows(table, skip_header=True):
    """Each <tr> as a list of cleaned cell texts."""
    out = [[clean(td.get_text(" ")) for td in tr.find_all(["td", "th"])] for tr in table.find_all("tr")] if table else []
    return out[1:] if skip_header else out


def parties(span):
    """'1) NAME' / '1.1) NAME' lines, then 'Advocate- A,B' (may continue on ',C' lines)."""
    names, advocates, adv = [], [], None
    for line in (span.get_text("\n") if span else "").split("\n"):
        line = clean(line)
        if not line:
            continue
        if line.lower().startswith("advocate"):
            adv = line.split("-", 1)[1] if "-" in line else ""
        elif adv is not None:
            adv += line
        else:
            names.append(re.sub(r"^\d+(\.\d+)*\)\s*", "", line))
    if adv:
        advocates = [a for a in (clean(x) for x in adv.split(",")) if a]
    return names, list(dict.fromkeys(advocates))  # portal repeats advocate names


class ECourtsHC(PortalAdapter):
    portal = "ecourts_hc"

    def lookup_case(self, cnr, ref=None):
        """ref = {state_code, court_code, court_complex_code, case_no} from a captcha-gated search."""
        self.endpoint("history")  # 501 before anything else if unusable in this mode
        if self.mode == "live":
            if not ref:
                raise PortalError("ecourts_hc: need the case ref from a search first")
            raw = self.call("history", cnr=cnr, **ref)
        else:
            raw = self.call("history", fixture_key=cnr)
        return self.parse_history(raw)

    @staticmethod
    def parse_benches(raw: bytes) -> dict:
        """'0~Select Bench#1~High Court of Uttarakhand#' -> {'1': 'High Court of Uttarakhand'}"""
        pairs = (p.split("~", 1) for p in raw.decode("utf-8").split("#") if "~" in p)
        return {code: name for code, name in pairs if code != "0"}

    @staticmethod
    def parse_search(raw: bytes) -> list:
        try:
            con = json.loads(raw)["con"]
            records = [r for chunk in con for r in json.loads(chunk)]
        except (ValueError, KeyError, TypeError):
            raise PortalError("ecourts_hc search: reply is not the captured {con: [...]} shape") from None
        return [{
            "cnr": r["cino"],
            "case_no": r["case_no"],  # opaque id that history() needs
            "case": f'{r["type_name"]}/{r["case_no2"]}/{r["case_year"]}',
            "petitioner": clean(r.get("pet_name")),
            "respondent": clean(r.get("res_name")),
            "extra_party": clean(r.get("extra_party")),
            "decided_on": r.get("date_of_decision"),
        } for r in records]

    @staticmethod
    def parse_history(raw) -> dict:
        soup = BeautifulSoup(raw, "html.parser")
        details = soup.select_one("table.case_details_table")
        if details is None:
            err = clean(soup.select_one("#errSpan").get_text(" ")) if soup.select_one("#errSpan") else None
            raise PortalError(f"ecourts_hc history: no case details table ({err or 'layout changed?'})")

        case = {}
        for cells in rows(details, skip_header=False):  # label, value, label, value
            for label, value in zip(cells[0::2], cells[1::2]):
                if label:
                    case[snake(label)] = value
        if case.get("cnr_number"):
            case["cnr_number"] = case["cnr_number"].replace("-", "")
        for label, value in rows(soup.select_one("table.table_r"), skip_header=False):
            if label:
                case[snake(label)] = value

        case["petitioners"], case["petitioner_advocates"] = parties(soup.select_one(".Petitioner_Advocate_table"))
        case["respondents"], case["respondent_advocates"] = parties(soup.select_one(".Respondent_Advocate_table"))
        case["acts"] = [{"act": a, "section": s} for a, s in rows(soup.select_one("table.Acts_table"))]

        case["ia"] = []
        for tr in soup.select("table.IAheading tr")[1:]:
            td = tr.find_all("td")
            first = [clean(x) for x in td[0].get_text("\n").split("\n") if clean(x)]
            case["ia"].append({
                "number": first[0] if first else None,
                "classification": clean(td[0].get_text(" ").split("Classification :")[-1]) if "Classification" in td[0].get_text() else None,
                "party": clean(td[1].get_text(" ")), "filed": clean(td[2].get_text()),
                "next_date": clean(td[3].get_text()), "status": clean(td[4].get_text()),
            })

        case["hearings"] = [
            {"cause_list": c[0], "judge": c[1], "business_date": c[2], "hearing_date": c[3], "purpose": c[4]}
            for c in rows(soup.select_one("table.history_table"))
        ]
        case["orders"] = []
        for tr in soup.select("table.order_table tr")[1:]:
            td = tr.find_all("td")
            link = tr.find("a", href=True)
            case["orders"].append({
                "number": clean(td[0].get_text()), "case": clean(td[1].get_text()),
                "judge": clean(td[2].get_text()), "date": clean(td[3].get_text()),
                "pdf": link["href"] if link else None,  # relative to /hcservices/; filename is an opaque token
            })
        return case
