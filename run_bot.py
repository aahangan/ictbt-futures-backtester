"""Run the trading bot.

    python run_bot.py                          # paper: free Yahoo bars + simulated fills (default)
    python run_bot.py --mode demo --check      # Tradovate demo: log in, show account/symbols, place nothing
    python run_bot.py --mode demo              # Tradovate demo account (fake money)
    python run_bot.py --replay 2026-10-01      # replay data/ through the bot from a date (dev check)
    python run_bot.py --shadows                # paper, plus 4 shadow bots (one changed setting each, own accounts)
    python run_bot.py --mode ninjatrader --check            # NinjaTrader (Windows): show bridge status, no orders
    python run_bot.py --mode ninjatrader --account Sim101   # NinjaTrader's simulator account
        ... --profile evaluation_fast --sessions both --variant half_off_1r     # half off at +1R

Live (real money) is deliberately not one flag away. It needs all three:
    TRADOVATE_ENV=live in your environment, the --mode live flag, and typing the confirmation phrase.
Any NinjaTrader account other than a Sim account (e.g. a prop evaluation) likewise needs
    ICTBT_ALLOW_ACCOUNT=<account name> in your environment and typing the confirmation phrase.
Stop at any time with Ctrl-C, or create a file named KILL in this folder: the bot flattens and exits.
"""
import argparse
import dataclasses
import os
import pickle
import time
from pathlib import Path

import pandas as pd

from bot.brokers import PaperBroker
from bot.runner import BotConfig, TradingBot
from bot.shadows import SHADOWS
from ictbt.config import LONDON_WINDOW, Config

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


def final_bars(feed, now, tries=10, wait_s=30):
    """The last download before the scheduled stop. Yahoo outages are brief, so retry rather than give up."""
    for i in range(tries):
        try:
            return feed.bars(now)
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(wait_s)


def replay(start, cfg, bcfg):
    from ictbt.data import load_pair
    nq, es, htf = load_pair(ROOT / "data")
    # its own log, fresh each time: replayed trades must never reach the live journal the scoreboard reads
    log_dir = Path(bcfg.log_dir) / "replay"
    (log_dir / "journal.jsonl").unlink(missing_ok=True)
    log_dir.mkdir(parents=True, exist_ok=True)
    broker = PaperBroker(cfg)
    bot = TradingBot(broker, cfg, dataclasses.replace(bcfg, log_dir=str(log_dir)))
    steps = nq.index[nq.index >= pd.Timestamp(start)]
    bot.last_bar = nq.index[nq.index < steps[0]][-1]
    for ts in steps:
        bot._step(ts, nq, es, htf, None)
    tr = pd.DataFrame(broker.closed_trades())
    print(tr[["entry_time", "direction", "qty", "entry", "exit", "exit_reason", "pnl"]].to_string() if len(tr) else "no trades")
    print(f"equity {broker.equity():,.2f}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["paper", "demo", "live", "ninjatrader"], default="paper")
    ap.add_argument("--account", default=None, help="NinjaTrader account name (default: NT_ACCOUNT or Sim101)")
    ap.add_argument("--instrument", default=None, help="NinjaTrader instrument (default: front-month MNQ)")
    ap.add_argument("--check", action="store_true", help="connect and print account info, then exit")
    ap.add_argument("--replay", metavar="START_DATE")
    ap.add_argument("--poll", type=float, default=None, help="seconds between polls")
    ap.add_argument("--until", metavar="HH:MM", help="exit cleanly at this ET time (for scheduled runs)")
    ap.add_argument("--not-before", metavar="YYYY-MM-DD", help="exit immediately before this date (ET); "
                    "lets a weekday schedule start on a later day")
    ap.add_argument("--profile", choices=list(PROFILES), default="standard",
                    help="risk profile: standard (1%%), evaluation ($200), evaluation_fast ($2,000)")
    ap.add_argument("--sessions", choices=["ny", "london", "both"], default="ny",
                    help="entry windows: ny (09:30-11:00 ET, default), london (02:00-05:00 ET) or both")
    ap.add_argument("--shadows", action="store_true",
                    help="paper mode: also run the shadow bots in bot/shadows.py on the same bars (own accounts)")
    ap.add_argument("--variant", choices=list(SHADOWS), default=None,
                    help="trade one of the shadow bots' rules instead (NinjaTrader or --replay), e.g. half_off_1r")
    args = ap.parse_args()
    load_dotenv()
    if args.shadows and args.mode != "paper":
        raise SystemExit("--shadows is for paper mode only.")
    if args.variant and args.mode == "paper" and not args.replay:
        raise SystemExit("--variant is for --mode ninjatrader or --replay: in paper mode it would mix with the main "
                         "bot's saved account. Use --shadows to paper trade the variants.")
    if args.not_before and now_et().date() < pd.Timestamp(args.not_before).date():
        print(f"{now_et():%Y-%m-%d %H:%M} ET: scheduled to start on {args.not_before}; not running today.")
        return
    cfg, max_contracts = PROFILES[args.profile]()
    if args.sessions == "london":
        cfg = cfg.with_(entry_window=LONDON_WINDOW)
    elif args.sessions == "both":
        cfg = cfg.with_(extra_windows=(LONDON_WINDOW,))
    if args.variant:
        cfg = cfg.with_(**SHADOWS[args.variant][1])
    bcfg = BotConfig(log_dir=str(ROOT / "bot_logs"), kill_file=str(ROOT / "KILL"), max_contracts=max_contracts)
    print(f"Risk profile: {args.profile}{f', variant: {args.variant}' if args.variant else ''}, entry windows (ET): "
          + ", ".join(f"{a}-{b}" for a, b in cfg.windows))

    if args.replay:
        return replay(args.replay, cfg, bcfg)

    if args.mode == "paper":
        from bot.feeds import YahooFeed
        state = ROOT / "bot_logs" / "paper_broker.pkl"
        broker = pickle.loads(state.read_bytes()) if state.exists() else PaperBroker(cfg)
        broker.cfg = cfg               # the saved account keeps its balance, but always uses today's rules
        feed = YahooFeed(history_dir=ROOT / "bot_logs" / "bars", seed_dir=ROOT / "data")
        poll, check_stale = args.poll or 60, False
        print(f"PAPER mode -- simulated fills, equity ${broker.equity():,.2f}. Yahoo bars are ~10 min delayed.")
    elif args.mode == "ninjatrader":
        from bot.ninjatrader import NinjaTraderBroker, NinjaTraderFeed, front_month
        account = args.account or os.environ.get("NT_ACCOUNT", "Sim101")
        instrument = args.instrument or os.environ.get("NT_INSTRUMENT") or front_month(cfg.instrument.name)
        if not account.lower().startswith("sim"):
            if os.environ.get("ICTBT_ALLOW_ACCOUNT") != account:
                raise SystemExit(f"Refusing account '{account}': set ICTBT_ALLOW_ACCOUNT={account} yourself first.")
            print(f"Account '{account}' is not a NinjaTrader simulator account. Orders will go to it.")
            phrase = f"I ACCEPT RISK ON {account}"
            if input(f'Type "{phrase}" to continue: ').strip() != phrase:
                raise SystemExit("Not confirmed. Exiting.")
        broker = NinjaTraderBroker(account, instrument, cfg=cfg)
        st = broker.state()
        print(f"NINJATRADER account {account}, trading {instrument}, cash ${float(st['cash_value']):,.2f}, "
              f"position {st['position']}, bridge heartbeat {st['updated_utc']}")
        if args.check:
            nq, es, htf = NinjaTraderFeed().bars(now_et())
            print(f"bars: NQ 5m {len(nq)} (last {nq.index[-1] if len(nq) else '-'}), "
                  f"ES 5m {len(es)}, NQ 1h {len(htf)}")
            return
        feed, poll, check_stale, state = NinjaTraderFeed(), args.poll or 2, True, None
    else:
        if args.mode == "live":
            if os.environ.get("TRADOVATE_ENV") != "live":
                raise SystemExit("Refusing live mode: set TRADOVATE_ENV=live yourself first.")
            print("LIVE MODE: this sends REAL orders with REAL money to your Tradovate account.")
            if input(f'Type "{CONFIRM}" to continue: ').strip() != CONFIRM:
                raise SystemExit("Not confirmed. Exiting.")
        if cfg.partial_r is not None:
            raise SystemExit("The Tradovate broker doesn't support the partial take profit. Use --mode ninjatrader.")
        if cfg.trail_after_r is not None:
            raise SystemExit("The Tradovate broker can't move stops yet, and this profile uses a trailing stop. "
                             "Use --mode paper or --mode ninjatrader.")
        from bot.tradovate import TradovateAPI, TradovateBroker, TradovateFeed
        api = TradovateAPI(args.mode)
        broker = TradovateBroker(api, cfg.instrument.name)
        print(f"{args.mode.upper()} account {broker.account_spec} (id {broker.account_id}), trading {broker.symbol}, "
              f"equity ${broker.equity():,.2f}, position {broker.position()}")
        if args.check:
            return
        feed, poll, check_stale, state = TradovateFeed(api), args.poll or 5, True, None

    bot = TradingBot(broker, cfg, bcfg, check_stale=check_stale)
    shadows = None
    if args.shadows:
        from bot.shadows import ShadowSet
        shadows = ShadowSet(cfg, bcfg, ROOT / "bot_logs" / "shadows")
        for sh in shadows.shadows:
            print(f"  shadow {sh.name}: {sh.desc} -- equity ${sh.broker.equity():,.2f}")
    print(f"Running. Journal: {bcfg.log_dir}/journal.jsonl. Create a file named KILL here to flatten and stop.")
    try:
        while True:
            now = now_et()
            if args.until and now.strftime("%H:%M") >= args.until:
                # first catch up on bars missed while the Mac slept, so an open trade still gets its 15:55 exit
                try:
                    nq, es, htf = final_bars(feed, now)
                    if len(nq):
                        bot.on_bars(nq, es, htf, now)
                        if shadows:
                            shadows.on_bars(nq, es, htf, now)
                        if state:
                            state.write_bytes(pickle.dumps(broker))
                except SystemExit:
                    raise
                except Exception as e:
                    bot.log("error", ts=now, error=f"final catch-up before stop: {e!r}")
                bot.log("scheduled_stop", ts=now, equity=broker.equity(), position=broker.position())
                if shadows:
                    shadows.log_all("scheduled_stop", ts=now)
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
                    if shadows:                         # after the main bot; their errors never reach it
                        for name, o in shadows.on_bars(nq, es, htf, now).items():
                            print(f"{now:%H:%M:%S} shadow {name} order: {o['direction']:+d} x{o['qty']}")
            except SystemExit:
                raise
            except Exception as e:                      # keep running through transient feed/API errors
                if type(e).__name__ == "YahooUnavailable":
                    bot.log("feed_unavailable", ts=now, detail=str(e))
                    print(f"{now:%H:%M:%S} {e}")
                else:
                    bot.log("error", ts=now, error=repr(e))
                    print(f"{now:%H:%M:%S} error: {e!r}")
            time.sleep(poll)
    except KeyboardInterrupt:
        print("Stopped by user. Open positions (if any) were NOT closed -- check your account.")


if __name__ == "__main__":
    main()
