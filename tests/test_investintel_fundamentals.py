"""Phase 4: statements, metrics, sector routing, valuation, import, store."""

import datetime as dt
import json
import math

import pytest

from conftest import FIX
from investintel.fundamentals import analysis, metrics as mt, sector, statements as st, valuation as vl
from investintel.sources import fundamentals as fs

NOW = dt.datetime(2026, 12, 11, tzinfo=dt.timezone.utc)


def load(sym):
    return fs.parse_yahoo(json.loads((FIX / f"yahoo-fundamentals-{sym}.json").read_text()), sym, NOW)


def period(end, ptype=st.ANNUAL, **items):
    p = st.Period(end=dt.date.fromisoformat(end), type=ptype)
    for k, v in items.items():
        p.figures[k] = st.Figure(float(v), "test")
    return p


# ------------------------------------------------------------- parsing

def test_real_tcs_payload_parses_into_annual_quarterly_and_ttm():
    fin = load("TCS.NS")
    assert len(fin.annual) >= 4 and len(fin.quarterly) >= 4 and fin.ttm is not None
    assert fin.currency == "INR" and fin.basis == "unknown"
    latest = fin.latest_annual()
    assert latest.end == dt.date(2026, 3, 31) and latest.label == "FY2026"
    # revenue maps from OperatingRevenue because TotalRevenue is absent
    assert latest.get("revenue") > 0 and "OperatingRevenue" in latest.figures["revenue"].note


def test_eps_absent_from_provider_is_derived_and_labelled():
    fin = load("TCS.NS")
    eps = fin.latest_annual().figures["diluted_eps"]
    assert eps.kind == st.DERIVED and "not a reported EPS" in eps.note


def test_an_etf_has_no_statements_and_fetch_refuses_it(make_fetcher):
    fin = load("NIFTYBEES.NS")
    assert fin.is_empty()
    f = make_fetcher({"NIFTYBEES.NS": FIX / "yahoo-fundamentals-NIFTYBEES.NS.json"})
    with pytest.raises(fs.FundamentalsError, match="no statement figures"):
        fs.fetch_yahoo("NIFTYBEES.NS", f)


def test_a_malformed_payload_raises():
    with pytest.raises(fs.FundamentalsError):
        fs.parse_yahoo({"chart": {}}, "X.NS", NOW)


def test_ttm_refuses_a_gap_in_the_quarters():
    qs = [period("2025-06-30", st.QUARTERLY, revenue=1), period("2025-09-30", st.QUARTERLY, revenue=1),
          period("2026-03-31", st.QUARTERLY, revenue=1), period("2026-06-30", st.QUARTERLY, revenue=1)]
    assert st.ttm_from_quarters(qs) is None


def test_ttm_sums_flows_and_keeps_the_latest_balance():
    qs = [period(d, st.QUARTERLY, revenue=10 * i, equity=100 * i)
          for i, d in enumerate(["2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30"], start=1)]
    t = st.ttm_from_quarters(qs)
    assert t.get("revenue") == 100 and t.get("equity") == 400


def test_point_in_time_view_uses_sebi_deadlines():
    fin = st.Financials("X.NS", annual=[period("2026-03-31", revenue=1)],
                        quarterly=[period("2026-06-30", st.QUARTERLY, revenue=1)])
    assert fin.as_of(dt.date(2026, 5, 29)).annual == []          # 59 days after FY end
    assert len(fin.as_of(dt.date(2026, 5, 30)).annual) == 1       # 60 days
    assert fin.as_of(dt.date(2026, 8, 13)).quarterly == []        # 44 days
    assert len(fin.as_of(dt.date(2026, 8, 14)).quarterly) == 1


# ------------------------------------------------------------- metrics

def test_metrics_match_hand_arithmetic():
    prev = period("2025-03-31", revenue=800, net_income=80, equity=400, total_assets=1000,
                  shares_outstanding=100)
    cur = period("2026-03-31", revenue=1000, operating_income=200, ebit=200, net_income=120,
                 equity=600, total_assets=1200, current_liabilities=200, current_assets=500,
                 inventory=100, total_debt=300, interest_expense=20, operating_cash_flow=150,
                 capex=-50, dividends_paid=-30, shares_outstanding=102, tax_provision=40,
                 pretax_income=160, invested_capital=900)
    fin = st.Financials("X.NS", annual=[prev, cur])
    st.derive_missing(cur)
    ms = mt.compute(fin, sector.MANUFACTURING)
    assert ms.get("revenue_growth") == pytest.approx(25.0)
    assert ms.get("net_income_growth") == pytest.approx(50.0)
    assert ms.get("operating_margin") == pytest.approx(20.0)
    assert ms.get("roe") == pytest.approx(120 / 500 * 100)        # average equity
    assert ms.get("roa") == pytest.approx(120 / 1100 * 100)
    assert ms.get("roce") == pytest.approx(200 / 1000 * 100)
    assert ms.get("roic") == pytest.approx(200 * (1 - 0.25) / 900 * 100)   # effective tax 25%
    assert ms.get("debt_to_equity") == pytest.approx(0.5)
    assert ms.get("interest_coverage") == pytest.approx(10)
    assert ms.get("current_ratio") == pytest.approx(2.5)
    assert ms.get("quick_ratio") == pytest.approx(2.0)
    assert ms.get("free_cash_flow") == pytest.approx(100)          # derived OCF + capex
    assert ms.get("cash_conversion") == pytest.approx(1.25)
    assert ms.get("dividend_payout") == pytest.approx(25.0)
    assert ms.get("share_dilution") == pytest.approx(2.0)


def test_growth_from_a_negative_base_is_not_meaningful():
    fin = st.Financials("X.NS", annual=[period("2025-03-31", net_income=-10),
                                        period("2026-03-31", net_income=20)])
    ms = mt.compute(fin, sector.MANUFACTURING)
    assert ms.get("net_income_growth") is None
    assert ms.absent["net_income_growth"].status == mt.NOT_MEANINGFUL


def test_lenders_get_lender_ratios_not_industrial_ones():
    fin = load("HDFCBANK.NS")
    ms = mt.compute(fin, sector.BANK)
    for name in ("current_ratio", "debt_to_equity", "interest_coverage", "operating_margin"):
        assert ms.absent[name].status == mt.NOT_APPLICABLE
    for name in ("nim_proxy", "credit_growth", "deposit_growth", "loan_to_deposit", "credit_cost"):
        assert ms.get(name) is not None, name
    assert ms.get("credit_cost") > 0, "provider's negative provision is quoted as a positive cost"
    assert "proxy" in ms.values["nim_proxy"].method
    # unavailable from any free source: reported as such, never invented
    for name in ("gnpa_pct", "casa_pct", "car_pct"):
        assert ms.absent[name].status == mt.UNAVAILABLE


def test_unknown_tax_rate_uses_the_stated_assumption():
    rate, note = mt.tax_rate(period("2026-03-31", pretax_income=-5, tax_provision=1))
    assert rate == mt.DEFAULT_TAX_RATE and "115BAA" in note


# ------------------------------------------------------------- sector

@pytest.mark.parametrize("industry,name,family", [
    ("Financial Services", "HDFC Bank Ltd.", sector.BANK),
    ("Financial Services", "Bajaj Finance Ltd.", sector.NBFC),
    ("Financial Services", "SBI Life Insurance Company Ltd.", sector.INSURANCE),
    ("Financial Services", "HDFC Asset Management Company Ltd.", sector.CAPITAL_MARKETS),
    ("Information Technology", "Infosys Ltd.", sector.IT),
    ("Power", "NTPC Ltd.", sector.UTILITIES),
    ("Fast Moving Consumer Goods", "ITC Ltd.", sector.FMCG),
])
def test_sector_routing(industry, name, family):
    assert sector.classify(industry, name).family == family


def test_deposits_do_not_make_a_deposit_taking_nbfc_a_bank():
    assert sector.classify("Financial Services", "Bajaj Finance Ltd.", has_deposits=True).family == sector.NBFC


# ----------------------------------------------------------- valuation

def test_dcf_value_matches_a_closed_form_case():
    # zero growth everywhere: PV of a level perpetuity = fcf / r
    v = vl.dcf_value(100.0, 0.0, 0.10, 0.0, 5, 5)
    assert v == pytest.approx(1000.0, rel=1e-9)


def test_dcf_refuses_a_rate_below_terminal_growth():
    with pytest.raises(ValueError):
        vl.dcf_value(100.0, 0.1, 0.04, 0.05)


def test_reverse_dcf_recovers_the_growth_that_built_the_price():
    rows = dict(free_cash_flow=100, total_debt=0, cash=0, shares_outstanding=10, revenue=1000)
    fin = st.Financials("X.NS", annual=[period(d, **rows) for d in ("2024-03-31", "2025-03-31", "2026-03-31")])
    a = vl.Assumptions()
    ev = vl.dcf_value(100, 0.12, a.cost_of_equity, a.terminal_growth)
    val = vl.Valuation(price=ev / 10, market_cap=ev, shares=10, enterprise_value=ev)
    out = vl.reverse_dcf(fin, val, sector.MANUFACTURING, a)
    assert out["implied_growth"] == pytest.approx(0.12, abs=1e-4)


def test_dcf_on_negative_cash_flow_is_refused_not_invented():
    fin = st.Financials("X.NS", annual=[period("2025-03-31", free_cash_flow=-5, shares_outstanding=1),
                                        period("2026-03-31", free_cash_flow=-5, shares_outstanding=1)])
    val = vl.multiples(fin, 10.0, sector.MANUFACTURING)
    out = vl.dcf(fin, val, mt.compute(fin, sector.MANUFACTURING), sector.MANUFACTURING)
    assert out["status"] == "not_meaningful"


def test_dcf_output_labels_its_assumptions_and_returns_a_range():
    fin = load("TCS.NS")
    rep = analysis.analyse(fin, 3200.0, sector.classify("Information Technology", "TCS"),
                           today=dt.date(2026, 12, 11))
    d = rep.valuation.dcf
    assert d["status"] == "ok"
    assert d["labels"]["discount_rate"] == "assumption"
    lo, base, hi = (d["scenarios"][k]["value_per_share"] for k in ("bear", "base", "bull"))
    assert lo < base < hi
    assert len(d["sensitivity"]["value_per_share"]) == 5
    assert rep.valuation.fair_value_range["note"].startswith("model outputs")


def test_pe_on_a_loss_is_not_meaningful():
    fin = st.Financials("X.NS", annual=[period("2026-03-31", net_income=-1, shares_outstanding=10, equity=50)])
    v = vl.multiples(fin, 10.0, sector.MANUFACTURING)
    assert v.multiples["pe"].status == "not_meaningful" and v.get("pe") is None


def test_lenders_get_residual_income_not_ev_multiples():
    fin = load("BAJFINANCE.NS")
    rep = analysis.analyse(fin, 1000.0, sector.classify("Financial Services", "Bajaj Finance Ltd."),
                           today=dt.date(2026, 12, 11))
    assert rep.valuation.multiples["ev_ebitda"].status == "not_applicable"
    assert rep.valuation.residual_income["status"] == "ok"
    assert rep.valuation.fair_value_range["method"] == "residual income scenarios"


def test_relative_percentile():
    out = vl.relative(10.0, [5, 8, 12, 20, 30])
    assert out["cheapness_percentile"] == pytest.approx(60.0)   # 3 of 5 peers dearer
    assert vl.relative(5.0, [1, 2, 3, 4], higher_is_cheaper=True)["cheapness_percentile"] == 100.0
    assert vl.relative(1.0, [1, 2])["status"] == "unavailable"


# ------------------------------------------------------- analysis report

def test_report_flags_the_provider_contradicting_itself():
    fin = load("HDFCBANK.NS")
    rep = analysis.analyse(fin, 1000.0, sector.classify("Financial Services", "HDFC Bank Ltd."),
                           today=dt.date(2026, 12, 11))
    codes = [f["code"] for f in rep.flags]
    assert "provider_inconsistency" in codes
    assert rep.data_quality["grade"] == "limited"


def test_scorecard_reports_completeness_alongside_score():
    s = analysis.scorecard("q", lambda m: {"a": 20}.get(m), [("a", 15, 10, 1), ("b", 1, 0, 1)])
    assert s.score == 100.0 and s.completeness == 0.5
    assert s.items[1]["result"] == "missing"


def test_report_is_json_serialisable():
    fin = load("TCS.NS")
    rep = analysis.analyse(fin, 3200.0, sector.classify("Information Technology", "TCS"),
                           today=dt.date(2026, 12, 11))
    text = json.dumps(rep.to_dict())
    assert "NaN" not in text and "Infinity" not in text


# ----------------------------------------------------- import and store

def test_manual_import_validates_and_reports_bad_rows(conn):
    csv_text = ("symbol,period_end,period_type,basis,field,value,source\n"
                "ABC.NS,2026-03-31,annual,consolidated,revenue,1000,AR FY26\n"
                "ABC,2026-03-31,annual,consolidated,revenue,1000,AR FY26\n"
                "ABC.NS,2026-03-31,weekly,consolidated,revenue,1000,AR FY26\n"
                "ABC.NS,2026-03-31,annual,consolidated,made_up,1000,AR FY26\n")
    rep = fs.import_manual(conn, csv_text)
    assert rep.accepted == 1 and len(rep.rejected) == 3


def test_supplementary_must_name_a_source_and_be_a_percentage(conn):
    rep = fs.import_manual(conn, json.dumps([
        {"symbol": "ABC.NS", "as_of": "2026-09-30", "field": "promoter_pledge_pct", "value": 3, "source": "NSE SHP"},
        {"symbol": "ABC.NS", "as_of": "2026-09-30", "field": "gnpa_pct", "value": 3},
        {"symbol": "ABC.NS", "as_of": "2026-09-30", "field": "car_pct", "value": 140, "source": "x"}]))
    assert rep.accepted == 1 and len(rep.rejected) == 2
    fin = fs.load(conn, "ABC.NS")
    assert fin.supplementary["promoter_pledge_pct"].value == 3


def test_manual_beats_provider_and_disagreement_is_recorded(conn):
    fin = load("TCS.NS")
    fs.save(conn, fin)
    provider_rev = fin.latest_annual().get("revenue")
    fs.import_manual(conn, "symbol,period_end,period_type,basis,field,value,source\n"
                           f"TCS.NS,2026-03-31,annual,consolidated,revenue,{provider_rev * 1.10},Annual report\n")
    merged = fs.load(conn, "TCS.NS")
    assert merged.latest_annual().get("revenue") == pytest.approx(provider_rev * 1.10)
    assert merged.latest_annual().figures["revenue"].kind == st.MANUAL
    assert any(c.field == "revenue" for c in merged.conflicts)


def test_store_round_trip_keeps_reported_figures_and_rederives_the_rest(conn):
    fin = load("TCS.NS")
    n = fs.save(conn, fin)
    assert n > 100
    back = fs.load(conn, "TCS.NS")
    assert back.latest_annual().get("net_income") == fin.latest_annual().get("net_income")
    assert back.latest_annual().figures["diluted_eps"].kind == st.DERIVED
    stored = {r[0] for r in conn.execute("SELECT DISTINCT kind FROM fundamental_items")}
    assert st.DERIVED not in stored, "derived figures are never stored as if reported"


def test_get_financials_uses_the_store_within_max_age(conn, make_fetcher):
    f = make_fetcher({"TCS.NS": FIX / "yahoo-fundamentals-TCS.NS.json"})
    fs.get_financials(conn, "TCS.NS", f)
    fs.get_financials(conn, "TCS.NS", f)
    assert len(f.transport.calls) == 1


def test_no_value_is_nan_or_infinite():
    for sym in ("TCS.NS", "HDFCBANK.NS", "BAJFINANCE.NS"):
        fin = load(sym)
        for p in fin.annual + fin.quarterly:
            assert all(math.isfinite(f.value) for f in p.figures.values())


def test_the_request_window_ends_about_a_year_ahead_not_far_in_the_future():
    # Regression: period2 in the year 2100 makes Yahoo return every series empty.
    import re
    url = fs.yahoo_url("TCS.NS")
    p2 = int(re.search(r"period2=(\d+)", url).group(1))
    now = dt.datetime.now(dt.timezone.utc).timestamp()
    assert now < p2 < now + 400 * 86400
