"""Deterministic tools for the Claude subagents, called through `iii tool ...`.

Each tool runs one tested engine and prints its structured result as JSON,
so an agent gets numbers it did not have to compute (and could not invent):

    iii tool fundamentals TCS INFY     fundamental report per symbol
    iii tool technicals TCS            indicators, structure, entry zone
    iii tool valuation TCS             multiples, peers, DCF, reverse DCF
    iii tool news TCS                  stored and fresh headlines, events
    iii tool quant TCS                 approved-model prediction or abstention
    iii tool market                    regime, breadth, sectors, macro series
    iii tool portfolio                 holdings, concentration, overlap, performance
    iii tool risk                      portfolio risk, stress, profile limits
    iii tool charges --value 25000     Groww delivery charges for an order
    iii tool allocate --file c.json    whole-share orders for candidates

The specialist classes are the phase 10 deterministic agents. Here they are
tools: they measure; the Claude agent reasons about what was measured.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

PER_SYMBOL = {"fundamentals": "FundamentalResearchAgent", "technicals": "TechnicalAnalysisAgent",
              "valuation": "ValuationAgent", "news": "NewsSentimentAgent", "quant": "QuantAgent"}
GLOBAL = {"market": "MarketIntelligenceAgent", "portfolio": "PortfolioAgent", "risk": "RiskManagementAgent"}


def _symbol(s: str) -> str:
    s = s.strip().upper()
    return s if s.startswith("^") or "." in s else s + ".NS"


def run_engine(ctx, name: str, symbols: list[str] | None = None, brief: bool = False) -> dict:
    from ..agents import specialists as sp
    if name in PER_SYMBOL:
        if not symbols:
            raise ValueError(f"tool {name} needs at least one symbol")
        cls = getattr(sp, PER_SYMBOL[name])
        out = {}
        for s in symbols:
            f = cls().run(ctx, _symbol(s)).to_dict()
            if brief:
                f.pop("detail", None)
            out[s.upper()] = f
        return {"tool": name, "engine": PER_SYMBOL[name], "results": out}
    if name in GLOBAL:
        f = getattr(sp, GLOBAL[name])().run(ctx, "market" if name == "market" else "portfolio").to_dict()
        if brief:
            f.pop("detail", None)
        return {"tool": name, "engine": GLOBAL[name], "result": f}
    raise ValueError(f"unknown tool {name!r}; tools are {sorted([*PER_SYMBOL, *GLOBAL, 'charges', 'allocate'])}")


def summarise(res: dict) -> dict:
    """The conclusion, stance and evidence of each finding, without the detailed engine report."""
    def one(f: dict) -> dict:
        return {k: f.get(k) for k in ("agent", "subject", "status", "stance", "score", "conclusion", "evidence",
                                      "concerns", "data_quality", "limitations")}
    if "results" in res:
        return {"tool": res["tool"], "results": {k: one(v) for k, v in res["results"].items()}}
    return {"tool": res.get("tool"), "result": one(res.get("result", {}))}


def charges(conn: sqlite3.Connection, value: float, side: str = "BUY", exchange: str = "NSE") -> dict:
    from ..risk import costs as cs
    return cs.charges(cs.load(conn), side, value, exchange)


def allocate(conn: sqlite3.Connection, candidates: list[dict], portfolio: str = "main", staged: bool = True) -> dict:
    """Whole-share purchases for candidates, from confirmed cash, with charges and the reserve.

    candidates: [{"symbol", "target_weight_pct", "max_price", "entry_low", "entry_high", "sector", "reason"}]
    The price used is the latest stored close; a candidate above its maximum price is skipped.
    """
    from ..portfolio import analytics as an
    from ..portfolio import ledger as lg
    from ..prices import PriceStore
    from ..profile import load as load_profile
    from ..risk import allocation as al
    from ..risk import costs as cs
    from . import session as ss
    store = PriceStore(conn)
    profile = load_profile(conn)
    pid = lg.portfolio_id(conn, portfolio)
    val = an.valuation(conn, pid, store)
    pstate = ss.portfolio_state(conn, portfolio)
    bare = lambda s: s.upper().removesuffix(".NS")  # noqa: E731
    holdings = {bare(h["symbol"]): h.get("market_value") or 0.0 for h in val["holdings"]}
    sectors = {bare(h["symbol"]): h.get("industry", "unknown") for h in val["holdings"]}
    targets, prices, maxp, zones, reasons, price_dates = {}, {}, {}, {}, {}, {}
    for c in candidates:
        s = bare(c["symbol"])
        targets[s] = float(c["target_weight_pct"]) / 100
        lt = store.latest(_symbol(s))
        if lt:
            prices[s], price_dates[s] = lt[1], lt[0].isoformat()
        if c.get("max_price") is not None:
            maxp[s] = float(c["max_price"])
        if c.get("entry_low") is not None and c.get("entry_high") is not None:
            zones[s] = [float(c["entry_low"]), float(c["entry_high"])]
        sectors.setdefault(s, c.get("sector", "unknown"))
        reasons[s] = c.get("reason", "")
    cash = val["cash"]["available"] if pstate["cash_usable_for_allocation"] else 0.0
    plan = al.plan_purchases(cash, targets, prices, holdings, sectors, profile, cs.load(conn),
                             pending_settlement=val["cash"]["pending_settlement"], max_prices=maxp,
                             entry_zones=zones, reasons=reasons, staged=staged).to_dict()
    plan["price_dates"] = price_dates
    plan["price_basis"] = "latest stored end-of-day close; not a live quote"
    if not pstate["cash_usable_for_allocation"]:
        plan["notes"].insert(0, "cash is not confirmed for today, so the plan uses zero; confirm with 'iii cash set'")
    return plan


def load_json(path: str) -> object:
    p = Path(path)
    return json.loads(p.read_text(encoding="utf-8-sig"))
