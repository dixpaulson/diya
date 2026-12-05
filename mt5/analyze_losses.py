"""What conditions sit behind losing streaks? Tags every trade with market conditions at entry and
compares trades inside losing streaks (2+ losses in a row) against winners.
Usage: python analyze_losses.py data.csv --preset gold|ger40"""
import argparse
import numpy as np
import pandas as pd
from backtest import load, run
from presets import PRESETS, features

ap = argparse.ArgumentParser()
ap.add_argument("csv")
ap.add_argument("--preset", required=True, choices=PRESETS)
a = ap.parse_args()
P = PRESETS[a.preset]

df = load(a.csv, **P["load"])
tr = run(df, **P["cfg"])
F = features(df, P["tz"])

sig = df.set_index("time").index.get_indexer(tr.open_time) - 1   # signal bar
f = F.iloc[sig].reset_index(drop=True)
d = np.where(tr.dir == "BUY", 1, -1)
ent = F.iloc[sig + 1].reset_index(drop=True)                       # entry bar (for clock time)
tr["session"] = "other"
for name, fn in P["sessions"]:
    tr.loc[fn(ent.hour).to_numpy(), "session"] = name
tr["weekday"] = tr.open_time.dt.tz_convert(P["tz"]).dt.day_name().str[:3]
for col in ["adx", "atr_ratio", "crosses_4h", "day_range_atr"]:
    tr[col] = f[col].round(2)
tr["with_ema200"] = np.where(f.ema200_dist * d > 0, "Yes", "No")
tr["dist_abs"] = tr.dist_vwap.abs()
tr["bars_held"] = ((tr.close_time - tr.open_time).dt.total_seconds()
                   / df.time.diff().dt.total_seconds().median()).astype(int)

loss = tr.profit < 0
sid = (loss != loss.shift()).cumsum()
slen = loss.groupby(sid).transform("size").where(loss, 0)
tr["streak_len"] = slen
tr["group"] = np.select([slen >= 2, loss], ["Loss streak", "Single loss"], "Win")
tr.to_csv(f"{a.preset}_trades_tagged.csv", index=False)

lens = slen[loss].groupby(sid[loss]).first()
print(f"[{a.preset}] {len(tr)} trades, {loss.sum()} losses ({P['unit']}). "
      f"Losing-streak lengths: {lens.value_counts().sort_index().to_dict()}")
worst = sid[loss].value_counts().index[0]
w = tr[sid == worst]
print(f"Longest streak: {len(w)} losses, {w.open_time.iloc[0]} -> {w.close_time.iloc[-1]}, "
      f"{w.profit.sum():.0f}\n")

pd.set_option("display.width", 220)
num = ["adx", "atr_ratio", "crosses_4h", "day_range_atr", "dist_abs", "bars_held", "max_fav"]
print("MEDIANS BY GROUP\n" + tr.groupby("group")[num].median().round(2).to_string() + "\n")


def table(key):
    return tr.groupby(key, observed=True).agg(
        trades=("profit", "size"), win_pct=("profit", lambda x: round(100 * (x >= 0).mean())),
        in_streak_pct=("group", lambda x: round(100 * (x == "Loss streak").mean())),
        net=("profit", lambda x: round(x.sum()))).to_string()


for col in ["session", "weekday", "dir", "with_vwap", "with_ema200"]:
    print(f"--- {col}\n{table(col)}\n")
for col, bins in [("adx", [0, 20, 25, 30, 100]), ("crosses_4h", [-1, 2, 4, 6, 100]),
                  ("atr_ratio", [0, 0.8, 1, 1.25, 1.6, 10]), ("day_range_atr", [0, 6, 10, 15, 25, 1e4])]:
    print(f"--- {col}\n{table(pd.cut(tr[col], bins))}\n")
