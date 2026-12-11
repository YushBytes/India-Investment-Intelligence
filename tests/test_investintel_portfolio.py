"""Phase 7: ledger, FIFO, cash settlement, import, analytics.

All holdings here are FICTIONAL test data. Prices are recorded Yahoo charts.
"""

import datetime as dt

import pandas as pd
import pytest

import _india
from conftest import FIX
from investintel import paths, prices
from investintel.portfolio import analytics as an, importer as im, ledger as lg

D = dt.date


def store(conn):
    routes = {f"chart/{s}.NS": str(FIX / f"yahoo-chart-{s}.NS-1d-2024-06-03-to-2026-12-10.json")
              for s in ("TCS", "HDFCBANK", "BAJFINANCE")}
    routes["chart/%5ENSEI"] = str(FIX / "yahoo-chart-NSEI-1d-2024-06-03-to-2026-12-10.json")
    svc = _india.service(moment=dt.datetime(2026, 12, 11, 8, 0, tzinfo=_india.IST), **routes)
    ps = prices.PriceStore(conn, service=svc, today=D(2026, 12, 10))
    for s in ("TCS.NS", "HDFCBANK.NS", "BAJFINANCE.NS", "^NSEI"):
        ps.refresh(s)
    return ps


def buy(conn, pid, day, sym, q, px, ch=0.0, **kw):
    return lg.add(conn, pid, lg.Txn(day, sym, "BUY", q, px, ch, **kw))


def sell(conn, pid, day, sym, q, px, ch=0.0):
    return lg.add(conn, pid, lg.Txn(day, sym, "SELL", q, px, ch))


# ------------------------------------------------------------------ ledger

def test_fifo_realised_gain_and_average_cost(conn):
    pid = lg.portfolio_id(conn)
    buy(conn, pid, D(2025, 1, 2), "TCS", 10, 100, 10)     # unit cost 101
    buy(conn, pid, D(2025, 2, 3), "TCS", 10, 200, 0)
    sell(conn, pid, D(2025, 3, 3), "TCS", 15, 300, 15)    # net 299 per share
    rp = lg.replay(conn, pid)
    h = rp.holdings["TCS.NS"]
    assert h.quantity == 5 and h.avg_cost == pytest.approx(200)
    assert h.realised == pytest.approx((299 - 101) * 10 + (299 - 200) * 5)
    assert [x["quantity"] for x in rp.realised_lots] == [10, 5]


def test_fractional_and_oversell_and_future_dates_are_refused(conn):
    pid = lg.portfolio_id(conn)
    with pytest.raises(lg.LedgerError, match="whole number"):
        buy(conn, pid, D(2025, 1, 2), "TCS", 1.5, 100)
    buy(conn, pid, D(2025, 1, 2), "TCS", 2, 100)
    with pytest.raises(lg.LedgerError, match="only 2 held"):
        sell(conn, pid, D(2025, 1, 3), "TCS", 3, 100)
    with pytest.raises(lg.LedgerError, match="only 0 held"):
        sell(conn, pid, D(2025, 1, 1), "TCS", 1, 100)     # before the buy
    with pytest.raises(lg.LedgerError, match="future"):
        buy(conn, pid, dt.date.today() + dt.timedelta(days=10), "TCS", 1, 100)


def test_duplicates_are_detected(conn):
    pid = lg.portfolio_id(conn)
    buy(conn, pid, D(2025, 1, 2), "TCS", 2, 100, 5)
    with pytest.raises(lg.DuplicateTransaction):
        buy(conn, pid, D(2025, 1, 2), "TCS.NS", 2, 100, 5)
    # a genuinely separate fill with its own broker id is not a duplicate
    buy(conn, pid, D(2025, 1, 2), "TCS", 2, 100, 5, external_id="ORDER-2")
    assert lg.replay(conn, pid).holdings["TCS.NS"].quantity == 4


def test_bonus_and_split_change_quantity_not_cost(conn):
    pid = lg.portfolio_id(conn)
    buy(conn, pid, D(2025, 1, 2), "TCS", 10, 100)
    lg.add(conn, pid, lg.Txn(D(2025, 2, 3), "TCS", "BONUS", 0, ratio=(1, 1)))   # 1 for 1
    lg.add(conn, pid, lg.Txn(D(2025, 3, 3), "TCS", "SPLIT", 0, ratio=(2, 1)))   # 1 into 2
    h = lg.replay(conn, pid).holdings["TCS.NS"]
    assert h.quantity == 40 and h.invested == pytest.approx(1000) and h.avg_cost == pytest.approx(25)
    assert lg.consistency(conn, pid) == []


def test_sale_proceeds_are_pending_until_t_plus_1(conn):
    pid = lg.portfolio_id(conn)
    lg.deposit(conn, pid, 10000, D(2026, 12, 1))
    buy(conn, pid, D(2026, 12, 2), "TCS", 2, 1000, 20)
    assert lg.cash(conn, pid, D(2026, 12, 2))["available"] == pytest.approx(10000 - 2020)
    sell(conn, pid, D(2026, 12, 4), "TCS", 2, 1100, 20)              # a Friday
    on_trade_day = lg.cash(conn, pid, D(2026, 12, 4))
    assert on_trade_day["available"] == pytest.approx(7980)
    assert on_trade_day["pending_settlement"] == pytest.approx(2180)
    assert lg.cash(conn, pid, D(2026, 12, 7))["available"] == pytest.approx(7980 + 2180)  # Monday


def test_set_cash_reconciles_and_withdrawals_cannot_overdraw(conn):
    pid = lg.portfolio_id(conn)
    assert lg.cash(conn, pid)["confirmed"] is False
    lg.set_cash(conn, pid, 5000)
    c = lg.cash(conn, pid)
    assert c["available"] == 5000 and c["confirmed"] is True
    with pytest.raises(lg.LedgerError):
        lg.withdraw(conn, pid, 6000)


def test_portfolio_data_lives_outside_the_repository(tmp_path):
    from investintel import db
    c = db.connect()
    path = c.execute("PRAGMA database_list").fetchone()[2]
    assert not paths.inside_repo(__import__("pathlib").Path(path))
    c.close()


# ------------------------------------------------------------------ import

def test_import_template_rows_with_mapping_dry_run_and_errors(conn):
    pid = lg.portfolio_id(conn)
    text = ("Trade Date,Scrip,Side,Qty,Rate,Brokerage\n"
            "06-01-2025,TCS,Buy,3,4000,15\n"
            "07/01/2025,HDFCBANK,B,2,1700,0\n"
            "2025-01-08,TCS,Sell,9,4100,0\n"
            "yesterday,TCS,Buy,1,1,0\n")
    mapping = "Trade Date=date,Scrip=symbol,Side=type,Qty=quantity,Rate=price,Brokerage=charges"
    dry = im.import_csv(conn, pid, text, mapping, dry_run=True)
    assert dry["accepted"] == 2 and len(dry["rejected"]) == 2
    assert lg.transactions(conn, pid) == [], "a dry run changes nothing"
    real = im.import_csv(conn, pid, text, mapping)
    assert real["accepted"] == 2
    again = im.import_csv(conn, pid, text, mapping)
    assert again["accepted"] == 0 and again["duplicates"] == 2
    errs = {e["row"]: e["error"] for e in real["rejected"]}
    assert "only 3 held" in errs[4] and "unrecognised date" in errs[5]


def test_the_fictional_sample_portfolio_imports_cleanly(conn):
    pid = lg.portfolio_id(conn, "demo")
    path = paths.REPO_ROOT / "investintel" / "data" / "sample_portfolio_FICTIONAL.csv"
    rep = im.import_csv(conn, pid, path)
    assert rep["accepted"] == 7 and not rep["rejected"]   # six trades and the 1:1 bonus


# --------------------------------------------------------------- analytics

def test_xirr_known_cases():
    assert an.xirr([(D(2025, 1, 1), -1000), (D(2026, 1, 1), 1100)]) == pytest.approx(0.10, abs=1e-6)
    assert an.xirr([(D(2025, 1, 1), -1000)]) is None
    assert an.xirr([(D(2025, 1, 1), -1000), (D(2025, 7, 2), -1000), (D(2026, 1, 1), 2000)]) == \
        pytest.approx(0.0, abs=1e-9)


def test_twr_ignores_the_size_of_contributions():
    idx = pd.date_range("2025-01-01", periods=3)
    # +10% on day 2, then a large contribution, then +10% again
    dv = pd.DataFrame({"value": [100.0, 110.0, 1221.0], "flow": [100.0, 0.0, 1000.0]}, index=idx)
    assert an.twr(dv) == pytest.approx(1.1 * ((1221 - 1000) / 110) - 1)


def test_valuation_and_performance_on_recorded_prices(conn):
    ps = store(conn)
    pid = lg.portfolio_id(conn)
    lg.deposit(conn, pid, 100000, D(2025, 1, 1))
    buy(conn, pid, D(2025, 1, 6), "TCS", 5, 4100, 20)
    buy(conn, pid, D(2025, 3, 10), "HDFCBANK", 10, 1700, 20)
    sell(conn, pid, D(2025, 9, 1), "TCS", 2, 3100, 15)
    v = an.valuation(conn, pid, ps)
    assert {h["symbol"] for h in v["holdings"]} == {"TCS.NS", "HDFCBANK.NS"}
    assert sum(h["weight_pct"] for h in v["holdings"]) == pytest.approx(100, abs=0.05)
    assert all(h["price_date"] == "2026-12-10" for h in v["holdings"])
    assert v["realised"] < 0       # sold TCS below cost
    perf = an.performance(conn, pid, ps, benchmark="^NSEI")
    assert perf["status"] == "ok" and perf["xirr_pct"] is not None and perf["benchmark_xirr_pct"] is not None
    assert perf["twr_pct"] is not None
    assert abs(sum(c["share_of_pnl_pct"] for c in perf["contribution"]) - 100) < 0.1


def test_an_unpriced_holding_is_reported_not_valued_at_cost(conn):
    ps = store(conn)
    pid = lg.portfolio_id(conn)
    buy(conn, pid, D(2025, 1, 6), "NOPRICE", 5, 100)
    v = an.valuation(conn, pid, ps)
    assert v["unpriced"] == ["NOPRICE.NS"] and v["holdings"][0]["market_value"] is None


def test_etf_overlap_by_membership():
    holdings = [{"symbol": "NIFTYBEES.NS"}, {"symbol": "TCS.NS"}, {"symbol": "ZOMATO.NS"}]
    out = an.etf_overlap(holdings, lambda s: ["TCS", "INFY"] if s == "NIFTYBEES.NS" else None)
    assert out == [{"etf": "NIFTYBEES.NS", "also_held_directly": ["TCS"],
                    "note": "membership overlap only; index weights are not published in the NSE files"}]


def test_an_unrecorded_bonus_is_detected_from_adjusted_prices(conn):
    # HDFC Bank's recorded history halves at its 1:1 bonus (Yahoo split event
    # 2025-08-26). A lot bought before it at the traded price is twice the
    # adjusted close, so the bonus must be recorded before the P&L is right.
    ps = store(conn)
    pid = lg.portfolio_id(conn)
    adj = ps.price_on("HDFCBANK.NS", D(2025, 3, 10))
    buy(conn, pid, D(2025, 3, 10), "HDFCBANK", 6, round(adj * 2, 2))
    found = an.unrecorded_corporate_actions(conn, pid, ps)
    assert found and found[0]["symbol"] == "HDFCBANK.NS" and found[0]["likely_ratio"].startswith("2 ")
    lg.add(conn, pid, lg.Txn(D(2025, 8, 26), "HDFCBANK", "BONUS", 0, ratio=(1, 1)))
    assert an.unrecorded_corporate_actions(conn, pid, ps) == []


def test_twr_is_not_distorted_by_a_recorded_bonus(conn):
    # Regression from the end-to-end run: quantities were multiplied on the bonus
    # date while stored prices are already bonus-adjusted, so the holding was
    # valued at half its worth before the bonus and TWR showed a phantom loss.
    ps = store(conn)
    pid = lg.portfolio_id(conn)
    buy_day = D(2025, 3, 10)
    adj = ps.price_on("HDFCBANK.NS", buy_day)
    buy(conn, pid, buy_day, "HDFCBANK", 6, round(adj * 2, 2))          # traded price, pre-bonus
    lg.add(conn, pid, lg.Txn(D(2025, 8, 26), "HDFCBANK", "BONUS", 0, ratio=(1, 1)))
    dv = an.daily_values(conn, pid, ps)
    f = ps.frame("HDFCBANK.NS")
    start = dv.index[dv["value"] > 0][0]
    expected = f["close"].iloc[-1] / f.loc[start, "close"] - 1
    assert an.twr(dv) == pytest.approx(expected, abs=0.005)
