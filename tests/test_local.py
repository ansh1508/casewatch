"""Running on your own computer: file watchlist, hearing reminders, and the watch/check CLI."""
import json
import sys
from datetime import date

import pytest

from casewatch import __main__ as cli
from casewatch.handlers import checker
from casewatch.store import FileStore

HC_CNR = "UKHC010000012024"
REF = {"state_code": "15", "court_code": "1", "court_complex_code": "1", "case_no": "202200000012024"}


def test_file_store_round_trip(tmp_path):
    s = FileStore(tmp_path / "w.json")
    s.add(HC_CNR, REF)
    s.save_state(HC_CNR, {"case_stage": "X"})
    s.add(HC_CNR)  # re-adding keeps ref and state
    [item] = s.all()
    assert item["ref"] == REF and item["last_state"] == {"case_stage": "X"} and item["checked_at"]
    assert s.remove(HC_CNR) and not s.remove(HC_CNR)
    s.save_state(HC_CNR, {"x": 1})  # removed mid-run: not brought back
    assert s.all() == []


def test_reminder_text():
    st = {"next_hearing_date": "09-12-2026", "case_stage": "ADMISSION"}
    assert checker.reminder("C", st, date(2026, 12, 8), 1) == "Case C: hearing tomorrow (09-12-2026)\nStage: ADMISSION"
    assert "today" in checker.reminder("C", st, date(2026, 12, 9), 1)
    assert checker.reminder("C", st, date(2026, 12, 6), 1) is None  # too early
    assert checker.reminder("C", st, date(2026, 12, 10), 1) is None  # already past
    assert checker.reminder("C", {"next_hearing_date": None}, date(2026, 12, 8), 1) is None


class Fixed:
    def __init__(self, state):
        self.state = state

    def lookup_case(self, cnr, ref=None):
        return self.state


def test_reminder_sent_once_per_hearing_date(tmp_path):
    s = FileStore(tmp_path / "w.json")
    s.add("ABCD010000012024")
    sent = []
    run = lambda st: checker.handler({}, None, adapter=Fixed(st), store=s, notify=sent.append,
                                     pace_s=0, today=date(2026, 12, 8), remind_days=1)
    st = {"next_hearing_date": "09-12-2026"}
    assert run(st)["reminded"] == 1
    assert run(st)["reminded"] == 0  # same date: no repeat
    assert run({"next_hearing_date": "08-12-2026"})["reminded"] == 1  # new date: remind again
    assert sent[0].startswith("Case ABCD010000012024: hearing tomorrow")
    assert sent[1].startswith("Case ABCD010000012024 changed")


def test_failed_reminder_is_retried(tmp_path):
    s = FileStore(tmp_path / "w.json")
    s.add("ABCD010000012024")

    def boom(text):
        raise RuntimeError("telegram down")

    st = {"next_hearing_date": "09-12-2026"}
    counts = checker.handler({}, None, adapter=Fixed(st), store=s, notify=boom, pace_s=0, today=date(2026, 12, 8))
    assert counts["failed"] == 1 and "reminded" not in s.all()[0]


def run_cli(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["casewatch", *args])
    cli.main()


def test_cli_watch_and_check_in_sandbox(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CASEWATCH_WATCHLIST", str(tmp_path / "w.json"))
    monkeypatch.delenv("HC_POLLING", raising=False)
    monkeypatch.delenv("CASEWATCH_TELEGRAM_TOKEN", raising=False)
    with pytest.raises(SystemExit, match="need --ref"):
        run_cli(monkeypatch, "watch", "add", HC_CNR)
    with pytest.raises(SystemExit, match="digit strings"):
        run_cli(monkeypatch, "watch", "add", HC_CNR, "--ref", json.dumps(dict(REF, case_no="1; x")))
    run_cli(monkeypatch, "watch", "add", HC_CNR.lower(), "--ref", json.dumps(REF))

    run_cli(monkeypatch, "check", "--mode", "sandbox")
    assert "add --hc-polling" in capsys.readouterr().out
    run_cli(monkeypatch, "check", "--mode", "sandbox", "--hc-polling")
    run_cli(monkeypatch, "watch", "list")
    assert "stage: ORDERS ON APPLICATIONS -22" in capsys.readouterr().out

    with pytest.raises(SystemExit, match="at least 60"):
        run_cli(monkeypatch, "check", "--every", "5")
    run_cli(monkeypatch, "watch", "remove", HC_CNR)
    assert FileStore().all() == []
