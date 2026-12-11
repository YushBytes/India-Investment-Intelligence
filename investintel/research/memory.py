"""Private research memory: runs, agent executions, theses and their outcomes.

Everything is stored in the SQLite database under III_HOME, outside the
repository. A research run is opened at stage 1 and closed at stage 9:

    start_run       records the request, the mode and a snapshot of the
                    session state (time, market session, data freshness,
                    portfolio confirmation status)
    record_agent    records one subagent's structured output, and whether a
                    Claude Code hook saw that agent actually run
    finish_run      checks the report, stores coverage, limitations and the
                    gate results, and records each recommendation as a thesis
    review_theses   how each recorded recommendation has done since, against
                    NIFTY 50, and whether its invalidation level was breached

Reviewing old research never reuses its holdings or cash: those are
re-confirmed for every new run.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import sqlite3
from pathlib import Path

from .. import db, paths
from . import hooks

AGENTS = {
    "market-intelligence": "Market intelligence",
    "macro-intelligence": "Macroeconomic intelligence",
    "stock-screener": "Stock screening",
    "fundamental-research": "Fundamental research",
    "technical-analysis": "Technical analysis",
    "valuation-analyst": "Valuation and expected return",
    "news-catalyst": "News, sentiment and catalysts",
    "quant-research": "Quantitative and machine learning",
    "portfolio-intelligence": "Portfolio intelligence",
    "risk-allocation": "Risk and capital allocation",
    "critical-reviewer": "Independent critical review",
    "chief-strategist": "Chief investment strategist",
}
MODES = ("quick", "standard", "comprehensive")
WORKFLOWS = ("daily-research", "market-overview", "stock-discovery", "deep-research", "portfolio-review",
             "allocate-capital", "compare-investments", "recommendation-audit", "quant-research",
             "thesis-monitor")
# Agents a workflow must run for its report to be called complete.
REQUIRED = {
    "daily-research": list(AGENTS),
    "market-overview": ["market-intelligence", "macro-intelligence"],
    "stock-discovery": ["market-intelligence", "stock-screener", "fundamental-research", "valuation-analyst",
                        "critical-reviewer"],
    "deep-research": ["fundamental-research", "technical-analysis", "valuation-analyst", "news-catalyst",
                      "critical-reviewer"],
    "portfolio-review": ["portfolio-intelligence", "risk-allocation", "critical-reviewer"],
    "allocate-capital": ["portfolio-intelligence", "risk-allocation", "critical-reviewer", "chief-strategist"],
    "compare-investments": ["fundamental-research", "valuation-analyst", "technical-analysis",
                            "critical-reviewer"],
    "recommendation-audit": ["critical-reviewer"],
    "quant-research": ["quant-research"],
    "thesis-monitor": ["portfolio-intelligence", "critical-reviewer"],
}


class MemoryError_(ValueError):
    """A research-memory operation was refused."""


def _utc(s: str | None) -> dt.datetime | None:
    if not s:
        return None
    t = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def run_dir(run_id: int) -> Path:
    return paths.sub("research", True) / "runs" / f"{run_id:05d}"


def start_run(conn: sqlite3.Connection, mode: str, workflow: str, request: str = "", universe: str | None = None,
              portfolio: str = "main", session: dict | None = None) -> dict:
    if mode not in MODES:
        raise MemoryError_(f"mode {mode!r} not in {MODES}")
    if workflow not in WORKFLOWS:
        raise MemoryError_(f"workflow {workflow!r} not in {WORKFLOWS}")
    if session is None:
        from . import session as ss
        session = ss.prepare(conn, portfolio)
    cur = conn.execute("INSERT INTO ai_runs(started_at, mode, workflow, request, universe, status, session_json) "
                       "VALUES (?,?,?,?,?,?,?)",
                       (dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), mode, workflow,
                        request[:4000], universe, "running", json.dumps(session, default=str)))
    rid = int(cur.lastrowid)
    d = run_dir(rid)
    d.mkdir(parents=True, exist_ok=True)
    return {"run_id": rid, "run_dir": str(d), "mode": mode, "workflow": workflow,
            "required_agents": REQUIRED[workflow], "session": session}


def get_run(conn: sqlite3.Connection, run_id: int) -> dict:
    r = conn.execute("SELECT * FROM ai_runs WHERE id=?", (run_id,)).fetchone()
    if not r:
        raise MemoryError_(f"research run {run_id} does not exist")
    d = dict(r)
    for k in ("session_json", "coverage_json", "limitations_json", "gates_json", "report_check_json"):
        d[k.removesuffix("_json")] = json.loads(d.pop(k) or "null")
    return d


def hook_events(conn: sqlite3.Connection, run_id: int, path: Path | None = None) -> list[dict]:
    run = get_run(conn, run_id)
    start = _utc(run["started_at"])
    end = _utc(run["finished_at"]) if run["finished_at"] else None
    out = []
    for e in hooks.read(path=path):
        try:
            t = _utc(e["ts"])
        except (KeyError, ValueError):
            continue
        if t >= start - dt.timedelta(seconds=5) and (end is None or t <= end + dt.timedelta(minutes=5)):
            out.append(e)
    return out


def _confirmed(events: list[dict], agent: str) -> bool:
    return any(e.get("agent") == agent and e.get("hook_event_name", "SubagentStop") in ("SubagentStop",
                                                                                        "SubagentStart")
               for e in events)


def record_agent(conn: sqlite3.Connection, run_id: int, agent: str, status: str, output: dict | None = None,
                 summary: str = "", evidence_quality: str = "unknown", events_path: Path | None = None) -> dict:
    if agent not in AGENTS:
        raise MemoryError_(f"unknown agent {agent!r}; agents are {', '.join(AGENTS)}")
    if status not in ("completed", "failed", "partial", "skipped"):
        raise MemoryError_("status must be completed, failed, partial or skipped")
    run = get_run(conn, run_id)
    if run["status"] != "running":
        raise MemoryError_(f"run {run_id} is {run['status']}; agent results can only be added to a running run")
    output = output or {}
    summary = summary or str(output.get("conclusion") or output.get("summary") or "")[:1000]
    evidence_quality = evidence_quality if evidence_quality != "unknown" else str(output.get("evidence_quality",
                                                                                              "unknown"))
    confirmed = _confirmed(hook_events(conn, run_id, events_path), agent)
    registered = register_evidence(conn, run_id, agent, output.get("evidence") or [])
    conn.execute("INSERT INTO ai_agent_executions(run_id, agent, recorded_at, status, summary, evidence_quality, "
                 "hook_confirmed, output_json) VALUES (?,?,?,?,?,?,?,?)",
                 (run_id, agent, db.now_iso(), status, summary, evidence_quality, int(confirmed),
                  json.dumps(output, default=str)))
    (run_dir(run_id) / f"agent-{agent}.json").write_text(json.dumps(output, indent=1, default=str), encoding="utf-8")
    from .schemas import validate_output
    problems = validate_output(output) if output else ["no structured output was recorded"]
    res = {"run_id": run_id, "agent": agent, "status": status, "hook_confirmed": confirmed,
           "contract_problems": problems, "evidence_stored": len(registered["stored"]),
           "evidence_refused": registered["refused"]}
    if not confirmed:
        res["warning"] = ("no SubagentStart/SubagentStop hook event was seen for this agent during the run; "
                          "the report must call its execution unconfirmed")
    return res


LOCAL_ID = re.compile(r"^[A-Z]{2,6}-\d{1,4}$")


def evidence_key(run_id: int, local_id: str) -> str:
    """The registry ID for an agent's local evidence ID, scoped to the run."""
    local_id = local_id.strip()
    return local_id if local_id.startswith(f"R{run_id}:") else f"R{run_id}:{local_id}"


def register_evidence(conn: sqlite3.Connection, run_id: int, agent: str, items: list) -> dict:
    """Validate and store the evidence an agent returned; refused records are reported, not dropped silently."""
    from . import evidence as ev
    stored, refused = [], []
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            refused.append({"index": i, "reasons": "not an object"})
            continue
        item = dict(item)
        local = str(item.pop("id", "") or "")
        if not LOCAL_ID.match(local):
            refused.append({"index": i, "id": local, "reasons": "id must look like FUN-01 (letters, dash, number)"})
            continue
        item.update(id=evidence_key(run_id, local), run_id=run_id, agent=agent)
        try:
            stored.append(ev.add(conn, item))
        except (ev.EvidenceError, ValueError) as exc:
            refused.append({"index": i, "id": local, "claim": str(item.get("claim", ""))[:120],
                            "reasons": str(exc)[:600]})
    return {"stored": stored, "refused": refused}


def executions(conn: sqlite3.Connection, run_id: int) -> list[dict]:
    rows = conn.execute("SELECT * FROM ai_agent_executions WHERE run_id=? ORDER BY id", (run_id,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["output"] = json.loads(d.pop("output_json") or "{}")
        d["hook_confirmed"] = bool(d["hook_confirmed"])
        out.append(d)
    return out


def recheck_hooks(conn: sqlite3.Connection, run_id: int, events_path: Path | None = None) -> None:
    """A SubagentStop event lands after the agent returns; re-check before reporting."""
    ev = hook_events(conn, run_id, events_path)
    for e in executions(conn, run_id):
        if not e["hook_confirmed"] and _confirmed(ev, e["agent"]):
            conn.execute("UPDATE ai_agent_executions SET hook_confirmed=1 WHERE id=?", (e["id"],))


def audit(conn: sqlite3.Connection, run_id: int, events_path: Path | None = None) -> dict:
    """Stage 9: what actually ran, what failed, what was required and missing."""
    recheck_hooks(conn, run_id, events_path)
    run = get_run(conn, run_id)
    ex = executions(conn, run_id)
    latest: dict[str, dict] = {}
    for e in ex:
        latest[e["agent"]] = e
    events = hook_events(conn, run_id, events_path)
    seen = sorted({e.get("agent") for e in events if e.get("agent") in AGENTS})
    required = REQUIRED[run["workflow"]]
    rows = []
    for slug, label in AGENTS.items():
        e = latest.get(slug)
        rows.append({"agent": slug, "name": label, "required": slug in required,
                     "recorded_status": e["status"] if e else "not_run",
                     "hook_confirmed": bool(e and e["hook_confirmed"]), "hook_seen": slug in seen,
                     "summary": e["summary"] if e else "", "evidence_quality": e["evidence_quality"] if e else ""})
    missing = [r["agent"] for r in rows if r["required"] and r["recorded_status"] not in ("completed", "partial")]
    unconfirmed = [r["agent"] for r in rows if r["recorded_status"] != "not_run" and not r["hook_confirmed"]]
    n_ev = conn.execute("SELECT COUNT(*) FROM evidence WHERE run_id=?", (run_id,)).fetchone()[0]
    by_tier = {f"tier{r[0]}": r[1] for r in conn.execute(
        "SELECT tier, COUNT(*) FROM evidence WHERE run_id=? GROUP BY tier", (run_id,))}
    return {"run_id": run_id, "workflow": run["workflow"], "mode": run["mode"], "started_at": run["started_at"],
            "agents": rows, "required_missing": missing, "unconfirmed_executions": unconfirmed,
            "hook_events": len(events), "evidence_records": n_ev, "evidence_by_tier": by_tier,
            "complete": not missing}


def finish_run(conn: sqlite3.Connection, run_id: int, report_path: str | None = None, coverage: dict | None = None,
               limitations: list[str] | None = None, gate_result: dict | None = None,
               events_path: Path | None = None) -> dict:
    from . import report as rp
    run = get_run(conn, run_id)
    if run["status"] != "running":
        raise MemoryError_(f"run {run_id} is already {run['status']}")
    au = audit(conn, run_id, events_path)
    check = {}
    if report_path:
        text = Path(report_path).read_text(encoding="utf-8")
        check = rp.check(text, au, run["mode"])
    status = "completed" if au["complete"] and (not check or check["ok"]) else "incomplete"
    with db.transaction(conn):
        conn.execute("UPDATE ai_runs SET finished_at=?, status=?, coverage_json=?, limitations_json=?, "
                     "gates_json=?, report_path=?, report_check_json=? WHERE id=?",
                     (dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), status,
                      json.dumps(coverage or {}), json.dumps(limitations or []), json.dumps(gate_result or {},
                                                                                             default=str),
                      report_path, json.dumps(check), run_id))
        theses = save_theses(conn, run_id, gate_result) if gate_result else []
    return {"run_id": run_id, "status": status, "audit": au, "report_check": check, "theses_recorded": theses}


# ------------------------------------------------------------------ theses

def save_theses(conn: sqlite3.Connection, run_id: int, gate_result: dict) -> list[int]:
    from ..prices import PriceStore
    store = PriceStore(conn)
    bench = store.latest("^NSEI")
    ids = []
    for r in gate_result.get("recommendations", []):
        lt = store.latest(r["symbol"] if "." in r["symbol"] or r["symbol"].startswith("^") else r["symbol"] + ".NS")
        cur = conn.execute(
            "INSERT INTO theses(run_id, created_at, portfolio, symbol, proposed_action, action, thesis, horizon, "
            "entry_low, entry_high, max_price, quantity, invalidation_price, invalidation_json, review_date, "
            "ref_price, ref_date, benchmark, benchmark_ref_price, evidence_json, gates_json, scenarios_json) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (run_id, db.now_iso(), gate_result.get("portfolio", "main"), r["symbol"], r["proposed_action"],
             r["final_action"], r.get("thesis", ""), r.get("horizon", ""), r.get("entry_low"), r.get("entry_high"),
             r.get("max_price"), r.get("quantity"), r.get("invalidation_price"),
             json.dumps(r.get("invalidation_conditions", [])), r.get("review_date"),
             lt[1] if lt else None, lt[0].isoformat() if lt else None, "^NSEI", bench[1] if bench else None,
             json.dumps(r.get("evidence_ids", [])), json.dumps(r.get("gates", {})),
             json.dumps(r.get("scenarios", {}))))
        ids.append(int(cur.lastrowid))
        # a newer thesis on the same symbol supersedes the older open one
        conn.execute("UPDATE theses SET status='superseded', closed_at=? WHERE symbol=? AND status='open' AND id<?",
                     (db.now_iso(), r["symbol"], ids[-1]))
    return ids


def review_theses(conn: sqlite3.Connection, symbol: str | None = None, include_closed: bool = False,
                  today: dt.date | None = None) -> list[dict]:
    """Each recorded recommendation since it was made, against NIFTY 50."""
    from ..prices import PriceStore
    store = PriceStore(conn)
    today = today or dt.date.today()
    sql, a = "SELECT * FROM theses", []
    cond = []
    if symbol:
        cond.append("symbol=?")
        a.append(symbol.upper().removesuffix(".NS"))
    if not include_closed:
        cond.append("status='open'")
    if cond:
        sql += " WHERE " + " AND ".join(cond)
    out = []
    bench_now = store.latest("^NSEI")
    for t in conn.execute(sql + " ORDER BY created_at DESC", a).fetchall():
        t = dict(t)
        sym = t["symbol"] if t["symbol"].startswith("^") or "." in t["symbol"] else t["symbol"] + ".NS"
        now = store.latest(sym)
        row = {k: t[k] for k in ("id", "run_id", "created_at", "symbol", "proposed_action", "action", "thesis",
                                 "entry_low", "entry_high", "max_price", "invalidation_price", "review_date",
                                 "ref_price", "ref_date", "status")}
        row["invalidation_conditions"] = json.loads(t["invalidation_json"] or "[]")
        if now and t["ref_price"]:
            row["price_now"], row["price_date"] = now[1], now[0].isoformat()
            row["return_since_pct"] = round((now[1] / t["ref_price"] - 1) * 100, 2)
            if bench_now and t["benchmark_ref_price"]:
                b = (bench_now[1] / t["benchmark_ref_price"] - 1) * 100
                row["nifty50_return_since_pct"] = round(b, 2)
                row["excess_vs_nifty50_pp"] = round(row["return_since_pct"] - b, 2)
            if t["invalidation_price"] and now[1] < t["invalidation_price"]:
                row["invalidation_breached"] = True
            elif t["invalidation_price"]:
                row["invalidation_breached"] = False
            if t["entry_low"] and t["entry_high"]:
                row["entry_zone_now"] = ("inside" if t["entry_low"] <= now[1] <= t["entry_high"]
                                         else "below" if now[1] < t["entry_low"] else "above")
        else:
            row["price_now"] = None
            row["note"] = "no stored price for the symbol or no reference price"
        row["review_due"] = bool(t["review_date"] and t["review_date"] <= today.isoformat())
        row["caution"] = ("performance since a recommendation is one observation, not a validation of the "
                          "method; the reference price is the stored close on the day it was recorded")
        out.append(row)
    return out


def history(conn: sqlite3.Connection, limit: int = 20) -> list[dict]:
    rows = conn.execute("SELECT id, started_at, finished_at, mode, workflow, status, universe, report_path, "
                        "substr(request,1,160) AS request FROM ai_runs ORDER BY id DESC LIMIT ?", (limit,))
    out = []
    for r in rows:
        d = dict(r)
        d["agents_completed"] = conn.execute("SELECT COUNT(DISTINCT agent) FROM ai_agent_executions WHERE run_id=? "
                                             "AND status IN ('completed','partial')", (d["id"],)).fetchone()[0]
        d["theses"] = conn.execute("SELECT COUNT(*) FROM theses WHERE run_id=?", (d["id"],)).fetchone()[0]
        out.append(d)
    return out


def show(conn: sqlite3.Connection, run_id: int) -> dict:
    run = get_run(conn, run_id)
    run["executions"] = [{k: e[k] for k in ("agent", "status", "summary", "evidence_quality", "hook_confirmed",
                                            "recorded_at")} for e in executions(conn, run_id)]
    run["theses"] = [dict(r) for r in conn.execute(
        "SELECT id, symbol, proposed_action, action, entry_low, entry_high, max_price, quantity, "
        "invalidation_price, review_date, status FROM theses WHERE run_id=?", (run_id,))]
    run.pop("session", None)
    return run
