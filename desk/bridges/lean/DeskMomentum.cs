// Il portafoglio momentum del desk eseguito da Lean: ordini, margine, commissioni e funding sono i suoi.
// Riceve solo i pesi decisi a mezzanotte e scrive il valore del conto ogni mezzanotte, prima di operare.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using QuantConnect;
using QuantConnect.Algorithm;
using QuantConnect.Brokerages;
using QuantConnect.Data;
using QuantConnect.Orders;
using QuantConnect.Orders.Fees;
using QuantConnect.Orders.Slippage;
using QuantConnect.Securities;

namespace Desk
{
    public class DeskMomentum : QCAlgorithm
    {
        private readonly Dictionary<DateTime, Dictionary<string, decimal>> _plan = new();
        private readonly Dictionary<Symbol, decimal> _slip = new();
        private readonly Dictionary<DateTime, Dictionary<string, decimal>> _slips = new();
        private readonly Dictionary<string, Symbol> _symbols = new();
        private StreamWriter _out;
        private int _orders, _refused;

        public override void Initialize()
        {
            var ci = CultureInfo.InvariantCulture;
            foreach (var line in File.ReadLines(GetParameter("plan")))
            {
                var x = line.Split(',');
                var t = DateTime.ParseExact(x[0], "yyyyMMddHH", ci);
                if (!_plan.ContainsKey(t)) { _plan[t] = new(); _slips[t] = new(); }
                if (x[1].Length == 0) continue;                       // giorno senza posizioni
                _plan[t][x[1]] = decimal.Parse(x[2], NumberStyles.Float, ci);
                _slips[t][x[1]] = decimal.Parse(x[3], NumberStyles.Float, ci);
            }
            SetTimeZone(TimeZones.Utc);
            SetStartDate(_plan.Keys.Min().Date.AddDays(-1));
            SetEndDate(_plan.Keys.Max().Date);
            SetAccountCurrency("USDT", 1_000_000m);
            SetBrokerageModel(BrokerageName.BinanceFutures, AccountType.Margin);
            SetBenchmark(_ => 0);
            var fee = decimal.Parse(GetParameter("fee"), NumberStyles.Float, ci);
            foreach (var s in _plan.Values.SelectMany(p => p.Keys).Distinct().OrderBy(s => s, StringComparer.Ordinal))
            {
                var f = AddCryptoFuture(s, Resolution.Hour, Market.Binance, true, 10m);
                f.SetFeeModel(new Fee(fee));
                f.SetSlippageModel(new Slip(_slip));
                _symbols[s] = f.Symbol;
            }
            _out = new StreamWriter(GetParameter("out"));
        }

        public override void OnData(Slice data)
        {
            if (!_plan.TryGetValue(UtcTime, out var want)) return;
            var equity = Portfolio.TotalPortfolioValue;
            _out.WriteLine(FormattableString.Invariant($"{UtcTime:yyyyMMddHH},{equity}"));
            var todo = new List<(Symbol, decimal)>();
            foreach (var (name, symbol) in _symbols)
            {
                var s = Securities[symbol];
                var w = want.TryGetValue(name, out var x) ? x : 0m;
                if (s.Price == 0m || (w == 0m && !s.Invested)) continue;
                var lot = s.SymbolProperties.LotSize;
                var q = w == 0m ? -s.Holdings.Quantity : Math.Truncate((w * equity / s.Price - s.Holdings.Quantity) / lot) * lot;
                if (q == 0m || (w != 0m && Math.Abs(q * s.Price) < 10m)) continue;
                if (_slips[UtcTime].TryGetValue(name, out var slip)) _slip[symbol] = slip;
                todo.Add((symbol, q));
            }
            foreach (var (symbol, q) in todo.OrderBy(x => Math.Abs(Securities[x.Item1].Holdings.Quantity + x.Item2) - Math.Abs(Securities[x.Item1].Holdings.Quantity)))
            {
                _orders++;
                if (MarketOrder(symbol, q).Status != OrderStatus.Filled) _refused++;
            }
        }

        public override void OnEndOfAlgorithm()
        {
            _out.Dispose();
            Log($"DESK ordini {_orders}, non eseguiti {_refused}, commissioni {Portfolio.TotalFees:F0}, valore finale {Portfolio.TotalPortfolioValue:F0}");
        }

        private sealed class Fee(decimal rate) : FeeModel
        {
            public override OrderFee GetOrderFee(OrderFeeParameters p) =>
                new(new CashAmount(Math.Abs(p.Order.GetValue(p.Security)) * rate, "USDT"));
        }

        private sealed class Slip(Dictionary<Symbol, decimal> of) : ISlippageModel
        {
            public decimal GetSlippageApproximation(Security asset, Order order) => asset.Price * of.GetValueOrDefault(asset.Symbol, 9e-4m);
        }
    }
}
