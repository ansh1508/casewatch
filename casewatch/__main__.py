import argparse
import json
import re
import webbrowser
from pathlib import Path

from . import har
from .ics import to_ics
from .adapters.base import NotCaptured, PortalError, portal_status
from .adapters import for_cnr
from .adapters.ecourts import ECourts, ManualSolver
from .adapters.ecourts_hc import ECourtsHC


def main():
    p = argparse.ArgumentParser(prog="casewatch")
    sub = p.add_subparsers(dest="cmd", required=True)

    lk = sub.add_parser("lookup", help="look up a case by CNR")
    lk.add_argument("cnr")
    lk.add_argument("--mode", choices=["sandbox", "live"], default="sandbox")

    cal = sub.add_parser("calendar", help="write court dates of one or more cases as an .ics file")
    cal.add_argument("cnr", nargs="+")
    cal.add_argument("--mode", choices=["sandbox", "live"], default="sandbox")
    cal.add_argument("-o", "--out", default="casewatch.ics")

    sub.add_parser("status", help="which endpoints are verified / captured / pending")

    hl = sub.add_parser("hc-live", help="LIVE High Court lookup: you type the captcha, it searches and reads the case")
    hl.add_argument("--state", required=True, help="High Court state code, e.g. 15 = Uttarakhand (see the site's dropdown)")
    hl.add_argument("--party", required=True, help="petitioner/respondent name, at least 3 letters")
    hl.add_argument("--year", required=True, help="registration year, e.g. 2024")
    hl.add_argument("--status", choices=["Pending", "Disposed", "Both"], default="Both")
    hl.add_argument("--bench", help="bench code; asked for if the court has several")
    hl.add_argument("--save-raw", metavar="DIR", help="save the raw replies here (they contain names: redact before committing)")

    hr = sub.add_parser("har", help="inspect a HAR capture")
    hr.add_argument("file")
    hr.add_argument("--filter", default="", help="only URLs containing this")
    hr.add_argument("--endpoint", type=int, help="print entry N as a portals.json endpoint")
    hr.add_argument("--save-fixture", nargs=2, metavar=("N", "OUT"), help="save entry N's response body")

    a = p.parse_args()
    if a.cmd == "status":
        print(json.dumps(portal_status(), indent=2))
    elif a.cmd == "calendar":
        cases = {}
        for cnr in (c.upper() for c in a.cnr):
            try:
                cases[cnr] = for_cnr(cnr, mode=a.mode).lookup_case(cnr)
            except (NotCaptured, PortalError) as e:
                print(f"skipped {cnr}: {e}")
        with open(a.out, "w", encoding="utf-8", newline="") as f:
            f.write(to_ics(cases))
        print(f"wrote {a.out} ({len(cases)} case(s))")
    elif a.cmd == "hc-live":
        hc_live(a)
    elif a.cmd == "lookup":
        try:
            adapter = for_cnr(a.cnr.upper(), mode=a.mode)
            if isinstance(adapter, ECourts):
                adapter.solver = ManualSolver()
            print(json.dumps(adapter.lookup_case(a.cnr.upper()), indent=2))
        except (NotCaptured, PortalError) as e:
            raise SystemExit(f"{type(e).__name__}: {e}")
    else:
        h = har.load(a.file)
        if a.endpoint is not None:
            print(json.dumps(har.to_endpoint(h, a.endpoint), indent=2))
        elif a.save_fixture:
            n = har.save_fixture(h, int(a.save_fixture[0]), a.save_fixture[1])
            print(f"saved {n} bytes to {a.save_fixture[1]} - redact party names before committing")
        else:
            for row in har.summarize(h, a.filter):
                print(json.dumps(row))



def ask(prompt):
    return input(prompt).strip()


def hc_live(a):
    # Validate before anything goes to the portal (same rules as the site's own form).
    if not re.fullmatch(r"\d{1,3}", a.state) or not re.fullmatch(r"(19|20)\d\d", a.year):
        raise SystemExit("--state must be a number and --year a 4-digit year")
    if not re.fullmatch(r"[A-Za-z.' ]{3,60}", a.party.strip()):
        raise SystemExit("--party: 3-60 letters, spaces, dots or quotes")
    print("LIVE: talking to hcservices.ecourts.gov.in (read-only). Endpoints still marked 'captured' are being tried.")
    hc = ECourtsHC(mode="live", allow_captured=True)
    try:
        captcha_img = hc.start()
        benches = hc.benches(a.state)
        if not benches:
            raise SystemExit("no benches returned for that state code")
        bench = a.bench or (next(iter(benches)) if len(benches) == 1 else None)
        while bench not in benches:
            for code, name in benches.items():
                print(f"  {code}: {name}")
            bench = ask("bench code: ")
        img = Path("captcha.png")
        img.write_bytes(captcha_img)
        webbrowser.open(img.resolve().as_uri())
        code = ask(f"captcha saved to {img} (opened if possible) - type it: ")
        rows = hc.search_party(a.state, bench, a.party.strip(), a.year, code, a.status)
        if not rows:
            raise SystemExit("no cases found")
        for i, r in enumerate(rows, 1):
            print(f"{i:>3}. {r['case']:<20} {r['cnr']}  {r['petitioner'] or r['extra_party'] or ''} vs {r['respondent'] or ''}")
        pick = ask("open which case (number): ")
        if not pick.isdigit() or not 1 <= int(pick) <= len(rows):
            raise SystemExit("not a number from the list")
        row = rows[int(pick) - 1]
        print(json.dumps(hc.lookup_case(row["cnr"], ref=row["ref"]), indent=2, ensure_ascii=False))
        print("\nTo watch it: POST /watch " + json.dumps({"cnr": row["cnr"], "ref": row["ref"]}))
    except (NotCaptured, PortalError) as e:
        raise SystemExit(f"{type(e).__name__}: {e}")
    finally:
        if a.save_raw and hc.raw:
            out = Path(a.save_raw)
            out.mkdir(parents=True, exist_ok=True)
            for name, data in hc.raw.items():
                (out / name).write_bytes(data)
            print(f"raw replies saved to {out}/ - contain real names, redact before committing")


if __name__ == "__main__":
    main()
