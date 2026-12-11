"""Instrument universes from NSE's own published files.

Verified 11 December 2026, all HTTP 200 from nsearchives.nseindia.com:

    content/indices/ind_<index>list.csv   Company Name, Industry, Symbol, Series, ISIN Code
    content/equities/EQUITY_L.csv         every NSE-listed equity: symbol, name, series, ISIN
    content/equities/eq_etfseclist.csv    every NSE-listed ETF: symbol, underlying, ISIN

The index files are today's constituents. They carry no weights and no
history, so anything that uses them historically has survivorship bias, and
anything that needs weights (ETF look-through) works by membership only.
Both limits are stated wherever they matter.

A universe that cannot be loaded raises. It is never an empty list.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
from dataclasses import dataclass, field

from ..net import Fetcher, SourceUnavailable, default_fetcher

SOURCE = "nse_archives"
HOST = "https://nsearchives.nseindia.com"
TTL_SECONDS = 3 * 24 * 3600

INDEX_FILES: dict[str, tuple[str, str]] = {
    "nifty50": ("NIFTY 50", "/content/indices/ind_nifty50list.csv"),
    "niftynext50": ("NIFTY NEXT 50", "/content/indices/ind_niftynext50list.csv"),
    "nifty100": ("NIFTY 100", "/content/indices/ind_nifty100list.csv"),
    "nifty200": ("NIFTY 200", "/content/indices/ind_nifty200list.csv"),
    "nifty500": ("NIFTY 500", "/content/indices/ind_nifty500list.csv"),
    "niftymidcap150": ("NIFTY MIDCAP 150", "/content/indices/ind_niftymidcap150list.csv"),
    "niftysmallcap250": ("NIFTY SMALLCAP 250", "/content/indices/ind_niftysmallcap250list.csv"),
    "niftymicrocap250": ("NIFTY MICROCAP 250", "/content/indices/ind_niftymicrocap250_list.csv"),
    "niftytotalmarket": ("NIFTY TOTAL MARKET", "/content/indices/ind_niftytotalmarket_list.csv"),
    "niftybank": ("NIFTY BANK", "/content/indices/ind_niftybanklist.csv"),
    "niftyit": ("NIFTY IT", "/content/indices/ind_niftyitlist.csv"),
    "niftyfmcg": ("NIFTY FMCG", "/content/indices/ind_niftyfmcglist.csv"),
}
EQUITY_LIST = "/content/equities/EQUITY_L.csv"
ETF_LIST = "/content/equities/eq_etfseclist.csv"

# ETFs that track an index whose constituent file is published, for
# membership-based look-through. Weights are not published in these files.
ETF_TRACKS: dict[str, str] = {
    "NIFTYBEES": "nifty50", "NIFTYIETF": "nifty50", "SETFNIF50": "nifty50", "UTINIFTETF": "nifty50",
    "HDFCNIFETF": "nifty50", "ICICINIFTY": "nifty50", "JUNIORBEES": "niftynext50",
    "BANKBEES": "niftybank", "SETFNIFBK": "niftybank", "ITBEES": "niftyit",
    "MID150BEES": "niftymidcap150", "MIDCAPETF": "niftymidcap150",
}


class UniverseError(RuntimeError):
    pass


@dataclass
class Instrument:
    symbol: str                   # NSE ticker, e.g. SBIN
    name: str
    isin: str
    series: str
    kind: str                     # equity | etf
    industry: str = "unknown"     # NSE industry from an index file, when known
    underlying: str = ""          # ETFs only
    indices: list[str] = field(default_factory=list)

    @property
    def yahoo(self) -> str:
        return f"{self.symbol}.NS"

    def to_dict(self) -> dict:
        return {"symbol": self.symbol, "yahoo": self.yahoo, "name": self.name, "isin": self.isin,
                "series": self.series, "kind": self.kind, "industry": self.industry,
                "underlying": self.underlying, "indices": self.indices}


@dataclass
class Universe:
    name: str
    instruments: list[Instrument]
    sources: list[str]
    retrieved_at: dt.datetime
    notes: list[str] = field(default_factory=list)

    def __len__(self) -> int:
        return len(self.instruments)

    def symbols(self) -> list[str]:
        return [i.symbol for i in self.instruments]

    def by_symbol(self) -> dict[str, Instrument]:
        return {i.symbol: i for i in self.instruments}

    def to_dict(self) -> dict:
        return {"name": self.name, "size": len(self), "sources": self.sources,
                "retrieved_at": self.retrieved_at.isoformat(), "notes": self.notes,
                "instruments": [i.to_dict() for i in self.instruments]}


def _get_csv(path: str, fetcher: Fetcher, ttl: float) -> tuple[list[dict], dt.datetime]:
    try:
        res = fetcher.get(SOURCE, HOST + path, ttl_seconds=ttl)
    except SourceUnavailable as exc:
        raise UniverseError(f"could not load {path}: {exc}") from None
    text = res.data.decode("utf-8-sig", errors="replace")
    rows = []
    for row in csv.DictReader(io.StringIO(text)):
        rows.append({(k or "").strip(): (v or "").strip() for k, v in row.items()})
    if not rows:
        raise UniverseError(f"{path} was fetched but holds no rows")
    return rows, dt.datetime.fromtimestamp(res.fetched_at, dt.timezone.utc)


def load_index(key: str, fetcher: Fetcher | None = None, ttl: float = TTL_SECONDS) -> Universe:
    if key not in INDEX_FILES:
        raise UniverseError(f"unknown index {key!r}; known: {', '.join(sorted(INDEX_FILES))}")
    fetcher = fetcher or default_fetcher()
    label, path = INDEX_FILES[key]
    rows, when = _get_csv(path, fetcher, ttl)
    out = []
    for r in rows:
        sym = r.get("Symbol", "").upper()
        if not sym:
            continue
        out.append(Instrument(symbol=sym, name=r.get("Company Name", sym), isin=r.get("ISIN Code", ""),
                              series=r.get("Series", "EQ"), kind="equity",
                              industry=r.get("Industry") or "unknown", indices=[key]))
    if not out:
        raise UniverseError(f"{label} file had no usable symbols")
    return Universe(label, out, [HOST + path], when,
                    ["today's constituents as published by NSE; no weights, no history"])


def load_etfs(fetcher: Fetcher | None = None, ttl: float = TTL_SECONDS) -> Universe:
    fetcher = fetcher or default_fetcher()
    rows, when = _get_csv(ETF_LIST, fetcher, ttl)
    out = []
    for r in rows:
        sym = (r.get("Symbol") or "").upper()
        if not sym:
            continue
        out.append(Instrument(symbol=sym, name=r.get("SecurityName", sym),
                              isin=r.get("ISINNumber", ""), series="EQ", kind="etf",
                              industry="ETF", underlying=r.get("Underlying Asset", "")))
    return Universe("NSE ETFs", out, [HOST + ETF_LIST], when)


def load_all_equities(fetcher: Fetcher | None = None, ttl: float = TTL_SECONDS,
                      series: tuple[str, ...] = ("EQ", "BE")) -> Universe:
    """Every NSE-listed equity in the given series, enriched with industry
    from the NIFTY Total Market file where the company is a member."""
    fetcher = fetcher or default_fetcher()
    rows, when = _get_csv(EQUITY_LIST, fetcher, ttl)
    try:
        industries = {i.symbol: i.industry for i in load_index("niftytotalmarket", fetcher, ttl).instruments}
        note = []
    except UniverseError as exc:
        industries = {}
        note = [f"industry enrichment unavailable: {exc}"]
    out = []
    for r in rows:
        sym = (r.get("SYMBOL") or "").upper()
        ser = (r.get("SERIES") or "").upper()
        if not sym or ser not in series:
            continue
        out.append(Instrument(symbol=sym, name=r.get("NAME OF COMPANY", sym),
                              isin=r.get("ISIN NUMBER", ""), series=ser, kind="equity",
                              industry=industries.get(sym, "unknown")))
    return Universe("NSE cash market (" + "/".join(series) + ")", out, [HOST + EQUITY_LIST], when,
                    note + ["BE series trades on a trade-to-trade basis (delivery only)"])


def load(name: str, fetcher: Fetcher | None = None, watchlist: list[str] | None = None) -> Universe:
    """Resolve a universe name: an index key, 'nse_all', 'etfs', or 'watchlist'."""
    fetcher = fetcher or default_fetcher()
    if name in INDEX_FILES:
        return load_index(name, fetcher)
    if name == "nse_all":
        return load_all_equities(fetcher)
    if name == "etfs":
        return load_etfs(fetcher)
    if name == "watchlist":
        if not watchlist:
            raise UniverseError("the watchlist is empty")
        return custom(watchlist, fetcher)
    raise UniverseError(f"unknown universe {name!r}")


def custom(symbols: list[str], fetcher: Fetcher | None = None) -> Universe:
    """A user list, enriched with name and industry where NSE files know them."""
    fetcher = fetcher or default_fetcher()
    known: dict[str, Instrument] = {}
    notes = []
    for loader in (lambda: load_index("niftytotalmarket", fetcher), lambda: load_etfs(fetcher)):
        try:
            known.update(loader().by_symbol())
        except UniverseError as exc:
            notes.append(f"enrichment source unavailable: {exc}")
    out = []
    for raw in symbols:
        sym = raw.strip().upper().removesuffix(".NS")
        if not sym:
            continue
        inst = known.get(sym)
        out.append(Instrument(**{**inst.__dict__, "indices": list(inst.indices)}) if inst else
                   Instrument(symbol=sym, name=sym, isin="", series="EQ", kind="equity"))
    return Universe("custom", out, ["user list"], dt.datetime.now(dt.timezone.utc), notes)


def etf_lookthrough(etf_symbol: str, fetcher: Fetcher | None = None) -> list[str] | None:
    """Constituent symbols of the index an ETF tracks, or None if not known."""
    key = ETF_TRACKS.get(etf_symbol.upper().removesuffix(".NS"))
    if not key:
        return None
    return load_index(key, fetcher or default_fetcher()).symbols()
