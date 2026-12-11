"""Portfolio valuation and performance.

Returns are computed on the invested sleeve (the holdings), with each buy
as an inflow and each sale and dividend as an outflow. Two measures, because
they answer different questions:

    XIRR   money-weighted: what your actual rupees earned, timing included
    TWR    time-weighted: what the holdings earned, independent of when you
           added money. Chained daily from reconstructed positions and stored
           prices (adjusted closes, so dividends are approximately included)

The benchmark comparison replays the same rupee flows into the benchmark
(NIFTYBEES by default): every buy buys the benchmark with the same amount on
the same day, every sale sells the same amount. Its XIRR is what the same
decisions would have earned in the index.

Prices are the price store's latest closes, each with its date. A holding
without a stored price is reported as unpriced, not valued at cost.
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3

import numpy as np
import pandas as pd

from ..prices import PriceStore
from ..prices import key as symbol_key
from . import ledger as lg


def xirr(flows: list[tuple[dt.date, float]]) -> float | None:
    """Annualised internal rate of return. Flows: negative is money in."""
    flows = [(d, a) for d, a in flows if a]
    if len(flows) < 2 or not any(a > 0 for _, a in flows) or not any(a < 0 for _, a in flows):
        return None
    t0 = min(d for d, _ in flows)
    yrs = np.array([(d - t0).days / 365.0 for d, _ in flows])
    amt = np.array([a for _, a in flows])
    if yrs.max() < 1 / 365:
        return None

    def npv(r: float) -> float:
        return float(np.sum(amt / (1 + r) ** yrs))

    from scipy.optimize import brentq
    lo, hi = -0.9999, 10.0
    try:
        if npv(lo) * npv(hi) > 0:
            return None
        return float(brentq(npv, lo, hi, xtol=1e-10, maxiter=500))
    except (ValueError, OverflowError):
        return None


def _industry_map(conn: sqlite3.Connection) -> dict[str, str]:
    """Industry per symbol from the most recent scan records, if any."""
    out: dict[str, str] = {}
    for r in conn.execute("SELECT symbol, detail_json FROM scan_items ORDER BY run_id"):
        try:
            out[r["symbol"]] = json.loads(r["detail_json"]).get("industry") or "unknown"
        except ValueError:
            continue
    return out


COMMON_RATIOS = (1.5, 2, 3, 4, 5, 6, 10, 20)


def unrecorded_corporate_actions(conn: sqlite3.Connection, pid: int, store: PriceStore) -> list[dict]:
    """Lots whose recorded cost disagrees with the split-adjusted price on the day bought.

    The price store's closes are adjusted for every later split and bonus.
    If a lot was bought at Rs 1,700 and the adjusted close that day is
    Rs 850, a 1:1 bonus or a 2:1 split since then has not been recorded, and
    the holding's quantity and P&L are wrong until it is. The factor is an
    estimate rounded to a common ratio; the owner confirms it from the
    company's announcement before recording it.
    """
    out = []
    rp = lg.replay(conn, pid)
    for sym, h in rp.holdings.items():
        for lot in h.lots:
            adj = store.price_on(sym, lot.bought)
            if not adj or adj <= 0:
                continue
            ratio = lot.unit_cost / adj
            if ratio > 1.6:
                nearest = min(COMMON_RATIOS, key=lambda r: abs(r - ratio))
                out.append({"symbol": sym, "bought": lot.bought.isoformat(), "recorded_unit_cost": round(lot.unit_cost, 2),
                            "adjusted_close_that_day": round(adj, 2), "implied_factor": round(ratio, 2),
                            "likely_ratio": f"{nearest:g} new shares per old share",
                            "action": f"record the split or bonus with 'iii portfolio add {sym} SPLIT --ratio "
                                      f"{nearest:g}:1 --date <ex-date>' after checking the company announcement"})
                break
    return out


def valuation(conn: sqlite3.Connection, pid: int, store: PriceStore | None = None,
              industries: dict[str, str] | None = None, as_of: dt.date | None = None) -> dict:
    store = store or PriceStore(conn)
    rp = lg.replay(conn, pid, until=as_of)
    cash = lg.cash(conn, pid, as_of)
    ind = {**_industry_map(conn), **(industries or {})}
    rows, unpriced = [], []
    mv_total = invested_total = 0.0
    for sym, h in sorted(rp.holdings.items()):
        last = store.latest(sym) if as_of is None else (
            (as_of, store.price_on(sym, as_of)) if store.price_on(sym, as_of) else None)
        row = {"symbol": sym, "quantity": round(h.quantity, 4), "avg_cost": round(h.avg_cost or 0, 2),
               "invested": round(h.invested, 2), "realised": round(h.realised, 2),
               "dividends": round(h.dividends, 2), "industry": ind.get(sym, "unknown"),
               "first_buy": h.first_buy.isoformat() if h.first_buy else None}
        if last is None or last[1] is None:
            row.update(price=None, price_date=None, market_value=None, unrealised=None, unrealised_pct=None)
            unpriced.append(sym)
        else:
            mv = h.quantity * last[1]
            row.update(price=last[1], price_date=last[0].isoformat(), market_value=round(mv, 2),
                       unrealised=round(mv - h.invested, 2),
                       unrealised_pct=round((mv / h.invested - 1) * 100, 2) if h.invested else None)
            mv_total += mv
        invested_total += h.invested
        rows.append(row)
    for row in rows:
        row["weight_pct"] = round(row["market_value"] / mv_total * 100, 2) if row["market_value"] and mv_total else None
    total_value = mv_total + cash["available"] + cash["pending_settlement"]
    sectors: dict[str, float] = {}
    for row in rows:
        if row["market_value"]:
            sectors[row["industry"]] = sectors.get(row["industry"], 0) + row["market_value"]
    realised = sum(h.realised for h in list(rp.holdings.values()) + list(rp.closed.values()))
    dividends = sum(h.dividends for h in list(rp.holdings.values()) + list(rp.closed.values()))
    weights = [r["weight_pct"] / 100 for r in rows if r["weight_pct"]]
    return {
        "as_of": (as_of or dt.date.today()).isoformat(),
        "holdings": rows, "unpriced": unpriced,
        "market_value": round(mv_total, 2), "invested": round(invested_total, 2),
        "unrealised": round(mv_total - sum(r["invested"] for r in rows if r["market_value"] is not None), 2),
        "realised": round(realised, 2), "dividends": round(dividends, 2),
        "cash": cash, "total_value": round(total_value, 2),
        "allocation": {"equity_pct": round(mv_total / total_value * 100, 2) if total_value else None,
                       "cash_pct": round((cash["available"] + cash["pending_settlement"]) / total_value * 100, 2)
                       if total_value else None},
        "sector_allocation_pct": {k: round(v / mv_total * 100, 2) for k, v in
                                  sorted(sectors.items(), key=lambda kv: -kv[1])} if mv_total else {},
        "concentration": {"largest_position_pct": round(max(weights) * 100, 2) if weights else None,
                          "hhi": round(float(sum(w * w for w in weights)), 4) if weights else None,
                          "effective_positions": round(1 / sum(w * w for w in weights), 2) if weights else None},
        "realised_lots": rp.realised_lots,
        "unrecorded_corporate_actions": unrecorded_corporate_actions(conn, pid, store),
    }


def _flows(conn: sqlite3.Connection, pid: int) -> list[tuple[dt.date, float, str]]:
    out = []
    for t in lg.transactions(conn, pid):
        d = dt.date.fromisoformat(t["trade_date"])
        if t["kind"] == "BUY":
            out.append((d, -(t["price"] * t["quantity"] + t["charges"]), t["symbol"]))
        elif t["kind"] == "SELL":
            out.append((d, t["price"] * t["quantity"] - t["charges"], t["symbol"]))
        elif t["kind"] == "DIVIDEND":
            out.append((d, t["amount"], t["symbol"]))
    return out


def daily_values(conn: sqlite3.Connection, pid: int, store: PriceStore) -> pd.DataFrame:
    """Reconstructed daily market value of the holdings and net flows into them."""
    txns = lg.transactions(conn, pid)
    if not txns:
        return pd.DataFrame()
    start = dt.date.fromisoformat(txns[0]["trade_date"])
    syms = sorted({t["symbol"] for t in txns})
    closes = store.closes(syms, start=start, adjusted=False).ffill()
    if closes.empty:
        return pd.DataFrame()
    qty = pd.DataFrame(0.0, index=closes.index, columns=closes.columns)
    flow = pd.Series(0.0, index=closes.index)
    # Stored closes are adjusted for every split and bonus across the whole
    # history, so quantities are expressed in today's share terms: a lot bought
    # before a recorded 1:1 bonus counts as twice its shares from the start, and
    # the bonus itself changes nothing in this series.
    actions: dict[str, list[tuple[str, float]]] = {}
    for t in txns:
        if t["kind"] in ("SPLIT", "BONUS"):
            m = (t["ratio_num"] / t["ratio_den"] if t["kind"] == "SPLIT"
                 else (t["ratio_num"] + t["ratio_den"]) / t["ratio_den"])
            actions.setdefault(t["symbol"], []).append((t["trade_date"], m))

    def later_factor(sym: str, day: str) -> float:
        f = 1.0
        for d, m in actions.get(sym, []):
            if d > day:
                f *= m
        return f

    for t in txns:
        d = pd.Timestamp(t["trade_date"])
        pos = closes.index.searchsorted(d)
        if pos >= len(closes.index):
            continue
        day = closes.index[pos]
        s = t["symbol"]
        if s not in qty.columns:
            continue
        if t["kind"] == "BUY":
            qty.loc[day:, s] += t["quantity"] * later_factor(s, t["trade_date"])
            flow[day] += t["price"] * t["quantity"] + t["charges"]
        elif t["kind"] == "SELL":
            qty.loc[day:, s] -= t["quantity"] * later_factor(s, t["trade_date"])
            flow[day] -= t["price"] * t["quantity"] - t["charges"]
        elif t["kind"] == "DIVIDEND":
            flow[day] -= t["amount"]
    value = (qty * closes.fillna(0)).sum(axis=1)
    return pd.DataFrame({"value": value, "flow": flow})


def twr(dv: pd.DataFrame) -> float | None:
    """Chain daily returns, treating each day's net flow as arriving at the close."""
    if dv.empty or len(dv) < 2:
        return None
    v, f = dv["value"].to_numpy(), dv["flow"].to_numpy()
    growth = 1.0
    for i in range(1, len(v)):
        if v[i - 1] <= 0:
            continue
        growth *= (v[i] - f[i]) / v[i - 1]
    return growth - 1.0


def performance(conn: sqlite3.Connection, pid: int, store: PriceStore | None = None,
                benchmark: str = "NIFTYBEES.NS") -> dict:
    store = store or PriceStore(conn)
    val = valuation(conn, pid, store)
    flows = _flows(conn, pid)
    if not flows:
        return {"status": "empty", "reason": "no transactions recorded"}
    today = dt.date.today()
    terminal = [(today, val["market_value"])] if val["market_value"] else []
    if val["unpriced"]:
        note = f"unpriced holdings excluded from value: {', '.join(val['unpriced'])}"
    else:
        note = ""
    port_xirr = xirr([(d, a) for d, a, _ in flows] + terminal)
    dv = daily_values(conn, pid, store)
    t = twr(dv)
    years = (today - flows[0][0]).days / 365.0
    # benchmark replay of the same rupee flows
    bench = store.frame(benchmark, start=flows[0][0] - dt.timedelta(days=10))
    bx = None
    bench_note = ""
    if bench.empty:
        bench_note = f"no stored prices for {benchmark}; refresh it to compare"
    else:
        px = bench["aclose"]
        units = 0.0
        bflows = []
        for d, a, _ in flows:
            pos = px.index.searchsorted(pd.Timestamp(d))
            if pos >= len(px):
                continue
            p = float(px.iloc[pos])
            if a < 0:
                units += -a / p
            else:
                units -= min(a / p, units)
            bflows.append((d, a))
        bflows.append((today, units * float(px.iloc[-1])))
        bx = xirr(bflows)
    contrib = []
    total_pl = 0.0
    for h in val["holdings"]:
        pl = (h["unrealised"] or 0) + h["realised"] + h["dividends"]
        contrib.append({"symbol": h["symbol"], "pnl": round(pl, 2)})
        total_pl += pl
    for sym, hh in lg.replay(conn, pid).closed.items():
        pl = hh.realised + hh.dividends
        contrib.append({"symbol": sym, "pnl": round(pl, 2), "closed": True})
        total_pl += pl
    for c in contrib:
        c["share_of_pnl_pct"] = round(c["pnl"] / total_pl * 100, 2) if total_pl else None
    per_holding = {}
    for h in val["holdings"]:
        hf = [(d, a) for d, a, s in flows if s == h["symbol"]]
        if h["market_value"]:
            hf.append((today, h["market_value"]))
        per_holding[h["symbol"]] = xirr(hf)
    return {
        "status": "ok", "since": flows[0][0].isoformat(), "years": round(years, 2),
        "absolute_return_pct": round(total_pl / -sum(a for _, a, _ in flows if a < 0) * 100, 2)
        if any(a < 0 for _, a, _ in flows) else None,
        "total_pnl": round(total_pl, 2),
        "xirr_pct": round(port_xirr * 100, 2) if port_xirr is not None else None,
        "twr_pct": round(t * 100, 2) if t is not None else None,
        "twr_annualised_pct": round(((1 + t) ** (1 / years) - 1) * 100, 2) if t is not None and years >= 1 else None,
        "benchmark": benchmark,
        "benchmark_xirr_pct": round(bx * 100, 2) if bx is not None else None,
        "excess_xirr_pp": round((port_xirr - bx) * 100, 2) if port_xirr is not None and bx is not None else None,
        "per_holding_xirr_pct": {k: (round(v * 100, 2) if v is not None else None) for k, v in per_holding.items()},
        "contribution": sorted(contrib, key=lambda c: -c["pnl"]),
        "notes": [n for n in (note, bench_note,
                              "XIRR is money-weighted; TWR removes the effect of when money was added",
                              "returns are before tax") if n],
    }


def etf_overlap(holdings: list[dict], lookthrough) -> list[dict]:
    """Direct stock holdings that are also members of a held ETF's index.

    lookthrough(etf_symbol) -> list of member tickers or None. Membership
    only: the NSE files carry no weights.
    """
    stocks = {h["symbol"].removesuffix(".NS"): h for h in holdings}
    out = []
    for h in holdings:
        members = None
        try:
            members = lookthrough(h["symbol"])
        except Exception:  # noqa: BLE001  look-through is optional information
            members = None
        if not members:
            continue
        both = sorted(set(members) & (set(stocks) - {h["symbol"].removesuffix(".NS")}))
        if both:
            out.append({"etf": h["symbol"], "also_held_directly": both,
                        "note": "membership overlap only; index weights are not published in the NSE files"})
    return out


def save_snapshot(conn: sqlite3.Connection, pid: int, val: dict) -> None:
    conn.execute("INSERT OR REPLACE INTO snapshots(portfolio_id, snap_date, market_value_paise, cash_paise, "
                 "invested_paise, detail_json) VALUES (?,?,?,?,?,?)",
                 (pid, val["as_of"], lg.paise(val["market_value"]), val["cash"]["available_paise"],
                  lg.paise(val["invested"]),
                  json.dumps({"holdings": [{k: h[k] for k in ("symbol", "quantity", "market_value", "weight_pct")}
                                           for h in val["holdings"]]})))


def symbol(s: str) -> str:
    return symbol_key(s)
