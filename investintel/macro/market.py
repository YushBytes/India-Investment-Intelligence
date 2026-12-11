"""Market context: indices, global and macro series, breadth, regime.

Series come from Yahoo's chart endpoint (unofficial), verified on 11
December 2026 for every symbol in SERIES. Each is cached for six hours.

Unavailable, and reported as unavailable rather than approximated:
FII/DII flows (NSE API answers 403), CPI, GDP and the repo-rate series (no
verified free API; RBI press releases arrive as news events instead).

The regime is a set of named votes, each with the number behind it. The
label is the majority; its confidence is the share of votes that agree.
Nothing here forecasts: it describes the state of the market today.
"""

from __future__ import annotations

import datetime as dt
from urllib.parse import quote

import pandas as pd

from ..net import Fetcher, SourceUnavailable, default_fetcher
from ..prices import PriceStore

SERIES = {
    "^NSEI": "NIFTY 50", "^BSESN": "SENSEX", "^NSEBANK": "NIFTY BANK", "^INDIAVIX": "India VIX",
    "^CRSLDX": "NIFTY 500", "^NSMIDCP": "NIFTY Midcap 100", "^CNXIT": "NIFTY IT", "^CNXPHARMA": "NIFTY Pharma",
    "^CNXFMCG": "NIFTY FMCG", "^CNXAUTO": "NIFTY Auto", "^CNXMETAL": "NIFTY Metal",
    "^CNXREALTY": "NIFTY Realty", "^CNXENERGY": "NIFTY Energy", "^CNXINFRA": "NIFTY Infra",
    "^CNXPSUBANK": "NIFTY PSU Bank", "NIFTY_FIN_SERVICE.NS": "NIFTY Financial Services",
    "INR=X": "USD/INR", "BZ=F": "Brent crude (futures)", "^GSPC": "S&P 500", "^TNX": "US 10-year yield",
    "GC=F": "Gold (futures)", "DX-Y.NYB": "US dollar index", "^N225": "Nikkei 225", "^HSI": "Hang Seng",
}
SECTOR_INDICES = ["^CNXIT", "^CNXPHARMA", "^CNXFMCG", "^CNXAUTO", "^CNXMETAL", "^CNXREALTY", "^CNXENERGY",
                  "^CNXINFRA", "^CNXPSUBANK", "NIFTY_FIN_SERVICE.NS", "^NSEBANK"]
UNAVAILABLE = {
    "fii_dii_flows": "NSE's API answers 403 to a plain client; not bypassed",
    "cpi_inflation": "no verified free machine-readable source",
    "gdp": "no verified free machine-readable source",
    "repo_rate_series": "no verified free API; RBI policy announcements are ingested from the RBI press-release feed",
}
TTL = 6 * 3600


def chart_url(sym: str, years: int = 3) -> str:
    return (f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(sym, safe='.=-_')}"
            f"?range={years}y&interval=1d")


def parse_chart(payload: dict) -> pd.Series:
    try:
        r = payload["chart"]["result"][0]
        ts = r["timestamp"]
        close = r["indicators"]["quote"][0]["close"]
    except (KeyError, IndexError, TypeError):
        raise ValueError("chart payload has no prices") from None
    s = pd.Series(close, index=pd.to_datetime(ts, unit="s").normalize(), dtype=float).dropna()
    s = s[~s.index.duplicated(keep="last")]
    if s.empty or (s <= 0).any():
        raise ValueError("chart payload has no valid prices")
    return s


def series(sym: str, fetcher: Fetcher | None = None, years: int = 3) -> pd.Series:
    fetcher = fetcher or default_fetcher()
    res = fetcher.get("yahoo_chart", chart_url(sym, years), ttl_seconds=TTL)
    return parse_chart(res.json())


def snapshot(fetcher: Fetcher | None = None, symbols: list[str] | None = None) -> dict:
    """Latest level, day change and trend facts for each series."""
    out, failed = {}, {}
    for sym in symbols or list(SERIES):
        try:
            s = series(sym, fetcher)
        except (SourceUnavailable, ValueError) as exc:
            failed[sym] = str(exc)[:160]
            continue
        last = float(s.iloc[-1])
        row = {"name": SERIES.get(sym, sym), "last": round(last, 2), "date": s.index[-1].date().isoformat(),
               "change_1d_pct": round((last / s.iloc[-2] - 1) * 100, 2) if len(s) > 1 else None,
               "change_1m_pct": round((last / s.iloc[-22] - 1) * 100, 2) if len(s) > 22 else None,
               "change_3m_pct": round((last / s.iloc[-64] - 1) * 100, 2) if len(s) > 64 else None,
               "change_1y_pct": round((last / s.iloc[-253] - 1) * 100, 2) if len(s) > 253 else None}
        if len(s) >= 200:
            row["sma200"] = round(float(s.iloc[-200:].mean()), 2)
            row["above_sma200"] = last > row["sma200"]
        if len(s) >= 50:
            row["sma50"] = round(float(s.iloc[-50:].mean()), 2)
        row["_series"] = s
        out[sym] = row
    return {"series": out, "failed": failed, "unavailable": UNAVAILABLE}


def breadth(store: PriceStore, symbols: list[str], last_session: dt.date | None = None) -> dict:
    """Breadth over the stored universe. Coverage is reported, not assumed."""
    adv = dec = unch = above50 = above200 = hi52 = lo52 = n = n200 = 0
    for sym in symbols:
        f = store.frame(sym, start=(last_session or dt.date.today()) - dt.timedelta(days=420))
        if len(f) < 2:
            continue
        if last_session and f.index[-1].date() < last_session - dt.timedelta(days=4):
            continue
        c = f["aclose"]
        n += 1
        ch = c.iloc[-1] / c.iloc[-2] - 1
        adv += ch > 0.0005
        dec += ch < -0.0005
        unch += abs(ch) <= 0.0005
        if len(c) >= 50:
            above50 += c.iloc[-1] > c.iloc[-50:].mean()
        if len(c) >= 200:
            n200 += 1
            above200 += c.iloc[-1] > c.iloc[-200:].mean()
        if len(c) >= 250:
            hi52 += c.iloc[-1] >= c.iloc[-250:].max() * 0.999
            lo52 += c.iloc[-1] <= c.iloc[-250:].min() * 1.001
    if n == 0:
        return {"status": "unavailable", "reason": "no current stored prices for the universe"}
    return {"status": "ok", "coverage": f"{n} of {len(symbols)} symbols with current prices",
            "advances": int(adv), "declines": int(dec), "unchanged": int(unch),
            "advance_decline_ratio": round(adv / dec, 2) if dec else None,
            "pct_above_50dma": round(above50 / n * 100, 1),
            "pct_above_200dma": round(above200 / n200 * 100, 1) if n200 else None,
            "new_52w_highs": int(hi52), "new_52w_lows": int(lo52)}


def _vote(votes: list, name: str, value, condition: bool | None, yes: str, no: str, evidence: str) -> None:
    if condition is None:
        votes.append({"signal": name, "value": value, "vote": None, "evidence": evidence + " (unavailable)"})
    else:
        votes.append({"signal": name, "value": value, "vote": yes if condition else no, "evidence": evidence})


def regime(snap: dict, br: dict | None = None) -> dict:
    s = snap["series"]
    nifty = s.get("^NSEI")
    # ---- trend
    trend_votes: list[dict] = []
    if nifty:
        ser = nifty["_series"]
        _vote(trend_votes, "nifty_vs_200dma", nifty["last"], nifty.get("above_sma200"), "bullish", "bearish",
              f"NIFTY 50 {nifty['last']} vs 200-day {nifty.get('sma200')}")
        sma50 = ser.rolling(50).mean()
        slope = float(sma50.iloc[-1] / sma50.iloc[-21] - 1) if len(ser) > 71 else None
        _vote(trend_votes, "nifty_50dma_slope_1m", None if slope is None else round(slope * 100, 2),
              None if slope is None else slope > 0, "bullish", "bearish", "change in the 50-day average over a month")
        _vote(trend_votes, "nifty_3m_return", nifty.get("change_3m_pct"),
              None if nifty.get("change_3m_pct") is None else nifty["change_3m_pct"] > 0, "bullish", "bearish",
              "NIFTY 50 three-month change, percent")
    if br and br.get("status") == "ok":
        p = br.get("pct_above_200dma")
        _vote(trend_votes, "breadth_above_200dma", p, None if p is None else p > 50, "bullish", "bearish",
              f"share of stored universe above its 200-day average ({br['coverage']})")
    # ---- volatility
    vix = s.get("^INDIAVIX")
    vol_label, vol_ev = "unknown", "India VIX unavailable"
    if vix:
        vs = vix["_series"]
        pct = float((vs < vs.iloc[-1]).mean() * 100)
        vol_label = "high_volatility" if pct >= 75 else "low_volatility" if pct <= 25 else "normal_volatility"
        vol_ev = f"India VIX {vix['last']} at the {pct:.0f}th percentile of its last {len(vs)} sessions"
    # ---- risk appetite
    risk_votes: list[dict] = []
    if nifty:
        _vote(risk_votes, "nifty_trend", nifty["last"], nifty.get("above_sma200"), "risk_on", "risk_off",
              f"NIFTY 50 {nifty['last']} against its 200-day average {nifty.get('sma200')}")
    inr = s.get("INR=X")
    if inr:
        _vote(risk_votes, "rupee_3m", inr.get("change_3m_pct"),
              None if inr.get("change_3m_pct") is None else inr["change_3m_pct"] < 1.0, "risk_on", "risk_off",
              "USD/INR three-month change; a rupee falling over 1% counts as risk-off")
    oil = s.get("BZ=F")
    if oil:
        _vote(risk_votes, "crude_3m", oil.get("change_3m_pct"),
              None if oil.get("change_3m_pct") is None else oil["change_3m_pct"] < 10, "risk_on", "risk_off",
              "Brent three-month change; a rise over 10% counts as risk-off for an importer")
    spx = s.get("^GSPC")
    if spx:
        _vote(risk_votes, "global_equities", spx["last"], spx.get("above_sma200"), "risk_on", "risk_off",
              f"S&P 500 {spx['last']} against its 200-day average {spx.get('sma200')}")
    if vix:
        _vote(risk_votes, "volatility", vix["last"], vol_label != "high_volatility", "risk_on", "risk_off", vol_ev)

    def decide(vs: list[dict], a: str, b: str, neutral: str) -> tuple[str, float, int]:
        cast = [v["vote"] for v in vs if v["vote"]]
        if not cast:
            return "unknown", 0.0, 0
        share_a = cast.count(a) / len(cast)
        label = a if share_a >= 0.66 else b if share_a <= 0.34 else neutral
        conf = max(share_a, 1 - share_a) if label != neutral else 1 - abs(share_a - 0.5) * 2
        return label, round(conf, 2), len(cast)

    trend, tconf, tn = decide(trend_votes, "bullish", "bearish", "neutral")
    risk, rconf, rn = decide(risk_votes, "risk_on", "risk_off", "mixed")
    return {
        "trend": {"label": trend, "confidence": tconf, "signals_counted": tn, "votes": trend_votes},
        "volatility": {"label": vol_label, "evidence": vol_ev},
        "risk_appetite": {"label": risk, "confidence": rconf, "signals_counted": rn, "votes": risk_votes},
        "summary": f"{trend} trend, {vol_label.replace('_', ' ')}, {risk.replace('_', '-')}",
        "method": "majority of named signals; confidence is the share agreeing; a description, not a forecast",
        "unavailable_inputs": UNAVAILABLE,
    }


def sector_performance(snap: dict) -> list[dict]:
    rows = []
    n = snap["series"].get("^NSEI")
    for sym in SECTOR_INDICES:
        r = snap["series"].get(sym)
        if not r:
            continue
        rows.append({"index": r["name"], "symbol": sym, "change_1m_pct": r.get("change_1m_pct"),
                     "change_3m_pct": r.get("change_3m_pct"), "change_1y_pct": r.get("change_1y_pct"),
                     "relative_3m_pp": round(r["change_3m_pct"] - n["change_3m_pct"], 2)
                     if n and r.get("change_3m_pct") is not None and n.get("change_3m_pct") is not None else None})
    return sorted(rows, key=lambda x: -(x["relative_3m_pp"] if x["relative_3m_pp"] is not None else -1e9))


def public(snap: dict) -> dict:
    """The snapshot without the pandas series, for JSON."""
    return {"series": {k: {kk: vv for kk, vv in v.items() if kk != "_series"} for k, v in snap["series"].items()},
            "failed": snap["failed"], "unavailable": snap["unavailable"]}


def vix_percentile(s: pd.Series) -> float:
    return float((s < s.iloc[-1]).mean() * 100) if len(s) else float("nan")

