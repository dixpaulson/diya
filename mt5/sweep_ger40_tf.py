"""Compare GER40 timeframes (M1, M3, M5, M15, M30, H1) with the same strategy grid.
Usage: python sweep_ger40_tf.py GER_1m.csv GER_3m.csv GER_5m.csv OUTDIR
M15/M30/H1 are resampled from M5. VWAP distance doesn't depend on the timeframe, so the band grid
is the same in points everywhere; SL/lock grids cover tight to wide stops for every timeframe."""
import itertools
import sys
import pandas as pd
from backtest import load, run, summary

m1, m3, m5, out = sys.argv[1:5]
raw5 = pd.read_csv(m5, parse_dates=["datetime"]).set_index("datetime")
files = {"M1": m1, "M3": m3, "M5": m5}
for tf, rule in [("M15", "15min"), ("M30", "30min"), ("H1", "1h")]:
    r = raw5.resample(rule, label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}).dropna()
    files[tf] = f"{out}/GER30_{tf}.csv"
    r.reset_index().to_csv(files[tf], index=False)

BANDS = [None, (10, 35), (20, 60), (35, 60), (35, 80), (50, 100), (60, 120)]
SLS = [0, 30, 45, 60, 90, 120]
LOCKS = [None, (30, 5), (100, 20)]
rows = []
for tf, f in files.items():
    df = load(f, vwap_reset="session", skip="week")
    hr = df.time.dt.tz_convert("Europe/Berlin").dt.hour
    half = df.time.iloc[len(df) // 2]
    med_bar = (df.high - df.low).median()
    for band, sl, lock, hours in itertools.product(BANDS, SLS, LOCKS, ["all", "<18"]):
        allow = (hr < 18).to_numpy() if hours == "<18" else None
        tr = run(df, sl=sl, trigger=lock[0] if lock else 0, lock=lock[1] if lock else 0,
                 use_lock=bool(lock), lots=1, contract=1, spread=1.5, allow=allow,
                 vwap_min=band[0] if band else None, vwap_max=band[1] if band else None)
        s = summary(tr)
        h1 = tr[tr.open_time < half].profit.sum() if len(tr) else 0
        rows.append(dict(tf=tf, med_bar=round(med_bar, 1), band=f"{band[0]}-{band[1]}" if band else "all",
                         sl=sl or "none", lock=f"+{lock[1]}@{lock[0]}" if lock else "none", hours=hours,
                         **s, h1=round(h1), h2=round(s.get("net", 0) - h1)))
    print(tf, "done", flush=True)

g = pd.DataFrame(rows)
g.to_csv("sweep_ger40_tf_results.csv", index=False)
g["robust"] = (g.h1 > 0) & (g.h2 > 0)
pd.set_option("display.width", 220)
order = list(files)
print("\nPER TIMEFRAME, ACROSS THE WHOLE GRID (252 combos each)")
summ = g.groupby("tf").agg(med_bar=("med_bar", "first"), pct_profitable=("net", lambda x: round(100 * (x > 0).mean())),
                           pct_both_halves=("robust", lambda x: round(100 * x.mean())),
                           median_net=("net", "median"), median_pf=("pf", "median"), best_net=("net", "max")).loc[order]
print(summ.round(2).to_string())

print("\nYOUR CURRENT SETUP (35-60, SL45, +5@30) ON EACH TIMEFRAME")
cur = g[(g.band == "35-60") & (g.sl == 45) & (g.lock == "+5@30")]
cols = ["tf", "hours", "trades", "win_pct", "net", "pf", "max_dd", "h1", "h2"]
print(cur.set_index("tf").loc[order].reset_index()[cols].to_string(index=False))

print("\nTOP 3 PER TIMEFRAME (both halves profitable, 80+ trades, ranked by profit factor)")
top = g[g.robust & (g.trades >= 80)].sort_values("pf", ascending=False).groupby("tf").head(3)
cols = ["tf", "band", "sl", "lock", "hours", "trades", "win_pct", "net", "pf", "max_dd", "h1", "h2"]
print(top.set_index("tf").loc[[t for t in order if t in set(top.tf)]].reset_index()[cols].to_string(index=False))
