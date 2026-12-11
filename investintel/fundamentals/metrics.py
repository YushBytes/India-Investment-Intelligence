"""Financial metrics, each one labelled with how it was computed.

Every metric is either a value with its method and period, or absent with a
reason. Three kinds of absence are kept apart because they mean different
things to a reader:

    not_applicable   the ratio is meaningless for this business (a bank's
                     current ratio, a lender's EV/EBITDA)
    unavailable      the inputs are not in the data
    not_meaningful   the inputs exist but the ratio would mislead (a P/E on
                     a loss, a growth rate from a negative base)

Lenders are measured on lender ratios. A bank is not given an interest
coverage or a debt-to-equity, because deposits and borrowings are its raw
material rather than its leverage in the industrial sense.

Assumption used and stated: where a company's effective tax rate cannot be
computed (loss, missing tax line, or a rate outside 0 to 50 percent), the
Indian base corporate rate under section 115BAA including surcharge and cess,
25.17 percent, is used, and the metric says so.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import sector as sec
from . import statements as st

DEFAULT_TAX_RATE = 0.2517

NOT_APPLICABLE = "not_applicable"
UNAVAILABLE = "unavailable"
NOT_MEANINGFUL = "not_meaningful"


@dataclass
class Metric:
    name: str
    value: float
    unit: str
    period: str
    method: str
    kind: str = "calculated"  # calculated | reported | manual

    def to_dict(self) -> dict:
        return {"value": self.value, "unit": self.unit, "period": self.period,
                "method": self.method, "kind": self.kind}


@dataclass
class Absent:
    name: str
    status: str
    reason: str

    def to_dict(self) -> dict:
        return {"status": self.status, "reason": self.reason}


@dataclass
class MetricSet:
    family: str
    values: dict[str, Metric] = field(default_factory=dict)
    absent: dict[str, Absent] = field(default_factory=dict)

    def get(self, name: str) -> float | None:
        m = self.values.get(name)
        return None if m is None else m.value

    def add(self, m: Metric) -> None:
        self.values[m.name] = m
        self.absent.pop(m.name, None)

    def miss(self, name: str, status: str, reason: str) -> None:
        if name not in self.values:
            self.absent[name] = Absent(name, status, reason)

    def to_dict(self) -> dict:
        return {"family": self.family,
                "values": {k: v.to_dict() for k, v in sorted(self.values.items())},
                "absent": {k: v.to_dict() for k, v in sorted(self.absent.items())}}


def _avg(a: float | None, b: float | None) -> tuple[float | None, str]:
    if a is not None and b is not None:
        return (a + b) / 2.0, "average of opening and closing balance"
    if a is not None:
        return a, "closing balance (no opening balance available)"
    return None, ""


def growth(cur: float | None, prev: float | None) -> float | None:
    """Percent growth. None from a zero or negative base, which would mislead."""
    if cur is None or prev is None or prev <= 0:
        return None
    return (cur / prev - 1.0) * 100.0


def cagr(end: float | None, start: float | None, years: float) -> float | None:
    if end is None or start is None or start <= 0 or end <= 0 or years <= 0:
        return None
    return ((end / start) ** (1.0 / years) - 1.0) * 100.0


def tax_rate(p: st.Period) -> tuple[float, str]:
    tax, pbt = p.get("tax_provision"), p.get("pretax_income")
    if tax is not None and pbt and pbt > 0:
        r = tax / pbt
        if 0.0 <= r <= 0.5:
            return r, "effective tax rate from the period"
    return DEFAULT_TAX_RATE, "assumed 25.17% (section 115BAA base rate); effective rate not computable"


def compute(fin: st.Financials, family: str) -> MetricSet:
    ms = MetricSet(family=family)
    ann = fin.annual
    cur = fin.latest_annual()
    prev = fin.previous_annual()
    lender = family in sec.LENDERS
    financial = family in sec.FINANCIALS
    if cur is None:
        for name in ("revenue_growth", "roe", "net_margin"):
            ms.miss(name, UNAVAILABLE, "no annual statements available")
        _supplementary(fin, ms)
        return ms
    lbl = cur.label

    # ---------------------------------------------------------- growth
    for name, item in (("revenue_growth", "revenue"), ("net_income_growth", "net_income"),
                       ("eps_growth", "diluted_eps")):
        if prev is None:
            ms.miss(name, UNAVAILABLE, "fewer than two annual periods")
            continue
        g = growth(cur.get(item), prev.get(item))
        if g is None:
            status = UNAVAILABLE if cur.get(item) is None or prev.get(item) is None else NOT_MEANINGFUL
            ms.miss(name, status, f"{item} missing, or previous {item} zero or negative")
        else:
            ms.add(Metric(name, g, "%", f"{lbl} vs {prev.label}", f"year-on-year change in {item}"))
    for name, item in (("revenue_cagr", "revenue"), ("net_income_cagr", "net_income"),
                       ("eps_cagr", "diluted_eps")):
        if len(ann) < 3:
            ms.miss(name, UNAVAILABLE, "fewer than three annual periods")
            continue
        first = ann[0] if len(ann) <= 4 else ann[-4]
        years = round((cur.end - first.end).days / 365.25, 2)
        c = cagr(cur.get(item), first.get(item), years)
        if c is None:
            ms.miss(name, NOT_MEANINGFUL, f"{item} missing or non-positive at an end point")
        else:
            ms.add(Metric(name, c, "%", f"{first.label} to {lbl} ({years:g} years)",
                          f"compound annual growth of {item}"))
    q = fin.quarterly
    if len(q) >= 5:
        latest = q[-1]
        yago = next((p for p in q if 350 <= (latest.end - p.end).days <= 380), None)
        if yago:
            for name, item in (("quarterly_revenue_growth_yoy", "revenue"),
                               ("quarterly_net_income_growth_yoy", "net_income")):
                g = growth(latest.get(item), yago.get(item))
                if g is not None:
                    ms.add(Metric(name, g, "%", f"{latest.label} vs {yago.label}",
                                  f"{item} versus the same quarter a year earlier"))
                else:
                    ms.miss(name, NOT_MEANINGFUL, f"{item} missing or base non-positive")
            # acceleration needs the prior quarter's own year-ago comparison
            if len(q) >= 6:
                prior = q[-2]
                prior_yago = next((p for p in q if 350 <= (prior.end - p.end).days <= 380), None)
                g_now = growth(latest.get("net_income"), yago.get("net_income"))
                g_then = growth(prior.get("net_income"), prior_yago.get("net_income")) if prior_yago else None
                if g_now is not None and g_then is not None:
                    ms.add(Metric("earnings_acceleration", g_now - g_then, "pp",
                                  f"{latest.label} vs {prior.label}",
                                  "change in year-on-year net income growth between consecutive quarters"))
    if "earnings_acceleration" not in ms.values:
        ms.miss("earnings_acceleration", UNAVAILABLE,
                "needs six consecutive quarters; the provider usually serves five")

    # ---------------------------------------------------- profitability
    rev = cur.get("revenue")
    ni = cur.get("net_income")
    if not lender:
        for name, item in (("gross_margin", "gross_profit"), ("operating_margin", "operating_income"),
                           ("ebitda_margin", "ebitda"), ("net_margin", "net_income")):
            v = cur.get(item)
            if v is None or not rev:
                ms.miss(name, UNAVAILABLE, f"{item} or revenue missing")
            else:
                ms.add(Metric(name, v / rev * 100.0, "%", lbl, f"{item} / revenue"))
    else:
        for name in ("gross_margin", "operating_margin", "ebitda_margin", "net_margin"):
            ms.miss(name, NOT_APPLICABLE, "revenue margins do not describe a lender's economics")

    eq_avg, eq_note = _avg(cur.get("equity"), prev.get("equity") if prev else None)
    if ni is not None and eq_avg and eq_avg > 0:
        ms.add(Metric("roe", ni / eq_avg * 100.0, "%", lbl, f"net income / equity ({eq_note})"))
    else:
        ms.miss("roe", NOT_MEANINGFUL if eq_avg and eq_avg <= 0 else UNAVAILABLE,
                "net income or equity missing, or equity not positive")
    ta_avg, ta_note = _avg(cur.get("total_assets"), prev.get("total_assets") if prev else None)
    if ni is not None and ta_avg:
        ms.add(Metric("roa", ni / ta_avg * 100.0, "%", lbl, f"net income / total assets ({ta_note})"))
    else:
        ms.miss("roa", UNAVAILABLE, "net income or total assets missing")

    rate, rate_note = tax_rate(cur)
    if not financial:
        ebit = cur.get("ebit") if cur.get("ebit") is not None else cur.get("operating_income")
        cap_employed = None
        if cur.get("total_assets") is not None and cur.get("current_liabilities") is not None:
            cap_employed = cur.get("total_assets") - cur.get("current_liabilities")
        if ebit is not None and cap_employed and cap_employed > 0:
            ms.add(Metric("roce", ebit / cap_employed * 100.0, "%", lbl,
                          "EBIT / (total assets - current liabilities), closing balances"))
        else:
            ms.miss("roce", UNAVAILABLE, "EBIT or capital employed missing")
        ic = cur.get("invested_capital")
        if ebit is not None and ic and ic > 0:
            ms.add(Metric("roic", ebit * (1 - rate) / ic * 100.0, "%", lbl,
                          f"EBIT x (1 - tax) / invested capital; tax: {rate_note}"))
        else:
            ms.miss("roic", UNAVAILABLE, "EBIT or invested capital missing")
    else:
        for name in ("roce", "roic"):
            ms.miss(name, NOT_APPLICABLE, "capital employed is not meaningful for a financial company")

    # ------------------------------------------------ leverage, liquidity
    if not financial:
        debt, equity = cur.get("total_debt"), cur.get("equity")
        if debt is not None and equity and equity > 0:
            ms.add(Metric("debt_to_equity", debt / equity, "x", lbl, "total debt / equity"))
        else:
            ms.miss("debt_to_equity", UNAVAILABLE, "debt or positive equity missing")
        ebit = cur.get("ebit") if cur.get("ebit") is not None else cur.get("operating_income")
        interest = cur.get("interest_expense")
        if ebit is not None and interest is not None:
            if interest <= 0:
                ms.miss("interest_coverage", NOT_MEANINGFUL, "no interest expense reported")
            else:
                ms.add(Metric("interest_coverage", ebit / interest, "x", lbl, "EBIT / interest expense"))
        else:
            ms.miss("interest_coverage", UNAVAILABLE, "EBIT or interest expense missing")
        ca, cl, inv = cur.get("current_assets"), cur.get("current_liabilities"), cur.get("inventory")
        if ca is not None and cl:
            ms.add(Metric("current_ratio", ca / cl, "x", lbl, "current assets / current liabilities"))
            ms.add(Metric("quick_ratio", (ca - (inv or 0.0)) / cl, "x", lbl,
                          "(current assets - inventory) / current liabilities"
                          + ("" if inv is not None else "; inventory not reported, treated as zero")))
        else:
            ms.miss("current_ratio", UNAVAILABLE, "current assets or liabilities missing")
            ms.miss("quick_ratio", UNAVAILABLE, "current assets or liabilities missing")
        ebitda = cur.get("ebitda")
        cash = cur.get("cash_and_investments") if cur.get("cash_and_investments") is not None else cur.get("cash")
        if debt is not None and cash is not None and ebitda and ebitda > 0:
            ms.add(Metric("net_debt_to_ebitda", (debt - cash) / ebitda, "x", lbl,
                          "(total debt - cash and short-term investments) / EBITDA"))
        wc = cur.get("working_capital")
        if wc is not None:
            reported = cur.figures["working_capital"].kind == st.REPORTED
            ms.add(Metric("working_capital", wc, "INR", lbl,
                          "as reported" if reported else "current assets - current liabilities",
                          "reported" if reported else "calculated"))
        rec = cur.get("receivables")
        if rec is not None and rev:
            ms.add(Metric("receivable_days", rec / rev * 365.0, "days", lbl, "receivables / revenue x 365"))
        cor = cur.get("cost_of_revenue")
        if inv is not None and cor and cor > 0:
            ms.add(Metric("inventory_days", inv / cor * 365.0, "days", lbl, "inventory / cost of revenue x 365"))
    else:
        for name in ("debt_to_equity", "interest_coverage", "current_ratio", "quick_ratio",
                     "net_debt_to_ebitda"):
            ms.miss(name, NOT_APPLICABLE, "borrowing is a financial company's raw material, not "
                                          "industrial leverage; see lender ratios")

    # ------------------------------------------------------------- cash
    ocf, capex, fcf = cur.get("operating_cash_flow"), cur.get("capex"), cur.get("free_cash_flow")
    if not lender:
        if fcf is not None:
            ms.add(Metric("free_cash_flow", fcf, "INR", lbl,
                          "reported" if cur.figures["free_cash_flow"].kind != st.DERIVED
                          else "operating cash flow + capex"))
            if rev:
                ms.add(Metric("fcf_margin", fcf / rev * 100.0, "%", lbl, "free cash flow / revenue"))
        else:
            ms.miss("free_cash_flow", UNAVAILABLE, "cash flow statement items missing")
        if ocf is not None and ni and ni > 0:
            ms.add(Metric("cash_conversion", ocf / ni, "x", lbl, "operating cash flow / net income"))
        else:
            ms.miss("cash_conversion", UNAVAILABLE if ocf is None else NOT_MEANINGFUL,
                    "operating cash flow missing or net income not positive")
        if capex is not None and rev:
            ms.add(Metric("capex_intensity", -capex / rev * 100.0, "%", lbl, "capex / revenue"))
        # multi-year cash conversion is steadier than one year's
        pairs = [(p.get("operating_cash_flow"), p.get("net_income")) for p in ann[-3:]]
        if len(pairs) >= 3 and all(o is not None and n is not None for o, n in pairs):
            tn = sum(n for _o, n in pairs)
            if tn > 0:
                ms.add(Metric("cash_conversion_3y", sum(o for o, _n in pairs) / tn, "x",
                              f"last {len(pairs)} fiscal years", "cumulative OCF / cumulative net income"))
    else:
        for name in ("free_cash_flow", "cash_conversion"):
            ms.miss(name, NOT_APPLICABLE, "a lender's operating cash flow mostly reflects loan "
                                          "book movements, not earnings quality")

    # ------------------------------------------------- shareholder returns
    div = cur.get("dividends_paid")
    if div is not None and ni and ni > 0:
        ms.add(Metric("dividend_payout", -div / ni * 100.0, "%", lbl, "dividends paid / net income"))
    else:
        ms.miss("dividend_payout", UNAVAILABLE if div is None else NOT_MEANINGFUL,
                "dividends paid missing, or net income not positive")
    sh, sh_prev = cur.get("shares_outstanding"), prev.get("shares_outstanding") if prev else None
    if sh and sh_prev:
        ms.add(Metric("share_dilution", (sh / sh_prev - 1.0) * 100.0, "%", f"{lbl} vs {prev.label}",
                      "change in shares outstanding; positive is dilution"))
    else:
        ms.miss("share_dilution", UNAVAILABLE, "shares outstanding missing for two periods")

    # ----------------------------------------------------- earnings quality
    unusual, pbt = cur.get("unusual_items"), cur.get("pretax_income")
    if ni is not None:
        if unusual is not None:
            adj = ni - unusual * (1 - rate)
            ms.add(Metric("adjusted_net_income", adj, "INR", lbl,
                          f"net income less after-tax exceptional items; tax: {rate_note}"))
            if pbt and pbt > 0:
                ms.add(Metric("exceptional_share", unusual / pbt * 100.0, "%", lbl,
                              "exceptional items / profit before tax"))
        else:
            ms.miss("adjusted_net_income", UNAVAILABLE, "exceptional items not reported separately")
    if not lender and ni is not None and ocf is not None and ta_avg:
        ms.add(Metric("accruals_ratio", (ni - ocf) / ta_avg * 100.0, "%", lbl,
                      "(net income - operating cash flow) / average total assets; high is lower quality"))

    # --------------------------------------------------- lender ratios
    if lender:
        _lender(fin, ms, cur, prev)
    _supplementary(fin, ms)
    return ms


def _lender(fin: st.Financials, ms: MetricSet, cur: st.Period, prev: st.Period | None) -> None:
    lbl = cur.label
    nii = cur.get("net_interest_income")
    ta_avg, ta_note = _avg(cur.get("total_assets"), prev.get("total_assets") if prev else None)
    if nii is not None and ta_avg:
        ms.add(Metric("nim_proxy", nii / ta_avg * 100.0, "%", lbl,
                      f"net interest income / total assets ({ta_note}). A proxy: reported NIM uses "
                      "interest-earning assets, which the data does not separate"))
    else:
        ms.miss("nim_proxy", UNAVAILABLE, "net interest income or total assets missing")
    loans = "gross_loans" if cur.get("gross_loans") is not None else "net_loans"
    if prev is not None:
        g = growth(cur.get(loans), prev.get(loans))
        if g is not None:
            ms.add(Metric("credit_growth", g, "%", f"{lbl} vs {prev.label}", f"year-on-year change in {loans}"))
        else:
            ms.miss("credit_growth", UNAVAILABLE, "loan book not reported for two periods")
        g = growth(cur.get("total_deposits"), prev.get("total_deposits"))
        if g is not None:
            ms.add(Metric("deposit_growth", g, "%", f"{lbl} vs {prev.label}", "year-on-year change in deposits"))
        elif ms.family == sec.BANK:
            ms.miss("deposit_growth", UNAVAILABLE, "deposits not reported for two periods")
    if cur.get("net_loans") and cur.get("total_deposits"):
        ms.add(Metric("loan_to_deposit", cur.get("net_loans") / cur.get("total_deposits") * 100.0,
                      "%", lbl, "net advances / deposits"))
    prov = cur.get("credit_loss_provision")
    loans_avg, l_note = _avg(cur.get(loans), prev.get(loans) if prev else None)
    if prov is not None and loans_avg:
        # The provider reports provisions as a negative (an expense). The
        # ratio is conventionally quoted as a positive cost.
        ms.add(Metric("credit_cost", abs(prov) / loans_avg * 100.0, "%", lbl,
                      f"|credit loss provisions| / {loans} ({l_note})"))
    else:
        ms.miss("credit_cost", UNAVAILABLE, "provisions or loan book missing")
    if cur.get("total_assets") and cur.get("equity"):
        ms.add(Metric("asset_to_equity", cur.get("total_assets") / cur.get("equity"), "x", lbl,
                      "total assets / equity (balance-sheet leverage)"))


def _supplementary(fin: st.Financials, ms: MetricSet) -> None:
    wanted = ["promoter_holding_pct", "promoter_pledge_pct"]
    if ms.family == sec.BANK:
        wanted += ["gnpa_pct", "nnpa_pct", "casa_pct", "car_pct", "pcr_pct"]
    elif ms.family == sec.NBFC:
        wanted += ["gnpa_pct", "nnpa_pct", "car_pct"]
    for name in wanted:
        s = fin.supplementary.get(name)
        if s:
            ms.add(Metric(name, s.value, "%", f"as of {s.as_of.isoformat()}", f"manual import: {s.source}",
                          kind="manual"))
        else:
            ms.miss(name, UNAVAILABLE, "no free programmatic source; import it manually with its source "
                                       "(NSE/BSE filings or the company's disclosures)")
