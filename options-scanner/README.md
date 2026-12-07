# Options Scanner

Scans a watchlist, reads each ticker's **trend** and **volatility regime**, builds real
candidate trades from the option chain, and ranks which strategy fits best. The results
go into an interactive HTML report.

> Educational tool, not financial advice. Data is delayed and probabilities come from a model.

## Quick start

```bash
pip install -r requirements.txt
python scan.py --demo                      # simulated data, to try the report
python scan.py -w watchlist.txt            # scan your watchlist (Yahoo Finance, free)
python scan.py AAPL TSLA SPY --defined-only -o today.html
```

Open the HTML file it writes (default `options_report.html`) in your browser.

| Option | Default | Meaning |
|---|---|---|
| `-w FILE` | | watchlist file |
| `--min-dte / --max-dte` | 21 / 60 | expiration window (days) |
| `--target-dte` | 35 | preferred expiration |
| `--defined-only` | off | drop naked short puts and short strangles |
| `--json FILE` | | also save the raw numbers |

## How it decides

1. **Outlook.** Price vs. 20-day avg, 20-day vs. 50-day avg, price vs. 50-day avg (+1 or −1 each),
   with RSI over 70 or under 30 as a small adjustment. A score of +2 or more is bullish,
   −2 or less is bearish, anything else is neutral.
2. **IV regime.** ATM implied vol compared with 20-day historical vol (IV/HV), plus an
   *IV rank proxy*: where today's IV sits within the past year's range of 20-day realised
   vol. (True IV rank needs historical IV data, which Yahoo doesn't provide.)
   High means IV rank ≥ 50 or IV/HV ≥ 1.25; low means IV rank ≤ 25 and IV/HV ≤ 1.0.
3. **Strategy fit matrix**

   | | IV high (sell premium) | IV normal | IV low (buy premium) |
   |---|---|---|---|
   | Bullish | Bull put spread, short put | Bull put / bull call spread | Long call, bull call spread |
   | Bearish | Bear call spread | Bear call / bear put spread | Long put, bear put spread |
   | Neutral | Iron condor, short strangle | Iron condor, calendar | Calendar, long straddle |

   Earnings before expiry raise the long straddle's fit and add IV-crush warnings to other trades.
4. **Concrete trades.** Strikes are picked by delta from the real chain, e.g. credit spreads
   sell about 0.30 delta and buy about 0.15; condors sell 0.20 and buy 0.08. Prices are bid/ask mids.
5. **Metrics.** Max profit and loss, breakevens, probability of profit (lognormal at ATM IV),
   model expected value, return on risk (margin is estimated for naked positions), liquidity
   (open interest and bid/ask width).
6. **Score (0–100)** = fit × 20 + POP × 30 + return on risk (up to 20), with −15 for
   illiquid trades and −5 for undefined risk.

## Ideas for extending it
- Swap in a real-time data source (Tradier or Schwab API) in `fetch_yahoo`
- Add strategies: covered calls on stock you own, diagonals, ratio spreads, butterflies
- Track real IV history to get a true IV rank
- Backtest the rules on past data
