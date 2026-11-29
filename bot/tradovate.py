"""Tradovate REST broker + WebSocket bar feed.

STATUS: written against Tradovate's public API docs, NOT yet run against a real account.
Verify every call on a DEMO account before anything else (`python run_bot.py --mode demo --check`).

Credentials come from environment variables (put them in a local .env, which git ignores):
    TRADOVATE_USERNAME, TRADOVATE_PASSWORD, TRADOVATE_CID, TRADOVATE_SECRET,
    TRADOVATE_APP_ID (default "ictbt"), TRADOVATE_ACCOUNT (optional account name)
API keys (cid/secret) need Tradovate's API add-on. Many prop firms restrict API/automated trading on
their Tradovate accounts -- check your firm's rules before planning to use this with one.
"""
import json
import os
import threading
import time
import uuid
from typing import Dict, List, Optional

import pandas as pd
import requests

REST = {"demo": "https://demo.tradovateapi.com/v1", "live": "https://live.tradovateapi.com/v1"}
MD_WS = {"demo": "wss://md-demo.tradovateapi.com/v1/websocket", "live": "wss://md.tradovateapi.com/v1/websocket"}
NY = "America/New_York"


class TradovateAPI:
    def __init__(self, env: str = "demo"):
        if env not in REST:
            raise ValueError("env must be 'demo' or 'live'")
        self.env, self.base = env, REST[env]
        self.token = self.md_token = None
        self._expires = 0.0
        self.authenticate()

    def authenticate(self):
        e = os.environ
        body = dict(name=e["TRADOVATE_USERNAME"], password=e["TRADOVATE_PASSWORD"],
                    appId=e.get("TRADOVATE_APP_ID", "ictbt"), appVersion="1.0",
                    cid=int(e["TRADOVATE_CID"]), sec=e["TRADOVATE_SECRET"],
                    deviceId=e.get("TRADOVATE_DEVICE_ID", str(uuid.uuid5(uuid.NAMESPACE_DNS, "ictbt"))))
        r = requests.post(f"{self.base}/auth/accesstokenrequest", json=body, timeout=15)
        r.raise_for_status()
        d = r.json()
        if "accessToken" not in d:
            raise RuntimeError(f"Tradovate auth failed: {d.get('errorText', d)}")
        self.token, self.md_token = d["accessToken"], d["mdAccessToken"]
        self._expires = time.time() + 75 * 60          # tokens last ~90 min; renew early

    def _hdr(self):
        if time.time() > self._expires:
            self.authenticate()
        return {"Authorization": f"Bearer {self.token}", "Accept": "application/json"}

    def get(self, path, **params):
        r = requests.get(f"{self.base}{path}", headers=self._hdr(), params=params, timeout=15)
        r.raise_for_status()
        return r.json()

    def post(self, path, body):
        r = requests.post(f"{self.base}{path}", headers=self._hdr(), json=body, timeout=15)
        r.raise_for_status()
        d = r.json()
        if isinstance(d, dict) and d.get("failureReason"):
            raise RuntimeError(f"{path} rejected: {d.get('failureReason')} {d.get('failureText', '')}")
        return d

    def front_month(self, root: str) -> str:
        """e.g. 'MNQ' -> 'MNQZ6' (Tradovate's suggestion for the most active contract)."""
        return self.get("/contract/suggest", t=root, l=1)[0]["name"]


class TradovateBroker:
    """Same interface as PaperBroker. Entries are market orders with an OCO stop/target bracket."""

    def __init__(self, api: TradovateAPI, root: str = "MNQ"):
        self.api = api
        accts = api.get("/account/list")
        want = os.environ.get("TRADOVATE_ACCOUNT")
        acct = next((a for a in accts if a["name"] == want), None) if want else accts[0]
        if acct is None:
            raise RuntimeError(f"account {want!r} not found; have {[a['name'] for a in accts]}")
        self.account_id, self.account_spec = acct["id"], acct["name"]
        self.symbol = api.front_month(root)
        self.contract_id = api.get("/contract/find", name=self.symbol)["id"]
        self._closed: List[dict] = []
        self._open: Optional[dict] = None             # what we sent, plus equity at entry

    def equity(self) -> float:
        snap = self.api.post("/cashBalance/getcashbalancesnapshot", {"accountId": self.account_id})
        return float(snap["totalCashValue"])

    def position(self) -> int:
        for p in self.api.get("/position/list"):
            if p["accountId"] == self.account_id and p["contractId"] == self.contract_id:
                return int(p["netPos"])
        return 0

    def has_pending(self) -> bool:
        return False                                   # market entries fill immediately

    def place_bracket(self, direction, qty, stop, target, meta=None):
        side, exit_side = ("Buy", "Sell") if direction > 0 else ("Sell", "Buy")
        body = dict(accountSpec=self.account_spec, accountId=self.account_id, action=side, symbol=self.symbol,
                    orderQty=int(qty), orderType="Market", isAutomated=True,
                    bracket1=dict(action=exit_side, orderType="Stop", stopPrice=float(stop)),
                    bracket2=dict(action=exit_side, orderType="Limit", price=float(target)))
        eq = self.equity()
        resp = self.api.post("/order/placeOSO", body)
        self._open = dict(direction=direction, qty=qty, stop=stop, target=target, equity_at_entry=eq,
                          order=resp, **(meta or {}))
        return resp

    def flatten(self, reason, ts=None, price=None):
        if self.position():
            self.api.post("/order/liquidateposition", {"accountId": self.account_id,
                                                       "contractId": self.contract_id, "admin": False})
        self._record_close(ts, reason)

    def on_bar(self, ts, o, h, l, c):
        # the broker manages the bracket; we only notice when the position has gone flat
        if self._open and self.position() == 0:
            self._record_close(ts, "bracket")

    def closed_trades(self) -> List[dict]:
        return list(self._closed)

    def _record_close(self, ts, reason):
        if not self._open:
            return
        time.sleep(1)                                   # let the cash snapshot settle
        o = self._open
        self._closed.append(dict(exit_time=ts, exit_reason=reason, pnl=self.equity() - o["equity_at_entry"],
                                 **{k: v for k, v in o.items() if k not in ("order",)}))
        self._open = None


class TradovateFeed:
    """Streams 5m NQ + ES and 1h NQ bars over Tradovate's market-data WebSocket (md/getChart)."""

    def __init__(self, api: TradovateAPI, roots=("NQ", "ES"), history=9000):   # ~32 days of 5m: the bot needs 30
        import websocket  # websocket-client
        self.api = api
        self.syms = {r: api.front_month(r) for r in roots}
        self._bars: Dict[tuple, Dict[pd.Timestamp, dict]] = {}
        self._sub_ids: Dict[int, tuple] = {}
        self._req: Dict[int, tuple] = {}
        self._lock = threading.Lock()
        self._n = 0
        self._history = history
        self._ready = threading.Event()
        self.ws = websocket.WebSocketApp(MD_WS[api.env], on_message=self._on_msg)
        threading.Thread(target=self.ws.run_forever, daemon=True).start()
        threading.Thread(target=self._heartbeat, daemon=True).start()
        if not self._ready.wait(20):
            raise RuntimeError("market-data websocket did not authorise")
        for root, sym in self.syms.items():
            self._chart(root, sym, 5)
        self._chart("NQ", self.syms["NQ"], 60)

    def _send(self, endpoint, body=None):
        self._n += 1
        self.ws.send(f"{endpoint}\n{self._n}\n\n{'' if body is None else (body if isinstance(body, str) else json.dumps(body))}")
        return self._n

    def _chart(self, root, sym, minutes):
        rid = self._send("md/getChart", dict(symbol=sym, chartDescription=dict(
            underlyingType="MinuteBar", elementSize=minutes, elementSizeUnit="UnderlyingUnits", withHistogram=False),
            timeRange=dict(asMuchAsElements=self._history)))
        self._req[rid] = (root, minutes)

    def _heartbeat(self):
        while True:
            time.sleep(2.5)
            try:
                self.ws.send("[]")
            except Exception:
                pass

    def _on_msg(self, ws, msg):
        if msg == "o":
            self._send("authorize", self.api.md_token)
            return
        if not msg.startswith("a"):
            return
        for m in json.loads(msg[1:]):
            if m.get("i") == 1 and m.get("s") == 200:
                self._ready.set()
            elif m.get("i") in self._req and isinstance(m.get("d"), dict):
                key = self._req[m["i"]]
                for k in ("historicalId", "realtimeId"):
                    if k in m["d"]:
                        self._sub_ids[m["d"][k]] = key
            elif m.get("e") == "chart":
                for ch in m["d"].get("charts", []):
                    key = self._sub_ids.get(ch.get("id"))
                    if key is None:
                        continue
                    with self._lock:
                        store = self._bars.setdefault(key, {})
                        for b in ch.get("bars", []):
                            ts = pd.Timestamp(b["timestamp"]).tz_convert(NY).tz_localize(None)
                            store[ts] = dict(open=b["open"], high=b["high"], low=b["low"], close=b["close"],
                                             volume=b.get("upVolume", 0) + b.get("downVolume", 0))

    def _frame(self, key, now, minutes):
        with self._lock:
            d = dict(self._bars.get(key, {}))
        df = pd.DataFrame.from_dict(d, orient="index").sort_index()
        if df.empty:
            return df
        return df[df.index + pd.Timedelta(minutes=minutes) <= now]

    def bars(self, now):
        nq, es = self._frame(("NQ", 5), now, 5), self._frame(("ES", 5), now, 5)
        idx = nq.index.intersection(es.index)
        return nq.loc[idx], es.loc[idx], self._frame(("NQ", 60), now, 60)
