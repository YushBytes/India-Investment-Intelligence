"""Paths, storage, migrations, backup and the guarded fetcher."""

import sqlite3

import pytest

from indiacore.providers import transport as tr
from investintel import db, net, paths


def test_home_defaults_outside_the_repository(monkeypatch):
    monkeypatch.delenv("III_HOME", raising=False)
    home = paths.home(create=False)
    assert not paths.inside_repo(home)


def test_a_home_inside_the_repository_is_refused(monkeypatch):
    monkeypatch.setenv("III_HOME", str(paths.REPO_ROOT / "private"))
    with pytest.raises(paths.PathError):
        paths.home()


def test_the_database_refuses_a_repository_path():
    with pytest.raises(paths.PathError):
        db.connect(paths.REPO_ROOT / "iii.db")


def test_migrations_apply_once_and_are_recorded(tmp_path):
    c = db.connect(tmp_path / "a.db")
    assert db.current_version(c) == db.LATEST
    assert db.migrate(c) == []          # idempotent
    names = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for t in ("portfolios", "transactions", "cash_ledger", "prices", "fundamental_items",
              "news_items", "agent_runs", "recommendations", "models"):
        assert t in names


def test_backup_and_restore_round_trip(tmp_path):
    live = tmp_path / "live.db"
    c = db.connect(live)
    db.put_setting(c, "k", {"v": 1})
    copy = db.backup(c, tmp_path / "bk")
    db.put_setting(c, "k", {"v": 2})
    c.close()
    db.restore(copy, live)
    c2 = db.connect(live)
    assert db.get_setting(c2, "k") == {"v": 1}
    assert list(tmp_path.glob("live.replaced-*.db")), "the replaced file is kept aside"


def test_restore_refuses_a_file_that_is_not_a_backup(tmp_path):
    bad = tmp_path / "bad.db"
    sqlite3.connect(str(bad)).execute("CREATE TABLE x(a)").connection.commit()
    with pytest.raises(sqlite3.OperationalError):
        db.restore(bad, tmp_path / "t.db")


def test_transaction_rolls_back_on_error(conn):
    with pytest.raises(RuntimeError):
        with db.transaction(conn):
            conn.execute("INSERT INTO settings VALUES ('a','1','now')")
            raise RuntimeError("boom")
    assert conn.execute("SELECT COUNT(*) FROM settings").fetchone()[0] == 0


# ------------------------------------------------------------------ fetcher

def test_fetcher_serves_from_cache_inside_the_ttl(make_fetcher):
    t = [1000.0]
    f = make_fetcher({"ind_nifty50": b"a,b\n1,2\n"}, use_cache=True, clock=lambda: t[0])
    url = "https://nsearchives.nseindia.com/content/indices/ind_nifty50list.csv"
    first = f.get("nse_archives", url, ttl_seconds=60)
    assert not first.from_cache
    t[0] += 30
    assert f.get("nse_archives", url, ttl_seconds=60).from_cache
    t[0] += 100
    assert not f.get("nse_archives", url, ttl_seconds=60).from_cache
    assert len(f.transport.calls) == 2


def test_a_404_is_not_found_and_does_not_trip_the_breaker(make_fetcher):
    f = make_fetcher({"x": tr.HttpError(404, "Not Found", url="https://query1.finance.yahoo.com/x")})
    for _ in range(6):
        with pytest.raises(net.NotFound):
            f.get("yahoo_fundamentals", "https://query1.finance.yahoo.com/x")
    assert f.breakers["yahoo_fundamentals"].opened_at is None


def test_repeated_failures_open_the_circuit(make_fetcher):
    f = make_fetcher({"x": tr.HttpError(500, "Server Error", url="https://query1.finance.yahoo.com/x")})
    for _ in range(4):
        with pytest.raises(net.SourceUnavailable):
            f.get("yahoo_fundamentals", "https://query1.finance.yahoo.com/x")
    calls = len(f.transport.calls)
    with pytest.raises(net.SourceUnavailable, match="circuit open"):
        f.get("yahoo_fundamentals", "https://query1.finance.yahoo.com/x")
    assert len(f.transport.calls) == calls, "an open circuit makes no request"


def test_failure_is_an_exception_never_empty_bytes(make_fetcher):
    f = make_fetcher({})
    with pytest.raises(net.SourceUnavailable):
        f.get("nse_archives", "https://nsearchives.nseindia.com/nothing-routed.csv")


def test_every_declared_source_uses_https_hosts_only():
    for s in net.SOURCES.values():
        assert s.hosts and all("/" not in h and ":" not in h for h in s.hosts)
        assert s.terms_url.startswith("https://")
