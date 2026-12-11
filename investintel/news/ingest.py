"""News ingestion from permitted public RSS feeds.

Sources (verified answering on 11 December 2026):

    yahoo_rss  feeds.finance.yahoo.com per-ticker headlines (unofficial)
    et_rss     Economic Times, markets / stocks feed
    mint_rss   Mint, markets feed
    rbi_rss    Reserve Bank of India press releases (official)

NSE and BSE corporate announcement APIs answer 403 to a plain client and are
not used (ADR-05). Feeds give headlines, links and short summaries only; no
article body is fetched or stored.

Every feed is untrusted input. XML carrying a DOCTYPE or ENTITY declaration
is refused before parsing (entity expansion attacks), text is cleaned and
capped by nlp.clean, and nothing in a headline is ever acted on.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import re
import sqlite3
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from urllib.parse import quote

from .. import db
from ..net import Fetcher, SourceUnavailable, default_fetcher
from . import nlp

FEEDS = {
    "et_rss": "https://economictimes.indiatimes.com/markets/stocks/rssfeeds/2146842.cms",
    "mint_rss": "https://www.livemint.com/rss/markets",
    "rbi_rss": "https://www.rbi.org.in/pressreleases_rss.xml",
}
SOURCE_QUALITY = {"rbi_rss": 1.0, "et_rss": 0.7, "mint_rss": 0.7, "yahoo_rss": 0.6}
TTL = 30 * 60


class FeedError(RuntimeError):
    pass


def yahoo_feed(yahoo_symbol: str) -> str:
    return (f"https://feeds.finance.yahoo.com/rss/2.0/headline?s={quote(yahoo_symbol, safe='.^')}"
            "&region=IN&lang=en-IN")


@dataclass
class Item:
    id: str
    source: str
    title: str
    link: str
    published_at: str | None
    summary: str = ""
    symbols: list[str] = field(default_factory=list)
    events: list[str] = field(default_factory=list)
    sentiment: dict = field(default_factory=dict)
    relevance: float = 0.0
    source_quality: float = 0.5

    def to_dict(self) -> dict:
        return dict(self.__dict__)


def _norm_title(t: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", t.lower()).strip()


def parse_rss(data: bytes, source: str) -> list[Item]:
    head = data[:4096].lower()
    if b"<!doctype" in head or b"<!entity" in data.lower():
        raise FeedError(f"{source}: feed declares a DOCTYPE or ENTITY; refused for safety")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise FeedError(f"{source}: not well-formed XML ({exc})") from None
    out = []
    for it in root.iter("item"):
        title = nlp.clean(it.findtext("title") or "")
        link = (it.findtext("link") or "").strip()[:500]
        if not title or not link.startswith("https://") and not link.startswith("http://"):
            continue
        pub = None
        raw = it.findtext("pubDate")
        if raw:
            try:
                pub = parsedate_to_datetime(raw.strip()).astimezone(dt.timezone.utc).isoformat()
            except (TypeError, ValueError):
                pub = None
        summary = nlp.clean(it.findtext("description") or "")[:400]
        iid = hashlib.sha1(_norm_title(title).encode()).hexdigest()[:20]
        out.append(Item(iid, source, title, link, pub, summary, source_quality=SOURCE_QUALITY.get(source, 0.5)))
    return out


def fetch(source: str, url: str, fetcher: Fetcher) -> list[Item]:
    try:
        res = fetcher.get(source, url, ttl_seconds=TTL)
    except SourceUnavailable as exc:
        raise FeedError(str(exc)) from None
    return parse_rss(res.data, source)


def enrich(items: list[Item], mapper: nlp.EntityMapper | None, held: set[str], watch: set[str],
           forced_symbol: str | None = None, now: dt.datetime | None = None) -> list[Item]:
    now = now or dt.datetime.now(dt.timezone.utc)
    for it in items:
        text = f"{it.title}. {it.summary}"
        it.events = nlp.events(text)
        it.sentiment = nlp.sentiment(it.title)
        syms = mapper.find(text) if mapper else []
        if forced_symbol and forced_symbol not in syms:
            syms.insert(0, forced_symbol)
        it.symbols = syms
        base = 1.0 if held & set(syms) else 0.8 if watch & set(syms) else 0.6 if syms else 0.3
        if it.source == "rbi_rss" and "monetary_policy" in it.events:
            base = max(base, 0.9)
        age_h = 48.0
        if it.published_at:
            age_h = max((now - dt.datetime.fromisoformat(it.published_at)).total_seconds() / 3600, 0)
        it.relevance = round(base * (0.5 ** (age_h / 72)) * (0.5 + 0.5 * it.source_quality), 3)
    return items


def store(conn: sqlite3.Connection, items: list[Item]) -> int:
    n = 0
    with db.transaction(conn):
        for it in items:
            cur = conn.execute(
                "INSERT OR IGNORE INTO news_items(id, published_at, retrieved_at, source, title, link, summary, "
                "symbols, events, sentiment, relevance, source_quality) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (it.id, it.published_at, db.now_iso(), it.source, it.title, it.link, it.summary,
                 ",".join(it.symbols), ",".join(it.events), it.sentiment.get("score"), it.relevance,
                 it.source_quality))
            n += cur.rowcount
    return n


def ingest(conn: sqlite3.Connection, symbols: list[str], instruments: list[dict] | None = None,
           held: set[str] | None = None, watch: set[str] | None = None, fetcher: Fetcher | None = None,
           include_market: bool = True) -> dict:
    """Fetch market feeds and per-symbol feeds, enrich, dedupe, store."""
    fetcher = fetcher or default_fetcher()
    mapper = nlp.EntityMapper(instruments) if instruments else None
    held, watch = held or set(), watch or set()
    report = {"sources": {}, "new": 0, "items": 0}
    collected: dict[str, Item] = {}
    jobs = [(s, u, None) for s, u in FEEDS.items()] if include_market else []
    jobs += [("yahoo_rss", yahoo_feed(s if "." in s else s + ".NS"), s.removesuffix(".NS")) for s in symbols]
    for source, url, sym in jobs:
        label = source if sym is None else f"{source}:{sym}"
        try:
            items = enrich(fetch(source, url, fetcher), mapper, held, watch, forced_symbol=sym)
            report["sources"][label] = {"status": "ok", "items": len(items)}
        except FeedError as exc:
            report["sources"][label] = {"status": "failed", "error": str(exc)[:200]}
            continue
        for it in items:
            prev = collected.get(it.id)
            if prev is None:
                collected[it.id] = it
            else:  # the same story from another feed: merge symbols, keep the better source
                prev.symbols = list(dict.fromkeys(prev.symbols + it.symbols))
                if it.source_quality > prev.source_quality:
                    it.symbols = prev.symbols
                    collected[it.id] = it
    report["items"] = len(collected)
    report["new"] = store(conn, list(collected.values()))
    report["failed_sources"] = [k for k, v in report["sources"].items() if v["status"] == "failed"]
    return report


def recent(conn: sqlite3.Connection, symbol: str | None = None, days: int = 14, limit: int = 50) -> list[dict]:
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).isoformat()
    q = "SELECT * FROM news_items WHERE COALESCE(published_at, retrieved_at) >= ?"
    args: list = [since]
    if symbol:
        q += " AND (',' || symbols || ',') LIKE ?"
        args.append(f"%,{symbol.removesuffix('.NS')},%")
    rows = conn.execute(q + " ORDER BY relevance DESC, published_at DESC LIMIT ?", args + [limit]).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["symbols"] = [s for s in d["symbols"].split(",") if s]
        d["events"] = [e for e in d["events"].split(",") if e]
        out.append(d)
    return out


def company_view(items: list[dict]) -> dict:
    """Aggregate a company's recent items: sentiment, events, conflicts, catalysts."""
    if not items:
        return {"status": "no_recent_news", "items": 0}
    scores = [i["sentiment"] for i in items if i.get("sentiment") is not None]
    events: dict[str, int] = {}
    for i in items:
        for e in i["events"]:
            events[e] = events.get(e, 0) + 1
    by_day: dict[str, dict[str, set]] = {}
    for i in items:
        day = (i.get("published_at") or i["retrieved_at"])[:10]
        s = i.get("sentiment") or 0
        lab = "pos" if s > 0.15 else "neg" if s < -0.15 else None
        if lab:
            by_day.setdefault(day, {"pos": set(), "neg": set()})[lab].add(i["source"])
    conflicts = [{"date": d, "positive_sources": sorted(v["pos"]), "negative_sources": sorted(v["neg"])}
                 for d, v in by_day.items() if v["pos"] and v["neg"]]
    weights = [i["relevance"] or 0.1 for i in items if i.get("sentiment") is not None]
    avg = sum(s * w for s, w in zip(scores, weights, strict=True)) / sum(weights) if weights else 0.0
    return {"status": "ok", "items": len(items), "weighted_sentiment": round(avg, 3),
            "events": events, "conflicting_reports": conflicts,
            "catalysts": [i["title"] for i in items if set(i["events"]) & {"earnings", "dividend", "bonus", "split",
                                                                          "buyback", "merger", "acquisition"}][:5],
            "governance_or_regulatory": [i["title"] for i in items
                                         if set(i["events"]) & {"governance_concern", "regulatory_action"}][:5],
            "method": "relevance-weighted lexicon sentiment of headlines; an observation, not a return forecast",
            "headlines": [{k: i[k] for k in ("title", "source", "published_at", "link", "sentiment", "events")}
                          for i in items[:10]]}
