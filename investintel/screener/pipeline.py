"""The market-wide screening pipeline, ten stages, every exclusion explained.

    1  universe discovery         NSE's published constituent or master file
    2  liquidity and data quality price, turnover, history length, staleness
    3  fundamental quality        statements fetched, health flags, quality
    4  growth                     growth scorecard and strategy growth floor
    5  valuation                  extreme valuation, dividend floor
    6  technical and momentum     trend, momentum, uptrend requirement
    7  risk and governance        volatility ceiling, pledge, leverage
    8  sector-relative ranking    factor percentiles, sector momentum
    9  portfolio suitability      held positions and sector limits
    10 final ranking              strategy-weighted composite

Three outcomes per instrument are kept apart:

    failed     the data could not be obtained (a provider failure)
    excluded   the data was fine and a filter removed it, with the reason
    ranked     analysed and scored

A provider failure is never counted as a filter result, and the coverage
line always reads "analysed N of M". If only part of a universe could be
analysed, the report says so and says which.
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np

from .. import db
from ..fundamentals import analysis as fa, sector as sec, statements as st
from ..net import Fetcher, default_fetcher
from ..prices import PriceStore
from ..profile import InvestmentProfile
from ..sources import fundamentals as fs, universe as un
from ..technicals import analysis as ta
from . import strategies as strat

STAGES = ["universe", "liquidity", "fundamentals", "growth", "valuation", "technical", "risk", "sector",
          "suitability", "ranking"]

VOL_CEILING = {"conservative": 0.35, "moderate": 0.50, "aggressive": 0.80}
HEALTH_EXCLUDE = {"negative_equity", "repeated_losses", "negative_operating_cash", "weak_interest_cover"}


@dataclass
class Candidate:
    inst: un.Instrument
    status: str = "pending"          # pending | failed | excluded | ranked
    stage: str = "universe"
    reasons: list[str] = field(default_factory=list)
    price: float | None = None
    price_day: str | None = None
    turnover_cr: float | None = None
    mcap_cr: float | None = None
    family: str = sec.OTHER
    fundamentals: dict | None = None
    technicals: dict | None = None
    raw: dict[str, float | None] = field(default_factory=dict)
    pct: dict[str, float] = field(default_factory=dict)
    composite: float | None = None
    coverage: float = 0.0
    notes: list[str] = field(default_factory=list)
    concerns: list[str] = field(default_factory=list)

    def fail(self, stage: str, reason: str) -> None:
        self.status, self.stage = "failed", stage
        self.reasons.append(reason)

    def exclude(self, stage: str, reason: str) -> None:
        self.status, self.stage = "excluded", stage
        self.reasons.append(reason)

    @property
    def live(self) -> bool:
        return self.status == "pending"

    def summary(self) -> dict:
        fr = self.fundamentals or {}
        tr = self.technicals or {}
        val = (fr.get("valuation") or {})
        mult = {k: v.get("value") for k, v in (val.get("multiples") or {}).items() if v.get("status") == "ok"}
        return {
            "symbol": self.inst.symbol, "yahoo": self.inst.yahoo, "name": self.inst.name,
            "industry": self.inst.industry, "family": self.family, "kind": self.inst.kind,
            "status": self.status, "stage": self.stage, "reasons": self.reasons,
            "price": self.price, "price_day": self.price_day, "turnover_cr": self.turnover_cr,
            "mcap_cr": self.mcap_cr, "composite": self.composite, "coverage": round(self.coverage, 2),
            "factors": {k: (round(v, 1) if v is not None else None) for k, v in self.pct.items()},
            "raw": {k: (round(v, 4) if isinstance(v, float) else v) for k, v in self.raw.items()},
            "quality_score": ((fr.get("scores") or {}).get("quality") or {}).get("score"),
            "growth_score": ((fr.get("scores") or {}).get("growth") or {}).get("score"),
            "valuation_score": ((fr.get("scores") or {}).get("valuation") or {}).get("score"),
            "multiples": {k: round(v, 2) for k, v in mult.items() if v is not None},
            "fair_value": val.get("fair_value_range"),
            "technical_score": (tr.get("score") or {}).get("value"), "stance": tr.get("stance"),
            "levels": tr.get("levels"),
            "data_quality": (fr.get("data_quality") or {}).get("grade"),
            "red_flags": fr.get("red_flags", []), "notes": self.notes, "concerns": self.concerns,
        }


@dataclass
class ScanResult:
    run_id: int | None
    universe: str
    universe_size: int
    strategy: dict
    started_at: str
    finished_at: str
    candidates: list[Candidate]
    sector_strength: list[dict]
    timings: dict[str, float]
    data_as_of: str | None
    notes: list[str] = field(default_factory=list)

    def counts(self) -> dict:
        c = {"failed": 0, "excluded": 0, "ranked": 0}
        for x in self.candidates:
            c[x.status] = c.get(x.status, 0) + 1
        return c

    def ranked(self) -> list[Candidate]:
        return sorted([c for c in self.candidates if c.status == "ranked"],
                      key=lambda c: -(c.composite or 0))

    def to_dict(self, top: int = 25) -> dict:
        counts = self.counts()
        analysed = counts["ranked"] + counts["excluded"]
        ranked = self.ranked()
        by_stage: dict[str, dict[str, int]] = {}
        for c in self.candidates:
            if c.status in ("failed", "excluded"):
                for r in c.reasons[:1]:
                    key = r.split(":")[0]
                    by_stage.setdefault(c.stage, {}).setdefault(key, 0)
                    by_stage[c.stage][key] += 1
        sectors: dict[str, int] = {}
        for c in ranked[:top]:
            sectors[c.inst.industry] = sectors.get(c.inst.industry, 0) + 1
        return {
            "run_id": self.run_id, "universe": self.universe, "universe_size": self.universe_size,
            "strategy": self.strategy, "started_at": self.started_at, "finished_at": self.finished_at,
            "data_as_of": self.data_as_of,
            "coverage": {
                "analysed": analysed, "failed": counts["failed"], "excluded": counts["excluded"],
                "ranked": counts["ranked"],
                "statement": f"analysed {analysed} of {self.universe_size} instruments in {self.universe}; "
                             f"{counts['failed']} could not be analysed because data was unavailable",
                "complete": counts["failed"] == 0,
            },
            "exclusions_by_stage": by_stage,
            "failed": [{"symbol": c.inst.symbol, "stage": c.stage, "reason": c.reasons[0] if c.reasons else ""}
                       for c in self.candidates if c.status == "failed"],
            "excluded": [{"symbol": c.inst.symbol, "stage": c.stage, "reasons": c.reasons}
                         for c in self.candidates if c.status == "excluded"],
            "top": [dict(c.summary(), rank=i + 1) for i, c in enumerate(ranked[:top])],
            "sector_distribution_top": sectors,
            "sector_strength": self.sector_strength,
            "methodology": {
                "stages": STAGES,
                "ranking": "composite = sum of strategy weight x factor percentile within the analysed set; "
                           "value is ranked within each sector family; weights renormalised over available "
                           "factors and an instrument needs the strategy's minimum weight coverage",
                "weights_basis": "interpretable defaults, not fitted to returns",
            },
            "timings_seconds": {k: round(v, 2) for k, v in self.timings.items()},
            "notes": self.notes,
        }


def _pct_rank(values: dict[str, float | None], higher_is_better: bool = True) -> dict[str, float]:
    items = [(k, v) for k, v in values.items() if v is not None and np.isfinite(v)]
    if len(items) < 2:
        return {k: 50.0 for k, _ in items}
    arr = np.array([v for _, v in items], dtype=float)
    order = arr.argsort(kind="mergesort")
    ranks = np.empty(len(arr))
    ranks[order] = np.arange(len(arr))
    # average ranks for ties
    for val in np.unique(arr):
        m = arr == val
        if m.sum() > 1:
            ranks[m] = ranks[m].mean()
    pct = ranks / (len(arr) - 1) * 100.0
    if not higher_is_better:
        pct = 100.0 - pct
    return {k: float(p) for (k, _), p in zip(items, pct, strict=True)}


class Screener:
    def __init__(self, conn: sqlite3.Connection, store: PriceStore | None = None,
                 fetcher: Fetcher | None = None, profile: InvestmentProfile | None = None,
                 progress: Callable[[str, int, int, str], None] | None = None,
                 last_session: dt.date | None = None):
        self.conn = conn
        self.store = store or PriceStore(conn)
        self.fetcher = fetcher or default_fetcher()
        self.profile = profile or InvestmentProfile()
        self.progress = progress or (lambda stage, i, n, msg: None)
        self._last_session = last_session

    def last_session(self) -> dt.date:
        return self._last_session or self.store.last_session()

    # ------------------------------------------------------------ data

    def _refresh_prices(self, cands: list[Candidate], refresh: bool) -> None:
        last = self.last_session()
        if refresh:
            # cheap path first: one bhavcopy per missing session for symbols a few days behind
            behind: dict[str, dt.date] = {}
            for c in cands:
                m = self.store.meta(c.inst.yahoo)
                if m and m["last_day"] and m["status"] == "ok":
                    ld = dt.date.fromisoformat(m["last_day"])
                    if ld < last and np.busday_count(ld, last) <= 5:
                        behind[c.inst.yahoo] = ld
            if behind:
                day = min(behind.values())
                while day < last:
                    day += dt.timedelta(days=1)
                    if day.weekday() >= 5:
                        continue
                    try:
                        self.store.update_from_bhavcopy(day)
                    except Exception:  # noqa: BLE001  a missing day falls back to per-symbol refresh
                        pass
        n = len(cands)
        for i, c in enumerate(cands, 1):
            if refresh:
                r = self.store.refresh(c.inst.yahoo)
                self.progress("prices", i, n, f"{c.inst.symbol}: {r.status}")
                if r.status in ("failed", "empty"):
                    c.fail("liquidity", f"price history unavailable: {r.detail[:160]}")
            elif not self.store.meta(c.inst.yahoo):
                c.fail("liquidity", "price history not stored and refresh disabled")

    def _plan_fundamentals(self, cands: list[Candidate], refresh: bool) -> tuple[dict[str, Any], list[str]]:
        """Decide, on the main thread, which symbols need a network fetch."""
        status: dict[str, Any] = {}
        need: list[str] = []
        max_age = self.profile.fundamentals_max_age_days * 86400
        for c in cands:
            if c.inst.kind != "equity":
                continue
            stored = fs.last_fetch(self.conn, c.inst.yahoo)
            age = ((dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(stored)).total_seconds()
                   if stored else None)
            if stored and (age < max_age or not refresh):
                status[c.inst.yahoo] = "stored"
            elif not refresh:
                status[c.inst.yahoo] = fs.FundamentalsError("not stored and refresh disabled")
            else:
                need.append(c.inst.yahoo)
        return status, need

    def _fetch_fundamentals(self, symbols: list[str]) -> dict[str, Any]:
        """Network only, no database access, so it is safe in a worker thread."""
        out: dict[str, Any] = {}
        for sym in symbols:
            try:
                out[sym] = fs.fetch_yahoo(sym, self.fetcher)
            except fs.FundamentalsError as exc:
                out[sym] = exc
        return out

    # ------------------------------------------------------------ run

    def run(self, universe: un.Universe | str, strategy: str | strat.Strategy = "qarp",
            holdings: dict[str, float] | None = None, sector_weights: dict[str, float] | None = None,
            refresh: bool = True, limit: int | None = None, record: bool = True) -> ScanResult:
        t0 = time.time()
        timings: dict[str, float] = {}
        started = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        s = strategy if isinstance(strategy, strat.Strategy) else strat.get(strategy)
        uni = universe if isinstance(universe, un.Universe) else un.load(universe, self.fetcher,
                                                                         watchlist=self.profile.watchlist)
        insts = uni.instruments[:limit] if limit else uni.instruments
        cands = [Candidate(i) for i in insts]
        notes = list(uni.notes)
        if limit and limit < len(uni.instruments):
            notes.append(f"limited to the first {limit} of {len(uni.instruments)} instruments on request")
        timings["universe"] = time.time() - t0
        run_id = None
        if record:
            run_id = self.conn.execute(
                "INSERT INTO scan_runs(started_at, universe, strategy, status) VALUES (?,?,?,?)",
                (started, uni.name, s.name, "running")).lastrowid

        # ---- data: fundamentals in a worker thread while prices refresh here
        t = time.time()
        fetched, need = self._plan_fundamentals(cands, refresh)
        with ThreadPoolExecutor(max_workers=1) as pool:
            fut = pool.submit(self._fetch_fundamentals, need)
            self._refresh_prices(cands, refresh)
            if refresh:
                self.store.refresh("^NSEI")
            fetched.update(fut.result())
        for obj in fetched.values():
            if isinstance(obj, st.Financials):
                fs.save(self.conn, obj)
        timings["data"] = time.time() - t

        # ---- stage 2: liquidity and data quality
        t = time.time()
        last = self.last_session()
        bench = self.store.frame("^NSEI")
        pf = self.profile
        for c in cands:
            if not c.live:
                continue
            f = self.store.frame(c.inst.yahoo, start=last - dt.timedelta(days=900))
            if f.empty:
                c.fail("liquidity", "no stored prices")
                continue
            c.price = float(f["close"].iloc[-1])
            c.price_day = f.index[-1].date().isoformat()
            behind = int(np.busday_count(f.index[-1].date(), last)) if f.index[-1].date() < last else 0
            turnover = (f["close"] * f["volume"].fillna(0)).iloc[-20:].mean() / 1e7
            c.turnover_cr = round(float(turnover), 2)
            if behind > 3:
                c.exclude("liquidity", f"stale prices: last bar {c.price_day}, {behind} weekdays behind")
            elif len(f) < 120:
                c.exclude("liquidity", f"insufficient history: {len(f)} sessions")
            elif c.price < pf.min_price_inr:
                c.exclude("liquidity", f"penny stock: price Rs {c.price:.2f} below Rs {pf.min_price_inr:.0f}")
            elif turnover < pf.min_avg_turnover_cr:
                c.exclude("liquidity", f"illiquid: 20-day average turnover Rs {turnover:.2f} cr below "
                                       f"Rs {pf.min_avg_turnover_cr:.1f} cr")
            else:
                try:
                    c.technicals = ta.analyse(f, benchmark=bench, last_session=last)
                except ta.TechnicalDataError as exc:
                    c.exclude("liquidity", f"unreliable price data: {exc}")
        timings["liquidity"] = time.time() - t

        # ---- stages 3 to 5: fundamentals
        t = time.time()
        for c in cands:
            if not c.live:
                continue
            if c.inst.kind != "equity":
                c.notes.append("ETF: company fundamentals do not apply")
                continue
            res = fetched.get(c.inst.yahoo)
            if isinstance(res, Exception):
                c.fail("fundamentals", f"fundamentals unavailable: {res}")
                continue
            try:
                fin = fs.load(self.conn, c.inst.yahoo)
            except Exception as exc:
                c.fail("fundamentals", f"fundamentals unreadable: {exc}")
                continue
            if fin.is_empty():
                c.fail("fundamentals", "fundamentals unavailable: provider has no statements")
                continue
            has_dep = bool(fin.latest_annual() and fin.latest_annual().get("total_deposits"))
            cls = sec.classify(c.inst.industry, c.inst.name, has_deposits=has_dep)
            c.family = cls.family
            from ..fundamentals import valuation as vl
            rep = fa.analyse(fin, c.price, cls, assumptions=vl.Assumptions(
                risk_free=pf.risk_free_rate, equity_risk_premium=pf.equity_risk_premium), today=last)
            c.fundamentals = rep.to_dict()
            v = rep.valuation
            if v and v.market_cap:
                c.mcap_cr = round(v.market_cap / 1e7, 1)
            # stage 3: quality and health
            dq = rep.data_quality["grade"]
            if dq == "insufficient":
                c.exclude("fundamentals", "unreliable data: fewer than two annual periods")
                continue
            if c.mcap_cr is not None and c.mcap_cr < pf.min_market_cap_cr:
                c.exclude("fundamentals", f"small cap: market cap Rs {c.mcap_cr:,.0f} cr below "
                                          f"Rs {pf.min_market_cap_cr:,.0f} cr")
                continue
            high = [f for f in rep.flags if f["severity"] == "high"]
            fatal = [f for f in high if f["code"] in HEALTH_EXCLUDE or f["code"] == "high_leverage"
                     or f["code"] == "promoter_pledge"]
            if s.allow_loss_makers:
                fatal = [f for f in fatal if f["code"] == "negative_equity"]
            if fatal:
                c.exclude("fundamentals", "poor financial health: " + "; ".join(f["detail"] for f in fatal))
                continue
            de = rep.metrics.get("debt_to_equity")
            if de is not None and de > pf.max_debt_to_equity:
                c.exclude("fundamentals", f"excessive leverage: debt to equity {de:.2f}x")
                continue
            pledge = rep.metrics.get("promoter_pledge_pct")
            if pledge is not None and pledge > pf.max_promoter_pledge_pct:
                c.exclude("risk", f"governance: {pledge:.1f}% of promoter shares pledged")
                continue
            q = rep.quality.score
            if "min_quality" in s.filters and (q is None or q < s.filters["min_quality"]):
                c.exclude("fundamentals", f"quality below strategy floor: {q} < {s.filters['min_quality']}")
                continue
            # stage 4: growth
            g = rep.growth.score
            if "min_growth" in s.filters and (g is None or g < s.filters["min_growth"]):
                c.exclude("growth", f"growth below strategy floor: {g} < {s.filters['min_growth']}")
                continue
            # stage 5: valuation
            pe = v.get("pe") if v else None
            ni_neg = any(f["code"] == "loss_making" for f in rep.flags)
            if ni_neg and not s.allow_loss_makers:
                c.exclude("valuation", "loss-making: no earnings to value")
                continue
            if pe is not None and pe > pf.max_pe:
                c.exclude("valuation", f"extreme valuation: P/E {pe:.0f} above {pf.max_pe:.0f}")
                continue
            dy = v.get("dividend_yield") if v else None
            if "min_dividend_yield" in s.filters and (dy is None or dy < s.filters["min_dividend_yield"]):
                c.exclude("valuation", f"dividend yield below floor: {dy}")
                continue
            if dq == "limited":
                c.concerns.append("fundamental data quality is limited: " + ", ".join(
                    x["code"] for x in rep.data_quality.get("inconsistencies", [])[:3]) or
                    rep.data_quality["freshness"])
        timings["fundamentals"] = time.time() - t

        # ---- stages 6 and 7: technicals and risk
        t = time.time()
        ceiling = VOL_CEILING[pf.risk_tolerance]
        for c in cands:
            if not c.live or not c.technicals:
                continue
            tr = c.technicals
            if tr.get("status") != "ok":
                c.exclude("technical", "insufficient price history for technical analysis")
                continue
            if s.filters.get("require_uptrend") and tr.get("stance") != "uptrend":
                c.exclude("technical", f"strategy requires an uptrend; stance is {tr.get('stance')}")
                continue
            hv60 = tr["volatility"].get("hv60")
            if hv60 is not None and hv60 > ceiling:
                c.exclude("risk", f"excessive volatility: 60-day {hv60:.0%} above the {pf.risk_tolerance} "
                                  f"ceiling {ceiling:.0%}")
                continue
            if (tr.get("levels") or {}).get("extended_above_zone"):
                c.concerns.append("price extended above the technical entry zone")
        timings["technical_risk"] = time.time() - t

        # ---- stage 8: factors and sector-relative ranking
        t = time.time()
        live = [c for c in cands if c.live]
        for c in live:
            fr, tr = c.fundamentals or {}, c.technicals or {}
            sc = fr.get("scores") or {}
            mvals = ((fr.get("metrics") or {}).get("values") or {})
            mult = ((fr.get("valuation") or {}).get("multiples") or {})

            def mv(name: str, _m=mvals) -> float | None:
                x = _m.get(name)
                return x["value"] if x else None

            def mu(name: str, _m=mult) -> float | None:
                x = _m.get(name)
                return x["value"] if x and x.get("status") == "ok" else None

            q, g = (sc.get("quality") or {}), (sc.get("growth") or {})
            c.raw["quality"] = q.get("score") if (q.get("completeness") or 0) >= 0.4 else None
            c.raw["growth"] = g.get("score") if (g.get("completeness") or 0) >= 0.4 else None
            c.raw["earnings_yield"] = mu("earnings_yield")
            c.raw["fcf_yield"] = mu("fcf_yield")
            ev = mu("ev_ebitda")
            c.raw["ebitda_ev"] = 1 / ev if ev and ev > 0 else None
            pb = mu("pb")
            c.raw["book_yield"] = 1 / pb if pb and pb > 0 else None
            fv = (fr.get("valuation") or {}).get("fair_value_range") or {}
            c.raw["margin_of_safety"] = fv.get("margin_of_safety_at_price_pct")
            c.raw["dividend"] = mu("dividend_yield")
            mom = (tr.get("momentum") or {})
            rel = ((tr.get("relative") or {}).get("nifty") or {})
            c.raw["mom_12_1"] = mom.get("momentum_12_1")
            c.raw["excess_6m"] = rel.get("excess_6m_pp")
            c.raw["trend"] = (tr.get("score") or {}).get("value")
            c.raw["hv60"] = (tr.get("volatility") or {}).get("hv60")
            c.raw["accel"] = mv("earnings_acceleration") if mv("earnings_acceleration") is not None \
                else mv("quarterly_net_income_growth_yoy")
            roe = mv("roe")
            c.raw["recovery"] = None
            if roe is not None and roe < 12 and mv("quarterly_net_income_growth_yoy") is not None:
                c.raw["recovery"] = mv("quarterly_net_income_growth_yoy") + (mom.get("roc_63") or 0)
        P: dict[str, dict[str, float]] = {}
        ids = {c.inst.yahoo: c for c in live}

        def rank(name: str, hib: bool = True, within_family: bool = False) -> dict[str, float]:
            if not within_family:
                return _pct_rank({k: c.raw.get(name) for k, c in ids.items()}, hib)
            out: dict[str, float] = {}
            fams: dict[str, dict[str, float | None]] = {}
            for k, c in ids.items():
                fams.setdefault(c.family, {})[k] = c.raw.get(name)
            for _fam, vals in fams.items():
                if sum(1 for v in vals.values() if v is not None) >= 3:
                    out.update(_pct_rank(vals, hib))
            return out

        for name in ("quality", "growth", "trend", "dividend", "accel", "recovery"):
            P[name] = rank(name)
        P["low_vol"] = rank("hv60", hib=False)
        mom_parts = [rank("mom_12_1"), rank("excess_6m")]
        val_parts = [rank("earnings_yield", within_family=True), rank("fcf_yield", within_family=True),
                     rank("ebitda_ev", within_family=True), rank("book_yield", within_family=True),
                     rank("margin_of_safety", within_family=True)]
        for c in live:
            k = c.inst.yahoo
            for name in ("quality", "growth", "trend", "dividend", "accel", "recovery", "low_vol"):
                if k in P[name]:
                    c.pct[name] = P[name][k]
            m = [p[k] for p in mom_parts if k in p]
            if m:
                c.pct["momentum"] = float(np.mean(m))
            vv = [p[k] for p in val_parts if k in p]
            if len(vv) >= 2:
                c.pct["value"] = float(np.mean(vv))
        # sector momentum: median 6-month excess return by NSE industry
        by_ind: dict[str, list[float]] = {}
        for c in live:
            if c.raw.get("excess_6m") is not None:
                by_ind.setdefault(c.inst.industry, []).append(c.raw["excess_6m"])
        strength = sorted([{"industry": k, "members": len(v), "median_excess_6m_pp": round(float(np.median(v)), 2)}
                           for k, v in by_ind.items() if len(v) >= 2],
                          key=lambda x: -x["median_excess_6m_pp"])
        top_n = int(s.filters.get("sector_momentum_top_n", 0))
        if top_n:
            keep = {x["industry"] for x in strength[:top_n]}
            for c in live:
                if c.inst.industry not in keep:
                    c.exclude("sector", f"sector not among the {top_n} strongest by 6-month relative return")
        timings["sector"] = time.time() - t

        # ---- stage 9: suitability
        holdings = {k.upper(): v for k, v in (holdings or {}).items()}
        sector_weights = sector_weights or {}
        for c in cands:
            if not c.live:
                continue
            w = holdings.get(c.inst.yahoo) or holdings.get(c.inst.symbol)
            if w is not None:
                c.notes.append(f"already held at {w:.1f}% of the portfolio")
                if w >= pf.max_position_pct:
                    c.concerns.append(f"already at or above the {pf.max_position_pct:.0f}% position limit")
            sw = sector_weights.get(c.inst.industry)
            if sw is not None and sw >= pf.max_sector_pct:
                c.concerns.append(f"{c.inst.industry} is already {sw:.1f}% of the portfolio, at the "
                                  f"{pf.max_sector_pct:.0f}% sector limit")

        # ---- stage 10: composite
        weights = s.normalised()
        for c in cands:
            if not c.live:
                continue
            avail = {f: w for f, w in weights.items() if f in c.pct}
            c.coverage = sum(avail.values())
            if c.coverage < s.min_weight_coverage:
                missing = [f for f in weights if f not in c.pct]
                c.exclude("ranking", f"insufficient factor data: missing {', '.join(missing)}")
                continue
            c.composite = round(sum(c.pct[f] * w for f, w in avail.items()) / c.coverage, 2)
            c.status, c.stage = "ranked", "ranking"
            contrib = sorted(avail, key=lambda f: -c.pct[f] * avail[f])
            c.reasons = [f"{f} at percentile {c.pct[f]:.0f}" for f in contrib[:3]]
            for f in avail:
                if c.pct[f] < 25:
                    c.concerns.append(f"weak {f}: percentile {c.pct[f]:.0f}")
        finished = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        timings["total"] = time.time() - t0
        result = ScanResult(run_id, uni.name, len(insts), s.to_dict(), started, finished, cands, strength,
                            timings, last.isoformat(), notes)
        if record and run_id is not None:
            self._record(run_id, result)
        return result

    def _record(self, run_id: int, result: ScanResult) -> None:
        with db.transaction(self.conn):
            self.conn.executemany(
                "INSERT OR REPLACE INTO scan_items(run_id, symbol, stage, status, score, detail_json) "
                "VALUES (?,?,?,?,?,?)",
                [(run_id, c.inst.yahoo, c.stage, c.status, c.composite, json.dumps(c.summary(), default=str))
                 for c in result.candidates])
            d = result.to_dict()
            d.pop("top", None)
            self.conn.execute("UPDATE scan_runs SET finished_at=?, status=?, summary_json=? WHERE id=?",
                              (result.finished_at, "complete" if d["coverage"]["complete"] else "partial",
                               json.dumps(d, default=str), run_id))


def load_run(conn: sqlite3.Connection, run_id: int | None = None) -> dict | None:
    row = (conn.execute("SELECT * FROM scan_runs WHERE id=?", (run_id,)).fetchone() if run_id else
           conn.execute("SELECT * FROM scan_runs WHERE status IN ('complete','partial') "
                        "ORDER BY id DESC LIMIT 1").fetchone())
    if not row:
        return None
    out = json.loads(row["summary_json"] or "{}")
    items = conn.execute("SELECT detail_json FROM scan_items WHERE run_id=? AND status='ranked' "
                         "ORDER BY score DESC", (row["id"],)).fetchall()
    out["top"] = [dict(json.loads(r[0]), rank=i + 1) for i, r in enumerate(items)]
    out["run_id"] = row["id"]
    out["status"] = row["status"]
    return out
