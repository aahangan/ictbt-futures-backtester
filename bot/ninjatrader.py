"""NinjaTrader 8 bridge: bars and account state from the IctbtBridge indicator, orders through
NinjaTrader's Automated Trading Interface (ATI) order instruction files ("OIF").

    Documents/NinjaTrader 8/ictbt/NQ_5m.csv ...      <- written by ninjatrader/IctbtBridge.cs
    Documents/NinjaTrader 8/ictbt/account_state.json <- balance, position, heartbeat
    Documents/NinjaTrader 8/incoming/oif*.txt        -> one order command per file, executed by NinjaTrader

Requires Tools > Options > Automated trading interface > "Enable" in NinjaTrader.
STATUS: tested against a simulated NinjaTrader folder (tests/test_ninjatrader.py); not yet against a
real NinjaTrader install. Verify on the Sim101 account first (docs/NINJATRADER.md).
"""
import itertools
import json
import os
import time
from datetime import date, timedelta
from pathlib import Path
from typing import List, Optional

import pandas as pd

from ictbt.engine import partial_exit, trailed_stop

NY = "America/New_York"
_seq = itertools.count()


def default_nt_dir() -> Path:
    return Path(os.environ.get("NT_DIR", Path.home() / "Documents" / "NinjaTrader 8"))


def front_month(root: str, on: Optional[date] = None) -> str:
    """NinjaTrader name of the front quarterly equity-index contract, e.g. 'MNQ 03-27'.
    Rolls 8 days before expiry (the third Friday of Mar/Jun/Sep/Dec), as CME volume does."""
    on = on or pd.Timestamp.now(tz=NY).date()
    for year in (on.year, on.year + 1):
        for month in (3, 6, 9, 12):
            first = date(year, month, 1)
            expiry = first + timedelta(days=(4 - first.weekday()) % 7 + 14)   # third Friday
            if on < expiry - timedelta(days=8):
                return f"{root} {month:02d}-{year % 100:02d}"
    raise AssertionError("unreachable")


class NinjaTraderFeed:
    """Completed bars exported by the IctbtBridge indicator."""

    def __init__(self, nt_dir: Optional[Path] = None):
        self.dir = Path(nt_dir or default_nt_dir()) / "ictbt"

    def _read(self, name: str, minutes: int, now: pd.Timestamp) -> pd.DataFrame:
        p = self.dir / name
        if not p.exists():
            raise FileNotFoundError(f"{p} not found -- is the IctbtBridge indicator running on a chart?")
        df = pd.read_csv(p)
        if df.empty:
            return df.set_index(pd.DatetimeIndex([], name="ts"))
        ts = pd.to_datetime(df.pop("ts"), utc=True).dt.tz_convert(NY).dt.tz_localize(None)
        df.index = pd.DatetimeIndex(ts, name="ts")
        df = df[~df.index.duplicated(keep="last")].sort_index().astype(float)
        return df[df.index + pd.Timedelta(minutes=minutes) <= now]

    def bars(self, now: pd.Timestamp):
        nq, es = self._read("NQ_5m.csv", 5, now), self._read("ES_5m.csv", 5, now)
        idx = nq.index.intersection(es.index)
        return nq.loc[idx], es.loc[idx], self._read("NQ_1h.csv", 60, now)


class NinjaTraderBroker:
    """Same interface as PaperBroker. Entry = market order; once NinjaTrader reports the fill, a stop and a
    target are placed as one OCO pair. Exits are then managed by NinjaTrader, not by this process.

    With a partial take profit (cfg.partial_r) the position is split into two OCO pairs, each with its own stop:
    one takes profit at the partial price, the other at the full target. Every contract has a working stop from
    the start, and filling the partial needs no action from this process."""

    def __init__(self, account: str, instrument: str, nt_dir: Optional[Path] = None,
                 fill_timeout_s: float = 15.0, stale_after_s: float = 30.0, poll_s: float = 0.25, cfg=None):
        self.cfg = cfg                                 # strategy config: used for the trailing-stop rule
        self.account, self.instrument = account, instrument
        base = Path(nt_dir or default_nt_dir())
        self.incoming, self.state_path = base / "incoming", base / "ictbt" / "account_state.json"
        self.fill_timeout_s, self.stale_after_s, self.poll_s = fill_timeout_s, stale_after_s, poll_s
        self._closed: List[dict] = []
        self._open: Optional[dict] = None
        self.sent: List[str] = []                      # every OIF line written, for the journal / tests

    # ---------- account state ----------
    def state(self) -> dict:
        if not self.state_path.exists():
            raise RuntimeError(f"{self.state_path} missing -- add the IctbtBridge indicator to a chart")
        for attempt in range(20):            # the bridge may be mid-rewrite (or hold a Windows file lock)
            try:
                st = json.loads(self.state_path.read_text())
                break
            except (json.JSONDecodeError, OSError):
                if attempt == 19:
                    raise
                time.sleep(0.05)
        age = (pd.Timestamp.now(tz="UTC") - pd.Timestamp(st["updated_utc"])).total_seconds()
        if age > self.stale_after_s:
            raise RuntimeError(f"NinjaTrader account state is {age:.0f}s old -- is NinjaTrader running and connected?")
        if st.get("account") != self.account or st.get("instrument") != self.instrument:
            raise RuntimeError(f"bridge reports {st.get('account')}/{st.get('instrument')}, "
                               f"bot expects {self.account}/{self.instrument} -- fix the indicator settings")
        return st

    def equity(self) -> float:
        return float(self.state()["cash_value"])

    def position(self) -> int:
        return int(self.state()["position"])

    def has_pending(self) -> bool:
        return False

    def closed_trades(self) -> List[dict]:
        return list(self._closed)

    # ---------- orders ----------
    def _send(self, *fields):
        line = ";".join("" if f is None else (f"{f:.2f}" if isinstance(f, float) else str(f)) for f in fields)
        self.incoming.mkdir(parents=True, exist_ok=True)
        name = f"oif{time.time_ns()}_{next(_seq)}.txt"
        tmp = self.incoming.parent / f".{name}.tmp"          # write outside 'incoming', then move in atomically
        tmp.write_text(line + "\n")
        os.replace(tmp, self.incoming / name)
        self.sent.append(line)
        return line

    def _place(self, action, qty, order_type, limit=None, stop=None, oco=None, order_id=None):
        # PLACE;ACCOUNT;INSTRUMENT;ACTION;QTY;ORDER TYPE;LIMIT;STOP;TIF;OCO ID;ORDER ID;STRATEGY;STRATEGY ID
        return self._send("PLACE", self.account, self.instrument, action, int(qty), order_type,
                          limit, stop, "GTC", oco, order_id, None, None)

    def place_bracket(self, direction, qty, stop, target, meta=None):
        st = self.state()
        before, eq = int(st["position"]), float(st["cash_value"])
        if before != 0:
            raise RuntimeError(f"refusing to enter: account already holds {before} {self.instrument}")
        side, exit_side = ("BUY", "SELL") if direction > 0 else ("SELL", "BUY")
        tag = f"ictbt{time.time_ns()}"
        self._place(side, qty, "MARKET", order_id=f"{tag}E")

        deadline = time.time() + self.fill_timeout_s
        while time.time() < deadline:
            st = self.state()
            if int(st["position"]) == direction * qty:
                break
            time.sleep(self.poll_s)
        else:
            # never leave a half-built bracket: close whatever did fill and cancel the entry
            self._send("CANCEL", None, None, None, None, None, None, None, None, None, f"{tag}E", None, None)
            self._send("CLOSEPOSITION", self.account, self.instrument, "GTC")
            raise RuntimeError(f"entry not filled within {self.fill_timeout_s:.0f}s -- cancelled and flattened")

        entry = float(st["avg_price"])
        pq, partial_price = (0, None) if self.cfg is None else \
            partial_exit(direction, qty, entry, float(stop), float(target), self.cfg)
        # (order-id suffix, contracts, take-profit price): one OCO pair each. All stops go in before any target.
        legs = ([("P", pq, partial_price)] if pq else []) + [("", qty - pq, float(target))]
        for leg, n, _ in legs:
            self._place(exit_side, n, "STOPMARKET", stop=float(stop), oco=f"{tag}OCO{leg}", order_id=f"{tag}S{leg}")
        for leg, n, limit in legs:
            self._place(exit_side, n, "LIMIT", limit=limit, oco=f"{tag}OCO{leg}", order_id=f"{tag}T{leg}")
        self._open = dict(direction=direction, qty=qty, entry=entry, stop=float(stop), target=target,
                          equity_at_entry=eq, **(meta or {}))
        if pq:
            self._open.update(partial_target=partial_price, partial_qty=0)     # partial_qty: closed so far
        self._trail = dict(tag=tag, init_stop=float(stop), best=entry, partial=pq)
        return self._open

    def flatten(self, reason, ts=None, price=None):
        # CLOSEPOSITION also cancels the account's working orders in this instrument (the bracket)
        self._send("CLOSEPOSITION", self.account, self.instrument, "GTC")
        deadline = time.time() + self.fill_timeout_s
        while time.time() < deadline and self.position() != 0:
            time.sleep(self.poll_s)
        self._record_close(ts, reason)

    def on_bar(self, ts, o, h, l, c):
        if not self._open:
            return
        op, tr, d = self._open, self._trail, self._open["direction"]
        held = abs(self.position())
        if held == 0:
            self._record_close(ts, "bracket")
            return
        rest = op["qty"] - tr["partial"]
        if tr["partial"]:
            op["partial_qty"] = min(tr["partial"], op["qty"] - held)
        if self.cfg is None:
            return
        tr["best"] = max(tr["best"], h) if d > 0 else min(tr["best"], l)
        new = trailed_stop(d, op["entry"], tr["init_stop"], op["stop"], tr["best"], self.cfg)
        if new != op["stop"]:
            # move the working stops, sized to what is still held: a stop must never exceed the position
            for leg, n in (("P", max(held - rest, 0)), ("", min(held, rest))):
                if n:
                    # CHANGE;;;;QTY;;LIMIT;STOP;;;ORDER ID;;  (NinjaTrader ATI)
                    self._send("CHANGE", None, None, None, n, None, None, float(new), None, None,
                               f"{tr['tag']}S{leg}", None, None)
            op["stop"] = new

    def _record_close(self, ts, reason):
        if not self._open:
            return
        o, self._open = self._open, None
        self._closed.append(dict(exit_time=ts, exit_reason=reason, pnl=self.equity() - o["equity_at_entry"], **o))
