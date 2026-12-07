# Strategy research

Data: /Users/aahangandhi/Projects/ictbt/data, 2026-08-19 to 2026-12-06 (91 days).
TRAIN: before 2026-10-30. HOLDOUT: 2026-10-30 onward, not used to choose anything.
Base: the bot's current settings ($2,000 fixed risk, NY + London). Same fills and costs as the backtest.
14 variants tried (stops): with this many, the best train result is partly luck.

## Verdict

**Best on train: buffer 1.5 ATR** (+0.04R vs -0.32R current). On the holdout it made -0.12R per trade over 21 trades (current rules: -0.05R over 30). It did NOT hold up on the holdout (or had too few trades / was not profitable there), so the current rules stay.

Evaluation simulator ($50K, +$3,000 target, $2,000 trailing drawdown), whole period:
current rules 3% pass, 97% bust; buffer 1.5 ATR: 9% pass, 91% bust.

## All variants

| variant                        |   train trades | train win   |   train exp_r |   train net |   train pf |   train stop_pts |   holdout trades | holdout win   |   holdout exp_r |   holdout net |   holdout pf |   holdout stop_pts |
|:-------------------------------|---------------:|:------------|--------------:|------------:|-----------:|-----------------:|-----------------:|:--------------|----------------:|--------------:|-------------:|-------------------:|
| current rules (NY + London)    |             58 | 22%         |         -0.32 |     -28,476 |       0.61 |               46 |               30 | 27%           |           -0.05 |        +1,295 |         1.04 |                 60 |
| buffer 8 ticks                 |             57 | 21%         |         -0.36 |     -31,956 |       0.56 |               45 |               30 | 27%           |           -0.07 |          +482 |         1.01 |                 61 |
| buffer 16 ticks                |             52 | 25%         |         -0.17 |     -10,562 |       0.84 |               47 |               29 | 31%           |            0.07 |        +4,648 |         1.15 |                 61 |
| buffer 24 ticks                |             51 | 25%         |         -0.19 |     -11,805 |       0.81 |               50 |               29 | 28%           |           -0.02 |          -166 |         0.99 |                 63 |
| buffer 32 ticks                |             50 | 26%         |         -0.19 |     -13,078 |       0.79 |               52 |               29 | 28%           |           -0.02 |          -853 |         0.97 |                 68 |
| buffer 48 ticks                |             49 | 27%         |         -0.23 |     -14,758 |       0.76 |               56 |               29 | 28%           |           -0.06 |        -2,691 |         0.92 |                 74 |
| buffer 0.25 ATR                |             52 | 25%         |         -0.21 |     -14,483 |       0.78 |               52 |               29 | 28%           |           -0.06 |        -2,028 |         0.94 |                 72 |
| buffer 0.5 ATR                 |             46 | 28%         |         -0.19 |     -11,252 |       0.8  |               59 |               26 | 35%           |            0.04 |          +454 |         1.02 |                 82 |
| buffer 1 ATR                   |             42 | 33%         |         -0.08 |      -6,141 |       0.87 |               67 |               26 | 35%           |           -0.09 |        -7,765 |         0.72 |                104 |
| buffer 1.5 ATR                 |             34 | 41%         |          0.04 |      +5,088 |       1.15 |               83 |               21 | 38%           |           -0.12 |        -7,348 |         0.68 |                127 |
| beyond 9-bar extreme           |             67 | 24%         |         -0.19 |     -23,324 |       0.72 |               47 |               32 | 25%           |           -0.18 |        -3,537 |         0.9  |                 65 |
| beyond 12-bar extreme          |             68 | 24%         |         -0.18 |     -21,769 |       0.74 |               45 |               34 | 29%           |           -0.06 |          -177 |         1    |                 67 |
| beyond 18-bar extreme          |             68 | 22%         |         -0.22 |     -20,638 |       0.75 |               45 |               34 | 26%           |           -0.26 |       -10,880 |         0.71 |                 67 |
| buffer 0.5 ATR, max stop 6 ATR |             46 | 28%         |         -0.19 |     -11,252 |       0.8  |               59 |               26 | 35%           |            0.04 |          +454 |         1.02 |                 82 |
| buffer 1 ATR, max stop 6 ATR   |             42 | 33%         |         -0.08 |      -6,141 |       0.87 |               67 |               26 | 35%           |           -0.09 |        -7,765 |         0.72 |                104 |

`exp_r` = average result per trade in R (1R = the amount risked). `pf` = profit factor.
`stop_pts` = average stop distance in NQ points. Risk is a fixed $2,000 either way: a wider stop means fewer contracts.
