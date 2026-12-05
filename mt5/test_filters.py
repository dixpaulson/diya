"""Test filters suggested by the losing-streak analysis, half by half.
Usage: python test_filters.py data.csv --preset gold|ger40"""
import argparse
import pandas as pd
from backtest import load, run, summary
from presets import PRESETS, features

ap = argparse.ArgumentParser()
ap.add_argument("csv")
ap.add_argument("--preset", required=True, choices=PRESETS)
a = ap.parse_args()
P = PRESETS[a.preset]

df = load(a.csv, **P["load"])
F = features(df, P["tz"])
prev = F.shift(1)                    # signal-bar values, known when the entry bar opens
hr = F.hour                          # entry bar clock time

filters = {"Baseline": None}
for name, fn in P["sessions"]:
    filters[f"Skip {name}"] = ~fn(hr)
filters["Skip quiet market (ATR ratio < 0.8)"] = prev.atr_ratio >= 0.8
filters["Skip extended day (range > 15 ATR)"] = prev.day_range_atr <= 15
filters["Skip chop (5+ EMA crosses in 4h)"] = prev.crosses_4h < 5
if a.preset == "ger40":
    filters["No entries after 18:00 Berlin"] = hr < 18
    filters["After 18:00 only if ATR ratio >= 0.8"] = (hr < 18) | (prev.atr_ratio >= 0.8)

half = df.time.iloc[len(df) // 2]
rows = []
for name, mask in filters.items():
    allow = None if mask is None else mask.fillna(False).to_numpy()
    tr = run(df, allow=allow, **P["cfg"])
    s = summary(tr)
    loss = tr.profit < 0
    sid = (loss != loss.shift()).cumsum()
    runs = loss.groupby(sid).sum()[loss.groupby(sid).first()]
    h1, h2 = tr[tr.open_time < half], tr[tr.open_time >= half]
    rows.append(dict(filter=name, trades=s["trades"], win=s["win_pct"], net=round(s["net"]),
                     pf=s["pf"], max_dd=round(s["max_dd"]), longest_loss_run=int(runs.max()),
                     runs_3plus=int((runs >= 3).sum()), h1_net=round(h1.profit.sum()),
                     h1_pf=summary(h1)["pf"], h2_net=round(h2.profit.sum()), h2_pf=summary(h2)["pf"]))
pd.set_option("display.width", 220)
print(f"[{a.preset}] units: {P['unit']}")
print(pd.DataFrame(rows).to_string(index=False))
