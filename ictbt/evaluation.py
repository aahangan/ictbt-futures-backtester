"""Prop-firm evaluation simulator: would this strategy's trades pass an evaluation, and at what cost?

Rules modelled (a typical $50K futures evaluation; check your firm's current terms):
  * pass  = profit >= target at a day's close, after >= min_days trading days, and (if set) the best
            day is <= consistency_pct of total profit. If consistency fails, the attempt keeps going.
  * bust  = balance at or below the trailing floor at any trade exit. The floor is
            (highest end-of-day balance - max_drawdown), optionally capped at `floor_lock`.
  * daily loss limit (optional, soft): once the day is down that much, the rest of the day is skipped.

Trades are taken from a backtest run, grouped by trading day (days without trades count too).
Two estimates:
  * bootstrap: resample whole days at random, many times -> pass/bust/timeout rates
  * walk-forward: start an attempt on every historical day and play the real sequence forward
"""
from dataclasses import dataclass
from typing import List, Optional

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class EvalRules:
    start: float = 50_000.0
    profit_target: float = 3_000.0
    max_drawdown: float = 2_000.0          # end-of-day trailing
    floor_lock: Optional[float] = None     # floor stops trailing here (e.g. 50_000); None = keeps trailing
    daily_loss_limit: Optional[float] = None
    consistency_pct: Optional[float] = 0.5  # best day <= 50% of total profit to pass; None = no rule
    min_days: int = 1
    max_days: int = 250                    # give up after a year of trading days ("timeout")
    fee: Optional[float] = None            # evaluation price, to express results in $ per pass


def days_from_result(res) -> List[List[float]]:
    """Per trading day, the P&L of each trade in order. Includes days with no trades."""
    tr = res.trades
    days = list(res.equity.index)
    by_day = {d: [] for d in days}
    for _, t in tr.iterrows():
        by_day.setdefault(pd.Timestamp(t["day"]), []).append(float(t["pnl"]))
    return [by_day[d] for d in sorted(by_day)]


def attempt(day_seq, rules: EvalRules):
    """Play one evaluation. Returns (outcome, trading_days_used)."""
    bal, peak = rules.start, rules.start
    floor = peak - rules.max_drawdown
    best_day, traded_days = 0.0, 0
    for n, trades in enumerate(day_seq, 1):
        day_pnl = 0.0
        for pnl in trades:
            if rules.daily_loss_limit is not None and day_pnl <= -rules.daily_loss_limit:
                break
            bal += pnl
            day_pnl += pnl
            if bal <= floor:
                return "bust", n
        if trades:
            traded_days += 1
        best_day = max(best_day, day_pnl)
        peak = max(peak, bal)
        floor = peak - rules.max_drawdown
        if rules.floor_lock is not None:
            floor = min(floor, rules.floor_lock)
        profit = bal - rules.start
        if profit >= rules.profit_target and traded_days >= rules.min_days and \
                (rules.consistency_pct is None or best_day <= rules.consistency_pct * profit):
            return "pass", n
        if n >= rules.max_days:
            return "timeout", n
    return "unfinished", len(day_seq)


def bootstrap(days: List[List[float]], rules: EvalRules, n_sims: int = 10_000, seed: int = 0) -> dict:
    rng = np.random.default_rng(seed)
    outcomes, lengths = [], []
    for _ in range(n_sims):
        seq = (days[i] for i in rng.integers(0, len(days), rules.max_days))
        o, n = attempt(seq, rules)
        outcomes.append(o)
        lengths.append(n)
    return _summary(outcomes, lengths, rules)


def walk_forward(days: List[List[float]], rules: EvalRules) -> dict:
    outcomes, lengths = [], []
    for s in range(len(days)):
        o, n = attempt(days[s:], rules)
        outcomes.append(o)
        lengths.append(n)
    return _summary(outcomes, lengths, rules)


def _summary(outcomes, lengths, rules) -> dict:
    o = np.array(outcomes)
    n = np.array(lengths)
    p = float((o == "pass").mean())
    out = dict(attempts=len(o), pass_rate=p, bust_rate=float((o == "bust").mean()),
               timeout_rate=float((o == "timeout").mean()), unfinished_rate=float((o == "unfinished").mean()),
               median_days_to_pass=float(np.median(n[o == "pass"])) if p > 0 else float("nan"),
               median_days_to_bust=float(np.median(n[o == "bust"])) if (o == "bust").any() else float("nan"),
               attempts_per_pass=1 / p if p > 0 else float("inf"))
    if rules.fee is not None:
        out["fee_per_pass"] = rules.fee / p if p > 0 else float("inf")
    return out


def zero_edge_pass_rate(rules: EvalRules, step: float = 200.0, n_sims: int = 10_000, seed: int = 1) -> float:
    """Benchmark: pass rate of a strategy with no edge that wins or loses `step` dollars a day.
    With a fixed floor this is drawdown / (drawdown + target) (40% for 3,000 / 2,000). A trailing
    floor gives back part of every run-up, so the real benchmark is lower -- hence the simulation."""
    return bootstrap([[step], [-step]], rules, n_sims, seed)["pass_rate"]
