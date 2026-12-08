import json
import subprocess
import sys
import threading
import time
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from bot.ninjatrader import NinjaTraderBroker, NinjaTraderFeed, front_month

ROOT = Path(__file__).resolve().parent.parent
ACCT, INSTR = "Sim101", "MNQ 03-27"


class FakeNinjaTrader:
    """Plays NinjaTrader's part: executes OIF files from incoming/ and keeps account_state.json fresh."""

    def __init__(self, base: Path, fill=True, cash=50_000.0, price=21_000.0):
        self.base, self.fill, self.price = base, fill, price
        self.state = dict(account=ACCT, instrument=INSTR, cash_value=cash, net_liquidation=cash, realized_pnl=0.0,
                          position=0, avg_price=0.0)
        self.lines = []
        (base / "incoming").mkdir(parents=True)
        (base / "ictbt").mkdir()
        self.write()
        self._stop = False
        self.t = threading.Thread(target=self._run, daemon=True)
        self.t.start()

    def write(self):
        st = dict(self.state, updated_utc=pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%dT%H:%M:%SZ"))
        (self.base / "ictbt" / "account_state.json").write_text(json.dumps(st))

    def _run(self):
        while not self._stop:
            for f in sorted((self.base / "incoming").glob("oif*.txt")):
                line = f.read_text().strip()
                f.unlink()
                self.lines.append(line)
                parts = line.split(";")
                if parts[0] == "PLACE" and parts[5] == "MARKET" and self.fill:
                    qty = int(parts[4]) * (1 if parts[3] == "BUY" else -1)
                    self.state.update(position=self.state["position"] + qty, avg_price=self.price)
                elif parts[0] == "CLOSEPOSITION":
                    self.state.update(position=0, avg_price=0.0)
            self.write()
            time.sleep(0.02)

    def close(self):
        self._stop = True
        self.t.join()


@pytest.fixture
def nt(tmp_path):
    fake = FakeNinjaTrader(tmp_path)
    yield fake
    fake.close()


def _broker(base, **kw):
    return NinjaTraderBroker(ACCT, INSTR, nt_dir=base, poll_s=0.02, **kw)


def test_front_month_rolls_eight_days_before_expiry():
    # Dec 2026 expiry is Friday Dec 18 -> roll on Thursday Dec 10
    assert front_month("MNQ", date(2026, 11, 30)) == "MNQ 12-26"
    assert front_month("MNQ", date(2026, 12, 9)) == "MNQ 12-26"
    assert front_month("MNQ", date(2026, 12, 10)) == "MNQ 03-27"
    assert front_month("ES", date(2027, 3, 1)) == "ES 03-27"


def test_bracket_waits_for_fill_then_places_oco_stop_and_target(nt):
    b = _broker(nt.base)
    b.place_bracket(1, 3, 20_950.0, 21_100.0, dict(trigger="smt"))
    time.sleep(0.2)
    entry, stop, target = nt.lines
    assert entry.split(";")[:6] == ["PLACE", ACCT, INSTR, "BUY", "3", "MARKET"]
    s, t = stop.split(";"), target.split(";")
    assert s[3:8] == ["SELL", "3", "STOPMARKET", "", "20950.00"]
    assert t[3:7] == ["SELL", "3", "LIMIT", "21100.00"]
    assert s[9] == t[9] != ""                                  # same OCO id
    assert b.position() == 3


def test_short_bracket_sides(nt):
    b = _broker(nt.base)
    b.place_bracket(-1, 2, 21_050.0, 20_900.0)
    time.sleep(0.2)
    assert [l.split(";")[3] for l in nt.lines] == ["SELL", "BUY", "BUY"]
    assert b.position() == -2


def test_unfilled_entry_is_cancelled_and_flattened(tmp_path):
    fake = FakeNinjaTrader(tmp_path, fill=False)
    try:
        b = _broker(tmp_path, fill_timeout_s=0.3)
        with pytest.raises(RuntimeError, match="not filled"):
            b.place_bracket(1, 1, 20_950.0, 21_100.0)
        time.sleep(0.2)
        assert [l.split(";")[0] for l in fake.lines] == ["PLACE", "CANCEL", "CLOSEPOSITION"]
        assert not any("STOPMARKET" in l for l in fake.lines)
    finally:
        fake.close()


def test_refuses_to_enter_when_already_in_a_position(nt):
    nt.state["position"] = 1
    time.sleep(0.1)
    with pytest.raises(RuntimeError, match="already holds"):
        _broker(nt.base).place_bracket(1, 1, 20_950.0, 21_100.0)


def test_flatten_and_trade_record(nt):
    b = _broker(nt.base)
    b.place_bracket(1, 1, 20_950.0, 21_100.0)
    nt.state["cash_value"] += 300
    b.flatten("time", ts="t")
    assert b.position() == 0
    assert b.closed_trades()[0]["pnl"] == pytest.approx(300)
    assert nt.lines[-1].startswith("CLOSEPOSITION;Sim101;MNQ 03-27")


def test_stale_or_mismatched_bridge_is_refused(tmp_path):
    (tmp_path / "ictbt").mkdir()
    st = dict(account=ACCT, instrument=INSTR, cash_value=1, position=0, avg_price=0, updated_utc="2020-01-01T00:00:00Z")
    (tmp_path / "ictbt" / "account_state.json").write_text(json.dumps(st))
    with pytest.raises(RuntimeError, match="old"):
        _broker(tmp_path).equity()
    st.update(updated_utc=pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%dT%H:%M:%SZ"), account="Other")
    (tmp_path / "ictbt" / "account_state.json").write_text(json.dumps(st))
    with pytest.raises(RuntimeError, match="expects"):
        _broker(tmp_path).equity()


def test_feed_converts_utc_close_export_to_et_bar_open(tmp_path):
    d = tmp_path / "ictbt"
    d.mkdir()
    rows = "ts,open,high,low,close,volume\n2026-12-01T14:30:00Z,1,2,0.5,1.5,10\n2026-12-01T14:35:00Z,1,2,0.5,1.5,10\n"
    for f in ("NQ_5m.csv", "ES_5m.csv"):
        (d / f).write_text(rows)
    (d / "NQ_1h.csv").write_text("ts,open,high,low,close,volume\n")
    now = pd.Timestamp("2026-12-01 09:39")                     # second bar (09:35-09:40 ET) still forming
    nq, es, htf = NinjaTraderFeed(tmp_path).bars(now)
    assert list(nq.index) == [pd.Timestamp("2026-12-01 09:30")]
    assert len(es) == 1 and htf.empty


def test_prop_account_needs_explicit_permission():
    env = {"PATH": "/usr/bin:/bin", "HOME": str(Path.home())}
    p = subprocess.run([sys.executable, str(ROOT / "run_bot.py"), "--mode", "ninjatrader", "--account", "LUCID123"],
                       capture_output=True, text=True, env=env, cwd=ROOT, input="")
    assert p.returncode != 0 and "Refusing account 'LUCID123'" in (p.stdout + p.stderr)


def test_trailing_stop_sends_change_for_the_stop_order(nt):
    from ictbt import Config
    b = _broker(nt.base, cfg=Config.evaluation_fast())
    b.place_bracket(1, 2, 20_950.0, 21_200.0)                 # filled at 21,000 -> 1R = 50 points
    b.on_bar("t1", 21_000, 21_040, 20_990, 21_030)            # +0.8R: nothing
    b.on_bar("t2", 21_030, 21_060, 21_020, 21_050)            # +1.2R: stop to 21,010
    time.sleep(0.2)
    change = [l for l in nt.lines if l.startswith("CHANGE")]
    assert len(change) == 1
    f = change[0].split(";")
    assert f[4] == "2" and f[7] == "21010.00" and f[10].endswith("S")
