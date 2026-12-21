"""The trading loop. On every newly completed 5m bar:

  1. kill switch / daily loss limit / stale data checks
  2. let the broker process the bar (paper fills), or flatten at 15:55
  3. if flat and allowed, run the *backtest engine* on the trailing window with live=True and
     act on the order it would send at the next open

Step 3 is the point: the bot has no strategy logic of its own. The engine is proven causal by the
truncation tests, so "backtest truncated at now" is exactly the live decision.
"""
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional

import pandas as pd

from ictbt.config import Config
from ictbt.engine import DayRisk, run
from ictbt.features import trading_day

BAR = pd.Timedelta("5min")


def _mins(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


@dataclass(frozen=True)
class BotConfig:
    lookback_days: int = 60                # trailing 5m window handed to the engine: all Yahoo provides. Old unswept
                                           # swings stay targets, so a shorter window can miss trades the backtest takes
    htf_lookback_days: int = 120
    max_daily_loss_pct: float = 0.02       # hard stop for the day, on top of the 2-trade rules; never set below
                                           # 1.75x the first trade's risk, so a loss still allows the half-size trade 2
    max_contracts: int = 10                # absolute cap, whatever the sizing says
    stale_after_bars: int = 3              # live only: skip if the newest bar is older than this
    kill_file: str = "KILL"                # create this file to flatten and stop
    log_dir: str = "bot_logs"


class TradingBot:
    def __init__(self, broker, cfg: Config = Config(), bcfg: BotConfig = BotConfig(), check_stale=False):
        self.broker, self.cfg, self.bcfg = broker, cfg, bcfg
        self.check_stale = check_stale
        self.last_bar: Optional[pd.Timestamp] = None
        self.halted = False
        self.day = None
        self.day_start_equity = broker.equity()
        self.n_closed_at_day_start = 0
        Path(bcfg.log_dir).mkdir(exist_ok=True)
        self._log_path = Path(bcfg.log_dir) / "journal.jsonl"

    # ---------- logging ----------
    def log(self, event, **kw):
        rec = dict(event=event, **{k: (str(v) if isinstance(v, pd.Timestamp) else v) for k, v in kw.items()})
        with open(self._log_path, "a") as f:
            f.write(json.dumps(rec, default=str) + "\n")
        return rec

    # ---------- risk ----------
    def _today_trades(self):
        return self.broker.closed_trades()[self.n_closed_at_day_start:]

    def _day_risk(self) -> DayRisk:
        r = DayRisk(self.cfg)
        r.results = [t["pnl"] for t in self._today_trades()]
        return r

    def daily_loss_limit(self) -> float:
        """Safety net beyond the strategy's own worst day (a full loss, then a half-size loss = 1.5x risk,
        plus slippage). With fixed-dollar risk ($2,000 on $50K) 2% of equity would block every trade 2."""
        first_risk = DayRisk(self.cfg).risk_budget(self.day_start_equity)
        return max(self.bcfg.max_daily_loss_pct * self.day_start_equity, 1.75 * first_risk)

    def _roll_day(self, ts):
        d = trading_day(pd.DatetimeIndex([ts]))[0]
        if d != self.day:
            self.day = d
            self.day_start_equity = self.broker.equity()
            self.n_closed_at_day_start = len(self.broker.closed_trades())
            self.halted = False
            self.log("new_day", day=pd.Timestamp(d), equity=self.day_start_equity)

    # ---------- main step ----------
    def on_bars(self, nq: pd.DataFrame, es: pd.DataFrame, htf: pd.DataFrame, now: Optional[pd.Timestamp] = None):
        """Process every completed bar not seen yet. Returns the order placed this call, if any."""
        if self.last_bar is None:
            # cold start: don't replay history through the broker -- unless the saved account has an open
            # position or order, whose stop, target and 15:55 exit must see every bar since it was last updated
            resume = getattr(self.broker, "resume_after", lambda: None)()
            new = nq.index[nq.index > resume] if resume is not None else nq.index[-1:]
            if resume is not None:
                self.log("resume", after=resume, bars=len(new))
        else:
            new = nq.index[nq.index > self.last_bar]
        placed = None
        for ts in new:
            placed = self._step(ts, nq, es, htf, now) or placed
        return placed

    def _step(self, ts, nq, es, htf, now):
        self.last_bar = ts
        self._roll_day(ts)
        o, h, l, c = nq.loc[ts, ["open", "high", "low", "close"]]
        m = ts.hour * 60 + ts.minute
        slip = self.cfg.slippage_ticks_market * self.cfg.instrument.tick

        if Path(self.bcfg.kill_file).exists():
            if self.broker.position():
                self.broker.flatten("kill_switch", ts, c - (1 if self.broker.position() > 0 else -1) * slip)
            self.log("kill_switch", ts=ts)
            raise SystemExit(f"kill file '{self.bcfg.kill_file}' found -- flattened and stopped")

        # 2. broker processes this bar (engine order: fill at open, then time exit or stop/target)
        n_before = len(self.broker.closed_trades())
        if m >= _mins(self.cfg.flat_time) and self.broker.position():
            pos = self.broker.position()
            self.broker.flatten("time", ts, o - (1 if pos > 0 else -1) * slip)
        else:
            self.broker.on_bar(ts, o, h, l, c)
        for t in self.broker.closed_trades()[n_before:]:
            self.log("exit", **t)

        day_pnl = self.broker.equity() - self.day_start_equity
        if not self.halted and day_pnl <= -self.daily_loss_limit():
            self.halted = True
            self.log("daily_loss_limit", ts=ts, day_pnl=day_pnl)

        # 3. new signal?
        if self.halted or self.broker.position() or self.broker.has_pending():
            return None
        nxt = ts + BAR
        if not self.cfg.in_window(nxt.hour * 60 + nxt.minute) or not self._day_risk().can_trade():
            return None
        if self.check_stale and now is not None and now - (ts + BAR) > self.bcfg.stale_after_bars * BAR:
            self.log("stale_data", ts=ts, now=now)
            return None

        lo = ts - pd.Timedelta(days=self.bcfg.lookback_days)
        win = (nq.index > lo) & (nq.index <= ts)
        htf_win = htf[(htf.index > ts - pd.Timedelta(days=self.bcfg.htf_lookback_days)) & (htf.index + pd.Timedelta("1h") <= ts + BAR)]
        res = run(nq[win], es[win], self.cfg, htf_win, live=True)
        sig = res.pending
        if sig is None:
            return None

        # size from the *real* account and the bot's own daily record
        risk_usd = self._day_risk().risk_budget(self.broker.equity())
        inst = self.cfg.instrument
        dist = (c - sig["stop"]) * sig["dir"]
        per_contract = (dist + slip) * inst.point_value + inst.commission_rt
        qty = min(int(risk_usd // per_contract), self.bcfg.max_contracts)
        if qty < 1:
            self.log("skip_size_zero", ts=ts, **sig)
            return None
        meta = dict(signal_time=ts, trigger=sig["trigger"], confluence=sig["confluence"], mode=sig["mode"],
                    target_name=sig["target_name"], risk_usd=qty * per_contract)
        self.broker.place_bracket(sig["dir"], qty, sig["stop"], sig["target"], meta)
        # the exact bars the decision used, so a later mismatch with the backtest (e.g. Yahoo revising
        # a bar after the fact) can be diagnosed from the journal alone
        recent = {name: df.loc[ts - 2 * BAR:ts, ["open", "high", "low", "close"]].round(2).values.tolist()
                  for name, df in (("nq_bars", nq), ("es_bars", es))}
        return self.log("order", ts=ts, direction=sig["dir"], qty=qty, stop=sig["stop"], target=sig["target"],
                        **meta, **recent)
