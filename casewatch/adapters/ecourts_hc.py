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


def own_rows(table):
    """<tr>s that belong to this table, not to one nested inside it.
    The live reply never closes the hearings table, so the parser nests the Orders table inside it."""
    return [tr for tr in table.find_all("tr") if tr.find_parent("table") is table] if table else []


def row_cells(tr):
    return [td for td in tr.find_all(["td", "th"]) if td.find_parent("tr") is tr]


def rows(table, skip_header=True):
    """Each own <tr> as a list of cleaned cell texts."""
    out = [[clean(td.get_text(" ")) for td in row_cells(tr)] for tr in own_rows(table)]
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

    # --- live, human-in-the-loop flow (same session for every step, like the browser) ---
    def start(self) -> bytes:
        """Open a session and return the captcha image for a person to read."""
        self.call("landing")
        return self.call("captcha")

    def benches(self, state_code) -> dict:
        return self.parse_benches(self.call("benches", state_code=state_code))

    def case_types(self, state_code, bench) -> dict:
        """{code: name} for a bench. Same 'code~name#' reply as benches; no captcha."""
        return {k: v for k, v in self.parse_benches(self.call("case_types", state_code=state_code, bench=bench)).items()
                if k != "D"}  # fun_fill_combo disables 'D' rows: they are headings, not types

    def search_party(self, state_code, bench, party, year, captcha, status="Both") -> list:
        return self._with_refs(self.call("search", state_code=state_code, bench=bench, party=party,
                                         year=year, status=status, captcha=captcha), state_code, bench)

    def search_number(self, state_code, bench, case_type, number, year, captcha) -> list:
        return self._with_refs(self.call("search_number", state_code=state_code, bench=bench, case_type=case_type,
                                         number=number, year=year, captcha=captcha), state_code, bench)

    def _with_refs(self, raw, state_code, bench) -> list:
        rows = self.parse_search(raw)
        for r in rows:  # everything history() needs, ready for POST /watch
            r["ref"] = {"state_code": str(state_code), "court_code": r.pop("court_code"),
                        "court_complex_code": str(bench), "case_no": r["case_no"]}
        return rows

    def lookup_case(self, cnr, ref=None):
        """ref = {state_code, court_code, court_complex_code, case_no} from a captcha-gated search."""
        self.endpoint("history")  # 501 before anything else if unusable in this mode
        if self.mode == "live":
            if not ref:
                raise PortalError("ecourts_hc: need the case ref from a search first")
            if not ref.get("court_code"):
                raise PortalError("ecourts_hc: search reply had no court_code for this case")
            raw = self.call("history", cnr=cnr, **ref)
        else:
            raw = self.call("history", fixture_key=cnr)
        return self.parse_history(raw)

    def states(self) -> dict:
        """Open a session (landing page) and return its High Court list {state_code: name}."""
        return self.parse_states(self.call("landing"))

    @staticmethod
    def parse_states(raw: bytes) -> dict:
        sel = BeautifulSoup(raw, "html.parser").find(id="sess_state_code")
        if sel is None:
            raise PortalError("ecourts_hc: no High Court list on the landing page")
        return {o["value"]: clean(o.get_text()) for o in sel.find_all("option") if o.get("value") not in (None, "", "0")}

    @staticmethod
    def parse_benches(raw: bytes) -> dict:
        """'0~Select Bench#1~High Court of Uttarakhand#' -> {'1': 'High Court of Uttarakhand'}"""
        pairs = (p.split("~", 1) for p in raw.decode("utf-8-sig").split("#") if "~" in p)
        # The live reply starts with a UTF-8 BOM (utf-8-sig drops it); strip() covers stray whitespace.
        return {code.strip(): name.strip() for code, name in pairs if code.strip() not in ("", "0")}

    @staticmethod
    def parse_search(raw: bytes) -> list:
        try:
            data = json.loads(raw)
            codes = data.get("court_code") or []  # page reads court_code[m] for chunk m
            records = [(r, str(codes[m]) if m < len(codes) else None)
                       for m, chunk in enumerate(data["con"]) for r in json.loads(chunk)]
            if data.get("Error"):
                raise PortalError(f"ecourts_hc search: portal said: {clean(re.sub(r'<[^>]+>', ' ', str(data['Error'])))}")
        except (ValueError, KeyError, TypeError, AttributeError):
            # Show the portal's own words (wrong captcha, no records...) so a person can tell what happened.
            text = " ".join(re.sub(r"<[^>]+>", " ", raw.decode("utf-8", "replace")).split())[:160]
            raise PortalError(f"ecourts_hc search: unexpected reply: {text or 'empty'}") from None
        return [{
            "cnr": r["cino"],
            "case_no": r["case_no"],  # opaque id that history() needs
            "case": f'{r["type_name"]}/{r["case_no2"]}/{r["case_year"]}',
            "petitioner": clean(r.get("pet_name")),
            "respondent": clean(r.get("res_name")),
            "extra_party": clean(r.get("extra_party")),
            "decided_on": r.get("date_of_decision"),
            "court_code": court_code,  # None if the reply had no court_code list
        } for r, court_code in records]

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
        for tr in own_rows(soup.select_one("table.IAheading"))[1:]:
            td = row_cells(tr)
            first = [clean(x) for x in td[0].get_text("\n").split("\n") if clean(x)]
            case["ia"].append({
                "number": first[0] if first else None,
                "classification": clean(td[0].get_text(" ").split("Classification :")[-1]) if "Classification" in td[0].get_text() else None,
                "party": clean(td[1].get_text(" ")), "filed": clean(td[2].get_text()),
                "next_date": clean(td[3].get_text()), "status": clean(td[4].get_text()),
            })

        case["hearings"] = [
            {"cause_list": c[0], "judge": c[1], "business_date": c[2], "hearing_date": c[3], "purpose": c[4]}
            for c in rows(soup.select_one("table.history_table")) if len(c) == 5
        ]
        case["orders"] = []
        for tr in own_rows(soup.select_one("table.order_table"))[1:]:
            td = row_cells(tr)
            link = tr.find("a", href=True)
            case["orders"].append({
                "number": clean(td[0].get_text()), "case": clean(td[1].get_text()),
                "judge": clean(td[2].get_text()), "date": clean(td[3].get_text()),
                "pdf": link["href"] if link else None,  # relative to /hcservices/; filename is an opaque token
            })
        return case
