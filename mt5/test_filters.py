"""Test filters suggested by the losing-streak analysis, half by half.
Usage: python test_filters.py GER40_5m.csv"""
import sys
import numpy as np
import pandas as pd
from backtest import load, run, summary

CFG = dict(sl=45, trigger=30, lock=5, use_lock=True, lots=1, contract=1, spread=1.5,
           vwap_min=35, vwap_max=60)
df = load(sys.argv[1], vwap_reset="session", skip="week")
h, l, c = df.high, df.low, df.close
rng = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
atr = rng.rolling(14).mean()
atr_ratio = (atr / rng.rolling(168).mean()).shift(1)          # known at signal-bar close
day = (df.time.diff().dt.total_seconds().fillna(1e9) >= 3600).cumsum()
day_rng_atr = ((h.groupby(day).cummax() - l.groupby(day).cummin()) / atr).shift(1)
crosses = np.sign(df.fast - df.slow).diff().abs().gt(0).astype(int).rolling(48).sum().shift(1)
hr = df.time.dt.tz_convert("Europe/Berlin").dt.hour + df.time.dt.tz_convert("Europe/Berlin").dt.minute / 60

F = {
    "Baseline (35-60, SL45, +5@30)": None,
    "No entries after 18:00 Berlin": hr < 18,
    "No entries 18:00-22:00 or before 09:30": (hr < 18) & (hr >= 9.5),
    "Skip low volatility (ATR ratio < 0.8)": atr_ratio >= 0.8,
    "Skip extended day (range > 15 ATR)": day_rng_atr <= 15,
    "Skip chop (5+ EMA crosses in 4h)": crosses < 5,
    "After 18:00 only if ATR ratio >= 0.8": (hr < 18) | (atr_ratio >= 0.8),
    "No 18-22 + skip ATR ratio < 0.8": (hr < 18) & (atr_ratio >= 0.8),
}
half = df.time.iloc[len(df) // 2]
rows = []
for name, mask in F.items():
    allow = None if mask is None else mask.fillna(False).to_numpy()
    tr = run(df, allow=allow, **CFG)
    s = summary(tr)
    loss = tr.profit < 0
    sid = (loss != loss.shift()).cumsum()
    streaks = loss.groupby(sid).sum()[loss.groupby(sid).first()]
    a, b = tr[tr.open_time < half], tr[tr.open_time >= half]
    rows.append(dict(filter=name, trades=s["trades"], win=s["win_pct"], net=round(s["net"]),
                     pf=s["pf"], max_dd=round(s["max_dd"]), longest_loss_run=int(streaks.max()),
                     runs_3plus=int((streaks >= 3).sum()),
                     h1_net=round(a.profit.sum()), h1_pf=summary(a)["pf"],
                     h2_net=round(b.profit.sum()), h2_pf=summary(b)["pf"]))
pd.set_option("display.width", 220)
print(pd.DataFrame(rows).to_string(index=False))
