import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

from bot.brokers import PaperBroker
from bot.runner import BotConfig, TradingBot
from bot.shadows import SHADOWS, ShadowSet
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


_EF = Config.evaluation_fast().with_(extra_windows=(LONDON_WINDOW,))


@pytest.mark.parametrize("cfg,cap", [
    (Config(), 10),
    (Config().with_(extra_windows=(LONDON_WINDOW,)), 10),
    (Config.evaluation_fast().with_(extra_windows=(LONDON_WINDOW,)), 100),   # what the scheduled bot runs
] + [(_EF.with_(**kw), 100) for _, kw in SHADOWS.values()],      # every shadow bot, too
   ids=["ny", "ny+london", "eval_fast+london"] + [f"shadow_{n}" for n in SHADOWS])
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


def test_shadows_have_own_accounts_and_never_break_the_main_bot(pair, tmp_path):
    nq, es, htf = pair
    cfg = _EF
    broker, bot = _bot(tmp_path, cfg, max_contracts=100)
    sh = ShadowSet(cfg, bot.bcfg, tmp_path / "shadows")
    assert [s.name for s in sh.shadows] == list(SHADOWS)
    assert all(s.broker is not broker and s.broker.equity() == 50_000 for s in sh.shadows)
    sh.shadows[0].bot.on_bars = lambda *a, **k: 1 / 0          # one shadow blows up
    window = nq[nq.index <= nq.index[-300]]
    bot.on_bars(window, es, htf)
    sh.on_bars(window, es, htf, None)                          # must not raise
    bad = (tmp_path / "shadows" / sh.shadows[0].name / "journal.jsonl").read_text()
    assert "ZeroDivisionError" in bad
    for s in sh.shadows[1:]:
        assert s.state.exists() and s.bot.last_bar == window.index[-1]
    assert "error" not in (tmp_path / "logs" / "journal.jsonl").read_text()
    # a restart picks up each shadow's saved account, not a fresh one
    sh.shadows[1].broker._equity = 12_345.0
    sh.shadows[1].save()
    again = ShadowSet(cfg, bot.bcfg, tmp_path / "shadows")
    assert again.shadows[1].broker.equity() == 12_345.0


def test_paper_broker_partial_take_profit():
    cfg = Config.evaluation_fast().with_(partial_r=1.0, trail_after_r=None)
    b = PaperBroker(cfg)
    b.place_bracket(1, 10, 99.0, 110.0)
    t0 = pd.Timestamp("2026-12-01 09:30")
    b.on_bar(t0, 100.0, 100.5, 99.5, 100.0)                   # fill at 100.25 (1 tick slip), R = 1.25
    b.on_bar(t0 + pd.Timedelta("5min"), 100.5, 101.75, 100.25, 101.5)   # partial at 101.5 (needs 101.75)
    assert b._pos.partial_qty == 5
    b.on_bar(t0 + pd.Timedelta("10min"), 101.0, 101.0, 98.5, 99.0)      # rest stopped at 99 - 1 tick
    t = b.closed_trades()[0]
    inst = cfg.instrument
    expect = (101.5 - 100.25) * inst.point_value * 5 + (98.75 - 100.25) * inst.point_value * 5 - inst.commission_rt * 10
    assert t["partial_qty"] == 5 and t["pnl"] == pytest.approx(expect)


def test_scoreboard_compares_the_same_days(tmp_path):
    import json
    from scripts.scoreboard import build
    logs = tmp_path / "bot_logs"
    def write(path, events):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(json.dumps(e) for e in events) + "\n")
    old = dict(event="exit", entry_time="2026-12-03 02:30:00", pnl=-1000.0)
    new = dict(event="exit", entry_time="2026-12-14 09:40:00", pnl=500.0)
    write(logs / "journal.jsonl", [old, new, dict(event="scheduled_stop", equity=39_500.0)])
    for n in SHADOWS:
        write(logs / "shadows" / n / "journal.jsonl",
              [dict(event="new_day", day="2026-12-14 00:00:00", equity=50_000.0), dict(new, pnl=-200.0)])
    text = build(logs)
    assert "| main | current rules (NY + London, trailing stop) | 1 | 1 | 100% | +500 | 39,500 |" in text
    assert text.count("| -200 |") == len(SHADOWS)
    assert "Main bot since it began: 2 trades, net -500." in text


@pytest.mark.parametrize("old_pickle", [False, True], ids=["saved_last_bar", "account_saved_before_fix"])
def test_restart_with_open_position_replays_missed_bars(pair, tmp_path, old_pickle):
    """Dec 15: the Mac slept from midday until after 16:15 with a position open. The restarted bot must
    replay the missed bars, so the trade still gets the 15:55 time exit (not held overnight)."""
    import pickle
    nq, es, htf = pair
    day = nq.index[-1].normalize() - pd.Timedelta(days=7)
    while not ((nq.index >= day + pd.Timedelta("16:00:00")) & (nq.index < day + pd.Timedelta("17:00:00"))).any():
        day -= pd.Timedelta(days=1)                      # a weekday with bars past the close
    entry_bar = nq.index[nq.index >= day + pd.Timedelta("10:25:00")][0]
    asleep_at = nq.index[nq.index >= day + pd.Timedelta("12:00:00")][0]
    broker, bot = _bot(tmp_path, max_contracts=10)
    bot.last_bar = nq.index[nq.index < entry_bar][-1]
    px = nq.close[bot.last_bar]
    broker.place_bracket(1, 1, px - 5000, px + 5000)     # far stop and target: only the time exit can close it
    for ts in nq.index[(nq.index >= entry_bar) & (nq.index <= asleep_at)]:
        bot._step(ts, nq, es, htf, None)
    assert broker.position() == 1
    if old_pickle:
        del broker.last_bar                              # account files from before this fix
    saved = pickle.loads(pickle.dumps(broker))
    cut = day + pd.Timedelta("16:50:00")
    bot2 = TradingBot(saved, Config(), bot.bcfg)
    bot2.on_bars(nq[nq.index <= cut], es[es.index <= cut], htf, None)
    assert saved.position() == 0
    t = saved.closed_trades()[-1]
    assert t["exit_reason"] == "time" and t["exit_time"] == day + pd.Timedelta("15:55:00")
    assert '"event": "resume"' in (tmp_path / "logs" / "journal.jsonl").read_text()


def test_flat_restart_still_skips_history(pair, tmp_path):
    nq, es, htf = pair
    broker, bot = _bot(tmp_path)
    bot.on_bars(nq, es, htf, None)
    assert broker.last_bar == nq.index[-1] and broker.closed_trades() == []


def test_early_close_days():
    from datetime import date
    from ictbt.holidays import early_closes
    assert early_closes(2026) == {date(2026, *d) for d in [
        (1, 19), (2, 16), (5, 25), (6, 19), (7, 3), (9, 7), (11, 26), (11, 27), (12, 24)]}
    cfg = Config()
    assert cfg.flat_minute(pd.Timestamp("2026-12-24 03:00")) == 12 * 60 + 45
    assert cfg.flat_minute(pd.Timestamp("2026-12-23 03:00")) == 15 * 60 + 55


def test_bot_closes_open_trade_before_an_early_close(tmp_path):
    broker, bot = _bot(tmp_path)
    idx = pd.date_range("2026-12-24 10:00", "2026-12-24 12:55", freq="5min")       # the session just ends
    df = pd.DataFrame(dict(open=100.0, high=100.5, low=99.5, close=100.0, volume=1), index=idx)
    broker.place_bracket(1, 1, 50.0, 200.0)
    bot.halted = True                                   # manage the trade only; no new signals
    bot.day, bot.last_bar = pd.Timestamp("2026-12-24"), idx[0]
    bot._roll_day = lambda ts: None
    bot.on_bars(df, df, df)
    t = broker.closed_trades()[0]
    assert t["exit_reason"] == "time" and t["exit_time"] == pd.Timestamp("2026-12-24 12:45")


def test_final_download_retries_through_an_outage():
    from run_bot import final_bars
    class Feed:
        calls = 0
        def bars(self, now):
            self.calls += 1
            if self.calls < 3:
                raise RuntimeError("outage")
            return "bars"
    f = Feed()
    assert final_bars(f, None, wait_s=0) == "bars" and f.calls == 3
    f.calls = -99
    with pytest.raises(RuntimeError):
        final_bars(f, None, tries=2, wait_s=0)


def test_yahoo_feed_keeps_bars_older_than_yahoo_serves(monkeypatch, tmp_path):
    from bot.feeds import YahooFeed, _clean
    def bars(start, n, px, freq="5min"):
        return _clean(pd.DataFrame(dict(Open=px, High=px, Low=px, Close=px, Volume=1.0),
                                   index=pd.date_range(start, periods=n, freq=freq, tz="America/New_York")))
    seed, store = tmp_path / "data", tmp_path / "bars"
    seed.mkdir()
    for n in ("NQ", "ES"):
        d = bars("2026-08-19 10:00", 5, 1.0)
        d.index = d.index.tz_localize("America/New_York").rename("ts")
        d.to_csv(seed / f"{n}_5m.csv")
    now = pd.Timestamp("2026-12-24 12:00")
    def feed(start, px):
        f = YahooFeed(history_dir=store, seed_dir=seed)
        monkeypatch.setattr(f, "_dl", lambda sym, period, interval: bars(start, 4, px, "5min" if interval == "5m" else "1h"))
        return f.bars(now)[0]
    assert len(feed("2026-10-01 09:30", 2.0)) == 5 + 3                      # seed + download (newest is dropped)
    (seed / "NQ_5m.csv").unlink()                                           # from now on the store is enough
    nq = feed("2026-10-01 09:40", 3.0)                                      # a later start; Yahoo has moved on
    assert nq.index[0] == pd.Timestamp("2026-08-19 10:00") and len(nq) == 5 + 5
    assert nq.close["2026-10-01 09:35"] == 2.0 and nq.close["2026-10-01 09:40"] == 3.0     # download wins
    (store / "NQ_5m.csv").write_text("garbage")                             # damaged: carry on with Yahoo's bars
    assert len(feed("2026-10-01 09:40", 3.0)) == 3


def test_replay_never_writes_to_the_live_journal(pair, tmp_path, monkeypatch):
    import run_bot
    import ictbt.data
    monkeypatch.setattr(ictbt.data, "load_pair", lambda *a, **k: pair)
    live = tmp_path / "logs" / "journal.jsonl"
    live.parent.mkdir()
    live.write_text("live\n")
    cfg = Config().with_(entry_window=("00:00", "00:00"))              # no entries: only the logging matters
    for _ in range(2):
        run_bot.replay(pair[0].index[-50], cfg, BotConfig(log_dir=str(live.parent), kill_file=str(tmp_path / "KILL")))
    assert live.read_text() == "live\n"
    assert (live.parent / "replay" / "journal.jsonl").read_text().count("new_day") == 1    # fresh each run
