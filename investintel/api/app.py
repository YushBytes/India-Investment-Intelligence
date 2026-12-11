"""The dashboard API. Local-first: it listens on 127.0.0.1 unless told otherwise.

Binding to any other address requires III_TOKEN to be set, and then every
API request must carry it in the X-III-Token header. There is no endpoint
that places an order. Transactions recorded here are the owner's own record
of trades they made themselves.

Long-running work (a market scan, a research run, model training) runs as a
background job with its own database connection; the browser polls
/api/jobs/{id}.
"""

from __future__ import annotations

import datetime as dt
import ipaddress
import json
import os
import threading
import traceback
import uuid
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from .. import __version__, db
from ..agents.base import _jsonable

WEB = Path(__file__).resolve().parent.parent / "web"


def check_bind(host: str) -> None:
    try:
        loopback = host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = False
    if not loopback and not os.environ.get("III_TOKEN"):
        raise SystemExit(f"refusing to listen on {host} without III_TOKEN set: the dashboard shows private "
                         "portfolio data. Set III_TOKEN to a long random value, or use the default 127.0.0.1.")


class Jobs:
    def __init__(self) -> None:
        self.items: dict[str, dict] = {}
        self.lock = threading.Lock()

    def start(self, kind: str, fn, db_path: str | None) -> str:
        jid = uuid.uuid4().hex[:12]
        self.items[jid] = {"id": jid, "kind": kind, "status": "running", "started": db.now_iso(), "log": []}

        def runner() -> None:
            conn = db.connect(db_path) if db_path else db.connect()
            try:
                res = fn(conn, lambda m: self.items[jid]["log"].append(str(m)[:300]))
                self.items[jid].update(status="done", result=_jsonable(res))
            except Exception as exc:  # noqa: BLE001  a failed job reports, it does not crash the server
                self.items[jid].update(status="failed", error=f"{type(exc).__name__}: {exc}",
                                       trace=traceback.format_exc(limit=3)[-1200:])
            finally:
                self.items[jid]["finished"] = db.now_iso()
                from .. import logs
                logs.event("api.job", kind=kind, status=self.items[jid]["status"],
                           error=self.items[jid].get("error"))
                conn.close()
        threading.Thread(target=runner, daemon=True).start()
        return jid


def create_app(db_path: str | None = None, fetcher: Any = None, store_factory: Any = None) -> FastAPI:
    app = FastAPI(title="India Investment Intelligence", version=__version__, docs_url="/api/docs",
                  redoc_url=None)
    jobs = Jobs()
    token = os.environ.get("III_TOKEN")

    def conn():
        return db.connect(db_path) if db_path else db.connect()

    def store(c):
        from ..prices import PriceStore
        return store_factory(c) if store_factory else PriceStore(c)

    def ctx(c, portfolio: str = "main", refresh: bool = False, universe: str | None = None, limit: int | None = None):
        from ..agents.context import ResearchContext
        from ..profile import load
        return ResearchContext(c, profile=load(c), store=store(c), fetcher=fetcher, portfolio=portfolio,
                               refresh=refresh, universe=universe, scan_limit=limit)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if token and request.url.path.startswith("/api/") and request.headers.get("x-iii-token") != token:
            return JSONResponse({"detail": "missing or wrong X-III-Token"}, status_code=401)
        resp = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Content-Security-Policy"] = ("default-src 'self'; img-src 'self' data:; style-src 'self'; "
                                                   "script-src 'self'; connect-src 'self'")
        resp.headers["Referrer-Policy"] = "no-referrer"
        return resp

    def ok(x: Any) -> JSONResponse:
        return JSONResponse(_jsonable(x))

    # ------------------------------------------------------------- system

    @app.get("/api/health")
    def health():
        c = conn()
        try:
            from ..net import default_fetcher
            return ok({"version": __version__, "schema": db.current_version(c),
                       "price_symbols": c.execute("SELECT COUNT(*) FROM price_meta").fetchone()[0],
                       "newest_bar": c.execute("SELECT MAX(last_day) FROM price_meta").fetchone()[0],
                       "sources": (fetcher or default_fetcher()).health(), "time": db.now_iso(),
                       "execution": "none: this system never places orders"})
        finally:
            c.close()

    @app.get("/api/jobs/{jid}")
    def job(jid: str):
        if jid not in jobs.items:
            raise HTTPException(404, "no such job")
        return ok(jobs.items[jid])

    # ------------------------------------------------------------- market

    @app.get("/api/market")
    def market(refresh: bool = False):
        from ..agents.specialists import MarketIntelligenceAgent
        c = conn()
        try:
            f = MarketIntelligenceAgent().run(ctx(c, refresh=refresh), "market")
            return ok(f.to_dict())
        finally:
            c.close()

    # ---------------------------------------------------------- screening

    @app.get("/api/scan/latest")
    def scan_latest():
        from ..screener import pipeline
        c = conn()
        try:
            return ok(pipeline.load_run(c) or {"status": "none", "reason": "no scan has been run yet"})
        finally:
            c.close()

    @app.post("/api/scan")
    def scan_start(body: dict = Body(default={})):
        from ..profile import load
        from ..screener import pipeline

        def work(c, log):
            pf = load(c)
            res = pipeline.Screener(c, store(c), fetcher, pf,
                                    progress=lambda st, i, n, m: log(f"{st} {i}/{n}") if i % 25 == 0 else None
                                    ).run(body.get("universe") or pf.universe, body.get("strategy") or pf.strategies[0],
                                          limit=body.get("limit"), refresh=body.get("refresh", True))
            return res.to_dict(top=50)
        return ok({"job": jobs.start("scan", work, db_path)})

    # ------------------------------------------------------------- stock

    @app.get("/api/stock/{symbol}")
    def stock(symbol: str, refresh: bool = False, days: int = 750):
        from ..prices import key
        from ..technicals import indicators as ind
        c = conn()
        try:
            sym = key(symbol)
            cx = ctx(c, refresh=refresh)
            f = store(c).frame(sym, start=dt.date.today() - dt.timedelta(days=days))
            series = []
            if not f.empty:
                full = store(c).frame(sym)   # averages need history before the window shown
                s50 = ind.sma(full["aclose"], 50).reindex(f.index)
                s200 = ind.sma(full["aclose"], 200).reindex(f.index)
                series = [{"d": d.date().isoformat(), "c": round(float(cl), 2),
                           "s50": None if v50 != v50 else round(float(v50), 2),
                           "s200": None if v200 != v200 else round(float(v200), 2)}
                          for d, cl, v50, v200 in zip(f.index, f["aclose"], s50, s200, strict=True)]
            return ok({"symbol": sym, "instrument": cx.instrument(sym), "series": series,
                       "fundamentals": cx.fundamentals(sym), "technicals": cx.technicals(sym),
                       "news": cx.news(sym, fetch=refresh),
                       "recommendations": [dict(r) | {"detail_json": None} for r in c.execute(
                           "SELECT created_at, action, price_at, price_time, entry_low, entry_high, max_price, "
                           "quantity, review_date FROM recommendations WHERE symbol=? ORDER BY id DESC LIMIT 20",
                           (sym,))]})
        finally:
            c.close()

    @app.post("/api/analyze")
    def analyze(body: dict = Body(...)):
        from ..agents import orchestrator
        sym = str(body.get("symbol", "")).strip()
        if not sym:
            raise HTTPException(400, "symbol required")
        pname = body.get("portfolio", "main")

        def work(c, log):
            return orchestrator.run(ctx(c, pname, refresh=True), symbols=[sym], scan=False)
        return ok({"job": jobs.start("analyze", work, db_path)})

    # ---------------------------------------------------------- portfolio

    @app.get("/api/portfolio")
    def portfolio(name: str = "main", perf: bool = True):
        from ..portfolio import analytics as an, ledger as lg
        from ..profile import load
        c = conn()
        try:
            pid = lg.portfolio_id(c, name)
            st = store(c)
            out = {"valuation": an.valuation(c, pid, st), "transactions": lg.transactions(c, pid),
                   "portfolios": lg.list_portfolios(c), "consistency": lg.consistency(c, pid)}
            if perf:
                out["performance"] = an.performance(c, pid, st, load(c).benchmark)
            return ok(out)
        finally:
            c.close()

    @app.post("/api/portfolio/transactions")
    def add_txn(body: dict = Body(...)):
        from ..portfolio import importer, ledger as lg
        c = conn()
        try:
            pid = lg.portfolio_id(c, body.get("portfolio", "main"))
            row = {k: str(v) for k, v in body.items() if v is not None and k != "portfolio"}
            try:
                tid = lg.add(c, pid, importer.to_txn(row))
            except (ValueError, lg.LedgerError) as exc:
                raise HTTPException(400, str(exc)) from None
            return ok({"id": tid})
        finally:
            c.close()

    @app.delete("/api/portfolio/transactions/{tid}")
    def del_txn(tid: int, name: str = "main"):
        from ..portfolio import ledger as lg
        c = conn()
        try:
            try:
                lg.delete(c, lg.portfolio_id(c, name), tid)
            except lg.LedgerError as exc:
                raise HTTPException(400, str(exc)) from None
            return ok({"deleted": tid})
        finally:
            c.close()

    @app.post("/api/portfolio/import")
    def import_csv(body: dict = Body(...)):
        from ..portfolio import importer, ledger as lg
        text = str(body.get("csv", ""))
        if len(text) > importer.MAX_BYTES:
            raise HTTPException(413, "file too large")
        c = conn()
        try:
            pid = lg.portfolio_id(c, body.get("portfolio", "main"))
            return ok(importer.import_csv(c, pid, text if "\n" in text else text + "\n", body.get("mapping"),
                                          dry_run=bool(body.get("dry_run"))))
        finally:
            c.close()

    @app.post("/api/cash")
    def cash(body: dict = Body(...)):
        from ..portfolio import ledger as lg
        c = conn()
        try:
            pid = lg.portfolio_id(c, body.get("portfolio", "main"))
            action, amount = body.get("action"), float(body.get("amount", 0))
            try:
                {"set": lg.set_cash, "deposit": lg.deposit, "withdraw": lg.withdraw}[action](c, pid, amount)
            except KeyError:
                raise HTTPException(400, "action must be set, deposit or withdraw") from None
            except lg.LedgerError as exc:
                raise HTTPException(400, str(exc)) from None
            return ok(lg.cash(c, pid))
        finally:
            c.close()

    # ----------------------------------------------------------- research

    @app.get("/api/research/latest")
    def research_latest():
        from ..agents import orchestrator
        c = conn()
        try:
            return ok(orchestrator.load(c) or {"status": "none", "reason": "no research run yet"})
        finally:
            c.close()

    @app.get("/api/research/runs")
    def research_runs():
        c = conn()
        try:
            return ok([dict(r) for r in c.execute("SELECT id, started_at, finished_at, kind, subject, status "
                                                  "FROM research_runs ORDER BY id DESC LIMIT 50")])
        finally:
            c.close()

    @app.get("/api/research/{run_id}/agents")
    def research_agents(run_id: int):
        from ..agents import orchestrator
        c = conn()
        try:
            return ok(orchestrator.agent_log(c, run_id))
        finally:
            c.close()

    @app.post("/api/research")
    def research_start(body: dict = Body(default={})):
        from ..agents import orchestrator

        def work(c, log):
            log("research run started")
            rep = orchestrator.run(ctx(c, body.get("portfolio", "main"), refresh=body.get("refresh", True),
                                       universe=body.get("universe"), limit=body.get("limit")),
                                   shortlist=int(body.get("shortlist", 6)), scan=body.get("scan", True))
            return {"run_id": rep["run_id"], "elapsed_seconds": rep["elapsed_seconds"]}
        return ok({"job": jobs.start("research", work, db_path)})

    @app.get("/api/report/latest", response_class=PlainTextResponse)
    def report_latest(fmt: str = "md"):
        from ..agents import orchestrator
        from ..reports import render
        c = conn()
        try:
            rep = orchestrator.load(c)
            if not rep:
                raise HTTPException(404, "no research run yet")
            md = render.markdown(rep)
            if fmt == "html":
                from fastapi.responses import HTMLResponse
                return HTMLResponse(render.html_doc(md, "Investment research"))
            return PlainTextResponse(md)
        finally:
            c.close()

    @app.get("/api/recommendations")
    def recommendations(limit: int = 200):
        from ..agents import orchestrator
        c = conn()
        try:
            rows = [dict(r) for r in c.execute("SELECT id, research_run_id, created_at, symbol, action, price_at, "
                                               "price_time, entry_low, entry_high, max_price, quantity, review_date "
                                               "FROM recommendations ORDER BY id DESC LIMIT ?", (limit,))]
            return ok({"rows": rows, "track_record": orchestrator.track_record(c, store(c))})
        finally:
            c.close()

    @app.get("/api/alerts")
    def alerts_view(name: str = "main"):
        from .. import alerts
        c = conn()
        try:
            return ok(alerts.check(c, store(c), portfolio=name))
        finally:
            c.close()

    # -------------------------------------------------------------- quant

    @app.get("/api/models")
    def models():
        from ..quant import registry
        from .. import paths
        c = conn()
        try:
            reports = sorted(paths.reports_dir().glob("quant-research-*.json"))
            latest = json.loads(reports[-1].read_text(encoding="utf-8")) if reports else None
            if latest:
                for cand in latest.get("candidates", {}).values():
                    cand.pop("folds", None)
            return ok({"models": [{k: m[k] for k in ("id", "name", "created_at", "horizon_days", "status", "reasons")}
                                  | {"summary": m["metrics"].get("summary")} for m in registry.list_models(c)],
                       "latest_research": latest})
        finally:
            c.close()

    @app.post("/api/models/train")
    def models_train(body: dict = Body(default={})):
        from ..quant import research

        def work(c, log):
            st = store(c)
            syms = [s for s in st.stored_symbols() if s.endswith(".NS")]
            out = research.train(c, st, syms, int(body.get("horizon", 6)), progress=log)
            for cand in out.get("candidates", {}).values():
                cand.pop("folds", None)
            return out
        return ok({"job": jobs.start("train", work, db_path)})

    # ------------------------------------------------------------ settings

    @app.get("/api/profile")
    def get_profile():
        from ..profile import InvestmentProfile, load
        c = conn()
        try:
            return ok({"profile": load(c).model_dump(),
                       "schema": InvestmentProfile.model_json_schema()["properties"]})
        finally:
            c.close()

    @app.put("/api/profile")
    def put_profile(body: dict = Body(...)):
        from pydantic import ValidationError

        from ..profile import update
        c = conn()
        try:
            try:
                return ok(update(c, **body).model_dump())
            except ValidationError as exc:
                raise HTTPException(400, "; ".join(e["msg"] for e in exc.errors())) from None
        finally:
            c.close()

    @app.get("/api/costs")
    def costs():
        from ..risk import costs as cs
        c = conn()
        try:
            s = cs.load(c)
            return ok({"schedule": s.raw, "example_buy_10000": cs.charges(s, "BUY", 10000),
                       "example_sell_10000": cs.charges(s, "SELL", 10000)})
        finally:
            c.close()

    # ----------------------------------------------------------------- web

    if WEB.exists():
        app.mount("/static", StaticFiles(directory=str(WEB)), name="static")

    @app.get("/")
    def index():
        return FileResponse(str(WEB / "index.html"))

    return app
