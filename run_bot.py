"""Run the trading bot.

    python run_bot.py                          # paper: free Yahoo bars + simulated fills (default)
    python run_bot.py --mode demo --check      # Tradovate demo: log in, show account/symbols, place nothing
    python run_bot.py --mode demo              # Tradovate demo account (fake money)
    python run_bot.py --replay 2026-10-01      # replay data/ through the bot from a date (dev check)

Live (real money) is deliberately not one flag away. It needs all three:
    TRADOVATE_ENV=live in your environment, the --mode live flag, and typing the confirmation phrase.
Stop at any time with Ctrl-C, or create a file named KILL in this folder: the bot flattens and exits.
"""
import argparse
import os
import pickle
import time
from pathlib import Path

import pandas as pd

from bot.brokers import PaperBroker
from bot.runner import BotConfig, TradingBot
from ictbt.config import Config

ROOT = Path(__file__).resolve().parent
CONFIRM = "I ACCEPT REAL-MONEY RISK"
# profile -> (strategy config, contract cap). MNQ contracts; the cap must allow the profile's risk.
PROFILES = {
    "standard": lambda: (Config(), 10),
    "evaluation": lambda: (Config.evaluation(), 20),
    "evaluation_fast": lambda: (Config.evaluation_fast(), 100),
}


def load_dotenv(path=ROOT / ".env"):
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def now_et():
    return pd.Timestamp.now(tz="America/New_York").tz_localize(None)


def replay(start, cfg, bcfg):
    from ictbt.data import load_pair
    nq, es, htf = load_pair(ROOT / "data")
    broker = PaperBroker(cfg)
    bot = TradingBot(broker, cfg, bcfg)
    steps = nq.index[nq.index >= pd.Timestamp(start)]
    bot.last_bar = nq.index[nq.index < steps[0]][-1]
    for ts in steps:
        bot._step(ts, nq, es, htf, None)
    tr = pd.DataFrame(broker.closed_trades())
    print(tr[["entry_time", "direction", "qty", "entry", "exit", "exit_reason", "pnl"]].to_string() if len(tr) else "no trades")
    print(f"equity {broker.equity():,.2f}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["paper", "demo", "live"], default="paper")
    ap.add_argument("--check", action="store_true", help="connect and print account info, then exit")
    ap.add_argument("--replay", metavar="START_DATE")
    ap.add_argument("--poll", type=float, default=None, help="seconds between polls")
    ap.add_argument("--until", metavar="HH:MM", help="exit cleanly at this ET time (for scheduled runs)")
    ap.add_argument("--not-before", metavar="YYYY-MM-DD", help="exit immediately before this date (ET); "
                    "lets a weekday schedule start on a later day")
    ap.add_argument("--profile", choices=list(PROFILES), default="standard",
                    help="risk profile: standard (1%%), evaluation ($200), evaluation_fast ($2,000)")
    args = ap.parse_args()
    load_dotenv()
    if args.not_before and now_et().date() < pd.Timestamp(args.not_before).date():
        print(f"{now_et():%Y-%m-%d %H:%M} ET: scheduled to start on {args.not_before}; not running today.")
        return
    cfg, max_contracts = PROFILES[args.profile]()
    bcfg = BotConfig(log_dir=str(ROOT / "bot_logs"), kill_file=str(ROOT / "KILL"), max_contracts=max_contracts)
    print(f"Risk profile: {args.profile}")

    if args.replay:
        return replay(args.replay, cfg, bcfg)

    if args.mode == "paper":
        from bot.feeds import YahooFeed
        state = ROOT / "bot_logs" / "paper_broker.pkl"
        broker = pickle.loads(state.read_bytes()) if state.exists() else PaperBroker(cfg)
        feed, poll, check_stale = YahooFeed(), args.poll or 60, False
        print(f"PAPER mode -- simulated fills, equity ${broker.equity():,.2f}. Yahoo bars are ~10 min delayed.")
    else:
        if args.mode == "live":
            if os.environ.get("TRADOVATE_ENV") != "live":
                raise SystemExit("Refusing live mode: set TRADOVATE_ENV=live yourself first.")
            print("LIVE MODE: this sends REAL orders with REAL money to your Tradovate account.")
            if input(f'Type "{CONFIRM}" to continue: ').strip() != CONFIRM:
                raise SystemExit("Not confirmed. Exiting.")
        from bot.tradovate import TradovateAPI, TradovateBroker, TradovateFeed
        api = TradovateAPI(args.mode)
        broker = TradovateBroker(api, cfg.instrument.name)
        print(f"{args.mode.upper()} account {broker.account_spec} (id {broker.account_id}), trading {broker.symbol}, "
              f"equity ${broker.equity():,.2f}, position {broker.position()}")
        if args.check:
            return
        feed, poll, check_stale, state = TradovateFeed(api), args.poll or 5, True, None

    bot = TradingBot(broker, cfg, bcfg, check_stale=check_stale)
    print(f"Running. Journal: {bcfg.log_dir}/journal.jsonl. Create a file named KILL here to flatten and stop.")
    try:
        while True:
            now = now_et()
            if args.until and now.strftime("%H:%M") >= args.until:
                bot.log("scheduled_stop", ts=now, equity=broker.equity(), position=broker.position())
                print(f"{now:%H:%M} scheduled stop. Equity ${broker.equity():,.2f}, position {broker.position()}")
                break
            try:
                nq, es, htf = feed.bars(now)
                if len(nq):
                    order = bot.on_bars(nq, es, htf, now)
                    if order:
                        print(f"{now:%H:%M:%S} ORDER {order}")
                    if state:
                        state.write_bytes(pickle.dumps(broker))
            except SystemExit:
                raise
            except Exception as e:                      # keep running through transient feed/API errors
                bot.log("error", ts=now, error=repr(e))
                print(f"{now:%H:%M:%S} error: {e!r}")
            time.sleep(poll)
    except KeyboardInterrupt:
        print("Stopped by user. Open positions (if any) were NOT closed -- check your account.")


if __name__ == "__main__":
    main()
