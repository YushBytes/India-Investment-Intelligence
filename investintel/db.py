"""SQLite storage with numbered, recorded migrations (ADR-04).

One file, iii.db, under III_HOME. Money is integer paise. Every migration is
applied once, in order, inside a transaction, and recorded in
schema_migrations, so an interrupted upgrade leaves the database at the last
completed version rather than half-way.
"""

from __future__ import annotations

import datetime as dt
import shutil
import sqlite3
import itertools
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from . import paths

MIGRATIONS: list[tuple[int, str, str]] = [
    (1, "core schema", """
    CREATE TABLE portfolios (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL UNIQUE,
        created_at TEXT NOT NULL,
        benchmark TEXT NOT NULL DEFAULT 'NIFTYBEES.NS',
        notes TEXT NOT NULL DEFAULT ''
    );
    CREATE TABLE transactions (
        id INTEGER PRIMARY KEY,
        portfolio_id INTEGER NOT NULL REFERENCES portfolios(id),
        trade_date TEXT NOT NULL,
        symbol TEXT NOT NULL,
        kind TEXT NOT NULL CHECK (kind IN ('BUY','SELL','DIVIDEND','SPLIT','BONUS')),
        quantity REAL NOT NULL,
        price_paise INTEGER NOT NULL DEFAULT 0,
        charges_paise INTEGER NOT NULL DEFAULT 0,
        amount_paise INTEGER NOT NULL DEFAULT 0,
        ratio_num INTEGER,
        ratio_den INTEGER,
        source TEXT NOT NULL DEFAULT 'manual',
        note TEXT NOT NULL DEFAULT '',
        fingerprint TEXT NOT NULL,
        created_at TEXT NOT NULL,
        UNIQUE (portfolio_id, fingerprint)
    );
    CREATE INDEX ix_tx_portfolio_date ON transactions(portfolio_id, trade_date);
    CREATE TABLE cash_ledger (
        id INTEGER PRIMARY KEY,
        portfolio_id INTEGER NOT NULL REFERENCES portfolios(id),
        entry_date TEXT NOT NULL,
        kind TEXT NOT NULL CHECK (kind IN ('DEPOSIT','WITHDRAW','SET','TRADE','DIVIDEND','CHARGES')),
        amount_paise INTEGER NOT NULL,
        transaction_id INTEGER REFERENCES transactions(id),
        note TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL
    );
    CREATE INDEX ix_cash_portfolio ON cash_ledger(portfolio_id, entry_date);
    CREATE TABLE snapshots (
        id INTEGER PRIMARY KEY,
        portfolio_id INTEGER NOT NULL REFERENCES portfolios(id),
        snap_date TEXT NOT NULL,
        market_value_paise INTEGER NOT NULL,
        cash_paise INTEGER NOT NULL,
        invested_paise INTEGER NOT NULL,
        detail_json TEXT NOT NULL DEFAULT '{}',
        UNIQUE (portfolio_id, snap_date)
    );
    CREATE TABLE prices (
        symbol TEXT NOT NULL,
        day TEXT NOT NULL,
        open REAL, high REAL, low REAL, close REAL NOT NULL,
        adj_close REAL,
        volume INTEGER,
        source TEXT NOT NULL,
        retrieved_at TEXT NOT NULL,
        PRIMARY KEY (symbol, day)
    );
    CREATE TABLE price_meta (
        symbol TEXT PRIMARY KEY,
        first_day TEXT, last_day TEXT,
        last_full_refresh TEXT,
        status TEXT NOT NULL DEFAULT 'ok',
        detail TEXT NOT NULL DEFAULT ''
    );
    CREATE TABLE corporate_actions (
        symbol TEXT NOT NULL,
        day TEXT NOT NULL,
        kind TEXT NOT NULL CHECK (kind IN ('DIVIDEND','SPLIT')),
        value REAL NOT NULL,
        detail TEXT NOT NULL DEFAULT '',
        source TEXT NOT NULL,
        PRIMARY KEY (symbol, day, kind)
    );
    CREATE TABLE fundamental_items (
        symbol TEXT NOT NULL,
        period_end TEXT NOT NULL,
        period_type TEXT NOT NULL CHECK (period_type IN ('annual','quarterly','ttm')),
        basis TEXT NOT NULL DEFAULT 'unknown',
        field TEXT NOT NULL,
        value REAL NOT NULL,
        currency TEXT NOT NULL DEFAULT 'INR',
        source TEXT NOT NULL,
        kind TEXT NOT NULL DEFAULT 'reported',
        filed_at TEXT,
        retrieved_at TEXT NOT NULL,
        PRIMARY KEY (symbol, period_end, period_type, basis, field, source)
    );
    CREATE INDEX ix_fund_symbol ON fundamental_items(symbol);
    CREATE TABLE fetch_log (
        source TEXT NOT NULL,
        key TEXT NOT NULL,
        fetched_at TEXT NOT NULL,
        status TEXT NOT NULL,
        detail TEXT NOT NULL DEFAULT '',
        PRIMARY KEY (source, key)
    );
    CREATE TABLE news_items (
        id TEXT PRIMARY KEY,
        published_at TEXT,
        retrieved_at TEXT NOT NULL,
        source TEXT NOT NULL,
        title TEXT NOT NULL,
        link TEXT NOT NULL,
        summary TEXT NOT NULL DEFAULT '',
        symbols TEXT NOT NULL DEFAULT '',
        events TEXT NOT NULL DEFAULT '',
        sentiment REAL,
        relevance REAL,
        source_quality REAL
    );
    CREATE INDEX ix_news_published ON news_items(published_at);
    CREATE TABLE scan_runs (
        id INTEGER PRIMARY KEY,
        started_at TEXT NOT NULL,
        finished_at TEXT,
        universe TEXT NOT NULL,
        strategy TEXT NOT NULL,
        status TEXT NOT NULL,
        summary_json TEXT NOT NULL DEFAULT '{}'
    );
    CREATE TABLE scan_items (
        run_id INTEGER NOT NULL REFERENCES scan_runs(id),
        symbol TEXT NOT NULL,
        stage TEXT NOT NULL,
        status TEXT NOT NULL,
        score REAL,
        detail_json TEXT NOT NULL DEFAULT '{}',
        PRIMARY KEY (run_id, symbol)
    );
    CREATE TABLE research_runs (
        id INTEGER PRIMARY KEY,
        started_at TEXT NOT NULL,
        finished_at TEXT,
        kind TEXT NOT NULL,
        subject TEXT NOT NULL,
        status TEXT NOT NULL,
        result_json TEXT NOT NULL DEFAULT '{}'
    );
    CREATE TABLE agent_runs (
        id INTEGER PRIMARY KEY,
        research_run_id INTEGER NOT NULL REFERENCES research_runs(id),
        agent TEXT NOT NULL,
        subject TEXT NOT NULL,
        status TEXT NOT NULL,
        started_at TEXT NOT NULL,
        duration_ms INTEGER NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 1,
        output_json TEXT NOT NULL
    );
    CREATE INDEX ix_agent_runs_run ON agent_runs(research_run_id);
    CREATE TABLE recommendations (
        id INTEGER PRIMARY KEY,
        research_run_id INTEGER REFERENCES research_runs(id),
        created_at TEXT NOT NULL,
        portfolio_id INTEGER,
        symbol TEXT NOT NULL,
        action TEXT NOT NULL,
        price_at REAL,
        price_time TEXT,
        entry_low REAL, entry_high REAL, max_price REAL,
        quantity INTEGER,
        review_date TEXT,
        detail_json TEXT NOT NULL DEFAULT '{}'
    );
    CREATE INDEX ix_rec_symbol ON recommendations(symbol, created_at);
    CREATE TABLE models (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        created_at TEXT NOT NULL,
        horizon_days INTEGER NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('candidate','approved','rejected','experimental')),
        artefact TEXT,
        metrics_json TEXT NOT NULL,
        config_json TEXT NOT NULL,
        reasons TEXT NOT NULL DEFAULT ''
    );
    CREATE TABLE settings (
        key TEXT PRIMARY KEY,
        value_json TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    """),
    (2, "claude-native research memory", """
    CREATE TABLE ai_runs (
        id INTEGER PRIMARY KEY,
        started_at TEXT NOT NULL,
        finished_at TEXT,
        mode TEXT NOT NULL CHECK (mode IN ('quick','standard','comprehensive')),
        workflow TEXT NOT NULL,
        request TEXT NOT NULL DEFAULT '',
        universe TEXT,
        status TEXT NOT NULL CHECK (status IN ('running','completed','incomplete','abandoned')),
        session_json TEXT NOT NULL DEFAULT '{}',
        coverage_json TEXT NOT NULL DEFAULT '{}',
        limitations_json TEXT NOT NULL DEFAULT '[]',
        gates_json TEXT NOT NULL DEFAULT '{}',
        report_path TEXT,
        report_check_json TEXT NOT NULL DEFAULT '{}'
    );
    CREATE TABLE ai_agent_executions (
        id INTEGER PRIMARY KEY,
        run_id INTEGER NOT NULL REFERENCES ai_runs(id),
        agent TEXT NOT NULL,
        recorded_at TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('completed','failed','partial','skipped')),
        summary TEXT NOT NULL DEFAULT '',
        evidence_quality TEXT NOT NULL DEFAULT 'unknown',
        hook_confirmed INTEGER NOT NULL DEFAULT 0,
        output_json TEXT NOT NULL DEFAULT '{}'
    );
    CREATE INDEX ix_ai_exec_run ON ai_agent_executions(run_id);
    CREATE TABLE evidence (
        id TEXT PRIMARY KEY,
        run_id INTEGER REFERENCES ai_runs(id),
        agent TEXT NOT NULL DEFAULT '',
        entity TEXT NOT NULL,
        category TEXT NOT NULL,
        claim TEXT NOT NULL,
        source_url TEXT,
        source_name TEXT NOT NULL DEFAULT '',
        source_type TEXT NOT NULL,
        tier INTEGER NOT NULL,
        published_at TEXT,
        observed_at TEXT,
        retrieved_at TEXT NOT NULL,
        market_session TEXT,
        data_nature TEXT NOT NULL,
        values_json TEXT NOT NULL DEFAULT '{}',
        verification_status TEXT NOT NULL,
        freshness TEXT NOT NULL,
        conflicts_json TEXT NOT NULL DEFAULT '[]',
        limitations_json TEXT NOT NULL DEFAULT '[]',
        tool_command TEXT,
        issues_json TEXT NOT NULL DEFAULT '[]',
        created_at TEXT NOT NULL
    );
    CREATE INDEX ix_evidence_run ON evidence(run_id, entity);
    CREATE TABLE theses (
        id INTEGER PRIMARY KEY,
        run_id INTEGER NOT NULL REFERENCES ai_runs(id),
        created_at TEXT NOT NULL,
        portfolio TEXT NOT NULL DEFAULT 'main',
        symbol TEXT NOT NULL,
        proposed_action TEXT NOT NULL,
        action TEXT NOT NULL,
        thesis TEXT NOT NULL DEFAULT '',
        horizon TEXT NOT NULL DEFAULT '',
        entry_low REAL, entry_high REAL, max_price REAL,
        quantity INTEGER,
        invalidation_price REAL,
        invalidation_json TEXT NOT NULL DEFAULT '[]',
        review_date TEXT,
        ref_price REAL, ref_date TEXT,
        benchmark TEXT NOT NULL DEFAULT '^NSEI',
        benchmark_ref_price REAL,
        evidence_json TEXT NOT NULL DEFAULT '[]',
        gates_json TEXT NOT NULL DEFAULT '{}',
        scenarios_json TEXT NOT NULL DEFAULT '{}',
        status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','closed','superseded')),
        closed_at TEXT,
        outcome_note TEXT NOT NULL DEFAULT ''
    );
    CREATE INDEX ix_theses_symbol ON theses(symbol, created_at);
    """),
]

LATEST = MIGRATIONS[-1][0]
_SAVEPOINTS = itertools.count(1)


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).astimezone().isoformat(timespec="seconds")


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    """Open (creating if needed) and migrate the database."""
    target = Path(path) if path is not None else paths.db_path()
    if str(target) != ":memory:":
        target = Path(target)
        if paths.inside_repo(target):
            raise paths.PathError(f"refusing to place the database inside the repository: {target}")
        target.parent.mkdir(parents=True, exist_ok=True)
    # Autocommit mode: every multi-statement change goes through transaction(),
    # so there is never an implicit transaction left open by the driver.
    conn = sqlite3.connect(str(target), timeout=30, check_same_thread=False,
                           isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if str(target) != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
    migrate(conn)
    return conn


def current_version(conn: sqlite3.Connection) -> int:
    conn.execute("""CREATE TABLE IF NOT EXISTS schema_migrations (
        version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL)""")
    row = conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
    return int(row["v"] or 0)


def migrate(conn: sqlite3.Connection) -> list[int]:
    applied = []
    have = current_version(conn)
    for version, name, script in MIGRATIONS:
        if version <= have:
            continue
        try:
            conn.execute("BEGIN")
            for statement in [s.strip() for s in script.split(";") if s.strip()]:
                conn.execute(statement)
            conn.execute("INSERT INTO schema_migrations(version, name, applied_at) VALUES (?,?,?)",
                         (version, name, now_iso()))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        applied.append(version)
    return applied


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """A transaction, or a savepoint when one is already open (so it nests)."""
    if conn.in_transaction:
        name = f"sp{next(_SAVEPOINTS)}"
        conn.execute(f"SAVEPOINT {name}")
        try:
            yield conn
        except Exception:
            conn.execute(f"ROLLBACK TO {name}")
            conn.execute(f"RELEASE {name}")
            raise
        conn.execute(f"RELEASE {name}")
        return
    conn.execute("BEGIN")
    try:
        yield conn
    except Exception:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def backup(conn: sqlite3.Connection, dest_dir: Path | None = None) -> Path:
    """A consistent online copy using SQLite's backup API."""
    folder = dest_dir or paths.backups_dir()
    folder.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = folder / f"iii-{stamp}.db"
    n = 1
    while dest.exists():
        dest = folder / f"iii-{stamp}-{n}.db"
        n += 1
    out = sqlite3.connect(str(dest))
    with out:
        conn.backup(out)
    out.close()
    return dest


def restore(backup_file: Path, target: Path | None = None) -> Path:
    """Replace the live database with a backup, keeping the replaced file aside."""
    src = Path(backup_file)
    if not src.exists():
        raise FileNotFoundError(src)
    check = sqlite3.connect(str(src))
    try:
        ok = check.execute("PRAGMA integrity_check").fetchone()[0]
        if ok != "ok":
            raise RuntimeError(f"backup failed its integrity check: {ok}")
        check.execute("SELECT version FROM schema_migrations").fetchall()
    finally:
        check.close()
    dest = Path(target) if target else paths.db_path()
    if dest.exists():
        aside = dest.with_suffix(f".replaced-{dt.datetime.now().strftime('%Y%m%d-%H%M%S')}.db")
        shutil.move(str(dest), str(aside))
        for extra in ("-wal", "-shm"):
            side = Path(str(dest) + extra)
            if side.exists():
                side.unlink()
    shutil.copy2(str(src), str(dest))
    return dest


def get_setting(conn: sqlite3.Connection, key: str, default=None):
    import json
    row = conn.execute("SELECT value_json FROM settings WHERE key=?", (key,)).fetchone()
    return json.loads(row["value_json"]) if row else default


def put_setting(conn: sqlite3.Connection, key: str, value) -> None:
    import json
    conn.execute("INSERT INTO settings(key, value_json, updated_at) VALUES (?,?,?) "
                 "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, "
                 "updated_at=excluded.updated_at", (key, json.dumps(value), now_iso()))
