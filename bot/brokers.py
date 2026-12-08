"""Brokers the bot can trade through. All share one small interface:

    equity() -> float                       account value used for sizing
    position() -> int                       signed contracts (0 = flat)
    place_bracket(direction, qty, stop, target, meta)
    flatten(reason)
    on_bar(ts, o, h, l, c)                  called once per completed bar (paper uses it to simulate fills)
    closed_trades() -> list[dict]           realised trades, for daily risk accounting

PaperBroker applies exactly the backtest's fill rules, so paper results are comparable to REPORT.md.
"""
from dataclasses import dataclass, field
from typing import List, Optional

import pandas as pd

from ictbt.config import Config
from ictbt.engine import trailed_stop


@dataclass
class _Position:
    direction: int
    qty: int
    entry: float
    stop: float
    target: float
    entry_time: pd.Timestamp
    meta: dict = field(default_factory=dict)
    init_stop: float = 0.0
    best: float = 0.0


class PaperBroker:
    """Market entry at the next bar's open + slippage. Stop is a market order (slipped, gap-aware).
    Target is a limit that needs a 1-tick trade-through. Stop wins a same-bar tie."""

    def __init__(self, cfg: Config, equity: Optional[float] = None):
        self.cfg = cfg
        self._equity = equity if equity is not None else cfg.starting_equity
        self._pending: Optional[dict] = None
        self._pos: Optional[_Position] = None
        self._closed: List[dict] = []
        self.skipped_gaps = 0

    # --- interface ---
    def equity(self) -> float:
        return self._equity

    def position(self) -> int:
        if self._pos:
            return self._pos.direction * self._pos.qty
        return 0

    def has_pending(self) -> bool:
        return self._pending is not None

    def place_bracket(self, direction, qty, stop, target, meta=None):
        self._pending = dict(direction=direction, qty=qty, stop=stop, target=target, meta=meta or {})

    def cancel_pending(self):
        self._pending = None

    def flatten(self, reason, ts=None, price=None):
        """Close at `price` (already slipped by caller) -- used for time exits and the kill switch."""
        self._pending = None
        if self._pos and price is not None:
            self._close(ts, price, reason)

    def closed_trades(self) -> List[dict]:
        return list(self._closed)

    def on_bar(self, ts, o, h, l, c):
        tick = self.cfg.instrument.tick
        slip = self.cfg.slippage_ticks_market * tick
        if self._pending and not self._pos:
            p, self._pending = self._pending, None
            d = p["direction"]
            fill = o + d * slip
            if (fill - p["stop"]) * d <= 0 or (p["target"] - fill) * d <= 0:
                self.skipped_gaps += 1          # opened beyond stop or target: no trade, as in the backtest
            else:
                self._pos = _Position(d, p["qty"], fill, p["stop"], p["target"], ts, p["meta"], p["stop"], fill)
        if self._pos:
            pos, d = self._pos, self._pos.direction
            stop_hit = (l <= pos.stop) if d > 0 else (h >= pos.stop)
            tt = self.cfg.target_trade_through_ticks * tick
            tgt_hit = (h >= pos.target + tt) if d > 0 else (l <= pos.target - tt)
            if stop_hit and (not tgt_hit or self.cfg.same_bar_stop_first):
                px = min(pos.stop, o) if d > 0 else max(pos.stop, o)
                self._close(ts, px - d * slip, "stop" if pos.stop == pos.init_stop else "trail")
            elif tgt_hit:
                self._close(ts, max(pos.target, o) if d > 0 else min(pos.target, o), "target")
            if self._pos:                               # still open: trail the stop, exactly as the backtest does
                pos.best = max(pos.best, h) if d > 0 else min(pos.best, l)
                pos.stop = trailed_stop(d, pos.entry, pos.init_stop, pos.stop, pos.best, self.cfg)

    # --- internals ---
    def _close(self, ts, price, reason):
        pos, inst = self._pos, self.cfg.instrument
        pnl = (price - pos.entry) * pos.direction * inst.point_value * pos.qty - inst.commission_rt * pos.qty
        self._equity += pnl
        self._closed.append(dict(entry_time=pos.entry_time, exit_time=ts, direction=pos.direction, qty=pos.qty,
                                 entry=pos.entry, stop=pos.stop, target=pos.target, exit=price, pnl=pnl,
                                 exit_reason=reason, **pos.meta))
        self._pos = None
