"""What conditions sit behind losing streaks? Tags every trade with market conditions at entry and
compares trades inside losing streaks (2+ losses in a row) against winners.
Usage: python analyze_losses.py GER40_5m.csv"""
import sys
import numpy as np
import pandas as pd
from backtest import load, run

CFG = dict(sl=45, trigger=30, lock=5, use_lock=True, lots=1, contract=1, spread=1.5,
           vwap_min=35, vwap_max=60)

df = load(sys.argv[1], vwap_reset="session", skip="week")
tr = run(df, **CFG)

# ---- market features, all known at the close of the signal bar (bar before entry) ----
h, l, c = df.high, df.low, df.close
tr_range = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
df["atr14"] = tr_range.rolling(14).mean()
df["atr_ratio"] = df.atr14 / tr_range.rolling(14 * 12).mean()          # vs. ~14h average
up, dn = h.diff(), -l.diff()
pdm = np.where((up > dn) & (up > 0), up, 0.0)
mdm = np.where((dn > up) & (dn > 0), dn, 0.0)
atr_w = tr_range.ewm(alpha=1 / 14, adjust=False).mean()
pdi = 100 * pd.Series(pdm).ewm(alpha=1 / 14, adjust=False).mean() / atr_w
mdi = 100 * pd.Series(mdm).ewm(alpha=1 / 14, adjust=False).mean() / atr_w
df["adx"] = (100 * (pdi - mdi).abs() / (pdi + mdi)).ewm(alpha=1 / 14, adjust=False).mean()
cross = np.sign(df.fast - df.slow).diff().abs().gt(0).astype(int)
df["crosses_4h"] = cross.rolling(48).sum()                               # chop: crosses in last 4h
df["ema200"] = c.ewm(span=200, adjust=False).mean()
df["ema200_slope"] = df.ema200.diff(12)                                   # 1h slope
df["vwap_slope"] = df.vwap.diff(12)
day = (df.time.diff().dt.total_seconds().fillna(1e9) >= 3600).cumsum()
df["day_open"] = df.open.groupby(day).transform("first")
df["day_range"] = h.groupby(day).cummax() - l.groupby(day).cummin()
df["day_range_atr"] = df.day_range / df.atr14

idx = df.set_index("time").index
sig = idx.get_indexer(tr.open_time) - 1                                   # signal bar
f = df.iloc[sig].reset_index(drop=True)
d = np.where(tr.dir == "BUY", 1, -1)
berlin = tr.open_time.dt.tz_convert("Europe/Berlin")
tr["hour"] = berlin.dt.hour
tr["session"] = pd.cut(tr.hour, [-1, 8, 13, 17, 24], labels=["Pre-mkt 01-09", "EU 09-14",
                                                              "EU+US 14-18", "Late 18-22"])
tr["weekday"] = berlin.dt.day_name().str[:3]
tr["adx"] = f.adx.round(1)
tr["atr_ratio"] = f.atr_ratio.round(2)
tr["crosses_4h"] = f.crosses_4h
tr["with_ema200"] = np.where((f.close - f.ema200) * d > 0, "Yes", "No")
tr["ema200_slope_with"] = np.where(f.ema200_slope * d > 0, "Yes", "No")
tr["vwap_slope_with"] = np.where(f.vwap_slope * d > 0, "Yes", "No")
tr["with_day_open"] = np.where((f.close - f.day_open) * d > 0, "Yes", "No")
tr["day_range_atr"] = f.day_range_atr.round(1)
tr["bars_held"] = ((tr.close_time - tr.open_time).dt.total_seconds() / 300).astype(int)

# ---- losing streaks ----
loss = tr.profit < 0
streak_id = (loss != loss.shift()).cumsum()
streak_len = loss.groupby(streak_id).transform("size").where(loss, 0)
tr["streak_len"] = streak_len
tr["group"] = np.select([streak_len >= 2, loss], ["Loss streak", "Single loss"], "Win")
tr.to_csv("ger40_trades_tagged.csv", index=False)

lens = streak_len[loss].groupby(streak_id[loss]).first()
print(f"{len(tr)} trades, {loss.sum()} losses. Losing-streak lengths: "
      f"{lens.value_counts().sort_index().to_dict()}")
worst = streak_id[loss].value_counts().index[0]
w = tr[streak_id == worst]
print(f"Longest streak: {len(w)} losses, {w.open_time.iloc[0]} -> {w.close_time.iloc[-1]}, "
      f"{w.profit.sum():.0f} pts\n")

pd.set_option("display.width", 220)
num = ["adx", "atr_ratio", "crosses_4h", "day_range_atr", "dist_vwap", "bars_held", "max_fav"]
tr["dist_vwap"] = tr.dist_vwap.abs()
print("MEDIANS BY GROUP")
print(tr.groupby("group")[num].median().round(2).to_string(), "\n")

cats = ["session", "weekday", "dir", "with_vwap", "with_ema200", "ema200_slope_with",
        "vwap_slope_with", "with_day_open"]
for col in cats:
    t = tr.groupby(col, observed=True).agg(trades=("profit", "size"),
                                           win_pct=("profit", lambda x: round(100 * (x >= 0).mean(), 1)),
                                           in_streak_pct=("group", lambda x: round(100 * (x == "Loss streak").mean(), 1)),
                                           net=("profit", "sum"))
    print(f"--- {col}\n{t.round(0).to_string()}\n")
for col, bins in [("adx", [0, 20, 25, 30, 40, 100]), ("crosses_4h", [-1, 2, 4, 6, 10, 100]),
                  ("atr_ratio", [0, 0.8, 1, 1.25, 1.6, 10]), ("day_range_atr", [0, 6, 10, 15, 25, 1000])]:
    g = tr.groupby(pd.cut(tr[col], bins), observed=True)
    t = g.agg(trades=("profit", "size"), win_pct=("profit", lambda x: round(100 * (x >= 0).mean(), 1)),
              in_streak_pct=("group", lambda x: round(100 * (x == "Loss streak").mean(), 1)),
              net=("profit", "sum"))
    print(f"--- {col}\n{t.round(0).to_string()}\n")
