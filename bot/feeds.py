"""Bar feeds. A feed returns only *completed* bars, as tz-naive ET bar-open timestamps (ictbt's convention).

    bars(now) -> (nq_5m, es_5m, nq_1h)

YahooFeed is free but delayed (~10 min for CME futures). That is fine for paper forward-testing:
the bot is driven by bar timestamps, not the wall clock, so everything stays causal. It is NOT fine
for live trading -- live uses TradovateFeed.
"""
import os
import time
import warnings
from pathlib import Path
from typing import Optional

import pandas as pd

from ictbt.data import load_csv

NY = "America/New_York"


class YahooUnavailable(RuntimeError):
    pass


def _clean(df: pd.DataFrame) -> pd.DataFrame:
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = [c[0] for c in df.columns]
    df.columns = [c.lower() for c in df.columns]
    df = df[["open", "high", "low", "close", "volume"]].dropna()
    df.index = df.index.tz_convert(NY).tz_localize(None)
    return df[~df.index.duplicated(keep="last")].sort_index()


def completed(df: pd.DataFrame, now: pd.Timestamp, bar: pd.Timedelta) -> pd.DataFrame:
    """Drop the bar that is still forming."""
    return df[df.index + bar <= now]


def drop_newest(df: pd.DataFrame) -> pd.DataFrame:
    """Yahoo's futures data runs ~10-15 min behind, so its newest bar is still forming even when the
    wall clock says it has closed (seen live: a bar's close kept changing 14 min after its end). A bar
    is final only once Yahoo has published the bar after it."""
    return df.iloc[:-1]


class YahooFeed:
    """Downloads the full history once (60 days of 5m, 180 days of 1h), then only the last couple of days
    on each poll, merged into the cached history. Re-downloading 60 days of NQ and ES every minute got the
    bot rate-limited by Yahoo ("possibly delisted" empty responses). The full history is re-fetched every
    `full_refresh_s` in case Yahoo revised older bars.

    With `history_dir`, the 5m bars are also kept on disk, so the bot can see swings older than Yahoo's 60 days,
    as the backtest does. `seed_dir` (the backtest's data/) fills the store the first time."""

    SPECS = {"5m": ("60d", "2d"), "1h": ("180d", "5d")}   # full history, recent window

    def __init__(self, nq="NQ=F", es="ES=F", htf_refresh_s=1800, full_refresh_s=6 * 3600,
                 history_dir: Optional[Path] = None, seed_dir: Optional[Path] = None):
        import yfinance  # noqa: F401  (fail early if missing)
        self.nq, self.es = nq, es
        self.htf_refresh_s, self.full_refresh_s = htf_refresh_s, full_refresh_s
        self.history_dir = Path(history_dir) if history_dir else None
        self.seed_dir = Path(seed_dir) if seed_dir else None
        self._cache = {}                     # (sym, interval) -> (DataFrame, time of last full download)
        self._htf, self._htf_at = None, 0.0

    def _dl(self, sym, period, interval):
        import yfinance as yf
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            df = yf.download(sym, period=period, interval=interval, progress=False, auto_adjust=False)
        if df is None or df.empty:
            # Yahoo sometimes returns nothing for a minute or two ("possibly delisted"); the bot retries next poll
            raise YahooUnavailable(f"Yahoo returned no {interval} data for {sym}; will retry")
        return _clean(df)

    def _series(self, sym, interval):
        full, recent = self.SPECS[interval]
        cached, full_at = self._cache.get((sym, interval), (None, 0.0))
        if cached is None or time.time() - full_at > self.full_refresh_s:
            df, full_at = self._dl(sym, full, interval), time.time()
            if self.history_dir and interval == "5m":
                df = self._with_history(sym, df)
        else:
            new = self._dl(sym, recent, interval)
            # newer download wins on overlap. No trimming: Yahoo's "60d" spans more than 60 calendar days, and
            # the cache only grows by a few hours of bars before the next full download replaces it.
            df = pd.concat([cached[cached.index < new.index[0]], new])
        self._cache[(sym, interval)] = (df, full_at)
        return df

    def _with_history(self, sym, new):
        """Saved bars plus a full download (the download wins where both have a bar), saved back to disk.
        Saving only here is enough: Yahoo can resupply anything newer than the last save for 60 days."""
        name = sym.split("=")[0] + "_5m.csv"
        path = self.history_dir / name
        old = None
        for p in (path, self.seed_dir / name if self.seed_dir else None):
            if p is None or not p.exists():
                continue
            try:
                old = load_csv(p)
                break
            except Exception as e:             # a damaged file must not stop the bot
                print(f"Ignoring unreadable price history {p}: {e!r}")
        df = new if old is None else pd.concat([old, new])
        df = df[~df.index.duplicated(keep="last")].sort_index()
        try:
            self.history_dir.mkdir(parents=True, exist_ok=True)
            out = df[["open", "high", "low", "close", "volume"]].copy()
            out.index = out.index.tz_localize(NY, ambiguous=True, nonexistent="shift_forward").tz_convert("UTC")
            out.index.name = "ts"
            tmp = path.with_suffix(".tmp")
            out.to_csv(tmp)
            os.replace(tmp, path)
        except OSError as e:
            print(f"Could not save price history {path}: {e!r}")
        return df

    def bars(self, now: pd.Timestamp):
        nq = completed(drop_newest(self._series(self.nq, "5m")), now, pd.Timedelta("5min"))
        es = completed(drop_newest(self._series(self.es, "5m")), now, pd.Timedelta("5min"))
        if self._htf is None or time.time() - self._htf_at > self.htf_refresh_s:
            self._htf, self._htf_at = drop_newest(self._series(self.nq, "1h")), time.time()
        idx = nq.index.intersection(es.index)
        return nq.loc[idx], es.loc[idx], completed(self._htf, now, pd.Timedelta("1h"))
