import argparse
import json

from . import har
from .adapters.base import NotCaptured, PortalError
from .adapters import for_cnr
from .adapters.ecourts import ECourts, ManualSolver


def main():
    p = argparse.ArgumentParser(prog="casewatch")
    sub = p.add_subparsers(dest="cmd", required=True)

    lk = sub.add_parser("lookup", help="look up a case by CNR")
    lk.add_argument("cnr")
    lk.add_argument("--mode", choices=["sandbox", "live"], default="sandbox")

    hr = sub.add_parser("har", help="inspect a HAR capture")
    hr.add_argument("file")
    hr.add_argument("--filter", default="", help="only URLs containing this")
    hr.add_argument("--endpoint", type=int, help="print entry N as a portals.json endpoint")
    hr.add_argument("--save-fixture", nargs=2, metavar=("N", "OUT"), help="save entry N's response body")

    a = p.parse_args()
    if a.cmd == "lookup":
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


main()
