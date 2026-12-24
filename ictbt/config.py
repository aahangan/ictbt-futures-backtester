"""Every tunable rule in one place. Defaults are committed *before* looking at results.

See RULES.md for the plain-English version of each parameter.
"""
from dataclasses import dataclass, field, replace
from typing import Optional, Tuple

from .holidays import is_early_close


LONDON_WINDOW = ("02:00", "05:00")      # ET; the London killzone


def _m(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


@dataclass(frozen=True)
class Instrument:
    name: str = "MNQ"
    tick: float = 0.25
    point_value: float = 2.0          # $ per index point (MNQ=2, NQ=20)
    commission_rt: float = 1.50       # $ per contract round trip, incl. exchange/NFA fees


@dataclass(frozen=True)
class Config:
    instrument: Instrument = field(default_factory=Instrument)

    # --- account / risk (rules 10-15) ---
    starting_equity: float = 50_000.0
    risk_pct: float = 0.01                     # rule 15
    # evaluation mode (prop-firm accounts): fixed-dollar risk and daily caps; None = off
    risk_usd: Optional[float] = None           # fixed $ risk per trade instead of risk_pct * equity
    daily_loss_cap_usd: Optional[float] = None    # no new trade once the day is down this much; sizes to fit
    daily_profit_cap_usd: Optional[float] = None  # no new trade once the day is up this much (consistency rules)
    second_trade_size: float = 0.5             # rule 12
    max_trades_per_day: int = 2                # rule 10
    entry_window: Tuple[str, str] = ("09:30", "11:00")   # rule 14, fills must land inside [start, end)
    # more entry windows, e.g. LONDON_WINDOW. They share the day's limits (2 trades, stop after a win):
    # the trading day runs 18:00-18:00 ET, so a London trade and an NY trade fall on the same day.
    extra_windows: Tuple[Tuple[str, str], ...] = ()
    flat_time: str = "15:55"                   # anything still open is closed at market
    early_flat_time: str = "12:45"             # the same on early-close days (ictbt/holidays.py)

    # --- fills / costs ---
    slippage_ticks_market: int = 1             # market entries, stops, time exits
    target_trade_through_ticks: int = 1        # limit target fills only if price trades 1 tick beyond
    same_bar_stop_first: bool = True           # if stop & target both inside one bar -> assume stop

    # --- structure ---
    swing_k: int = 3                           # fractal pivot: k bars each side; confirmed k bars later
    atr_len: int = 14
    min_fvg_atr: float = 0.10                  # LTF FVG must be >= 0.10 * ATR
    min_leg_atr: float = 2.0                   # OTE leg must span >= 2 ATR

    # --- HTF bias (step 1) ---
    bias_tfs: Tuple[str, ...] = ("1D", "4h", "1h")
    bias_lookback_bars: int = 10               # FVG respect/disrespect events counted over last N HTF bars
    htf_fvg_max_age: int = 60                  # HTF bars an FVG stays tracked
    bias_min_agree: int = 2                    # >=2 TFs agree and none oppose -> trend, else range

    # --- range mode (step 1a) ---
    range_tf: str = "15min"
    range_lookback_bars: int = 16              # dealing range = last 16 completed 15m bars (4h)

    # --- key levels / confluence (steps 3-4) ---
    ote_low: float = 0.618
    ote_high: float = 0.886
    key_open_tol_atr: float = 0.25             # "touching" a key open = within 0.25 ATR
    daily_open_time: str = "18:00"             # Globex open; set "00:00" for midnight open
    use_htf_fvg_confluence: bool = True
    min_confluence: int = 2                    # step 4: 2+ distinct level types
    setup_window: int = 6                      # bars (30m on 5m) a level touch stays valid for a trigger

    # --- triggers (step 6) ---
    triggers: Tuple[str, ...] = ("ifvg", "wick", "smt")
    ifvg_lookback: int = 12                    # opposing FVG must have formed in last N bars
    ifvg_min_body: float = 0.6                 # displacement: body / range
    wick_min_frac: float = 0.5                 # rejection: wick / range
    smt_lookback: int = 12                     # new N-bar low/high in one index but not the other
    smt_confirm_bars: int = 3                  # confirmation close beyond SMT bar within N bars

    # --- stops / targets (steps 8-9) ---
    stop_buffer_ticks: int = 2
    stop_buffer_atr: float = 0.0               # extra buffer beyond the extreme, in ATR (0 = off; research option)
    # trailing stop (user's rule, Dec 8): once price has moved trail_after_r R in the trade's favour, the stop
    # follows trail_r R behind the best price reached, and never moves back. With 1.0/1.0 the stop goes to
    # break-even at +1R, then trails 1R behind. Evaluated at each bar close; the new stop applies from the next bar.
    trail_after_r: Optional[float] = None      # None = off (fixed stop, as in REPORT.md)
    trail_r: float = 1.0
    target_cap_r: Optional[float] = None       # take profit at the nearer of the liquidity target and this many R
    # partial take profit (research option; backtest and paper shadow bots only): close partial_frac of the contracts once
    # price trades partial_r R past entry (limit, 1-tick trade-through); the rest runs to the full target
    partial_r: Optional[float] = None
    partial_frac: float = 0.5
    max_stop_atr: float = 4.0                  # skip if stop wider than 4 ATR
    min_rr: float = 1.0                        # skip if nearest draw < 1R away (we do NOT reach for a farther one)
    eq_tol_atr: float = 0.10                   # equal highs/lows tolerance
    eq_lookback_days: int = 3
    htf_fvg_target_days: int = 5
    news_file: Optional[str] = None            # CSV of red-folder event timestamps (ET)
    news_window_min: int = 30
    news_persist_days: int = 3

    # --- research controls ---
    use_bias_filter: bool = True
    random_entries: bool = False               # control: random bar/direction, same stops/targets/risk
    random_seed: int = 0
    random_entry_prob: float = 0.05

    @classmethod
    def evaluation(cls, risk_usd=200.0, daily_loss_cap_usd=400.0, daily_profit_cap_usd=1000.0, **kw) -> "Config":
        """Preset for a $50K prop evaluation with a $2,000 trailing drawdown (see ictbt/evaluation.py)."""
        return cls(risk_usd=risk_usd, daily_loss_cap_usd=daily_loss_cap_usd,
                   daily_profit_cap_usd=daily_profit_cap_usd, **kw)

    @classmethod
    def evaluation_fast(cls, **kw) -> "Config":
        """User-chosen profile: $2,000 risk per trade, sized for a ~10-day median pass on a $50K evaluation
        (run_eval.py). No daily profit cap. With a $2,000 trailing drawdown, one full stop-out reaches the floor."""
        kw.setdefault("trail_after_r", 1.0)     # user's choice (Dec 8): break-even at +1R, then trail 1R behind
        return cls(risk_usd=2000.0, daily_loss_cap_usd=None, daily_profit_cap_usd=None, **kw)

    @property
    def windows(self) -> Tuple[Tuple[str, str], ...]:
        return (self.entry_window,) + tuple(self.extra_windows)

    def flat_minute(self, ts) -> int:
        """Minute of the day after which an open position is closed, on ts's date."""
        return _m(self.early_flat_time if is_early_close(ts) else self.flat_time)

    def in_window(self, minute_of_day: int) -> bool:
        return any(_m(a) <= minute_of_day < _m(b) for a, b in self.windows)

    def with_(self, **kw) -> "Config":
        return replace(self, **kw)
