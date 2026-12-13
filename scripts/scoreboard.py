"""Scoreboard: the main paper bot vs the shadow bots, over the same days.

    python scripts/scoreboard.py            # prints and writes bot_logs/scoreboard.md

The comparison starts when the shadows started, so every row covers the same market. The main bot's
whole record since it began is shown separately.
"""
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from bot.shadows import SHADOWS  # noqa: E402


def journal(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def exits(events, since=None):
    tr = pd.DataFrame([e for e in events if e["event"] == "exit"])
    if not len(tr):
        return tr
    tr["entry_time"] = pd.to_datetime(tr.entry_time)
    return tr[tr.entry_time >= since] if since is not None else tr


def row(name, desc, tr, equity):
    n = len(tr)
    wins = int((tr.pnl > 0).sum()) if n else 0
    return dict(bot=name, change=desc, trades=n, wins=wins, win_rate=f"{wins / n:.0%}" if n else "-",
                net=float(tr.pnl.sum()) if n else 0.0, equity=equity)


def last_equity(events, default):
    for e in reversed(events):
        if "equity" in e:
            return float(e["equity"])
    return default


def build(logs=ROOT / "bot_logs"):
    shadow_root = logs / "shadows"
    sj = {n: journal(shadow_root / n / "journal.jsonl") for n in SHADOWS}
    starts = [pd.Timestamp(e["day"]) for ev in sj.values() for e in ev if e["event"] == "new_day"]
    if not starts:
        return "No shadow bot has run yet."
    since = min(starts)
    main = journal(logs / "journal.jsonl")
    main_eq = last_equity(main, 50_000.0)
    rows = [row("main", "current rules (NY + London, trailing stop)", exits(main, since), main_eq)]
    for n, (desc, _) in SHADOWS.items():
        rows.append(row(n, desc, exits(sj[n], since), last_equity(sj[n], 50_000.0)))
    df = pd.DataFrame(rows)
    days = sorted({e["day"][:10] for ev in sj.values() for e in ev if e["event"] == "new_day"})
    out = [f"# Paper bots scoreboard", "",
           f"Same market for every row: trading days {days[0]} to {days[-1]} ({len(days)} days). "
           "Each shadow started with its own $50,000 paper account; `net` is P&L over these days.", "",
           "| bot | change from main | trades | wins | win rate | net P&L | equity |", "|---|---|---:|---:|---:|---:|---:|"]
    for r in df.itertuples():
        out.append(f"| {r.bot} | {r.change} | {r.trades} | {r.wins} | {r.win_rate} | "
                   f"{r.net:+,.0f} | {r.equity:,.0f} |")
    all_main = exits(main)
    out += ["", f"Main bot since it began: {len(all_main)} trades, net {all_main.pnl.sum():+,.0f}."
            if len(all_main) else "", "",
            "A handful of trades per bot proves nothing; treat differences under ~30 trades each as noise."]
    return "\n".join(out)


if __name__ == "__main__":
    text = build()
    print(text)
    (ROOT / "bot_logs").mkdir(exist_ok=True)
    (ROOT / "bot_logs" / "scoreboard.md").write_text(text + "\n")
