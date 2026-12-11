"""The local daily price store: history once, then cheap incremental updates.

Full history comes from Yahoo through indiacore's MarketDataService, which
validates every bar and carries Yahoo's adjusted close (splits and
dividends) next to the traded close. That costs one request per symbol, so
for a market-wide universe the daily path is different:

    update_from_bhavcopy(day)   one NSE bhavcopy request appends that
                                session for every stored symbol

Appended bhavcopy rows are traded prices. They are consistent with the
stored adjusted history until a corporate action happens, so:

* a refresh re-fetches a short overlap and compares adjusted closes; if
  Yahoo has re-based the history (a split, bonus or dividend since the last
  fetch), the whole symbol is re-fetched;
* a day-on-day move beyond the split threshold in appended data marks the
  symbol `needs_full_refresh` rather than letting an unadjusted split into
  an indicator;
* price_meta records when each symbol last had a full refresh, so the age
  of its adjustment basis is visible.

Prices are stored as floats in rupees for analytics. Money amounts that
matter to the portfolio are stored in paise elsewhere.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
from dataclasses import dataclass, field
from typing import Any, Iterable

import numpy as np
import pandas as pd

from indiacore import calendar_in as cal
from indiacore.data_service import MarketDataService
from indiacore.marketdata.cache import Cache
from indiacore.symbols import NSE, IndexSymbol, Symbol

from . import paths

HISTORY_START = dt.date(2005, 1, 1)
OVERLAP_DAYS = 10
ADJUSTMENT_DRIFT = 0.005      # 0.5% change in a stored adjusted close means re-based history
SPLIT_MOVE = 0.45             # phase 3's split threshold


class PriceError(RuntimeError):
    pass


@dataclass
class RefreshResult:
    symbol: str
    status: str            # ok | refreshed_full | up_to_date | failed | empty
    rows: int = 0
    first_day: str | None = None
    last_day: str | None = None
    detail: str = ""
    provider: str | None = None
    outcome: str | None = None

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def parse_symbol(text: str) -> Any:
    """'SBIN', 'SBIN.NS', '^NSEI' -> indiacore Symbol or IndexSymbol."""
    t = text.strip().upper()
    if t.startswith("^"):
        return IndexSymbol(t)
    if t.endswith(".NS") or t.endswith(".BO"):
        return Symbol.parse_yahoo(t)
    return Symbol(t, NSE)


def key(symbol: Any) -> str:
    """The store key: the Yahoo spelling (SBIN.NS, ^NSEI)."""
    if isinstance(symbol, str):
        symbol = parse_symbol(symbol)
    return symbol.symbol if isinstance(symbol, IndexSymbol) else symbol.yahoo


class PriceStore:
    def __init__(self, conn: sqlite3.Connection, service: MarketDataService | None = None,
                 today: dt.date | None = None):
        self.conn = conn
        self._service = service
        self._today = today

    @property
    def service(self) -> MarketDataService:
        if self._service is None:
            self._service = MarketDataService(cache=Cache(str(paths.cache_dir() / "indiacore")))
        return self._service

    def today(self) -> dt.date:
        return self._today or cal.now_ist().date()

    # ---------------------------------------------------------------- meta

    def meta(self, symbol: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM price_meta WHERE symbol=?", (key(symbol),)).fetchone()

    def stored_symbols(self) -> list[str]:
        return [r[0] for r in self.conn.execute("SELECT symbol FROM price_meta ORDER BY symbol")]

    def _set_meta(self, sym: str, status: str, detail: str = "", full: bool = False) -> None:
        row = self.conn.execute("SELECT MIN(day), MAX(day) FROM prices WHERE symbol=?", (sym,)).fetchone()
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        self.conn.execute(
            "INSERT INTO price_meta(symbol, first_day, last_day, last_full_refresh, status, detail) "
            "VALUES (?,?,?,?,?,?) ON CONFLICT(symbol) DO UPDATE SET first_day=excluded.first_day, "
            "last_day=excluded.last_day, status=excluded.status, detail=excluded.detail, "
            "last_full_refresh=COALESCE(?, price_meta.last_full_refresh)",
            (sym, row[0], row[1], now if full else None, status, detail, now if full else None))

    # ------------------------------------------------------------- writing

    def _write_bars(self, sym: str, bars: Iterable[Any], source: str, replace_all: bool = False) -> int:
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        rows = []
        for b in bars:
            if isinstance(b, dict):  # a cached row from indiacore
                day, o, h, lo, c = b["session_date"], b["open"], b["high"], b["low"], b["close"]
                adj, vol = b.get("adj_close"), b.get("volume")
            else:
                day = b.session_date.isoformat()
                o, h, lo, c = (str(b.open.as_rupees), str(b.high.as_rupees), str(b.low.as_rupees),
                               str(b.close.as_rupees))
                adj = str(b.adj_close.as_rupees) if b.adj_close is not None else None
                vol = b.volume
            rows.append((sym, day, float(o), float(h), float(lo), float(c),
                         float(adj) if adj is not None else None,
                         int(vol) if vol is not None else None, source, now))
        self.conn.execute("BEGIN")
        try:
            if replace_all:
                self.conn.execute("DELETE FROM prices WHERE symbol=?", (sym,))
            self.conn.executemany(
                "INSERT OR REPLACE INTO prices(symbol, day, open, high, low, close, adj_close, volume, "
                "source, retrieved_at) VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise
        return len(rows)

    def last_session(self) -> dt.date:
        from indiacore import market as mkt
        if self._today is not None:
            return self._today
        return mkt.nse_market().last_completed_session(cal.now_ist())

    def _fetch_history(self, sym_obj: Any, start: dt.date, end: dt.date) -> tuple[list[Any], dict]:
        """Yahoo daily bars, validated one by one.

        indiacore's series policy refuses a whole series when one bar is
        impossible (NIFTYBEES has a historical bar with an open of zero), which
        is right for a quote and wrong for a 20-year store. Here an invalid
        bar is excluded, never repaired, and counted.
        """
        from indiacore.marketdata import validation
        from indiacore.providers import base
        yp = self.service.registry.get("yahoo")
        try:
            payload = yp.get_historical_bars(sym_obj, "1d", start, end)
        except base.ProviderError as exc:
            raise PriceError(f"yahoo: {exc}") from None
        if isinstance(payload, base.EmptyButValid):
            return [], {"dropped": 0, "warnings": 0, "note": payload.reason}
        kept, dropped, warnings, codes = [], 0, 0, {}
        for b in payload:
            q = validation.validate_bar(b, self.service.thresholds)
            if q.verdict == validation.INVALID:
                dropped += 1
                for c in q.codes():
                    codes[c] = codes.get(c, 0) + 1
                continue
            if q.verdict == validation.WARNING:
                warnings += 1
            kept.append(b)
        return kept, {"dropped": dropped, "dropped_codes": codes, "warnings": warnings}

    def refresh(self, symbol: str, full: bool = False, start: dt.date = HISTORY_START) -> RefreshResult:
        """Bring one symbol up to the last completed session from Yahoo."""
        sym_obj = parse_symbol(symbol)
        sym = key(sym_obj)
        end = self.last_session()
        meta = self.meta(sym)
        if meta and meta["last_day"] and not full and meta["status"] != "needs_full_refresh":
            last = dt.date.fromisoformat(meta["last_day"])
            if last >= end:
                return RefreshResult(sym, "up_to_date", 0, meta["first_day"], meta["last_day"])
            fetch_from = last - dt.timedelta(days=OVERLAP_DAYS)
        else:
            full, fetch_from = True, start
        try:
            bars, info = self._fetch_history(sym_obj, fetch_from, end)
        except PriceError as exc:
            self._set_meta(sym, "failed", str(exc)[:300])
            return RefreshResult(sym, "failed", detail=str(exc), provider="yahoo")
        if not bars:
            if full:
                self._set_meta(sym, "failed", "provider returned no valid bars")
            return RefreshResult(sym, "empty" if full else "up_to_date",
                                 detail=info.get("note", "no valid bars"), provider="yahoo")
        if not full:
            # Has the provider re-based the history since we stored it?
            stored = dict(self.conn.execute(
                "SELECT day, adj_close FROM prices WHERE symbol=? AND day>=?",
                (sym, fetch_from.isoformat())).fetchall())
            for b in bars:
                old = stored.get(b.session_date.isoformat())
                if old and b.adj_close is not None and                         abs(float(b.adj_close.as_rupees) / old - 1.0) > ADJUSTMENT_DRIFT:
                    return self.refresh(symbol, full=True, start=start)
        n = self._write_bars(sym, bars, "yahoo", replace_all=full)
        detail = f"{n} bars stored"
        if info["dropped"]:
            detail += f"; {info['dropped']} invalid bars excluded ({info['dropped_codes']})"
        self._set_meta(sym, "ok", detail, full=full)
        m = self.meta(sym)
        return RefreshResult(sym, "refreshed_full" if full else "ok", n, m["first_day"], m["last_day"],
                             detail=detail, provider="yahoo")

    def update_from_bhavcopy(self, day: dt.date, provider: Any = None) -> dict:
        """Append one NSE session for every stored NSE symbol. One request."""
        provider = provider or self.service.registry.get("nse_bhavcopy")
        stored = {s[:-3]: s for s in self.stored_symbols() if s.endswith(".NS")}
        if not stored:
            return {"day": day.isoformat(), "status": "nothing_stored", "appended": 0}
        result = provider.get_session(day, wanted=set(stored))
        bars = [] if not isinstance(result, list) else result
        best: dict[str, Any] = {}
        for b in bars:
            t = b.symbol.split(":")[-1]
            series = b.symbol  # canonical string; prefer EQ when several series
            if t not in best or "EQ" in series:
                best[t] = b
        appended, flagged = 0, []
        for t, b in best.items():
            sym = stored[t]
            prev = self.conn.execute("SELECT close, adj_close FROM prices WHERE symbol=? AND day<? "
                                     "ORDER BY day DESC LIMIT 1", (sym, day.isoformat())).fetchone()
            close = float(b.close.as_rupees)
            if prev and prev["close"] and abs(close / prev["close"] - 1.0) >= SPLIT_MOVE:
                self._set_meta(sym, "needs_full_refresh",
                               f"{day}: {close / prev['close'] - 1:+.0%} versus the previous close; likely a "
                               "corporate action, so unadjusted data was not appended")
                flagged.append(sym)
                continue
            self.conn.execute(
                "INSERT OR REPLACE INTO prices(symbol, day, open, high, low, close, adj_close, volume, source, "
                "retrieved_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (sym, day.isoformat(), float(b.open.as_rupees), float(b.high.as_rupees), float(b.low.as_rupees),
                 close, close, b.volume, "nse_bhavcopy", dt.datetime.now(dt.timezone.utc).isoformat()))
            self._set_meta(sym, "ok", f"appended {day} from the NSE bhavcopy")
            appended += 1
        missing = sorted(set(stored) - set(best))
        return {"day": day.isoformat(), "status": "ok", "appended": appended, "flagged": flagged,
                "not_in_bhavcopy": len(missing), "examples_missing": missing[:10]}

    # ------------------------------------------------------------- reading

    def frame(self, symbol: str, start: dt.date | None = None, end: dt.date | None = None) -> pd.DataFrame:
        """OHLCV indexed by date, with adjusted OHLC columns when available."""
        sym = key(symbol)
        q = "SELECT day, open, high, low, close, adj_close, volume, source FROM prices WHERE symbol=?"
        args: list[Any] = [sym]
        if start:
            q += " AND day>=?"
            args.append(start.isoformat())
        if end:
            q += " AND day<=?"
            args.append(end.isoformat())
        df = pd.read_sql_query(q + " ORDER BY day", self.conn, params=args)
        if df.empty:
            return df
        df["day"] = pd.to_datetime(df["day"])
        df = df.set_index("day")
        factor = (df["adj_close"] / df["close"]).where(df["adj_close"].notna(), 1.0)
        df["factor"] = factor.replace([np.inf, -np.inf], np.nan).fillna(1.0)
        for c in ("open", "high", "low", "close"):
            df["a" + c] = df[c] * df["factor"]
        df.attrs["symbol"] = sym
        m = self.meta(sym)
        df.attrs["status"] = m["status"] if m else "unknown"
        df.attrs["last_full_refresh"] = m["last_full_refresh"] if m else None
        return df

    def latest(self, symbol: str) -> tuple[dt.date, float] | None:
        row = self.conn.execute("SELECT day, close FROM prices WHERE symbol=? ORDER BY day DESC LIMIT 1",
                                (key(symbol),)).fetchone()
        return (dt.date.fromisoformat(row["day"]), row["close"]) if row else None

    def price_on(self, symbol: str, day: dt.date) -> float | None:
        row = self.conn.execute("SELECT close FROM prices WHERE symbol=? AND day<=? ORDER BY day DESC LIMIT 1",
                                (key(symbol), day.isoformat())).fetchone()
        return row["close"] if row else None

    def closes(self, symbols: list[str], start: dt.date | None = None, adjusted: bool = True) -> pd.DataFrame:
        """A wide frame of closes, one column per symbol, aligned on dates."""
        cols = {}
        for s in symbols:
            f = self.frame(s, start)
            if not f.empty:
                cols[key(s)] = f["aclose" if adjusted else "close"]
        return pd.DataFrame(cols).sort_index()

    def freshness(self, symbol: str, market_last_session: dt.date | None = None) -> dict:
        lt = self.latest(symbol)
        if lt is None:
            return {"status": "unavailable", "last_day": None}
        last_session = market_last_session
        if last_session is None:
            try:
                from indiacore import market as mkt
                last_session = mkt.nse_market().last_completed_session(cal.now_ist())
            except Exception:
                last_session = None
        behind = None
        if last_session:
            behind = int(np.busday_count(lt[0], last_session)) if lt[0] < last_session else 0
        status = "current" if behind == 0 else ("recent" if behind is not None and behind <= 2 else "stale")
        if behind is None:
            status = "unknown"
        return {"status": status, "last_day": lt[0].isoformat(), "last_close": lt[1],
                "last_completed_session": last_session.isoformat() if last_session else None,
                "weekdays_behind": behind}


@dataclass
class BulkRefresh:
    results: list[RefreshResult] = field(default_factory=list)

    def summary(self) -> dict:
        by: dict[str, int] = {}
        for r in self.results:
            by[r.status] = by.get(r.status, 0) + 1
        return {"requested": len(self.results), "by_status": by,
                "failed": [r.symbol for r in self.results if r.status in ("failed", "empty")]}


def refresh_many(store: PriceStore, symbols: list[str], full: bool = False,
                 progress: Any = None) -> BulkRefresh:
    """Refresh symbols one after another.

    Sequential on purpose: every request goes through indiacore's single
    Yahoo rate limiter, so threads would only queue behind it while sharing
    one SQLite connection. Parallelism that actually helps (prices and
    fundamentals, which have separate limiters) lives in the screener.
    """
    out = BulkRefresh()
    for i, s in enumerate(symbols, 1):
        try:
            r = store.refresh(s, full=full)
        except Exception as exc:  # one bad symbol must not stop a universe
            r = RefreshResult(s, "failed", detail=f"{type(exc).__name__}: {exc}")
        out.results.append(r)
        if progress:
            progress(i, len(symbols), r)
    return out
