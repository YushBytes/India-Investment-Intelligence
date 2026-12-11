"""Stage 1 of every research run: what time is it in India, is the market
open, and how current is everything we hold?

The answer is computed, never assumed. It is the first thing a research
workflow prints, and every later stage reads it: a price observed before
today's close is a previous close, not a live price; a cash balance not
confirmed today is a balance to re-confirm, not a fact.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
from typing import Any

from indiacore import calendar_in as cal
from indiacore import market as mkt

# How old a confirmation may be before the workflow must ask again.
CASH_CONFIRMATION_MAX_AGE_DAYS = 1
HOLDINGS_CONFIRMATION_MAX_AGE_DAYS = 7


def market_session(now: dt.datetime | None = None) -> dict:
    """The NSE session at `now` (IST), with the dates an end-of-day figure belongs to."""
    now = cal.to_ist(now) if now is not None else cal.now_ist()
    m = mkt.nse_market()
    out: dict[str, Any] = {"now_ist": now.isoformat(timespec="seconds"), "date": now.date().isoformat(),
                           "weekday": now.strftime("%A"), "exchange": "NSE",
                           "regular_hours_ist": "09:15-15:30, pre-open 09:00-09:08"}
    try:
        st = m.state_at(now)
        out.update(state=st.state, reason=st.reason, is_open=st.is_open,
                   last_completed_session=m.last_completed_session(now).isoformat(),
                   next_open=m.next_open(now).isoformat(timespec="minutes"), calendar_verified=True)
    except cal.CalendarError as exc:
        # The holiday calendar for this year is not published or not shipped.
        # Weekends are still certain; exchange holidays are not.
        d = now.date()
        prev = d - dt.timedelta(days=1)
        while prev.weekday() >= 5:
            prev -= dt.timedelta(days=1)
        weekday = d.weekday() < 5
        t = now.time()
        after_close = weekday and t >= dt.time(15, 30)
        out.update(state="unknown_holiday_calendar" if weekday else "closed_weekend",
                   reason=f"holiday calendar unavailable: {exc}", is_open=None,
                   last_completed_session=(d if after_close else prev).isoformat(), next_open=None,
                   calendar_verified=False)
    if out.get("is_open"):
        out["price_language"] = ("the market is open: stored prices are previous closes or delayed quotes, "
                                 "never live prices")
    else:
        out["price_language"] = (f"the market is closed: the latest possible end-of-day price is for "
                                 f"{out['last_completed_session']}")
    return out


def _days_between(a: str | None, b: dt.date) -> int | None:
    if not a:
        return None
    try:
        return (b - dt.date.fromisoformat(a[:10])).days
    except ValueError:
        return None


def sessions_behind(day: str | None, last_session: str) -> int | None:
    """Trading sessions between a bar's date and the last completed session."""
    if not day:
        return None
    a, b = dt.date.fromisoformat(day[:10]), dt.date.fromisoformat(last_session[:10])
    if a >= b:
        return 0
    try:
        return len(cal.nse_calendar().trading_days_between(a, b)) - 1
    except cal.CalendarError:
        n, d = 0, a
        while d < b:
            d += dt.timedelta(days=1)
            n += d.weekday() < 5
        return n


def data_state(conn: sqlite3.Connection, last_session: str) -> dict:
    """How current the stored prices, statements, news and models are."""
    def one(sql: str, *a):
        row = conn.execute(sql, a).fetchone()
        return row[0] if row else None

    newest = one("SELECT MAX(last_day) FROM price_meta")
    nifty = one("SELECT MAX(day) FROM prices WHERE symbol='^NSEI'")
    bees = one("SELECT MAX(day) FROM prices WHERE symbol='NIFTYBEES.NS'")
    n_syms = one("SELECT COUNT(*) FROM price_meta") or 0
    current = one("SELECT COUNT(*) FROM price_meta WHERE last_day>=?", last_session) or 0
    fund_syms = one("SELECT COUNT(DISTINCT symbol) FROM fundamental_items") or 0
    fund_newest = one("SELECT MAX(retrieved_at) FROM fundamental_items")
    news_newest = one("SELECT MAX(published_at) FROM news_items")
    approved = one("SELECT COUNT(*) FROM models WHERE status='approved'") or 0
    experimental = one("SELECT COUNT(*) FROM models WHERE status='experimental'") or 0
    behind = sessions_behind(nifty, last_session)
    return {
        "price_store": {"symbols": n_syms, "symbols_current_to_last_session": current,
                        "newest_bar": newest, "nifty50_last_bar": nifty, "niftybees_last_bar": bees,
                        "nifty50_sessions_behind": behind,
                        "status": ("empty" if not n_syms else "current" if behind == 0
                                   else "one_session_behind" if behind == 1 else "stale"),
                        "nature": "end-of-day closes (NSE bhavcopy, Yahoo chart); never real-time"},
        "fundamentals": {"symbols_with_statements": fund_syms, "newest_fetch": fund_newest,
                         "nature": "Yahoo fundamentals timeseries (unofficial) plus manual imports"},
        "news": {"newest_item": news_newest},
        "models": {"approved": approved, "experimental": experimental,
                   "forecasting_permitted": bool(approved),
                   "statement": ("no forecasting model is approved; predictive modelling must not be used"
                                 if not approved else f"{approved} approved model(s)")},
    }


def portfolio_state(conn: sqlite3.Connection, portfolio: str = "main", today: dt.date | None = None) -> dict:
    """Holdings and cash as recorded, and whether they may be relied on today.

    Recorded holdings are never assumed current: the workflow must confirm
    them with the owner (or read a private file whose date it states).
    """
    from ..portfolio import ledger as lg
    today = today or cal.now_ist().date()
    pid = lg.portfolio_id(conn, portfolio)
    rep = lg.replay(conn, pid)
    c = lg.cash(conn, pid, today)
    last_cash = conn.execute("SELECT MAX(entry_date) FROM cash_ledger WHERE portfolio_id=? AND kind IN "
                             "('DEPOSIT','SET','WITHDRAW')", (pid,)).fetchone()[0]
    last_txn = conn.execute("SELECT MAX(trade_date) FROM transactions WHERE portfolio_id=?", (pid,)).fetchone()[0]
    cash_age = _days_between(last_cash, today)
    txn_age = _days_between(last_txn, today)
    cash_ok = c["confirmed"] and cash_age is not None and cash_age <= CASH_CONFIRMATION_MAX_AGE_DAYS
    issues = []
    if not c["confirmed"]:
        issues.append("no cash balance has ever been confirmed")
    elif not cash_ok:
        issues.append(f"cash was last confirmed {cash_age} days ago; confirm today's balance before allocating")
    if not rep.holdings:
        issues.append("no holdings are recorded; confirm whether the portfolio is really empty")
    elif txn_age is None or txn_age > HOLDINGS_CONFIRMATION_MAX_AGE_DAYS:
        issues.append(f"the last recorded transaction is {txn_age} days old; confirm no trades were made since")
    return {"portfolio": portfolio, "holdings_recorded": len(rep.holdings),
            "cash_available": c["available"], "cash_pending_settlement": c["pending_settlement"],
            "cash_confirmed": c["confirmed"], "cash_last_confirmed": last_cash, "cash_age_days": cash_age,
            "last_transaction": last_txn, "cash_usable_for_allocation": cash_ok,
            "requires_owner_confirmation": bool(issues), "issues": issues}


def prepare(conn: sqlite3.Connection, portfolio: str = "main", now: dt.datetime | None = None) -> dict:
    """Everything stage 1 needs, as one JSON-ready dict."""
    from .. import __version__
    from ..profile import load as load_profile
    from ..risk import costs as cs
    sess = market_session(now)
    pf = load_profile(conn)
    return {
        "system": f"India Investment Intelligence {__version__}",
        "session": sess,
        "data": data_state(conn, sess["last_completed_session"]),
        "portfolio": portfolio_state(conn, portfolio, dt.date.fromisoformat(sess["date"])),
        "profile": {k: getattr(pf, k) for k in ("risk_tolerance", "horizon_years", "universe", "strategies",
                                                "max_position_pct", "max_sector_pct", "cash_reserve_pct",
                                                "max_positions", "staged_tranches", "benchmark")},
        "cost_schedule_verified_on": cs.load(conn).verified_on,
        "prohibited": ["automatic order execution", "intraday trading", "futures and options", "margin", "MTF",
                       "leverage", "short selling", "guaranteed-return claims"],
    }
