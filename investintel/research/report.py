"""The final research report: required sections and honesty checks.

The report is written by the chief strategist (a Claude subagent) in
Markdown. Before a run is closed, this module checks it:

* every one of the fourteen required sections is present (comprehensive and
  standard runs; quick runs need status, verdict, actions and limitations)
* the agent table does not call an agent executed when the run has no
  record of it, and discloses unconfirmed executions
* it does not promise returns or call an end-of-day price live
* it cites sources (at least one URL) and states screening coverage

It also renders the factual parts of the report (research status and the
agent execution table) from the run's own records, so those sections are
generated from what happened rather than written from memory.
"""

from __future__ import annotations

import re

SECTIONS = (
    ("research status", "1"), ("market verdict", "2"), ("portfolio verdict", "3"),
    ("top investment opportunities", "4"), ("prioritised action plan", "5"), ("detailed investment thesis", "6"),
    ("return and risk scenarios", "7"), ("capital allocation", "8"), ("agent findings", "9"),
    ("independent review", "10"), ("why alternatives were rejected", "11"), ("what i should do", "12"),
    ("invalidation and monitoring", "13"), ("sources and limitations", "14"),
)
QUICK_SECTIONS = ("research status", "market verdict", "what i should do", "sources and limitations")
FORBIDDEN = [
    (re.compile(r"(?<!no )(?<!not )(?<!never )(?<!cannot )\bguarantee[sd]?\b", re.I), "promises or guarantees"),
    (re.compile(r"\b(assured|risk[- ]free) returns?\b", re.I), "assured or risk-free returns"),
    (re.compile(r"\b(will|is going to) (definitely|certainly|surely) (rise|go up|double|outperform)\b", re.I),
     "certain price predictions"),
    (re.compile(r"(?<!no )(?<!not )(?<!not a )(?<!never )\blive (price|quote)s?\b", re.I), "a live price claim (no real-time feed exists)"),
    (re.compile(r"\b(\d{2,3})\s?% (probability|chance|confiden)", re.I), "a probability or confidence figure"),
]


def _norm(s: str) -> str:
    s = s.lower().replace("prioritized", "prioritised").replace("&", "and")
    return re.sub(r"[^a-z0-9 ]+", " ", s)


def headings(text: str) -> list[str]:
    return [_norm(m.group(1)) for m in re.finditer(r"^#{1,4}\s*(.+?)\s*$", text, re.M)]


def check(text: str, audit: dict, mode: str = "comprehensive") -> dict:
    hs = headings(text)
    needed = QUICK_SECTIONS if mode == "quick" else [s for s, _ in SECTIONS]
    missing = [s for s in needed if not any(s in h for h in hs)]
    problems: list[str] = []
    for rx, what in FORBIDDEN:
        m = rx.search(text)
        if m:
            problems.append(f"contains {what}: {m.group(0)!r}")
    if not re.search(r"https?://", text):
        problems.append("no source URLs are cited")
    if mode != "quick" and not re.search(r"\b(analysed|analyzed)\b.*\bof\b", text, re.I):
        problems.append("screening coverage ('analysed N of M') is not stated")
    # an agent named as executed in a table row without a record
    status = {a["agent"]: a for a in audit.get("agents", [])}
    for line in text.splitlines():
        if not line.lstrip().startswith("|"):
            continue
        low = line.lower()
        for slug, a in status.items():
            names = (slug, a["name"].lower())
            if any(n in low for n in names):
                cells = [c.strip() for c in low.strip().strip("|").split("|")]
                says_ran = len(cells) > 1 and cells[1].startswith(("yes", "executed", "completed", "✓"))
                if says_ran and a["recorded_status"] not in ("completed", "partial"):
                    problems.append(f"the agent table says {slug} executed but the run has no completed record "
                                    f"(recorded: {a['recorded_status']})")
    unconf = audit.get("unconfirmed_executions") or []
    if unconf and "unconfirmed" not in text.lower():
        problems.append(f"executions without hook confirmation are not disclosed: {unconf}")
    return {"ok": not missing and not problems, "missing_sections": missing, "problems": problems}


def status_block(run: dict, audit: dict) -> str:
    """Markdown for the research-status and agent-execution facts, from records only."""
    s = run.get("session") or {}
    sess = s.get("session", {})
    data = s.get("data", {})
    port = s.get("portfolio", {})
    ps = data.get("price_store", {})
    lines = [
        f"- Run {run['id']} ({run['workflow']}, {run['mode']} mode), started {run['started_at']} UTC",
        f"- Date and time: {sess.get('now_ist')} IST ({sess.get('weekday')}); NSE {sess.get('state')}"
        f" ({sess.get('reason')}); last completed session {sess.get('last_completed_session')}",
        f"- Prices: {ps.get('nature')}; NIFTY 50 last bar {ps.get('nifty50_last_bar')} "
        f"({ps.get('status')}); {ps.get('symbols_current_to_last_session')} of {ps.get('symbols')} stored symbols "
        f"current",
        f"- Forecasting: {data.get('models', {}).get('statement')}",
        f"- Portfolio: {port.get('holdings_recorded')} holdings recorded; cash "
        f"{'confirmed today' if port.get('cash_usable_for_allocation') else 'NOT confirmed today'}"
        + (f"; issues: {'; '.join(port.get('issues', []))}" if port.get("issues") else ""),
        f"- Evidence records: {audit.get('evidence_records')} ({audit.get('evidence_by_tier')}); "
        f"hook events seen: {audit.get('hook_events')}",
        "",
        "| Agent | Executed | Hook-confirmed | Evidence quality | Main conclusion |",
        "| --- | --- | --- | --- | --- |",
    ]
    for a in audit.get("agents", []):
        ran = {"completed": "yes", "partial": "partial", "failed": "FAILED", "skipped": "skipped"}.get(
            a["recorded_status"], "not run")
        lines.append(f"| {a['name']} (`{a['agent']}`) | {ran} | {'yes' if a['hook_confirmed'] else 'unconfirmed' if a['recorded_status'] != 'not_run' else '-'} | "
                     f"{a['evidence_quality'] or '-'} | {(a['summary'] or '').replace('|', '/')[:160]} |")
    if audit.get("required_missing"):
        lines.append(f"\nRequired agents that did not complete: {', '.join(audit['required_missing'])}. "
                     "Conclusions that depend on them are weakened accordingly.")
    return "\n".join(lines)
