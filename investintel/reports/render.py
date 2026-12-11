"""Reports: the daily plan as Markdown, self-contained HTML, JSON and CSV.

The layout follows the owner's requested format: market verdict, existing
portfolio, best new opportunities, proposed purchases and sales, capital
allocation, one prioritised plan, the reasons, agent consensus, and model
and data limitations. Every number shown is read from the research run;
the renderer computes nothing new.

HTML is escaped throughout (headlines and names are third-party text) and
carries no scripts or external resources, so a saved report opens offline.
"""

from __future__ import annotations

import csv
import datetime as dt
import html
import io
import json
from pathlib import Path

from .. import paths


def _inr(x) -> str:
    if x is None:
        return "n/a"
    try:
        v = float(x)
    except (TypeError, ValueError):
        return str(x)
    neg = v < 0
    whole, frac = divmod(round(abs(v) * 100), 100)
    s = str(int(whole))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts) + "," + tail
    return ("-" if neg else "") + "Rs " + s + f".{int(frac):02d}"


def _n(x, nd=2) -> str:
    if x is None:
        return "n/a"
    try:
        return f"{float(x):,.{nd}f}"
    except (TypeError, ValueError):
        return str(x)


def _table(headers: list[str], rows: list[list]) -> str:
    if not rows:
        return "_none_\n"
    out = "| " + " | ".join(headers) + " |\n| " + " | ".join("---" for _ in headers) + " |\n"
    for r in rows:
        out += "| " + " | ".join(str(c).replace("|", "/").replace("\n", " ") for c in r) + " |\n"
    return out


def markdown(rep: dict) -> str:
    mv = rep.get("market_verdict") or {}
    ep = rep.get("existing_portfolio") or {}
    ca = rep.get("capital_allocation") or {}
    lim = rep.get("limitations") or {}
    lines = [f"# Investment research, data as of {rep.get('data_as_of')}",
             f"_Generated {rep.get('generated_at')}; run {rep.get('run_id')}. Research only: nothing here places "
             "an order. Not investment advice._", "",
             "## Market verdict", "",
             f"- Regime: **{mv.get('regime') or 'unavailable'}**",
             f"- Market risk: **{mv.get('market_risk') or 'unknown'}**"]
    br = mv.get("breadth") or {}
    if br.get("status") == "ok":
        lines.append(f"- Breadth: {br['advances']} advances, {br['declines']} declines; {br['pct_above_200dma']}% "
                     f"above 200-day ({br['coverage']})")
    if mv.get("sector_leaders"):
        lines.append("- Leading sectors (3 months vs NIFTY 50): " + ", ".join(
            f"{s['index']} {s['relative_3m_pp']:+.1f}pp" for s in mv["sector_leaders"] if s.get("relative_3m_pp") is not None))
    if mv.get("sector_laggards"):
        lines.append("- Lagging sectors: " + ", ".join(
            f"{s['index']} {s['relative_3m_pp']:+.1f}pp" for s in mv["sector_laggards"] if s.get("relative_3m_pp") is not None))
    lines += ["", "## Existing portfolio", ""]
    lines.append(_table(["Stock", "Qty", "Price (date)", "P/L", "Weight", "Recommendation", "Reason"],
                        [[r["symbol"], _n(r["quantity"], 0), f"{_n(r['price'])} ({r.get('price_date')})",
                          f"{_inr(r['pnl'])} ({_n(r['pnl_pct'])}%)", f"{_n(r['weight_pct'])}%", r["recommendation"],
                          r["reason"]] for r in ep.get("rows", [])]))
    cash = ep.get("cash") or {}
    lines.append(f"Cash available {_inr(cash.get('available'))}" + ("" if cash.get("confirmed") else
                                                                     " (**not confirmed**)") +
                 (f"; pending settlement {_inr(cash.get('pending_settlement'))}" if cash.get("pending_settlement") else ""))
    for c in ep.get("concerns", []):
        lines.append(f"- Concern: {c}")
    lines += ["", "## Best new opportunities", ""]
    lines.append(_table(["Rank", "Stock", "Sector", "Price", "P/E", "Quality", "Trend", "Recommendation"],
                        [[o["rank"], o["symbol"], o["industry"], _n(o["price"]), _n(o.get("pe"), 1), _n(o.get("quality"), 0),
                          o.get("stance"), o["recommendation"]] for o in rep.get("best_new_opportunities", [])]))
    lines += ["## Proposed purchases", ""]
    lines.append(_table(["Stock", "Action", "Entry range", "Limit", "Maximum price", "Last close", "Quantity",
                         "Estimated amount", "Charges", "Invalidation"],
                        [[p["symbol"], p["action"], f"{_n((p.get('entry_zone') or [None])[0])} to "
                          f"{_n((p.get('entry_zone') or [None, None])[1])}", _n(p.get("limit_price")),
                          _n(p.get("max_price")), f"{_n(p.get('price'))} ({p.get('price_status', '')})", p["quantity"],
                          _inr(p["value"]), _inr(p["charges"]), _n(p.get("invalidation"))]
                         for p in rep.get("proposed_purchases", [])]))
    lines += ["## Proposed sales", ""]
    lines.append(_table(["Stock", "Action", "Quantity", "Reason", "Estimated proceeds", "Charges", "Estimated tax"],
                        [[s["symbol"], s["action"], s["quantity"], s["reason"], _inr(s["estimated_proceeds"]),
                          _inr(s["charges"]), _inr((s.get("estimated_tax") or {}).get("estimated_tax"))]
                         for s in rep.get("proposed_sales", [])]))
    lines += ["## Capital allocation", "",
              f"- Confirmed available cash: {_inr(ca.get('available_cash'))}",
              f"- Cash reserve kept: {_inr(ca.get('cash_reserve_kept'))}",
              f"- Proposed investment: {_inr(ca.get('proposed_investment'))}",
              f"- Estimated charges: {_inr(ca.get('estimated_charges'))}",
              f"- Remaining cash: {_inr(ca.get('remaining_cash'))}",
              f"- Unsettled sale proceeds not used: {_inr(ca.get('pending_settlement_not_used'))}",
              "- Allocation after proposed purchases: " + ", ".join(
                  f"{k} {v}%" for k, v in (ca.get("resulting_weights_pct") or {}).items()), ""]
    for n in ca.get("notes") or []:
        lines.append(f"- Note: {n}")
    lines += ["", "## What to do", ""]
    lines += [f"{i}. {s}" for i, s in enumerate(rep.get("what_to_do", []), 1)]
    lines += ["", "## Why", ""]
    for d in rep.get("decisions", []):
        failed = [k for k, g in d["gates"].items() if g["passed"] is False]
        lines.append(f"- **{d['symbol']}: {d['action']}**" + (f" (downgraded from {d['downgraded_from']})"
                                                             if d.get("downgraded_from") else "")
                     + f". {'; '.join(d['reasons'][:3])}" + (f". Gates not met: {', '.join(failed)}" if failed else "")
                     + f". Review by {d['review_date']}.")
    lines += ["", "## Agent consensus", ""]
    ac = rep.get("agent_consensus") or {}
    lines.append(_table(["Agent", "Status", "Stance", "Conclusion"],
                        [[a["agent"], a["status"], a["stance"], a["conclusion"]] for a in ac.get("executed", []) if a]))
    for sym, agents in (ac.get("per_instrument") or {}).items():
        lines.append(f"**{sym}**: " + "; ".join(f"{k} {v['status']}/{v['stance']}" for k, v in agents.items() if v)
                     + f". Reviewer: {(ac.get('reviewer') or {}).get(sym, '')}")
        lines.append("")
    if ac.get("disagreements"):
        lines.append("Disagreements: " + "; ".join(f"{k}: positive {v['positive']}, negative {v['negative']}"
                                                   for k, v in ac["disagreements"].items()))
    lines += ["", "## Model and data limitations", "",
              f"- Screening coverage: {lim.get('screening_coverage')}",
              f"- Forecasts used: {'yes' if lim.get('forecasts_used') else 'no'} ({lim.get('models')})",
              f"- Language model narrative: {'used' if lim.get('llm_used') else 'not used'}"]
    lines += [f"- {n}" for n in lim.get("notes", [])]
    lines += ["", f"_{lim.get('disclaimer', '')}_"]
    nar = rep.get("narrative") or {}
    if nar.get("status") == "ok":
        lines += ["", "## Narrative", "", f"_{nar['label']}_", "", nar["text"]]
    return "\n".join(lines) + "\n"


CSS = """body{font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif;max-width:1100px;margin:2rem auto;padding:0 1rem;
color:#1b1f24}table{border-collapse:collapse;width:100%;margin:.5rem 0 1.25rem;font-size:13.5px}th,td{border-bottom:1px
solid #e3e6ea;padding:.35rem .5rem;text-align:left;vertical-align:top}th{background:#f5f7f9}h1{font-size:1.5rem}h2{font-size:
1.15rem;margin-top:2rem;border-bottom:2px solid #1b1f24;padding-bottom:.2rem}code{background:#f1f3f5;padding:0 .2rem}"""


def html_doc(md_text: str, title: str) -> str:
    """Minimal Markdown to HTML for the constructs markdown() emits, escaping all text."""
    out, in_table, in_list = [], False, None

    def inline(t: str) -> str:
        t = html.escape(t)
        import re
        t = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t)
        t = re.sub(r"(?<![\w*])_(.+?)_(?!\w)", r"<em>\1</em>", t)
        return t

    def close_list() -> None:
        nonlocal in_list
        if in_list:
            out.append(f"</{in_list}>")
            in_list = None

    for line in md_text.splitlines():
        if line.startswith("| "):
            cells = [c.strip() for c in line.strip("|").split("|")]
            if all(set(c) <= {"-"} for c in cells):
                continue
            if not in_table:
                close_list()
                out.append("<table><tr>" + "".join(f"<th>{inline(c)}</th>" for c in cells) + "</tr>")
                in_table = True
            else:
                out.append("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in cells) + "</tr>")
            continue
        if in_table:
            out.append("</table>")
            in_table = False
        if line.startswith("## "):
            close_list()
            out.append(f"<h2>{inline(line[3:])}</h2>")
        elif line.startswith("# "):
            out.append(f"<h1>{inline(line[2:])}</h1>")
        elif line.startswith("- "):
            if in_list != "ul":
                close_list()
                out.append("<ul>")
                in_list = "ul"
            out.append(f"<li>{inline(line[2:])}</li>")
        elif line[:1].isdigit() and ". " in line[:4]:
            if in_list != "ol":
                close_list()
                out.append("<ol>")
                in_list = "ol"
            out.append(f"<li>{inline(line.split('. ', 1)[1])}</li>")
        elif line.strip():
            close_list()
            out.append(f"<p>{inline(line)}</p>")
        else:
            close_list()
    close_list()
    if in_table:
        out.append("</table>")
    return (f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><title>{html.escape(title)}</title>"
            f"<style>{CSS}</style></head><body>{''.join(out)}</body></html>")


def write(rep: dict, fmt: str = "md", folder: Path | None = None) -> Path:
    folder = folder or paths.reports_dir()
    folder.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    base = folder / f"daily-plan-{rep.get('data_as_of')}-{stamp}"
    md_text = markdown(rep)
    if fmt == "md":
        path = base.with_suffix(".md")
        path.write_text(md_text, encoding="utf-8")
    elif fmt == "html":
        path = base.with_suffix(".html")
        path.write_text(html_doc(md_text, f"Investment research {rep.get('data_as_of')}"), encoding="utf-8")
    elif fmt == "json":
        path = base.with_suffix(".json")
        path.write_text(json.dumps(rep, default=str, indent=1), encoding="utf-8")
    else:
        raise ValueError("format must be md, html or json")
    return path


def to_csv(rows: list[dict]) -> str:
    if not rows:
        return ""
    keys = list(dict.fromkeys(k for r in rows for k in r))
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=keys, extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow({k: (json.dumps(v, default=str) if isinstance(v, (dict, list)) else v) for k, v in r.items()})
    return buf.getvalue()
