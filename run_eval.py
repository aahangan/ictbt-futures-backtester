"""Would the strategy pass a prop-firm evaluation? Writes EVALUATION.md.

    python run_eval.py                         # demo data in data/
    python run_eval.py --data data_db --fee 99 # your own data, with your evaluation's price
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from ictbt import Config, run
from ictbt.data import load_pair
from ictbt.evaluation import EvalRules, bootstrap, days_from_result, walk_forward, zero_edge_pass_rate
from ictbt.metrics import summarize

ROOT = Path(__file__).resolve().parent


def pct(x):
    return "—" if x != x else f"{x:.0%}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(ROOT / "data"))
    ap.add_argument("--fee", type=float, default=None, help="evaluation price in $")
    ap.add_argument("--sims", type=int, default=10_000)
    ap.add_argument("--consistency", type=float, default=0.5, help="best-day share of profit; 0 = no rule")
    args = ap.parse_args()

    rules = EvalRules(fee=args.fee, consistency_pct=args.consistency or None)
    nq, es, htf = load_pair(args.data)

    rows = []
    for risk in (100, 150, 200, 250, 300, 500, 1000, 2000):
        # large sizes mirror the evaluation_fast profile: no daily caps
        cfg = Config.evaluation(risk_usd=risk, daily_loss_cap_usd=2 * risk if risk <= 500 else None,
                                daily_profit_cap_usd=1000 if risk <= 500 else None)
        res = run(nq, es, cfg, htf)
        days = days_from_result(res)
        s = summarize(res)
        b = bootstrap(days, rules, args.sims)
        w = walk_forward(days, rules)
        rows.append({
            "risk/trade": f"${risk}", "trades": s.get("trades", 0),
            "exp R": f"{s.get('expectancy_r', float('nan')):+.2f}",
            "pass": pct(b["pass_rate"]), "bust": pct(b["bust_rate"]), "timeout": pct(b["timeout_rate"]),
            "median days to pass": b["median_days_to_pass"],
            "attempts per pass": f"{b['attempts_per_pass']:.1f}",
            **({"fees per pass": f"${b['fee_per_pass']:,.0f}"} if args.fee else {}),
            "walk-fwd pass": pct(w["pass_rate"]), "walk-fwd bust": pct(w["bust_rate"]),
            "walk-fwd unfinished": pct(w["unfinished_rate"]),
        })
    table = pd.DataFrame(rows).set_index("risk/trade").to_markdown()

    # control: random entries under the same evaluation risk settings
    cfg = Config.evaluation(risk_usd=200, daily_loss_cap_usd=400, daily_profit_cap_usd=1000)
    rand_days = []
    for seed in range(20):
        r = run(nq, es, cfg.with_(random_entries=True, use_bias_filter=False, random_seed=seed), htf)
        rand_days += days_from_result(r)
    rb = bootstrap(rand_days, rules, args.sims)

    n_days = len(days_from_result(run(nq, es, Config.evaluation(), htf)))
    md = f"""# Prop-firm evaluation simulation

Rules: ${rules.start:,.0f} account, pass at +${rules.profit_target:,.0f}, fail at a ${rules.max_drawdown:,.0f}
end-of-day trailing drawdown, best day ≤ {pct(rules.consistency_pct) if rules.consistency_pct else 'no rule'} of profit,
timeout after {rules.max_days} trading days. Check your firm's current terms; these are typical 50K numbers.

Evaluation mode sizing: fixed $ risk per trade (MNQ), the same 2-trades/day rules, a daily loss cap of 2× the risk,
and a $1,000 daily profit cap so one big day cannot break the consistency rule.
Source data: {n_days} trading days.

## Results by risk per trade

* **pass / bust / timeout**: bootstrap — {args.sims:,} simulated evaluations built from randomly drawn historical days.
* **walk-fwd**: one evaluation started on each historical day, played forward on the real sequence.
  "Unfinished" means the data ran out first.

{table}

## Reference points

* **No-edge benchmark:** a coin-flip strategy winning or losing $200 a day passes **{pct(zero_edge_pass_rate(rules))}**
  of the time under these rules, before costs. Against a fixed floor it would be 40%. The trailing drawdown
  takes back part of every run-up.
* **Random entries** under the same $200 sizing: pass {pct(rb['pass_rate'])}, bust {pct(rb['bust_rate'])},
  timeout {pct(rb['timeout_rate'])}.

The strategy only earns an evaluation if it clearly beats both, on multi-year data.

## Caveats

* The bootstrap treats days as independent and reuses the same few dozen days thousands of times. With a short
  history it shows how the *rules* interact with this trade distribution, not what will happen. Rerun
  with multi-year data (`--data data_db`) before reading anything into the pass rate.
* Busts are checked at trade exits. A trade that dips below the floor intraday and then recovers would
  fail a real evaluation, so these pass rates are slightly optimistic.
"""
    (ROOT / "EVALUATION.md").write_text(md)
    print(table)
    print(f"\nno-edge benchmark {zero_edge_pass_rate(rules):.0%}; random entries pass {rb['pass_rate']:.0%}, "
          f"bust {rb['bust_rate']:.0%}")


if __name__ == "__main__":
    main()
