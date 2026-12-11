"""The fundamentals API: one call from statements to a labelled assessment.

    report = analyse(fin, price=1125.8, classification=cls)

returns metrics, family-specific scorecards (quality, growth, valuation), red
flags, the valuation block and a data-quality verdict.

The scorecards are transparent heuristics: each criterion is a named metric
with a threshold, and the score is the share of available criteria met (a
partial pass counts half). They are not fitted to returns and are not claimed
to predict them; phase 13 evaluates what they are worth historically where
the data permits. A score computed from few criteria is reported with its
completeness, so 100 out of two criteria cannot pass for 100 out of twelve.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Callable

from . import metrics as mt
from . import sector as sec
from . import statements as st
from . import valuation as vl

# (metric, pass threshold, partial threshold, direction) ; direction 1 means higher is better
Criterion = tuple[str, float, float, int]

QUALITY: dict[str, list[Criterion]] = {
    "default": [
        ("roe", 15, 10, 1), ("roce", 15, 10, 1), ("operating_margin", 15, 8, 1),
        ("cash_conversion_3y", 0.9, 0.7, 1), ("debt_to_equity", 0.5, 1.0, -1),
        ("interest_coverage", 6, 3, 1), ("accruals_ratio", 3, 8, -1),
        ("exceptional_share", 10, 25, -1), ("share_dilution", 1, 3, -1),
        ("promoter_pledge_pct", 1, 10, -1),
    ],
    sec.BANK: [
        ("roa", 1.3, 0.9, 1), ("roe", 14, 10, 1), ("nim_proxy", 3.2, 2.6, 1),
        ("credit_cost", 0.8, 1.5, -1), ("loan_to_deposit", 92, 100, -1),
        ("gnpa_pct", 2.5, 5, -1), ("nnpa_pct", 0.8, 2, -1), ("car_pct", 16, 13, 1),
        ("casa_pct", 38, 30, 1), ("pcr_pct", 70, 60, 1), ("share_dilution", 2, 5, -1),
    ],
    sec.NBFC: [
        ("roa", 2.2, 1.4, 1), ("roe", 15, 11, 1), ("asset_to_equity", 6, 8, -1),
        ("credit_cost", 1.5, 2.5, -1), ("gnpa_pct", 3, 5, -1), ("car_pct", 18, 15, 1),
        ("share_dilution", 3, 8, -1), ("promoter_pledge_pct", 1, 10, -1),
    ],
    sec.INSURANCE: [("roe", 14, 10, 1), ("share_dilution", 2, 5, -1)],
    sec.CAPITAL_MARKETS: [("roe", 20, 14, 1), ("net_margin", 25, 15, 1), ("share_dilution", 2, 5, -1)],
}
GROWTH: dict[str, list[Criterion]] = {
    "default": [
        ("revenue_cagr", 12, 7, 1), ("net_income_cagr", 12, 7, 1), ("revenue_growth", 10, 5, 1),
        ("net_income_growth", 10, 3, 1), ("quarterly_revenue_growth_yoy", 10, 5, 1),
        ("quarterly_net_income_growth_yoy", 10, 3, 1), ("earnings_acceleration", 0, -10, 1),
    ],
    sec.BANK: [("credit_growth", 14, 9, 1), ("deposit_growth", 13, 8, 1), ("net_income_cagr", 14, 8, 1),
               ("net_income_growth", 12, 5, 1)],
    sec.NBFC: [("credit_growth", 18, 12, 1), ("net_income_cagr", 15, 9, 1), ("net_income_growth", 15, 5, 1)],
}


@dataclass
class Score:
    name: str
    score: float | None
    completeness: float
    items: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"name": self.name, "score": self.score, "completeness": self.completeness,
                "criteria_available": sum(1 for i in self.items if i["result"] != "missing"),
                "criteria_total": len(self.items), "items": self.items,
                "method": "share of available criteria met, partial = half; heuristic thresholds, "
                          "not fitted to returns"}


def scorecard(name: str, values: Callable[[str], float | None], criteria: list[Criterion]) -> Score:
    items, earned, avail = [], 0.0, 0
    for metric, good, ok, direction in criteria:
        v = values(metric)
        if v is None:
            items.append({"metric": metric, "value": None, "result": "missing"})
            continue
        avail += 1
        if (v >= good) if direction > 0 else (v <= good):
            res, pts = "pass", 1.0
        elif (v >= ok) if direction > 0 else (v <= ok):
            res, pts = "partial", 0.5
        else:
            res, pts = "fail", 0.0
        earned += pts
        items.append({"metric": metric, "value": round(v, 4), "pass_at": good, "partial_at": ok,
                      "higher_is_better": direction > 0, "result": res})
    score = round(earned / avail * 100.0, 1) if avail else None
    return Score(name, score, round(avail / len(criteria), 2) if criteria else 0.0, items)


def red_flags(fin: st.Financials, ms: mt.MetricSet, family: str) -> list[dict]:
    flags = []

    def flag(code: str, severity: str, text: str) -> None:
        flags.append({"code": code, "severity": severity, "detail": text})

    cur = fin.latest_annual()
    if cur is not None:
        if cur.get("equity") is not None and cur.get("equity") <= 0:
            flag("negative_equity", "high", "shareholders' equity is zero or negative")
        if cur.get("net_income") is not None and cur.get("net_income") < 0:
            flag("loss_making", "high", f"net loss in {cur.label}")
    losses = sum(1 for p in fin.annual[-3:] if (p.get("net_income") or 0) < 0)
    if losses >= 2:
        flag("repeated_losses", "high", f"losses in {losses} of the last {min(3, len(fin.annual))} years")
    if family not in sec.FINANCIALS:
        # Negative operating cash with profits is often working capital being
        # built (infrastructure, realty); with losses it is a business burning cash.
        neg_ocf = sum(1 for p in fin.annual[-3:] if (p.get("operating_cash_flow") or 0) < 0)
        if neg_ocf >= 2:
            burning = losses >= 1
            flag("negative_operating_cash", "high" if burning else "medium",
                 f"negative operating cash flow in {neg_ocf} recent years"
                 + ("" if burning else " while profitable (working capital build or a financing arm "
                                       "in consolidated figures)"))
        de = ms.get("debt_to_equity")
        if de is not None and de > 2:
            flag("high_leverage", "high", f"debt to equity {de:.2f}x")
        ic = ms.get("interest_coverage")
        if ic is not None and ic < 1.5:
            flag("weak_interest_cover", "high", f"interest coverage {ic:.2f}x")
        cc = ms.get("cash_conversion_3y")
        if cc is not None and cc < 0.5:
            flag("poor_cash_conversion", "medium", f"3-year OCF/net income {cc:.2f}x")
    dil = ms.get("share_dilution")
    if dil is not None and dil > 10:
        flag("heavy_dilution", "medium", f"shares outstanding up {dil:.1f}% in a year")
    exc = ms.get("exceptional_share")
    if exc is not None and abs(exc) > 25:
        flag("exceptional_items", "medium", f"exceptional items are {exc:.0f}% of profit before tax")
    pledge = ms.get("promoter_pledge_pct")
    if pledge is not None and pledge > 20:
        flag("promoter_pledge", "high", f"{pledge:.1f}% of promoter shares pledged")
    if family == sec.BANK:
        gnpa = ms.get("gnpa_pct")
        if gnpa is not None and gnpa > 6:
            flag("asset_quality", "high", f"GNPA {gnpa:.2f}%")
        car = ms.get("car_pct")
        if car is not None and car < 12:
            flag("capital_adequacy", "high", f"CAR {car:.1f}%, close to the regulatory floor")
    for c in fin.conflicts:
        flag("source_conflict", "medium", f"{c.field} {c.period}: {c.values}")
    for c in st.consistency_checks(fin):
        flag("provider_inconsistency", "medium", f"{c['code']} {c['period']}: {c['detail']}")
    return flags


def data_quality(fin: st.Financials, today: dt.date) -> dict:
    cov = fin.coverage()
    latest_end = None
    if fin.quarterly:
        latest_end = fin.quarterly[-1].end
    elif fin.annual:
        latest_end = fin.annual[-1].end
    age = (today - latest_end).days if latest_end else None
    # results arrive within 45 days of a quarter; a quarter older than ~140
    # days means at least one result has been published and not captured
    if age is None:
        freshness = "unavailable"
    elif age <= 140:
        freshness = "current"
    elif age <= 230:
        freshness = "one_quarter_behind"
    else:
        freshness = "stale"
    inconsistencies = st.consistency_checks(fin)
    grade = "good"
    if cov["annual_periods"] < 3 or freshness == "stale" or inconsistencies:
        grade = "limited"
    if cov["annual_periods"] < 2:
        grade = "insufficient"
    return {"grade": grade, "latest_period_end": latest_end.isoformat() if latest_end else None,
            "latest_period_age_days": age, "freshness": freshness, "coverage": cov,
            "basis": fin.basis, "inconsistencies": inconsistencies,
            "notes": fin.notes + (["consolidated or standalone basis not stated by the provider"]
                                  if fin.basis == "unknown" else [])}


@dataclass
class FundamentalReport:
    symbol: str
    classification: sec.Classification
    metrics: mt.MetricSet
    valuation: vl.Valuation | None
    quality: Score
    growth: Score
    valuation_score: Score | None
    flags: list[dict]
    data_quality: dict
    peer_comparison: dict = field(default_factory=dict)
    historical: dict | None = None

    def to_dict(self) -> dict:
        return {"symbol": self.symbol, "classification": self.classification.to_dict(),
                "metrics": self.metrics.to_dict(),
                "valuation": self.valuation.to_dict() if self.valuation else None,
                "scores": {"quality": self.quality.to_dict(), "growth": self.growth.to_dict(),
                           "valuation": self.valuation_score.to_dict() if self.valuation_score else None},
                "red_flags": self.flags, "data_quality": self.data_quality,
                "peer_comparison": self.peer_comparison, "historical_valuation": self.historical}


def analyse(fin: st.Financials, price: float | None, classification: sec.Classification,
            peers: dict[str, dict[str, float | None]] | None = None,
            assumptions: vl.Assumptions | None = None,
            price_on: Callable[[dt.date], float | None] | None = None,
            today: dt.date | None = None) -> FundamentalReport:
    """peers: {symbol: {"pe": .., "pb": .., "ev_ebitda": ..}} for the same family."""
    today = today or dt.date.today()
    family = classification.family
    ms = mt.compute(fin, family)
    val = None
    peer_cmp: dict = {}
    if price is not None and price > 0:
        val = vl.multiples(fin, price, family, ms)
        val.dcf = vl.dcf(fin, val, ms, family, assumptions)
        val.reverse_dcf = vl.reverse_dcf(fin, val, family, assumptions)
        val.justified_pb = vl.justified_pb(fin, val, ms, family, assumptions)
        val.residual_income = vl.residual_income(fin, val, ms, family, assumptions)
        val.fair_value_range = vl.fair_value_range(val, family)
        if peers:
            for m in ("pe", "pb", "ev_ebitda", "ev_sales"):
                peer_cmp[m] = vl.relative(val.get(m), [p.get(m) for p in peers.values()])
            for m in ("dividend_yield", "fcf_yield", "earnings_yield"):
                peer_cmp[m] = vl.relative(val.get(m), [p.get(m) for p in peers.values()],
                                          higher_is_cheaper=True)
    hist = vl.historical_pe(fin, price_on) if price_on else None

    def value_of(name: str) -> float | None:
        return ms.get(name)

    quality = scorecard("quality", value_of, QUALITY.get(family, QUALITY["default"]))
    growth = scorecard("growth", value_of, GROWTH.get(family, GROWTH["default"]))
    vscore = None
    if val is not None:
        def vval(name: str) -> float | None:
            if name == "pe_cheapness":
                c = peer_cmp.get("pe", {})
                return c.get("cheapness_percentile") if c.get("status") == "ok" else None
            if name == "pb_cheapness":
                c = peer_cmp.get("pb", {})
                return c.get("cheapness_percentile") if c.get("status") == "ok" else None
            if name == "margin_of_safety":
                fv = val.fair_value_range
                return fv.get("margin_of_safety_at_price_pct") if fv else None
            if name == "pe_vs_own_history":
                if hist and hist.get("status") == "ok" and val.get("pe"):
                    return (val.get("pe") / hist["median"] - 1) * 100.0
                return None
            return val.get(name)
        crit: list[Criterion] = [("pe_cheapness", 60, 40, 1), ("margin_of_safety", 15, 0, 1),
                                 ("pe_vs_own_history", -10, 10, -1)]
        if family in sec.FINANCIALS:
            crit += [("pb_cheapness", 60, 40, 1)]
        else:
            crit += [("peg", 1.2, 2.0, -1), ("fcf_yield", 4, 2, 1), ("ev_ebitda", 12, 20, -1)]
        vscore = scorecard("valuation", vval, crit)
    return FundamentalReport(
        symbol=fin.symbol, classification=classification, metrics=ms, valuation=val,
        quality=quality, growth=growth, valuation_score=vscore, flags=red_flags(fin, ms, family),
        data_quality=data_quality(fin, today), peer_comparison=peer_cmp, historical=hist)
