"""The research run: agents in order, symbol work in parallel, every step recorded.

    1  market intelligence, portfolio and risk agents (in parallel)
    2  market scanner (reuses today's scan of the same universe and strategy)
    3  shortlist: current holdings, the top-ranked new names, and NIFTYBEES
    4  per instrument, in parallel: fundamental, technical, valuation, news
       and quantitative agents, each with a timeout and failure isolation
    5  strategy agent proposes an action per instrument
    6  allocation sizes whole-share purchases from confirmed, settled cash
    7  critical reviewer challenges each proposal; unapproved buys are
       downgraded with its reasons
    8  sales are priced with charges and an estimated tax on FIFO lots
    9  everything is written to research_runs, agent_runs and
       recommendations, which is the audit trail the dashboard shows

Nothing in this module can place an order. The output is research for the
owner to act on manually in their broker app, after which they record the
transaction.
"""

from __future__ import annotations

import datetime as dt
import json
import time
from concurrent.futures import ThreadPoolExecutor

from .. import db
from ..portfolio import ledger as lg
from ..risk import allocation as al, costs as cs
from . import review as rv
from .base import EXECUTED, Finding
from .context import ResearchContext
from .specialists import (MarketIntelligenceAgent, MarketScannerAgent, PortfolioAgent, QuantAgent,
                          RiskManagementAgent, TechnicalAnalysisAgent, PER_SYMBOL)

BENCHMARK_ETF = "NIFTYBEES.NS"


class InvestmentStrategyAgent:
    """Agent 11: combines findings into decisions, sizes them, resolves disagreement."""
    name = "investment_strategy"
    responsibility = "final decisions, allocation, prioritised plan"


def _is_etf(ctx: ResearchContext, sym: str) -> bool:
    return ctx.instrument(sym).get("kind") == "etf"


def run(ctx: ResearchContext, symbols: list[str] | None = None, shortlist: int = 6, scan: bool = True,
        workers: int = 4, record: bool = True) -> dict:
    t0 = time.time()
    today = ctx.last_session()
    started = db.now_iso()
    run_id = None
    if record:
        run_id = ctx.conn.execute("INSERT INTO research_runs(started_at, kind, subject, status) VALUES (?,?,?,?)",
                                  (started, "daily" if not symbols else "symbols",
                                   ",".join(symbols or []) or ctx.universe, "running")).lastrowid
    executed: list[Finding] = []

    # 1. market, portfolio, risk
    with ThreadPoolExecutor(max_workers=3) as pool:
        futs = {a.name: pool.submit(a().run, ctx, "market" if a is MarketIntelligenceAgent else "portfolio")
                for a in (MarketIntelligenceAgent, PortfolioAgent, RiskManagementAgent)}
        market, port, risk = (futs[n].result() for n in ("market_intelligence", "portfolio_management",
                                                         "risk_management"))
    executed += [market, port, risk]

    # 2. scanner
    scan_f = None
    if scan and not symbols:
        scan_f = MarketScannerAgent().run(ctx, ctx.universe)
        executed.append(scan_f)
    scan_rows = {}
    if scan_f and scan_f.status == EXECUTED:
        for row in scan_f.detail["scan"]["top"]:
            scan_rows[row["yahoo"]] = row

    # 3. shortlist
    valuation = port.detail.get("valuation") or ctx.portfolio()
    holdings = {h["symbol"]: h for h in valuation["holdings"]}
    cands: list[str] = []
    for s in list(holdings) + [s if "." in s or s.startswith("^") else s + ".NS" for s in (symbols or [])]:
        if s not in cands:
            cands.append(s)
    if not symbols:
        for y in list(scan_rows)[:shortlist]:
            if y not in cands:
                cands.append(y)
        if BENCHMARK_ETF not in cands:
            cands.append(BENCHMARK_ETF)

    # 4. per-instrument agents, in parallel across instruments
    def research(sym: str) -> tuple[str, dict[str, Finding]]:
        etf = _is_etf(ctx, sym)
        agents = [TechnicalAnalysisAgent, QuantAgent] if etf else PER_SYMBOL
        return sym, {a.name: a().run(ctx, sym) for a in agents}

    per: dict[str, dict[str, Finding]] = {}
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for sym, fs_ in pool.map(research, cands):
            per[sym] = fs_
            executed += list(fs_.values())

    # 5. proposals
    for s in holdings:
        # single-stock limits do not apply to a diversified index ETF
        holdings[s] = {**holdings[s], "n_holdings": len(holdings), "is_index_etf": _is_etf(ctx, s)}
    flagged = {ca["symbol"] for ca in valuation.get("unrecorded_corporate_actions", [])}
    for s in flagged:
        holdings[s] = {**holdings[s], "unrecorded_action": True}
    proposals = {s: rv.propose(s, per[s], market, holdings.get(s), ctx.profile, scan_rows.get(s), _is_etf(ctx, s),
                               n_holdings=len(holdings)) for s in cands}

    # 6. allocation for proposed buys
    cash = valuation["cash"]
    sched = ctx.cost_schedule()
    buys = [s for s, p in proposals.items() if p["action"] in ("BUY", "ACCUMULATE")]
    stock_buys = [s for s in buys if not proposals[s]["is_etf"]]
    # NIFTYBEES is the fallback, not a co-equal pick: drop it when stocks qualify
    if stock_buys and BENCHMARK_ETF in buys and BENCHMARK_ETF not in holdings:
        proposals[BENCHMARK_ETF] = {**proposals[BENCHMARK_ETF], "action": "WAIT",
                                    "reasons": ["individual stocks passed every gate; the index is the fallback"]}
        buys.remove(BENCHMARK_ETF)
    plan = _allocate(ctx, buys, proposals, per, holdings, cash, sched)
    ordered = {o["symbol"] for o in plan["orders"]}

    # 7. independent review, then final decisions
    decisions = []
    for s in cands:
        rev = rv.CriticalReviewer().review(proposals[s], per[s], market,
                                           (s in ordered) if s in buys else None)
        executed.append(rev)
        proposals[s]["gates"]["feasible_allocation"] = {
            "passed": (s in ordered) if s in buys else None,
            "reason": "whole-share order fits cash and limits" if s in ordered else
            ("no feasible order" if s in buys else "not a purchase")}
        decisions.append(rv.finalise(proposals[s], rev, per[s], today) | {"review": rev.conclusion})
    approved = {d["symbol"] for d in decisions if d["action"] in ("BUY", "ACCUMULATE")}
    plan["orders"] = [o for o in plan["orders"] if o["symbol"] in approved]
    plan = _recompute(plan, cash)

    # 8. sales
    sales = _sales(ctx, decisions, holdings, sched)

    strategy = Finding(InvestmentStrategyAgent.name, "portfolio")
    strategy.conclusion = (f"{sum(d['action'] in ('BUY', 'ACCUMULATE') for d in decisions)} purchase(s), "
                           f"{len(sales)} sale(s) proposed across {len(decisions)} instruments")
    strategy.tools_used = ["agent findings", "allocation engine", "cost schedule"]
    executed.append(strategy)

    report = _report(ctx, market, port, risk, scan_f, per, decisions, plan, sales, executed, today)
    from . import llm
    report["narrative"] = llm.narrate(report, ctx.profile)
    report["limitations"]["llm_used"] = report["narrative"]["status"] == "ok"
    report["run_id"] = run_id
    report["elapsed_seconds"] = round(time.time() - t0, 1)
    if record:
        _persist(ctx, run_id, executed, decisions, report, per)
    return report


# ----------------------------------------------------------------- helpers

def _price_of(per: dict, sym: str) -> tuple[float | None, str | None, dict]:
    te = per[sym].get("technical_analysis")
    rep = (te.detail.get("report") if te and te.status == EXECUTED else None) or {}
    return (rep.get("trend") or {}).get("close"), (rep.get("data") or {}).get("last_day"), rep.get("levels") or {}


def _allocate(ctx, buys, proposals, per, holdings, cash, sched) -> dict:
    if not buys:
        return al.Plan(cash["available"], 0.0, 0.0, pending_settlement=cash["pending_settlement"],
                       notes=["no instrument passed the purchase gates"]).to_dict()
    pf = ctx.profile
    n = len([h for h in holdings]) + len([b for b in buys if b not in holdings])
    target = min(pf.max_position_pct / 100, (1 - pf.cash_reserve_pct / 100) / max(n, 1))
    prices, maxp, zones, sectors = {}, {}, {}, {}
    for s in buys:
        px, _day, lv = _price_of(per, s)
        if px:
            prices[s] = px
        if lv.get("max_entry_price"):
            maxp[s] = lv["max_entry_price"]
            zones[s] = lv["entry_zone"]
        sectors[s] = ctx.instrument(s).get("industry", "unknown")
    for s, h in holdings.items():
        sectors[s] = h.get("industry", "unknown")
    hv = {s: h["market_value"] for s, h in holdings.items() if h.get("market_value")}
    plan = al.plan_purchases(cash["available"], {s: target for s in buys}, prices, hv, sectors, pf, sched,
                             pending_settlement=cash["pending_settlement"], max_prices=maxp, entry_zones=zones,
                             reasons={s: "; ".join(proposals[s]["reasons"][:2]) for s in buys})
    d = plan.to_dict()
    d["target_weight_each"] = round(target * 100, 2)
    d["target_method"] = ("equal weight across holdings and new purchases, capped at the position limit, after "
                          "the cash reserve")
    if not cash["confirmed"]:
        d["notes"].append("cash has not been confirmed; record your broker balance with 'iii cash set'")
    return d


def _recompute(plan: dict, cash: dict) -> dict:
    inv = sum(o["value"] for o in plan["orders"])
    ch = sum(o["charges"] for o in plan["orders"])
    plan.update(proposed_investment=round(inv, 2), estimated_charges=round(ch, 2), total_outlay=round(inv + ch, 2),
                remaining_cash=round(cash["available"] - inv - ch, 2))
    return plan


def _sales(ctx, decisions, holdings, sched) -> list[dict]:
    out = []
    pid = lg.portfolio_id(ctx.conn, ctx.portfolio_name)
    rp = lg.replay(ctx.conn, pid)
    from .specialists import effective_position_limit
    limit = effective_position_limit(ctx.profile, len(holdings))
    trims = {t["symbol"]: t for t in al.rebalance_trims(list(holdings.values()),
                                                        ctx.profile.model_copy(update={"max_position_pct": limit}),
                                                        sched)}
    for d in decisions:
        s = d["symbol"]
        if d["action"] not in ("SELL", "REDUCE") or s not in holdings:
            continue
        h = holdings[s]
        qty = int(h["quantity"]) if d["action"] == "SELL" else int(trims.get(s, {}).get("quantity") or
                                                                      max(1, int(h["quantity"]) // 3))
        if not h.get("price") or qty <= 0:
            continue
        value = qty * h["price"]
        ch = cs.charges(sched, "SELL", value)
        lots, left = [], qty
        today = dt.date.today()
        for lot in rp.holdings[s].lots if s in rp.holdings else []:
            take = min(lot.quantity, left)
            if take <= 0:
                break
            lots.append({"gain": (h["price"] - lot.unit_cost) * take - ch["total"] * take / qty,
                         "holding_days": (today - lot.bought).days})
            left -= take
        tax = cs.capital_gains_tax(sched, lots)
        out.append({"symbol": s, "action": d["action"], "quantity": qty, "price": h["price"],
                    "price_date": h.get("price_date"), "estimated_value": round(value, 2), "charges": ch["total"],
                    "estimated_proceeds": round(value - ch["total"], 2), "estimated_tax": tax,
                    "settlement": "T+1; proceeds are not available for purchases until settled",
                    "reason": "; ".join(d["reasons"][:3])})
    return out


def _summary_of(f: Finding | None) -> dict | None:
    if f is None:
        return None
    return {"agent": f.agent, "status": f.status, "stance": f.stance, "score": f.score, "conclusion": f.conclusion,
            "concerns": f.concerns[:6], "tools_used": f.tools_used, "duration_ms": f.duration_ms}


def _report(ctx, market, port, risk, scan_f, per, decisions, plan, sales, executed, today) -> dict:
    val = port.detail.get("valuation") or {}
    dec = {d["symbol"]: d for d in decisions}
    md = market.detail if market.status == EXECUTED else {}
    holdings_rows = []
    for h in val.get("holdings", []):
        d = dec.get(h["symbol"], {})
        holdings_rows.append({"symbol": h["symbol"], "quantity": h["quantity"], "avg_cost": h["avg_cost"],
                              "price": h["price"], "price_date": h["price_date"], "pnl": h["unrealised"],
                              "pnl_pct": h["unrealised_pct"], "weight_pct": h["weight_pct"],
                              "recommendation": d.get("action"), "reason": "; ".join(d.get("reasons", [])[:2])})
    opps = []
    scan_top = (scan_f.detail["scan"]["top"] if scan_f and scan_f.status == EXECUTED else [])
    for row in scan_top[:15]:
        d = dec.get(row["yahoo"])
        opps.append({"rank": row["rank"], "symbol": row["yahoo"], "name": row["name"], "industry": row["industry"],
                     "price": row["price"], "composite": row["composite"], "pe": (row.get("multiples") or {}).get("pe"),
                     "quality": row.get("quality_score"), "stance": row.get("stance"),
                     "recommendation": d["action"] if d else "not researched today",
                     "concerns": row.get("concerns", [])[:2]})
    purchases = []
    for o in plan["orders"]:
        d = dec[o["symbol"]]
        _px, day, lv = _price_of(per, o["symbol"])
        zone = o.get("entry_zone") or lv.get("entry_zone")
        status, limit = "no entry zone", None
        if zone:
            limit = round(zone[1], 2)
            status = ("inside the entry zone" if zone[0] <= o["price"] <= zone[1] else
                      "above the entry zone: wait for a pullback" if o["price"] > zone[1] else
                      "below the entry zone: check the trend before buying")
        purchases.append({**o, "action": d["action"], "price_date": day, "invalidation": lv.get("invalidation_price"),
                          "review_date": d["review_date"], "limit_price": limit, "price_status": status,
                          "sizing_note": "amount estimated at the last close, which is at or above the limit, so the "
                                         "cash needed is not under-stated"})
    # one prioritised plan
    steps = []
    cash = val.get("cash", {})
    if not cash.get("confirmed"):
        steps.append("Confirm your available cash ('iii cash set <amount>'); until then every plan assumes Rs 0.")
    for s in sorted(sales, key=lambda x: 0 if x["action"] == "SELL" else 1):
        steps.append(f"{s['action']} {s['quantity']} {s['symbol']} (about Rs {s['estimated_proceeds']:,.0f} after "
                     f"charges, settles T+1): {s['reason']}")
    for p in purchases:
        zone = p.get("entry_zone")
        steps.append(f"{p['action']} {p['quantity']} {p['symbol']} (up to about Rs {p['value']:,.0f}) with a limit order at "
                     f"{p['limit_price']:.2f}, only within {zone[0]:.2f} to {zone[1]:.2f}. Last close "
                     f"{p['price']:.2f} on {p['price_date']} is {p['price_status']}. Never above {p['max_price']:.2f}; "
                     f"thesis invalid below {p['invalidation']}" if zone and p.get("max_price") else
                     f"{p['action']} {p['quantity']} {p['symbol']} for about Rs {p['value']:,.0f}")
    if not purchases:
        nb = dec.get(BENCHMARK_ETF, {})
        if nb.get("action") in ("BUY", "ACCUMULATE"):
            steps.append("No individual stock passed every gate today. NIFTYBEES qualified but no whole-unit order "
                         "fitted the cash and limits.")
        elif md.get("market_risk") == "high":
            steps.append("No purchase today: the market regime is negative. Keep cash; stage into NIFTYBEES in "
                         "tranches if it improves.")
        else:
            steps.append("No individual stock passed every quality gate today; holding cash or staged NIFTYBEES "
                         "purchases is the default.")
    steps.append("Place any order yourself in Groww, then record it ('iii portfolio add ...') so tracking stays "
                 "accurate. This system never places orders.")
    limitations = sorted({lim for f in executed for lim in f.limitations})
    return {
        "generated_at": db.now_iso(), "data_as_of": today.isoformat(),
        "market_verdict": {"regime": (md.get("regime") or {}).get("summary"),
                           "market_risk": md.get("market_risk"), "evidence": market.conclusion,
                           "sector_leaders": (md.get("sectors") or [])[:3],
                           "sector_laggards": (md.get("sectors") or [])[-3:], "breadth": md.get("breadth"),
                           "status": market.status},
        "existing_portfolio": {"rows": holdings_rows, "cash": cash, "market_value": val.get("market_value"),
                               "concerns": port.concerns},
        "best_new_opportunities": opps,
        "proposed_purchases": purchases,
        "proposed_sales": sales,
        "capital_allocation": {k: plan.get(k) for k in ("available_cash", "cash_reserve_kept", "budget",
                                                        "proposed_investment", "estimated_charges", "total_outlay",
                                                        "remaining_cash", "pending_settlement_not_used",
                                                        "resulting_weights_pct", "resulting_sector_pct",
                                                        "target_weight_each", "target_method", "skipped", "notes")},
        "what_to_do": steps,
        "decisions": decisions,
        "agent_consensus": {
            "executed": [_summary_of(f) for f in executed if f.agent not in ("critical_reviewer",)
                         and f.subject in ("market", "portfolio", ctx.universe)],
            "per_instrument": {s: {k: _summary_of(v) for k, v in fs_.items()} for s, fs_ in per.items()},
            "reviewer": {d["symbol"]: d["review"] for d in decisions},
            "disagreements": {d["symbol"]: d["agreement"] for d in decisions
                              if d["agreement"]["positive"] and d["agreement"]["negative"]},
        },
        "limitations": {
            "screening_coverage": (scan_f.detail["scan"]["coverage"]["statement"]
                                   if scan_f and scan_f.status == EXECUTED else "no market scan in this run"),
            "models": per.get(BENCHMARK_ETF, {}).get("quantitative_ml").conclusion
            if per.get(BENCHMARK_ETF, {}).get("quantitative_ml") else "quantitative agent not run",
            "forecasts_used": any(f.agent == "quantitative_ml" and f.status == EXECUTED for f in executed),
            "llm_used": False,
            "notes": limitations[:40],
            "disclaimer": "Research output for personal use. Not investment advice and not a guarantee. "
                          "Prices are end-of-day or delayed, never real-time.",
        },
        "tools": ctx.tools_report(),
    }


def _persist(ctx, run_id, executed, decisions, report, per) -> None:
    conn = ctx.conn
    with db.transaction(conn):
        conn.executemany(
            "INSERT INTO agent_runs(research_run_id, agent, subject, status, started_at, duration_ms, attempts, "
            "output_json) VALUES (?,?,?,?,?,?,?,?)",
            [(run_id, f.agent, f.subject, f.status, db.now_iso(), f.duration_ms, f.attempts,
              json.dumps(f.to_dict(), default=str)) for f in executed])
        pid = lg.portfolio_id(conn, ctx.portfolio_name)
        orders = {o["symbol"]: o for o in report["proposed_purchases"]}
        for d in decisions:
            px, day, lv = _price_of(per, d["symbol"])
            o = orders.get(d["symbol"], {})
            conn.execute(
                "INSERT INTO recommendations(research_run_id, created_at, portfolio_id, symbol, action, price_at, "
                "price_time, entry_low, entry_high, max_price, quantity, review_date, detail_json) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (run_id, db.now_iso(), pid, d["symbol"], d["action"], px, day,
                 (lv.get("entry_zone") or [None, None])[0], (lv.get("entry_zone") or [None, None])[1],
                 lv.get("max_entry_price"), o.get("quantity"), d["review_date"],
                 json.dumps(d | {"levels": lv}, default=str)))
        conn.execute("UPDATE research_runs SET finished_at=?, status=?, result_json=? WHERE id=?",
                     (db.now_iso(), "complete", json.dumps(report, default=str), run_id))


def load(conn, run_id: int | None = None) -> dict | None:
    r = (conn.execute("SELECT * FROM research_runs WHERE id=?", (run_id,)).fetchone() if run_id else
         conn.execute("SELECT * FROM research_runs WHERE status='complete' ORDER BY id DESC LIMIT 1").fetchone())
    return json.loads(r["result_json"]) | {"run_id": r["id"]} if r else None


def agent_log(conn, run_id: int) -> list[dict]:
    return [json.loads(r[0]) for r in conn.execute("SELECT output_json FROM agent_runs WHERE research_run_id=? "
                                                   "ORDER BY id", (run_id,))]


def track_record(conn, store) -> list[dict]:
    """How past recommendations have done since they were made (price change, not P&L)."""
    out = []
    for r in conn.execute("SELECT symbol, action, price_at, price_time, created_at FROM recommendations "
                          "WHERE price_at IS NOT NULL ORDER BY id DESC LIMIT 200"):
        lt = store.latest(r["symbol"])
        if not lt or not r["price_at"]:
            continue
        chg = (lt[1] / r["price_at"] - 1) * 100
        out.append({"symbol": r["symbol"], "action": r["action"], "price_then": r["price_at"],
                    "date_then": r["price_time"], "price_now": lt[1], "date_now": lt[0].isoformat(),
                    "change_pct": round(chg, 2)})
    return out
