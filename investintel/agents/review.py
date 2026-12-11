"""Agent 10, the independent critical reviewer, and agent 11, the strategist.

The strategist proposes an action per instrument from the specialists'
findings. The reviewer then checks the proposal against the ten quality
gates and looks for unsupported claims, contradictions, data gaps and a
better alternative (NIFTYBEES, or cash). A BUY the reviewer does not approve
is downgraded, with the reviewer's reasons attached. The reviewer never
upgrades anything.

Actions: BUY, ACCUMULATE, HOLD, WAIT, REDUCE, SELL, AVOID. WAIT is also the
answer when the evidence is insufficient; the reason says which.

Agreement is reported as counts of agents, never as a confidence
percentage: the system has no validated way to turn agent votes into a
probability, so it does not pretend to.
"""

from __future__ import annotations

import datetime as dt

from .base import ABSTAINED, EXECUTED, FAILED, NEGATIVE, POSITIVE, Finding

ACTIONS = ("BUY", "ACCUMULATE", "HOLD", "WAIT", "REDUCE", "SELL", "AVOID")
GATES = ("sufficient_financial_data", "data_freshness", "business_quality", "defensible_valuation",
         "identifiable_thesis", "explicit_downside", "portfolio_suitability", "feasible_allocation",
         "independent_review", "beats_alternatives")


def _f(findings: dict[str, Finding], name: str) -> Finding | None:
    return findings.get(name)


def _ok(f: Finding | None) -> bool:
    return f is not None and f.status == EXECUTED


def gates(findings: dict[str, Finding], market: Finding | None, holding: dict | None, profile,
          scan_row: dict | None) -> dict[str, dict]:
    fu, te, va, qu, ne = (findings.get(k) for k in ("fundamental_research", "technical_analysis", "valuation",
                                                     "quantitative_ml", "news_sentiment"))
    g: dict[str, dict] = {}

    def put(name: str, passed: bool | None, why: str) -> None:
        g[name] = {"passed": passed, "reason": why}

    if not _ok(fu):
        put("sufficient_financial_data", False, f"fundamental research {fu.status if fu else 'not run'}: "
                                                f"{fu.conclusion if fu else ''}")
    else:
        put("sufficient_financial_data", fu.data_quality != "insufficient", f"data quality {fu.data_quality}")
    tech_rep = (te.detail.get("report") if _ok(te) else None) or {}
    behind = (tech_rep.get("data") or {}).get("sessions_behind")
    fresh_f = ((fu.detail.get("report") or {}).get("data_quality") or {}).get("freshness") if _ok(fu) else None
    put("data_freshness", behind is not None and behind <= 2 and fresh_f != "stale",
        f"prices {behind} session(s) behind; statements {fresh_f}")
    put("business_quality", _ok(fu) and fu.stance == POSITIVE, fu.conclusion if fu else "no fundamental finding")
    put("defensible_valuation", _ok(va) and va.stance != NEGATIVE,
        va.conclusion if va else "no valuation finding")
    support = [e for k in ("fundamental_research", "valuation", "technical_analysis")
               for e in (findings[k].evidence if k in findings and _ok(findings[k]) else [])]
    positives = sum(1 for k in ("fundamental_research", "valuation", "technical_analysis", "quantitative_ml")
                    if _ok(findings.get(k)) and findings[k].stance == POSITIVE)
    put("identifiable_thesis", positives >= 2 and len(support) >= 4,
        f"{positives} agents positive, {len(support)} pieces of supporting evidence")
    lv = tech_rep.get("levels") or {}
    bear = (((fu.detail.get("report") or {}).get("valuation") or {}).get("fair_value_range") or {}) if _ok(fu) else {}
    put("explicit_downside", bool(lv.get("invalidation_price")) and bool(bear),
        f"invalidation {lv.get('invalidation_price')}, bear-case value {bear.get('low')}")
    suit_issues = []
    from .specialists import effective_position_limit
    if holding and not holding.get("is_index_etf") and             (holding.get("weight_pct") or 0) >= effective_position_limit(profile, holding.get("n_holdings", 1)):
        suit_issues.append("already at the position limit")
    if scan_row:
        suit_issues += [c for c in scan_row.get("concerns", []) if "limit" in c]
    put("portfolio_suitability", not suit_issues, "; ".join(suit_issues) or "within position and sector limits")
    put("feasible_allocation", None, "decided by the allocation step")
    put("independent_review", None, "decided by the reviewer")
    alt_reasons = []
    if _ok(qu) and qu.stance == NEGATIVE:
        alt_reasons.append("the approved model expects underperformance against NIFTY 50")
    edge = (_ok(va) and va.stance == POSITIVE) or (_ok(qu) and qu.stance == POSITIVE) or \
        (scan_row is not None and (scan_row.get("rank") or 999) <= 10)
    if not edge:
        alt_reasons.append("no valuation, model or ranking edge over simply owning NIFTYBEES")
    put("beats_alternatives", not alt_reasons, "; ".join(alt_reasons) or "valuation, model or ranking edge present")
    _ = ne, market
    return g


def propose(symbol: str, findings: dict[str, Finding], market: Finding | None, holding: dict | None, profile,
            scan_row: dict | None, is_etf: bool = False, n_holdings: int = 0) -> dict:
    fu, te, va, ne = (findings.get(k) for k in ("fundamental_research", "technical_analysis", "valuation",
                                                 "news_sentiment"))
    g = gates(findings, market, holding, profile, scan_row)
    held = holding is not None
    why: list[str] = []
    governance = [c for c in (ne.concerns if ne else []) if c.startswith("governance")]
    high_flags = [c for c in (fu.concerns if _ok(fu) else []) if c.split(":")[0] in (
        "negative_equity", "repeated_losses", "weak_interest_cover", "high_leverage", "promoter_pledge",
        "asset_quality", "capital_adequacy", "loss_making")]
    tech = te.detail.get("report") if _ok(te) else {}
    lv = (tech or {}).get("levels") or {}
    market_bad = market is not None and market.status == EXECUTED and market.stance == NEGATIVE
    hard = [k for k in ("sufficient_financial_data", "data_freshness", "business_quality", "defensible_valuation",
                        "identifiable_thesis", "explicit_downside", "beats_alternatives") if not g[k]["passed"]]
    timing_ok = _ok(te) and te.stance != NEGATIVE and not lv.get("extended_above_zone")

    if is_etf:
        for k in ("sufficient_financial_data", "business_quality", "defensible_valuation", "identifiable_thesis",
                  "beats_alternatives"):
            g[k] = {"passed": None, "reason": "not applicable to an index ETF"}
        g["explicit_downside"] = {"passed": bool(lv.get("invalidation_price")),
                                  "reason": f"invalidation {lv.get('invalidation_price')}"}
        if not _ok(te):
            action, why = "WAIT", ["no usable price history for the ETF"]
        elif market_bad or te.stance == NEGATIVE:
            action, why = ("HOLD" if held else "WAIT"), ["market or ETF trend is negative; stage in later"]
        else:
            action = "ACCUMULATE" if held else "BUY"
            why = ["broad index exposure is the default alternative to individual stocks; trend not negative"]
        return {"symbol": symbol, "action": action, "reasons": why, "gates": g, "is_etf": True}

    if governance or (held and high_flags):
        action = "SELL" if held else "AVOID"
        why = governance + high_flags
    elif not held and (high_flags or (_ok(fu) and fu.stance == NEGATIVE)):
        action, why = "AVOID", high_flags or [f"weak fundamentals: {fu.conclusion}"]
    elif not _ok(fu) or not _ok(va):
        action = "HOLD" if held else "WAIT"
        why = [f"insufficient evidence: {x.agent} {x.status}" for x in (fu, va) if x is not None and not _ok(x)] or \
              ["insufficient evidence"]
    elif held:
        w = holding.get("weight_pct") or 0
        from .specialists import effective_position_limit
        limit = effective_position_limit(profile, n_holdings or 1)
        if holding.get("unrecorded_action"):
            action, why = "HOLD", ["an unrecorded split or bonus makes this position's quantity and P&L "
                                   "unreliable; record it before acting"]
        elif w > limit * 1.1:
            action, why = "REDUCE", [f"position {w}% exceeds the effective {limit:.1f}% limit for "
                                     f"{n_holdings} holdings"]
        elif va.stance == NEGATIVE and _ok(te) and te.stance == NEGATIVE:
            action, why = "REDUCE", ["expensive on the valuation measures and in a downtrend"]
        elif not hard and timing_ok and not market_bad and w < limit:
            action, why = "ACCUMULATE", ["all research gates pass and the position is below its limit"]
        else:
            action = "HOLD"
            why = ["thesis intact"] + ([f"not adding: {', '.join(hard)}"] if hard else []) + \
                  (["not adding: timing (trend or extension)"] if not timing_ok else [])
    else:
        if not hard and timing_ok and not market_bad:
            action, why = "BUY", ["all research gates pass"]
        elif not hard:
            action = "WAIT"
            why = [x for x in (("market regime is negative" if market_bad else ""),
                               ("price is extended above the entry zone" if lv.get("extended_above_zone") else ""),
                               ("trend is down" if _ok(te) and te.stance == NEGATIVE else ""),
                               ("no usable technical analysis" if not _ok(te) else "")) if x]
        elif g["business_quality"]["passed"] and not g["defensible_valuation"]["passed"]:
            action, why = "WAIT", ["good business, valuation not defensible at this price"]
        else:
            action, why = "AVOID", [f"gates not met: {', '.join(hard)}"]
    return {"symbol": symbol, "action": action, "reasons": why, "gates": g, "is_etf": False}


class CriticalReviewer:
    name = "critical_reviewer"
    responsibility = "challenge every proposal; reject unsupported or contradicted recommendations"

    def review(self, proposal: dict, findings: dict[str, Finding], market: Finding | None,
               allocation_ok: bool | None) -> Finding:
        f = Finding(self.name, proposal["symbol"])
        issues: list[tuple[str, bool]] = []   # (text, blocking)
        act = proposal["action"]
        buying = act in ("BUY", "ACCUMULATE")
        executed = [x for x in findings.values() if x.status == EXECUTED]
        failed = [x for x in findings.values() if x.status in (FAILED, ABSTAINED)]
        for x in failed:
            issues.append((f"{x.agent} {x.status}: {x.conclusion[:120]}", buying and x.agent in
                           ("fundamental_research", "valuation", "technical_analysis")))
        for x in executed:
            if x.stance == POSITIVE and len(x.evidence) < 2:
                issues.append((f"{x.agent} is positive on fewer than two pieces of evidence", buying))
        fu, va, te, qu = (findings.get(k) for k in ("fundamental_research", "valuation", "technical_analysis",
                                                     "quantitative_ml"))
        if _ok(fu) and _ok(va) and fu.stance == POSITIVE and va.stance == NEGATIVE:
            issues.append(("quality is good but valuation is negative: the price may already reflect it", buying))
        if _ok(te) and te.stance == NEGATIVE and buying:
            issues.append(("buying into a downtrend", True))
        if _ok(qu) and qu.stance == NEGATIVE and buying:
            issues.append(("the approved model points to underperformance", True))
        limited = [x.agent for x in executed if x.data_quality in ("limited", "insufficient")]
        if len(limited) >= 2:
            issues.append((f"data quality limited in {', '.join(limited)}", False))
        if market is not None and market.status == EXECUTED and market.stance == NEGATIVE and buying:
            issues.append(("the market regime is negative; staged index buying or cash is the safer default", True))
        for name, gate in proposal["gates"].items():
            if gate["passed"] is False and buying:
                issues.append((f"gate failed: {name} ({gate['reason']})", True))
        if buying and allocation_ok is False:
            issues.append(("no feasible whole-share order within cash and limits", True))
        blocking = [t for t, b in issues if b]
        f.concerns = [t for t, _ in issues]
        f.add(f"{len(executed)} agents executed, {len(failed)} failed or abstained", len(executed), "orchestrator")
        if buying and blocking:
            f.stance = NEGATIVE
            f.conclusion = f"rejected {act}: " + "; ".join(blocking[:3])
            f.detail = {"verdict": "downgrade", "blocking": blocking}
        else:
            f.stance = POSITIVE if buying else "neutral"
            f.conclusion = (f"approved {act}" if buying else f"no objection to {act}") + (
                f" with {len(issues)} noted concern(s)" if issues else "")
            f.detail = {"verdict": "approve", "blocking": []}
        f.tools_used = ["agent findings"]
        return f


def finalise(proposal: dict, review: Finding, findings: dict[str, Finding], today: dt.date) -> dict:
    act = proposal["action"]
    if review.detail.get("verdict") == "downgrade":
        new = "HOLD" if act == "ACCUMULATE" else "WAIT"
        proposal = {**proposal, "action": new, "downgraded_from": act,
                    "reasons": [f"reviewer: {b}" for b in review.detail["blocking"][:4]]}
    proposal["gates"]["independent_review"] = {"passed": review.detail.get("verdict") == "approve",
                                               "reason": review.conclusion}
    agree = {"positive": [], "negative": [], "neutral": [], "abstained_or_failed": []}
    for x in findings.values():
        if x.status != EXECUTED:
            agree["abstained_or_failed"].append(x.agent)
        else:
            agree.get(x.stance, agree["neutral"]).append(x.agent)
    proposal["agreement"] = agree
    days = {"BUY": 30, "ACCUMULATE": 30, "WAIT": 14, "HOLD": 90, "REDUCE": 14, "SELL": 7, "AVOID": 90}
    proposal["review_date"] = (today + dt.timedelta(days=days[proposal["action"]])).isoformat()
    return proposal
