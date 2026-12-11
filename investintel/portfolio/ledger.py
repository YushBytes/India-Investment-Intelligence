"""The portfolio ledger: transactions, cash, FIFO lots and holdings.

Private by construction: everything lives in the database under III_HOME
(ADR-03), nothing here logs holdings, and test fixtures are fictional.

Rules the ledger enforces rather than trusts:

* Delivery equity is whole shares. A fractional BUY or SELL is refused.
* A SELL larger than the position held on that date is refused, so the
  ledger cannot drift into an impossible short position.
* Every transaction has a fingerprint (date, symbol, kind, quantity, price,
  charges, and the broker's own id when supplied). Recording the same one
  twice is refused as a duplicate rather than doubling a position.
* Cash from a sale settles T+1 (NSE rolling settlement). Until the
  settlement date it is pending and is not counted as available cash, so a
  plan can never spend sale proceeds that have not arrived.
* Splits and bonuses change quantity, not cost: a 1:1 bonus doubles shares
  and halves per-share cost. Ratio is stored as new shares per old share.

Money is integer paise throughout, as in indiacore.money.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import sqlite3
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP

from .. import db
from ..prices import key as symbol_key

KINDS = ("BUY", "SELL", "DIVIDEND", "SPLIT", "BONUS")


class LedgerError(ValueError):
    pass


class DuplicateTransaction(LedgerError):
    pass


def paise(rupees: float | str | Decimal) -> int:
    return int((Decimal(str(rupees)) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def rupees(p: int) -> float:
    return p / 100.0


def next_business_day(d: dt.date) -> dt.date:
    """T+1 by weekday. Exchange holidays can push settlement later; using the
    weekday rule can only make pending cash appear available a day early on a
    holiday, so available cash also requires the date to have passed."""
    nxt = d + dt.timedelta(days=1)
    while nxt.weekday() >= 5:
        nxt += dt.timedelta(days=1)
    try:
        from indiacore import calendar_in as cal
        c = cal.nse_calendar()
        while not c.is_trading_day(nxt):
            nxt += dt.timedelta(days=1)
    except Exception:  # noqa: BLE001  an unverified calendar year falls back to weekdays
        pass
    return nxt


# --------------------------------------------------------------- portfolios

def portfolio_id(conn: sqlite3.Connection, name: str = "main", create: bool = True) -> int:
    row = conn.execute("SELECT id FROM portfolios WHERE name=?", (name,)).fetchone()
    if row:
        return int(row["id"])
    if not create:
        raise LedgerError(f"no portfolio named {name!r}")
    return int(conn.execute("INSERT INTO portfolios(name, created_at) VALUES (?,?)",
                            (name, db.now_iso())).lastrowid)


def list_portfolios(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT id, name, created_at, benchmark FROM portfolios ORDER BY id")]


# ------------------------------------------------------------- transactions

@dataclass
class Txn:
    trade_date: dt.date
    symbol: str
    kind: str
    quantity: float
    price: float = 0.0
    charges: float = 0.0
    amount: float = 0.0          # DIVIDEND cash received
    ratio: tuple[int, int] | None = None   # SPLIT/BONUS: (new shares, per old shares)
    note: str = ""
    source: str = "manual"
    external_id: str = ""

    def validate(self) -> None:
        if self.kind not in KINDS:
            raise LedgerError(f"kind must be one of {KINDS}")
        if self.trade_date > dt.date.today() + dt.timedelta(days=1):
            raise LedgerError(f"trade date {self.trade_date} is in the future")
        if self.kind in ("BUY", "SELL"):
            if self.quantity <= 0 or float(self.quantity) != int(self.quantity):
                raise LedgerError("delivery quantity must be a positive whole number of shares")
            if self.price <= 0:
                raise LedgerError("price must be positive")
            if self.charges < 0:
                raise LedgerError("charges cannot be negative")
        elif self.kind == "DIVIDEND":
            if self.amount <= 0:
                raise LedgerError("a dividend needs a positive amount received")
        else:
            if not self.ratio or self.ratio[0] <= 0 or self.ratio[1] <= 0:
                raise LedgerError("a split or bonus needs a positive ratio (new, old)")

    def fingerprint(self) -> str:
        parts = [self.trade_date.isoformat(), self.symbol, self.kind, str(int(self.quantity or 0)),
                 str(paise(self.price)), str(paise(self.charges)), str(paise(self.amount)),
                 f"{self.ratio}" if self.ratio else "", self.external_id]
        return hashlib.sha256("|".join(parts).encode()).hexdigest()[:24]


def _position_on(conn: sqlite3.Connection, pid: int, symbol: str, day: dt.date) -> float:
    lots = replay(conn, pid, until=day)
    h = lots.holdings.get(symbol)
    return h.quantity if h else 0.0


def add(conn: sqlite3.Connection, pid: int, t: Txn) -> int:
    t.symbol = symbol_key(t.symbol)
    t.validate()
    if t.kind == "SELL":
        held = _position_on(conn, pid, t.symbol, t.trade_date)
        if t.quantity > held + 1e-9:
            raise LedgerError(f"cannot sell {int(t.quantity)} {t.symbol} on {t.trade_date}: only {held:g} held "
                              "on that date. Record the earlier buy first, or check the date")
    if t.kind in ("DIVIDEND", "SPLIT", "BONUS") and _position_on(conn, pid, t.symbol, t.trade_date) <= 0:
        raise LedgerError(f"no {t.symbol} held on {t.trade_date} for a {t.kind.lower()}")
    fp = t.fingerprint()
    if conn.execute("SELECT 1 FROM transactions WHERE portfolio_id=? AND fingerprint=?", (pid, fp)).fetchone():
        raise DuplicateTransaction(f"this {t.kind} of {t.symbol} on {t.trade_date} is already recorded")
    gross = paise(t.price) * int(t.quantity or 0)
    with db.transaction(conn):
        tid = conn.execute(
            "INSERT INTO transactions(portfolio_id, trade_date, symbol, kind, quantity, price_paise, charges_paise, "
            "amount_paise, ratio_num, ratio_den, source, note, fingerprint, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (pid, t.trade_date.isoformat(), t.symbol, t.kind, float(t.quantity or 0), paise(t.price),
             paise(t.charges), paise(t.amount), t.ratio[0] if t.ratio else None, t.ratio[1] if t.ratio else None,
             t.source, t.note, fp, db.now_iso())).lastrowid
        if t.kind == "BUY":
            _cash(conn, pid, t.trade_date, "TRADE", -(gross + paise(t.charges)), tid, f"buy {t.symbol}")
        elif t.kind == "SELL":
            _cash(conn, pid, next_business_day(t.trade_date), "TRADE", gross - paise(t.charges), tid,
                  f"sell {t.symbol}, settles T+1")
        elif t.kind == "DIVIDEND":
            _cash(conn, pid, t.trade_date, "DIVIDEND", paise(t.amount), tid, f"dividend {t.symbol}")
    return int(tid)


def delete(conn: sqlite3.Connection, pid: int, tid: int) -> None:
    with db.transaction(conn):
        conn.execute("DELETE FROM cash_ledger WHERE portfolio_id=? AND transaction_id=?", (pid, tid))
        n = conn.execute("DELETE FROM transactions WHERE portfolio_id=? AND id=?", (pid, tid)).rowcount
    if not n:
        raise LedgerError(f"no transaction {tid}")
    problems = consistency(conn, pid)
    if problems:
        raise LedgerError("deleted, but the ledger is now inconsistent: " + "; ".join(problems))


def transactions(conn: sqlite3.Connection, pid: int, symbol: str | None = None) -> list[dict]:
    q = "SELECT * FROM transactions WHERE portfolio_id=?"
    args: list = [pid]
    if symbol:
        q += " AND symbol=?"
        args.append(symbol_key(symbol))
    out = []
    for r in conn.execute(q + " ORDER BY trade_date, id", args):
        d = dict(r)
        d["price"] = rupees(d.pop("price_paise"))
        d["charges"] = rupees(d.pop("charges_paise"))
        d["amount"] = rupees(d.pop("amount_paise"))
        out.append(d)
    return out


# --------------------------------------------------------------------- cash

def _cash(conn, pid, day: dt.date, kind: str, amount_paise: int, tid: int | None = None, note: str = "") -> None:
    conn.execute("INSERT INTO cash_ledger(portfolio_id, entry_date, kind, amount_paise, transaction_id, note, "
                 "created_at) VALUES (?,?,?,?,?,?,?)",
                 (pid, day.isoformat(), kind, int(amount_paise), tid, note, db.now_iso()))


def deposit(conn: sqlite3.Connection, pid: int, amount: float, day: dt.date | None = None, note: str = "") -> None:
    if amount <= 0:
        raise LedgerError("a deposit must be positive")
    _cash(conn, pid, day or dt.date.today(), "DEPOSIT", paise(amount), note=note)


def withdraw(conn: sqlite3.Connection, pid: int, amount: float, day: dt.date | None = None, note: str = "") -> None:
    if amount <= 0:
        raise LedgerError("a withdrawal must be positive")
    if paise(amount) > cash(conn, pid)["available_paise"]:
        raise LedgerError("withdrawal exceeds available settled cash")
    _cash(conn, pid, day or dt.date.today(), "WITHDRAW", -paise(amount), note=note)


def set_cash(conn: sqlite3.Connection, pid: int, amount: float, day: dt.date | None = None) -> dict:
    """Reconcile to the balance the broker shows. Records the difference."""
    if amount < 0:
        raise LedgerError("cash cannot be negative")
    day = day or dt.date.today()
    cur = cash(conn, pid, day)["available_paise"]
    delta = paise(amount) - cur
    if delta:
        _cash(conn, pid, day, "SET", delta, note="reconciled to the broker's balance")
    return cash(conn, pid, day)


def cash(conn: sqlite3.Connection, pid: int, as_of: dt.date | None = None) -> dict:
    as_of = as_of or dt.date.today()
    settled = conn.execute("SELECT COALESCE(SUM(amount_paise),0) FROM cash_ledger WHERE portfolio_id=? "
                           "AND entry_date<=?", (pid, as_of.isoformat())).fetchone()[0]
    pending = conn.execute("SELECT COALESCE(SUM(amount_paise),0) FROM cash_ledger WHERE portfolio_id=? "
                           "AND entry_date>?", (pid, as_of.isoformat())).fetchone()[0]
    recorded = conn.execute("SELECT COUNT(*) FROM cash_ledger WHERE portfolio_id=? AND kind IN "
                            "('DEPOSIT','SET','WITHDRAW')", (pid,)).fetchone()[0]
    return {"available_paise": int(settled), "available": rupees(int(settled)),
            "pending_settlement": rupees(int(pending)),
            "confirmed": bool(recorded),
            "note": "" if recorded else "no cash balance has been confirmed; set it with 'iii cash set'"}


# ------------------------------------------------------------------- replay

@dataclass
class Lot:
    quantity: float
    unit_cost: float   # rupees per share including buy charges
    bought: dt.date


@dataclass
class Holding:
    symbol: str
    quantity: float = 0.0
    lots: list[Lot] = field(default_factory=list)
    invested: float = 0.0        # cost basis of open lots
    realised: float = 0.0
    dividends: float = 0.0
    first_buy: dt.date | None = None

    @property
    def avg_cost(self) -> float | None:
        return self.invested / self.quantity if self.quantity else None


@dataclass
class Replay:
    holdings: dict[str, Holding] = field(default_factory=dict)
    closed: dict[str, Holding] = field(default_factory=dict)
    realised_lots: list[dict] = field(default_factory=list)


def replay(conn: sqlite3.Connection, pid: int, until: dt.date | None = None) -> Replay:
    """FIFO replay of every transaction, in date order."""
    q = "SELECT * FROM transactions WHERE portfolio_id=?"
    args: list = [pid]
    if until:
        q += " AND trade_date<=?"
        args.append(until.isoformat())
    out = Replay()
    for r in conn.execute(q + " ORDER BY trade_date, CASE kind WHEN 'SELL' THEN 1 ELSE 0 END, id", args):
        sym, kind, day = r["symbol"], r["kind"], dt.date.fromisoformat(r["trade_date"])
        h = out.holdings.setdefault(sym, Holding(sym))
        if kind == "BUY":
            q_ = r["quantity"]
            unit = (r["price_paise"] * q_ + r["charges_paise"]) / q_ / 100.0
            h.lots.append(Lot(q_, unit, day))
            h.quantity += q_
            h.invested += unit * q_
            h.first_buy = h.first_buy or day
        elif kind == "SELL":
            remaining = r["quantity"]
            net_unit = (r["price_paise"] * r["quantity"] - r["charges_paise"]) / r["quantity"] / 100.0
            while remaining > 1e-9 and h.lots:
                lot = h.lots[0]
                take = min(lot.quantity, remaining)
                gain = (net_unit - lot.unit_cost) * take
                out.realised_lots.append({"symbol": sym, "quantity": take, "bought": lot.bought.isoformat(),
                                          "sold": day.isoformat(), "cost": lot.unit_cost * take,
                                          "proceeds": net_unit * take, "gain": gain,
                                          "holding_days": (day - lot.bought).days})
                h.realised += gain
                h.invested -= lot.unit_cost * take
                h.quantity -= take
                lot.quantity -= take
                remaining -= take
                if lot.quantity <= 1e-9:
                    h.lots.pop(0)
        elif kind == "DIVIDEND":
            h.dividends += r["amount_paise"] / 100.0
        elif kind in ("SPLIT", "BONUS"):
            m = r["ratio_num"] / r["ratio_den"] if kind == "SPLIT" else (r["ratio_num"] + r["ratio_den"]) / r["ratio_den"]
            for lot in h.lots:
                lot.quantity *= m
                lot.unit_cost /= m
            h.quantity *= m
        if h.quantity <= 1e-9 and not h.lots:
            h.quantity = 0.0
            h.invested = 0.0
    for sym in [s for s, h in out.holdings.items() if h.quantity <= 1e-9]:
        out.closed[sym] = out.holdings.pop(sym)
    return out


def consistency(conn: sqlite3.Connection, pid: int) -> list[str]:
    """Problems a replay finds: sells beyond holdings, fractional positions."""
    problems = []
    held: dict[str, float] = {}
    for r in conn.execute("SELECT * FROM transactions WHERE portfolio_id=? ORDER BY trade_date, "
                          "CASE kind WHEN 'SELL' THEN 1 ELSE 0 END, id", (pid,)):
        s = r["symbol"]
        if r["kind"] == "BUY":
            held[s] = held.get(s, 0) + r["quantity"]
        elif r["kind"] == "SELL":
            if r["quantity"] > held.get(s, 0) + 1e-9:
                problems.append(f"{r['trade_date']}: sells {r['quantity']:g} {s} with {held.get(s, 0):g} held")
            held[s] = held.get(s, 0) - r["quantity"]
        elif r["kind"] == "SPLIT":
            held[s] = held.get(s, 0) * r["ratio_num"] / r["ratio_den"]
        elif r["kind"] == "BONUS":
            held[s] = held.get(s, 0) * (r["ratio_num"] + r["ratio_den"]) / r["ratio_den"]
    for s, q in held.items():
        if abs(q - round(q)) > 1e-6:
            problems.append(f"{s}: position of {q:g} shares is fractional; check a split or bonus ratio")
    return problems
