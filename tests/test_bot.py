import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

from bot.brokers import PaperBroker
from bot.runner import BotConfig, TradingBot
from ictbt import LONDON_WINDOW, Config, run
from ictbt.data import load_pair

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
COLS = ["entry_time", "direction", "stop", "target", "exit", "exit_reason"]


@pytest.fixture(scope="module")
def pair():
    if not (DATA / "NQ_5m.csv").exists():
        pytest.skip("run scripts/fetch_yf.py first")
    return load_pair(DATA)


def _bot(tmp_path, cfg=Config(), **kw):
    broker = PaperBroker(cfg)
    return broker, TradingBot(broker, cfg, BotConfig(log_dir=str(tmp_path / "logs"),
                                                      kill_file=str(tmp_path / "KILL"), **kw))


@pytest.mark.parametrize("cfg", [Config(), Config().with_(extra_windows=(LONDON_WINDOW,))], ids=["ny", "ny+london"])
def test_bot_replay_matches_backtest(pair, tmp_path, cfg):
    """The bot must take exactly the backtest's trades: same entries, stops, targets, exits."""
    nq, es, htf = pair
    start = nq.index[-1].normalize() - pd.Timedelta(days=14)
    broker, bot = _bot(tmp_path, cfg)
    bot.last_bar = nq.index[nq.index < start][-1]
    for ts in nq.index[nq.index >= start]:
        bot._step(ts, nq, es, htf, None)
    bt = run(nq, es, cfg, htf).trades
    bt = bt[bt.entry_time >= start + pd.Timedelta(days=1)][COLS].reset_index(drop=True)
    bot_tr = pd.DataFrame(broker.closed_trades())
    bot_tr = bot_tr[bot_tr.entry_time >= start + pd.Timedelta(days=1)][COLS].reset_index(drop=True)
    assert len(bt) > 0
    pd.testing.assert_frame_equal(bt, bot_tr, check_dtype=False)


def test_kill_switch_flattens_and_stops(pair, tmp_path):
    nq, es, htf = pair
    broker, bot = _bot(tmp_path)
    ts = nq.index[100]
    bot.last_bar = nq.index[99]
    broker.place_bracket(1, 2, nq.close.iloc[99] - 500, nq.close.iloc[99] + 500)
    bot._step(ts, nq, es, htf, None)                    # entry fills
    assert broker.position() == 2
    (tmp_path / "KILL").touch()
    with pytest.raises(SystemExit):
        bot._step(nq.index[101], nq, es, htf, None)
    assert broker.position() == 0


def test_daily_loss_limit_halts(pair, tmp_path):
    nq, es, htf = pair
    broker, bot = _bot(tmp_path, max_daily_loss_pct=0.0001)
    bot.last_bar = nq.index[99]
    bot._step(nq.index[100], nq, es, htf, None)
    broker._equity -= 100                               # simulate a realised loss
    bot._step(nq.index[101], nq, es, htf, None)
    assert bot.halted


def test_live_mode_refuses_without_env():
    env = {"PATH": "/usr/bin:/bin", "HOME": str(Path.home())}
    p = subprocess.run([sys.executable, str(ROOT / "run_bot.py"), "--mode", "live"], capture_output=True, text=True,
                       env=env, cwd=ROOT, input="")
    assert p.returncode != 0 and "Refusing live mode" in (p.stdout + p.stderr)
