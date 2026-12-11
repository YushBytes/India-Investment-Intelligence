"""Phase 13: features without look-ahead, walk-forward purging, promotion, backtest.

All price series here are SYNTHETIC, seeded random walks built for these
checks. No result in this file is a claim about any market.
"""

import datetime as dt

import numpy as np
import pandas as pd
import pytest

from investintel import prices
from investintel.quant import backtest as bt, features as ft, models as md, registry, research


def synthetic_market(n_days=2600, n_stocks=60, seed=11):
    """SYNTHETIC: a market factor plus a persistent per-stock drift (so there is signal to find)."""
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2012-01-02", periods=n_days)
    mkt = rng.normal(0.0003, 0.01, n_days)
    drift = rng.normal(0, 0.0004, n_stocks)
    rets = mkt[:, None] + drift[None, :] + rng.normal(0, 0.015, (n_days, n_stocks))
    close = pd.DataFrame(100 * np.exp(np.cumsum(rets, axis=0)), index=idx,
                         columns=[f"S{i:02d}.NS" for i in range(n_stocks)])
    vol = pd.DataFrame(rng.integers(100_000, 1_000_000, (n_days, n_stocks)).astype(float), index=idx,
                       columns=close.columns)
    bench = pd.Series(100 * np.exp(np.cumsum(mkt)), index=idx)
    return close, vol, bench


# ------------------------------------------------------------------ features

def test_features_do_not_see_the_future():
    close, vol, bench = synthetic_market(800, 10)
    d = ft.month_ends(close.index)[-6]
    base = ft.panel(close, vol, bench, 1)
    tampered = close.copy()
    tampered.loc[tampered.index > d] *= 3.0          # rewrite everything after the decision date
    after = ft.panel(tampered, vol, bench, 1)
    a = base[base["date"] == d].set_index("symbol")[ft.FEATURES]
    b = after[after["date"] == d].set_index("symbol")[ft.FEATURES]
    pd.testing.assert_frame_equal(a, b)


def test_label_starts_at_the_next_session_not_the_decision_close():
    close, vol, bench = synthetic_market(600, 3)
    pnl = ft.panel(close, vol, bench, 1)
    row = pnl.dropna(subset=["fwd_excess"]).iloc[0]
    i = close.index.get_loc(row["date"])
    s = row["symbol"]
    exp = (close[s].iloc[i + 1 + 21] / close[s].iloc[i + 1] - 1) - (bench.iloc[i + 1 + 21] / bench.iloc[i + 1] - 1)
    assert row["fwd_excess"] == pytest.approx(exp)
    assert row["label_date"] == close.index[i + 1 + 21]


def test_unlabelled_recent_dates_are_kept_but_have_no_label():
    close, vol, bench = synthetic_market(600, 3)
    pnl = ft.panel(close, vol, bench, 6)
    assert pnl["y"].isna().any() and pnl["y"].notna().any()


# ------------------------------------------------------------ walk-forward

@pytest.fixture(scope="module")
def evals():
    close, vol, bench = synthetic_market()
    return ft.panel(close, vol, bench, 3), md.walk_forward(ft.panel(close, vol, bench, 3), 3, min_train_rows=500)


def test_training_labels_end_before_each_test_year(evals):
    pnl, ev = evals
    for fold in ev["logistic_l2"].folds:
        start = pd.Timestamp(fold["purged_after"])
        used = pnl.dropna(subset=["y"])
        used = used[used["label_date"] < start]
        assert len(used) == fold["train_rows"]
        assert used["label_date"].max() < start


def test_every_candidate_and_baseline_is_evaluated_out_of_sample(evals):
    _, ev = evals
    for name in ("logistic_l2", "random_forest", "gradient_boosting", "momentum_rule", "base_rate"):
        s = ev[name].summary
        assert s["folds"] >= 4, name
        assert ev[name].oos["date"].dt.year.min() >= min(f["year"] for f in ev[name].folds)


def test_base_rate_auc_is_one_half(evals):
    _, ev = evals
    assert ev["base_rate"].summary["auc_mean"] == pytest.approx(0.5)


# ----------------------------------------------------------------- promotion

def _ev(**s):
    e = md.Evaluation(6)
    base = {"folds": 10, "rows": 20000, "auc_mean": 0.56, "brier_mean": 0.240, "rank_ic_mean": 0.05,
            "rank_ic_positive_share": 0.8, "top_decile_positive_share": 0.8, "ece": 0.02}
    base.update(s)
    e.summary = base
    return e


def _set(**cand):
    return {"m": _ev(**cand), "momentum_rule": _ev(auc_mean=0.53, ece=None),
            "base_rate": _ev(auc_mean=0.5, brier_mean=0.249)}


def test_a_model_that_passes_the_statistics_is_only_experimental_without_point_in_time_data():
    status, why = md.promote("m", _set())
    assert status == "experimental" and "survivorship" in why[0]
    assert md.promote("m", _set(), point_in_time_universe=True) == ("approved", [])


@pytest.mark.parametrize("change,needle", [
    ({"auc_mean": 0.52}, "below 0.53"),
    ({"auc_mean": 0.532}, "momentum rule"),
    ({"brier_mean": 0.25}, "base rate"),
    ({"rank_ic_positive_share": 0.5}, "rank IC"),
    ({"top_decile_positive_share": 0.4}, "top decile"),
    ({"ece": 0.08}, "calibration"),
    ({"rows": 100}, "out-of-sample rows"),
])
def test_each_promotion_rule_can_reject(change, needle):
    status, why = md.promote("m", _set(**change), point_in_time_universe=True)
    assert status == "rejected" and any(needle in w for w in why)


def test_ece_of_perfect_calibration_is_zero():
    p = np.repeat([0.2, 0.8], 1000)
    y = np.r_[np.r_[np.ones(200), np.zeros(800)], np.r_[np.ones(800), np.zeros(200)]]
    assert md.ece(p, y) == pytest.approx(0.0, abs=1e-9)


# ------------------------------------------------------------------ backtest

def test_backtest_fills_at_the_next_open_not_the_signal_close():
    idx = pd.bdate_range("2024-01-01", "2024-04-30")
    close = pd.DataFrame({"A.NS": 100.0}, index=idx)
    open_ = pd.DataFrame({"A.NS": 100.0}, index=idx)
    d = ft.month_ends(idx)[0]
    nxt = idx[idx.get_loc(d) + 1]
    open_.loc[nxt, "A.NS"] = 200.0          # the next open doubles: a fill there buys half the shares
    vol = pd.DataFrame({"A.NS": 1e9}, index=idx)
    r = bt.run("t", bt.equal_weight_score, close, open_, vol, idx[0], top_n=1, capital=100_000,
               slippage_bps=0)
    assert r.trades >= 1
    held_value = r.equity.loc[nxt]
    assert held_value < 100_000 * 0.6, "shares were bought at the next open (200), then marked at 100"


def test_backtest_never_spends_more_than_cash_and_pays_charges():
    close, vol, _ = synthetic_market(400, 8)
    res = bt.run("ew", bt.equal_weight_score, close, close, vol, close.index[260], top_n=8, capital=50_000)
    assert res.costs_paid > 0 and (res.equity.dropna() > 0).all()
    assert res.stats()["notes"] == bt.BIASES


def test_a_missing_bar_is_valued_at_the_last_price_not_zero():
    idx = pd.bdate_range("2024-01-01", "2024-03-29")
    close = pd.DataFrame({"A.NS": 100.0}, index=idx)
    vol = pd.DataFrame({"A.NS": 1e9}, index=idx)
    r = bt.run("t", bt.equal_weight_score, close, close, vol, idx[0], top_n=1, capital=100_000, slippage_bps=0)
    gap_day = idx[-5]
    close2 = close.copy()
    close2.loc[gap_day, "A.NS"] = np.nan
    r2 = bt.run("t", bt.equal_weight_score, close2, close, vol, idx[0], top_n=1, capital=100_000, slippage_bps=0)
    assert r2.equity.loc[gap_day] == pytest.approx(r.equity.loc[gap_day])


def test_sip_reports_an_xirr_close_to_the_series_growth():
    idx = pd.bdate_range("2020-01-01", "2024-12-31")
    px = pd.Series(100 * 1.10 ** ((idx - idx[0]).days / 365.25), index=idx)   # SYNTHETIC 10% a year
    out = bt.sip("sip", px, idx[0], monthly=10_000)
    assert out["xirr"] == pytest.approx(0.10, abs=0.01)


# ------------------------------------------------------------- end to end

def test_training_records_every_candidate_and_approves_nothing_without_point_in_time_data(conn):
    close, vol, bench = synthetic_market(2000, 40)
    rows = []
    for s in close.columns:
        rows += [(s, d.date().isoformat(), c, c, c, c, c, int(v), "synthetic", "x")
                 for d, c, v in zip(close.index, close[s], vol[s], strict=True)]
    rows += [("^NSEI", d.date().isoformat(), c, c, c, c, c, 0, "synthetic", "x") for d, c in bench.items()]
    conn.executemany("INSERT INTO prices VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
    out = research.train(conn, prices.PriceStore(conn), list(close.columns), horizon_months=3, backtests=False)
    assert out["status"] == "ok" and out["approved"] is None
    models = registry.list_models(conn)
    assert {m["name"] for m in models} == {"logistic_l2", "random_forest", "gradient_boosting"}
    assert all(m["status"] in ("rejected", "experimental") for m in models)
    assert registry.predict_for(conn, prices.PriceStore(conn), "S00.NS")["status"] == "no_approved_model"
    assert dt.date.today().isoformat()[:4] in out["report_file"]
