"""Valuation: multiples, relative valuation, DCF, reverse DCF, justified P/B.

Three kinds of number appear in a valuation and they are never blurred:

    reported     from the provider or a manual import (shares, net income)
    calculated   arithmetic on reported numbers (P/E, EV/EBITDA)
    assumption   a choice an analyst made (discount rate, growth, terminal
                 growth). Every DCF output lists its assumptions, and every
                 assumption is a parameter with a documented default.

Outputs are ranges. A DCF returns bear, base and bull values and a
sensitivity grid, never a single fair value presented as fact.

Default assumptions (all overridable through Assumptions):

    risk-free rate        7.0%   approximate Indian 10-year government bond
                                 yield; not fetched, since no verified free
                                 source exists. Update it in settings.
    equity risk premium   5.5%   a commonly used range for India is 5 to 8%
    terminal growth       5.0%   nominal, below long-run nominal GDP growth
    explicit horizon      10 y   five years at the stage-one rate, five
                                 fading linearly to terminal growth

The DCF discounts free cash flow (operating cash flow plus capex). Under
Ind AS 7 a non-financial company may classify interest paid as financing,
so this is treated as approximately free cash flow to the firm, discounted
at a WACC, with net debt subtracted. That approximation is stated in the
output. Lenders are valued on residual income (and a justified price-to-book) instead, because
their cash flows are not separable from financing.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field

from . import metrics as mt
from . import sector as sec
from . import statements as st


@dataclass
class Assumptions:
    risk_free: float = 0.07
    equity_risk_premium: float = 0.055
    beta: float = 1.0
    pre_tax_cost_of_debt: float = 0.09
    terminal_growth: float = 0.05
    stage_one_years: int = 5
    fade_years: int = 5
    max_stage_one_growth: float = 0.25
    scenario_growth_spread: float = 0.05
    scenario_rate_spread: float = 0.01

    @property
    def cost_of_equity(self) -> float:
        return self.risk_free + self.beta * self.equity_risk_premium

    def to_dict(self) -> dict:
        d = asdict(self)
        d["cost_of_equity"] = self.cost_of_equity
        return d


@dataclass
class Multiple:
    name: str
    value: float | None
    method: str
    status: str = "ok"     # ok | not_applicable | not_meaningful | unavailable
    reason: str = ""

    def to_dict(self) -> dict:
        return {"value": self.value, "method": self.method, "status": self.status, "reason": self.reason}


@dataclass
class Valuation:
    price: float
    market_cap: float | None
    shares: float | None
    enterprise_value: float | None
    multiples: dict[str, Multiple] = field(default_factory=dict)
    dcf: dict | None = None
    reverse_dcf: dict | None = None
    justified_pb: dict | None = None
    residual_income: dict | None = None
    fair_value_range: dict | None = None
    notes: list[str] = field(default_factory=list)

    def get(self, name: str) -> float | None:
        m = self.multiples.get(name)
        return m.value if m and m.status == "ok" else None

    def to_dict(self) -> dict:
        return {"price": self.price, "market_cap": self.market_cap, "shares": self.shares,
                "enterprise_value": self.enterprise_value,
                "multiples": {k: v.to_dict() for k, v in self.multiples.items()},
                "dcf": self.dcf, "reverse_dcf": self.reverse_dcf, "justified_pb": self.justified_pb,
                "residual_income": self.residual_income,
                "fair_value_range": self.fair_value_range, "notes": self.notes}


def _shares(fin: st.Financials) -> tuple[float | None, str]:
    for p, label in ((fin.ttm, "TTM balance"),
                     (fin.quarterly[-1] if fin.quarterly else None, "latest quarter"),
                     (fin.latest_annual(), "latest annual")):
        if p is not None and p.get("shares_outstanding"):
            return p.get("shares_outstanding"), f"shares outstanding, {label} ({p.end.isoformat()})"
    return None, "shares outstanding not available"


def _flow(fin: st.Financials, name: str) -> tuple[float | None, str]:
    if fin.ttm is not None and fin.ttm.get(name) is not None:
        return fin.ttm.get(name), f"TTM to {fin.ttm.end.isoformat()}"
    a = fin.latest_annual()
    if a is not None and a.get(name) is not None:
        return a.get(name), a.label
    return None, ""


def _balance(fin: st.Financials, name: str) -> tuple[float | None, str]:
    for p in ([fin.quarterly[-1]] if fin.quarterly else []) + ([fin.latest_annual()] if fin.annual else []):
        if p.get(name) is not None:
            return p.get(name), p.end.isoformat()
    return None, ""


def multiples(fin: st.Financials, price: float, family: str, ms: mt.MetricSet | None = None) -> Valuation:
    shares, sh_note = _shares(fin)
    mcap = price * shares if shares else None
    v = Valuation(price=price, market_cap=mcap, shares=shares, enterprise_value=None)
    v.notes.append(sh_note)
    if mcap is None:
        v.notes.append("market capitalisation cannot be computed without shares outstanding; "
                       "no multiple is reported")
        return v
    lender = family in sec.LENDERS
    financial = family in sec.FINANCIALS

    ni, ni_p = _flow(fin, "net_income")
    if ni is None:
        v.multiples["pe"] = Multiple("pe", None, "", "unavailable", "net income missing")
    elif ni <= 0:
        v.multiples["pe"] = Multiple("pe", None, "", "not_meaningful", "net income is not positive")
    else:
        v.multiples["pe"] = Multiple("pe", mcap / ni, f"market cap / net income ({ni_p})")
        v.multiples["earnings_yield"] = Multiple("earnings_yield", ni / mcap * 100.0,
                                                 f"net income ({ni_p}) / market cap, %")
    fwd = fin.supplementary.get("forward_eps")
    if fwd and fwd.value > 0:
        v.multiples["forward_pe"] = Multiple("forward_pe", price / fwd.value,
                                             f"price / forward EPS from {fwd.source} ({fwd.as_of})")
    else:
        v.multiples["forward_pe"] = Multiple("forward_pe", None, "", "unavailable",
                                             "no verified forward estimate imported")
    eq, eq_p = _balance(fin, "equity")
    if eq and eq > 0:
        v.multiples["pb"] = Multiple("pb", mcap / eq, f"market cap / equity ({eq_p})")
    else:
        v.multiples["pb"] = Multiple("pb", None, "", "unavailable", "positive equity missing")

    if not financial:
        debt, _ = _balance(fin, "total_debt")
        cash, _ = _balance(fin, "cash_and_investments")
        if cash is None:
            cash, _ = _balance(fin, "cash")
        mi, _ = _balance(fin, "minority_interest")
        if debt is not None and cash is not None:
            ev = mcap + debt - cash + (mi or 0.0)
            v.enterprise_value = ev
            ebitda, e_p = _flow(fin, "ebitda")
            if ebitda and ebitda > 0:
                v.multiples["ev_ebitda"] = Multiple("ev_ebitda", ev / ebitda, f"EV / EBITDA ({e_p})")
            else:
                v.multiples["ev_ebitda"] = Multiple("ev_ebitda", None, "", "not_meaningful",
                                                    "EBITDA missing or not positive")
            rev, r_p = _flow(fin, "revenue")
            if rev and rev > 0:
                v.multiples["ev_sales"] = Multiple("ev_sales", ev / rev, f"EV / revenue ({r_p})")
        else:
            v.notes.append("enterprise value needs debt and cash; not computed")
        fcf, f_p = _flow(fin, "free_cash_flow")
        if fcf is not None:
            v.multiples["fcf_yield"] = Multiple("fcf_yield", fcf / mcap * 100.0,
                                                f"free cash flow ({f_p}) / market cap, %")
    else:
        for name in ("ev_ebitda", "ev_sales", "fcf_yield"):
            v.multiples[name] = Multiple(name, None, "", "not_applicable",
                                         "enterprise value is not meaningful for a financial company")

    div, d_p = _flow(fin, "dividends_paid")
    if div is not None:
        v.multiples["dividend_yield"] = Multiple("dividend_yield", -div / mcap * 100.0,
                                                 f"dividends paid ({d_p}) / market cap, %")
    pe = v.get("pe")
    eps_g = ms.get("eps_cagr") if ms else None
    src = "EPS CAGR"
    if eps_g is None and ms:
        eps_g, src = ms.get("net_income_cagr"), "net income CAGR"
    if pe is not None and eps_g is not None and eps_g > 0:
        v.multiples["peg"] = Multiple("peg", pe / eps_g, f"P/E / {src} (percent)")
    else:
        v.multiples["peg"] = Multiple("peg", None, "", "not_meaningful",
                                      "needs a positive P/E and positive multi-year earnings growth")
    if lender:
        v.notes.append("lenders are valued on P/B and justified P/B, not EV multiples")
    return v


# --------------------------------------------------------------------- DCF

def wacc(fin: st.Financials, a: Assumptions, market_cap: float) -> tuple[float, str]:
    debt, _ = _balance(fin, "total_debt")
    debt = max(debt or 0.0, 0.0)
    total = market_cap + debt
    if total <= 0:
        return a.cost_of_equity, "cost of equity (no capital structure available)"
    p = fin.latest_annual()
    rate, _ = mt.tax_rate(p) if p else (mt.DEFAULT_TAX_RATE, "")
    w = market_cap / total * a.cost_of_equity + debt / total * a.pre_tax_cost_of_debt * (1 - rate)
    return w, (f"market-weighted: equity {market_cap / total:.0%} at {a.cost_of_equity:.1%}, "
               f"debt {debt / total:.0%} at {a.pre_tax_cost_of_debt:.1%} pre-tax")


def dcf_value(fcf0: float, g1: float, r: float, gt: float, n1: int = 5, n2: int = 5) -> float:
    """Present value of a two-stage-with-fade FCF stream plus a Gordon terminal value."""
    if r <= gt:
        raise ValueError("discount rate must exceed terminal growth")
    pv, cf = 0.0, fcf0
    for t in range(1, n1 + n2 + 1):
        g = g1 if t <= n1 else g1 + (gt - g1) * (t - n1) / n2
        cf *= (1 + g)
        pv += cf / (1 + r) ** t
    tv = cf * (1 + gt) / (r - gt)
    return pv + tv / (1 + r) ** (n1 + n2)


def _normalised_fcf(fin: st.Financials) -> tuple[float | None, str]:
    vals = [(p.label, p.get("free_cash_flow")) for p in fin.annual[-3:] if p.get("free_cash_flow") is not None]
    ttm = fin.ttm.get("free_cash_flow") if fin.ttm else None
    if len(vals) >= 2:
        avg = sum(v for _l, v in vals) / len(vals)
        return avg, f"average free cash flow of {', '.join(lbl for lbl, _ in vals)}"
    if ttm is not None:
        return ttm, "TTM free cash flow (fewer than two annual periods)"
    if vals:
        return vals[0][1], f"free cash flow {vals[0][0]}"
    return None, "free cash flow unavailable"


def dcf(fin: st.Financials, val: Valuation, ms: mt.MetricSet, family: str,
        a: Assumptions | None = None) -> dict:
    a = a or Assumptions()
    if family in sec.FINANCIALS:
        return {"status": "not_applicable", "reason": "cash flows of financial companies are not "
                                                      "separable from financing; see justified P/B"}
    if val.market_cap is None or val.shares is None:
        return {"status": "unavailable", "reason": "market cap or shares missing"}
    fcf0, fcf_note = _normalised_fcf(fin)
    if fcf0 is None:
        return {"status": "unavailable", "reason": fcf_note}
    if fcf0 <= 0:
        return {"status": "not_meaningful",
                "reason": f"normalised free cash flow is not positive ({fcf_note}); a DCF would "
                          "require inventing a turnaround"}
    debt, _ = _balance(fin, "total_debt")
    cash, _ = _balance(fin, "cash_and_investments")
    if cash is None:
        cash, _ = _balance(fin, "cash")
    net_debt = (debt or 0.0) - (cash or 0.0)
    r, r_note = wacc(fin, a, val.market_cap)

    hist = ms.get("revenue_cagr")
    hist_src = "revenue CAGR"
    if hist is None:
        hist, hist_src = ms.get("revenue_growth"), "latest revenue growth"
    if hist is None:
        base_g, g_note = 0.08, "no growth history; 8% placeholder assumption"
    else:
        base_g = min(max(hist / 100.0, 0.0), a.max_stage_one_growth)
        g_note = f"historical {hist_src} {hist:.1f}%, bounded to [0%, {a.max_stage_one_growth:.0%}]"

    def per_share(g: float, rate: float, gt: float) -> float:
        ev = dcf_value(fcf0, g, rate, gt, a.stage_one_years, a.fade_years)
        return (ev - net_debt) / val.shares

    scen = {
        "bear": {"growth": max(base_g - a.scenario_growth_spread, 0.0),
                 "discount_rate": r + a.scenario_rate_spread, "terminal_growth": a.terminal_growth - 0.01},
        "base": {"growth": base_g, "discount_rate": r, "terminal_growth": a.terminal_growth},
        "bull": {"growth": min(base_g + a.scenario_growth_spread, a.max_stage_one_growth + 0.05),
                 "discount_rate": max(r - a.scenario_rate_spread, a.terminal_growth + 0.02),
                 "terminal_growth": a.terminal_growth},
    }
    for s in scen.values():
        s["value_per_share"] = per_share(s["growth"], s["discount_rate"], s["terminal_growth"])
        s["upside_pct"] = (s["value_per_share"] / val.price - 1.0) * 100.0
    grid_r = [round(r + d, 4) for d in (-0.02, -0.01, 0.0, 0.01, 0.02)]
    grid_g = [round(max(base_g + d, -0.05), 4) for d in (-0.06, -0.03, 0.0, 0.03, 0.06)]
    grid = [[(per_share(g, rr, a.terminal_growth) if rr > a.terminal_growth else None) for g in grid_g]
            for rr in grid_r]
    return {
        "status": "ok",
        "method": "two-stage FCF DCF with linear fade; FCF treated as approximately FCFF (Ind AS 7 "
                  "interest classification), discounted at WACC, net debt subtracted",
        "base_fcf": fcf0, "base_fcf_basis": fcf_note,
        "net_debt": net_debt,
        "discount_rate": r, "discount_rate_basis": r_note,
        "growth_basis": g_note,
        "scenarios": scen,
        "sensitivity": {"discount_rates": grid_r, "growth_rates": grid_g, "value_per_share": grid},
        "assumptions": a.to_dict(),
        "labels": {"base_fcf": "reported/derived", "net_debt": "reported",
                   "discount_rate": "assumption", "growth": "assumption", "terminal_growth": "assumption"},
    }


def reverse_dcf(fin: st.Financials, val: Valuation, family: str, a: Assumptions | None = None) -> dict:
    """The stage-one growth the current price implies, at the base discount rate."""
    a = a or Assumptions()
    if family in sec.FINANCIALS:
        return {"status": "not_applicable", "reason": "see justified P/B"}
    if val.market_cap is None or val.shares is None:
        return {"status": "unavailable", "reason": "market cap missing"}
    fcf0, note = _normalised_fcf(fin)
    if fcf0 is None or fcf0 <= 0:
        return {"status": "not_meaningful", "reason": "normalised free cash flow not positive"}
    debt, _ = _balance(fin, "total_debt")
    cash, _ = _balance(fin, "cash_and_investments")
    if cash is None:
        cash, _ = _balance(fin, "cash")
    target_ev = val.market_cap + (debt or 0.0) - (cash or 0.0)
    r, r_note = wacc(fin, a, val.market_cap)
    from scipy.optimize import brentq

    def f(g: float) -> float:
        return dcf_value(fcf0, g, r, a.terminal_growth, a.stage_one_years, a.fade_years) - target_ev

    lo, hi = -0.30, 0.80
    if f(lo) > 0:
        return {"status": "ok", "implied_growth": None, "bound": "below",
                "reason": "the price implies FCF decline steeper than -30% a year", "discount_rate": r}
    if f(hi) < 0:
        return {"status": "ok", "implied_growth": None, "bound": "above",
                "reason": "the price implies growth above 80% a year for five years", "discount_rate": r}
    g = brentq(f, lo, hi, xtol=1e-6)
    return {"status": "ok", "implied_growth": g, "discount_rate": r, "discount_rate_basis": r_note,
            "base_fcf_basis": note,
            "method": f"solve stage-one FCF growth (then {a.fade_years}-year fade to "
                      f"{a.terminal_growth:.0%}) that equates DCF EV with the market EV"}


def justified_pb(fin: st.Financials, val: Valuation, ms: mt.MetricSet, family: str,
                 a: Assumptions | None = None) -> dict:
    """(ROE - g) / (CoE - g) for lenders and insurers, with an ROE range."""
    a = a or Assumptions()
    if family not in sec.FINANCIALS:
        return {"status": "not_applicable", "reason": "used for financial companies"}
    roes = []
    for i in range(min(3, len(fin.annual))):
        p = fin.annual[-1 - i]
        q = fin.annual[-2 - i] if len(fin.annual) > i + 1 else None
        eq, _ = mt._avg(p.get("equity"), q.get("equity") if q else None)
        if p.get("net_income") is not None and eq and eq > 0:
            roes.append(p.get("net_income") / eq)
    if not roes:
        return {"status": "unavailable", "reason": "ROE history not computable"}
    roe = sum(roes) / len(roes)
    payout = (ms.get("dividend_payout") or 0.0) / 100.0
    coe = a.cost_of_equity
    # A perpetual growth rate near the cost of equity makes this formula
    # explode, so g is held at least 3 points below it and at most 10%.
    g = min(max(roe * (1 - min(max(payout, 0.0), 1.0)), 0.0), 0.10, coe - 0.03)
    eq, eq_p = _balance(fin, "equity")
    if not eq or not val.shares:
        return {"status": "unavailable", "reason": "equity or shares missing"}
    bvps = eq / val.shares
    out = {}
    for name, droe, dcoe in (("bear", -0.03, 0.01), ("base", 0.0, 0.0), ("bull", 0.02, -0.01)):
        r_, c_ = roe + droe, coe + dcoe
        g_ = min(g, c_ - 0.03)
        pb = max((r_ - g_) / (c_ - g_), 0.0)
        out[name] = {"roe": r_, "cost_of_equity": c_, "growth": g_, "justified_pb": pb,
                     "value_per_share": pb * bvps, "upside_pct": (pb * bvps / val.price - 1) * 100.0}
    return {"status": "ok", "sustainable_roe": roe, "roe_basis": f"average ROE of last {len(roes)} years",
            "growth": g, "growth_basis": "ROE x retention, capped at 10% and at cost of equity - 3pp", "book_value_per_share": bvps,
            "book_value_date": eq_p, "scenarios": out,
            "method": "justified P/B = (ROE - g) / (cost of equity - g)",
            "assumptions": a.to_dict()}


def residual_income(fin: st.Financials, val: Valuation, ms: mt.MetricSet, family: str,
                    a: Assumptions | None = None, years: int = 10) -> dict:
    """Residual income valuation for lenders and insurers.

    value = book value + PV of (ROE - cost of equity) x opening book value,
    with ROE fading linearly from its recent average to a terminal level over
    `years`, book value growing by retained earnings, and a terminal value on
    the final year's residual income. Scenarios move the starting ROE, the
    cost of equity and the terminal ROE spread.
    """
    a = a or Assumptions()
    if family not in sec.FINANCIALS:
        return {"status": "not_applicable", "reason": "used for financial companies"}
    roes = []
    for i in range(min(3, len(fin.annual))):
        p = fin.annual[-1 - i]
        q = fin.annual[-2 - i] if len(fin.annual) > i + 1 else None
        eq, _ = mt._avg(p.get("equity"), q.get("equity") if q else None)
        if p.get("net_income") is not None and eq and eq > 0:
            roes.append(p.get("net_income") / eq)
    eq0, eq_p = _balance(fin, "equity")
    if not roes or not eq0 or eq0 <= 0 or not val.shares:
        return {"status": "unavailable", "reason": "ROE history, positive equity or shares missing"}
    roe0 = sum(roes) / len(roes)
    payout = min(max((ms.get("dividend_payout") or 30.0) / 100.0, 0.0), 0.9)
    coe0 = a.cost_of_equity
    bvps0 = eq0 / val.shares

    def run(roe_start: float, coe: float, roe_end: float) -> float:
        bv, pv, ri = bvps0, 0.0, 0.0
        for t in range(1, years + 1):
            roe_t = roe_start + (roe_end - roe_start) * t / years
            ri = (roe_t - coe) * bv
            pv += ri / (1 + coe) ** t
            bv += roe_t * bv * (1 - payout)
        gt = min(roe_end * (1 - payout), a.terminal_growth, coe - 0.03)
        tv = ri * (1 + gt) / (coe - gt) if ri > 0 else 0.0
        return bvps0 + pv + tv / (1 + coe) ** years

    scen = {}
    for name, d_roe, d_coe, spread in (("bear", -0.03, 0.01, 0.0), ("base", 0.0, 0.0, 0.02),
                                       ("bull", 0.02, -0.01, 0.04)):
        coe = coe0 + d_coe
        start = roe0 + d_roe
        v = run(start, coe, coe + spread)
        scen[name] = {"starting_roe": start, "cost_of_equity": coe, "terminal_roe": coe + spread,
                      "value_per_share": v, "upside_pct": (v / val.price - 1.0) * 100.0}
    return {"status": "ok", "method": f"residual income, ROE fading over {years} years to cost of "
                                      "equity plus a scenario spread",
            "recent_roe": roe0, "roe_basis": f"average ROE of last {len(roes)} years",
            "payout": payout, "book_value_per_share": bvps0, "book_value_date": eq_p,
            "scenarios": scen, "assumptions": a.to_dict(),
            "labels": {"book_value": "reported", "recent_roe": "calculated",
                       "cost_of_equity": "assumption", "terminal_roe": "assumption"}}


def relative(value: float | None, peers: list[float], higher_is_cheaper: bool = False) -> dict:
    """Where a multiple sits among peers.

    cheapness_percentile is the share of peers that are more expensive: 100
    means cheaper than every peer, 0 means dearer than every peer. For P/E,
    P/B and EV multiples lower is cheaper; for yields, pass higher_is_cheaper.
    """
    clean = sorted(x for x in peers if x is not None and math.isfinite(x))
    if value is None or len(clean) < 3:
        return {"status": "unavailable", "reason": "fewer than three peers with this multiple",
                "peers": len(clean)}
    dearer = sum(1 for x in clean if (x < value if higher_is_cheaper else x > value))
    n = len(clean)
    median = clean[n // 2] if n % 2 else (clean[n // 2 - 1] + clean[n // 2]) / 2
    return {"status": "ok", "value": value, "peer_median": median, "peers": n,
            "cheapness_percentile": dearer / n * 100.0,
            "premium_to_median_pct": (value / median - 1.0) * 100.0 if median else None}


def historical_pe(fin: st.Financials, price_on) -> dict:
    """P/E at each annual period, using the price on the date results were public.

    price_on(date) -> float | None is supplied by the caller (from the price store).
    """
    points = []
    for p in fin.annual:
        ni, sh = p.get("net_income"), p.get("shares_outstanding")
        if not ni or ni <= 0 or not sh:
            continue
        px = price_on(p.available_from)
        if px:
            points.append({"period": p.label, "date": p.available_from.isoformat(), "pe": px * sh / ni})
    if len(points) < 2:
        return {"status": "unavailable", "reason": "fewer than two annual periods with price and earnings",
                "points": points}
    vals = sorted(x["pe"] for x in points)
    return {"status": "ok", "points": points, "median": vals[len(vals) // 2], "min": vals[0], "max": vals[-1],
            "note": "uses estimated results-publication dates (period end + SEBI deadline)"}


def fair_value_range(val: Valuation, family: str) -> dict | None:
    """Combine the model outputs into one low/base/high range, labelled by source."""
    src = val.residual_income if family in sec.FINANCIALS else val.dcf
    if not src or src.get("status") != "ok":
        return None
    sc = src["scenarios"]
    lo, base, hi = (sc["bear"]["value_per_share"], sc["base"]["value_per_share"], sc["bull"]["value_per_share"])
    return {"low": lo, "base": base, "high": hi,
            "method": "residual income scenarios" if family in sec.FINANCIALS else "DCF scenarios",
            "price": val.price, "base_upside_pct": (base / val.price - 1.0) * 100.0,
            "margin_of_safety_at_price_pct": (1 - val.price / base) * 100.0 if base > 0 else None,
            "uncertainty": "wide" if lo > 0 and hi / max(lo, 1e-9) > 2.0 else "moderate",
            "note": "model outputs under stated assumptions; not a price target"}
