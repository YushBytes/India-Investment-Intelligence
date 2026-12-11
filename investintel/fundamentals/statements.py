"""Normalised financial statements with provenance per figure.

A company's financials are a set of periods (annual, quarterly, trailing
twelve months), each holding canonical line items. Every figure keeps the
source it came from and whether it was reported by the source or derived
here. Derived figures are computed only from reported ones, and say so.

Canonical field names are snake_case and listed in FIELDS, together with
whether the item is a flow (summed over a period, so a TTM is the sum of four
quarters) or a stock (a balance at the period end, so the TTM value is the
latest quarter's).

Indian specifics this model carries:

* The Indian fiscal year ends 31 March for almost every listed company, so a
  period labelled FY2026 ends 2026-03-31.
* SEBI LODR regulation 33 gives listed companies 45 days after a quarter and
  60 days after the fiscal year to publish results. The provider gives no
  filing dates, so `available_from` is the period end plus that deadline: a
  conservative point-in-time date for any historical use, and labelled an
  estimate.
* Consolidated and standalone statements differ. Yahoo does not say which it
  serves, so its basis is recorded as 'unknown' rather than assumed.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Iterable

FLOW = "flow"
STOCK = "stock"

# canonical name -> (kind, unit, description)
FIELDS: dict[str, tuple[str, str, str]] = {
    "revenue": (FLOW, "INR", "Revenue from operations"),
    "cost_of_revenue": (FLOW, "INR", "Cost of revenue"),
    "gross_profit": (FLOW, "INR", "Gross profit"),
    "operating_income": (FLOW, "INR", "Operating profit"),
    "ebitda": (FLOW, "INR", "EBITDA (provider's normalised figure where reported)"),
    "ebit": (FLOW, "INR", "EBIT"),
    "pretax_income": (FLOW, "INR", "Profit before tax"),
    "tax_provision": (FLOW, "INR", "Tax expense"),
    "net_income": (FLOW, "INR", "Net profit attributable to shareholders"),
    "interest_expense": (FLOW, "INR", "Finance costs / interest expense"),
    "interest_income": (FLOW, "INR", "Interest income"),
    "net_interest_income": (FLOW, "INR", "Net interest income"),
    "d_and_a": (FLOW, "INR", "Depreciation and amortisation"),
    "unusual_items": (FLOW, "INR", "Exceptional / unusual items (pre-tax)"),
    "diluted_eps": (FLOW, "INR/share", "Diluted EPS"),
    "operating_cash_flow": (FLOW, "INR", "Cash from operations"),
    "capex": (FLOW, "INR", "Capital expenditure (negative is an outflow)"),
    "free_cash_flow": (FLOW, "INR", "Free cash flow"),
    "dividends_paid": (FLOW, "INR", "Dividends paid (negative is an outflow)"),
    "buybacks": (FLOW, "INR", "Repurchase of shares (negative is an outflow)"),
    "share_issuance": (FLOW, "INR", "Issuance of shares"),
    "credit_loss_provision": (FLOW, "INR", "Provisions for credit losses (lenders)"),
    "total_assets": (STOCK, "INR", "Total assets"),
    "total_liabilities": (STOCK, "INR", "Total liabilities excluding minority interest"),
    "equity": (STOCK, "INR", "Shareholders' equity"),
    "total_debt": (STOCK, "INR", "Total borrowings"),
    "net_debt": (STOCK, "INR", "Net debt as reported by the provider"),
    "cash": (STOCK, "INR", "Cash and cash equivalents"),
    "cash_and_investments": (STOCK, "INR", "Cash, equivalents and short-term investments"),
    "current_assets": (STOCK, "INR", "Current assets"),
    "current_liabilities": (STOCK, "INR", "Current liabilities"),
    "inventory": (STOCK, "INR", "Inventories"),
    "receivables": (STOCK, "INR", "Trade receivables"),
    "working_capital": (STOCK, "INR", "Working capital"),
    "invested_capital": (STOCK, "INR", "Invested capital"),
    "shares_outstanding": (STOCK, "shares", "Ordinary shares outstanding"),
    "minority_interest": (STOCK, "INR", "Non-controlling interest"),
    "goodwill": (STOCK, "INR", "Goodwill"),
    "tangible_book_value": (STOCK, "INR", "Tangible book value"),
    "total_deposits": (STOCK, "INR", "Deposits (banks)"),
    "net_loans": (STOCK, "INR", "Advances, net (lenders)"),
    "gross_loans": (STOCK, "INR", "Advances, gross (lenders)"),
}

# Figures no free programmatic source provides. Accepted from manual import
# only, each with its own as-of date and source.
SUPPLEMENTARY: dict[str, str] = {
    "promoter_holding_pct": "Promoter and promoter group shareholding, percent",
    "promoter_pledge_pct": "Promoter shares pledged, percent of promoter holding",
    "gnpa_pct": "Gross NPA, percent of gross advances",
    "nnpa_pct": "Net NPA, percent of net advances",
    "casa_pct": "CASA ratio, percent of deposits",
    "car_pct": "Capital adequacy ratio, percent",
    "pcr_pct": "Provision coverage ratio, percent",
    "forward_eps": "Forward EPS estimate (only from a named, verified source)",
}

ANNUAL = "annual"
QUARTERLY = "quarterly"
TTM = "ttm"
PERIOD_TYPES = (ANNUAL, QUARTERLY, TTM)

REPORTED = "reported"
DERIVED = "derived"
MANUAL = "manual"

RESULT_DEADLINE_DAYS = {ANNUAL: 60, QUARTERLY: 45, TTM: 45}


@dataclass
class Figure:
    value: float
    source: str
    kind: str = REPORTED  # reported | derived | manual
    note: str = ""


@dataclass
class Period:
    end: dt.date
    type: str
    figures: dict[str, Figure] = field(default_factory=dict)
    filed_at: dt.date | None = None

    def get(self, name: str) -> float | None:
        fig = self.figures.get(name)
        return None if fig is None else fig.value

    def has(self, *names: str) -> bool:
        return all(n in self.figures for n in names)

    @property
    def available_from(self) -> dt.date:
        """The date a figure from this period can be assumed public."""
        if self.filed_at:
            return self.filed_at
        return self.end + dt.timedelta(days=RESULT_DEADLINE_DAYS[self.type])

    @property
    def label(self) -> str:
        if self.type == ANNUAL:
            fy = self.end.year if self.end.month <= 3 else self.end.year + 1
            return f"FY{fy}" if self.end.month == 3 else f"FY ending {self.end.isoformat()}"
        if self.type == QUARTERLY:
            return f"Q ending {self.end.isoformat()}"
        return f"TTM to {self.end.isoformat()}"


@dataclass
class Supplementary:
    name: str
    value: float
    as_of: dt.date
    source: str


@dataclass
class Conflict:
    field: str
    period: str
    values: dict[str, float]
    note: str


@dataclass
class Financials:
    symbol: str
    annual: list[Period] = field(default_factory=list)
    quarterly: list[Period] = field(default_factory=list)
    ttm: Period | None = None
    basis: str = "unknown"
    currency: str = "INR"
    sources: list[str] = field(default_factory=list)
    retrieved_at: dt.datetime | None = None
    supplementary: dict[str, Supplementary] = field(default_factory=dict)
    conflicts: list[Conflict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    # -------------------------------------------------------------- access

    def latest_annual(self) -> Period | None:
        return self.annual[-1] if self.annual else None

    def previous_annual(self, n: int = 1) -> Period | None:
        return self.annual[-1 - n] if len(self.annual) > n else None

    def series(self, name: str, period_type: str = ANNUAL) -> list[tuple[dt.date, float]]:
        periods = self.annual if period_type == ANNUAL else self.quarterly
        return [(p.end, p.get(name)) for p in periods if p.get(name) is not None]

    def is_empty(self) -> bool:
        return not self.annual and not self.quarterly and self.ttm is None

    def as_of(self, decision_date: dt.date) -> "Financials":
        """Only the periods that would have been public on decision_date."""
        return Financials(
            symbol=self.symbol,
            annual=[p for p in self.annual if p.available_from <= decision_date],
            quarterly=[p for p in self.quarterly if p.available_from <= decision_date],
            ttm=self.ttm if self.ttm and self.ttm.available_from <= decision_date else None,
            basis=self.basis, currency=self.currency, sources=list(self.sources),
            retrieved_at=self.retrieved_at,
            supplementary={k: v for k, v in self.supplementary.items() if v.as_of <= decision_date},
            conflicts=list(self.conflicts), notes=list(self.notes))

    def coverage(self) -> dict:
        latest = self.latest_annual()
        return {
            "annual_periods": len(self.annual),
            "quarterly_periods": len(self.quarterly),
            "has_ttm": self.ttm is not None,
            "latest_annual": latest.label if latest else None,
            "latest_quarter": self.quarterly[-1].end.isoformat() if self.quarterly else None,
            "fields_in_latest_annual": sorted(latest.figures) if latest else [],
            "supplementary": sorted(self.supplementary),
            "basis": self.basis,
            "sources": self.sources,
            "conflicts": len(self.conflicts),
        }

    def to_dict(self) -> dict:
        def per(p: Period) -> dict:
            return {"end": p.end.isoformat(), "type": p.type, "label": p.label,
                    "available_from": p.available_from.isoformat(),
                    "figures": {k: {"value": f.value, "source": f.source, "kind": f.kind}
                                for k, f in sorted(p.figures.items())}}
        return {
            "symbol": self.symbol, "basis": self.basis, "currency": self.currency,
            "sources": self.sources,
            "retrieved_at": self.retrieved_at.isoformat() if self.retrieved_at else None,
            "annual": [per(p) for p in self.annual],
            "quarterly": [per(p) for p in self.quarterly],
            "ttm": per(self.ttm) if self.ttm else None,
            "supplementary": {k: {"value": v.value, "as_of": v.as_of.isoformat(), "source": v.source}
                              for k, v in self.supplementary.items()},
            "conflicts": [c.__dict__ for c in self.conflicts],
            "notes": self.notes,
            "coverage": self.coverage(),
        }


def derive_missing(period: Period) -> None:
    """Fill a few items that are arithmetic on reported ones, labelled derived."""
    f = period.figures

    def put(name: str, value: float, note: str) -> None:
        if name not in f and value is not None:
            f[name] = Figure(float(value), "derived", DERIVED, note)

    if "free_cash_flow" not in f and "operating_cash_flow" in f and "capex" in f:
        put("free_cash_flow", f["operating_cash_flow"].value + f["capex"].value,
            "operating cash flow plus capex (capex is negative)")
    if "ebitda" not in f and "ebit" in f and "d_and_a" in f:
        put("ebitda", f["ebit"].value + f["d_and_a"].value, "EBIT plus D&A")
    if "working_capital" not in f and "current_assets" in f and "current_liabilities" in f:
        put("working_capital", f["current_assets"].value - f["current_liabilities"].value,
            "current assets minus current liabilities")
    if "diluted_eps" not in f and "net_income" in f and f.get("shares_outstanding") \
            and f["shares_outstanding"].value > 0:
        put("diluted_eps", f["net_income"].value / f["shares_outstanding"].value,
            "net income divided by period-end shares outstanding (not a reported EPS)")


def ttm_from_quarters(quarters: Iterable[Period]) -> Period | None:
    """Sum the last four consecutive quarters for flows; latest balance for stocks."""
    qs = sorted(quarters, key=lambda p: p.end)[-4:]
    if len(qs) < 4:
        return None
    for a, b in zip(qs, qs[1:], strict=False):
        gap = (b.end - a.end).days
        if not 80 <= gap <= 100:
            return None  # a missing quarter: refuse rather than annualise a gap
    out = Period(end=qs[-1].end, type=TTM)
    for name, (kind, _unit, _d) in FIELDS.items():
        if kind == FLOW:
            vals = [q.get(name) for q in qs]
            if all(v is not None for v in vals):
                out.figures[name] = Figure(float(sum(vals)), "derived", DERIVED,
                                           "sum of the last four quarters")
        else:
            v = qs[-1].get(name)
            if v is not None:
                out.figures[name] = Figure(v, qs[-1].figures[name].source, qs[-1].figures[name].kind,
                                           "latest quarter balance")
    return out


def consistency_checks(fin: Financials) -> list[dict]:
    """Internal-consistency tests on provider figures.

    The provider cannot be verified against the filings from here, but it can
    be caught contradicting itself. Each finding names the figures involved.
    A finding does not change any figure: it is reported, and the scorecards
    and agents downgrade confidence on it.
    """
    out: list[dict] = []
    for p in fin.annual + fin.quarterly:
        ta, tl, eq = p.get("total_assets"), p.get("total_liabilities"), p.get("equity")
        mi = p.get("minority_interest") or 0.0
        if ta and tl is not None and eq is not None:
            gap = abs(ta - (tl + eq + mi)) / ta
            if gap > 0.05:
                out.append({"code": "balance_sheet_mismatch", "period": p.label,
                            "detail": f"assets differ from liabilities + equity + minority by {gap:.1%}"})
        rev, ni = p.get("revenue"), p.get("net_income")
        if rev and ni is not None and rev > 0 and ni > rev * 1.05:
            out.append({"code": "profit_exceeds_revenue", "period": p.label,
                        "detail": "net income is larger than revenue"})
    qs = [q for q in fin.quarterly if q.get("equity")]
    for a, b in zip(qs, qs[1:], strict=False):
        change = b.get("equity") / a.get("equity") - 1.0
        issuance = (b.get("share_issuance") or 0.0)
        if abs(change) > 0.25 and issuance < 0.1 * a.get("equity"):
            out.append({"code": "equity_discontinuity", "period": f"{a.label} to {b.label}",
                        "detail": f"equity moved {change:+.0%} in one quarter with no matching share issue; "
                                  "a provider restatement, a merger or a data error"})
    return out
