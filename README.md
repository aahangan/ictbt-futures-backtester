# ictbt — an event-driven backtester for a discretionary ICT futures playbook

This project turns a discretionary NQ day-trading playbook into exact rules and tests it honestly.
The playbook covers HTF FVG bias, OTE, liquidity sweeps, inversion FVGs, and NQ/ES SMT divergence.

* **RULES.md**: every discretionary step written as an exact rule.
* **REPORT.md**: results, a time split, ablations, cost sensitivity, and a random-entry control.

## Results so far

Demo run: 50 trading days of 5m NQ/ES bars (Aug–Oct 2026). Sized in MNQ on a $50K account at 1% risk, net of slippage and commissions.

| Trades | Win % | Expectancy | 95% CI | Sharpe | Max DD |
|---|---|---|---|---|---|
| 23 | 30% | −0.13R | [−0.64R, +0.48R] | −0.44 | −6.2% |

It beat 58% of 200 random-entry runs that use the same stops, targets and risk rules. That is indistinguishable from chance.
At 23 trades, the sample is too small to show an edge or rule one out. The next step is a multi-year 1m run
(`scripts/fetch_databento.py`).

![equity](equity.png)

## Run

```bash
uv venv --python 3.11 .venv && uv pip install --python .venv/bin/python pandas numpy matplotlib tabulate yfinance pytest
.venv/bin/python scripts/fetch_yf.py      # free demo data (~60 days of 5m)
.venv/bin/python -m pytest -q tests       # includes look-ahead tests
.venv/bin/python run.py                   # writes REPORT.md and equity.png
```

For real data, put `NQ_5m.csv`, `ES_5m.csv` and (optionally) `NQ_1h.csv` in a folder and pass `--data <dir>`.
Each file needs OHLCV columns plus a timestamp column. The timestamp may be tz-aware, or naive ET.

## How look-ahead is prevented

* The engine makes one pass over the bars. Decisions use information up to the close of bar t, and orders fill at the open of bar t+1.
* A swing pivot is used only after its k right-hand bars have closed.
* HTF bars carry an `end` time and are used only once that time has passed. Yahoo's 1h feed mixes :00 and :30 bars, so
  `end` waits for the last member bar to close.
* Session levels are added only after their window closes.
* **Tests:** the backtest is re-run on data truncated at four cut points, and again with every bar after a cut
  replaced by random noise. In both cases, every trade closed before the cut must be identical (`tests/test_backtest.py`).

## Layout

| file | purpose |
|---|---|
| `ictbt/config.py` | every rule parameter, in one frozen dataclass |
| `ictbt/features.py` | FVGs, swings, HTF resampling, HTF bias |
| `ictbt/engine.py` | bar loop: levels, confluence, triggers, risk state machine, fills and costs |
| `ictbt/metrics.py` | expectancy (R and $), bootstrap CI, Sharpe, max drawdown, profit factor |
| `run.py` | baseline, time split, ablations, cost sweep, random-entry control, report |

## Trading bot (paper first)

`run_bot.py` trades the same rules live. The bot has no strategy code of its own. On every completed 5m bar it
runs the backtest engine on the trailing 30 days and acts on the order the engine would send. Replaying history
through the bot reproduces the backtest's trades exactly (`tests/test_bot.py`).

```bash
.venv/bin/python run_bot.py                         # paper: free Yahoo bars (~10 min delayed), simulated fills
.venv/bin/python run_bot.py --mode demo --check     # Tradovate demo: log in and show the account, place nothing
.venv/bin/python run_bot.py --mode demo             # Tradovate demo account
```

Safety rails: max 2 trades/day with half size after a loss, a 2% daily loss limit, a 10-contract cap, a flat-by-15:55
rule, and a stale-data check. Create a file named `KILL` in the project folder to flatten and stop. Every
decision is logged to `bot_logs/journal.jsonl`.

**Tradovate status:** `bot/tradovate.py` follows Tradovate's API docs but has not yet run against a real account.
Check it on a demo account first. API access needs Tradovate's API add-on, and many prop firms restrict
automated trading. Check your firm's rules.

**Live trading is never one flag away.** It requires `TRADOVATE_ENV=live`, the `--mode live` flag, and typing a
confirmation phrase at startup. The backtest has shown no edge so far, so paper-trade it first.

### Run the paper bot every weekday (macOS)

```bash
scripts/schedule_paper_bot.sh install     # Mon-Fri, 09:15-16:15 ET, keeps the Mac awake while running
scripts/schedule_paper_bot.sh status
scripts/schedule_paper_bot.sh uninstall
```

To include London: `scripts/schedule_paper_bot.sh install evaluation_fast - both`. The bot then starts at
01:45 ET (10:45pm the evening before in Pacific time) and runs through New York, with a 09:15 ET backup start.
Reinstalling refuses while the bot is running, because it would stop it.

launchd won't wake a sleeping Mac, so also schedule a wake shortly before the start. These examples use
Pacific time and need your password:

```bash
sudo pmset repeat wakeorpoweron MTWRF 06:10:00     # NY only
sudo pmset repeat wakeorpoweron SMTWR 22:40:00     # London + NY (Sun-Thu evenings)
```

### London session (tested; NY-only is the default)

The bot and backtester can also trade the London window, 02:00–05:00 ET:
`run_bot.py --sessions london` or `--sessions both`. It shares the day's 2-trade limit with NY.
On the same 50 days of Yahoo data it did worse than NY alone, so NY stays the default:

| Entry windows | Trades | Win % | Expectancy | Sharpe | Max DD (1%) | Eval pass rate ($2k risk) |
|---|---|---|---|---|---|---|
| NY 09:30–11:00 | 23 | 30% | −0.13R | −0.44 | −6.2% | 7% |
| London 02:00–05:00 | 41 | 20% | −0.40R | −4.70 | −13.5% | 1.5% |
| Both | 58 | 22% | −0.32R | −3.59 | −13.5% | 2% |

London's 95% confidence interval for expectancy is −0.80R to +0.01R. Fifty days is a small sample, so
retest this on the 5-year Databento data before ruling it in or out.

### Trailing stop (on in `evaluation_fast`, the bot's profile)

Once a trade is +1R in profit, the stop moves to break-even. From there it follows 1R behind the best price
reached, and it never moves back. The rule is checked at each 5-minute close and the new stop applies from the
next bar, the same way in the backtest, the paper broker and NinjaTrader (an ATI `CHANGE` order). Exits from a
moved stop are labelled `trail`. Settings: `trail_after_r` (None = off) and `trail_r`. The Tradovate broker can't
move stops yet, so it refuses to run with this profile.

Aug 19 – Dec 7, $2,000 risk, train before Nov 1 / holdout from Nov 1:

| | Train | Holdout | Eval pass rate |
|---|---|---|---|
| NY + London, fixed stop | −0.32R | −0.08R | 3% |
| NY + London, trailing stop | −0.39R | +0.10R | 5% |
| NY only, fixed stop | −0.13R | +0.34R | 8% |
| NY only, trailing stop | −0.05R | +0.48R | 24% |

On Dec 8's paper trade (short, +1.3R before reversing) the trailing stop would have closed at +$551 instead
of −$2,015.50. The samples are small (14–58 trades per cell), so treat these as early readings.

### Learning from trades

```bash
.venv/bin/python scripts/review_trades.py    # post-mortem of every bot trade -> bot_logs/review.md
.venv/bin/python scripts/research.py         # test rule changes on history with a holdout -> RESEARCH.md
```

The review measures each trade: its best and worst move in R, and whether a stopped trade went on to hit its
target (stop too tight) or kept running against it (wrong direction). Then it lists patterns.

Research runs 15 one-idea rule changes, ranks them on the first two-thirds of the data and checks the winner
once on the last third. A change is only a candidate if it beats the current rules on both parts and makes money
on the holdout. Neither script changes the bot. Rules change only by an explicit edit, because a bot that
re-tunes itself on a few dozen trades fits noise. The first run showed this: the best rule on the training data
(3+ confluences, +0.34R per trade) lost −0.64R per trade on the holdout. See [RESEARCH.md](RESEARCH.md).

`research.py --set stops` tests 14 stop placements: tick buffers, ATR buffers and longer lookbacks. On Aug 19 – Dec 4
every wider stop improved the training period but none held up on the holdout: the best on train (1.5 ATR,
+0.04R) made −0.12R on the holdout. On the paper trades of Dec 3–7, even stops 1.5 ATR wider were still hit.
Price swept well past the stops before reaching the targets. See [RESEARCH_STOPS.md](RESEARCH_STOPS.md).

**Paper vs backtest with Yahoo data.** Yahoo serves slightly different values for the same bar from one request
to the next, even 2–3 bars after it closed. Over 8 minutes, opens and closes flipped by 0.25–2 points. A marginal
signal can therefore appear live and not in a later backtest, or the other way round, as on Dec 7. The bot logs
the bars behind every order so this can be checked. NinjaTrader's exchange data doesn't have this problem.

### Shadow bots (paper A/B tests)

```bash
python run_bot.py --profile evaluation_fast --sessions both --shadows
scripts/schedule_paper_bot.sh install evaluation_fast - both shadows
.venv/bin/python scripts/scoreboard.py       # main vs shadows over the same days -> bot_logs/scoreboard.md
```

Five copies of one bot would take identical trades, since the rules are deterministic. Instead, `--shadows`
runs four variants beside the main bot on the same bars, each changing one setting:

| shadow | change from the main bot |
|---|---|
| `ny_only` | New York session only (no London) |
| `half_off_1r` | half the contracts off at +1R, rest to the liquidity target |
| `stop_1_5atr` | stop 1.5 ATR further away |
| `no_trail` | no trailing stop (fixed stop and target) |

Each shadow is paper-only, with its own $50,000 account and journal in `bot_logs/shadows/<name>/`. The main bot's
account, journal and orders are untouched, and an error in a shadow is logged in its own journal only. The data
is downloaded once and shared. The replay test checks every shadow against the backtest, like the main bot.
Each bot gets at most 2 trades a day, so treat differences under ~30 trades per bot as noise.

## Prop-firm evaluation mode

`Config.evaluation()` switches the bot to fixed-dollar risk, with a daily loss cap and a daily profit cap so one big
day can't break a consistency rule. `run_eval.py` replays the strategy through typical $50K evaluation rules
(+$3,000 target, $2,000 end-of-day trailing drawdown, best day ≤ 50% of profit). It reports pass, bust and timeout
rates for several risk sizes, against a no-edge benchmark and a random-entry control. Results go to
**EVALUATION.md**.

```bash
.venv/bin/python run_eval.py --fee <evaluation price>
```

The trailing drawdown matters more than it looks. A coin-flip strategy would pass a fixed-floor evaluation 40% of
the time, but only about 24% of the time against a trailing floor.

## NinjaTrader (prop-firm accounts)

Prop accounts such as Lucid don't get Tradovate API keys, so the bot trades them through NinjaTrader 8. A small
NinjaTrader indicator (`ninjatrader/IctbtBridge.cs`) exports bars and account state. The bot sends orders through
NinjaTrader's Automated Trading Interface. Setup, from a Windows install to a simulator run: **docs/NINJATRADER.md**.
