"""The twelve recommendation quality gates, applied deterministically.

The chief strategist submits its proposed actions as structured JSON. This
module checks each one against the evidence registry, the recorded outputs
of the other agents, the private ledger, the profile and the cost schedule.
It never trusts the strategist's own description of what the other agents
concluded: it reads their recorded outputs.

A BUY or ACCUMULATE must pass all twelve gates:

     1 market_data_quality       a cited, registered price, consistent with the store
     2 data_freshness            price within two sessions; no stale cited evidence
     3 verified_fundamentals     fundamentals verified or corroborated, not single-source
     4 business_quality          the fundamental agent judged quality strong or adequate
     5 reasonable_valuation      the valuation agent judged it attractive or fair;
                                 bear/base/bull scenarios with assumptions; max price
                                 at or below the base-case value
     6 identifiable_thesis       a stated thesis on at least three registered evidence
                                 records from at least two categories, not only
                                 technicals, news or analyst targets
     7 explicit_downside         a bear case and an invalidation price below the entry
     8 portfolio_suitability     position and sector weights within the profile limits
     9 feasible_allocation       whole shares, confirmed cash, charges included, within
                                 the budget after the cash reserve, price at or below max
    10 independent_review        the critical reviewer ran and approved, nothing unresolved
    11 alternatives_compared     compared at least with NIFTYBEES and holding cash
    12 no_unresolved_contradiction  no open contradiction, conflicting evidence, material
                                 negative news or unapproved model forecast

A failure only ever downgrades: to WAIT, to HOLD for an existing holding, or
to AVOID when business quality itself failed. Nothing is ever upgraded.
SELL and REDUCE need registered evidence, a stated reason and reviewer
approval, and can never sell more than is held; otherwise they become HOLD.
"""

from __future__ import annotations

import datetime as dt
import re
import sqlite3
from typing import Literal

from pydantic import BaseModel, Field

from . import evidence as ev
from . import memory as mem
from .session import sessions_behind

ACTIONS = ("BUY", "ACCUMULATE", "HOLD", "WAIT", "REDUCE", "SELL", "AVOID")
GATES = ("market_data_quality", "data_freshness", "verified_fundamentals", "business_quality",
         "reasonable_valuation", "identifiable_thesis", "explicit_downside", "portfolio_suitability",
         "feasible_allocation", "independent_review", "alternatives_compared", "no_unresolved_contradiction")
# Instructions this profile forbids. Words that are ordinary analysis ("operating
# leverage", "crude futures prices") are deliberately not matched.
PROHIBITED = re.compile(r"\b(intraday (trade|trading|position|buy|sell)|buy intraday|f\s*&\s*o (trade|trading|position)|"
                        r"futures (contract|trade|trading|position)s?|options? (contract|trade|trading|strategy|position)s?|"
                        r"buy (a )?(call|put)s?|call option|put option|margin trading|buy on margin|\bmtf\b|"
                        r"(use|using|with|apply|take) leverage|leveraged (position|trade|buy|bet)|short[- ]sell|"
                        r"guaranteed (return|profit|gain)s?|assured return|risk[- ]free return|cannot lose|sure[- ]shot)",
                        re.I)
WEAK_ONLY = {"technicals", "price", "news", "analyst_target"}
MAX_PRICE_SESSIONS_BEHIND = 2
STORE_PRICE_TOLERANCE = 0.02


class Scenario(BaseModel):
    value_per_share: float | None = None
    return_pct: float | None = None
    assumptions: list[str] = Field(default_factory=list)


class Review(BaseModel):
    verdict: Literal["approve", "approve_with_conditions", "reject", "not_reviewed"] = "not_reviewed"
    challenges: list[str] = []
    unresolved: list[str] = []


class Contradiction(BaseModel):
    description: str
    resolved: bool = False
    resolution: str = ""


class Recommendation(BaseModel):
    symbol: str
    action: Literal["BUY", "ACCUMULATE", "HOLD", "WAIT", "REDUCE", "SELL", "AVOID"]
    priority: int = 99
    sector: str = "unknown"
    horizon: str = ""
    thesis: str = ""
    price: float | None = None
    price_date: str | None = None
    price_evidence_id: str | None = None
    entry_low: float | None = None
    entry_high: float | None = None
    max_price: float | None = None
    quantity: int | None = Field(None, ge=0)
    invalidation_price: float | None = None
    invalidation_conditions: list[str] = []
    review_date: str | None = None
    scenarios: dict[str, Scenario] = {}
    evidence_ids: list[str] = []
    alternatives_compared: list[str] = []
    reviewer: Review = Review()
    contradictions: list[Contradiction] = []
    uses_model_forecast: bool = False

    model_config = {"extra": "forbid"}


class Submission(BaseModel):
    run_id: int
    portfolio: str = "main"
    cash_available: float | None = None
    recommendations: list[Recommendation]

    model_config = {"extra": "forbid"}


def _bare(sym: str) -> str:
    return sym.upper().removesuffix(".NS").removesuffix(".BO")


def _agent_items(outputs: dict[str, dict], agent: str, key: str = "findings") -> dict[str, dict]:
    """The latest recorded output of an agent, indexed by symbol."""
    out = outputs.get(agent) or {}
    items = out.get(key) or out.get("findings") or []
    return {_bare(str(i.get("symbol", ""))): i for i in items if isinstance(i, dict) and i.get("symbol")}


def _completed(execs: dict[str, dict], agent: str) -> bool:
    e = execs.get(agent)
    return bool(e and e["status"] in ("completed", "partial"))


def etf_symbols() -> set[str]:
    """Symbols on NSE's ETF list (cached file). Empty if it cannot be read: then nothing gets ETF treatment."""
    try:
        from ..sources import universe as un
        return {i.symbol.upper() for i in un.load_etfs().instruments}
    except Exception:  # noqa: BLE001  unavailable list means no ETF exemption, never a guess
        return set()


def evaluate(conn: sqlite3.Connection, sub: Submission | dict, now: dt.datetime | None = None,
             etfs: set[str] | None = None) -> dict:
    """Apply the gates to every recommendation; returns the gated set and the allocation check."""
    from ..portfolio import analytics as an
    from ..portfolio import ledger as lg
    from ..prices import PriceStore
    from ..profile import load as load_profile
    from ..risk import costs as cs
    from ..agents.specialists import effective_position_limit
    from . import session as ss

    if isinstance(sub, dict):
        sub = Submission(**sub)
    for r in sub.recommendations:   # agents cite local IDs (FUN-03); the registry scopes them to the run
        r.evidence_ids = [mem.evidence_key(sub.run_id, i) if not i.startswith("R") or ":" not in i else i
                          for i in r.evidence_ids]
        if r.price_evidence_id and ":" not in r.price_evidence_id:
            r.price_evidence_id = mem.evidence_key(sub.run_id, r.price_evidence_id)
    run = mem.get_run(conn, sub.run_id)
    profile = load_profile(conn)
    sched = cs.load(conn)
    store = PriceStore(conn)
    sess = ss.market_session(now)
    last_session = sess["last_completed_session"]
    today = dt.date.fromisoformat(sess["date"])
    pstate = ss.portfolio_state(conn, sub.portfolio, today)
    pid = lg.portfolio_id(conn, sub.portfolio)
    val = an.valuation(conn, pid, store, as_of=today)
    held_qty = {_bare(h["symbol"]): h["quantity"] for h in val["holdings"]}
    held_val = {_bare(h["symbol"]): (h.get("market_value") or 0.0) for h in val["holdings"]}
    held_sector = {_bare(h["symbol"]): h.get("industry", "unknown") for h in val["holdings"]}
    cash = val["cash"]["available"]
    total = sum(held_val.values()) + cash
    reserve = total * profile.cash_reserve_pct / 100
    budget = max(cash - reserve, 0.0)
    # A new position is held to the profile's cap. Adding to a holding may use the
    # small-portfolio limit from the phase 10 agents, but never more than twice the cap.
    accumulate_limit = min(effective_position_limit(profile, max(len(held_val), 1)), 2 * profile.max_position_pct)
    execs: dict[str, dict] = {}
    for e in mem.executions(conn, sub.run_id):
        execs[e["agent"]] = e
    outputs = {a: e["output"] for a, e in execs.items()}
    fundamental = _agent_items(outputs, "fundamental-research")
    valuation = _agent_items(outputs, "valuation-analyst")
    news = _agent_items(outputs, "news-catalyst")
    reviews = _agent_items(outputs, "critical-reviewer", "reviews")
    approved_models = conn.execute("SELECT COUNT(*) FROM models WHERE status='approved'").fetchone()[0]
    # Found in the live audit: the company-specific gates made an index ETF impossible to buy.
    # An instrument confirmed on NSE's ETF list is judged as index exposure for gates 3 to 5.
    if etfs is None and any(r.action in ("BUY", "ACCUMULATE") for r in sub.recommendations):
        etfs = etf_symbols()
    etfs = {e.upper() for e in (etfs or set())}

    all_ids = sorted({i for r in sub.recommendations for i in r.evidence_ids + ([r.price_evidence_id]
                                                                                 if r.price_evidence_id else [])})
    registry = ev.get(conn, all_ids)
    results = []
    spent = 0.0
    for r in sorted(sub.recommendations, key=lambda x: x.priority):
        sym = _bare(r.symbol)
        g: dict[str, dict] = {}

        def put(name: str, ok: bool, why: str, g: dict = g) -> None:
            g[name] = {"passed": bool(ok), "reason": why}

        foreign = [i for i in r.evidence_ids if i in registry and registry[i]["run_id"] != sub.run_id]
        unknown = [i for i in r.evidence_ids if i not in registry]
        cited = [registry[i] for i in r.evidence_ids if i in registry and registry[i]["run_id"] == sub.run_id]
        text = " ".join([r.thesis, *r.invalidation_conditions, *(a for s in r.scenarios.values() for a in s.assumptions)])
        prohibited = PROHIBITED.findall(text)
        res = {"symbol": sym, "priority": r.priority, "proposed_action": r.action, **r.model_dump(
            exclude={"symbol", "action", "priority"})}
        problems: list[str] = []
        if unknown:
            problems.append(f"cited evidence not in the registry (never recorded, or invented): {', '.join(unknown)}")
        if foreign:
            problems.append(f"cited evidence from another research run: {', '.join(foreign)}")
        if prohibited:
            problems.append(f"prohibited content for this profile: {sorted(set(p if isinstance(p, str) else p[0] for p in prohibited))}")

        if r.action in ("BUY", "ACCUMULATE"):
            # 1 market data quality
            pe = registry.get(r.price_evidence_id or "")
            stored = store.price_on(sym + ".NS", dt.date.fromisoformat(r.price_date[:10])) if r.price_date else None
            ok1, why1 = True, "price cited and consistent with the stored close"
            if r.price is None or not r.price_date or not pe:
                ok1, why1 = False, "no registered price evidence with a date"
            elif pe["category"] not in ("price",) or pe["verification_status"] in ("unverified", "conflicting",
                                                                                    "rejected") or pe["tier"] > 3:
                ok1, why1 = False, f"price evidence {pe['id']} is {pe['verification_status']}, tier {pe['tier']}"
            elif stored and abs(r.price / stored - 1) > STORE_PRICE_TOLERANCE:
                ok1, why1 = False, (f"price {r.price} differs from the stored close {stored:.2f} for "
                                    f"{r.price_date} by more than {STORE_PRICE_TOLERANCE:.0%}")
            put("market_data_quality", ok1, why1)
            # 2 freshness
            behind = sessions_behind(r.price_date, last_session) if r.price_date else None
            stale = [c["id"] for c in cited if c["freshness"] == "stale"]
            put("data_freshness", behind is not None and behind <= MAX_PRICE_SESSIONS_BEHIND and not stale,
                f"price {behind} session(s) behind {last_session}" + (f"; stale evidence {stale}" if stale else ""))
            is_etf = sym in etfs
            # 3 verified fundamentals
            fund = [c for c in cited if c["category"] in ("fundamentals", "shareholding")]
            vf = [c for c in fund if c["verification_status"] in ("verified", "corroborated") and c["tier"] <= 2]
            if is_etf:
                put("verified_fundamentals", True, "ETF confirmed on NSE's ETF list: company fundamentals do not apply")
            else:
                put("verified_fundamentals", bool(vf), f"{len(vf)} verified or corroborated fundamental record(s) of "
                                                       f"{len(fund)} cited")
            # 4 business quality (from the fundamental agent's own record)
            fq = (fundamental.get(sym) or {}).get("quality_verdict")
            if is_etf:
                put("business_quality", True, "ETF: diversified index exposure, judged on tracking and risk instead")
            else:
                put("business_quality", _completed(execs, "fundamental-research") and fq in ("strong", "adequate"),
                    f"fundamental research verdict: {fq or 'none recorded'}")
            # 5 valuation
            vv = valuation.get(sym) or {}
            verdict = vv.get("valuation_verdict")
            sc = r.scenarios
            have_sc = all(k in sc and sc[k].assumptions for k in ("bear", "base", "bull"))
            base_v = sc["base"].value_per_share if "base" in sc else None
            agent_max = vv.get("max_acceptable_price")
            why5 = [f"valuation verdict {verdict or 'none recorded'}"]
            ok5 = (is_etf or (_completed(execs, "valuation-analyst") and verdict in ("attractive", "fair"))) and have_sc
            if is_etf:
                why5[0] = "ETF: no company valuation verdict required; scenarios and price limits still checked"
            if not have_sc:
                why5.append("bear, base and bull scenarios each need stated assumptions")
            if r.max_price is None or r.entry_low is None or r.entry_high is None:
                ok5 = False
                why5.append("entry range and maximum price are required")
            else:
                if not r.entry_low <= r.entry_high <= r.max_price:
                    ok5 = False
                    why5.append("entry_low <= entry_high <= max_price does not hold")
                if base_v is not None and r.max_price > base_v:
                    ok5 = False
                    why5.append(f"maximum price {r.max_price} is above the base-case value {base_v}")
                if agent_max is not None and r.max_price > float(agent_max) + 1e-6:
                    ok5 = False
                    why5.append(f"maximum price {r.max_price} is above the valuation agent's {agent_max}")
            put("reasonable_valuation", ok5, "; ".join(why5))
            # 6 thesis
            cats = {c["category"] for c in cited}
            ok6 = len(r.thesis.strip()) >= 40 and len(cited) >= 3 and len(cats) >= 2 and bool(cats - WEAK_ONLY)
            put("identifiable_thesis", ok6 and not unknown and not foreign,
                f"{len(cited)} registered evidence record(s) across {sorted(cats)}"
                + ("; thesis rests only on technicals, news or analyst targets" if cats and not cats - WEAK_ONLY else "")
                + ("; cites unregistered or other-run evidence" if unknown or foreign else ""))
            # 7 downside
            bear = sc.get("bear")
            ok7 = bool(bear and bear.assumptions) and r.invalidation_price is not None and \
                r.entry_low is not None and r.invalidation_price < r.entry_low
            put("explicit_downside", ok7, f"bear case {'stated' if bear and bear.assumptions else 'missing'}; "
                                          f"invalidation {r.invalidation_price} below entry {r.entry_low}")
            # 8 suitability
            qty = r.quantity or 0
            limit_px = r.entry_high or r.price or 0
            new_val = held_val.get(sym, 0.0) + qty * limit_px
            pos_pct = new_val / total * 100 if total else 100.0
            sec = r.sector if r.sector != "unknown" else held_sector.get(sym, "unknown")
            sec_val = sum(v for s, v in held_val.items() if held_sector.get(s) == sec and s != sym) + new_val
            sec_pct = sec_val / total * 100 if total else 100.0
            eff_limit = accumulate_limit if sym in held_qty else profile.max_position_pct
            ok8 = _completed(execs, "portfolio-intelligence") and pos_pct <= eff_limit + 1e-6 and \
                sec_pct <= profile.max_sector_pct + 1e-6
            put("portfolio_suitability", ok8, f"position {pos_pct:.1f}% (limit {eff_limit:.1f}%), sector {sec} "
                                              f"{sec_pct:.1f}% (limit {profile.max_sector_pct:.0f}%)"
                + ("" if _completed(execs, "portfolio-intelligence") else "; portfolio agent did not complete"))
            # 9 allocation
            why9 = []
            ok9 = True
            if not pstate["cash_usable_for_allocation"]:
                ok9 = False
                why9.append("cash is not confirmed for today")
            if sub.cash_available is not None and abs(sub.cash_available - cash) > 1.0:
                ok9 = False
                why9.append(f"submitted cash {sub.cash_available:,.2f} differs from the ledger's {cash:,.2f}")
            if qty < 1:
                ok9 = False
                why9.append("no whole-share quantity")
            value = qty * limit_px
            charges = cs.charges(sched, "BUY", value)["total"] if value else 0.0
            if spent + value + charges > budget + 1e-6:
                ok9 = False
                why9.append(f"outlay {value + charges:,.2f} exceeds the remaining budget {budget - spent:,.2f} "
                            f"after the {profile.cash_reserve_pct:.0f}% reserve")
            if value and value < profile.min_order_value_inr:
                ok9 = False
                why9.append(f"order below the Rs {profile.min_order_value_inr:,.0f} minimum")
            if r.price and r.max_price and r.price > r.max_price:
                ok9 = False
                why9.append(f"the latest price {r.price} is above the maximum {r.max_price}: not executable now")
            put("feasible_allocation", ok9, "; ".join(why9) or f"{qty} x {limit_px} + charges {charges:.2f} "
                                                              f"within budget")
            res["estimated_value"], res["estimated_charges"] = round(value, 2), round(charges, 2)
            # 10 review
            rv = reviews.get(sym) or {}
            rverdict = rv.get("verdict")
            unresolved = list(rv.get("unresolved") or []) + list(r.reviewer.unresolved)
            ok10 = _completed(execs, "critical-reviewer") and rverdict in ("approve", "approve_with_conditions") \
                and not unresolved
            mis = r.reviewer.verdict in ("approve", "approve_with_conditions") and rverdict not in (
                "approve", "approve_with_conditions")
            put("independent_review", ok10 and not mis,
                f"recorded reviewer verdict {rverdict or 'none'}" + (f"; unresolved: {unresolved}" if unresolved else "")
                + ("; the submission misreports the reviewer's verdict" if mis else ""))
            # 11 alternatives
            alts = " ".join(r.alternatives_compared).lower()
            ok11 = ("niftybees" in alts or "index" in alts) and "cash" in alts
            put("alternatives_compared", ok11, f"compared with {r.alternatives_compared or 'nothing'}")
            # 12 contradictions
            why12 = []
            if any(not c.resolved for c in r.contradictions):
                why12.append("open contradiction: " + "; ".join(c.description for c in r.contradictions if not c.resolved))
            bad = [c["id"] for c in cited if c["verification_status"] in ("conflicting", "rejected")]
            if bad:
                why12.append(f"cited evidence marked conflicting or rejected: {bad}")
            if (news.get(sym) or {}).get("material_negative_unresolved"):
                why12.append("the news agent recorded an unresolved material negative")
            if r.uses_model_forecast and not approved_models:
                why12.append("relies on a model forecast but no model is approved")
            if problems:
                why12 += problems
            put("no_unresolved_contradiction", not why12, "; ".join(why12) or "none open")
            failed = [k for k in GATES if not g[k]["passed"]]
            if not failed:
                final = r.action
                spent += value + charges
            elif sym in held_qty:
                final = "HOLD"
            elif "business_quality" in failed and fq == "weak":
                final = "AVOID"
            else:
                final = "WAIT"
        elif r.action in ("SELL", "REDUCE"):
            rv = reviews.get(sym) or {}
            checks = {
                "position_exists": (sym in held_qty and (r.quantity or 0) <= held_qty.get(sym, 0)
                                    and (r.quantity or 0) >= 1,
                                    f"held {held_qty.get(sym, 0)}, proposed {r.quantity}"),
                "evidence": (len(cited) >= 2 and not unknown, f"{len(cited)} registered record(s)"),
                "stated_reason": (len(r.thesis.strip()) >= 30, "reason for exiting stated" if len(r.thesis.strip()) >= 30
                                  else "no adequate reason"),
                "independent_review": (_completed(execs, "critical-reviewer") and rv.get("verdict") in
                                       ("approve", "approve_with_conditions") and not rv.get("unresolved"),
                                       f"recorded reviewer verdict {rv.get('verdict') or 'none'}"),
                "no_prohibited_content": (not prohibited, "ok" if not prohibited else "prohibited content"),
            }
            for k, (ok, why) in checks.items():
                put(k, ok, why)
            failed = [k for k, v in g.items() if not v["passed"]]
            final = r.action if not failed else ("HOLD" if sym in held_qty else "AVOID")
        else:
            failed = []
            final = r.action
            if problems:
                failed = ["evidence_integrity"]
                put("evidence_integrity", False, "; ".join(problems))
        res.update(final_action=final, downgraded=final != r.action, gates=g, failed_gates=failed)
        results.append(res)

    buys = [x for x in results if x["final_action"] in ("BUY", "ACCUMULATE")]
    return {
        "run_id": sub.run_id, "portfolio": sub.portfolio, "evaluated_at": dt.datetime.now(
            dt.timezone.utc).isoformat(timespec="seconds"), "workflow": run["workflow"],
        "market_session": sess,
        "cash": {"ledger_available": cash, "pending_settlement_not_used": val["cash"]["pending_settlement"],
                 "confirmed_today": pstate["cash_usable_for_allocation"], "reserve": round(reserve, 2),
                 "budget_after_reserve": round(budget, 2), "planned_outlay": round(spent, 2),
                 "remaining_after_plan": round(cash - spent, 2)},
        "recommendations": results,
        "summary": {"submitted": len(results), "approved_purchases": len(buys),
                    "downgraded": sum(1 for x in results if x["downgraded"]),
                    "statement": ("no purchase passed every gate: the plan is to wait or hold cash"
                                  if not buys and any(x["proposed_action"] in ("BUY", "ACCUMULATE") for x in results)
                                  else f"{len(buys)} purchase(s) passed every gate")},
        "rules": "gates only downgrade; nothing is upgraded; sale proceeds settle T+1 and are not spent",
    }


def schema() -> dict:
    return Submission.model_json_schema()
