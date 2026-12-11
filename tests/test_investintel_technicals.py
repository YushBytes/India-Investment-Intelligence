"""Phase 5: the price store and the technical analysis engine.

Synthetic series below are labelled as such and exist to pin arithmetic. The
store and the end-to-end report run on recorded Yahoo and NSE responses.
"""

import datetime as dt
import math

import numpy as np
import pandas as pd
import pytest

import _india
from conftest import FIX
from investintel import prices
from investintel.technicals import analysis as ta, indicators as ind, structure as stc

CHART_TCS = FIX / "yahoo-chart-TCS.NS-1d-2024-06-03-to-2026-12-10.json"
CHART_NSEI = FIX / "yahoo-chart-NSEI-1d-2024-06-03-to-2026-12-10.json"
MOMENT = dt.datetime(2026, 12, 11, 8, 0, tzinfo=_india.IST)


def store(conn, today=dt.date(2026, 12, 10)):
    svc = _india.service(moment=MOMENT, **{"chart/TCS.NS": str(CHART_TCS), "chart/%5ENSEI": str(CHART_NSEI)})
    return prices.PriceStore(conn, service=svc, today=today)


def synthetic(n=400, seed=1, drift=0.0005, vol=0.015, start=100.0):
    """SYNTHETIC test series: a seeded random walk, for arithmetic checks only."""
    rng = np.random.default_rng(seed)
    r = rng.normal(drift, vol, n)
    close = start * np.exp(np.cumsum(r))
    idx = pd.bdate_range("2023-01-02", periods=n)
    high = close * (1 + rng.uniform(0, 0.01, n))
    low = close * (1 - rng.uniform(0, 0.01, n))
    open_ = np.r_[close[0], close[:-1]]
    vol_ = rng.integers(100_000, 1_000_000, n).astype(float)
    df = pd.DataFrame({"open": open_, "high": np.maximum.reduce([high, open_, close]),
                       "low": np.minimum.reduce([low, open_, close]), "close": close,
                       "adj_close": close, "volume": vol_}, index=idx)
    for c in ("open", "high", "low", "close"):
        df["a" + c] = df[c]
    return df


# ------------------------------------------------------------- reference checks

STOCKCHARTS_RSI_DATA = [44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.10, 45.42, 45.84, 46.08, 45.89, 46.03,
                        45.61, 46.28, 46.28, 46.00, 46.03, 46.41, 46.22, 45.64, 46.21, 46.25, 45.71, 46.45,
                        45.78, 45.35, 44.03, 44.18, 44.22, 44.57, 43.42, 42.66, 43.13]


def naive_wilder_rsi(closes, n=14):
    """Wilder's RSI written out longhand, as an independent reference."""
    ch = [b - a for a, b in zip(closes, closes[1:], strict=False)]
    g = sum(max(x, 0) for x in ch[:n]) / n
    lo = sum(max(-x, 0) for x in ch[:n]) / n
    out = [100 - 100 / (1 + g / lo)]
    for x in ch[n:]:
        g = (g * (n - 1) + max(x, 0)) / n
        lo = (lo * (n - 1) + max(-x, 0)) / n
        out.append(100 - 100 / (1 + g / lo))
    return out


def test_rsi_matches_wilders_definition_on_the_stockcharts_dataset():
    got = ind.rsi(pd.Series(STOCKCHARTS_RSI_DATA)).dropna().tolist()
    ref = naive_wilder_rsi(STOCKCHARTS_RSI_DATA)
    assert len(got) == len(ref) == 19
    assert got == pytest.approx(ref, abs=1e-9)
    # StockCharts publishes 70.53 here because its table rounds the
    # intermediate averages to two places; unrounded Wilder gives 70.46.
    assert got[0] == pytest.approx(70.46, abs=0.01)


def test_rsi_is_100_with_no_losses():
    assert ind.rsi(pd.Series(np.arange(1.0, 30.0))).dropna().eq(100).all()


def test_ema_seeds_with_the_sma_and_then_smooths():
    s = pd.Series([1.0, 2, 3, 4, 5, 6])
    e = ind.ema(s, 3)
    assert math.isnan(e.iloc[1]) and e.iloc[2] == pytest.approx(2.0)
    assert e.iloc[3] == pytest.approx(0.5 * 4 + 0.5 * 2.0)


def test_wilder_smoothing_recursion():
    w = ind.wilder(pd.Series([2.0, 4, 6, 8]), 3)
    assert w.iloc[2] == pytest.approx(4.0) and w.iloc[3] == pytest.approx((4.0 * 2 + 8) / 3)


def test_atr_on_a_hand_built_series():
    h = pd.Series([10.0, 11, 12, 11.5])
    lo = pd.Series([9.0, 9.5, 10.5, 10])
    c = pd.Series([9.5, 10.5, 11.5, 10.2])
    tr = ind.true_range(h, lo, c)
    assert tr.tolist() == pytest.approx([1.0, 1.5, 1.5, 1.5])
    assert ind.atr(h, lo, c, 2).iloc[1] == pytest.approx(1.25)


def test_bollinger_of_a_constant_is_flat_and_pct_b_undefined():
    bb = ind.bollinger(pd.Series([50.0] * 25))
    assert bb["width"].iloc[-1] == 0 and math.isnan(bb["pct_b"].iloc[-1])


def test_obv_and_relative_volume_by_hand():
    c = pd.Series([10.0, 11, 10, 10, 12])
    v = pd.Series([100.0, 200, 300, 400, 500])
    assert ind.obv(c, v).tolist() == [0, 200, -100, -100, 400]
    rv = ind.relative_volume(pd.Series([10.0, 10, 10, 30]), 3)
    assert rv.iloc[-1] == pytest.approx(3.0)


def test_relative_volume_is_nan_not_infinite_on_zero_volume_history():
    rv = ind.relative_volume(pd.Series([0.0, 0, 0, 100]), 3)
    assert math.isnan(rv.iloc[-1])


def test_historical_volatility_annualises_with_sqrt_252():
    c = pd.Series(100 * np.exp(np.cumsum([0.01, -0.01] * 20)))
    hv = ind.historical_volatility(c, 20).iloc[-1]
    expected = pd.Series(np.log(c / c.shift(1))).iloc[-20:].std(ddof=1) * math.sqrt(252)
    assert hv == pytest.approx(expected)


def test_adx_and_supertrend_on_a_steady_rise():
    df = synthetic(300, drift=0.004, vol=0.002)
    a = ind.adx(df["high"], df["low"], df["close"])
    assert a["adx"].iloc[-1] > 25 and a["plus_di"].iloc[-1] > a["minus_di"].iloc[-1]
    assert ind.supertrend(df["high"], df["low"], df["close"])["direction"].iloc[-1] == 1


def test_macd_is_the_difference_of_emas():
    c = synthetic(200)["close"]
    m = ind.macd(c)
    assert m["macd"].iloc[-1] == pytest.approx(ind.ema(c, 12).iloc[-1] - ind.ema(c, 26).iloc[-1])
    assert m["hist"].iloc[-1] == pytest.approx(m["macd"].iloc[-1] - m["signal"].iloc[-1])


def test_relative_strength_aligns_on_common_dates():
    a = pd.Series([100.0, 110, 121], index=pd.to_datetime(["2026-01-01", "2026-01-02", "2026-01-05"]))
    b = pd.Series([100.0, 100, 100, 100], index=pd.to_datetime(["2026-01-01", "2026-01-02", "2026-01-03",
                                                                "2026-01-05"]))
    assert ind.relative_strength(a, b, 2).iloc[-1] == pytest.approx(21.0)


# --------------------------------------------------------------- structure

def test_swing_levels_cluster_and_count_touches():
    idx = pd.bdate_range("2025-01-01", periods=60)
    base = np.tile(np.r_[np.linspace(100, 110, 10), np.linspace(110, 100, 10)], 3)
    s = pd.Series(base, index=idx)
    lv = stc.levels(s + 0.5, s - 0.5, s, k=3)
    tops = [x for x in lv if abs(x["price"] - 110.5) < 1]
    assert tops and tops[0]["touches"] >= 2


def test_breakout_detection():
    idx = pd.bdate_range("2025-01-01", periods=60)
    c = pd.Series([100.0] * 59 + [120.0], index=idx)
    out = stc.breakout(c, c + 1, c - 1, 55)
    assert out["state"] == "breakout"


def test_gap_detection_and_fill():
    idx = pd.bdate_range("2025-01-01", periods=5)
    o = pd.Series([100.0, 101, 110, 109, 103], index=idx)
    h = pd.Series([101.0, 102, 112, 110, 104], index=idx)
    lo = pd.Series([99.0, 100, 108, 106, 101], index=idx)
    g = stc.gaps(o, h, lo, lookback=5)
    assert g and g[0]["direction"] == "up" and g[0]["filled"] is True


# ----------------------------------------------------------- data guards

def test_an_unadjusted_split_truncates_the_series():
    df = synthetic(400)
    for c in ("aopen", "ahigh", "alow", "aclose"):
        df.iloc[200:, df.columns.get_loc(c)] /= 2       # a 2:1 split left unadjusted
    p = ta.prepare(df)
    assert p.breaks and p.truncated_from == df.index[200].date().isoformat()
    assert len(p.df) == 200


def test_a_series_marked_for_refresh_is_refused():
    df = synthetic(100)
    df.attrs["status"] = "needs_full_refresh"
    with pytest.raises(ta.TechnicalDataError):
        ta.prepare(df)


def test_too_short_a_series_is_insufficient_not_computed():
    out = ta.analyse(synthetic(30))
    assert out["status"] == "insufficient_data" and "trend" not in out


def test_zero_volume_makes_volume_indicators_unavailable():
    df = synthetic(300)
    df.loc[df.index[::3], "volume"] = 0
    out = ta.analyse(df)
    assert out["volume"]["reliable"] is False and out["volume"]["relative_volume"] is None


def test_report_values_are_finite_or_none():
    out = ta.analyse(synthetic(600))
    def walk(x):
        if isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
        elif isinstance(x, float):
            assert math.isfinite(x)
    walk(out)
    assert out["score"]["method"].startswith("share of named conditions")


# --------------------------------------------------------- the price store

def test_store_loads_recorded_history_and_adjusts(conn):
    ps = store(conn)
    r = ps.refresh("TCS.NS")
    assert r.status == "refreshed_full" and r.rows > 600
    assert r.last_day == "2026-12-10"
    f = ps.frame("TCS.NS")
    assert {"aclose", "factor"} <= set(f.columns)
    assert (f["factor"] > 0).all() and f["factor"].iloc[-1] == pytest.approx(1.0)
    assert ps.refresh("TCS.NS").status == "up_to_date"


def test_store_end_to_end_technical_report(conn):
    ps = store(conn)
    ps.refresh("TCS.NS")
    ps.refresh("^NSEI")
    out = ta.analyse(ps.frame("TCS.NS"), benchmark=ps.frame("^NSEI"), last_session=dt.date(2026, 12, 10))
    assert out["status"] == "ok" and out["data"]["sessions_behind"] == 0
    assert out["relative"]["nifty"]["status"] == "ok"
    assert out["levels"]["invalidation_price"] < out["levels"]["entry_zone"][0]
    assert out["stance"] in ("uptrend", "downtrend", "mixed")


def test_bhavcopy_append_uses_one_request_for_every_stored_symbol(conn):
    ps = store(conn)
    ps.refresh("TCS.NS")
    conn.execute("DELETE FROM prices WHERE symbol='TCS.NS' AND day >= '2026-11-12'")
    ps._set_meta("TCS.NS", "ok")
    svc = _india.service(moment=MOMENT)
    out = ps.update_from_bhavcopy(dt.date(2026, 11, 12), provider=svc.registry.get("nse_bhavcopy"))
    assert out["appended"] == 1
    row = conn.execute("SELECT source FROM prices WHERE symbol='TCS.NS' AND day='2026-11-12'").fetchone()
    assert row["source"] == "nse_bhavcopy"


def test_bhavcopy_append_refuses_an_unadjusted_split_sized_move(conn):
    ps = store(conn)
    ps.refresh("TCS.NS")
    conn.execute("DELETE FROM prices WHERE symbol='TCS.NS' AND day >= '2026-11-12'")
    conn.execute("UPDATE prices SET close = close * 3 WHERE symbol='TCS.NS' AND day = "
                 "(SELECT MAX(day) FROM prices WHERE symbol='TCS.NS')")
    svc = _india.service(moment=MOMENT)
    out = ps.update_from_bhavcopy(dt.date(2026, 11, 12), provider=svc.registry.get("nse_bhavcopy"))
    assert out["flagged"] == ["TCS.NS"] and ps.meta("TCS.NS")["status"] == "needs_full_refresh"
    with pytest.raises(ta.TechnicalDataError):
        ta.prepare(ps.frame("TCS.NS"))


def test_a_failed_provider_is_a_failure_not_an_empty_history(conn):
    from indiacore.providers import transport as tr
    svc = _india.service(moment=MOMENT, **{"chart/TCS.NS": tr.HttpError(503, "Unavailable")})
    ps = prices.PriceStore(conn, service=svc, today=dt.date(2026, 12, 10))
    r = ps.refresh("TCS.NS")
    assert r.status == "failed" and ps.meta("TCS.NS")["status"] == "failed"
    assert ps.frame("TCS.NS").empty


def test_symbol_parsing():
    assert prices.key("sbin") == "SBIN.NS"
    assert prices.key("^nsei") == "^NSEI"
    assert prices.key("INFY.BO") == "INFY.BO"
