"""Price structure: swings, support and resistance, breakouts, ranges, gaps.

Support and resistance are not lines anyone can know; here they are swing
lows and highs (a bar that is the extreme of the k bars either side),
clustered when they fall within a tolerance of each other, and ranked by how
many times price has turned there. Each level carries its touch count and
last touch date so a reader can judge it.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def swing_points(high: pd.Series, low: pd.Series, k: int = 5) -> pd.DataFrame:
    """Swing highs and lows confirmed by k bars on each side."""
    win = 2 * k + 1
    hmax = high.rolling(win, center=True, min_periods=win).max()
    lmin = low.rolling(win, center=True, min_periods=win).min()
    return pd.DataFrame({"swing_high": high.where(high == hmax),
                         "swing_low": low.where(low == lmin)})


def levels(high: pd.Series, low: pd.Series, close: pd.Series, k: int = 5, tolerance: float = 0.02,
           lookback: int = 500) -> list[dict]:
    """Clustered swing levels over the lookback window, strongest first."""
    h, lo = high.iloc[-lookback:], low.iloc[-lookback:]
    sw = swing_points(h, lo, k)
    pts = [(d, float(v), "high") for d, v in sw["swing_high"].dropna().items()]
    pts += [(d, float(v), "low") for d, v in sw["swing_low"].dropna().items()]
    pts.sort(key=lambda x: x[1])
    clusters: list[list[tuple]] = []
    for p in pts:
        if clusters and abs(p[1] / np.mean([q[1] for q in clusters[-1]]) - 1) <= tolerance:
            clusters[-1].append(p)
        else:
            clusters.append([p])
    last = float(close.iloc[-1])
    out = []
    for c in clusters:
        price = float(np.mean([q[1] for q in c]))
        out.append({"price": round(price, 2), "touches": len(c),
                    "last_touch": max(q[0] for q in c).date().isoformat(),
                    "kind": "support" if price < last else "resistance",
                    "distance_pct": round((price / last - 1) * 100, 2)})
    out.sort(key=lambda x: (-x["touches"], abs(x["distance_pct"])))
    return out


def nearest(levels_: list[dict], kind: str, min_touches: int = 1) -> dict | None:
    cands = [lv for lv in levels_ if lv["kind"] == kind and lv["touches"] >= min_touches]
    if not cands:
        return None
    return min(cands, key=lambda x: abs(x["distance_pct"]))


def breakout(close: pd.Series, high: pd.Series, low: pd.Series, n: int = 55) -> dict:
    """Close above the prior n-session high, or below the prior n-session low."""
    if len(close) < n + 1:
        return {"status": "insufficient_data"}
    prior_high = float(high.iloc[-n - 1:-1].max())
    prior_low = float(low.iloc[-n - 1:-1].min())
    c = float(close.iloc[-1])
    state = "breakout" if c > prior_high else "breakdown" if c < prior_low else "inside_range"
    return {"status": "ok", "state": state, "window": n, "prior_high": prior_high, "prior_low": prior_low,
            "close": c}


def consolidation(high: pd.Series, low: pd.Series, close: pd.Series, n: int = 20,
                  history: int = 250) -> dict:
    """A narrow range: the n-day high-low range in the lowest fifth of its own history."""
    if len(close) < history:
        return {"status": "insufficient_data"}
    rng = (high.rolling(n).max() - low.rolling(n).min()) / close
    cur = float(rng.iloc[-1])
    hist = rng.iloc[-history:].dropna()
    pct = float((hist < cur).mean() * 100)
    return {"status": "ok", "range_pct": round(cur * 100, 2), "range_percentile": round(pct, 1),
            "consolidating": pct <= 20}


def gaps(open_: pd.Series, high: pd.Series, low: pd.Series, lookback: int = 60,
         min_gap: float = 0.02) -> list[dict]:
    """Opening gaps of at least min_gap in the lookback window, and whether they have filled."""
    out = []
    o, h, lo = open_.iloc[-lookback:], high.iloc[-lookback:], low.iloc[-lookback:]
    ph, pl = high.shift(1).iloc[-lookback:], low.shift(1).iloc[-lookback:]
    for i, d in enumerate(o.index):
        if np.isnan(ph.iloc[i]):
            continue
        if lo.iloc[i] > ph.iloc[i] * (1 + min_gap) and o.iloc[i] > ph.iloc[i]:
            after = lo.iloc[i + 1:]
            out.append({"date": d.date().isoformat(), "direction": "up",
                        "gap_pct": round((lo.iloc[i] / ph.iloc[i] - 1) * 100, 2),
                        "filled": bool((after <= ph.iloc[i]).any())})
        elif h.iloc[i] < pl.iloc[i] * (1 - min_gap) and o.iloc[i] < pl.iloc[i]:
            after = h.iloc[i + 1:]
            out.append({"date": d.date().isoformat(), "direction": "down",
                        "gap_pct": round((h.iloc[i] / pl.iloc[i] - 1) * 100, 2),
                        "filled": bool((after >= pl.iloc[i]).any())})
    return out


def fifty_two_week(close: pd.Series, high: pd.Series, low: pd.Series) -> dict:
    if len(close) < 200:
        return {"status": "insufficient_data"}
    h, lo = float(high.iloc[-252:].max()), float(low.iloc[-252:].min())
    c = float(close.iloc[-1])
    return {"status": "ok", "high": h, "low": lo, "from_high_pct": round((c / h - 1) * 100, 2),
            "from_low_pct": round((c / lo - 1) * 100, 2),
            "position_in_range": round((c - lo) / (h - lo), 3) if h > lo else None}
