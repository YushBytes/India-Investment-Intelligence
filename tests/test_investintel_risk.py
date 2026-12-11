"""Phase 8: charges, tax, risk measures, allocation and purchase plans."""

import numpy as np
import pandas as pd
import pytest

from investintel.profile import InvestmentProfile
from investintel.risk import allocation as al, costs as cs, metrics as rm

S = cs.load()


# ------------------------------------------------------------------ charges

def test_buy_charges_by_hand():
    c = cs.charges(S, "BUY", 10000)
    assert c["brokerage"] == 10.0                    # 0.1% of 10,000, under the Rs 20 cap
    assert c["stt"] == 10.0 and c["stamp_duty"] == 1.5 and c["dp"] == 0
    exch, sebi, ipft = 10000 * 0.0000307, 10000 * 0.000001, 10000 * 0.000001
    assert c["gst"] == pytest.approx((10 + exch + sebi + ipft) * 0.18, abs=0.01)
    assert c["schedule_verified_on"] == "2026-12-11"


def test_brokerage_cap_minimum_and_sell_side_dp():
    assert cs.charges(S, "BUY", 1_000_000)["brokerage"] == 20.0
    assert cs.charges(S, "BUY", 1000)["brokerage"] == 5.0
    sell = cs.charges(S, "SELL", 10000)
    assert sell["dp"] == 20.0 and sell["stamp_duty"] == 0.0


def test_capital_gains_tax_buckets_and_exemption():
    lots = [{"gain": 50000, "holding_days": 100}, {"gain": 200000, "holding_days": 500}]
    t = cs.capital_gains_tax(S, lots)
    assert t["stcg_tax"] == pytest.approx(50000 * 0.20 * 1.04)
    assert t["ltcg_tax"] == pytest.approx((200000 - 125000) * 0.125 * 1.04)
    t2 = cs.capital_gains_tax(S, [{"gain": -30000, "holding_days": 10}, {"gain": 100000, "holding_days": 400}])
    assert t2["long_term_gain"] == 70000 and t2["estimated_tax"] == 0


def test_schedule_can_be_overridden_in_settings(conn):
    from investintel import db
    raw = dict(S.raw, brokerage_max_inr=0.0, brokerage_min_inr=0.0, verified_on="2027-01-01")
    db.put_setting(conn, "cost_schedule", raw)
    assert cs.charges(cs.load(conn), "BUY", 10000)["brokerage"] == 0.0


# --------------------------------------------------------------- risk metrics

def synthetic_closes(n=800, seed=3):
    """SYNTHETIC prices for arithmetic checks only."""
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2019-06-03", periods=n)
    mkt = rng.normal(0.0004, 0.01, n)
    data = {"MKT": 100 * np.exp(np.cumsum(mkt)),
            "A": 100 * np.exp(np.cumsum(1.5 * mkt + rng.normal(0, 0.005, n))),
            "B": 100 * np.exp(np.cumsum(0.5 * mkt + rng.normal(0, 0.005, n)))}
    return pd.DataFrame(data, index=idx)


def test_beta_recovers_the_construction():
    r = rm.returns(synthetic_closes())
    assert rm.beta(r["A"], r["MKT"]) == pytest.approx(1.5, abs=0.1)
    assert rm.beta(r["B"], r["MKT"]) == pytest.approx(0.5, abs=0.1)


def test_max_drawdown_by_hand():
    assert rm.max_drawdown(pd.Series([100, 120, 60, 90, 130.0])) == pytest.approx(-0.5)


def test_var_and_shortfall_are_ordered_and_window_stated():
    st = rm.series_stats(rm.returns(synthetic_closes())["A"])
    assert st["expected_shortfall_95_1d"] >= st["var_95_1d"] > 0
    assert st["var_99_1d"] >= st["var_95_1d"] and " to " in st["window"]


def test_portfolio_risk_report():
    c = synthetic_closes()
    out = rm.portfolio(c[["A", "B"]], {"A": 0.5, "B": 0.5, "GONE": 0.1}, bench=c["MKT"],
                       sectors={"A": "IT", "B": "FMCG"})
    assert out["status"] == "ok" and out["missing_history"] == ["GONE"]
    assert 0.8 < out["beta"] < 1.2
    assert out["diversification_ratio"] >= 1.0
    assert sum(out["risk_contribution_pct"].values()) == pytest.approx(100, abs=0.1)
    covid = next(x for x in out["stress_tests"] if x["scenario"] == "2020_covid_crash")
    assert covid["kind"] == "historical"
    assert any(x.get("kind") == "hypothetical" for x in out["stress_tests"])


def test_short_history_is_insufficient_not_computed():
    assert rm.series_stats(pd.Series([0.01] * 10))["status"] == "insufficient_data"


# ------------------------------------------------------------------ weights

def test_weighting_schemes_respect_caps_and_sum_to_one():
    cov = rm.shrunk_covariance(rm.returns(synthetic_closes()))
    for w in (al.inverse_vol(cov), al.risk_parity(cov), al.min_variance(cov, cap=0.5)):
        assert sum(w.values()) == pytest.approx(1.0)
        assert all(v >= -1e-9 for v in w.values())
    assert max(al.min_variance(cov, cap=0.5).values()) <= 0.5 + 1e-6
    with pytest.raises(ValueError):
        al.min_variance(cov, cap=0.2)


def test_risk_parity_equalises_contributions():
    cov = pd.DataFrame([[0.04, 0.0], [0.0, 0.01]], index=["x", "y"], columns=["x", "y"])
    w = al.risk_parity(cov)
    assert w["x"] == pytest.approx(1 / 3, abs=1e-3) and w["y"] == pytest.approx(2 / 3, abs=1e-3)


# ------------------------------------------------------------------- plans

P = InvestmentProfile(max_position_pct=20, max_sector_pct=40, cash_reserve_pct=5, staged_tranches=1,
                      min_order_value_inr=500, max_single_purchase_pct_of_cash=100)


def test_plan_buys_whole_shares_and_never_overspends():
    plan = al.plan_purchases(10000, {"X.NS": 0.2, "Y.NS": 0.2, "Z.NS": 0.2},
                             {"X.NS": 333.3, "Y.NS": 1234.5, "Z.NS": 4999.0}, {}, {}, P)
    d = plan.to_dict()
    assert d["orders"] and all(isinstance(o["quantity"], int) and o["quantity"] > 0 for o in d["orders"])
    assert d["total_outlay"] <= 10000 - 500 + 1e-6            # 5% reserve kept
    assert d["remaining_cash"] >= 0
    assert any(s["symbol"] == "Z.NS" for s in d["skipped"])     # one share exceeds its 20% slot


def test_plan_respects_sector_limit_existing_holdings_and_max_price():
    plan = al.plan_purchases(
        50000, {"BANK1.NS": 0.2, "BANK2.NS": 0.2, "IT1.NS": 0.2},
        {"BANK1.NS": 100.0, "BANK2.NS": 100.0, "IT1.NS": 500.0},
        {"BANK0.NS": 35000.0}, {"BANK0.NS": "Fin", "BANK1.NS": "Fin", "BANK2.NS": "Fin", "IT1.NS": "IT"}, P,
        max_prices={"IT1.NS": 450.0})
    d = plan.to_dict()
    # the existing holding alone is 35,000 of 85,000 (41%), already over the 40% limit
    assert not [o for o in d["orders"] if o["symbol"].startswith("BANK")]
    assert any("sector limit" in s["reason"] for s in d["skipped"] if s["symbol"].startswith("BANK"))
    assert any("Fin" in n and "already above" in n for n in d["notes"])
    assert any(s["symbol"] == "IT1.NS" and "maximum acceptable" in s["reason"] for s in d["skipped"])


def test_pending_sale_proceeds_are_not_spent():
    d = al.plan_purchases(1000, {"X.NS": 0.2}, {"X.NS": 100.0}, {}, {}, P, pending_settlement=50000).to_dict()
    assert d["total_outlay"] <= 1000 and d["pending_settlement_not_used"] == 50000


def test_staged_plan_buys_one_tranche():
    staged = InvestmentProfile(max_position_pct=20, max_sector_pct=40, staged_tranches=4,
                               max_single_purchase_pct_of_cash=100)
    plan = al.plan_purchases(100000, {"X.NS": 0.2}, {"X.NS": 100.0}, {}, {}, staged)
    assert plan.orders[0].value <= 0.2 * 100000 / 4 + 100


def test_trims_mark_proceeds_as_unsettled():
    trims = al.rebalance_trims([{"symbol": "A.NS", "market_value": 60000, "price": 100, "quantity": 600},
                                {"symbol": "B.NS", "market_value": 40000, "price": 100, "quantity": 400}], P)
    assert {t["symbol"] for t in trims} == {"A.NS", "B.NS"}
    assert all("T+1" in t["settlement"] for t in trims)
