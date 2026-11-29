# Prop-firm evaluation simulation

Rules: $50,000 account, pass at +$3,000, fail at a $2,000
end-of-day trailing drawdown, best day ≤ 50% of profit,
timeout after 250 trading days. Check your firm's current terms; these are typical 50K numbers.

Evaluation mode sizing: fixed $ risk per trade (MNQ), the same 2-trades/day rules, a daily loss cap of 2× the risk,
and a $1,000 daily profit cap so one big day cannot break the consistency rule.
Source data: 50 trading days.

## Results by risk per trade

* **pass / bust / timeout**: bootstrap — 10,000 simulated evaluations built from randomly drawn historical days.
* **walk-fwd**: one evaluation started on each historical day, played forward on the real sequence.
  "Unfinished" means the data ran out first.

| risk/trade   |   trades |   exp R | pass   | bust   | timeout   |   median days to pass |   attempts per pass | walk-fwd pass   | walk-fwd bust   | walk-fwd unfinished   |
|:-------------|---------:|--------:|:-------|:-------|:----------|----------------------:|--------------------:|:----------------|:----------------|:----------------------|
| $100         |        9 |    0.03 | 1%     | 0%     | 99%       |                 219   |               158.7 | 0%              | 0%              | 100%                  |
| $150         |       12 |    0.24 | 17%    | 4%     | 79%       |                 192   |                 5.7 | 0%              | 0%              | 100%                  |
| $200         |       17 |   -0.01 | 31%    | 39%    | 30%       |                 152   |                 3.3 | 0%              | 0%              | 100%                  |
| $250         |       21 |   -0.14 | 13%    | 86%    | 2%        |                  98.5 |                 7.9 | 0%              | 0%              | 100%                  |
| $300         |       22 |   -0.18 | 25%    | 75%    | 1%        |                  79   |                 4.1 | 0%              | 0%              | 100%                  |
| $500         |       23 |   -0.13 | 19%    | 81%    | 0%        |                  25   |                 5.1 | 0%              | 52%             | 48%                   |
| $1000        |       23 |   -0.13 | 11%    | 89%    | 0%        |                  14   |                 9.3 | 4%              | 86%             | 10%                   |
| $2000        |       23 |   -0.13 | 7%     | 93%    | 0%        |                   9   |                14   | 4%              | 92%             | 4%                    |

## Reference points

* **No-edge benchmark:** a coin-flip strategy winning or losing $200 a day passes **24%**
  of the time under these rules, before costs. Against a fixed floor it would be 40%. The trailing drawdown
  takes back part of every run-up.
* **Random entries** under the same $200 sizing: pass 7%, bust 90%,
  timeout 3%.

The strategy only earns an evaluation if it clearly beats both, on multi-year data.

## Caveats

* The bootstrap treats days as independent and reuses the same few dozen days thousands of times. With a short
  history it shows how the *rules* interact with this trade distribution, not what will happen. Rerun
  with multi-year data (`--data data_db`) before reading anything into the pass rate.
* Busts are checked at trade exits. A trade that dips below the floor intraday and then recovers would
  fail a real evaluation, so these pass rates are slightly optimistic.
