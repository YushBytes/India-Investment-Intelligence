"""The research context: the tools agents may use, each one recorded.

Agents never import engines directly. They call tools on this context,
which (a) caches results so two agents asking for the same thing share one
computation, (b) records which agent used which tool, so a finding's
tools_used is a fact about the run rather than a claim, and (c) guards the
few tools that write to the database with a lock.

Agents are given no tool that places orders, edits holdings, runs shell
commands or sends data anywhere. That is the permission boundary.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
import threading
from functools import wraps
from typing import Any, Callable

from ..fundamentals import analysis as fa, sector as sec, valuation as vl
from ..macro import market as mk
from ..net import Fetcher, default_fetcher
from ..news import ingest
from ..portfolio import analytics as pa, ledger as lg
from ..prices import PriceStore
from ..prices import key as symbol_key
from ..profile import InvestmentProfile
from ..risk import costs as cs, metrics as rm
from ..screener import pipeline as sp
from ..sources import fundamentals as fs, universe as un
from ..technicals import analysis as ta

TOOLS: dict[str, str] = {}


def tool(description: str):
    def deco(fn: Callable) -> Callable:
        TOOLS[fn.__name__] = description

        @wraps(fn)
        def wrapper(self, *a, **kw):
            agent = self._current()
            if agent:
                used = self._used.setdefault(agent, [])
                if fn.__name__ not in used:
                    used.append(fn.__name__)
            key = (fn.__name__, a, tuple(sorted(kw.items())))
            with self._cache_lock:
                lock = self._key_locks.setdefault(key, threading.Lock())
            with lock:
                if key in self._cache:
                    return self._cache[key]
                val = fn(self, *a, **kw)
                self._cache[key] = val
                return val
        return wrapper
    return deco


class ResearchContext:
    def __init__(self, conn: sqlite3.Connection, profile: InvestmentProfile | None = None,
                 store: PriceStore | None = None, fetcher: Fetcher | None = None,
                 portfolio: str = "main", refresh: bool = True, last_session: dt.date | None = None,
                 universe: str | None = None, scan_limit: int | None = None):
        self.conn = conn
        self.profile = profile or InvestmentProfile()
        self.store = store or PriceStore(conn)
        self.fetcher = fetcher or default_fetcher()
        self.portfolio_name = portfolio
        self.refresh = refresh
        self._last_session = last_session
        self.universe = universe or self.profile.universe
        self.scan_limit = scan_limit
        self.write_lock = threading.Lock()
        self._cache: dict = {}
        self._cache_lock = threading.Lock()
        self._key_locks: dict = {}
        self._used: dict[str, list[str]] = {}
        self._local = threading.local()

    # ------------------------------------------------------------ tracking

    def begin(self, agent: str, finding: Any) -> None:
        self._local.agent = agent
        self._used.setdefault(agent, [])

    def end(self, agent: str, finding: Any) -> None:
        finding.tools_used = list(self._used.get(agent, []))

    def _current(self) -> str | None:
        return getattr(self._local, "agent", None) or getattr(self, "_thread_agent", None)

    def last_session(self) -> dt.date:
        return self._last_session or self.store.last_session()

    # --------------------------------------------------------------- tools

    @tool("latest stored daily close and its date")
    def price(self, symbol: str) -> tuple[str, float] | None:
        sym = symbol_key(symbol)
        if self.refresh:
            with self.write_lock:
                self.store.refresh(sym)
        lt = self.store.latest(sym)
        return (lt[0].isoformat(), lt[1]) if lt else None

    @tool("instrument metadata (name, NSE industry, kind) from NSE files")
    def instrument(self, symbol: str) -> dict:
        t = symbol_key(symbol).removesuffix(".NS")
        for loader in (lambda: un.load_index("niftytotalmarket", self.fetcher), lambda: un.load_etfs(self.fetcher)):
            try:
                inst = loader().by_symbol().get(t)
                if inst:
                    return inst.to_dict()
            except un.UniverseError:
                continue
        return {"symbol": t, "yahoo": symbol_key(symbol), "name": t, "industry": "unknown", "kind": "equity"}

    @tool("fundamental analysis report (metrics, scores, valuation, flags)")
    def fundamentals(self, symbol: str) -> dict:
        sym = symbol_key(symbol)
        inst = self.instrument(sym)
        if inst.get("kind") == "etf":
            return {"status": "not_applicable", "reason": "an ETF has no company statements"}
        try:
            with self.write_lock:
                fin = fs.get_financials(self.conn, sym, self.fetcher, self.profile.fundamentals_max_age_days,
                                        refresh=False) if self.refresh else fs.load(self.conn, sym)
        except fs.FundamentalsError as exc:
            return {"status": "unavailable", "reason": str(exc)}
        if fin.is_empty():
            return {"status": "unavailable", "reason": "no stored statements"}
        px = self.price(sym)
        has_dep = bool(fin.latest_annual() and fin.latest_annual().get("total_deposits"))
        cls = sec.classify(inst.get("industry", "unknown"), inst.get("name", ""), has_deposits=has_dep)
        rep = fa.analyse(fin, px[1] if px else None, cls,
                         peers=self.peer_multiples(cls.family, sym),
                         assumptions=vl.Assumptions(risk_free=self.profile.risk_free_rate,
                                                    equity_risk_premium=self.profile.equity_risk_premium),
                         price_on=lambda d: self.store.price_on(sym, d), today=self.last_session())
        out = rep.to_dict()
        out["status"] = "ok"
        out["price"] = {"date": px[0], "close": px[1]} if px else None
        return out

    @tool("valuation multiples of same-family peers from the latest scan")
    def peer_multiples(self, family: str, exclude: str = "") -> dict:
        run = sp.load_run(self.conn)
        if not run:
            return {}
        import json
        out = {}
        for r in self.conn.execute("SELECT symbol, detail_json FROM scan_items WHERE run_id=? AND status IN "
                                   "('ranked','excluded')", (run["run_id"],)):
            d = json.loads(r[1])
            if d.get("family") == family and r[0] != exclude and d.get("multiples"):
                m = d["multiples"]
                out[r[0]] = {k: m.get(k) for k in ("pe", "pb", "ev_ebitda", "ev_sales", "dividend_yield",
                                                   "fcf_yield", "earnings_yield")}
        return out

    @tool("technical analysis report over adjusted daily prices")
    def technicals(self, symbol: str) -> dict:
        sym = symbol_key(symbol)
        self.price(sym)
        bench = self.benchmark_frame()
        try:
            return ta.analyse(self.store.frame(sym), benchmark=bench, last_session=self.last_session())
        except ta.TechnicalDataError as exc:
            return {"status": "invalid_data", "reason": str(exc)}

    @tool("NIFTY 50 daily prices")
    def benchmark_frame(self):
        if self.refresh:
            with self.write_lock:
                self.store.refresh("^NSEI")
        return self.store.frame("^NSEI")

    @tool("recent news for a company: sentiment, events, conflicts")
    def news(self, symbol: str, fetch: bool = True) -> dict:
        t = symbol_key(symbol).removesuffix(".NS")
        report = None
        if fetch and self.refresh:
            with self.write_lock:
                report = ingest.ingest(self.conn, [t], [self.instrument(symbol)], held=set(self.holding_symbols()),
                                       fetcher=self.fetcher, include_market=False)
        view = ingest.company_view(ingest.recent(self.conn, t, days=21))
        view["ingest"] = report
        return view

    @tool("market news feeds ingestion")
    def market_news(self) -> dict:
        if not self.refresh:
            return {"status": "skipped"}
        with self.write_lock:
            return ingest.ingest(self.conn, [], None, fetcher=self.fetcher)

    @tool("macro and index series snapshot")
    def macro(self) -> dict:
        return mk.snapshot(self.fetcher)

    @tool("market breadth over the stored universe")
    def breadth(self) -> dict:
        syms = [s for s in self.store.stored_symbols() if s.endswith(".NS")]
        return mk.breadth(self.store, syms, self.last_session())

    @tool("market-wide screen of the configured universe")
    def scan(self, strategy: str | None = None) -> dict:
        """Reuse today's recorded scan of the same universe and strategy, else run one."""
        strategy = strategy or (self.profile.strategies[0] if self.profile.strategies else "qarp")
        run = sp.load_run(self.conn)
        label = un.INDEX_FILES.get(self.universe, (self.universe,))[0]
        reusable = (run is not None and run.get("data_as_of") == self.last_session().isoformat()
                    and (run.get("strategy") or {}).get("name") == strategy and run.get("universe") == label
                    and not self.scan_limit)
        if reusable or (run is not None and not self.refresh):
            run["reused"] = True
            return run
        if not self.refresh:
            return {"status": "unavailable", "reason": "no recorded scan and refresh is disabled"}
        holdings = {h["symbol"]: h["weight_pct"] for h in self.portfolio()["holdings"] if h.get("weight_pct")}
        sectors = self.portfolio().get("sector_allocation_pct", {})
        with self.write_lock:
            res = sp.Screener(self.conn, self.store, self.fetcher, self.profile,
                              last_session=self._last_session).run(
                self.universe, strategy, holdings=holdings, sector_weights=sectors, refresh=True,
                limit=self.scan_limit)
        return res.to_dict(top=30)

    @tool("portfolio valuation from the private ledger")
    def portfolio(self) -> dict:
        pid = lg.portfolio_id(self.conn, self.portfolio_name)
        held = list(lg.replay(self.conn, pid).holdings)
        if self.refresh:
            for sym in held:
                with self.write_lock:
                    self.store.refresh(sym)
        industries = {s: self.instrument(s).get("industry", "unknown") for s in held}
        return pa.valuation(self.conn, pid, self.store, industries={k: v for k, v in industries.items()
                                                                   if v != "unknown"})

    def holding_symbols(self) -> list[str]:
        return [h["symbol"].removesuffix(".NS") for h in self.portfolio()["holdings"]]

    @tool("portfolio performance: XIRR, TWR, benchmark")
    def performance(self) -> dict:
        pid = lg.portfolio_id(self.conn, self.portfolio_name)
        return pa.performance(self.conn, pid, self.store, self.profile.benchmark)

    @tool("ETF look-through by index membership")
    def lookthrough(self, symbol: str) -> list[str] | None:
        try:
            return un.etf_lookthrough(symbol, self.fetcher)
        except un.UniverseError:
            return None

    @tool("historical risk of a weighted set of holdings")
    def risk(self, weights: tuple) -> dict:
        w = dict(weights)
        for s in w:
            self.price(s)
        closes = self.store.closes(list(w))
        bench = self.benchmark_frame()
        sectors = {h["symbol"]: h["industry"] for h in self.portfolio()["holdings"]}
        return rm.portfolio(closes, w, bench=bench["aclose"] if not bench.empty else None,
                            rf=self.profile.risk_free_rate, sectors=sectors)

    @tool("transaction charge and tax schedule")
    def cost_schedule(self) -> cs.Schedule:
        return cs.load(self.conn)

    @tool("latest approved quantitative model prediction")
    def quant(self, symbol: str) -> dict:
        from ..quant import registry
        return registry.predict_for(self.conn, self.store, symbol_key(symbol))

    def tools_report(self) -> dict:
        return {"available": TOOLS, "used_by_agent": self._used}
