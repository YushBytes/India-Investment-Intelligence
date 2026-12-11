"""Every external request investintel makes, through one guarded path (ADR-02).

Requests go through indiacore's HttpTransport (HTTPS only, declared hosts,
timeouts, size limits, header-free errors). This module adds what a
market-wide application needs on top:

* a declared Source per external site, with its hosts, its terms and its
  politeness interval;
* a per-source rate limiter that is safe to share between threads;
* a circuit breaker, so a source that has failed several times in a row is
  reported unavailable immediately instead of being hammered;
* a TTL file cache under III_HOME, so a re-run inside the TTL makes no request.

A failure is always an exception, never empty bytes. Callers decide what a
failure means; they cannot mistake it for an empty answer.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from indiacore import rate_limit
from indiacore import retry as retry_mod
from indiacore.providers import transport as tr

from . import paths

USER_AGENT = "IndiaInvestmentIntelligence/0.4 (personal research; python-urllib)"


class SourceUnavailable(RuntimeError):
    """The source could not be reached or refused the request."""


class NotFound(SourceUnavailable):
    """The source answered, and has nothing at this address (HTTP 404/410).

    An answer about the item, not a failure of the source, so it does not
    trip the circuit breaker.
    """


@dataclass(frozen=True)
class Source:
    name: str
    hosts: tuple[str, ...]
    min_interval: float
    official: bool
    terms_url: str
    notes: str = ""


SOURCES: dict[str, Source] = {s.name: s for s in [
    Source("nse_archives", ("nsearchives.nseindia.com",), 2.0, True,
           "https://www.nseindia.com/terms-conditions",
           "Static CSV files: index constituents, equity and ETF masters."),
    Source("yahoo_fundamentals", ("query1.finance.yahoo.com", "query2.finance.yahoo.com"), 1.0,
           False, "https://legal.yahoo.com/us/en/yahoo/terms/otos/index.html",
           "Unofficial fundamentals-timeseries endpoint. May change without notice."),
    Source("yahoo_chart", ("query1.finance.yahoo.com", "query2.finance.yahoo.com"), 1.0, False,
           "https://legal.yahoo.com/us/en/yahoo/terms/otos/index.html",
           "Unofficial chart endpoint, used for macro series and corporate action events."),
    Source("yahoo_rss", ("feeds.finance.yahoo.com",), 1.0, False,
           "https://legal.yahoo.com/us/en/yahoo/terms/otos/index.html",
           "Per-ticker headline RSS."),
    Source("et_rss", ("economictimes.indiatimes.com",), 2.0, False,
           "https://economictimes.indiatimes.com/terms-conditions",
           "Economic Times markets RSS feed, headlines and links only."),
    Source("mint_rss", ("www.livemint.com",), 2.0, False,
           "https://www.livemint.com/terms-of-use", "Mint markets RSS feed, headlines only."),
    Source("rbi_rss", ("www.rbi.org.in",), 2.0, True, "https://www.rbi.org.in/Scripts/Disclaimer.aspx",
           "Reserve Bank of India press releases RSS."),
    Source("anthropic", ("api.anthropic.com",), 0.5, False,
           "https://www.anthropic.com/legal/commercial-terms",
           "Optional LLM narrative. Used only when ANTHROPIC_API_KEY is set and enabled."),
]}


@dataclass
class Breaker:
    threshold: int = 4
    cooldown: float = 300.0
    failures: int = 0
    opened_at: float | None = None

    def allow(self, now: float) -> bool:
        if self.opened_at is None:
            return True
        if now - self.opened_at >= self.cooldown:
            self.opened_at = None
            self.failures = self.threshold - 1  # half-open: one more failure re-opens
            return True
        return False

    def success(self) -> None:
        self.failures = 0
        self.opened_at = None

    def failure(self, now: float) -> None:
        self.failures += 1
        if self.failures >= self.threshold:
            self.opened_at = now


@dataclass
class FetchResult:
    data: bytes
    from_cache: bool
    fetched_at: float
    age_seconds: float
    source: str
    url: str

    def json(self) -> Any:
        return json.loads(self.data.decode("utf-8"))


@dataclass
class SourceStats:
    requests: int = 0
    cache_hits: int = 0
    failures: int = 0
    last_error: str = ""
    last_success: float | None = None


class Fetcher:
    """Shared by every source module. Build one per process."""

    def __init__(self, transport: Any = None, cache_dir: Path | None = None,
                 clock: Callable[[], float] = time.time, sleeper: Callable[[float], None] | None = None,
                 use_cache: bool = True, retry_policy: Any = None, rate_scale: float = 1.0):
        hosts = sorted({h for s in SOURCES.values() for h in s.hosts})
        self.transport = transport or tr.HttpTransport(hosts, timeout=25.0, user_agent=USER_AGENT)
        self._cache_dir = cache_dir
        self.clock = clock
        self.use_cache = use_cache
        self.policy = retry_policy or retry_mod.RetryPolicy(
            attempts=3, base_delay=1.0, max_delay=20.0,
            **({"sleeper": sleeper} if sleeper is not None else {}))
        self._sleeper = sleeper
        self._locks: dict[str, threading.Lock] = {}
        self._limiters: dict[str, rate_limit.RateLimiter] = {}
        self.breakers: dict[str, Breaker] = {}
        self.stats: dict[str, SourceStats] = {}
        self._guard = threading.Lock()
        self.rate_scale = rate_scale

    # ------------------------------------------------------------ plumbing

    @property
    def cache_dir(self) -> Path:
        if self._cache_dir is None:
            self._cache_dir = paths.cache_dir() / "http"
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        return self._cache_dir

    def _state(self, source: Source):
        with self._guard:
            if source.name not in self._limiters:
                kw = {}
                if self._sleeper is not None:
                    kw["sleeper"] = self._sleeper
                self._limiters[source.name] = rate_limit.RateLimiter(
                    source.name, min_interval=source.min_interval * self.rate_scale, burst=1, **kw)
                self._locks[source.name] = threading.Lock()
                self.breakers[source.name] = Breaker()
                self.stats[source.name] = SourceStats()
            return (self._limiters[source.name], self._locks[source.name],
                    self.breakers[source.name], self.stats[source.name])

    def _cache_file(self, url: str) -> Path:
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:32]
        return self.cache_dir / digest[:2] / f"{digest}.bin"

    def cached(self, url: str, ttl_seconds: float | None) -> FetchResult | None:
        if not self.use_cache or ttl_seconds is None or ttl_seconds <= 0:
            return None
        path = self._cache_file(url)
        meta = path.with_suffix(".json")
        if not path.exists() or not meta.exists():
            return None
        try:
            info = json.loads(meta.read_text(encoding="utf-8"))
            age = self.clock() - float(info["fetched_at"])
            if age > ttl_seconds or age < -60:
                return None
            return FetchResult(path.read_bytes(), True, float(info["fetched_at"]), age,
                               info.get("source", ""), url)
        except (OSError, ValueError, KeyError):
            return None

    def _store(self, url: str, source: str, data: bytes, fetched_at: float) -> None:
        if not self.use_cache:
            return
        path = self._cache_file(url)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(path)
        path.with_suffix(".json").write_text(
            json.dumps({"fetched_at": fetched_at, "source": source}), encoding="utf-8")

    # ------------------------------------------------------------------ API

    def get(self, source_name: str, url: str, ttl_seconds: float | None = None,
            headers: dict[str, str] | None = None) -> FetchResult:
        source = SOURCES[source_name]
        limiter, lock, breaker, stats = self._state(source)
        hit = self.cached(url, ttl_seconds)
        if hit is not None:
            stats.cache_hits += 1
            hit.source = source_name
            return hit
        now = self.clock()
        if not breaker.allow(now):
            raise SourceUnavailable(
                f"{source_name} is paused after {breaker.failures} consecutive failures "
                f"(circuit open for {breaker.cooldown:.0f}s). Last error: {stats.last_error}")
        stats.requests += 1
        try:
            with lock:
                limiter.acquire()
            data = self.policy.run(lambda: self.transport.get_bytes(url, headers),
                                   on_rate_limited=lambda ra: limiter.note_rate_limited(ra),
                                   describe=f"{source_name} request")
        except rate_limit.RateLimited as exc:
            stats.failures += 1
            stats.last_error = str(exc)
            breaker.failure(self.clock())
            raise SourceUnavailable(str(exc)) from None
        except tr.HttpError as exc:
            if exc.status in (404, 410):
                raise NotFound(f"{source_name}: nothing at {tr._scrub(url)} (HTTP {exc.status})") from None
            stats.failures += 1
            stats.last_error = retry_mod._safe(exc)
            breaker.failure(self.clock())
            raise SourceUnavailable(f"{source_name}: {stats.last_error}") from None
        except Exception as exc:  # transport and retry errors carry no headers
            stats.failures += 1
            stats.last_error = retry_mod._safe(exc)
            breaker.failure(self.clock())
            from . import logs
            logs.event("source.failure", 30, source=source_name, error=stats.last_error,
                       circuit_open=breaker.opened_at is not None)
            raise SourceUnavailable(f"{source_name}: {stats.last_error}") from None
        breaker.success()
        fetched = self.clock()
        stats.last_success = fetched
        self._store(url, source_name, data, fetched)
        return FetchResult(data, False, fetched, 0.0, source_name, url)

    def health(self) -> list[dict]:
        out = []
        for name, src in SOURCES.items():
            st = self.stats.get(name, SourceStats())
            br = self.breakers.get(name, Breaker())
            out.append({
                "source": name, "official": src.official, "hosts": list(src.hosts),
                "requests": st.requests, "cache_hits": st.cache_hits, "failures": st.failures,
                "circuit_open": br.opened_at is not None, "last_error": st.last_error,
                "terms_url": src.terms_url, "notes": src.notes,
            })
        return out


_DEFAULT: Fetcher | None = None


def default_fetcher() -> Fetcher:
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = Fetcher()
    return _DEFAULT


def set_default_fetcher(fetcher: Fetcher | None) -> None:
    global _DEFAULT
    _DEFAULT = fetcher
