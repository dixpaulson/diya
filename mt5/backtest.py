"""Python replica of EMA_Cross_VWAP_XAUUSD.mq5 for a quick backtest on M15 OHLCV data.

Fill model (bar data only, no ticks):
  * Signals use closed bars; entry/exit at next bar's open (+ spread for buys).
  * Within a bar: SL is checked first (worst case), then the +$30 lock trigger.
  * If a bar both triggers the lock and comes back to the lock level, that counts as a lock-SL exit.
Usage: python backtest.py data.csv [--spread 0.30] [--out trades.csv]
"""
import argparse
import pandas as pd
import numpy as np

p = argparse.ArgumentParser()
p.add_argument("csv")
p.add_argument("--fast", type=int, default=9)
p.add_argument("--slow", type=int, default=21)
p.add_argument("--sl", type=float, default=20.0)
p.add_argument("--trigger", type=float, default=30.0)
p.add_argument("--lock", type=float, default=5.0)
p.add_argument("--lots", type=float, default=0.01)
p.add_argument("--spread", type=float, default=0.30, help="$ spread charged per round trip")
p.add_argument("--no-reverse", action="store_true")
p.add_argument("--out", default="trades.csv")
a = p.parse_args()

df = pd.read_csv(a.csv)
df["time"] = pd.to_datetime(df["datetime"], utc=True)
df = df.sort_values("time").reset_index(drop=True)
o, h, l, c, v = (df[k].to_numpy() for k in ("open", "high", "low", "close", "volume"))
t = df["time"]
fast = df["close"].ewm(span=a.fast, adjust=False).mean().to_numpy()
slow = df["close"].ewm(span=a.slow, adjust=False).mean().to_numpy()

# Daily VWAP reset. Toronto 17:00 = the usual broker "day" boundary (server midnight GMT+2/+3)
day = (t.dt.tz_convert("America/Toronto") + pd.Timedelta(hours=7)).dt.date
tp = (df.open + df.high + df.low + df.close) / 4
vol = df.volume.clip(lower=1)
vwap = ((tp * vol).groupby(day).cumsum() / vol.groupby(day).cumsum()).to_numpy()

gap = t.diff().dt.total_seconds().fillna(0).to_numpy()
week_open = gap >= 12 * 3600       # first bar after the weekend (Sun 6pm Toronto)

CONTRACT = 100  # 1 lot XAUUSD = 100 oz → $1 move = $100/lot
trades, pos = [], None


def close(i, price, reason, vw_close):
    global pos
    move = (price - pos["entry"]) * pos["dir"] - a.spread
    dist = pos["entry"] - pos["vwap"]
    trades.append(dict(
        open_time=pos["time"], dir="BUY" if pos["dir"] > 0 else "SELL", open=pos["entry"],
        vwap_open=round(pos["vwap"], 2), price_vs_vwap="Above" if dist >= 0 else "Below",
        dist_vwap=round(dist, 2), with_vwap="Yes" if dist * pos["dir"] >= 0 else "No",
        close_time=t[i], close=round(price, 2), vwap_close=round(vw_close, 2),
        move_usd=round(move, 2), max_fav=round(pos["mfe"], 2), max_adv=round(pos["mae"], 2),
        profit=round(move * CONTRACT * a.lots, 2), result="WIN" if move >= 0 else "LOSS",
        reason=reason))
    pos = None


for i in range(a.slow + 2, len(df)):
    # 1) intrabar management of an open position
    if pos:
        d = pos["dir"]
        fav = (h[i] - pos["entry"]) if d > 0 else (pos["entry"] - l[i])
        adv = (pos["entry"] - l[i]) if d > 0 else (h[i] - pos["entry"])
        pos["mae"] = max(pos["mae"], adv)
        sl_hit = (l[i] <= pos["sl"]) if d > 0 else (h[i] >= pos["sl"])
        if sl_hit:
            px = min(o[i], pos["sl"]) if d > 0 else max(o[i], pos["sl"])  # gap through SL
            pos["mfe"] = max(pos["mfe"], (px - pos["entry"]) * d)
            close(i, px, "Locked SL" if pos["locked"] else "Stop loss", vwap[i])
        else:
            pos["mfe"] = max(pos["mfe"], fav)
            if not pos["locked"] and fav >= a.trigger:
                pos["sl"] = pos["entry"] + d * a.lock
                pos["locked"] = True
                # did price come back to the lock level in the same bar after the trigger? (unknown order → assume no)

    # 2) signal from the bar that just closed (i-1 vs i-2), acted on at bar i open
    up = fast[i - 2] <= slow[i - 2] and fast[i - 1] > slow[i - 1]
    dn = fast[i - 2] >= slow[i - 2] and fast[i - 1] < slow[i - 1]
    if not (up or dn):
        continue
    sig = 1 if up else -1
    if pos:
        if pos["dir"] == sig:
            continue
        close(i, o[i], "EMA cross back", vwap[i - 1])
        if a.no_reverse:
            continue
    if week_open[i]:
        continue
    pos = dict(dir=sig, entry=o[i], sl=o[i] - sig * a.sl, time=t[i], vwap=vwap[i - 1],
               locked=False, mfe=0.0, mae=0.0)

tr = pd.DataFrame(trades)
tr.to_csv(a.out, index=False)


def stats(x, label):
    if len(x) == 0:
        return f"{label:<28} n=0"
    w = x[x.move_usd >= 0]
    pf = w.profit.sum() / -x[x.move_usd < 0].profit.sum() if (x.move_usd < 0).any() else np.inf
    return (f"{label:<28} n={len(x):4d}  win%={100*len(w)/len(x):5.1f}  "
            f"net=${x.profit.sum():8.2f}  avg=${x.profit.mean():6.2f}  PF={pf:4.2f}")


print(f"Data: {t.iloc[0]} → {t.iloc[-1]}  ({len(df)} bars), lots={a.lots}, spread=${a.spread}")
print(stats(tr, "ALL TRADES"))
eq = tr.profit.cumsum()
print(f"Max drawdown: ${(eq.cummax() - eq).max():.2f}")
print("\nBy exit reason:")
for r, g in tr.groupby("reason"):
    print("  " + stats(g, r))
print("\nBy VWAP position at entry:")
print("  " + stats(tr[tr.with_vwap == "Yes"], "WITH VWAP (buy>V / sell<V)"))
print("  " + stats(tr[tr.with_vwap == "No"], "AGAINST VWAP"))
for d in ("BUY", "SELL"):
    for s in ("Above", "Below"):
        print("  " + stats(tr[(tr.dir == d) & (tr.price_vs_vwap == s)], f"{d} {s.lower()} VWAP"))
print("\nBy distance from VWAP at entry ($, absolute):")
tr["absd"] = tr.dist_vwap.abs()
for lo, hi in [(0, 5), (5, 15), (15, 30), (30, 1e9)]:
    g = tr[(tr.absd >= lo) & (tr.absd < hi)]
    print("  " + stats(g, f"{lo}-{hi if hi < 1e9 else '+'} from VWAP"))
