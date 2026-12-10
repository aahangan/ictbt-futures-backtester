"""Strategy research with a holdout: test rule changes on history before the bot ever uses them.

    python scripts/research.py                   # data/ (Yahoo); writes RESEARCH.md
    python scripts/research.py --data data_db    # Databento, once downloaded (far more history)

How it avoids fooling itself:
  * Every variant runs on the same data with the same fills and costs as the backtest.
  * The data is split by date. Variants are ranked on the first 2/3 only (TRAIN). The best one is then
    checked once on the last 1/3 (HOLDOUT), which played no part in choosing it.
  * A variant is only "adoptable" if it beats the current rules on BOTH train and holdout, with enough
    holdout trades. Otherwise the current rules stay.
  * Testing many variants means some look good by luck; the report says how many were tried.

It never edits the bot's settings. Adopting a variant is a deliberate change to ictbt/config.py.
"""
import argparse
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ictbt import LONDON_WINDOW, Config, run                      # noqa: E402
from ictbt.data import load_pair                                  # noqa: E402
from ictbt.evaluation import EvalRules, bootstrap, days_from_result  # noqa: E402

BASE = Config.evaluation_fast().with_(extra_windows=(LONDON_WINDOW,))   # what the bot runs today

STOP_VARIANTS = {
    "current rules (NY + London)": {},
    "buffer 8 ticks": dict(stop_buffer_ticks=8),
    "buffer 16 ticks": dict(stop_buffer_ticks=16),
    "buffer 24 ticks": dict(stop_buffer_ticks=24),
    "buffer 32 ticks": dict(stop_buffer_ticks=32),
    "buffer 48 ticks": dict(stop_buffer_ticks=48),
    "buffer 0.25 ATR": dict(stop_buffer_atr=0.25),
    "buffer 0.5 ATR": dict(stop_buffer_atr=0.5),
    "buffer 1 ATR": dict(stop_buffer_atr=1.0),
    "buffer 1.5 ATR": dict(stop_buffer_atr=1.5),
    "beyond 9-bar extreme": dict(setup_window=9),
    "beyond 12-bar extreme": dict(setup_window=12),
    "beyond 18-bar extreme": dict(setup_window=18),
    "buffer 0.5 ATR, max stop 6 ATR": dict(stop_buffer_atr=0.5, max_stop_atr=6.0),
    "buffer 1 ATR, max stop 6 ATR": dict(stop_buffer_atr=1.0, max_stop_atr=6.0),
}

NY = dict(extra_windows=())
TARGET_VARIANTS = {
    "current rules (NY + London)": {},
    "cap 1R": dict(target_cap_r=1.0),
    "cap 1.25R": dict(target_cap_r=1.25),
    "cap 1.5R": dict(target_cap_r=1.5),
    "cap 2R": dict(target_cap_r=2.0),
    "cap 3R": dict(target_cap_r=3.0),
    "cap 1.5R, no trailing stop": dict(target_cap_r=1.5, trail_after_r=None),
    "cap 2R, no trailing stop": dict(target_cap_r=2.0, trail_after_r=None),
    "half off at 1R, rest to target": dict(partial_r=1.0),
    "half off at 1.5R, rest to target": dict(partial_r=1.5),
    "half off at 2R, rest to target": dict(partial_r=2.0),
    "NY only": NY,
    "NY only, half off at 1R": dict(NY, partial_r=1.0),
    "NY only, cap 1.5R": dict(NY, target_cap_r=1.5),
    "NY only, cap 2R": dict(NY, target_cap_r=2.0),
}

# Each variant changes one idea. Several come straight from the trade review (stops too tight, targets).
VARIANTS = {
    "current rules (NY + London)": {},
    "NY only": dict(extra_windows=()),
    "London only": dict(entry_window=LONDON_WINDOW, extra_windows=()),
    "wider stop: 8-tick buffer": dict(stop_buffer_ticks=8),
    "wider stop: 16-tick buffer": dict(stop_buffer_ticks=16),
    "stop beyond 12-bar extreme": dict(setup_window=12),
    "min reward:risk 1.5": dict(min_rr=1.5),
    "min reward:risk 2": dict(min_rr=2.0),
    "3+ confluences": dict(min_confluence=3),
    "IFVG trigger only": dict(triggers=("ifvg",)),
    "SMT trigger only": dict(triggers=("smt",)),
    "wick trigger only": dict(triggers=("wick",)),
    "no IFVG trigger": dict(triggers=("wick", "smt")),
    "no HTF bias filter": dict(use_bias_filter=False),
    "bias needs all 3 timeframes": dict(bias_min_agree=3),
    "tighter max stop (2.5 ATR)": dict(max_stop_atr=2.5),
}


def stats(tr: pd.DataFrame) -> dict:
    if tr.empty:
        return dict(trades=0, win=0.0, exp_r=0.0, net=0.0, pf=0.0, stop_pts=0.0)
    gains, losses = tr.pnl[tr.pnl > 0].sum(), -tr.pnl[tr.pnl < 0].sum()
    return dict(trades=len(tr), win=(tr.pnl > 0).mean(), exp_r=tr.r.mean(), net=tr.pnl.sum(),
                pf=gains / losses if losses else float("inf"), stop_pts=(tr.entry - tr.stop).abs().mean())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(ROOT / "data"))
    ap.add_argument("--out", default=str(ROOT / "RESEARCH.md"))
    ap.add_argument("--min-holdout-trades", type=int, default=15)
    ap.add_argument("--set", choices=["rules", "stops", "targets"], default="rules",
                    help="rules: one-idea rule changes; stops: stop placement; targets: take-profit caps")
    args = ap.parse_args()

    nq, es, htf = load_pair(args.data)
    today = pd.Timestamp.now(tz="America/New_York").tz_localize(None).normalize()
    keep = nq.index < today                                    # drop today's still-forming session
    nq, es = nq[keep], es[keep]
    days = pd.Index(sorted(set(nq.index.normalize())))
    split = days[int(len(days) * 2 / 3)]

    variants = {"stops": STOP_VARIANTS, "targets": TARGET_VARIANTS}.get(args.set, VARIANTS)
    rows, results = [], {}
    for name, kw in variants.items():
        res = run(nq, es, BASE.with_(**kw), htf)               # one causal pass; split trades by date afterwards
        tr = res.trades
        a, b = stats(tr[tr.entry_time < split]), stats(tr[tr.entry_time >= split])
        results[name] = (res, a, b)
        rows.append(dict(variant=name, **{f"train {k}": v for k, v in a.items()},
                         **{f"holdout {k}": v for k, v in b.items()}))
        print(f"{name:32s} train {a['trades']:3d} trades {a['exp_r']:+.2f}R | holdout {b['trades']:3d} {b['exp_r']:+.2f}R")

    base_a, base_b = results["current rules (NY + London)"][1:]
    ranked = sorted((n for n in variants if n != "current rules (NY + London)" and results[n][1]["trades"] >= 20),
                    key=lambda n: results[n][1]["exp_r"], reverse=True)
    best = ranked[0] if ranked else None
    verdict = "No variant had enough trades to judge."
    if best:
        a, b = results[best][1:]
        ok = (a["exp_r"] > base_a["exp_r"] and b["exp_r"] > base_b["exp_r"] and b["exp_r"] > 0
              and b["trades"] >= args.min_holdout_trades)
        verdict = (f"**Best on train: {best}** ({a['exp_r']:+.2f}R vs {base_a['exp_r']:+.2f}R current). "
                   f"On the holdout it made {b['exp_r']:+.2f}R per trade over {b['trades']} trades "
                   f"(current rules: {base_b['exp_r']:+.2f}R over {base_b['trades']}). "
                   + ("It beat the current rules on both halves and was profitable on the holdout: a candidate "
                      "worth confirming on more data before the bot uses it."
                      if ok else
                      "It did NOT hold up on the holdout (or had too few trades / was not profitable there), so "
                      "the current rules stay."))

    def pass_rate(name):
        res = results[name][0]
        b = bootstrap(days_from_result(res), EvalRules(), n_sims=5000)
        return f"{b['pass_rate']:.0%} pass, {b['bust_rate']:.0%} bust"

    df = pd.DataFrame(rows)
    fmt = {c: "{:.0%}" for c in df.columns if c.endswith("win")}
    fmt.update({c: "{:+.2f}" for c in df.columns if c.endswith("exp_r")})
    fmt.update({c: "{:+,.0f}" for c in df.columns if c.endswith("net")})
    fmt.update({c: "{:.2f}" for c in df.columns if c.endswith("pf")})
    fmt.update({c: "{:.0f}" for c in df.columns if c.endswith("stop_pts")})
    for c, f in fmt.items():
        df[c] = df[c].map(f.format)
    text = f"""# Strategy research

Data: {args.data}, {days[0]:%Y-%m-%d} to {days[-1]:%Y-%m-%d} ({len(days)} days).
TRAIN: before {split:%Y-%m-%d}. HOLDOUT: {split:%Y-%m-%d} onward, not used to choose anything.
Base: the bot's current settings ($2,000 fixed risk, NY + London, trailing stop on). Same fills and costs as the backtest.
{len(variants) - 1} variants tried ({args.set}): with this many, the best train result is partly luck.

## Verdict

{verdict}

Evaluation simulator ($50K, +$3,000 target, $2,000 trailing drawdown), whole period:
current rules {pass_rate('current rules (NY + London)')}{f"; {best}: {pass_rate(best)}" if best else ""}.

## All variants

{df.to_markdown(index=False)}

`exp_r` = average result per trade in R (1R = the amount risked). `pf` = profit factor.
`stop_pts` = average stop distance in NQ points. Risk is a fixed $2,000 either way: a wider stop means fewer contracts.
"""
    Path(args.out).write_text(text)
    print("\n" + verdict + f"\nWrote {args.out}")


if __name__ == "__main__":
    main()
