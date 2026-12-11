"""Import transactions from CSV, validated, with a dry run.

The template (investintel/data/transactions_template.csv) has the columns

    date, symbol, type, quantity, price, charges, amount, ratio, note, external_id

Groww. There is no documented Groww API, and this project has not seen a
real Groww export file, so no Groww column layout is assumed here. A broker
export can still be imported by naming its columns:

    iii portfolio import export.csv --map "Trade Date=date,Symbol=symbol,Type=type,Quantity=quantity,Price=price"

Values for `type` are matched case-insensitively against BUY/SELL and the
common long forms (Buy, Sell, B, S). Dates are accepted as YYYY-MM-DD,
DD-MM-YYYY, DD/MM/YYYY or DD-Mon-YYYY. Anything else is rejected with its row
number, never guessed.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import sqlite3
from pathlib import Path

from . import ledger as lg

MAX_BYTES = 5 * 1024 * 1024
COLUMNS = ("date", "symbol", "type", "quantity", "price", "charges", "amount", "ratio", "note", "external_id")
TYPE_ALIASES = {"buy": "BUY", "b": "BUY", "purchase": "BUY", "sell": "SELL", "s": "SELL", "sale": "SELL",
                "dividend": "DIVIDEND", "div": "DIVIDEND", "split": "SPLIT", "bonus": "BONUS"}
DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d-%b-%Y", "%d %b %Y")


def parse_date(text: str) -> dt.date:
    t = text.strip()
    for f in DATE_FORMATS:
        try:
            return dt.datetime.strptime(t, f).date()
        except ValueError:
            continue
    raise ValueError(f"unrecognised date {text!r}; use YYYY-MM-DD")


def parse_mapping(spec: str | None) -> dict[str, str]:
    if not spec:
        return {}
    out = {}
    for part in spec.split(","):
        if "=" not in part:
            raise ValueError(f"mapping entry {part!r} must be 'Source Column=field'")
        src, dst = (x.strip() for x in part.split("=", 1))
        if dst not in COLUMNS:
            raise ValueError(f"{dst!r} is not a field; fields are {COLUMNS}")
        out[src] = dst
    return out


def _num(v: str, field: str, default: float | None = None) -> float:
    v = (v or "").replace(",", "").replace("Rs", "").replace("₹", "").strip()
    if not v:
        if default is None:
            raise ValueError(f"{field} is required")
        return default
    return float(v)


def read_rows(path_or_text: str | Path, mapping: dict[str, str] | None = None) -> list[dict]:
    p = Path(str(path_or_text))
    if "\n" not in str(path_or_text) and p.exists():
        if p.stat().st_size > MAX_BYTES:
            raise ValueError("import file larger than 5 MB refused")
        text = p.read_text(encoding="utf-8-sig")
    else:
        text = str(path_or_text)
    rows = list(csv.DictReader(io.StringIO(text)))
    mapping = mapping or {}
    out = []
    for r in rows:
        clean = {}
        for k, v in r.items():
            if k is None:
                continue
            k2 = mapping.get(k.strip(), k.strip().lower())
            clean[k2] = (v or "").strip()
        out.append(clean)
    return out


def to_txn(row: dict) -> lg.Txn:
    kind = TYPE_ALIASES.get(row.get("type", "").strip().lower(), row.get("type", "").strip().upper())
    if kind not in lg.KINDS:
        raise ValueError(f"type {row.get('type')!r} is not one of BUY, SELL, DIVIDEND, SPLIT, BONUS")
    sym = row.get("symbol", "").strip()
    if not sym:
        raise ValueError("symbol is required")
    t = lg.Txn(trade_date=parse_date(row.get("date", "")), symbol=sym, kind=kind, quantity=0,
               note=row.get("note", "")[:200], source="import", external_id=row.get("external_id", "")[:64])
    if kind in ("BUY", "SELL"):
        t.quantity = _num(row.get("quantity", ""), "quantity")
        t.price = _num(row.get("price", ""), "price")
        t.charges = _num(row.get("charges", ""), "charges", 0.0)
    elif kind == "DIVIDEND":
        t.amount = _num(row.get("amount", ""), "amount")
    else:
        ratio = row.get("ratio", "")
        if ":" not in ratio:
            raise ValueError("ratio must look like 2:1 (new:old)")
        a, b = ratio.split(":", 1)
        t.ratio = (int(a), int(b))
    return t


def import_csv(conn: sqlite3.Connection, pid: int, path_or_text: str | Path, mapping: str | None = None,
               dry_run: bool = False) -> dict:
    rows = read_rows(path_or_text, parse_mapping(mapping))
    report = {"rows": len(rows), "accepted": 0, "duplicates": 0, "rejected": [], "dry_run": dry_run}
    parsed = []
    for i, row in enumerate(rows, start=2):
        try:
            parsed.append((i, to_txn(row)))
        except (ValueError, lg.LedgerError) as exc:
            report["rejected"].append({"row": i, "error": str(exc)})
    parsed.sort(key=lambda x: (x[1].trade_date, 0 if x[1].kind == "BUY" else 1))
    if dry_run:
        conn.execute("SAVEPOINT dry")
    try:
        for i, t in parsed:
            try:
                lg.add(conn, pid, t)
                report["accepted"] += 1
            except lg.DuplicateTransaction:
                report["duplicates"] += 1
            except lg.LedgerError as exc:
                report["rejected"].append({"row": i, "error": str(exc)})
    finally:
        if dry_run:
            conn.execute("ROLLBACK TO dry")
            conn.execute("RELEASE dry")
    report["rejected"].sort(key=lambda x: x["row"])
    return report
