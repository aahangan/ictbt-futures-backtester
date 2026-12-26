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
        self.lines, self.working, self.lock = [], {}, threading.RLock()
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
                self._work(parts)
                if parts[0] == "PLACE" and parts[5] == "MARKET" and self.fill:
                    qty = int(parts[4]) * (1 if parts[3] == "BUY" else -1)
                    self.state.update(position=self.state["position"] + qty, avg_price=self.price)
                elif parts[0] == "CLOSEPOSITION":
                    self.state.update(position=0, avg_price=0.0)
            self.write()
            time.sleep(0.02)

    def _work(self, p):
        """Keep resting stop/limit orders, as NinjaTrader would."""
        with self.lock:
            if p[0] == "PLACE" and p[5] != "MARKET":
                self.working[p[10]] = dict(sign=1 if p[3] == "BUY" else -1, qty=int(p[4]), type=p[5],
                                           price=float(p[6] or p[7]), oco=p[9])
            elif p[0] == "CHANGE":
                self.working[p[10]].update(qty=int(p[4]), price=float(p[7]))        # KeyError: order isn't working
            elif p[0] == "CLOSEPOSITION":
                self.working.clear()

    def settle(self):
        """Wait until every order file has been executed."""
        time.sleep(0.1)
        assert self.t.is_alive() and not list((self.base / "incoming").glob("oif*.txt"))

    def trade_to(self, price):
        """Move the market to `price`, filling resting orders (OCO partners are cancelled)."""
        with self.lock:
            for k in list(self.working):
                w = self.working.get(k)
                if w is None:
                    continue
                up = (w["sign"] > 0) == (w["type"] == "STOPMARKET")      # buy stops and sell limits fill on the way up
                if (price >= w["price"]) if up else (price <= w["price"]):
                    self.working = {i: x for i, x in self.working.items() if x["oco"] != w["oco"]}
                    st = self.state
                    st["cash_value"] += (w["price"] - st["avg_price"]) * -w["sign"] * w["qty"] * 2
                    st["position"] += w["sign"] * w["qty"]
        time.sleep(0.05)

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


def _half_off():
    from bot.shadows import SHADOWS
    from ictbt import Config
    return Config.evaluation_fast().with_(**SHADOWS["half_off_1r"][1])


@pytest.mark.parametrize("d", [1, -1], ids=["long", "short"])
def test_half_off_protects_every_contract_then_banks_half_and_trails_the_rest(nt, d):
    """Entry 21,000, 1R = 50 points, 5 contracts: 2 off at +1R, 3 run with the trailing stop."""
    at = lambda pts: 21_000.0 + d * pts
    bar = lambda ts, best, worst: b.on_bar(ts, at(0), max(at(best), at(worst)), min(at(best), at(worst)), at(best))
    b = _broker(nt.base, cfg=_half_off())
    b.place_bracket(d, 5, at(-50), at(200))
    nt.settle()
    w = {k[-2:].lstrip("0123456789"): v for k, v in nt.working.items()}
    assert {k: (v["qty"], v["type"], v["price"]) for k, v in w.items()} == {
        "SP": (2, "STOPMARKET", at(-50)), "S": (3, "STOPMARKET", at(-50)),
        "TP": (2, "LIMIT", at(50)), "T": (3, "LIMIT", at(200))}
    assert w["SP"]["oco"] == w["TP"]["oco"] != w["S"]["oco"] == w["T"]["oco"]
    nt.trade_to(at(60))                                       # partial fills; its own stop is cancelled
    assert b.position() == 3 * d and len(nt.working) == 2
    bar("t1", 60, 0)
    nt.settle()
    change = [l.split(";") for l in nt.lines if l.startswith("CHANGE")]
    assert [(c[4], c[7], c[10][-1]) for c in change] == [("3", f"{at(10):.2f}", "S")]     # only the runner's stop
    nt.trade_to(at(10))                                       # trailed out
    bar("t2", 10, 10)
    assert b.position() == 0 and not nt.working
    t = b.closed_trades()[0]
    assert t["pnl"] == pytest.approx(2 * 50 * 2 + 3 * 10 * 2) and t["partial_qty"] == 2


def test_half_off_full_stop_closes_every_contract(nt):
    b = _broker(nt.base, cfg=_half_off())
    b.place_bracket(1, 5, 20_950.0, 21_200.0)
    nt.settle()
    nt.trade_to(20_950.0)
    b.on_bar("t1", 21_000, 21_000, 20_950, 20_950)
    assert b.position() == 0 and not nt.working
    assert b.closed_trades()[0]["pnl"] == pytest.approx(-5 * 50 * 2)


def test_half_off_moves_both_stops_while_the_partial_is_unfilled(nt):
    b = _broker(nt.base, cfg=_half_off())
    b.place_bracket(1, 5, 20_950.0, 21_200.0)
    nt.settle()
    b.on_bar("t1", 21_000, 21_050, 21_000, 21_040)            # touched +1R, but the limit didn't fill
    nt.settle()
    stops = {k[-2:]: (v["qty"], v["price"]) for k, v in nt.working.items() if v["type"] == "STOPMARKET"}
    assert sorted(stops.values()) == [(2, 21_000.0), (3, 21_000.0)]
    nt.state["position"] = 4                                  # 1 of the 2 partial contracts fills
    time.sleep(0.05)
    b.on_bar("t2", 21_040, 21_060, 21_030, 21_050)
    nt.settle()
    assert sorted(v["qty"] for v in nt.working.values() if v["type"] == "STOPMARKET") == [1, 3]


def test_half_off_with_one_contract_or_a_near_target_uses_one_bracket(nt):
    b = _broker(nt.base, cfg=_half_off())
    b.place_bracket(1, 1, 20_950.0, 21_200.0)
    nt.settle()
    assert len(nt.working) == 2
    b.flatten("time")
    b.place_bracket(1, 4, 20_950.0, 21_050.0)                 # full target is at +1R already
    nt.settle()
    assert sorted(v["qty"] for v in nt.working.values()) == [4, 4]


def test_variant_is_refused_in_paper_mode():
    p = subprocess.run([sys.executable, str(ROOT / "run_bot.py"), "--variant", "half_off_1r"],
                       capture_output=True, text=True, cwd=ROOT, input="")
    assert p.returncode != 0 and "mix with the main" in p.stderr
