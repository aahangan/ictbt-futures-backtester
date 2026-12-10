import json

import pandas as pd

from scripts.review_trades import lessons, load_trades, review_trade, session_of


def _bars():
    idx = pd.date_range("2026-12-03 02:35", "2026-12-03 15:50", freq="5min")
    df = pd.DataFrame(dict(open=100.0, high=101.0, low=99.0, close=100.0, volume=1.0), index=idx)
    df.loc["2026-12-03 03:00", "low"] = 89.0        # stop at 90 hit
    df.loc["2026-12-03 10:00", "high"] = 125.0      # target at 120 reached later
    return df


def _trade(**kw):
    t = dict(entry_time=pd.Timestamp("2026-12-03 02:35"), exit_time=pd.Timestamp("2026-12-03 03:00"), direction=1,
             qty=2, entry=100.0, stop=90.0, target=120.0, exit=89.75, pnl=-420.0, exit_reason="stop",
             trigger="ifvg", confluence="ote", target_name="AsiaH")
    t.update(kw)
    return pd.Series(t)


def test_stopped_trade_that_later_hits_target_is_flagged():
    r = review_trade(_trade(), _bars())
    assert r["session"] == "London" and r["later"].startswith("reached target")
    assert r["mae_r"] == 1.1 and r["mfe_r"] == 0.1 and r["target_r"] == 2.0


def test_sessions_and_lessons_text():
    assert session_of(pd.Timestamp("2026-12-03 09:45")) == "NY"
    rv = pd.DataFrame([review_trade(_trade(), _bars())])
    text = " ".join(lessons(rv))
    assert "1 later reached the target" in text and "anecdotes" in text


def test_load_trades_reads_exit_events(tmp_path):
    j = tmp_path / "journal.jsonl"
    j.write_text("\n".join(json.dumps(e) for e in [
        dict(event="new_day"), dict(event="exit", entry_time="2026-12-03 02:35:00", exit_time="2026-12-03 03:00:00",
                                    signal_time="2026-12-03 02:30:00", pnl=-1.0)]))
    assert len(load_trades(j)) == 1 and len(load_trades(j, since="2026-12-04")) == 0


def test_trailed_trade_measures_r_from_the_dollars_at_risk():
    # 2 contracts: risk $43 = (10 pts * $2 + $1.50 commission) * 2 -> 1R = 10 points
    t = _trade(exit_time=pd.Timestamp("2026-12-03 03:00"), stop=100.0, exit=99.75, pnl=-4.0, exit_reason="trail",
               risk_usd=43.0)
    r = review_trade(t, _bars())
    assert r["mae_r"] == 1.1 and r["later"] == "trailed out; reached target later"
    assert "trailing stop" in " ".join(lessons(__import__("pandas").DataFrame([r])))
