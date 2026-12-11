"""The technical analysis API: prepare a series safely, then describe it.

    report = analyse(store.frame("SBIN.NS"), benchmark=store.frame("^NSEI"))

prepare() is the guard. It refuses a series the store has marked as needing
a full refresh, truncates at a suspected unadjusted corporate action (a
one-day move of 45% or more in the adjusted close, which a real split
adjustment would have removed), and reports gaps, zero-volume bars and
staleness. An indicator that needs more bars than survive is reported as
insufficient_data rather than computed on a short or broken series.

Everything here is an observation about past prices. The output says so, and
the score is a count of named conditions, not a forecast.
"""

from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from . import indicators as ind
from . import structure as stc

BREAK_MOVE = 0.45
MIN_BARS = 60
# The longest lookback used is the three-year volatility percentile (756
# sessions) plus warm-up; older bars change nothing and only cost time.
MAX_BARS = 1100


class TechnicalDataError(ValueError):
    pass


@dataclass
class Prepared:
    df: pd.DataFrame
    notes: list[str] = field(default_factory=list)
    breaks: list[str] = field(default_factory=list)
    truncated_from: str | None = None
    zero_volume_share: float = 0.0
    long_gaps: int = 0
    last_day: str | None = None
    status: str = "ok"

    def to_dict(self) -> dict:
        return {"status": self.status, "bars": len(self.df), "last_day": self.last_day,
                "truncated_from": self.truncated_from, "suspected_unadjusted_actions": self.breaks,
                "zero_volume_share": round(self.zero_volume_share, 4), "long_gaps": self.long_gaps,
                "notes": self.notes}


def prepare(df: pd.DataFrame) -> Prepared:
    if df is None or df.empty:
        raise TechnicalDataError("no price history stored for this symbol")
    if len(df) > MAX_BARS:
        attrs = dict(df.attrs)
        df = df.iloc[-MAX_BARS:]
        df.attrs.update(attrs)
    if df.attrs.get("status") == "needs_full_refresh":
        raise TechnicalDataError("the price store marked this series as needing a full refresh after a "
                                 "suspected corporate action; indicators are refused until it is re-fetched")
    need = {"aopen", "ahigh", "alow", "aclose", "volume"}
    if not need.issubset(df.columns):
        raise TechnicalDataError(f"series lacks columns {sorted(need - set(df.columns))}")
    d = df[["aopen", "ahigh", "alow", "aclose", "volume"]].rename(
        columns={"aopen": "open", "ahigh": "high", "alow": "low", "aclose": "close"}).copy()
    d = d[~d.index.duplicated(keep="last")].sort_index()
    bad = (d[["open", "high", "low", "close"]] <= 0).any(axis=1) | d["close"].isna()
    p = Prepared(d)
    if bad.any():
        p.notes.append(f"{int(bad.sum())} bars with missing or non-positive prices excluded")
        d = d[~bad]
    moves = d["close"].pct_change().abs()
    brk = moves[moves >= BREAK_MOVE]
    if len(brk):
        p.breaks = [x.date().isoformat() for x in brk.index]
        cut = brk.index[-1]
        d = d[d.index >= cut]
        p.truncated_from = cut.date().isoformat()
        p.notes.append(f"series truncated at {p.truncated_from}: a {moves.loc[cut]:.0%} one-day move in the "
                       "adjusted close looks like an unadjusted corporate action, and indicators must not "
                       "span it")
    if len(d) >= 2:
        gaps = np.diff(d.index.values).astype("timedelta64[D]").astype(int)
        p.long_gaps = int((gaps[-252:] > 7).sum())
        if p.long_gaps:
            p.notes.append(f"{p.long_gaps} gaps longer than a week in the last year (suspensions or missing data)")
    vol = d["volume"]
    p.zero_volume_share = float(((vol == 0) | vol.isna()).mean()) if len(d) else 0.0
    if p.zero_volume_share > 0.05:
        p.notes.append(f"{p.zero_volume_share:.0%} of bars have zero or missing volume; volume indicators are "
                       "unreliable")
    p.df = d
    p.last_day = d.index[-1].date().isoformat() if len(d) else None
    if len(d) < MIN_BARS:
        p.status = "insufficient_data"
    return p


def _f(x) -> float | None:
    if x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(v) or math.isinf(v) else round(v, 4)


def _last(s: pd.Series) -> float | None:
    s = s.dropna()
    return _f(s.iloc[-1]) if len(s) else None


def _trend_of(close: pd.Series, n: int) -> str:
    if len(close.dropna()) < n + 5:
        return "insufficient_data"
    m = ind.sma(close, n)
    slope = m.iloc[-1] / m.iloc[-5] - 1
    if close.iloc[-1] > m.iloc[-1] and slope > 0:
        return "up"
    if close.iloc[-1] < m.iloc[-1] and slope < 0:
        return "down"
    return "sideways"


def analyse(df: pd.DataFrame, benchmark: pd.DataFrame | None = None,
            sector: pd.DataFrame | None = None, last_session: dt.date | None = None) -> dict:
    prep = prepare(df)
    d = prep.df
    out: dict = {"data": prep.to_dict(),
                 "disclaimer": "observations of past prices; not predictions"}
    if prep.status != "ok":
        out["status"] = "insufficient_data"
        out["reason"] = f"{len(d)} usable bars; at least {MIN_BARS} needed"
        return out
    o, h, lo, c, v = d["open"], d["high"], d["low"], d["close"], d["volume"]
    n = len(d)
    last = float(c.iloc[-1])
    if last_session:
        behind = int(np.busday_count(d.index[-1].date(), last_session)) if d.index[-1].date() < last_session else 0
        out["data"]["sessions_behind"] = behind
        if behind > 2:
            out["data"]["notes"].append(f"last bar is {behind} weekdays behind the last completed session")

    # ------------------------------------------------------------- trend
    smas = {f"sma{k}": _last(ind.sma(c, k)) if n >= k else None for k in (20, 50, 100, 200)}
    emas = {f"ema{k}": _last(ind.ema(c, k)) if n >= k else None for k in (20, 50)}
    mac = ind.macd(c)
    ad = ind.adx(h, lo, c)
    stt = ind.supertrend(h, lo, c)
    trend = {
        "close": last, **smas, **emas,
        "wma20": _last(ind.wma(c, 20)),
        "macd": _last(mac["macd"]), "macd_signal": _last(mac["signal"]), "macd_hist": _last(mac["hist"]),
        "adx": _last(ad["adx"]), "plus_di": _last(ad["plus_di"]), "minus_di": _last(ad["minus_di"]),
        "supertrend": _last(stt["supertrend"]),
        "supertrend_direction": "up" if stt["direction"].iloc[-1] > 0 else "down",
        "above_sma50": smas["sma50"] is not None and last > smas["sma50"],
        "above_sma200": smas["sma200"] is not None and last > smas["sma200"],
        "golden_alignment": (smas["sma50"] is not None and smas["sma200"] is not None
                             and smas["sma50"] > smas["sma200"]),
    }
    adx_v = trend["adx"]
    trend["strength"] = ("insufficient_data" if adx_v is None else "strong" if adx_v >= 25
                         else "moderate" if adx_v >= 20 else "weak")
    out["trend"] = trend

    # ---------------------------------------------------------- momentum
    st_ = ind.stochastic(h, lo, c)
    r = _last(ind.rsi(c))
    out["momentum"] = {
        "rsi14": r,
        "rsi_zone": None if r is None else "overbought" if r >= 70 else "oversold" if r <= 30 else "neutral",
        "stoch_k": _last(st_["k"]), "stoch_d": _last(st_["d"]),
        "roc_21": _last(ind.roc(c, 21)), "roc_63": _last(ind.roc(c, 63)),
        "roc_126": _last(ind.roc(c, 126)), "roc_252": _last(ind.roc(c, 252)) if n > 252 else None,
        "momentum_12_1": _last(ind.momentum_12_1(c)) if n > 252 else None,
    }

    # -------------------------------------------------------- volatility
    a = ind.atr(h, lo, c)
    hv = ind.historical_volatility(c, 20)
    bb = ind.bollinger(c)
    hv_hist = hv.iloc[-756:].dropna()
    hv_now = _last(hv)
    pct = float((hv_hist < hv.iloc[-1]).mean() * 100) if len(hv_hist) > 100 and hv_now is not None else None
    out["volatility"] = {
        "atr14": _last(a), "atr_pct": _f(a.iloc[-1] / last * 100) if _last(a) else None,
        "hv20": hv_now, "hv60": _last(ind.historical_volatility(c, 60)),
        "hv20_percentile_3y": _f(pct),
        "regime": None if pct is None else "high" if pct >= 80 else "low" if pct <= 20 else "normal",
        "bb_upper": _last(bb["upper"]), "bb_lower": _last(bb["lower"]), "bb_width": _last(bb["width"]),
        "bb_pct_b": _last(bb["pct_b"]),
        "drawdown_from_peak_pct": _f(ind.drawdown(c).iloc[-1] * 100),
        "max_drawdown_1y_pct": _f(ind.drawdown(c.iloc[-252:]).min() * 100),
    }

    # ------------------------------------------------------------ volume
    reliable = prep.zero_volume_share <= 0.05
    obv = ind.obv(c, v)
    out["volume"] = {
        "reliable": reliable,
        "volume": _f(v.iloc[-1]), "avg_volume_20": _last(v.rolling(20).mean()),
        "relative_volume": _last(ind.relative_volume(v)) if reliable else None,
        "avg_turnover_20_cr": _f((c * v).rolling(20).mean().iloc[-1] / 1e7),
        "obv_trend_20": None if not reliable else ("rising" if obv.iloc[-1] > obv.iloc[-21] else "falling"),
        "cmf20": _last(ind.chaikin_money_flow(h, lo, c, v)) if reliable else None,
        "vwap20_daily_approx": _last(ind.rolling_vwap(h, lo, c, v)) if reliable else None,
        "vwap_note": "volume-weighted typical price over 20 daily bars; not an intraday VWAP",
    }

    # --------------------------------------------------------- structure
    lv = stc.levels(h, lo, c)
    sup = stc.nearest(lv, "support")
    res = stc.nearest(lv, "resistance")
    out["structure"] = {
        "levels": lv[:8], "nearest_support": sup, "nearest_resistance": res,
        "breakout_55d": stc.breakout(c, h, lo, 55), "breakout_20d": stc.breakout(c, h, lo, 20),
        "consolidation": stc.consolidation(h, lo, c), "gaps_60d": stc.gaps(o, h, lo),
        "fifty_two_week": stc.fifty_two_week(c, h, lo),
    }

    # ----------------------------------------------------------- relative
    rel: dict = {}
    for name, bench in (("nifty", benchmark), ("sector", sector)):
        if bench is None or bench.empty:
            rel[name] = {"status": "unavailable"}
            continue
        bc = bench["aclose"] if "aclose" in bench else bench["close"]
        rel[name] = {"status": "ok"}
        for k, lbl in ((63, "3m"), (126, "6m"), (252, "12m")):
            rel[name][f"excess_{lbl}_pp"] = _last(ind.relative_strength(c, bc, k))
    out["relative"] = rel

    # ------------------------------------------------------- timeframes
    wk = c.resample("W-FRI").last().dropna()
    mo = c.resample("ME").last().dropna()
    out["timeframes"] = {"daily": _trend_of(c, 50), "weekly": _trend_of(wk, 30),
                         "monthly": _trend_of(mo, 10)}

    # ------------------------------------------------- entry and invalidation
    atr_v = _last(a)
    e20 = emas["ema20"]
    if atr_v and e20:
        zone_lo, zone_hi = e20 - 0.5 * atr_v, e20 + 0.5 * atr_v
        max_px = e20 + 1.0 * atr_v
        support_below = None
        for lvl in sorted([x for x in lv if x["kind"] == "support" and x["price"] < zone_lo
                           and x["touches"] >= 2], key=lambda x: -x["price"]):
            support_below = lvl
            break
        if support_below and support_below["price"] > zone_lo - 3 * atr_v:
            inval = support_below["price"] - 0.5 * atr_v
            basis = f"0.5 ATR below the {support_below['touches']}-touch support at {support_below['price']}"
        else:
            inval = zone_lo - 2 * atr_v
            basis = "2 ATR below the entry zone (no multi-touch support close below it)"
        extended = last > max_px
        out["levels"] = {
            "entry_zone": [round(zone_lo, 2), round(zone_hi, 2)],
            "max_entry_price": round(max_px, 2),
            "extended_above_zone": extended,
            "invalidation_price": round(inval, 2), "invalidation_basis": basis,
            "trend_invalidation": "a weekly close below the 200-day average"
                                  + (f" ({smas['sma200']:.2f})" if smas["sma200"] else ""),
            "risk_to_invalidation_pct": round((inval / min(last, zone_hi) - 1) * 100, 2),
            "method": "entry zone = EMA20 +/- 0.5 ATR(14); max price = EMA20 + 1 ATR; for timing only",
        }

    # ------------------------------------------------------------- score
    checks = [
        ("above_200dma", trend["above_sma200"] if smas["sma200"] else None),
        ("sma50_above_sma200", trend["golden_alignment"] if smas["sma200"] else None),
        ("adx_trending_up", None if adx_v is None else bool(adx_v >= 20 and (trend["plus_di"] or 0) > (trend["minus_di"] or 0))),
        ("supertrend_up", trend["supertrend_direction"] == "up" if trend["supertrend"] else None),
        ("macd_hist_positive", None if trend["macd_hist"] is None else trend["macd_hist"] > 0),
        ("rsi_between_40_and_70", None if r is None else 40 <= r <= 70),
        ("outperforming_nifty_6m", None if rel.get("nifty", {}).get("excess_6m_pp") is None
         else rel["nifty"]["excess_6m_pp"] > 0),
        ("volatility_not_high", None if out["volatility"]["regime"] is None else out["volatility"]["regime"] != "high"),
        ("weekly_uptrend", None if out["timeframes"]["weekly"] == "insufficient_data"
         else out["timeframes"]["weekly"] == "up"),
    ]
    avail = [x for x in checks if x[1] is not None]
    passed = [x[0] for x in avail if x[1]]
    out["score"] = {"value": round(len(passed) / len(avail) * 100, 1) if avail else None,
                    "passed": passed, "failed": [x[0] for x in avail if not x[1]],
                    "unavailable": [x[0] for x in checks if x[1] is None],
                    "method": "share of named conditions met; a description of the trend, not a forecast"}
    if trend["above_sma200"] and trend["golden_alignment"] and out["timeframes"]["weekly"] == "up":
        stance = "uptrend"
    elif smas["sma200"] and not trend["above_sma200"] and out["timeframes"]["weekly"] == "down":
        stance = "downtrend"
    else:
        stance = "mixed"
    out["stance"] = stance
    out["status"] = "ok"
    return out
