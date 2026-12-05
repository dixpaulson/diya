"""GER40 M5 scenario sweep. Results in index POINTS (= EUR per 1.0 lot on a EUR1/point CFD).
Usage: python sweep_ger40.py GER40_5m.csv [--spread 1.5]"""
import argparse
import itertools
import pandas as pd
from backtest import load, run, summary

p = argparse.ArgumentParser()
p.add_argument("csv")
p.add_argument("--spread", type=float, default=1.5)
a = p.parse_args()

SKIPS = ["week", "day", "cash"]
data = {s: load(a.csv, vwap_reset="session", skip=s) for s in SKIPS}
half = data["week"].time.iloc[len(data["week"]) // 2]


def go(df, sl, lock, band):
    trig, lk = lock if lock else (0, 0)
    vmin, vmax = band if band else (None, None)
    return run(df, sl=sl, trigger=trig, lock=lk, use_lock=bool(lock), lots=1, contract=1,
               spread=a.spread, vwap_min=vmin, vwap_max=vmax)


def row(skip, sl, lock, band, tr):
    s = summary(tr)
    h1 = tr[tr.open_time < half].profit.sum() if len(tr) else 0
    return dict(skip=skip, sl=sl or "none", lock=f"+{lock[1]}@{lock[0]}" if lock else "none",
                band=f"{band[0]}-{band[1]}" if band else "all", **s,
                net_h1=round(h1, 1), net_h2=round(s.get("net", 0) - h1, 1))


pd.set_option("display.width", 220)
print(f"GER40 M5 {data['week'].time.iloc[0]} -> {data['week'].time.iloc[-1]}, spread {a.spread} pts\n")

# 1) Headline: gold numbers as points vs. DAX-scaled numbers, for each skip rule
heads = [("Gold numbers", 20, (30, 5), (5, 15)), ("Gold numbers, no band", 20, (30, 5), None),
         ("DAX-scaled", 45, (70, 10), (10, 35)), ("DAX-scaled, no band", 45, (70, 10), None)]
rows = [dict(setup=n, **row(s, sl, lk, b, go(data[s], sl, lk, b))) for n, sl, lk, b in heads for s in SKIPS]
print("HEADLINE\n" + pd.DataFrame(rows).to_string(index=False))

# 2) Full grid
grid = []
for s, sl, lk, b in itertools.product(SKIPS, [0, 20, 30, 45, 60, 90],
                                      [None, (30, 5), (70, 10), (100, 20)],
                                      [None, (5, 15), (10, 35), (15, 50), (20, 60), (35, 80)]):
    grid.append(row(s, sl, lk, b, go(data[s], sl, lk, b)))
g = pd.DataFrame(grid)
g.to_csv("sweep_ger40_results.csv", index=False)
cols = ["skip", "sl", "lock", "band", "trades", "win_pct", "net", "pf", "max_dd", "net_h1", "net_h2"]
print("\nTOP 15 BY NET (both halves profitable)")
print(g[(g.net_h1 > 0) & (g.net_h2 > 0)].sort_values("net", ascending=False)[cols].head(15).to_string(index=False))
print("\nAVERAGE NET BY EACH SETTING (across the rest of the grid)")
for c in ["skip", "sl", "lock", "band"]:
    print(g.groupby(c).net.agg(["mean", "median", "max"]).round(0).T.to_string(), "\n")
print(f"Share of grid that is profitable: {100*(g.net>0).mean():.0f}%")
