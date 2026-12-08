import argparse
import json
import os
import re
import time
import webbrowser
from pathlib import Path

from . import alerts, har, secretstore
from .handlers import api, checker
from .store import FileStore
from .ics import to_ics
from .adapters.base import NotCaptured, PortalError, portal_status
from .adapters import for_cnr
from .adapters.ecourts import ECourts, ManualSolver
from .adapters.ecourts_hc import ECourtsHC
from .adapters.gst import GST, valid_gstin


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

    w = sub.add_parser("watch", help="local watchlist (a JSON file, see CASEWATCH_WATCHLIST)")
    wsub = w.add_subparsers(dest="action", required=True)
    wa = wsub.add_parser("add", help="watch a case")
    wa.add_argument("cnr")
    wa.add_argument("--ref", help="High Court cases: the ref JSON that hc-live prints")
    wsub.add_parser("list", help="watched cases with stage and next hearing")
    wr = wsub.add_parser("remove", help="stop watching a case")
    wr.add_argument("cnr")

    ck = sub.add_parser("check", help="check every watched case now and send updates (Telegram if configured)")
    ck.add_argument("--mode", choices=["sandbox", "live"], default="live")
    ck.add_argument("--every", type=int, metavar="MINUTES", help="keep running, checking every MINUTES (at least 60)")
    ck.add_argument("--hc-polling", action="store_true",
                    help="include High Court cases (their details request skips the search captcha, see docs/HAR_NOTES.md)")
    ck.add_argument("--remind-days", type=int, default=1, help="remind this many days before a hearing (default 1)")

    wb = sub.add_parser("web", help="open the CaseWatch app in your browser (runs on this computer only)")
    wb.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8765)))
    wb.add_argument("--allow-captured", action="store_true",
                    help="also use requests read from the portal's code but not yet replayed live (to verify them; not with --public)")
    wb.add_argument("--public", action="store_true",
                    help="host it for many visitors: listens on all addresses, keeps no watchlist (My cases stays in each browser)")

    gl = sub.add_parser("gst-live", help="LIVE GST taxpayer search by GSTIN: you type the captcha")
    gl.add_argument("gstin")
    gl.add_argument("--save-raw", metavar="DIR", help="save the raw replies here (redact before committing)")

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
    elif a.cmd == "web":
        from .web import serve
        if a.allow_captured and a.public:
            p.error("--allow-captured is for checking a request yourself, not for a hosted site")
        from .web import App
        app = App(new_adapter=(lambda: ECourtsHC(mode="live", allow_captured=True))) if a.allow_captured else None
        httpd = serve(a.port, app=app, public=a.public)
        url = f"http://127.0.0.1:{a.port}/"
        print(f"CaseWatch is running at {url} (LIVE portal, read-only{', hosted mode' if a.public else ''}). Press Ctrl+C to stop.", flush=True)
        if not a.public:
            webbrowser.open(url)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
    elif a.cmd == "gst-live":
        gst_live(a)
    elif a.cmd == "watch":
        watch(a)
    elif a.cmd == "check":
        check(a)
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



def watch(a):
    store = FileStore()
    if a.action == "list":
        items = store.all()
        for i in items:
            st = i.get("last_state") or {}
            print(f"{i['cnr']}  stage: {st.get('case_stage') or '-'}  next hearing: {st.get('next_hearing_date') or '-'}"
                  f"  checked: {(i.get('checked_at') or 'never')[:16]}")
        print(f"{len(items)} case(s) in {store.path}")
        return
    cnr = a.cnr.strip().upper()
    if not api.CNR.match(cnr):
        raise SystemExit("CNR must be 4 letters and 12 digits")
    if a.action == "remove":
        print(f"stopped watching {cnr}" if store.remove(cnr) else f"{cnr} was not watched")
        return
    try:
        ref = json.loads(a.ref) if a.ref else None
    except ValueError:
        raise SystemExit("--ref is not valid JSON")
    if ref is not None and not api.valid_ref(ref):
        raise SystemExit(f"--ref needs digit strings for {sorted(api.REF_KEYS)}")
    if cnr[2:4] == "HC" and not ref:
        raise SystemExit("High Court cases need --ref (hc-live prints it, or offers to watch the case for you)")
    store.add(cnr, ref)
    print(f"watching {cnr} ({store.path})")


def local_notify(text):
    print(text, end="\n\n", flush=True)
    token, chat = os.environ.get("CASEWATCH_TELEGRAM_TOKEN"), os.environ.get("CASEWATCH_TELEGRAM_CHAT")
    if token and chat:
        secretstore.register({"bot_token": token})
        alerts.send_telegram(text, {"bot_token": token, "chat_id": chat})


def check(a):
    if a.every is not None and a.every < 60:
        raise SystemExit("--every must be at least 60 minutes: court records change a few times a day at most")
    os.environ["CASEWATCH_MODE"] = a.mode
    if a.hc_polling:
        os.environ["HC_POLLING"] = "on"
    if not (os.environ.get("CASEWATCH_TELEGRAM_TOKEN") and os.environ.get("CASEWATCH_TELEGRAM_CHAT")):
        print("Telegram not set (CASEWATCH_TELEGRAM_TOKEN / CASEWATCH_TELEGRAM_CHAT): updates print here only.")
    while True:
        counts = checker.handler({}, None, store=FileStore(), notify=local_notify, remind_days=a.remind_days)
        print(time.strftime("%Y-%m-%d %H:%M"), counts, flush=True)
        if counts["skipped"]:
            print("High Court cases were skipped: add --hc-polling to include them.")
        if not a.every:
            return
        time.sleep(a.every * 60)


def save_raw(adapter, folder):
    if folder and adapter.raw:
        out = Path(folder)
        out.mkdir(parents=True, exist_ok=True)
        for name, data in adapter.raw.items():
            (out / name).write_bytes(data)
        print(f"raw replies saved to {out}/ - redact names before committing")


def gst_live(a):
    gstin = a.gstin.strip().upper()
    if not valid_gstin(gstin):
        raise SystemExit("not a valid GSTIN: wrong format or check character (nothing was sent)")
    print("LIVE: talking to services.gst.gov.in (read-only). Endpoints still marked 'captured' are being tried.")
    g = GST(mode="live", allow_captured=True)
    try:
        img = Path("captcha.png")
        img.write_bytes(g.start())
        webbrowser.open(img.resolve().as_uri())
        code = ask(f"captcha saved to {img} (opened if possible) - type the 6 digits: ")
        if not re.fullmatch(r"\d{6}", code):
            raise SystemExit("the GST captcha is 6 digits")
        print(json.dumps(g.search(gstin, code), indent=2, ensure_ascii=False))
    except (NotCaptured, PortalError) as e:
        raise SystemExit(f"{type(e).__name__}: {e}")
    finally:
        save_raw(g, a.save_raw)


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
        if ask("watch this case for updates? [y/N]: ").lower() == "y":
            FileStore().add(row["cnr"], row["ref"])
            print(f"watching {row['cnr']}. Updates: python -m casewatch check --hc-polling")
        else:
            print(f"\nTo watch it later: python -m casewatch watch add {row['cnr']} --ref '{json.dumps(row['ref'])}'")
    except (NotCaptured, PortalError) as e:
        raise SystemExit(f"{type(e).__name__}: {e}")
    finally:
        save_raw(hc, a.save_raw)


if __name__ == "__main__":
    main()
