# Strategy research

Data: /Users/aahangandhi/Projects/ictbt/data, 2026-08-19 to 2026-12-09 (94 days).
TRAIN: before 2026-11-02. HOLDOUT: 2026-11-02 onward, not used to choose anything.
Base: the bot's current settings ($2,000 fixed risk, NY + London, trailing stop on). Same fills and costs as the backtest.
14 variants tried (targets): with this many, the best train result is partly luck.

## Verdict

**Best on train: NY only, half off at 1R** (+0.03R vs -0.39R current). On the holdout it made +0.35R per trade over 14 trades (current rules: +0.10R over 28). It did NOT hold up on the holdout (or had too few trades / was not profitable there), so the current rules stay.

Evaluation simulator ($50K, +$3,000 target, $2,000 trailing drawdown), whole period:
current rules 4% pass, 96% bust; NY only, half off at 1R: 32% pass, 68% bust.

## All variants

| variant                          |   train trades | train win   |   train exp_r |   train net |   train pf |   train stop_pts |   holdout trades | holdout win   |   holdout exp_r |   holdout net |   holdout pf |   holdout stop_pts |
|:---------------------------------|---------------:|:------------|--------------:|------------:|-----------:|-----------------:|-----------------:|:--------------|----------------:|--------------:|-------------:|-------------------:|
| current rules (NY + London)      |             58 | 33%         |         -0.39 |     -34,827 |       0.43 |               41 |               28 | 54%           |            0.1  |        +6,204 |         1.3  |                 60 |
| cap 1R                           |             56 | 36%         |         -0.33 |     -29,129 |       0.51 |               46 |               28 | 54%           |            0.04 |        +4,309 |         1.21 |                 55 |
| cap 1.25R                        |             58 | 33%         |         -0.35 |     -31,204 |       0.49 |               39 |               28 | 54%           |            0.04 |        +3,685 |         1.18 |                 42 |
| cap 1.5R                         |             58 | 33%         |         -0.36 |     -33,301 |       0.46 |               37 |               28 | 54%           |            0.08 |        +5,666 |         1.27 |                 42 |
| cap 2R                           |             58 | 33%         |         -0.38 |     -34,902 |       0.43 |               39 |               28 | 54%           |            0.07 |        +4,884 |         1.23 |                 47 |
| cap 3R                           |             58 | 33%         |         -0.37 |     -33,262 |       0.46 |               40 |               28 | 54%           |            0.1  |        +5,976 |         1.28 |                 54 |
| cap 1.5R, no trailing stop       |             57 | 28%         |         -0.38 |     -33,464 |       0.51 |               46 |               28 | 46%           |            0.1  |        +6,282 |         1.25 |                 55 |
| cap 2R, no trailing stop         |             58 | 26%         |         -0.36 |     -35,914 |       0.5  |               46 |               29 | 41%           |            0.12 |        +7,656 |         1.27 |                 57 |
| half off at 1R, rest to target   |             56 | 36%         |         -0.35 |     -31,126 |       0.48 |               42 |               28 | 54%           |            0.08 |        +5,558 |         1.26 |                 60 |
| half off at 1.5R, rest to target |             58 | 33%         |         -0.36 |     -32,653 |       0.47 |               41 |               28 | 54%           |            0.1  |        +6,316 |         1.3  |                 60 |
| half off at 2R, rest to target   |             58 | 33%         |         -0.38 |     -34,823 |       0.43 |               41 |               28 | 54%           |            0.09 |        +5,806 |         1.28 |                 60 |
| NY only                          |             24 | 50%         |         -0.05 |        +348 |       1.02 |               68 |               14 | 57%           |            0.48 |       +12,181 |         2.34 |                146 |
| NY only, half off at 1R          |             23 | 57%         |          0.03 |      +3,044 |       1.18 |               69 |               14 | 57%           |            0.35 |        +8,477 |         1.93 |                146 |
| NY only, cap 1.5R                |             24 | 50%         |          0    |      +3,084 |       1.17 |               61 |               14 | 57%           |            0.45 |       +10,373 |         2.14 |                 92 |
| NY only, cap 2R                  |             24 | 50%         |          0.01 |      +3,299 |       1.18 |               63 |               14 | 57%           |            0.35 |        +8,608 |         1.95 |                115 |

`exp_r` = average result per trade in R (1R = the amount risked). `pf` = profit factor.
`stop_pts` = average stop distance in NQ points. Risk is a fixed $2,000 either way: a wider stop means fewer contracts.
