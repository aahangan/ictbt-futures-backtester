# Running the bot through NinjaTrader 8

The bot keeps all of its strategy logic in Python. NinjaTrader handles the rest:

```
NinjaTrader chart + IctbtBridge indicator  ──bars, balance, position──▶  Documents\NinjaTrader 8\ictbt\
                                                                                 │
                         python run_bot.py --mode ninjatrader  ◀─────────────────┘
                                         │
              order files (ATI "OIF") ───▶  Documents\NinjaTrader 8\incoming\  ──▶  NinjaTrader executes
```

* **Entry:** a market order. When NinjaTrader reports the fill, the bot places a stop and a target as one OCO
  pair, so filling one cancels the other. If the entry doesn't fill within 15 seconds, the bot cancels it
  and flattens.
* **After entry:** NinjaTrader and the broker manage the exits. The bot also flattens at 15:55 ET, and
  whenever a file named `KILL` appears in the project folder.
* **Safety:** the bot refuses to trade if the bridge's heartbeat is more than 30 seconds old, if the indicator is
  set to a different account or instrument, or if the account already holds a position.

**Status:** the Python side is tested against a simulated NinjaTrader folder (`tests/test_ninjatrader.py`).
`ninjatrader/IctbtBridge.cs` has **not been compiled on a real NinjaTrader install yet**. If step 3 shows
errors, send them over.

## 1. Windows and NinjaTrader

1. Get Windows running, for example Parallels Desktop on the Mac. Keep the Mac awake while trading.
2. Install **NinjaTrader 8.1 or later**.
3. Log in. For the Lucid account, use the Tradovate credentials Lucid gives you, after signing their data
   agreement. `Sim101`, NinjaTrader's simulator account, is there either way.

## 2. Turn on the Automated Trading Interface

**Tools → Options → Automated Trading Interface** → tick **AT Interface** → OK.

## 3. Install the bridge indicator

1. Copy `ninjatrader/IctbtBridge.cs` into `Documents\NinjaTrader 8\bin\Custom\Indicators\`.
2. **New → NinjaScript Editor**, then press **F5** to compile. The bottom panel should show no errors.

## 4. Open the chart the bot reads

1. **New → Chart**. Instrument: the NQ front month (e.g. `NQ 03-27`), type **Minute**, value **5**,
   **Days to load: 130**. The bot needs 30 days of 5m bars and 120 days of 1h bars.
2. Right-click the chart → **Indicators** → add **IctbtBridge** and set:
   * **ES instrument**: same expiry as the chart, e.g. `ES 03-27`.
   * **Account**: `Sim101` to start.
   * **Traded instrument**: the MNQ front month, e.g. `MNQ 03-27`. To see the name the bot expects, run the check in step 6.
3. Keep this chart open whenever the bot runs. It also rewrites the bar files each time it loads.

On roll days (8 days before each quarterly expiry), switch the chart, ES and MNQ to the next contract.

## 5. Python on Windows

```bat
git clone https://github.com/aahangan/ictbt-futures-backtester.git
cd ictbt-futures-backtester
py -3.11 -m venv .venv
.venv\Scripts\pip install pandas numpy matplotlib tabulate yfinance requests websocket-client pytest
.venv\Scripts\python -m pytest -q tests
```

If NinjaTrader's folder isn't at `Documents\NinjaTrader 8`, set `NT_DIR` to its full path.

## 6. Check the connection (places no orders)

```bat
.venv\Scripts\python run_bot.py --mode ninjatrader --account Sim101 --check
```

You should see the account, instrument, cash balance, a recent heartbeat, and bar counts. NQ 5m should be
several thousand bars.

## 7. Simulator run

```bat
.venv\Scripts\python run_bot.py --mode ninjatrader --account Sim101 --profile evaluation_fast
```

Run it through the 09:30–11:00 ET window for a few sessions. In NinjaTrader's **Orders** and **Positions** tabs,
check that each entry gets a stop and a target, and that filling one cancels the other. Every decision is also logged
to `bot_logs\journal.jsonl`.

## 8. A prop evaluation account

The bot refuses any non-`Sim` account until you allow that specific account yourself:

```bat
set ICTBT_ALLOW_ACCOUNT=<your Lucid account name>
.venv\Scripts\python run_bot.py --mode ninjatrader --account <your Lucid account name> --profile evaluation_fast
```

Then type the confirmation phrase it shows. Also set the indicator's **Account** to the same name.
