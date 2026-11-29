// IctbtBridge -- NinjaTrader 8 indicator that feeds the ictbt Python bot.
//
// It writes, into  Documents\NinjaTrader 8\ictbt\ :
//   NQ_5m.csv, ES_5m.csv, NQ_1h.csv   completed bars, one row per bar, bar-OPEN time in UTC
//   account_state.json                 balance, open position and a heartbeat for the chosen account
//
// It places NO orders. Orders come from the Python bot through NinjaTrader's Automated Trading
// Interface (order instruction files in Documents\NinjaTrader 8\incoming\).
//
// Install: copy this file to Documents\NinjaTrader 8\bin\Custom\Indicators\, open the NinjaScript
// Editor and press F5 to compile. Then add it to a 5-minute NQ chart loaded with 130+ days of data.
// See docs/NINJATRADER.md.
//
// STATUS: written against the NinjaScript documentation; not yet compiled on a real install.

#region Using declarations
using System;
using System.ComponentModel.DataAnnotations;
using System.Globalization;
using System.IO;
using System.Linq;
using NinjaTrader.Cbi;
using NinjaTrader.Data;
using NinjaTrader.NinjaScript;
#endregion

namespace NinjaTrader.NinjaScript.Indicators
{
    public class IctbtBridge : Indicator
    {
        private string dir;
        private Account account;
        private readonly object stateLock = new object();
        private DateTime lastStateWrite = DateTime.MinValue;
        private static readonly string[] Files = { "NQ_5m.csv", "ES_5m.csv", "NQ_1h.csv" };
        private static readonly int[] Minutes = { 5, 5, 60 };

        [NinjaScriptProperty]
        [Display(Name = "ES instrument (e.g. ES 03-27)", Order = 1, GroupName = "ictbt")]
        public string EsInstrument { get; set; }

        [NinjaScriptProperty]
        [Display(Name = "Account (e.g. Sim101)", Order = 2, GroupName = "ictbt")]
        public string AccountName { get; set; }

        [NinjaScriptProperty]
        [Display(Name = "Traded instrument (e.g. MNQ 03-27)", Order = 3, GroupName = "ictbt")]
        public string TradeInstrument { get; set; }

        protected override void OnStateChange()
        {
            if (State == State.SetDefaults)
            {
                Name = "IctbtBridge";
                Description = "Exports NQ/ES bars and account state for the ictbt Python bot. Places no orders.";
                Calculate = Calculate.OnBarClose;
                IsOverlay = true;
                EsInstrument = "ES 03-27";
                AccountName = "Sim101";
                TradeInstrument = "MNQ 03-27";
            }
            else if (State == State.Configure)
            {
                AddDataSeries(EsInstrument, BarsPeriodType.Minute, 5);   // BarsInProgress 1: ES 5m
                AddDataSeries(BarsPeriodType.Minute, 60);                  // BarsInProgress 2: chart instrument 1h
            }
            else if (State == State.DataLoaded)
            {
                dir = Path.Combine(NinjaTrader.Core.Globals.UserDataDir, "ictbt");
                Directory.CreateDirectory(dir);
                foreach (string f in Files)
                    File.WriteAllText(Path.Combine(dir, f), "ts,open,high,low,close,volume\n");

                lock (Account.All)
                    account = Account.All.FirstOrDefault(a => a.Name == AccountName);
                if (account == null)
                {
                    Print("IctbtBridge: account '" + AccountName + "' not found -- check the indicator settings.");
                }
                else
                {
                    account.PositionUpdate += OnPositionUpdate;
                    account.ExecutionUpdate += OnExecutionUpdate;
                    account.AccountItemUpdate += OnAccountItemUpdate;
                    WriteState();
                }
            }
            else if (State == State.Terminated)
            {
                if (account != null)
                {
                    account.PositionUpdate -= OnPositionUpdate;
                    account.ExecutionUpdate -= OnExecutionUpdate;
                    account.AccountItemUpdate -= OnAccountItemUpdate;
                }
            }
        }

        protected override void OnBarUpdate()
        {
            if (dir == null || CurrentBars[BarsInProgress] < 0)
                return;
            int i = BarsInProgress;
            // NinjaTrader stamps bars with their CLOSE time in the platform time zone; ictbt wants open time in UTC.
            DateTime openLocal = Times[i][0].AddMinutes(-Minutes[i]);
            DateTime openUtc = TimeZoneInfo.ConvertTimeToUtc(DateTime.SpecifyKind(openLocal, DateTimeKind.Unspecified),
                                                             NinjaTrader.Core.Globals.GeneralOptions.TimeZoneInfo);
            string line = string.Format(CultureInfo.InvariantCulture, "{0:yyyy-MM-ddTHH:mm:ss}Z,{1},{2},{3},{4},{5}\n",
                                        openUtc, Opens[i][0], Highs[i][0], Lows[i][0], Closes[i][0], Volumes[i][0]);
            File.AppendAllText(Path.Combine(dir, Files[i]), line);

            if (i == 0 && State == State.Realtime)
                WriteState();
        }

        protected override void OnMarketData(MarketDataEventArgs e)
        {
            // heartbeat while the market is open, so the bot can tell the bridge is alive
            if ((DateTime.UtcNow - lastStateWrite).TotalSeconds >= 2)
                WriteState();
        }

        private void OnPositionUpdate(object sender, PositionEventArgs e) { WriteState(); }
        private void OnExecutionUpdate(object sender, ExecutionEventArgs e) { WriteState(); }
        private void OnAccountItemUpdate(object sender, AccountItemEventArgs e) { WriteState(); }

        private void WriteState()
        {
            if (account == null || dir == null)
                return;
            lock (stateLock)
            {
                try
                {
                    double cash = account.Get(AccountItem.CashValue, Currency.UsDollar);
                    double netLiq = account.Get(AccountItem.NetLiquidation, Currency.UsDollar);
                    double realized = account.Get(AccountItem.RealizedProfitLoss, Currency.UsDollar);
                    int qty = 0;
                    double avg = 0;
                    lock (account.Positions)
                    {
                        Position p = account.Positions.FirstOrDefault(x => x.Instrument.FullName == TradeInstrument);
                        if (p != null)
                        {
                            qty = p.MarketPosition == MarketPosition.Long ? p.Quantity
                                : p.MarketPosition == MarketPosition.Short ? -p.Quantity : 0;
                            avg = p.AveragePrice;
                        }
                    }
                    string json = string.Format(CultureInfo.InvariantCulture,
                        "{{\"account\":\"{0}\",\"instrument\":\"{1}\",\"cash_value\":{2},\"net_liquidation\":{3}," +
                        "\"realized_pnl\":{4},\"position\":{5},\"avg_price\":{6},\"updated_utc\":\"{7:yyyy-MM-ddTHH:mm:ss}Z\"}}",
                        AccountName, TradeInstrument, cash, netLiq, realized, qty, avg, DateTime.UtcNow);
                    string tmp = Path.Combine(dir, "account_state.tmp");
                    string dst = Path.Combine(dir, "account_state.json");
                    File.WriteAllText(tmp, json);
                    if (File.Exists(dst))
                        File.Replace(tmp, dst, null);
                    else
                        File.Move(tmp, dst);
                    lastStateWrite = DateTime.UtcNow;
                }
                catch (Exception ex)
                {
                    Print("IctbtBridge: could not write account state: " + ex.Message);
                }
            }
        }
    }
}
