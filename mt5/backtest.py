"""Python replica of EMA_Cross_VWAP_XAUUSD.mq5 for a quick backtest on M15 OHLCV data.

Fill model (bar data only, no ticks):
  * Signals use closed bars; entry/exit at next bar's open.
  * Within a bar: SL is checked first (worst case), then the +$30 lock trigger.
  * $ spread is charged once per trade.
Usage:
  python backtest.py data.csv [--sl 20 | --sl 0 for none] [--no-lock] [--vwap-min 5 --vwap-max 15]
"""
import argparse
import numpy as np
import pandas as pd

CONTRACT = 100  # 1 lot XAUUSD = 100 oz -> $1 move = $100/lot


def load(csv, fast_n=9, slow_n=21, vwap_reset="toronto17", skip="week"):
    """vwap_reset: "toronto17" (gold: 17:00 Toronto) or "session" (first bar after a >=1h gap).
    skip (bar on which no trade is opened): "week" (first bar after >=12h gap), "day" (first bar
    after >=1h gap), "cash" (09:00 Frankfurt bar), or "none"."""
    df = pd.read_csv(csv)
    df["time"] = pd.to_datetime(df["datetime"], utc=True)
    df = df.sort_values("time").reset_index(drop=True)
    df["fast"] = df.close.ewm(span=fast_n, adjust=False).mean()
    df["slow"] = df.close.ewm(span=slow_n, adjust=False).mean()
    gap = df.time.diff().dt.total_seconds().fillna(1e9)
    if vwap_reset == "session":
        day = (gap >= 3600).cumsum()
    else:  # 17:00 Toronto (usual broker server midnight)
        day = (df.time.dt.tz_convert("America/Toronto") + pd.Timedelta(hours=7)).dt.date
    tp = (df.open + df.high + df.low + df.close) / 4
    vol = df.volume.clip(lower=1)
    df["vwap"] = (tp * vol).groupby(day).cumsum() / vol.groupby(day).cumsum()
    berlin = df.time.dt.tz_convert("Europe/Berlin")
    df["skip"] = {"week": gap >= 12 * 3600, "day": gap >= 3600,
                  "cash": (berlin.dt.hour == 9) & (berlin.dt.minute == 0),
                  "none": pd.Series(False, index=df.index)}[skip].to_numpy()
    return df


def run(df, sl=20.0, trigger=30.0, lock=5.0, use_lock=True, lots=0.01, spread=0.30,
        reverse=True, vwap_min=None, vwap_max=None, slow_n=21, contract=CONTRACT, allow=None):
    """allow: optional bool array, entry permitted at bar i (signal bar i-1).
    sl=None or 0 -> no stop loss. vwap_min/max -> only enter when |price-VWAP| in [min, max)."""
    o, h, l = df.open.to_numpy(), df.high.to_numpy(), df.low.to_numpy()
    fast, slow, vwap = df.fast.to_numpy(), df.slow.to_numpy(), df.vwap.to_numpy()
    wk, t = df.skip.to_numpy(), df.time
    has_sl = bool(sl)
    trades, pos = [], None

    def close(i, price, reason, vw_close):
        nonlocal pos
        move = (price - pos["entry"]) * pos["dir"] - spread
        dist = pos["entry"] - pos["vwap"]
        trades.append(dict(
            open_time=pos["time"], dir="BUY" if pos["dir"] > 0 else "SELL", open=pos["entry"],
            vwap_open=round(pos["vwap"], 2), price_vs_vwap="Above" if dist >= 0 else "Below",
            dist_vwap=round(dist, 2), with_vwap="Yes" if dist * pos["dir"] >= 0 else "No",
            close_time=t[i], close=round(price, 2), vwap_close=round(vw_close, 2),
            move_usd=round(move, 2), max_fav=round(pos["mfe"], 2), max_adv=round(pos["mae"], 2),
            profit=round(move * contract * lots, 2), result="WIN" if move >= 0 else "LOSS",
            reason=reason))
        pos = None

    for i in range(slow_n + 2, len(df)):
        if pos:
            d = pos["dir"]
            fav = (h[i] - pos["entry"]) if d > 0 else (pos["entry"] - l[i])
            adv = (pos["entry"] - l[i]) if d > 0 else (h[i] - pos["entry"])
            pos["mae"] = max(pos["mae"], adv)
            stop = pos["sl"]
            sl_hit = stop is not None and ((l[i] <= stop) if d > 0 else (h[i] >= stop))
            if sl_hit:
                px = min(o[i], stop) if d > 0 else max(o[i], stop)  # gap through SL
                pos["mfe"] = max(pos["mfe"], (px - pos["entry"]) * d)
                close(i, px, "Locked SL" if pos["locked"] else "Stop loss", vwap[i])
            else:
                pos["mfe"] = max(pos["mfe"], fav)
                if use_lock and not pos["locked"] and fav >= trigger:
                    pos["sl"] = pos["entry"] + d * lock
                    pos["locked"] = True

        up = fast[i - 2] <= slow[i - 2] and fast[i - 1] > slow[i - 1]
        dn = fast[i - 2] >= slow[i - 2] and fast[i - 1] < slow[i - 1]
        if not (up or dn):
            continue
        sig = 1 if up else -1
        if pos:
            if pos["dir"] == sig:
                continue
            close(i, o[i], "EMA cross back", vwap[i - 1])
            if not reverse:
                continue
        if wk[i] or (allow is not None and not allow[i]):
            continue
        vw = vwap[i - 1]
        dist = abs(o[i] - vw)
        if vwap_min is not None and dist < vwap_min:
            continue
        if vwap_max is not None and dist >= vwap_max:
            continue
        pos = dict(dir=sig, entry=o[i], sl=(o[i] - sig * sl) if has_sl else None, time=t[i],
                   vwap=vw, locked=False, mfe=0.0, mae=0.0)

    if pos:  # mark-to-market anything still open at the end
        close(len(df) - 1, df.close.iloc[-1], "Open at end", vwap[-1])
    return pd.DataFrame(trades)


def summary(tr):
    if tr.empty:
        return dict(trades=0)
    eq = tr.profit.cumsum()
    loss = -tr.profit[tr.profit < 0].sum()
    return dict(
        trades=len(tr), win_pct=round(100 * (tr.profit >= 0).mean(), 1),
        net=round(tr.profit.sum(), 2), avg=round(tr.profit.mean(), 2),
        pf=round(tr.profit[tr.profit > 0].sum() / loss, 2) if loss else np.inf,
        max_dd=round((eq.cummax() - eq).max(), 2),
        worst=round(tr.profit.min(), 2), best=round(tr.profit.max(), 2),
        sl_hits=int((tr.reason == "Stop loss").sum()), lock_hits=int((tr.reason == "Locked SL").sum()))


def stats(x, label):
    s = summary(x)
    if not s["trades"]:
        return f"{label:<28} n=0"
    return (f"{label:<28} n={s['trades']:4d}  win%={s['win_pct']:5.1f}  net=${s['net']:8.2f}  "
            f"avg=${s['avg']:6.2f}  PF={s['pf']:4.2f}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("csv")
    p.add_argument("--fast", type=int, default=9)
    p.add_argument("--slow", type=int, default=21)
    p.add_argument("--sl", type=float, default=20.0, help="0 = no stop loss")
    p.add_argument("--trigger", type=float, default=30.0)
    p.add_argument("--lock", type=float, default=5.0)
    p.add_argument("--no-lock", action="store_true")
    p.add_argument("--lots", type=float, default=0.01)
    p.add_argument("--spread", type=float, default=0.30)
    p.add_argument("--no-reverse", action="store_true")
    p.add_argument("--vwap-min", type=float)
    p.add_argument("--vwap-max", type=float)
    p.add_argument("--out", default="trades.csv")
    a = p.parse_args()

    df = load(a.csv, a.fast, a.slow)
    tr = run(df, a.sl, a.trigger, a.lock, not a.no_lock, a.lots, a.spread, not a.no_reverse,
             a.vwap_min, a.vwap_max, a.slow)
    tr.to_csv(a.out, index=False)
    print(f"Data: {df.time.iloc[0]} -> {df.time.iloc[-1]} ({len(df)} bars)")
    print(stats(tr, "ALL TRADES"), f" maxDD=${summary(tr)['max_dd']}")
    print("\nBy exit reason:")
    for r, g in tr.groupby("reason"):
        print("  " + stats(g, r))
    print("\nBy VWAP position at entry:")
    print("  " + stats(tr[tr.with_vwap == "Yes"], "WITH VWAP (buy>V / sell<V)"))
    print("  " + stats(tr[tr.with_vwap == "No"], "AGAINST VWAP"))
    for d in ("BUY", "SELL"):
        for s in ("Above", "Below"):
            print("  " + stats(tr[(tr.dir == d) & (tr.price_vs_vwap == s)], f"{d} {s.lower()} VWAP"))
