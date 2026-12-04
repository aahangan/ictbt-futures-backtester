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


@pytest.mark.parametrize("cfg,cap", [
    (Config(), 10),
    (Config().with_(extra_windows=(LONDON_WINDOW,)), 10),
    (Config.evaluation_fast().with_(extra_windows=(LONDON_WINDOW,)), 100),   # what the scheduled bot runs
], ids=["ny", "ny+london", "eval_fast+london"])
def test_bot_replay_matches_backtest(pair, tmp_path, cfg, cap):
    """The bot must take exactly the backtest's trades: same entries, stops, targets, exits."""
    nq, es, htf = pair
    start = nq.index[-1].normalize() - pd.Timedelta(days=14)
    broker, bot = _bot(tmp_path, cfg, max_contracts=cap)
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
    assert bot.daily_loss_limit() == pytest.approx(1.75 * 500)    # floor: 1.75x the first trade's 1% risk
    broker._equity -= 900                               # simulate a realised loss
    bot._step(nq.index[101], nq, es, htf, None)
    assert bot.halted


def test_daily_loss_limit_leaves_room_for_half_size_trade_2(tmp_path):
    _, bot = _bot(tmp_path, Config.evaluation_fast())
    assert bot.daily_loss_limit() == pytest.approx(3500)          # $2,000 loss + $1,000 half-size loss fit


def test_live_mode_refuses_without_env():
    env = {"PATH": "/usr/bin:/bin", "HOME": str(Path.home())}
    p = subprocess.run([sys.executable, str(ROOT / "run_bot.py"), "--mode", "live"], capture_output=True, text=True,
                       env=env, cwd=ROOT, input="")
    assert p.returncode != 0 and "Refusing live mode" in (p.stdout + p.stderr)


def test_yahoo_feed_never_returns_the_forming_bar(monkeypatch):
    """Yahoo's newest bar is still forming even after its end time (its data is delayed)."""
    from bot.feeds import YahooFeed
    idx5 = pd.date_range("2026-12-02 11:20", periods=5, freq="5min", tz="America/New_York")   # last = 11:40
    idx1 = pd.date_range("2026-12-02 07:00", periods=5, freq="1h", tz="America/New_York")     # last = 11:00
    df = lambda idx: pd.DataFrame(dict(Open=1.0, High=2.0, Low=0.5, Close=1.5, Volume=10), index=idx)
    feed = YahooFeed()
    monkeypatch.setattr(feed, "_dl", lambda sym, period, interval:
                        __import__("bot.feeds", fromlist=["_clean"])._clean(df(idx1 if interval == "1h" else idx5)))
    nq, es, htf = feed.bars(pd.Timestamp("2026-12-02 11:54"))        # wall clock says 11:40 has closed
    assert nq.index[-1] == pd.Timestamp("2026-12-02 11:35") and es.index[-1] == nq.index[-1]
    assert htf.index[-1] == pd.Timestamp("2026-12-02 10:00")


def test_yahoo_outage_is_a_clear_retryable_error(monkeypatch):
    import yfinance
    from bot.feeds import YahooFeed, YahooUnavailable
    monkeypatch.setattr(yfinance, "download", lambda *a, **k: pd.DataFrame())
    with pytest.raises(YahooUnavailable, match="no 5m data for NQ=F"):
        YahooFeed().bars(pd.Timestamp("2026-12-03 12:09"))


def test_yahoo_feed_downloads_history_once_then_only_recent_bars(monkeypatch):
    from bot.feeds import YahooFeed, _clean
    calls = []

    def fake(sym, period, interval):
        calls.append((sym, period, interval))
        n = len(calls)
        if period in ("60d", "180d"):
            idx = pd.date_range("2026-12-03 09:00", periods=10, freq="5min" if interval == "5m" else "1h", tz="America/New_York")
            return _clean(pd.DataFrame(dict(Open=1.0, High=2.0, Low=0.5, Close=1.0, Volume=1), index=idx))
        # recent download: revises the last cached bar and adds two new ones
        idx = pd.date_range("2026-12-03 09:45", periods=3, freq="5min", tz="America/New_York")
        return _clean(pd.DataFrame(dict(Open=9.0, High=9.0, Low=9.0, Close=float(n), Volume=1), index=idx))

    feed = YahooFeed()
    monkeypatch.setattr(feed, "_dl", fake)
    now = pd.Timestamp("2026-12-03 12:00")
    nq1, _, _ = feed.bars(now)
    nq2, es2, _ = feed.bars(now)
    assert [c[1] for c in calls] == ["60d", "60d", "180d", "2d", "2d"]     # full once, then only 2 days
    assert len(nq2) == 11 and nq2.index[-1] == pd.Timestamp("2026-12-03 09:50")   # 9:55 is still forming
    assert nq2.loc["2026-12-03 09:45", "close"] == 4.0                     # revised bar replaced the cached one
    assert nq2.loc["2026-12-03 09:40", "close"] == 1.0 and len(es2) == 11
