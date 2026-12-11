"""Phase 6: universes from NSE files and the ten-stage screening pipeline.

Everything here runs on recorded responses: NSE constituent files, Yahoo
charts and Yahoo fundamentals captured on 11 December 2026.
"""

import datetime as dt

import pytest

import _india
from conftest import FIX
from indiacore.providers import transport as tr
from investintel import prices
from investintel.profile import InvestmentProfile
from investintel.screener import pipeline, strategies
from investintel.sources import universe as un

MOMENT = dt.datetime(2026, 12, 11, 8, 0, tzinfo=_india.IST)
LAST = dt.date(2026, 12, 10)
SYMS = ["TCS", "HDFCBANK", "BAJFINANCE"]


def chart(sym):
    return str(FIX / f"yahoo-chart-{sym}-1d-2024-06-03-to-2026-12-10.json")


def make(conn, make_fetcher, profile=None):
    routes = {f"chart/{s}.NS": chart(s + ".NS") for s in SYMS}
    routes["chart/%5ENSEI"] = chart("NSEI")
    routes["chart/ZZNODATA.NS"] = tr.HttpError(404, "Not Found")
    svc = _india.service(moment=MOMENT, **routes)
    store = prices.PriceStore(conn, service=svc, today=LAST)
    f = make_fetcher({**{f"timeseries/{s}.NS": FIX / f"yahoo-fundamentals-{s}.NS.json" for s in SYMS},
                      "timeseries/ZZNODATA.NS": tr.HttpError(404, "Not Found")})
    return pipeline.Screener(conn, store, f, profile or InvestmentProfile(), last_session=LAST)


def universe():
    insts = [un.Instrument("TCS", "Tata Consultancy Services Ltd.", "INE467B01029", "EQ", "equity",
                           "Information Technology"),
             un.Instrument("HDFCBANK", "HDFC Bank Ltd.", "INE040A01034", "EQ", "equity", "Financial Services"),
             un.Instrument("BAJFINANCE", "Bajaj Finance Ltd.", "INE296A01032", "EQ", "equity",
                           "Financial Services"),
             un.Instrument("ZZNODATA", "No Data Ltd.", "", "EQ", "equity", "Capital Goods")]
    return un.Universe("test universe", insts, ["test"], dt.datetime(2026, 12, 11, tzinfo=dt.timezone.utc))


# ------------------------------------------------------------------ universe

def test_index_file_parses_with_industry(make_fetcher):
    f = make_fetcher({"ind_nifty50list": FIX / "nse-ind_nifty50list.csv"})
    u = un.load_index("nifty50", f)
    assert len(u) == 50 and u.name == "NIFTY 50"
    tcs = u.by_symbol()["TCS"]
    assert tcs.industry == "Information Technology" and tcs.yahoo == "TCS.NS" and tcs.isin
    assert any("no weights" in n for n in u.notes)


def test_etf_master_parses(make_fetcher):
    f = make_fetcher({"eq_etfseclist": FIX / "nse-eq_etfseclist-excerpt.csv"})
    nb = un.load_etfs(f).by_symbol()["NIFTYBEES"]
    assert nb.kind == "etf" and nb.underlying == "Nifty 50"


def test_universe_failure_raises_never_empty(make_fetcher):
    f = make_fetcher({"ind_nifty50list": tr.HttpError(503, "Unavailable")})
    with pytest.raises(un.UniverseError):
        un.load_index("nifty50", f)
    with pytest.raises(un.UniverseError):
        un.load("not_an_index", f)


def test_etf_lookthrough_by_membership(make_fetcher):
    f = make_fetcher({"ind_niftybanklist": FIX / "nse-ind_niftybanklist.csv"})
    members = un.etf_lookthrough("BANKBEES.NS", f)
    assert "HDFCBANK" in members and "ICICIBANK" in members
    assert un.etf_lookthrough("UNKNOWNETF", f) is None


# ---------------------------------------------------------------- strategies

def test_every_strategy_is_well_formed_and_says_its_weights_are_not_fitted():
    for name, s in strategies.STRATEGIES.items():
        d = s.to_dict()
        assert abs(sum(d["weights"].values()) - 1) < 1e-9, name
        assert set(d["weights"]) <= set(strategies.FACTORS), name
        assert "not fitted" in d["weights_basis"]


def test_custom_weights_are_validated():
    with pytest.raises(KeyError):
        strategies.get("qarp", {"astrology": 1.0})
    assert strategies.get("qarp", {"momentum": 0.5}).name == "qarp*"


# ------------------------------------------------------------------ pipeline

def test_pipeline_reports_coverage_and_separates_failure_from_exclusion(conn, make_fetcher):
    d = make(conn, make_fetcher).run(universe(), "qarp").to_dict()
    cov = d["coverage"]
    assert cov["analysed"] == 3 and d["universe_size"] == 4
    assert cov["failed"] == 1 and cov["complete"] is False
    assert "analysed 3 of 4" in cov["statement"]
    failed = {x["symbol"]: x for x in d["failed"]}
    assert "ZZNODATA" in failed and "unavailable" in failed["ZZNODATA"]["reason"]
    assert "ZZNODATA" not in {x["symbol"] for x in d["excluded"]}, \
        "a data failure must never be reported as a filter result"


def test_ranked_names_carry_reasons_scores_and_dates(conn, make_fetcher):
    d = make(conn, make_fetcher).run(universe(), "quality").to_dict()
    assert d["top"], "at least one name ranks on real data"
    for row in d["top"]:
        assert row["composite"] is not None and row["reasons"]
        # the recorded BAJFINANCE series genuinely ends on 9 December
        assert "2026-12-08" <= row["price_day"] <= "2026-12-10"
    composites = [r["composite"] for r in d["top"]]
    assert composites == sorted(composites, reverse=True)
    fam = {r["symbol"]: r["family"] for r in d["top"]}
    assert fam.get("BAJFINANCE", "nbfc") == "nbfc"


def test_profile_filters_exclude_with_stated_reasons(conn, make_fetcher):
    d = make(conn, make_fetcher, InvestmentProfile(min_price_inr=100000)).run(universe(), "qarp").to_dict()
    assert d["coverage"]["ranked"] == 0
    reasons = [r for x in d["excluded"] for r in x["reasons"]]
    assert reasons and all(r.startswith("penny stock") for r in reasons)
    assert d["exclusions_by_stage"]["liquidity"]["penny stock"] == 3


def test_scan_is_recorded_and_reloadable(conn, make_fetcher):
    res = make(conn, make_fetcher).run(universe(), "qarp")
    back = pipeline.load_run(conn)
    assert back["run_id"] == res.run_id and back["status"] == "partial"
    assert len(back["top"]) == res.counts()["ranked"]


def test_second_run_only_retries_what_failed(conn, make_fetcher):
    sc = make(conn, make_fetcher)
    sc.run(universe(), "qarp")
    yahoo = sc.store.service.registry.get("yahoo").transport
    calls_f, calls_p = len(sc.fetcher.transport.calls), len(yahoo.calls)
    sc.run(universe(), "qarp")
    assert all("ZZNODATA" in u for u in sc.fetcher.transport.calls[calls_f:])
    # prices are re-requested only for what failed and for the one series that
    # is behind the last session (BAJFINANCE ends 9 December): bhavcopy first
    again = yahoo.calls[calls_p:]
    assert all(any(k in u for k in ("ZZNODATA", "BAJFINANCE", "BhavCopy")) for u in again)
    assert not any("TCS.NS" in u or "HDFCBANK" in u for u in again)


def test_holdings_and_sector_limits_mark_suitability(conn, make_fetcher):
    res = make(conn, make_fetcher).run(universe(), "qarp", holdings={"TCS.NS": 12.0},
                                       sector_weights={"Financial Services": 35.0})
    rows = {r["symbol"]: r for r in res.to_dict()["top"]}
    if "TCS" in rows:
        assert any("position limit" in c for c in rows["TCS"]["concerns"])
    for sym in ("HDFCBANK", "BAJFINANCE"):
        if sym in rows:
            assert any("sector limit" in c for c in rows[sym]["concerns"])


def test_percentile_ranking_handles_ties_and_direction():
    r = pipeline._pct_rank({"a": 1.0, "b": 2.0, "c": 2.0, "d": 3.0})
    assert r["a"] == 0 and r["d"] == 100 and r["b"] == r["c"] == 50
    assert pipeline._pct_rank({"a": 1.0, "b": 2.0}, higher_is_better=False)["a"] == 100


def test_profile_refuses_prohibited_activities():
    for flag in ("auto_execute", "allow_intraday", "allow_fno", "allow_margin", "allow_mtf",
                 "allow_leverage"):
        with pytest.raises(ValueError, match="prohibited"):
            InvestmentProfile(**{flag: True})
    with pytest.raises(ValueError):
        InvestmentProfile(max_position_pct=40, max_sector_pct=30)
