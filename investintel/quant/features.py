"""Point-in-time features and forward labels on a monthly decision grid.

Decision dates are the last trading day of each month. Every feature at a
decision date uses only prices on or before that date. The label is the
excess return over NIFTY 50 from the NEXT trading day's close (the earliest
a decision made after the close can be filled) to the close h months later,
so the label never starts at a price the investor could not have traded.

Features are price-derived only (ADR-09). Fundamentals are excluded because
the provider gives about four years without filing dates, which would leak
future information into most of the history; news sentiment is excluded
because there is no archive.

Known biases, stated in every result built on this:
* survivorship: the universe is today's index membership, so stocks that
  were delisted or dropped out are missing, which flatters history;
* adjustment: Yahoo's adjusted closes are used for both features and
  labels, which approximates dividends as reinvested.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

FEATURES = ["ret_1m", "ret_3m", "ret_6m", "mom_12_1", "vol_60d", "drawdown_252", "dist_sma200", "rsi14",
            "rel_6m", "beta_252", "log_turnover", "mkt_ret_3m", "mkt_above_200"]


def _rsi(c: pd.DataFrame, n: int = 14) -> pd.DataFrame:
    d = c.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d).clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def month_ends(index: pd.DatetimeIndex) -> pd.DatetimeIndex:
    s = pd.Series(index, index=index)
    return pd.DatetimeIndex(s.groupby(index.to_period("M")).max().values)


def daily_features(close: pd.DataFrame, volume: pd.DataFrame, bench: pd.Series) -> dict[str, pd.DataFrame]:
    """Wide (date x symbol) feature frames computed on daily data."""
    r = np.log(close / close.shift(1))
    br = np.log(bench / bench.shift(1))
    cov = r.rolling(252, min_periods=200).cov(br)
    var = br.rolling(252, min_periods=200).var()
    turnover = (close * volume).rolling(60, min_periods=40).mean()
    f = {
        "ret_1m": close / close.shift(21) - 1,
        "ret_3m": close / close.shift(63) - 1,
        "ret_6m": close / close.shift(126) - 1,
        "mom_12_1": close.shift(21) / close.shift(252) - 1,
        "vol_60d": r.rolling(60, min_periods=40).std() * np.sqrt(252),
        "drawdown_252": close / close.rolling(252, min_periods=200).max() - 1,
        "dist_sma200": close / close.rolling(200, min_periods=200).mean() - 1,
        "rsi14": _rsi(close),
        "rel_6m": (close / close.shift(126) - 1).sub(bench / bench.shift(126) - 1, axis=0),
        "beta_252": cov.div(var, axis=0),
        "log_turnover": np.log1p(turnover.clip(lower=0)),
    }
    mkt3 = bench / bench.shift(63) - 1
    above = (bench > bench.rolling(200, min_periods=200).mean()).astype(float)
    f["mkt_ret_3m"] = pd.DataFrame({c: mkt3 for c in close.columns})
    f["mkt_above_200"] = pd.DataFrame({c: above for c in close.columns})
    return f


def panel(close: pd.DataFrame, volume: pd.DataFrame, bench: pd.Series, horizon_months: int = 6,
          min_history: int = 260) -> pd.DataFrame:
    """Long panel: one row per (decision date, symbol), features and label."""
    close = close.sort_index()
    bench = bench.reindex(close.index).ffill()
    volume = volume.reindex(close.index)
    feats = daily_features(close, volume, bench)
    dates = month_ends(close.index)
    idx = close.index
    h_days = int(round(horizon_months * 21))
    rows = []
    for d in dates:
        pos = idx.get_loc(d)
        if pos < min_history:
            continue
        entry, exit_ = pos + 1, pos + 1 + h_days
        frame = pd.DataFrame({k: v.loc[d] for k, v in feats.items()})
        frame["date"] = d
        frame["symbol"] = frame.index
        if exit_ < len(idx):
            stock = close.iloc[exit_] / close.iloc[entry] - 1
            mkt = bench.iloc[exit_] / bench.iloc[entry] - 1
            frame["fwd_excess"] = stock - mkt
            frame["label_date"] = idx[exit_]
        else:
            frame["fwd_excess"] = np.nan
            frame["label_date"] = pd.NaT
        rows.append(frame)
    if not rows:
        return pd.DataFrame(columns=FEATURES + ["date", "symbol", "fwd_excess", "label_date"])
    out = pd.concat(rows, ignore_index=True)
    out = out.replace([np.inf, -np.inf], np.nan).dropna(subset=FEATURES)
    out["y"] = (out["fwd_excess"] > 0).astype(float).where(out["fwd_excess"].notna())
    return out


def load_frames(store, symbols: list[str], start=None):
    closes, vols = {}, {}
    for s in symbols:
        f = store.frame(s, start)
        if f.empty or f.attrs.get("status") == "needs_full_refresh":
            continue
        c = f["aclose"]
        # same guard as the technicals engine: a one-day move of 45% or more in an
        # adjusted close is a suspected unadjusted corporate action; keep only after it
        jumps = c.pct_change().abs()
        breaks = jumps[jumps >= 0.45].index
        if len(breaks):
            f = f[f.index >= breaks[-1]]
            c = f["aclose"]
        closes[f.attrs["symbol"]] = c
        vols[f.attrs["symbol"]] = f["volume"].astype(float)
    close = pd.DataFrame(closes).sort_index()
    vol = pd.DataFrame(vols).reindex(close.index)
    b = store.frame("^NSEI", start)
    bench = b["aclose"] if not b.empty else pd.Series(dtype=float)
    return close, vol, bench


def latest_row(store, symbol: str, config: dict):
    """The feature row for one symbol at its latest date, for an approved model."""
    f = store.frame(symbol)
    b = store.frame("^NSEI")
    if len(f) < 300 or b.empty:
        return None
    close = pd.DataFrame({symbol: f["aclose"]})
    vol = pd.DataFrame({symbol: f["volume"].astype(float)})
    bench = b["aclose"].reindex(close.index).ffill()
    feats = daily_features(close, vol, bench)
    row = pd.DataFrame({k: [v[symbol].iloc[-1]] for k, v in feats.items()})[config.get("features", FEATURES)]
    if row.isna().any(axis=None) or np.isinf(row.to_numpy()).any():
        return None
    return row
