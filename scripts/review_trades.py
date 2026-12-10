"""Post-trade review: what happened around each trade the bot closed, so losses can be learned from.

    python scripts/review_trades.py              # all trades in bot_logs/journal.jsonl -> bot_logs/review.md
    python scripts/review_trades.py --since 2026-12-03

For each trade (from the bot's journal) it measures, on 5m bars from entry to 15:55 ET that day:
  * best move in the trade's favour before the exit (MFE) and worst move against it (MAE), in R
  * for stopped trades: whether price went on to reach the target later that day (a stop that was
    probably too tight) or kept going through the stop (a wrong-direction call)
  * session (London / NY), trigger, confluence, target type, minutes held
and summarises patterns across trades. It reports only; it never changes the bot's rules.
Rule changes are tested in scripts/research.py on historical data first.
"""
import argparse
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def load_trades(journal: Path, since=None) -> pd.DataFrame:
    rows = [json.loads(l) for l in journal.read_text().splitlines() if l.strip()]
    tr = pd.DataFrame([r for r in rows if r.get("event") == "exit"])
    if tr.empty:
        return tr
    for c in ("entry_time", "exit_time", "signal_time"):
        tr[c] = pd.to_datetime(tr[c])
    if since:
        tr = tr[tr.entry_time >= pd.Timestamp(since)]
    return tr.reset_index(drop=True)


def session_of(ts: pd.Timestamp) -> str:
    m = ts.hour * 60 + ts.minute
    return "London" if 120 <= m < 300 else "NY" if 570 <= m < 660 else "other"


def review_trade(t, bars: pd.DataFrame) -> dict:
    d = int(t["direction"])
    # 1R in points, from the dollars at risk when the trade was opened. Not from t["stop"]: with the trailing
    # stop that is where the stop ended up (break-even or better), which would make R zero or meaningless.
    from ictbt import Instrument
    inst = Instrument()
    if pd.notna(t.get("risk_usd")) and t.get("qty"):
        risk_pts = (float(t["risk_usd"]) / float(t["qty"]) - inst.commission_rt) / inst.point_value
    else:
        risk_pts = abs(t["entry"] - t["stop"])
    day_end = t["entry_time"].normalize() + pd.Timedelta(hours=15, minutes=55)
    held = bars[(bars.index >= t["entry_time"]) & (bars.index < t["exit_time"] + pd.Timedelta("5min"))]
    after = bars[(bars.index >= t["exit_time"] + pd.Timedelta("5min")) & (bars.index < day_end)]
    fav = (held.high.max() - t["entry"]) if d > 0 else (t["entry"] - held.low.min())
    adv = (t["entry"] - held.low.min()) if d > 0 else (held.high.max() - t["entry"])
    out = dict(
        entry_time=t["entry_time"], session=session_of(t["entry_time"]), dir="long" if d > 0 else "short",
        qty=t["qty"], trigger=t.get("trigger"), confluence=t.get("confluence"), target_name=t.get("target_name"),
        result=t["exit_reason"], pnl=round(float(t["pnl"]), 2),
        minutes=int((t["exit_time"] - t["entry_time"]).total_seconds() // 60) + 5,
        mfe_r=round(fav / risk_pts, 2) if risk_pts and len(held) else None,
        mae_r=round(adv / risk_pts, 2) if risk_pts and len(held) else None,
        target_r=round(abs(t["target"] - t["entry"]) / risk_pts, 2) if risk_pts else None,
        later="",
    )
    if t["exit_reason"] in ("stop", "trail") and len(after):
        hit_target = (after.high >= t["target"]).any() if d > 0 else (after.low <= t["target"]).any()
        further = ((t["entry"] - after.low.min()) if d > 0 else (after.high.max() - t["entry"])) / risk_pts
        if t["exit_reason"] == "trail":
            out["later"] = "trailed out; reached target later" if hit_target else "trailed out; target not reached"
        else:
            out["later"] = ("reached target later (stop too tight?)" if hit_target
                            else f"kept going against: {further:.1f}R past entry" if further >= 2
                            else "chopped around")
    return out


def lessons(rv: pd.DataFrame) -> list:
    out, n = [], len(rv)
    if n == 0:
        return ["No closed trades yet."]
    wins = (rv.pnl > 0).sum()
    out.append(f"{n} trades: {wins} won, {n - wins} lost, net ${rv.pnl.sum():+,.0f}.")
    for s, g in rv.groupby("session"):
        out.append(f"{s}: {len(g)} trades, {(g.pnl > 0).sum()} won, net ${g.pnl.sum():+,.0f}.")
    stops = rv[rv.result == "stop"]
    if len(stops):
        tight = stops.later.str.startswith("reached target").sum()
        wrong = stops.later.str.startswith("kept going").sum()
        out.append(f"Of {len(stops)} stopped trades, {tight} later reached the target the same day "
                   f"(the stop may have been too tight) and {wrong} kept running 2R+ against the trade "
                   f"(wrong direction).")
        near = (stops.mfe_r >= 1).sum()
        out.append(f"{near} of the stopped trades were 1R+ in profit first (a break-even or partial rule "
                   f"would have saved them). Average best move before the stop: {stops.mfe_r.mean():.2f}R.")
    trails = rv[rv.result == "trail"]
    if len(trails):
        out.append(f"{len(trails)} trades exited on the trailing stop, net ${trails.pnl.sum():+,.0f} "
                   f"(average best move {trails.mfe_r.mean():.2f}R before the stop moved).")
    for col in ("trigger", "target_name"):
        g = rv.groupby(col).pnl.agg(["count", "sum"])
        out.append(f"By {col}: " + ", ".join(f"{k} {int(r['count'])} trades ${r['sum']:+,.0f}" for k, r in g.iterrows()))
    if n < 30:
        out.append(f"Only {n} trades: patterns this small are anecdotes, not evidence. Test any rule change in "
                   f"scripts/research.py before using it.")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--journal", default=str(ROOT / "bot_logs" / "journal.jsonl"))
    ap.add_argument("--since")
    ap.add_argument("--out", default=str(ROOT / "bot_logs" / "review.md"))
    args = ap.parse_args()
    tr = load_trades(Path(args.journal), args.since)
    if tr.empty:
        print("No closed trades in the journal.")
        return
    from bot.feeds import YahooFeed
    bars, _, _ = YahooFeed().bars(pd.Timestamp.now(tz="America/New_York").tz_localize(None))
    rv = pd.DataFrame([review_trade(t, bars) for _, t in tr.iterrows()])
    text = "# Trade review\n\n" + rv.to_markdown(index=False) + "\n\n## Patterns\n\n" + \
           "\n".join(f"* {l}" for l in lessons(rv)) + "\n"
    Path(args.out).write_text(text)
    print(text)


if __name__ == "__main__":
    main()
