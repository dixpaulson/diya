#!/usr/bin/env python3
"""
Options watchlist scanner.

For each ticker in a watchlist it:
  1. Reads the trend (moving averages, RSI) to decide bullish / bearish / neutral.
  2. Reads the volatility regime (implied vol vs. historical vol, an IV-rank proxy).
  3. Builds concrete candidate trades from the real option chain (strikes chosen by delta).
  4. Scores every candidate on regime fit, probability of profit, return on risk
     and liquidity, then writes an interactive HTML report.

Data: Yahoo Finance via yfinance (free, ~15 min delayed). Use --demo for simulated data.
Educational tool only -- not financial advice.
"""
import argparse
import datetime as dt
import json
import math
import os
import random
import sys

RISK_FREE = 0.04
GRID_POINTS = 601

# ----------------------------------------------------------------------------- math

def ncdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def bs_price(S, K, T, r, sig, typ):
    if S <= 1e-9:
        return K * math.exp(-r * T) if typ == "P" else 0.0
    if T <= 0 or sig <= 0:
        return max(0.0, S - K) if typ == "C" else max(0.0, K - S)
    sq = sig * math.sqrt(T)
    d1 = (math.log(S / K) + (r + 0.5 * sig * sig) * T) / sq
    d2 = d1 - sq
    if typ == "C":
        return S * ncdf(d1) - K * math.exp(-r * T) * ncdf(d2)
    return K * math.exp(-r * T) * ncdf(-d2) - S * ncdf(-d1)


def bs_delta(S, K, T, r, sig, typ):
    if T <= 0 or sig <= 0:
        itm = S > K if typ == "C" else S < K
        return (1.0 if itm else 0.0) * (1 if typ == "C" else -1)
    d1 = (math.log(S / K) + (r + 0.5 * sig * sig) * T) / (sig * math.sqrt(T))
    return ncdf(d1) if typ == "C" else ncdf(d1) - 1.0


def implied_vol(price, S, K, T, r, typ):
    intrinsic = max(0.0, S - K * math.exp(-r * T)) if typ == "C" else max(0.0, K * math.exp(-r * T) - S)
    if price <= intrinsic + 1e-4 or T <= 0:
        return None
    lo, hi = 0.005, 5.0
    if bs_price(S, K, T, r, hi, typ) < price:
        return None
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if bs_price(S, K, T, r, mid, typ) > price:
            hi = mid
        else:
            lo = mid
    return 0.5 * (lo + hi)


def linspace(a, b, n):
    return [a + (b - a) * i / (n - 1) for i in range(n)]

# ----------------------------------------------------------------------------- technicals

def sma(x, n):
    return sum(x[-n:]) / n if len(x) >= n else None


def rsi(x, n=14):
    if len(x) <= n:
        return None
    gains = losses = 0.0
    for a, b in zip(x[-n - 1:-1], x[-n:]):
        d = b - a
        gains += max(d, 0)
        losses += max(-d, 0)
    if losses == 0:
        return 100.0
    rs = gains / losses
    return 100 - 100 / (1 + rs)


def hist_vol(x, n=20):
    if len(x) <= n:
        return None
    rets = [math.log(b / a) for a, b in zip(x[-n - 1:-1], x[-n:]) if a > 0 and b > 0]
    m = sum(rets) / len(rets)
    var = sum((r - m) ** 2 for r in rets) / (len(rets) - 1)
    return math.sqrt(var) * math.sqrt(252)

# ----------------------------------------------------------------------------- data

def _num(v):
    try:
        f = float(v)
        return 0.0 if math.isnan(f) else f
    except (TypeError, ValueError):
        return 0.0


def fetch_yahoo(sym, min_dte, max_dte, target_dte):
    import yfinance as yf

    t = yf.Ticker(sym)
    hist = t.history(period="1y", auto_adjust=False)
    closes = [float(c) for c in hist["Close"].dropna()]
    if len(closes) < 60:
        raise ValueError("not enough price history")
    today = dt.date.today()
    exps = [(e, (dt.date.fromisoformat(e) - today).days) for e in t.options]
    if not exps:
        raise ValueError("no listed options")
    in_range = [e for e in exps if min_dte <= e[1] <= max_dte]
    if not in_range:
        raise ValueError(f"no expiration between {min_dte} and {max_dte} days")
    front = min(in_range, key=lambda e: abs(e[1] - target_dte))
    backs = [e for e in exps if e[1] >= front[1] + 21]
    back = min(backs, key=lambda e: abs(e[1] - (front[1] + 30))) if backs else None

    def chain(exp):
        oc = t.option_chain(exp)
        rows = []
        for typ, df in (("C", oc.calls), ("P", oc.puts)):
            for r in df.itertuples():
                rows.append(dict(type=typ, strike=_num(r.strike), bid=_num(r.bid), ask=_num(r.ask),
                                 last=_num(r.lastPrice), oi=int(_num(r.openInterest)),
                                 volume=int(_num(r.volume)), yiv=_num(r.impliedVolatility)))
        return rows

    earnings = None
    try:
        cal = t.calendar
        ed = cal.get("Earnings Date") if isinstance(cal, dict) else cal.loc["Earnings Date"].iloc[0]
        if isinstance(ed, (list, tuple)):
            ed = ed[0] if ed else None
        if ed is not None:
            earnings = ed if isinstance(ed, dt.date) else ed.date()
            if isinstance(earnings, dt.datetime):
                earnings = earnings.date()
    except Exception:
        earnings = None

    return dict(symbol=sym.upper(), closes=closes, spot=closes[-1],
                front=dict(exp=front[0], dte=front[1], chain=chain(front[0])),
                back=dict(exp=back[0], dte=back[1], chain=chain(back[0])) if back else None,
                earnings=earnings.isoformat() if earnings else None)


DEMO_PROFILES = [
    # symbol, seed, drift (annual), realised vol, implied vol, earnings in N days (or None), liquidity
    ("DEMO-A", 11, 0.9, 0.18, 0.16, None, 1.0),
    ("DEMO-B", 22, 1.1, 0.35, 0.58, None, 1.0),
    ("DEMO-C", 33, -0.9, 0.20, 0.19, None, 1.0),
    ("DEMO-D", 44, -1.0, 0.40, 0.65, None, 1.0),
    ("DEMO-E", 55, 0.0, 0.22, 0.42, 12, 1.0),
    ("DEMO-F", 66, 0.0, 0.25, 0.20, None, 0.05),
]


def demo_data(profile, target_dte):
    sym, seed, drift, rv, iv, earn_days, liq = profile
    rnd = random.Random(seed)
    price = rnd.uniform(40, 300)
    closes = []
    for i in range(252):
        d = drift * (2.0 if i > 190 else 0.3)
        sd = rv / math.sqrt(252)
        price *= math.exp(d / 252 - 0.5 * sd * sd + sd * rnd.gauss(0, 1))
        closes.append(price)
    spot = closes[-1]
    step = 1 if spot < 60 else 2.5 if spot < 200 else 5
    today = dt.date.today()

    def chain(dte):
        rows = []
        T = dte / 365
        k = math.floor(spot * 0.6 / step) * step
        while k <= spot * 1.4:
            for typ in ("C", "P"):
                kiv = max(iv * 0.6, iv * (1 - 0.7 * (k / spot - 1)))
                mid = bs_price(spot, k, T, RISK_FREE, kiv, typ)
                if mid >= 0.02:
                    w = max(0.02, mid * rnd.uniform(0.02, 0.08) / max(liq, 0.2))
                    oi = int(6000 * liq * math.exp(-((k / spot - 1) / 0.12) ** 2) * rnd.uniform(0.5, 1.5))
                    rows.append(dict(type=typ, strike=round(k, 2), bid=round(max(0.0, mid - w / 2), 2),
                                     ask=round(mid + w / 2, 2), last=round(mid, 2), oi=oi,
                                     volume=oi // 10, yiv=kiv))
            k += step
        return rows

    fd, bd = target_dte, target_dte + 28
    return dict(symbol=sym, closes=closes, spot=spot,
                front=dict(exp=(today + dt.timedelta(days=fd)).isoformat(), dte=fd, chain=chain(fd)),
                back=dict(exp=(today + dt.timedelta(days=bd)).isoformat(), dte=bd, chain=chain(bd)),
                earnings=(today + dt.timedelta(days=earn_days)).isoformat() if earn_days else None)


def prepare_chain(rows, spot, dte):
    T = max(dte, 0.5) / 365
    out = []
    for o in rows:
        if not (spot * 0.5 <= o["strike"] <= spot * 1.5):
            continue
        mid = (o["bid"] + o["ask"]) / 2 if o["bid"] > 0 and o["ask"] > 0 else o["last"]
        if mid <= 0:
            continue
        iv = implied_vol(mid, spot, o["strike"], T, RISK_FREE, o["type"])
        if iv is None and o["yiv"] > 0.01:
            iv = o["yiv"]
        if iv is None:
            continue
        spread_pct = (o["ask"] - o["bid"]) / mid if o["bid"] > 0 and o["ask"] > 0 else 1.0
        out.append(dict(o, mid=mid, iv=iv, dte=dte, spread_pct=spread_pct,
                        delta=bs_delta(spot, o["strike"], T, RISK_FREE, iv, o["type"])))
    return out

# ----------------------------------------------------------------------------- strategies

STRATEGIES = {
    "long_call": dict(name="Long Call", risk="defined", bias="bullish",
                      idea="Buy a call. Profits from a strong move up; cheap when IV is low.",
                      hurts="Time decay and falling IV. Needs the move to happen before expiry."),
    "long_put": dict(name="Long Put", risk="defined", bias="bearish",
                     idea="Buy a put. Profits from a strong move down; cheap when IV is low.",
                     hurts="Time decay and falling IV. Needs the move to happen before expiry."),
    "bull_call_spread": dict(name="Bull Call Spread", risk="defined", bias="bullish",
                             idea="Buy a call, sell a higher call. Cheaper, capped bullish bet.",
                             hurts="Stock stays flat or falls. Profit capped at the short strike."),
    "bear_put_spread": dict(name="Bear Put Spread", risk="defined", bias="bearish",
                            idea="Buy a put, sell a lower put. Cheaper, capped bearish bet.",
                            hurts="Stock stays flat or rises. Profit capped at the short strike."),
    "bull_put_spread": dict(name="Bull Put Spread (credit)", risk="defined", bias="bullish",
                            idea="Sell a put, buy a lower put. Collect premium; wins if the stock stays above the short put.",
                            hurts="A sharp drop below the short strike. Sell when IV is rich."),
    "bear_call_spread": dict(name="Bear Call Spread (credit)", risk="defined", bias="bearish",
                             idea="Sell a call, buy a higher call. Collect premium; wins if the stock stays below the short call.",
                             hurts="A sharp rally above the short strike. Sell when IV is rich."),
    "iron_condor": dict(name="Iron Condor", risk="defined", bias="neutral",
                        idea="Bull put spread + bear call spread. Wins if the stock stays in a range and IV falls.",
                        hurts="A big move either way, or IV expanding."),
    "calendar": dict(name="Call Calendar", risk="defined", bias="neutral",
                     idea="Sell a near-term ATM call, buy the same strike further out. Wins from faster decay of the front month and rising IV.",
                     hurts="A big move away from the strike. Profit shown is at front expiry using model prices."),
    "long_straddle": dict(name="Long Straddle", risk="defined", bias="neutral",
                          idea="Buy an ATM call and put. Bets on a big move in either direction, best when IV is cheap.",
                          hurts="Stock stays still; time decay and IV crush (e.g. after earnings)."),
    "short_put": dict(name="Short Put (cash-secured / naked)", risk="undefined", bias="bullish",
                      idea="Sell a put. Collect premium; happy to buy shares at the strike. Same profile as a covered call.",
                      hurts="A crash: loss grows all the way down to zero, minus the premium."),
    "short_strangle": dict(name="Short Strangle", risk="undefined", bias="neutral",
                           idea="Sell an OTM put and an OTM call. High probability premium-selling when IV is rich.",
                           hurts="A big move either way. Loss on the call side is unlimited."),
}

# fit[outlook][vol] -> {strategy: 0..3}
FIT = {
    "bullish": {
        "high": dict(bull_put_spread=3, short_put=3, bull_call_spread=1, long_call=0),
        "normal": dict(bull_put_spread=2, bull_call_spread=2, short_put=2, long_call=1),
        "low": dict(long_call=3, bull_call_spread=3, bull_put_spread=1),
    },
    "bearish": {
        "high": dict(bear_call_spread=3, bear_put_spread=1, long_put=0),
        "normal": dict(bear_call_spread=2, bear_put_spread=2, long_put=1),
        "low": dict(long_put=3, bear_put_spread=3, bear_call_spread=1),
    },
    "neutral": {
        "high": dict(iron_condor=3, short_strangle=3, calendar=1),
        "normal": dict(iron_condor=2, calendar=2, short_strangle=2, long_straddle=1),
        "low": dict(calendar=3, long_straddle=2, iron_condor=1),
    },
}
SELLS_PREMIUM = {"bull_put_spread", "bear_call_spread", "iron_condor", "short_put", "short_strangle"}
BUYS_PREMIUM = {"long_call", "long_put", "long_straddle", "bull_call_spread", "bear_put_spread"}


def pick_delta(chain, typ, target, exclude=None, side=None, ref=None):
    """Option of type typ with delta closest to target. side='above'/'below' ref strike."""
    c = [o for o in chain if o["type"] == typ and o["mid"] >= 0.05]
    if exclude is not None:
        c = [o for o in c if o["strike"] != exclude]
    if side == "above":
        c = [o for o in c if o["strike"] > ref]
    elif side == "below":
        c = [o for o in c if o["strike"] < ref]
    return min(c, key=lambda o: abs(o["delta"] - target)) if c else None


def pick_strike(chain, typ, strike):
    c = [o for o in chain if o["type"] == typ and o["mid"] >= 0.05]
    return min(c, key=lambda o: abs(o["strike"] - strike)) if c else None


def leg(o, qty):
    return dict(type=o["type"], strike=o["strike"], qty=qty, price=o["mid"], iv=o["iv"], dte=o["dte"],
                bid=o["bid"], ask=o["ask"], oi=o["oi"], delta=o["delta"], spread_pct=o["spread_pct"])


def build(key, front, back, spot):
    f = front
    if key == "long_call":
        a = pick_delta(f, "C", 0.60); return [leg(a, 1)] if a else None
    if key == "long_put":
        a = pick_delta(f, "P", -0.60); return [leg(a, 1)] if a else None
    if key == "bull_call_spread":
        a = pick_delta(f, "C", 0.60)
        b = a and pick_delta(f, "C", 0.30, side="above", ref=a["strike"])
        return [leg(a, 1), leg(b, -1)] if a and b else None
    if key == "bear_put_spread":
        a = pick_delta(f, "P", -0.60)
        b = a and pick_delta(f, "P", -0.30, side="below", ref=a["strike"])
        return [leg(a, 1), leg(b, -1)] if a and b else None
    if key == "bull_put_spread":
        s = pick_delta(f, "P", -0.30)
        l = s and pick_delta(f, "P", -0.15, side="below", ref=s["strike"])
        return [leg(s, -1), leg(l, 1)] if s and l else None
    if key == "bear_call_spread":
        s = pick_delta(f, "C", 0.30)
        l = s and pick_delta(f, "C", 0.15, side="above", ref=s["strike"])
        return [leg(s, -1), leg(l, 1)] if s and l else None
    if key == "iron_condor":
        sp = pick_delta(f, "P", -0.20); sc = pick_delta(f, "C", 0.20)
        if not (sp and sc) or sp["strike"] >= sc["strike"]:
            return None
        lp = pick_delta(f, "P", -0.08, side="below", ref=sp["strike"])
        lc = pick_delta(f, "C", 0.08, side="above", ref=sc["strike"])
        return [leg(lp, 1), leg(sp, -1), leg(sc, -1), leg(lc, 1)] if lp and lc else None
    if key == "short_strangle":
        sp = pick_delta(f, "P", -0.16); sc = pick_delta(f, "C", 0.16)
        return [leg(sp, -1), leg(sc, -1)] if sp and sc and sp["strike"] < sc["strike"] else None
    if key == "short_put":
        s = pick_delta(f, "P", -0.30); return [leg(s, -1)] if s else None
    if key == "long_straddle":
        c = pick_strike(f, "C", spot)
        p = c and pick_strike(f, "P", c["strike"])
        return [leg(c, 1), leg(p, 1)] if c and p and p["strike"] == c["strike"] else None
    if key == "calendar":
        if not back:
            return None
        s = pick_strike(f, "C", spot)
        l = s and pick_strike(back, "C", s["strike"])
        return [leg(s, -1), leg(l, 1)] if s and l and l["strike"] == s["strike"] else None
    return None


def leg_value(lg, S, eval_dte):
    rem = (lg["dte"] - eval_dte) / 365
    if rem <= 0:
        return max(0.0, S - lg["strike"]) if lg["type"] == "C" else max(0.0, lg["strike"] - S)
    return bs_price(S, lg["strike"], rem, RISK_FREE, lg["iv"], lg["type"])


def pnl_at(legs, S, eval_dte):
    return sum(l["qty"] * (leg_value(l, S, eval_dte) - l["price"]) * 100 for l in legs)


def naked_margin(legs, spot):
    """Rough Reg-T style requirement for naked short options."""
    req = 0.0
    prem = sum(-l["qty"] * l["price"] * 100 for l in legs if l["qty"] < 0)
    for l in legs:
        if l["qty"] < 0:
            otm = max(0.0, spot - l["strike"]) if l["type"] == "P" else max(0.0, l["strike"] - spot)
            base = max(0.20 * spot - otm, 0.10 * l["strike"]) * 100
            req = max(req, base)
    return req + prem


def evaluate(key, legs, spot, atm_iv, front_dte, exp_move):
    eval_dte = front_dte
    T = max(front_dte, 0.5) / 365
    grid = linspace(0.0, spot * 2.5, GRID_POINTS)
    pnl = [pnl_at(legs, s, eval_dte) for s in grid]

    # probability distribution (lognormal, atm IV) over grid buckets
    sig = max(atm_iv, 0.01)
    mu = (RISK_FREE - 0.5 * sig * sig) * T

    def F(x):
        if x <= 0:
            return 0.0
        return ncdf((math.log(x / spot) - mu) / (sig * math.sqrt(T)))

    probs = []
    for i in range(len(grid)):
        lo = 0.0 if i == 0 else (grid[i - 1] + grid[i]) / 2
        hi = None if i == len(grid) - 1 else (grid[i] + grid[i + 1]) / 2
        probs.append((1.0 if hi is None else F(hi)) - F(lo))
    pop = sum(p for p, v in zip(probs, pnl) if v > 0)
    ev = sum(p * v for p, v in zip(probs, pnl))

    slope_end = pnl[-1] - pnl[-2]
    unlimited_profit = slope_end > 1e-6
    unlimited_loss = slope_end < -1e-6
    max_profit = max(pnl)
    max_loss = min(pnl)

    bes = []
    for i in range(1, len(grid)):
        a, b = pnl[i - 1], pnl[i]
        if (a <= 0 < b) or (a > 0 >= b):
            bes.append(grid[i - 1] + (grid[i] - grid[i - 1]) * (-a) / (b - a) if b != a else grid[i])

    meta = STRATEGIES[key]
    if meta["risk"] == "undefined":
        capital = naked_margin(legs, spot)
    else:
        capital = -max_loss
    lo2, hi2 = spot - 2 * exp_move, spot + 2 * exp_move
    profit_2em = max(v for s, v in zip(grid, pnl) if lo2 <= s <= hi2)
    ror = profit_2em / capital if capital > 0 else 0.0

    half = max(0.12, 2.5 * exp_move / spot)
    xs = linspace(spot * (1 - half), spot * (1 + half), 141)
    curve = [[round(x, 2), round(pnl_at(legs, x, eval_dte), 2)] for x in xs]

    cost = sum(l["qty"] * l["price"] for l in legs) * 100
    min_oi = min(l["oi"] for l in legs)
    max_spread = max(l["spread_pct"] for l in legs)
    return dict(cost=round(cost, 2), max_profit=None if unlimited_profit else round(max_profit, 2),
                max_loss=None if unlimited_loss else round(max_loss, 2),
                breakevens=[round(b, 2) for b in bes], pop=round(pop, 4), ev=round(ev, 2),
                capital=round(capital, 2), ror=round(ror, 4), profit_2em=round(profit_2em, 2),
                min_oi=min_oi, max_spread=round(max_spread, 4),
                illiquid=min_oi < 100 or max_spread > 0.15, curve=curve)

# ----------------------------------------------------------------------------- analysis

def analyze(raw, allow_undefined):
    closes, spot = raw["closes"], raw["spot"]
    front = prepare_chain(raw["front"]["chain"], spot, raw["front"]["dte"])
    back = prepare_chain(raw["back"]["chain"], spot, raw["back"]["dte"]) if raw.get("back") else None
    if not front:
        raise ValueError("option chain empty or unpriced")
    fdte = raw["front"]["dte"]

    s20, s50, s200 = sma(closes, 20), sma(closes, 50), sma(closes, 200)
    r14 = rsi(closes)
    hv20 = hist_vol(closes, 20)
    hv_series = [hist_vol(closes[:i], 20) for i in range(22, len(closes) + 1)]
    hv_series = [h for h in hv_series if h]

    atm_k = min({o["strike"] for o in front}, key=lambda k: abs(k - spot))
    atm_ivs = [o["iv"] for o in front if o["strike"] == atm_k]
    atm_iv = sum(atm_ivs) / len(atm_ivs)
    lo, hi = min(hv_series), max(hv_series)
    ivr = max(0.0, min(100.0, (atm_iv - lo) / (hi - lo) * 100)) if hi > lo else 50.0
    iv_hv = atm_iv / hv20 if hv20 else 1.0
    exp_move = spot * atm_iv * math.sqrt(fdte / 365)
    chg20 = spot / closes[-21] - 1 if len(closes) > 21 else 0.0

    # trend
    score = 0
    reasons = []
    for cond, txt in ((spot > s20, "price vs 20-day avg"), (s20 > s50, "20-day vs 50-day avg"),
                      (spot > s50, "price vs 50-day avg")):
        score += 1 if cond else -1
        reasons.append(("above" if cond else "below") + ": " + txt)
    tscore = float(score)
    if r14 is not None and r14 > 70:
        tscore -= 0.5; reasons.append(f"RSI {r14:.0f}: overbought, pullback risk")
    elif r14 is not None and r14 < 30:
        tscore += 0.5; reasons.append(f"RSI {r14:.0f}: oversold, bounce risk")
    outlook = "bullish" if tscore >= 2 else "bearish" if tscore <= -2 else "neutral"

    if ivr >= 50 or iv_hv >= 1.25:
        vol = "high"
    elif ivr <= 25 and iv_hv <= 1.0:
        vol = "low"
    else:
        vol = "normal"

    earn_in = False
    if raw.get("earnings"):
        ed = dt.date.fromisoformat(raw["earnings"])
        earn_in = dt.date.today() <= ed <= dt.date.fromisoformat(raw["front"]["exp"])

    fits = dict(FIT[outlook][vol])
    if earn_in and vol != "high":
        fits["long_straddle"] = min(3, fits.get("long_straddle", 0) + 1)

    candidates = []
    for key, meta in STRATEGIES.items():
        fit = fits.get(key, 0)
        if fit <= 0:
            continue
        if meta["risk"] == "undefined" and not allow_undefined:
            continue
        legs = build(key, front, back, spot)
        if not legs:
            continue
        m = evaluate(key, legs, spot, atm_iv, fdte, exp_move)
        notes = []
        if earn_in and key in SELLS_PREMIUM:
            notes.append("Earnings before expiry: IV crush after the report helps, but a gap through your strikes can hit max loss.")
        if earn_in and key in BUYS_PREMIUM and key != "long_straddle":
            notes.append("Earnings before expiry: IV is inflated and will drop after the report; the stock must move more than the market expects.")
        if earn_in and key == "long_straddle":
            notes.append("Earnings before expiry: needs a move larger than the expected move to beat the IV crush.")
        if key == "calendar":
            notes.append("P&L estimated at front-month expiry, assuming the back month keeps its current IV.")
        if m["illiquid"]:
            notes.append(f"Liquidity warning: min open interest {m['min_oi']}, widest bid/ask {m['max_spread']*100:.0f}% of mid. Fills may be poor.")
        if meta["risk"] == "undefined":
            notes.append(f"Undefined risk. Approximate margin needed: ${m['capital']:,.0f}.")

        pts = fit * 20 + m["pop"] * 30 + min(max(m["ror"], 0), 1.5) / 1.5 * 20
        pts -= 15 if m["illiquid"] else 0
        pts -= 5 if meta["risk"] == "undefined" else 0
        candidates.append(dict(key=key, name=meta["name"], risk=meta["risk"], idea=meta["idea"],
                               hurts=meta["hurts"], fit=fit, score=round(max(0, pts) / 1.1, 1),
                               legs=[dict(action="BUY" if l["qty"] > 0 else "SELL", type="Call" if l["type"] == "C" else "Put",
                                          strike=l["strike"], exp_dte=l["dte"], price=round(l["price"], 2),
                                          iv=round(l["iv"], 4), delta=round(l["delta"], 3), oi=l["oi"],
                                          bid=l["bid"], ask=l["ask"]) for l in legs],
                               notes=notes, **m))
    candidates.sort(key=lambda c: -c["score"])

    return dict(symbol=raw["symbol"], spot=round(spot, 2), chg20=round(chg20, 4),
                sma20=round(s20, 2), sma50=round(s50, 2), sma200=round(s200, 2) if s200 else None,
                rsi=round(r14, 1) if r14 else None, hv20=round(hv20, 4), atm_iv=round(atm_iv, 4),
                ivr=round(ivr, 1), iv_hv=round(iv_hv, 2), exp_move=round(exp_move, 2),
                outlook=outlook, trend_score=tscore, trend_reasons=reasons, vol=vol,
                front_exp=raw["front"]["exp"], front_dte=fdte,
                back_exp=raw["back"]["exp"] if raw.get("back") else None,
                earnings=raw.get("earnings"), earnings_in_window=earn_in,
                closes=[round(c, 2) for c in closes[-120:]], candidates=candidates)

# ----------------------------------------------------------------------------- main

def load_watchlist(args):
    syms = list(args.tickers)
    if args.watchlist:
        with open(args.watchlist) as fh:
            for line in fh:
                line = line.split("#")[0].strip()
                syms += [s.strip() for s in line.replace(",", " ").split() if s.strip()]
    seen, out = set(), []
    for s in syms:
        if s.upper() not in seen:
            seen.add(s.upper()); out.append(s.upper())
    return out


def main():
    ap = argparse.ArgumentParser(description="Scan a watchlist and suggest the best-fitting options strategy for each ticker.")
    ap.add_argument("tickers", nargs="*", help="ticker symbols, e.g. AAPL SPY TSLA")
    ap.add_argument("-w", "--watchlist", help="text file with tickers (one per line or comma separated)")
    ap.add_argument("-o", "--out", default="options_report.html", help="HTML report path")
    ap.add_argument("--min-dte", type=int, default=21, help="minimum days to expiration (default 21)")
    ap.add_argument("--max-dte", type=int, default=60, help="maximum days to expiration (default 60)")
    ap.add_argument("--target-dte", type=int, default=35, help="preferred days to expiration (default 35)")
    ap.add_argument("--defined-only", action="store_true", help="exclude undefined-risk strategies")
    ap.add_argument("--demo", action="store_true", help="use simulated data (no internet needed)")
    ap.add_argument("--json", help="also write raw results to this JSON file")
    args = ap.parse_args()

    if args.demo:
        sources = [(p[0], lambda p=p: demo_data(p, args.target_dte)) for p in DEMO_PROFILES]
    else:
        syms = load_watchlist(args)
        if not syms:
            ap.error("give tickers, a --watchlist file, or --demo")
        try:
            import yfinance  # noqa: F401
        except ImportError:
            sys.exit("yfinance is not installed. Run:  pip install -r requirements.txt")
        sources = [(s, lambda s=s: fetch_yahoo(s, args.min_dte, args.max_dte, args.target_dte)) for s in syms]

    results = []
    for sym, get in sources:
        print(f"  {sym:<8}", end=" ", flush=True)
        try:
            r = analyze(get(), allow_undefined=not args.defined_only)
            best = r["candidates"][0] if r["candidates"] else None
            print(f"{r['outlook']:<8} IV {r['vol']:<6} -> {best['name'] if best else 'no trade'}"
                  + (f"  (score {best['score']}, POP {best['pop']*100:.0f}%)" if best else ""))
            results.append(r)
        except Exception as e:  # keep scanning other tickers
            print(f"error: {e}")
            results.append(dict(symbol=sym, error=str(e)))

    payload = dict(generated=dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
                   source="Simulated demo data" if args.demo else "Yahoo Finance (delayed)",
                   params=dict(min_dte=args.min_dte, max_dte=args.max_dte, target_dte=args.target_dte,
                               undefined=not args.defined_only),
                   results=results)
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "report_template.html")) as fh:
        tpl = fh.read()
    with open(args.out, "w") as fh:
        fh.write(tpl.replace("__DATA__", json.dumps(payload).replace("</", "<\\/")))
    if args.json:
        with open(args.json, "w") as fh:
            json.dump(payload, fh, indent=1)
    print(f"\nReport written to {os.path.abspath(args.out)}")


if __name__ == "__main__":
    main()
