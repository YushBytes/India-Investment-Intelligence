"""Technical indicators as pure functions of pandas Series.

Definitions follow the standard references, stated per function, so a value
can be checked by hand:

* EMA is seeded with the simple average of its first n values (the TA-Lib
  and StockCharts convention), then smoothed with alpha = 2 / (n + 1).
* RSI, ATR and ADX use Wilder's smoothing: seeded with a simple average of
  the first n values, then alpha = 1 / n.
* Bollinger Bands use the population standard deviation (ddof=0).
* Historical volatility is the sample standard deviation of daily log
  returns, annualised with sqrt(252).

No function fills a gap it cannot justify. Where there is not enough data the
output is NaN for those rows; callers decide whether that is enough.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

TRADING_DAYS = 252


def sma(s: pd.Series, n: int) -> pd.Series:
    return s.rolling(n, min_periods=n).mean()


def ema(s: pd.Series, n: int) -> pd.Series:
    """EMA seeded with the SMA of the first n non-NaN values."""
    out = pd.Series(np.nan, index=s.index, dtype=float)
    vals = s.to_numpy(dtype=float)
    valid = np.flatnonzero(~np.isnan(vals))
    if len(valid) < n:
        return out
    start = valid[0]
    seed_end = start + n - 1
    if np.isnan(vals[start:seed_end + 1]).any():
        # a gap inside the seed window: seed from the first complete window
        windows = pd.Series(vals).rolling(n, min_periods=n).mean()
        first = windows.first_valid_index()
        if first is None:
            return out
        seed_end = int(first)
    alpha = 2.0 / (n + 1)
    res = np.full(len(vals), np.nan)
    res[seed_end] = np.nanmean(vals[seed_end - n + 1:seed_end + 1])
    for i in range(seed_end + 1, len(vals)):
        x = vals[i]
        res[i] = res[i - 1] if np.isnan(x) else alpha * x + (1 - alpha) * res[i - 1]
    return pd.Series(res, index=s.index)


def wilder(s: pd.Series, n: int) -> pd.Series:
    """Wilder smoothing: SMA seed of the first n values, then alpha = 1/n."""
    vals = s.to_numpy(dtype=float)
    res = np.full(len(vals), np.nan)
    valid = np.flatnonzero(~np.isnan(vals))
    if len(valid) < n:
        return pd.Series(res, index=s.index)
    start = valid[0]
    seed_end = start + n - 1
    res[seed_end] = vals[start:seed_end + 1].mean()
    for i in range(seed_end + 1, len(vals)):
        x = vals[i]
        res[i] = res[i - 1] if np.isnan(x) else (res[i - 1] * (n - 1) + x) / n
    return pd.Series(res, index=s.index)


def wma(s: pd.Series, n: int) -> pd.Series:
    w = np.arange(1, n + 1, dtype=float)
    return s.rolling(n, min_periods=n).apply(lambda x: float(np.dot(x, w) / w.sum()), raw=True)


def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9) -> pd.DataFrame:
    line = ema(close, fast) - ema(close, slow)
    sig = ema(line, signal)
    return pd.DataFrame({"macd": line, "signal": sig, "hist": line - sig})


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    """Wilder's RSI. 100 when there are no losses in the window."""
    d = close.diff()
    gain = wilder(d.clip(lower=0).iloc[1:], n).reindex(close.index)
    loss = wilder((-d).clip(lower=0).iloc[1:], n).reindex(close.index)
    rs = gain / loss
    out = 100 - 100 / (1 + rs)
    out = out.where(loss != 0, 100.0)
    return out.where(gain.notna())


def stochastic(high: pd.Series, low: pd.Series, close: pd.Series, n: int = 14,
               k_smooth: int = 3, d_smooth: int = 3) -> pd.DataFrame:
    hh = high.rolling(n, min_periods=n).max()
    ll = low.rolling(n, min_periods=n).min()
    rng = (hh - ll).replace(0, np.nan)
    fast_k = 100 * (close - ll) / rng
    k = fast_k.rolling(k_smooth, min_periods=k_smooth).mean()
    d = k.rolling(d_smooth, min_periods=d_smooth).mean()
    return pd.DataFrame({"k": k, "d": d})


def roc(close: pd.Series, n: int) -> pd.Series:
    return (close / close.shift(n) - 1) * 100


def true_range(high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:
    prev = close.shift(1)
    tr = pd.concat([high - low, (high - prev).abs(), (low - prev).abs()], axis=1).max(axis=1, skipna=True)
    tr.iloc[0] = high.iloc[0] - low.iloc[0]
    return tr


def atr(high: pd.Series, low: pd.Series, close: pd.Series, n: int = 14) -> pd.Series:
    return wilder(true_range(high, low, close), n)


def adx(high: pd.Series, low: pd.Series, close: pd.Series, n: int = 14) -> pd.DataFrame:
    up = high.diff()
    down = -low.diff()
    plus_dm = pd.Series(np.where((up > down) & (up > 0), up, 0.0), index=high.index)
    minus_dm = pd.Series(np.where((down > up) & (down > 0), down, 0.0), index=high.index)
    tr = true_range(high, low, close)
    atr_ = wilder(tr.iloc[1:], n).reindex(high.index)
    pdi = 100 * wilder(plus_dm.iloc[1:], n).reindex(high.index) / atr_
    mdi = 100 * wilder(minus_dm.iloc[1:], n).reindex(high.index) / atr_
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    return pd.DataFrame({"adx": wilder(dx, n), "plus_di": pdi, "minus_di": mdi})


def supertrend(high: pd.Series, low: pd.Series, close: pd.Series, n: int = 10,
               mult: float = 3.0) -> pd.DataFrame:
    """Supertrend with the usual final-band carry-forward rules. direction 1 = up."""
    a = atr(high, low, close, n).to_numpy()
    hl2 = ((high + low) / 2).to_numpy()
    c = close.to_numpy()
    ub, lb = hl2 + mult * a, hl2 - mult * a
    fub, flb = np.full(len(c), np.nan), np.full(len(c), np.nan)
    st, direction = np.full(len(c), np.nan), np.zeros(len(c))
    for i in range(len(c)):
        if np.isnan(a[i]):
            continue
        if i == 0 or np.isnan(fub[i - 1]):
            fub[i], flb[i] = ub[i], lb[i]
            direction[i] = 1 if c[i] >= hl2[i] else -1
        else:
            fub[i] = ub[i] if (ub[i] < fub[i - 1] or c[i - 1] > fub[i - 1]) else fub[i - 1]
            flb[i] = lb[i] if (lb[i] > flb[i - 1] or c[i - 1] < flb[i - 1]) else flb[i - 1]
            if direction[i - 1] == 1:
                direction[i] = -1 if c[i] < flb[i] else 1
            else:
                direction[i] = 1 if c[i] > fub[i] else -1
        st[i] = flb[i] if direction[i] == 1 else fub[i]
    return pd.DataFrame({"supertrend": st, "direction": direction}, index=close.index)


def bollinger(close: pd.Series, n: int = 20, k: float = 2.0) -> pd.DataFrame:
    mid = sma(close, n)
    sd = close.rolling(n, min_periods=n).std(ddof=0)
    upper, lower = mid + k * sd, mid - k * sd
    width = (upper - lower) / mid
    pct_b = (close - lower) / (upper - lower).replace(0, np.nan)
    return pd.DataFrame({"mid": mid, "upper": upper, "lower": lower, "width": width, "pct_b": pct_b})


def log_returns(close: pd.Series) -> pd.Series:
    return np.log(close / close.shift(1))


def historical_volatility(close: pd.Series, n: int = 20) -> pd.Series:
    return log_returns(close).rolling(n, min_periods=n).std(ddof=1) * np.sqrt(TRADING_DAYS)


def obv(close: pd.Series, volume: pd.Series) -> pd.Series:
    sign = np.sign(close.diff()).fillna(0)
    return (sign * volume.fillna(0)).cumsum()


def accumulation_distribution(high: pd.Series, low: pd.Series, close: pd.Series,
                              volume: pd.Series) -> pd.Series:
    rng = (high - low).replace(0, np.nan)
    mfm = ((close - low) - (high - close)) / rng
    return (mfm.fillna(0) * volume.fillna(0)).cumsum()


def chaikin_money_flow(high: pd.Series, low: pd.Series, close: pd.Series, volume: pd.Series,
                       n: int = 20) -> pd.Series:
    rng = (high - low).replace(0, np.nan)
    mfv = (((close - low) - (high - close)) / rng).fillna(0) * volume
    return mfv.rolling(n, min_periods=n).sum() / volume.rolling(n, min_periods=n).sum().replace(0, np.nan)


def rolling_vwap(high: pd.Series, low: pd.Series, close: pd.Series, volume: pd.Series,
                 n: int = 20) -> pd.Series:
    """A volume-weighted typical price over n daily bars.

    This is not an intraday VWAP, which needs tick or minute data. It is the
    daily-bar approximation and is labelled as such wherever it is shown.
    """
    tp = (high + low + close) / 3
    return (tp * volume).rolling(n, min_periods=n).sum() / volume.rolling(n, min_periods=n).sum().replace(0, np.nan)


def relative_volume(volume: pd.Series, n: int = 20) -> pd.Series:
    """Today's volume over the average of the previous n sessions."""
    base = volume.shift(1).rolling(n, min_periods=n).mean()
    return volume / base.replace(0, np.nan)


def drawdown(close: pd.Series) -> pd.Series:
    return close / close.cummax() - 1


def relative_strength(close: pd.Series, benchmark: pd.Series, n: int) -> pd.Series:
    """Excess return over n sessions versus a benchmark, in percent points."""
    aligned = pd.concat([close, benchmark], axis=1, join="inner").dropna()
    a, b = aligned.iloc[:, 0], aligned.iloc[:, 1]
    return (a / a.shift(n) - b / b.shift(n)) * 100


def momentum_12_1(close: pd.Series) -> pd.Series:
    """Return from 12 months ago to 1 month ago (252 to 21 sessions)."""
    return (close.shift(21) / close.shift(252) - 1) * 100
