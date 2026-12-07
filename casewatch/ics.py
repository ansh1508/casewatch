"""Court dates -> iCalendar (RFC 5545) all-day events, from saved case state. Never calls a portal.

Names of parties are left out on purpose: calendars get shared and synced to phones.
"""
import re
from datetime import datetime, timezone

DATE = re.compile(r"^(\d{2})-(\d{2})-(\d{4})$")  # portal format dd-mm-yyyy


def ymd(text):
    m = DATE.match(text or "")
    if not m:
        return None
    try:
        return datetime(int(m[3]), int(m[2]), int(m[1])).strftime("%Y%m%d")
    except ValueError:  # e.g. 31-02-2026
        return None


def court_dates(state):
    """{YYYYMMDD: description} from the hearing history and next_hearing_date."""
    found = {}
    for h in state.get("hearings") or []:
        for col, label in (("hearing_date", "hearing"), ("business_date", "business on date")):
            d = ymd(h.get(col))
            if d:
                found.setdefault(d, f"{h.get('purpose') or 'listed'} ({label})")
    d = ymd(state.get("next_hearing_date"))
    if d:
        found[d] = f"Next hearing: {state.get('case_stage') or ''}".strip()
    return found


def esc(text):
    return re.sub(r"([,;\\])", r"\\\1", str(text)).replace("\n", "\\n")


def fold(line):
    """Lines over 75 octets continue on the next line after a space (RFC 5545 3.1)."""
    out, cur = [], ""
    for ch in line:
        if len((cur + ch).encode("utf-8")) > (75 if not out else 74):
            out.append(cur)
            cur = ""
        cur += ch
    return "\r\n ".join(out + [cur])


def to_ics(cases: dict, now=None) -> str:
    """cases = {cnr: saved state}."""
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//CaseWatch//EN", "CALSCALE:GREGORIAN"]
    for cnr, state in sorted(cases.items()):
        label = state.get("registration_number") or cnr
        for day, what in sorted(court_dates(state).items()):
            lines += [
                "BEGIN:VEVENT", f"UID:{cnr}-{day}@casewatch", f"DTSTAMP:{stamp}", f"DTSTART;VALUE=DATE:{day}",
                f"SUMMARY:{esc('Court date: ' + label)}", f"DESCRIPTION:{esc(cnr + ': ' + what)}", "END:VEVENT",
            ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(fold(x) for x in lines) + "\r\n"
