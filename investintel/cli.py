"""The `iii` command line. Every command is research or record-keeping; none trades.

    iii doctor                       check the installation, storage and data sources
    iii update [--universe U]        refresh prices, fundamentals and news
    iii market                       today's market verdict
    iii scan [--strategy S]          screen the configured universe
    iii analyze SYMBOL               research one stock with every agent
    iii plan                         the full daily plan (writes a report)
    iii portfolio show|add|import|txns|delete|perf
    iii cash show|set|deposit|withdraw
    iii report [--format md|html|json]
    iii models train|list            quantitative research
    iii backtest                     strategy backtests (part of models train)
    iii profile show|set KEY=VALUE
    iii fundamentals import FILE     manual statements or promoter/NPA data
    iii export recommendations|transactions
    iii backup | iii restore FILE
    iii alerts                       entry-zone, invalidation and review alerts
    iii serve                        the local dashboard

  Claude Code research support (V2):
    iii session                      IST time, NSE session, data and portfolio freshness
    iii tool NAME [SYMBOL...]        one deterministic engine as JSON (fundamentals, technicals,
                                     valuation, news, quant, market, portfolio, risk, charges, allocate)
    iii evidence add|list|check      the evidence registry
    iii research start|record-agent|gate|audit|status-block|check-report|finish|show|history|schemas
    iii thesis review [SYMBOL]       past recommendations against NIFTY 50
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

from . import __version__, db, paths


def _conn():
    return db.connect()


def _print(obj) -> None:
    print(json.dumps(obj, indent=1, default=str))


def _pf(args):
    from .portfolio import ledger as lg
    return lg.portfolio_id(args.conn, args.portfolio)


def _emit(obj, out: str | None, summary=None) -> None:
    """Print JSON, or save the full JSON to a file outside the repository and print a summary.

    Agents run one command per Bash call (no shell redirection), so large
    outputs are saved by the command itself.
    """
    if not out:
        _print(obj)
        return
    target = Path(out).expanduser()
    if paths.inside_repo(target):
        raise ValueError(f"refusing to write {target} inside the repository; use the run directory under III_HOME")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(obj, indent=1, default=str), encoding="utf-8")
    _print({"saved_to": str(target), "bytes": target.stat().st_size, **(summary or {})})


def _date(s: str | None) -> dt.date:
    return dt.date.fromisoformat(s) if s else dt.date.today()


# ------------------------------------------------------------------ commands

def cmd_doctor(args) -> int:
    from .net import default_fetcher
    ok = True
    print(f"India Investment Intelligence {__version__}, Python {sys.version.split()[0]}")
    for mod in ("numpy", "pandas", "scipy", "sklearn", "fastapi", "uvicorn", "pydantic"):
        try:
            m = __import__(mod)
            print(f"  ok    {mod} {getattr(m, '__version__', '')}")
        except ImportError:
            print(f"  FAIL  {mod} not installed (run setup.ps1 or pip install -r requirements.txt)")
            ok = False
    home = paths.home()
    print(f"  ok    data folder {home} (outside the repository: {not paths.inside_repo(home)})")
    conn = args.conn
    print(f"  ok    database schema version {db.current_version(conn)} of {db.LATEST}")
    if args.integrity:   # a full scan: minutes on a large price store, so on request
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        print(f"  {'ok  ' if integrity == 'ok' else 'FAIL'}  database integrity {integrity}")
        ok &= integrity == "ok"
    else:
        print("  info  database integrity not scanned (add --integrity for a full check)")
    n = conn.execute("SELECT COUNT(*) FROM price_meta").fetchone()[0]
    last = conn.execute("SELECT MAX(last_day) FROM price_meta").fetchone()[0]
    print(f"  info  {n} symbols in the price store, newest bar {last}")
    from .portfolio import ledger as lg
    c = lg.cash(conn, _pf(args))
    print(f"  info  portfolio '{args.portfolio}': cash {'confirmed' if c['confirmed'] else 'NOT confirmed'}")
    if args.live:
        from .sources import universe as un
        from .macro import market as mk
        f = default_fetcher()
        for label, fn in (("NSE constituent file", lambda: len(un.load_index("nifty50", f))),
                          ("Yahoo chart (NIFTY 50)", lambda: len(mk.series("^NSEI", f))),
                          ("Yahoo fundamentals (TCS)", lambda: len(__import__(
                              "investintel.sources.fundamentals", fromlist=["x"]).fetch_yahoo("TCS.NS", f).annual))):
            try:
                print(f"  ok    {label}: {fn()} rows")
            except Exception as exc:  # noqa: BLE001  diagnostics report every failure
                ok = False
                print(f"  FAIL  {label}: {exc}")
    print("all checks passed" if ok else "some checks failed")
    return 0 if ok else 1


def cmd_update(args) -> int:
    from . import prices
    from .profile import load as load_profile
    from .sources import fundamentals as fs, universe as un
    from .news import ingest
    pf = load_profile(args.conn)
    uni = un.load(args.universe or pf.universe, watchlist=pf.watchlist)
    store = prices.PriceStore(args.conn)
    syms = [i.yahoo for i in uni.instruments][: args.limit or None]
    extra = ["^NSEI", pf.benchmark]
    from .portfolio import ledger as lg
    extra += list(lg.replay(args.conn, _pf(args)).holdings)
    todo = list(dict.fromkeys(extra + syms))
    print(f"refreshing prices for {len(todo)} instruments ({uni.name})")
    res = prices.refresh_many(store, todo, full=args.full,
                              progress=lambda i, n, r: print(f"  {i}/{n} {r.symbol} {r.status}") if i % 50 == 0 or i == n
                              else None)
    print(json.dumps(res.summary()))
    if not args.prices_only:
        print("refreshing fundamentals (stored copies younger than "
              f"{pf.fundamentals_max_age_days} days are reused)")
        failed = 0
        for i, inst in enumerate(uni.instruments[: args.limit or None], 1):
            if inst.kind != "equity":
                continue
            try:
                fs.get_financials(args.conn, inst.yahoo, max_age_days=pf.fundamentals_max_age_days)
            except fs.FundamentalsError:
                failed += 1
            if i % 50 == 0:
                print(f"  {i}/{len(uni.instruments)}")
        print(f"fundamentals: {failed} unavailable")
        rep = ingest.ingest(args.conn, [], [i.to_dict() for i in uni.instruments])
        print(f"news: {rep['new']} new items; failed sources: {rep['failed_sources'] or 'none'}")
    return 0


def _ctx(args, refresh=True):
    from .agents.context import ResearchContext
    from .profile import load as load_profile
    return ResearchContext(args.conn, profile=load_profile(args.conn), portfolio=args.portfolio, refresh=refresh,
                           universe=getattr(args, "universe", None), scan_limit=getattr(args, "limit", None))


def cmd_market(args) -> int:
    from .agents.specialists import MarketIntelligenceAgent
    f = MarketIntelligenceAgent().run(_ctx(args), "market")
    if args.json:
        _print(f.to_dict())
        return 0
    print(f"{f.conclusion}\n")
    for e in f.evidence:
        print(f"  - {e.claim}")
    sectors = f.detail.get("sectors") or []
    if sectors:
        print("\nSectors, 3-month change relative to NIFTY 50:")
        for s in sectors:
            print(f"  {s['index']:<28} {s['relative_3m_pp']:+6.2f} pp")
    for lim in f.limitations[:6]:
        print(f"  limitation: {lim}")
    return 0


def cmd_scan(args) -> int:
    from .profile import load as load_profile
    from .screener import pipeline
    pf = load_profile(args.conn)
    res = pipeline.Screener(args.conn, profile=pf,
                            progress=lambda st, i, n, m: print(f"  {st} {i}/{n}") if i % 50 == 0 or i == n else None
                            ).run(args.universe or pf.universe, args.strategy or pf.strategies[0], limit=args.limit,
                                  refresh=not args.no_refresh)
    d = res.to_dict(top=args.top)
    if args.json or args.out:
        compact = {k: v for k, v in d.items() if k != "excluded"}
        compact["excluded_count"] = len(d["excluded"])
        if args.out:
            _emit(d, args.out, summary=compact)
        else:
            _print(compact if args.compact else d)
        return 0
    print(d["coverage"]["statement"])
    print(f"strategy {d['strategy']['name']}: {d['strategy']['description']}\n")
    for r in d["top"]:
        print(f"{r['rank']:>3}. {r['symbol']:<12} {r['industry'][:24]:<24} {r['price']:>10.2f}  score {r['composite']:>6.2f}"
              f"  {'; '.join(r['reasons'][:2])}")
    print(f"\nexcluded {d['coverage']['excluded']}: " + json.dumps(d["exclusions_by_stage"]))
    return 0


def cmd_analyze(args) -> int:
    from .agents import orchestrator
    rep = orchestrator.run(_ctx(args), symbols=[args.symbol], scan=False)
    if args.json:
        _print(rep)
        return 0
    from .reports import render
    print(render.markdown(rep))
    return 0


def cmd_plan(args) -> int:
    from .agents import orchestrator
    from .reports import render
    rep = orchestrator.run(_ctx(args, refresh=not args.no_refresh), shortlist=args.shortlist, scan=not args.no_scan)
    path = render.write(rep, args.format)
    if args.format == "md":
        print(path.read_text(encoding="utf-8"))
    print(f"report written to {path}")
    return 0


def cmd_report(args) -> int:
    from .agents import orchestrator
    from .reports import render
    rep = orchestrator.load(args.conn, args.run)
    if not rep:
        print("no completed research run yet; run 'iii plan'")
        return 1
    path = render.write(rep, args.format)
    print(f"report written to {path}")
    return 0


def cmd_portfolio(args) -> int:
    from .portfolio import analytics as an, importer, ledger as lg
    from .prices import PriceStore
    pid = _pf(args)
    if args.action == "show":
        v = an.valuation(args.conn, pid, PriceStore(args.conn))
        if args.json:
            _print(v)
        else:
            for h in v["holdings"]:
                print(f"{h['symbol']:<14} {h['quantity']:>8g} avg {h['avg_cost']:>10.2f} price {h['price'] or 0:>10.2f} "
                      f"({h['price_date']}) P/L {h['unrealised'] or 0:>11,.2f} weight {h['weight_pct'] or 0:>6.2f}%")
            print(f"market value Rs {v['market_value']:,.2f}; cash Rs {v['cash']['available']:,.2f}"
                  + ("" if v["cash"]["confirmed"] else " (not confirmed)"))
            for ca in v["unrecorded_corporate_actions"]:
                print(f"WARNING {ca['symbol']}: {ca['action']}")
    elif args.action == "add":
        t = lg.Txn(_date(args.date), args.symbol, args.kind.upper(), args.quantity or 0, args.price or 0,
                   args.charges or 0, amount=args.amount or 0, note=args.note or "",
                   ratio=tuple(int(x) for x in args.ratio.split(":")) if args.ratio else None,
                   external_id=args.order_id or "")
        print(f"recorded transaction {lg.add(args.conn, pid, t)}")
    elif args.action == "import":
        _print(importer.import_csv(args.conn, pid, Path(args.file), args.map, dry_run=args.dry_run))
    elif args.action == "txns":
        for t in lg.transactions(args.conn, pid):
            print(f"{t['id']:>5} {t['trade_date']} {t['kind']:<8} {t['symbol']:<14} {t['quantity']:>8g} @ {t['price']:>10.2f}"
                  f" charges {t['charges']:.2f} {t['note']}")
    elif args.action == "delete":
        lg.delete(args.conn, pid, args.id)
        print(f"deleted transaction {args.id}")
    elif args.action == "perf":
        from .profile import load as load_profile
        _print(an.performance(args.conn, pid, PriceStore(args.conn), load_profile(args.conn).benchmark))
    return 0


def cmd_cash(args) -> int:
    from .portfolio import ledger as lg
    pid = _pf(args)
    if args.action == "set":
        lg.set_cash(args.conn, pid, args.amount)
    elif args.action == "deposit":
        lg.deposit(args.conn, pid, args.amount)
    elif args.action == "withdraw":
        lg.withdraw(args.conn, pid, args.amount)
    _print(lg.cash(args.conn, pid))
    return 0


def cmd_models(args) -> int:
    from .quant import registry, research
    from .prices import PriceStore
    if args.action == "list":
        for m in registry.list_models(args.conn):
            s = m["metrics"].get("summary", {})
            print(f"{m['id']:>4} {m['name']:<18} {m['status']:<12} AUC {s.get('auc_mean', float('nan')):.3f} "
                  f"horizon {m['horizon_days']}d  {m['reasons'][:100]}")
        return 0
    store = PriceStore(args.conn)
    syms = [s for s in store.stored_symbols() if s.endswith(".NS")]
    if not syms:
        print("no stored prices; run 'iii update' first")
        return 1
    out = research.train(args.conn, store, syms, args.horizon, backtests=not args.no_backtest, progress=print)
    print(f"\napproved model: {out.get('approved') or 'none'}")
    for name, c in out.get("candidates", {}).items():
        print(f"  {name:<18} {c['status']:<12} {'; '.join(c['reasons'])[:140]}")
    if out.get("backtests"):
        b = out["backtests"]
        print(f"\nbacktests from {b['start']}; survivorship bias estimate {b['survivorship_bias_estimate_cagr']}")
        print(b["how_to_read"])
        for k, v in b["results"].items():
            if v.get("cagr") is not None:
                print(f"  {k:<32} CAGR {v['cagr']:>7.2%}  vs equal-weight {v.get('excess_cagr_vs_equal_weight_universe', 0):>+7.2%}"
                      f"  max DD {v['max_drawdown']:>7.2%}")
    print(f"full report: {out.get('report_file')}")
    return 0


def cmd_profile(args) -> int:
    from . import profile as prof
    if args.action == "show":
        _print(prof.load(args.conn).model_dump())
        return 0
    changes = {}
    for kv in args.pairs:
        k, _, v = kv.partition("=")
        cur = prof.InvestmentProfile.model_fields.get(k)
        if cur is None:
            print(f"unknown setting {k}")
            return 1
        try:
            changes[k] = json.loads(v)
        except ValueError:
            changes[k] = v
    _print(prof.update(args.conn, **changes).model_dump())
    return 0


def cmd_fundamentals(args) -> int:
    from .sources import fundamentals as fs
    _print(fs.import_manual(args.conn, Path(args.file)).to_dict())
    return 0


def cmd_export(args) -> int:
    from .portfolio import ledger as lg
    from .reports import render
    if args.what == "transactions":
        rows = lg.transactions(args.conn, _pf(args))
    else:
        rows = [dict(r) for r in args.conn.execute("SELECT * FROM recommendations ORDER BY id DESC")]
    text = render.to_csv(rows)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"wrote {len(rows)} rows to {args.out}")
    else:
        print(text)
    return 0


def cmd_backup(args) -> int:
    print(f"backup written to {db.backup(args.conn)}")
    return 0


def cmd_restore(args) -> int:
    args.conn.close()
    print(f"restored {args.file} to {db.restore(Path(args.file))}")
    return 0


def cmd_alerts(args) -> int:
    from . import alerts
    from .prices import PriceStore
    found = alerts.check(args.conn, PriceStore(args.conn), portfolio=args.portfolio)
    if args.json:
        _print(found)
        return 0
    if not found:
        print("no alerts: no recommended entry zone, maximum price, invalidation or review date was triggered")
    for a in found:
        print(f"{a['alert']:<20} {a['symbol']:<14} {a['detail']} (close of {a['price_date']})")
    return 0


# ------------------------------------------------- claude-native research (V2)

def _read_json(path: str):
    if path == "-":
        return json.loads(sys.stdin.read())
    from .research.tools import load_json
    return load_json(path)


def cmd_session(args) -> int:
    from .research import session as ss
    _print(ss.prepare(args.conn, args.portfolio))
    return 0


def cmd_tool(args) -> int:
    from .research import tools as tl
    if args.name == "charges":
        if args.value is None:
            print("error: --value is required")
            return 2
        _print(tl.charges(args.conn, args.value, args.side, args.exchange))
        return 0
    if args.name == "allocate":
        if not args.file and not args.candidates:
            print("error: --candidates JSON or --file with the candidates is required")
            return 2
        data = json.loads(args.candidates) if args.candidates else _read_json(args.file)
        _print(tl.allocate(args.conn, data["candidates"] if isinstance(data, dict) else data, args.portfolio,
                           staged=not args.no_stage))
        return 0
    ctx = _ctx(args, refresh=not args.no_refresh)
    res = tl.run_engine(ctx, args.name, args.symbols, brief=args.brief)
    _emit(res, args.out, summary=tl.summarise(res) if args.out else None)
    return 0


def cmd_evidence(args) -> int:
    from .research import evidence as ev
    if args.action == "add":
        data = _read_json(args.file)
        records = data if isinstance(data, list) else data.get("evidence", [data]) if isinstance(data, dict) else []
        res = ev.add_many(args.conn, records, run_id=args.run, agent=args.agent)
        _print(res)
        return 1 if res["refused"] and not res["stored"] else 0
    if args.action == "check":
        data = _read_json(args.file)
        records = data if isinstance(data, list) else data.get("evidence", [data])
        out = []
        for r in records:
            try:
                derived, issues = ev.validate(ev.EvidenceRecord(**r))
                out.append({"claim": r.get("claim", "")[:100], **derived, "issues": issues})
            except ValueError as exc:
                out.append({"claim": str(r.get("claim", ""))[:100], "issues": [{"severity": "error",
                                                                                 "message": str(exc)}]})
        _print(out)
        return 0
    if args.run is None:
        print("error: --run is required")
        return 2
    _print(ev.for_run(args.conn, args.run, args.entity))
    return 0


def cmd_research(args) -> int:
    from .research import gates as gt, memory as mem, report as rp
    a = args.action
    if a == "start":
        res = mem.start_run(args.conn, args.mode, args.workflow, args.request or "", args.universe, args.portfolio)
        _print(res)
        return 0
    if a == "history":
        _print(mem.history(args.conn, args.limit))
        return 0
    if a == "schemas":
        from .research import schemas
        for p in schemas.export():
            print(f"wrote {p}")
        return 0
    if args.run is None:
        print("error: --run is required")
        return 2
    if a == "record-agent":
        out = _read_json(args.file) if args.file else {}
        _print(mem.record_agent(args.conn, args.run, args.agent, args.status, out, args.summary or "",
                                args.evidence_quality))
    elif a == "gate":
        res = gt.evaluate(args.conn, _read_json(args.file))
        target = Path(args.out) if args.out else mem.run_dir(args.run) / "gates.json"
        target.write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
        _print(res)
        print(f"gate result written to {target}")
    elif a == "audit":
        _print(mem.audit(args.conn, args.run))
    elif a == "status-block":
        print(rp.status_block(mem.get_run(args.conn, args.run), mem.audit(args.conn, args.run)))
    elif a == "check-report":
        run = mem.get_run(args.conn, args.run)
        _print(rp.check(Path(args.report).read_text(encoding="utf-8"), mem.audit(args.conn, args.run), run["mode"]))
    elif a == "finish":
        gates = None
        if args.gates:
            gates = _read_json(args.gates)
        elif (mem.run_dir(args.run) / "gates.json").exists():
            gates = _read_json(str(mem.run_dir(args.run) / "gates.json"))
        coverage = _read_json(args.coverage) if args.coverage else None
        _print(mem.finish_run(args.conn, args.run, args.report, coverage, args.limitation or [], gates))
    elif a == "show":
        _print(mem.show(args.conn, args.run))
    return 0


def cmd_thesis(args) -> int:
    from .research import memory as mem
    _print(mem.review_theses(args.conn, args.symbol, include_closed=args.all))
    return 0


def cmd_serve(args) -> int:
    import uvicorn
    from .api.app import create_app, check_bind
    check_bind(args.host)
    print(f"dashboard at http://{args.host}:{args.port}  (Ctrl+C to stop)")
    uvicorn.run(create_app(), host=args.host, port=args.port, log_level="warning")
    return 0


# --------------------------------------------------------------------- parser

def build() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="iii", description="India Investment Intelligence: research only, never trades")
    p.add_argument("--portfolio", default="main", help="portfolio name (default main)")
    p.add_argument("--home", help="data folder for this command (overrides III_HOME; must be outside the repository)")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("doctor", help="check installation, storage and sources")
    s.add_argument("--live", action="store_true", help="also probe the data sources over the network")
    s.add_argument("--integrity", action="store_true", help="run a full database integrity scan")
    s.set_defaults(fn=cmd_doctor)
    s = sub.add_parser("update", help="refresh prices, fundamentals and news")
    s.add_argument("--universe")
    s.add_argument("--limit", type=int)
    s.add_argument("--full", action="store_true", help="re-fetch full price history")
    s.add_argument("--prices-only", action="store_true")
    s.set_defaults(fn=cmd_update)
    s = sub.add_parser("market", help="market verdict")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_market)
    s = sub.add_parser("scan", help="screen the universe")
    s.add_argument("--universe")
    s.add_argument("--strategy")
    s.add_argument("--limit", type=int)
    s.add_argument("--top", type=int, default=25)
    s.add_argument("--no-refresh", action="store_true")
    s.add_argument("--json", action="store_true")
    s.add_argument("--compact", action="store_true", help="JSON without the per-instrument exclusion list")
    s.add_argument("--out", help="save the full JSON here (outside the repository) and print a compact summary")
    s.set_defaults(fn=cmd_scan)
    s = sub.add_parser("analyze", help="research one stock")
    s.add_argument("symbol")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_analyze)
    s = sub.add_parser("plan", help="the daily investment plan")
    s.add_argument("--universe")
    s.add_argument("--limit", type=int)
    s.add_argument("--shortlist", type=int, default=6)
    s.add_argument("--no-scan", action="store_true")
    s.add_argument("--no-refresh", action="store_true")
    s.add_argument("--format", choices=["md", "html", "json"], default="md")
    s.set_defaults(fn=cmd_plan)
    s = sub.add_parser("report", help="write the latest research run as a report")
    s.add_argument("--run", type=int)
    s.add_argument("--format", choices=["md", "html", "json"], default="html")
    s.set_defaults(fn=cmd_report)
    s = sub.add_parser("portfolio", help="holdings and transactions")
    s.add_argument("action", choices=["show", "add", "import", "txns", "delete", "perf"])
    s.add_argument("symbol", nargs="?")
    s.add_argument("kind", nargs="?", help="BUY, SELL, DIVIDEND, SPLIT or BONUS")
    s.add_argument("--quantity", type=float)
    s.add_argument("--price", type=float)
    s.add_argument("--charges", type=float)
    s.add_argument("--amount", type=float, help="dividend received")
    s.add_argument("--ratio", help="split or bonus, new:old, e.g. 2:1")
    s.add_argument("--date")
    s.add_argument("--note")
    s.add_argument("--order-id")
    s.add_argument("--file")
    s.add_argument("--map", help="column mapping for a broker export")
    s.add_argument("--dry-run", action="store_true")
    s.add_argument("--id", type=int)
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_portfolio)
    s = sub.add_parser("cash", help="cash balance")
    s.add_argument("action", choices=["show", "set", "deposit", "withdraw"])
    s.add_argument("amount", nargs="?", type=float)
    s.set_defaults(fn=cmd_cash)
    s = sub.add_parser("models", help="quantitative research")
    s.add_argument("action", choices=["train", "list"])
    s.add_argument("--horizon", type=int, default=6, help="months")
    s.add_argument("--no-backtest", action="store_true")
    s.set_defaults(fn=cmd_models)
    s = sub.add_parser("backtest", help="train, validate and backtest (same as models train)")
    s.add_argument("--horizon", type=int, default=6)
    s.set_defaults(fn=lambda a: cmd_models(argparse.Namespace(**vars(a), action="train", no_backtest=False)))
    s = sub.add_parser("profile", help="investment profile")
    s.add_argument("action", choices=["show", "set"])
    s.add_argument("pairs", nargs="*", help="KEY=VALUE, values as JSON (e.g. max_position_pct=12)")
    s.set_defaults(fn=cmd_profile)
    s = sub.add_parser("fundamentals", help="import manual fundamentals")
    s.add_argument("action", choices=["import"])
    s.add_argument("file")
    s.set_defaults(fn=cmd_fundamentals)
    s = sub.add_parser("export", help="CSV export")
    s.add_argument("what", choices=["recommendations", "transactions"])
    s.add_argument("--out")
    s.set_defaults(fn=cmd_export)
    s = sub.add_parser("backup", help="back up the database")
    s.set_defaults(fn=cmd_backup)
    s = sub.add_parser("restore", help="restore a backup")
    s.add_argument("file")
    s.set_defaults(fn=cmd_restore)
    s = sub.add_parser("alerts", help="entry-zone, maximum-price, invalidation and review alerts")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_alerts)
    s = sub.add_parser("session", help="research stage 1: IST time, NSE session, data and portfolio freshness")
    s.set_defaults(fn=cmd_session)
    s = sub.add_parser("tool", help="run one deterministic engine for a research agent (JSON)")
    s.add_argument("name", choices=["fundamentals", "technicals", "valuation", "news", "quant", "market",
                                    "portfolio", "risk", "charges", "allocate"])
    s.add_argument("symbols", nargs="*")
    s.add_argument("--brief", action="store_true", help="omit the detailed engine report")
    s.add_argument("--no-refresh", action="store_true", help="use stored data only")
    s.add_argument("--value", type=float, help="order value for charges")
    s.add_argument("--side", default="BUY", choices=["BUY", "SELL"])
    s.add_argument("--exchange", default="NSE", choices=["NSE", "BSE"])
    s.add_argument("--file", help="candidates JSON for allocate ('-' for standard input)")
    s.add_argument("--candidates", help="candidates JSON inline, e.g. '[{\"symbol\": \"TCS\", ...}]'")
    s.add_argument("--no-stage", action="store_true", help="allocate the full gap instead of the first tranche")
    s.add_argument("--out", help="save the full JSON here (outside the repository) and print a summary")
    s.set_defaults(fn=cmd_tool)
    s = sub.add_parser("evidence", help="the evidence registry")
    s.add_argument("action", choices=["add", "list", "check"])
    s.add_argument("file", nargs="?", default="-")
    s.add_argument("--run", type=int)
    s.add_argument("--agent")
    s.add_argument("--entity")
    s.set_defaults(fn=cmd_evidence)
    s = sub.add_parser("research", help="research runs: start, record agents, gate, audit, finish, history")
    s.add_argument("action", choices=["start", "record-agent", "gate", "audit", "status-block", "check-report",
                                      "finish", "show", "history", "schemas"])
    s.add_argument("--run", type=int)
    s.add_argument("--mode", default="standard", choices=["quick", "standard", "comprehensive"])
    s.add_argument("--workflow", default="daily-research")
    s.add_argument("--request")
    s.add_argument("--universe")
    s.add_argument("--agent")
    s.add_argument("--status", default="completed", choices=["completed", "failed", "partial", "skipped"])
    s.add_argument("--summary")
    s.add_argument("--evidence-quality", default="unknown")
    s.add_argument("--file")
    s.add_argument("--out")
    s.add_argument("--report")
    s.add_argument("--gates")
    s.add_argument("--coverage")
    s.add_argument("--limitation", action="append")
    s.add_argument("--limit", type=int, default=20)
    s.set_defaults(fn=cmd_research)
    s = sub.add_parser("thesis", help="review recorded recommendations against NIFTY 50")
    s.add_argument("action", choices=["review"])
    s.add_argument("symbol", nargs="?")
    s.add_argument("--all", action="store_true", help="include closed and superseded theses")
    s.set_defaults(fn=cmd_thesis)
    s = sub.add_parser("serve", help="start the dashboard")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8765)
    s.set_defaults(fn=cmd_serve)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build().parse_args(argv)
    if args.home:   # before anything opens the database
        import os
        os.environ["III_HOME"] = args.home
    if args.cmd == "cash" and args.action != "show" and args.amount is None:
        print("an amount is required")
        return 2
    args.conn = _conn()
    from . import logs
    try:
        with logs.timed(f"cli.{args.cmd}", action=getattr(args, "action", None)):
            return int(args.fn(args) or 0)
    except Exception as exc:  # noqa: BLE001  a CLI reports errors plainly; no traceback with private data
        from .portfolio.ledger import LedgerError
        if isinstance(exc, (LedgerError, ValueError, KeyError, FileNotFoundError)):
            print(f"error: {exc}")
            return 1
        raise


if __name__ == "__main__":
    sys.exit(main())
