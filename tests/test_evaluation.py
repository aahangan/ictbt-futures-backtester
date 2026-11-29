from pathlib import Path

import numpy as np
import pytest

from ictbt import Config, run
from ictbt.data import load_pair
from ictbt.engine import DayRisk
from ictbt.evaluation import EvalRules, attempt, bootstrap, zero_edge_pass_rate

DATA = Path(__file__).resolve().parent.parent / "data"
R = EvalRules(consistency_pct=None)


def test_pass_at_target():
    assert attempt([[1000], [1000], [1000]], R) == ("pass", 3)


def test_bust_at_floor():
    assert attempt([[-1000], [-1000]], R) == ("bust", 2)


def test_floor_trails_end_of_day_high():
    # +1500 lifts the floor to 49,500; then -2000 lands exactly on it
    assert attempt([[1500], [-2000]], R) == ("bust", 2)


def test_floor_lock_stops_trailing():
    rules = EvalRules(consistency_pct=None, floor_lock=48_500)
    assert attempt([[1500], [-1500], [3000]], rules)[0] == "pass"


def test_consistency_delays_pass():
    rules = EvalRules(consistency_pct=0.5)
    # one $3,000 day is 100% of profit -> keep trading until best day <= 50% of total
    assert attempt([[3000], [1000], [1000], [1000]], rules) == ("pass", 4)


def test_daily_loss_limit_skips_rest_of_day():
    rules = EvalRules(consistency_pct=None, daily_loss_limit=500)
    assert attempt([[-500, -1600], [3500]], rules)[0] == "pass"     # the -1600 trade never happens


def test_zero_edge_with_fixed_floor_matches_gamblers_ruin():
    fixed = EvalRules(consistency_pct=None, floor_lock=48_000, max_days=10_000)   # floor never moves
    assert abs(zero_edge_pass_rate(fixed, n_sims=4000) - 2000 / 5000) < 0.03


def test_trailing_floor_lowers_zero_edge_pass_rate():
    trailing = EvalRules(consistency_pct=None, max_days=10_000)
    assert zero_edge_pass_rate(trailing, n_sims=4000) < 0.35


def test_day_risk_caps_and_budget():
    cfg = Config.evaluation(risk_usd=200, daily_loss_cap_usd=300, daily_profit_cap_usd=1000)
    r = DayRisk(cfg)
    assert r.risk_budget(50_000) == 200
    r.results = [-200]
    assert r.risk_budget(50_000) == 100            # half size after a loss, and only $100 of cap left
    r.results = [-300]
    assert not r.can_trade()


@pytest.mark.skipif(not (DATA / "NQ_5m.csv").exists(), reason="run scripts/fetch_yf.py first")
def test_engine_respects_evaluation_risk():
    nq, es, htf = load_pair(DATA)
    res = run(nq, es, Config.evaluation(risk_usd=200, daily_loss_cap_usd=400), htf)
    tr = res.trades
    assert len(tr) and (tr.risk_usd <= 200 + 1e-9).all()
    assert (tr.groupby("day").pnl.sum() > -400 - 50).all()   # cap plus at most slippage on a gap
