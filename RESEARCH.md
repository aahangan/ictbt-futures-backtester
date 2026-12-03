# Strategy research

Data: /Users/aahangandhi/Projects/ictbt/data, 2026-08-19 to 2026-12-02 (88 days).
TRAIN: before 2026-10-28. HOLDOUT: 2026-10-28 onward, not used to choose anything.
Base: the bot's current settings ($2,000 fixed risk, NY + London). Same fills and costs as the backtest.
15 variants tried: with this many, the best train result is partly luck.

## Verdict

**Best on train: 3+ confluences** (+0.34R vs -0.30R current). On the holdout it made -0.64R per trade over 15 trades (current rules: +0.02R over 28). It did NOT hold up on the holdout (or had too few trades / was not profitable there), so the current rules stay.

Evaluation simulator ($50K, +$3,000 target, $2,000 trailing drawdown), whole period:
current rules 3% pass, 97% bust; 3+ confluences: 4% pass, 96% bust.

## All variants

| variant                     |   train trades | train win   |   train exp_r |   train net |   train pf |   holdout trades | holdout win   |   holdout exp_r |   holdout net |   holdout pf |
|:----------------------------|---------------:|:------------|--------------:|------------:|-----------:|-----------------:|:--------------|----------------:|--------------:|-------------:|
| current rules (NY + London) |             56 | 23%         |         -0.3  |     -25,506 |       0.64 |               28 | 29%           |            0.02 |        +3,852 |         1.12 |
| NY only                     |             23 | 30%         |         -0.13 |      -2,517 |       0.9  |               14 | 36%           |            0.34 |        +7,484 |         1.56 |
| London only                 |             40 | 20%         |         -0.39 |     -27,386 |       0.5  |               20 | 25%           |           -0.1  |          -283 |         0.99 |
| wider stop: 8-tick buffer   |             55 | 22%         |         -0.34 |     -29,006 |       0.58 |               28 | 29%           |           -0.01 |        +3,042 |         1.1  |
| wider stop: 16-tick buffer  |             50 | 26%         |         -0.14 |      -7,566 |       0.88 |               27 | 33%           |            0.15 |        +7,183 |         1.25 |
| stop beyond 12-bar extreme  |             65 | 25%         |         -0.15 |     -16,832 |       0.79 |               33 | 30%           |           -0.03 |          +384 |         1.01 |
| min reward:risk 1.5         |             47 | 19%         |         -0.22 |     -22,484 |       0.65 |               26 | 23%           |           -0.06 |        -3,002 |         0.91 |
| min reward:risk 2           |             41 | 17%         |         -0.2  |     -18,464 |       0.69 |               24 | 17%           |           -0.22 |       -10,236 |         0.68 |
| 3+ confluences              |             21 | 33%         |          0.34 |      +9,038 |       1.35 |               15 | 13%           |           -0.64 |       -13,787 |         0.33 |
| IFVG trigger only           |             25 | 28%         |         -0.12 |      -1,568 |       0.95 |               13 | 46%           |            0.06 |        -1,758 |         0.86 |
| SMT trigger only            |             40 | 25%         |         -0.06 |      -1,502 |       0.97 |               19 | 21%           |           -0.39 |       -13,139 |         0.42 |
| wick trigger only           |             18 | 17%         |         -0.39 |     -13,120 |       0.56 |               16 | 19%           |            0.01 |        +2,946 |         1.13 |
| no IFVG trigger             |             49 | 22%         |         -0.19 |     -19,614 |       0.69 |               27 | 22%           |           -0.11 |        -3,866 |         0.89 |
| no HTF bias filter          |             70 | 24%         |         -0.12 |     -17,920 |       0.79 |               34 | 26%           |            0.08 |        +9,842 |         1.25 |
| bias needs all 3 timeframes |             58 | 24%         |         -0.23 |     -17,404 |       0.76 |               28 | 32%           |            0.11 |        +5,735 |         1.19 |
| tighter max stop (2.5 ATR)  |             55 | 24%         |         -0.17 |     -19,485 |       0.72 |               28 | 32%           |            0.11 |        +5,735 |         1.19 |

`exp_r` = average result per trade in R (1R = the amount risked). `pf` = profit factor.
