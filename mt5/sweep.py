"""Run the SL / lock / VWAP-filter scenario grid. Usage: python sweep.py data.csv"""
import sys
import pandas as pd
from backtest import load, run, summary

df = load(sys.argv[1])
rows = []
for vw_label, vmin, vmax in [("All VWAP", None, None), ("5-15 from VWAP", 5, 15)]:
    for sl_label, sl in [("No SL", 0), ("SL 10", 10), ("SL 20", 20), ("SL 35", 35)]:
        for lock_label, use_lock in [("+5 lock @30", True), ("No lock", False)]:
            tr = run(df, sl=sl, use_lock=use_lock, vwap_min=vmin, vwap_max=vmax)
            rows.append(dict(vwap=vw_label, sl=sl_label, lock=lock_label, **summary(tr)))

res = pd.DataFrame(rows)
res.to_csv("sweep_results.csv", index=False)
pd.set_option("display.width", 200)
print(res.to_string(index=False))
