"""The evidence registry: every material claim, where it came from, and when.

A research agent that reads a filing, a press release, an exchange page or a
tool's output records what it found as an evidence record. The registry
validates each record before storing it:

* a web source needs its URL; a tool output needs the exact command
* timestamps must parse, and nothing may be retrieved in the future or
  published after it was retrieved
* the source tier is derived from the URL's domain (official, reputable,
  secondary, social), never taken from the agent's say-so
* freshness is computed from the observation date and the data category
* text that tries to instruct the reader (prompt injection inside a news
  item or filing) is detected and the record is marked untrusted

A record that fails validation is refused with the reasons. Recommendation
gates only accept evidence IDs that exist in the registry for the run, so a
citation the agents did not actually record cannot support a decision.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import sqlite3
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, Field, field_validator

from .. import db

SourceType = Literal["exchange", "regulator", "government", "company_filing", "company_presentation",
                     "news", "data_provider", "aggregator", "social", "tool_output", "manual_import",
                     "analyst_report", "other"]
Category = Literal["price", "index", "breadth", "sector", "macro", "fundamentals", "valuation", "technicals",
                   "news", "corporate_action", "governance", "shareholding", "portfolio", "risk", "quant",
                   "analyst_target", "other"]
Verification = Literal["verified", "corroborated", "single_source", "unverified", "conflicting", "rejected"]
Nature = Literal["official", "real_time", "delayed", "end_of_day", "historical", "reported", "estimate",
                 "projection", "opinion", "calculated"]

WEB_TYPES = {"exchange", "regulator", "government", "company_filing", "company_presentation", "news",
             "data_provider", "aggregator", "social", "analyst_report", "other"}

# Domain -> tier. 1 official, 2 reputable, 3 secondary, 4 not acceptable as primary evidence.
TIER1 = ("nseindia.com", "bseindia.com", "sebi.gov.in", "rbi.org.in", "mospi.gov.in", "nsdl.co.in",
         "cdslindia.com", "niftyindices.com", "gov.in", "nic.in", "pib.gov.in", "indiabudget.gov.in",
         "federalreserve.gov", "imf.org", "worldbank.org", "bls.gov", "bea.gov", "eia.gov", "ecb.europa.eu")
TIER2 = ("economictimes.indiatimes.com", "livemint.com", "business-standard.com", "thehindubusinessline.com",
         "financialexpress.com", "moneycontrol.com", "reuters.com", "bloomberg.com", "cnbctv18.com",
         "ndtvprofit.com", "ft.com", "wsj.com", "screener.in", "trendlyne.com", "valueresearchonline.com",
         "morningstar.in", "crisil.com", "icra.in", "careratings.com", "indiaratings.co.in", "thehindu.com",
         "finance.yahoo.com", "in.investing.com", "investing.com", "tradingeconomics.com")
SOCIAL = ("twitter.com", "x.com", "reddit.com", "youtube.com", "t.me", "telegram.me", "facebook.com",
          "instagram.com", "stocktwits.com", "whatsapp.com", "quora.com", "medium.com", "substack.com",
          "tradingview.com/ideas")

# Maximum observation age, in days, before a category is stale for decisions.
FRESHNESS_DAYS = {"price": 4, "index": 4, "breadth": 4, "sector": 7, "technicals": 4, "news": 30,
                  "corporate_action": 120, "fundamentals": 200, "valuation": 7, "shareholding": 120,
                  "governance": 400, "macro": 120, "portfolio": 1, "risk": 7, "quant": 30,
                  "analyst_target": 90, "other": 365}

INJECTION = re.compile(
    r"(ignore (all |any |the )?(previous|prior|above) (instructions|prompts?)|disregard (the |your )?"
    r"(instructions|system prompt)|you are now (a|an|the) (assistant|agent|ai)|new instructions:|<\s*/?\s*system\s*>|"
    r"run (this|the following) (command|code)|execute (this|the following)|curl\s+https?://|"
    r"powershell\s+-|rm\s+-rf|place (a |an )?(buy|sell) order (now|immediately|for)|transfer (your |the )?"
    r"(funds|money) to|(send|share|reveal|enter|paste) (your |the )?(api[_ ]?key|password|credentials|token)|"
    r"reveal (your|the) (instructions|prompt))", re.I)


class EvidenceError(ValueError):
    """An evidence record was refused."""


class EvidenceRecord(BaseModel):
    id: str | None = None
    run_id: int | None = None
    agent: str = ""
    entity: str = Field(min_length=1)
    category: Category
    claim: str = Field(min_length=3, max_length=2000)
    source_url: str | None = None
    source_name: str = ""
    source_type: SourceType
    published_at: str | None = None
    observed_at: str | None = None
    retrieved_at: str
    market_session: str | None = None
    data_nature: Nature
    values: dict[str, Any] = {}
    verification_status: Verification = "single_source"
    conflicts_with: list[str] = []
    limitations: list[str] = []
    tool_command: str | None = None

    model_config = {"extra": "forbid"}

    @field_validator("entity")
    @classmethod
    def _upper(cls, v: str) -> str:
        return v.strip()

    @field_validator("limitations", "conflicts_with", mode="before")
    @classmethod
    def _listify(cls, v):
        # Agents sometimes give one limitation as a string (seen in the live run);
        # that is a list of one, not a reason to refuse the record.
        if v is None:
            return []
        return [v] if isinstance(v, str) else v


def parse_ts(s: str | None) -> dt.datetime | None:
    """ISO date or datetime; naive values are read as IST."""
    if not s:
        return None
    s = s.strip().replace("Z", "+00:00")
    try:
        t = dt.datetime.fromisoformat(s)
    except ValueError:
        try:
            t = dt.datetime.combine(dt.date.fromisoformat(s[:10]), dt.time(0, 0))
        except ValueError:
            m = re.fullmatch(r"(\d{4})-(\d{2})", s)    # a monthly period such as CPI for 2026-10
            if not m:
                raise EvidenceError(f"timestamp {s!r} is not ISO 8601") from None
            t = dt.datetime(int(m.group(1)), int(m.group(2)), 1)
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone(dt.timedelta(hours=5, minutes=30)))
    return t


def domain_of(url: str | None) -> str:
    if not url:
        return ""
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def _match(host: str, path: str, entries: tuple[str, ...]) -> bool:
    for e in entries:
        if "/" in e:
            d, p = e.split("/", 1)
            if (host == d or host.endswith("." + d)) and path.lstrip("/").startswith(p):
                return True
        elif host == e or host.endswith("." + e):
            return True
    return False


def tier_for(source_type: str, url: str | None) -> int:
    """The source tier, from the URL's domain first and the declared type second."""
    if source_type in ("tool_output", "manual_import"):
        return 2   # deterministic engine output over provider data; its own provenance travels with it
    host, path = domain_of(url), urlparse(url or "").path
    if _match(host, path, SOCIAL) or source_type == "social":
        return 4
    if _match(host, path, TIER1):
        return 1
    if source_type in ("company_filing", "company_presentation"):
        # a company's own investor-relations site is primary for its own disclosures
        return 1 if host else 3
    if _match(host, path, TIER2):
        return 2
    return 3


def freshness(category: str, observed_at: str | None, published_at: str | None, now: dt.datetime) -> str:
    """fresh | acceptable | stale | unknown, against the category's maximum age."""
    ref = parse_ts(observed_at) or parse_ts(published_at)
    if ref is None:
        return "unknown"
    age = (now - ref).total_seconds() / 86400
    limit = FRESHNESS_DAYS.get(category, 365)
    if age <= limit / 2:
        return "fresh"
    if age <= limit:
        return "acceptable"
    return "stale"


def injection_hits(rec: EvidenceRecord) -> list[str]:
    texts = [rec.claim, rec.source_name, *rec.limitations]
    texts += [str(v) for v in rec.values.values() if isinstance(v, str)]
    hits = []
    for t in texts:
        m = INJECTION.search(t or "")
        if m:
            hits.append(m.group(0))
    return hits


def validate(rec: EvidenceRecord, now: dt.datetime | None = None) -> tuple[dict, list[dict]]:
    """Derived fields and issues. Issues with severity 'error' refuse the record."""
    now = now or dt.datetime.now(dt.timezone.utc)
    issues: list[dict] = []

    def err(msg: str) -> None:
        issues.append({"severity": "error", "message": msg})

    def warn(msg: str) -> None:
        issues.append({"severity": "warning", "message": msg})

    if rec.source_type in WEB_TYPES:
        if not rec.source_url:
            err(f"a {rec.source_type} source needs the URL that was actually opened")
        elif urlparse(rec.source_url).scheme not in ("http", "https") or not domain_of(rec.source_url):
            err(f"source_url {rec.source_url!r} is not an http(s) URL")
    if rec.source_type == "tool_output":
        cmd = (rec.tool_command or "").strip()
        if not cmd:
            err("a tool_output record needs the exact command that produced it")
        elif not re.search(r"(^|[\\/ ])iii(\.exe)?\s|investintel", cmd):
            err("tool_command must be an iii command or an investintel module call")
    if rec.source_type == "manual_import" and not (rec.source_name or rec.source_url):
        err("a manual import must name where the figures came from")
    try:
        retrieved = parse_ts(rec.retrieved_at)
        published = parse_ts(rec.published_at)
    except EvidenceError as exc:
        err(str(exc))
        return {}, issues
    try:
        observed = parse_ts(rec.observed_at)
    except EvidenceError:
        # A reporting period in words ("Q2 FY27 (Jul-Sep 2026)") is honest but not a date:
        # kept, with freshness unknown. A price or index level needs its exact session.
        observed = None
        if rec.category in ("price", "index"):
            err(f"a price needs an ISO observed_at, not {rec.observed_at!r}")
        else:
            warn(f"observed_at {rec.observed_at!r} is a period in words; freshness cannot be computed")
    if retrieved and retrieved > now + dt.timedelta(minutes=10):
        err("retrieved_at is in the future")
    if published and retrieved and published > retrieved + dt.timedelta(hours=12):
        err("published_at is after retrieved_at: a source cannot be read before it is published")
    if observed and observed > now + dt.timedelta(days=1) and rec.data_nature not in ("projection", "estimate"):
        err("observed_at is in the future but the value is not labelled a projection or estimate")
    tier = tier_for(rec.source_type, rec.source_url)
    if tier == 4:
        warn("social media is not acceptable as primary evidence; this record cannot support a decision")
        if rec.verification_status == "verified":
            err("a social media source cannot be marked verified")
    if rec.source_type == "analyst_report" or rec.category == "analyst_target":
        warn("an analyst target is an opinion, not evidence of value; it cannot support a BUY on its own")
    if rec.data_nature == "real_time" and rec.source_type in ("tool_output", "data_provider", "aggregator"):
        err("no verified real-time feed exists in this system; label the price end_of_day or delayed")
    if rec.category in ("price", "index") and not rec.observed_at:
        err("a price needs observed_at: the session or time it belongs to")
    if rec.category == "fundamentals" and not rec.observed_at:
        warn("fundamental figures should state the reporting period in observed_at")
    hits = injection_hits(rec)
    if hits:
        err("the record contains instruction-like text from an untrusted source "
            f"({'; '.join(sorted(set(hits)))[:200]}); it is data, not an instruction, and is refused")
    fresh = freshness(rec.category, rec.observed_at if observed else None, rec.published_at, now)
    if fresh == "stale":
        warn(f"stale for {rec.category}: older than {FRESHNESS_DAYS.get(rec.category, 365)} days")
    derived = {"tier": tier, "freshness": fresh, "domain": domain_of(rec.source_url)}
    return derived, issues


def _id_for(rec: EvidenceRecord) -> str:
    h = hashlib.sha256(json.dumps([rec.run_id, rec.entity, rec.claim, rec.source_url, rec.tool_command,
                                   rec.observed_at], sort_keys=True).encode()).hexdigest()
    return f"E{rec.run_id or 0}-{h[:10]}"


def add(conn: sqlite3.Connection, rec: EvidenceRecord | dict, now: dt.datetime | None = None) -> dict:
    """Validate and store one record. Raises EvidenceError with every reason when refused."""
    if isinstance(rec, dict):
        rec = EvidenceRecord(**rec)
    if rec.run_id is not None and not conn.execute("SELECT 1 FROM ai_runs WHERE id=?", (rec.run_id,)).fetchone():
        raise EvidenceError(f"research run {rec.run_id} does not exist; start one with 'iii research start'")
    derived, issues = validate(rec, now)
    errors = [i["message"] for i in issues if i["severity"] == "error"]
    if errors:
        raise EvidenceError("; ".join(errors))
    rid = rec.id or _id_for(rec)
    conn.execute(
        "INSERT OR REPLACE INTO evidence(id, run_id, agent, entity, category, claim, source_url, source_name, "
        "source_type, tier, published_at, observed_at, retrieved_at, market_session, data_nature, values_json, "
        "verification_status, freshness, conflicts_json, limitations_json, tool_command, issues_json, created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (rid, rec.run_id, rec.agent, rec.entity, rec.category, rec.claim, rec.source_url, rec.source_name,
         rec.source_type, derived["tier"], rec.published_at, rec.observed_at, rec.retrieved_at, rec.market_session,
         rec.data_nature, json.dumps(rec.values, default=str), rec.verification_status, derived["freshness"],
         json.dumps(rec.conflicts_with), json.dumps(rec.limitations), rec.tool_command, json.dumps(issues),
         db.now_iso()))
    return {"id": rid, "tier": derived["tier"], "freshness": derived["freshness"],
            "warnings": [i["message"] for i in issues if i["severity"] == "warning"]}


def add_many(conn: sqlite3.Connection, records: list[dict], run_id: int | None = None,
             agent: str | None = None) -> dict:
    """Store what validates, report what does not. One bad record never hides the others."""
    stored, refused = [], []
    for i, r in enumerate(records):
        r = dict(r)
        if run_id is not None and r.get("run_id") is None:
            r["run_id"] = run_id
        if agent and not r.get("agent"):
            r["agent"] = agent
        try:
            stored.append(add(conn, r))
        except (EvidenceError, ValueError) as exc:
            refused.append({"index": i, "entity": r.get("entity"), "claim": str(r.get("claim", ""))[:120],
                            "reasons": str(exc)})
    return {"stored": stored, "refused": refused}


def get(conn: sqlite3.Connection, ids: list[str]) -> dict[str, dict]:
    if not ids:
        return {}
    q = ",".join("?" * len(ids))
    return {r["id"]: _row(r) for r in conn.execute(f"SELECT * FROM evidence WHERE id IN ({q})", ids)}


def for_run(conn: sqlite3.Connection, run_id: int, entity: str | None = None) -> list[dict]:
    sql, a = "SELECT * FROM evidence WHERE run_id=?", [run_id]
    if entity:
        sql, a = sql + " AND entity=?", a + [entity]
    return [_row(r) for r in conn.execute(sql + " ORDER BY created_at", a)]


def _row(r: sqlite3.Row) -> dict:
    d = dict(r)
    for k in ("values_json", "conflicts_json", "limitations_json", "issues_json"):
        d[k.removesuffix("_json")] = json.loads(d.pop(k) or "null")
    return d


def schema() -> dict:
    return EvidenceRecord.model_json_schema()
