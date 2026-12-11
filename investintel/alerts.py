"""Price-condition alerts for a long-term investor, on end-of-day prices.

The inherited trader-alerts skill rang on intraday stop and target levels
for day trades, against NYSE hours. This replacement checks the conditions
the research engine attaches to its recommendations, using the latest
stored NSE close:

    in_entry_zone        a BUY/ACCUMULATE/WAIT idea's price is inside its zone
    above_max_price      the price has run past the maximum acceptable entry
    below_invalidation   the price closed below the level that invalidates
                         the thesis (for an idea or a holding)
    review_due           the recommendation's review date has arrived

Prices are end-of-day or delayed, never live, and every alert carries the
date of the close it is based on. Nothing here sends a message or places an
order; the owner reads alerts in the CLI or the dashboard.
"""

from __future__ import annotations

import datetime as dt
import sqlite3

from .portfolio import ledger as lg
from .prices import PriceStore


def latest_recommendations(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT r.* FROM recommendations r JOIN (SELECT symbol, MAX(id) AS id FROM recommendations GROUP BY symbol) m "
        "ON r.id = m.id ORDER BY r.symbol").fetchall()
    return [dict(r) for r in rows]


def _invalidation(rec: dict) -> float | None:
    import json
    try:
        levels = json.loads(rec.get("detail_json") or "{}").get("levels") or {}
    except ValueError:
        return None
    v = levels.get("invalidation_price")
    return float(v) if v is not None else None


def check(conn: sqlite3.Connection, store: PriceStore, today: dt.date | None = None,
          portfolio: str = "main") -> list[dict]:
    today = today or dt.date.today()
    held = set(lg.replay(conn, lg.portfolio_id(conn, portfolio)).holdings)
    out = []
    for rec in latest_recommendations(conn):
        lt = store.latest(rec["symbol"])
        if not lt:
            continue
        day, px = lt
        base = {"symbol": rec["symbol"], "action": rec["action"], "price": px, "price_date": day.isoformat(),
                "recommended_on": rec["created_at"][:10], "held": rec["symbol"] in held}
        if rec["action"] in ("BUY", "ACCUMULATE", "WAIT") and rec["entry_low"] and rec["entry_high"]:
            if rec["entry_low"] <= px <= rec["entry_high"]:
                out.append({**base, "alert": "in_entry_zone",
                            "detail": f"close {px:.2f} is inside the entry zone {rec['entry_low']:.2f} to "
                                      f"{rec['entry_high']:.2f}; re-run research before acting"})
            elif rec["max_price"] and px > rec["max_price"]:
                out.append({**base, "alert": "above_max_price",
                            "detail": f"close {px:.2f} is above the maximum acceptable entry {rec['max_price']:.2f}"})
        inv = _invalidation(rec)
        if inv and px < inv and (rec["symbol"] in held or rec["action"] in ("BUY", "ACCUMULATE", "WAIT")):
            out.append({**base, "alert": "below_invalidation",
                        "detail": f"close {px:.2f} is below the invalidation level {inv:.2f}; the thesis needs review"})
        if rec["review_date"] and dt.date.fromisoformat(rec["review_date"]) <= today:
            out.append({**base, "alert": "review_due", "detail": f"review date {rec['review_date']} has arrived"})
    return out
