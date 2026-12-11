"""Fundamentals: the Yahoo timeseries adapter, manual import, and the store.

Yahoo (unofficial). Verified 11 December 2026: GET
query1.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/
{SYMBOL}?type=annualX,quarterlyX,trailingX&period1=..&period2=.. answers
without a session, with about four annual periods and five quarters for NSE
symbols, values in INR. It does not carry filing dates, does not say whether
a figure is consolidated or standalone, and for many Indian companies omits
TotalRevenue, EBITDA and EPS (OperatingRevenue and NormalizedEBITDA are
present instead). The mapping below prefers the first field present.

Manual import. CSV or JSON rows of
    symbol, period_end, period_type, field, value[, basis, source, filed_at]
for statement items, and
    symbol, as_of, field, value, source
for SUPPLEMENTARY items (promoter holding and pledge, GNPA, NNPA, CASA, CAR,
PCR, forward EPS). A manual figure is never overwritten by a provider
figure; a material difference between them is recorded as a conflict.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import sqlite3
from pathlib import Path
from urllib.parse import quote

from ..fundamentals import statements as st
from ..net import Fetcher, NotFound, SourceUnavailable, default_fetcher

SOURCE = "yahoo_fundamentals"
BASE = "https://query1.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/"
TTL_SECONDS = 3 * 24 * 3600

# canonical -> Yahoo field names in preference order
YAHOO_FIELDS: dict[str, tuple[str, ...]] = {
    "revenue": ("TotalRevenue", "OperatingRevenue"),
    "cost_of_revenue": ("CostOfRevenue",),
    "gross_profit": ("GrossProfit",),
    "operating_income": ("OperatingIncome",),
    "ebitda": ("EBITDA", "NormalizedEBITDA"),
    "ebit": ("EBIT",),
    "pretax_income": ("PretaxIncome",),
    "tax_provision": ("TaxProvision",),
    "net_income": ("NetIncomeCommonStockholders", "NetIncome"),
    "interest_expense": ("InterestExpense",),
    "interest_income": ("InterestIncome",),
    "net_interest_income": ("NetInterestIncome",),
    "d_and_a": ("DepreciationAndAmortizationInIncomeStatement", "ReconciledDepreciation"),
    "unusual_items": ("TotalUnusualItems",),
    "diluted_eps": ("DilutedEPS",),
    "operating_cash_flow": ("OperatingCashFlow",),
    "capex": ("CapitalExpenditure",),
    "free_cash_flow": ("FreeCashFlow",),
    "dividends_paid": ("CashDividendsPaid", "CommonStockDividendPaid"),
    "buybacks": ("RepurchaseOfCapitalStock",),
    "share_issuance": ("IssuanceOfCapitalStock",),
    "credit_loss_provision": ("CreditLossesProvision",),
    "total_assets": ("TotalAssets",),
    "total_liabilities": ("TotalLiabilitiesNetMinorityInterest",),
    "equity": ("StockholdersEquity", "CommonStockEquity"),
    "total_debt": ("TotalDebt",),
    "net_debt": ("NetDebt",),
    "cash": ("CashAndCashEquivalents",),
    "cash_and_investments": ("CashCashEquivalentsAndShortTermInvestments",),
    "current_assets": ("CurrentAssets",),
    "current_liabilities": ("CurrentLiabilities",),
    "inventory": ("Inventory",),
    "receivables": ("AccountsReceivable",),
    "working_capital": ("WorkingCapital",),
    "invested_capital": ("InvestedCapital",),
    "shares_outstanding": ("OrdinarySharesNumber", "ShareIssued"),
    "minority_interest": ("MinorityInterest",),
    "goodwill": ("Goodwill",),
    "tangible_book_value": ("TangibleBookValue",),
    "total_deposits": ("TotalDeposits",),
    "net_loans": ("NetLoan",),
    "gross_loans": ("GrossLoan",),
}

_PREFIX = {"annual": st.ANNUAL, "quarterly": st.QUARTERLY, "trailing": st.TTM}


class FundamentalsError(RuntimeError):
    pass


def yahoo_url(yahoo_symbol: str, period1: int = 1262304000, period2: int | None = None) -> str:
    # Verified 11 December 2026: a period2 far in the future (year 2100) makes
    # the endpoint answer 200 with every series empty. A year ahead works.
    if period2 is None:
        period2 = int((dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=365)).timestamp())
    names = sorted({n for names in YAHOO_FIELDS.values() for n in names})
    types = ",".join(p + n for p in _PREFIX for n in names)
    return (f"{BASE}{quote(yahoo_symbol, safe='.-^')}?type={types}"
            f"&period1={period1}&period2={period2}")


def parse_yahoo(payload: dict, symbol: str, retrieved_at: dt.datetime) -> st.Financials:
    """Turn a timeseries payload into Financials. Raises on a malformed body."""
    try:
        results = payload["timeseries"]["result"]
    except (KeyError, TypeError):
        raise FundamentalsError("timeseries payload has no result list") from None
    if payload["timeseries"].get("error"):
        raise FundamentalsError(f"provider error: {payload['timeseries']['error']}")
    raw: dict[tuple[str, dt.date], dict[str, float]] = {}
    currencies: set[str] = set()
    for block in results or []:
        try:
            ytype = block["meta"]["type"][0]
        except (KeyError, IndexError, TypeError):
            continue
        match = next(((pre, typ) for pre, typ in _PREFIX.items() if ytype.startswith(pre)), None)
        if match is None:
            continue
        prefix, ptype = match
        name = ytype[len(prefix):]
        for item in block.get(ytype) or []:
            if not item:
                continue
            try:
                end = dt.date.fromisoformat(item["asOfDate"])
                value = float(item["reportedValue"]["raw"])
            except (KeyError, TypeError, ValueError):
                continue
            if item.get("currencyCode"):
                currencies.add(item["currencyCode"])
            raw.setdefault((ptype, end), {})[name] = value

    fin = st.Financials(symbol=symbol, sources=[SOURCE], retrieved_at=retrieved_at,
                        basis="unknown")
    if currencies and currencies != {"INR"}:
        fin.currency = ",".join(sorted(currencies))
        fin.notes.append(f"provider reported currencies {sorted(currencies)}; figures are not INR")
    for (ptype, end), values in sorted(raw.items(), key=lambda kv: kv[0][1]):
        period = st.Period(end=end, type=ptype)
        for canon, names in YAHOO_FIELDS.items():
            for n in names:
                if n in values:
                    period.figures[canon] = st.Figure(values[n], SOURCE, st.REPORTED,
                                                      "" if n == names[0] else f"from {n}")
                    break
        if not period.figures:
            continue
        if ptype == st.ANNUAL:
            fin.annual.append(period)
        elif ptype == st.QUARTERLY:
            fin.quarterly.append(period)
        else:
            if fin.ttm is None or end > fin.ttm.end:
                fin.ttm = period
    _finish(fin)
    return fin


def _finish(fin: st.Financials) -> None:
    fin.annual.sort(key=lambda p: p.end)
    fin.quarterly.sort(key=lambda p: p.end)
    for p in fin.annual + fin.quarterly:
        st.derive_missing(p)
    from_q = st.ttm_from_quarters(fin.quarterly)
    if fin.ttm is not None:
        # Provider TTM often has flows only. Balances come from the latest quarter.
        if from_q is not None and from_q.end == fin.ttm.end:
            for k, f in from_q.figures.items():
                fin.ttm.figures.setdefault(k, f)
        elif fin.quarterly and fin.quarterly[-1].end == fin.ttm.end:
            for k, f in fin.quarterly[-1].figures.items():
                if st.FIELDS.get(k, (st.FLOW,))[0] == st.STOCK:
                    fin.ttm.figures.setdefault(k, f)
        st.derive_missing(fin.ttm)
    elif from_q is not None:
        fin.ttm = from_q
        st.derive_missing(fin.ttm)


def fetch_yahoo(yahoo_symbol: str, fetcher: Fetcher | None = None,
                ttl_seconds: float = TTL_SECONDS) -> st.Financials:
    fetcher = fetcher or default_fetcher()
    try:
        res = fetcher.get(SOURCE, yahoo_url(yahoo_symbol), ttl_seconds=ttl_seconds)
    except NotFound:
        raise FundamentalsError(f"no fundamentals at the provider for {yahoo_symbol}") from None
    except SourceUnavailable as exc:
        raise FundamentalsError(str(exc)) from None
    try:
        payload = res.json()
    except ValueError:
        raise FundamentalsError("fundamentals response is not JSON") from None
    retrieved = dt.datetime.fromtimestamp(res.fetched_at, dt.timezone.utc)
    fin = parse_yahoo(payload, yahoo_symbol, retrieved)
    if fin.is_empty():
        raise FundamentalsError(
            f"the provider answered for {yahoo_symbol} with no statement figures. "
            "ETFs and recently listed companies have none")
    if res.from_cache:
        fin.notes.append(f"served from the local cache, {res.age_seconds / 3600:.1f} hours old")
    return fin


# ------------------------------------------------------------------ store

def save(conn: sqlite3.Connection, fin: st.Financials) -> int:
    now = (fin.retrieved_at or dt.datetime.now(dt.timezone.utc)).isoformat()
    rows = []
    for p in fin.annual + fin.quarterly + ([fin.ttm] if fin.ttm else []):
        for name, f in p.figures.items():
            if f.kind == st.DERIVED:
                continue  # recomputed on load, never stored as if reported
            rows.append((fin.symbol, p.end.isoformat(), p.type, fin.basis, name, f.value,
                         fin.currency, f.source, f.kind,
                         p.filed_at.isoformat() if p.filed_at else None, now))
    conn.execute("BEGIN")
    try:
        conn.execute("DELETE FROM fundamental_items WHERE symbol=? AND source=?",
                     (fin.symbol, SOURCE))
        conn.executemany(
            "INSERT OR REPLACE INTO fundamental_items(symbol, period_end, period_type, basis, "
            "field, value, currency, source, kind, filed_at, retrieved_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return len(rows)


def load(conn: sqlite3.Connection, symbol: str, conflict_tolerance: float = 0.02) -> st.Financials:
    """Merge every stored source for a symbol. Manual beats provider."""
    rows = conn.execute(
        "SELECT * FROM fundamental_items WHERE symbol=? ORDER BY period_end", (symbol,)).fetchall()
    fin = st.Financials(symbol=symbol)
    periods: dict[tuple[str, str], st.Period] = {}
    seen: dict[tuple[str, str, str], dict[str, float]] = {}
    latest_retrieved = None
    for r in rows:
        src = r["source"]
        if src not in fin.sources:
            fin.sources.append(src)
        if r["field"] in st.SUPPLEMENTARY:
            sup = st.Supplementary(r["field"], r["value"], dt.date.fromisoformat(r["period_end"]), src)
            cur = fin.supplementary.get(r["field"])
            if cur is None or sup.as_of >= cur.as_of:
                fin.supplementary[r["field"]] = sup
            continue
        if r["field"] not in st.FIELDS:
            continue
        key = (r["period_type"], r["period_end"])
        period = periods.setdefault(key, st.Period(end=dt.date.fromisoformat(r["period_end"]),
                                                   type=r["period_type"]))
        if r["filed_at"]:
            period.filed_at = dt.date.fromisoformat(r["filed_at"])
        seen.setdefault((r["period_type"], r["period_end"], r["field"]), {})[src] = r["value"]
        existing = period.figures.get(r["field"])
        is_manual = r["kind"] == st.MANUAL
        if existing is None or (is_manual and existing.kind != st.MANUAL):
            period.figures[r["field"]] = st.Figure(r["value"], src, r["kind"])
        if r["basis"] != "unknown":
            fin.basis = r["basis"]
        latest_retrieved = max(latest_retrieved or r["retrieved_at"], r["retrieved_at"])
    for (ptype, end, name), by_src in seen.items():
        if len(by_src) > 1:
            vals = list(by_src.values())
            lo, hi = min(vals), max(vals)
            if hi != 0 and abs(hi - lo) / max(abs(hi), abs(lo)) > conflict_tolerance:
                fin.conflicts.append(st.Conflict(
                    name, f"{ptype} {end}", by_src,
                    "sources disagree by more than %.0f%%; the manual figure is used"
                    % (conflict_tolerance * 100)))
    for (ptype, _end), p in periods.items():
        if ptype == st.ANNUAL:
            fin.annual.append(p)
        elif ptype == st.QUARTERLY:
            fin.quarterly.append(p)
        elif fin.ttm is None or p.end > fin.ttm.end:
            fin.ttm = p
    if latest_retrieved:
        fin.retrieved_at = dt.datetime.fromisoformat(latest_retrieved)
    _finish(fin)
    return fin


def last_fetch(conn: sqlite3.Connection, symbol: str) -> str | None:
    row = conn.execute("SELECT MAX(retrieved_at) AS t FROM fundamental_items WHERE symbol=? AND source=?",
                       (symbol, SOURCE)).fetchone()
    return row["t"] if row else None


def get_financials(conn: sqlite3.Connection, yahoo_symbol: str, fetcher: Fetcher | None = None,
                   max_age_days: float = 7.0, refresh: bool = False) -> st.Financials:
    """Stored figures if recent enough, else fetch, store and merge."""
    last = last_fetch(conn, yahoo_symbol)
    fresh_enough = False
    if last and not refresh:
        age = dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(last)
        fresh_enough = age.total_seconds() < max_age_days * 86400
    if not fresh_enough:
        fin = fetch_yahoo(yahoo_symbol, fetcher)
        save(conn, fin)
    merged = load(conn, yahoo_symbol)
    if merged.is_empty():
        raise FundamentalsError(f"no stored fundamentals for {yahoo_symbol}")
    return merged


# ----------------------------------------------------------- manual import

STATEMENT_COLUMNS = ("symbol", "period_end", "period_type", "field", "value")
SUPPLEMENTARY_COLUMNS = ("symbol", "as_of", "field", "value", "source")


class ImportReport:
    def __init__(self) -> None:
        self.accepted = 0
        self.rejected: list[str] = []

    def to_dict(self) -> dict:
        return {"accepted": self.accepted, "rejected": len(self.rejected),
                "errors": self.rejected[:50]}


def _rows_from(path_or_text: str | Path) -> list[dict]:
    p = Path(path_or_text) if not str(path_or_text).lstrip().startswith(("[", "{", "symbol")) else None
    text = p.read_text(encoding="utf-8-sig") if p else str(path_or_text)
    if len(text) > 20 * 1024 * 1024:
        raise FundamentalsError("import file larger than 20 MB refused")
    stripped = text.lstrip()
    if stripped.startswith("[") or stripped.startswith("{"):
        doc = json.loads(text)
        rows = doc.get("rows", []) if isinstance(doc, dict) else doc
        if not isinstance(rows, list):
            raise FundamentalsError("JSON import must be a list of rows or {'rows': [...]}")
        return [dict(r) for r in rows]
    return [dict(r) for r in csv.DictReader(io.StringIO(text))]


def import_manual(conn: sqlite3.Connection, path_or_text: str | Path,
                  default_source: str = "manual") -> ImportReport:
    """Validate and store manual fundamentals. Bad rows are reported, not guessed."""
    report = ImportReport()
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    good = []
    for i, row in enumerate(_rows_from(path_or_text), start=2):
        row = {str(k).strip().lower(): (str(v).strip() if v is not None else "") for k, v in row.items()}
        sym = row.get("symbol", "").upper()
        name = row.get("field", "")
        try:
            if not sym or not (sym.endswith(".NS") or sym.endswith(".BO")):
                raise ValueError("symbol must carry .NS or .BO")
            value = float(row.get("value", "").replace(",", ""))
            if value != value or value in (float("inf"), float("-inf")):
                raise ValueError("value is not finite")
            if name in st.SUPPLEMENTARY:
                as_of = dt.date.fromisoformat(row.get("as_of") or row.get("period_end", ""))
                source = row.get("source") or ""
                if not source:
                    raise ValueError("a supplementary figure must name its source")
                if name.endswith("_pct") and not 0 <= value <= 100:
                    raise ValueError(f"{name} must be between 0 and 100")
                good.append((sym, as_of.isoformat(), "quarterly", "unknown", name, value, "INR",
                             source, st.MANUAL, None, now))
            elif name in st.FIELDS:
                end = dt.date.fromisoformat(row.get("period_end", ""))
                ptype = row.get("period_type", "").lower()
                if ptype not in st.PERIOD_TYPES:
                    raise ValueError(f"period_type must be one of {st.PERIOD_TYPES}")
                basis = row.get("basis", "unknown").lower() or "unknown"
                if basis not in ("consolidated", "standalone", "unknown"):
                    raise ValueError("basis must be consolidated, standalone or unknown")
                filed = row.get("filed_at") or None
                if filed:
                    dt.date.fromisoformat(filed)
                good.append((sym, end.isoformat(), ptype, basis, name, value, "INR",
                             row.get("source") or default_source, st.MANUAL, filed, now))
            else:
                raise ValueError(f"unknown field {name!r}")
        except ValueError as exc:
            report.rejected.append(f"row {i}: {exc}")
    if good:
        conn.execute("BEGIN")
        conn.executemany(
            "INSERT OR REPLACE INTO fundamental_items(symbol, period_end, period_type, basis, "
            "field, value, currency, source, kind, filed_at, retrieved_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)", good)
        conn.execute("COMMIT")
    report.accepted = len(good)
    return report
