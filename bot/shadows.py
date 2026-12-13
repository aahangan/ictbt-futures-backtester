"""Shadow bots: paper-only variants that run beside the main bot on the same bars.

Each shadow changes ONE setting from the main bot's rules and keeps its own paper account and journal
under bot_logs/shadows/<name>/. They never touch the main bot's account, journal or orders, and an error
in one is logged to its own journal and skipped. Compare them with scripts/scoreboard.py.
"""
import pickle
from pathlib import Path

from bot.brokers import PaperBroker
from bot.runner import BotConfig, TradingBot
from ictbt.config import Config

# name -> (what changes, overrides applied to the main bot's config)
SHADOWS = {
    "ny_only": ("New York session only (no London)", dict(extra_windows=())),
    "half_off_1r": ("half the contracts off at +1R, rest to the liquidity target", dict(partial_r=1.0)),
    "stop_1_5atr": ("stop 1.5 ATR further away", dict(stop_buffer_atr=1.5)),
    "no_trail": ("no trailing stop (fixed stop and target)", dict(trail_after_r=None)),
}


class Shadow:
    def __init__(self, name, desc, cfg: Config, bcfg: BotConfig, root: Path):
        self.name, self.desc = name, desc
        self.dir = root / name
        self.dir.mkdir(parents=True, exist_ok=True)
        self.state = self.dir / "paper_broker.pkl"
        broker = pickle.loads(self.state.read_bytes()) if self.state.exists() else PaperBroker(cfg)
        broker.cfg = cfg
        self.bot = TradingBot(broker, cfg, BotConfig(**{**bcfg.__dict__, "log_dir": str(self.dir)}))

    @property
    def broker(self):
        return self.bot.broker

    def save(self):
        self.state.write_bytes(pickle.dumps(self.broker))


class ShadowSet:
    def __init__(self, main_cfg: Config, bcfg: BotConfig, root: Path, shadows=None):
        self.shadows = [Shadow(n, desc, main_cfg.with_(**kw), bcfg, Path(root))
                        for n, (desc, kw) in (shadows or SHADOWS).items()]

    def on_bars(self, nq, es, htf, now):
        """Step every shadow. Never raises: a shadow's error goes to its own journal only."""
        orders = {}
        for s in self.shadows:
            try:
                o = s.bot.on_bars(nq, es, htf, now)
                if o:
                    orders[s.name] = o
                s.save()
            except SystemExit:
                raise                       # kill switch: stop everything
            except Exception as e:
                try:
                    s.bot.log("error", ts=now, error=repr(e))
                except Exception:
                    pass
        return orders

    def log_all(self, event, **kw):
        for s in self.shadows:
            try:
                s.bot.log(event, equity=s.broker.equity(), position=s.broker.position(), **kw)
            except Exception:
                pass
