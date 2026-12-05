"""Shared instrument presets + market-condition features for the analysis scripts."""
import numpy as np
import pandas as pd

PRESETS = {
    "gold": dict(
        load=dict(vwap_reset="toronto17", skip="week"),
        cfg=dict(sl=20, trigger=30, lock=5, use_lock=True, lots=0.01, contract=100, spread=0.30,
                 vwap_min=5, vwap_max=15),
        tz="America/Toronto", unit="$ (0.01 lot)",
        # Toronto-time sessions
        sessions=[("Asia 18-02", lambda h: (h >= 18) | (h < 2)), ("London 02-08", lambda h: (h >= 2) & (h < 8)),
                  ("London+NY 08-12", lambda h: (h >= 8) & (h < 12)), ("NY pm 12-17", lambda h: (h >= 12) & (h < 17))],
    ),
    "ger40": dict(
        load=dict(vwap_reset="session", skip="week"),
        cfg=dict(sl=45, trigger=30, lock=5, use_lock=True, lots=1, contract=1, spread=1.5,
                 vwap_min=35, vwap_max=60),
        tz="Europe/Berlin", unit="points",
        sessions=[("Pre-mkt 01-09", lambda h: h < 9), ("EU 09-14", lambda h: (h >= 9) & (h < 14)),
                  ("EU+US 14-18", lambda h: (h >= 14) & (h < 18)), ("Late 18-22", lambda h: h >= 18)],
    ),
}


def features(df, tz, long_bars=168):
    """Per-bar features known at that bar's close. Index aligns with df."""
    h, l, c = df.high, df.low, df.close
    rng = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    f = pd.DataFrame(index=df.index)
    f["atr14"] = rng.rolling(14).mean()
    f["atr_ratio"] = f.atr14 / rng.rolling(long_bars).mean()
    up, dn = h.diff(), -l.diff()
    pdm = pd.Series(np.where((up > dn) & (up > 0), up, 0.0), index=df.index)
    mdm = pd.Series(np.where((dn > up) & (dn > 0), dn, 0.0), index=df.index)
    atr_w = rng.ewm(alpha=1 / 14, adjust=False).mean()
    pdi = 100 * pdm.ewm(alpha=1 / 14, adjust=False).mean() / atr_w
    mdi = 100 * mdm.ewm(alpha=1 / 14, adjust=False).mean() / atr_w
    f["adx"] = (100 * (pdi - mdi).abs() / (pdi + mdi)).ewm(alpha=1 / 14, adjust=False).mean()
    f["crosses_4h"] = np.sign(df.fast - df.slow).diff().abs().gt(0).astype(int).rolling(
        int(4 * 3600 / df.time.diff().dt.total_seconds().median())).sum()
    ema200 = c.ewm(span=200, adjust=False).mean()
    f["ema200_dist"] = c - ema200
    day = (df.time.diff().dt.total_seconds().fillna(1e9) >= 3600).cumsum()
    f["day_range_atr"] = (h.groupby(day).cummax() - l.groupby(day).cummin()) / f.atr14
    loc = df.time.dt.tz_convert(tz)
    f["hour"] = loc.dt.hour + loc.dt.minute / 60
    return f
