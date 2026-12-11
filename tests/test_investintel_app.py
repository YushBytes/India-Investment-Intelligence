"""Phase 12: the dashboard API, reports and the iii command line.

FICTIONAL portfolio data; recorded market data.
"""

import time

import pytest
from fastapi.testclient import TestClient

from investintel import cli, db
from investintel.api import app as app_mod
from investintel.reports import render

import test_investintel_agents as seed


@pytest.fixture
def client(tmp_path, make_fetcher):
    path = str(tmp_path / "app.db")
    conn = db.connect(path)
    ctx = seed.seeded(conn, make_fetcher)
    app = app_mod.create_app(db_path=path, fetcher=ctx.fetcher,
                             store_factory=lambda c: seed.prices.PriceStore(c, service=ctx.store.service,
                                                                            today=seed.LAST))
    return TestClient(app), conn


def wait(c, jid, timeout=120):
    t = time.time()
    while time.time() - t < timeout:
        j = c.get(f"/api/jobs/{jid}").json()
        if j["status"] != "running":
            return j
        time.sleep(0.2)
    raise AssertionError("job did not finish")


# ---------------------------------------------------------------------- api

def test_index_and_security_headers(client):
    c, _ = client
    r = c.get("/")
    assert r.status_code == 200 and "India Investment Intelligence" in r.text
    h = c.get("/api/health")
    assert "script-src 'self'" in h.headers["content-security-policy"]
    assert h.json()["execution"].startswith("none")


def test_profile_refuses_execution_over_the_api(client):
    c, _ = client
    r = c.put("/api/profile", json={"auto_execute": True})
    assert r.status_code == 400 and "prohibited" in r.json()["detail"]
    assert c.put("/api/profile", json={"max_position_pct": 12}).json()["max_position_pct"] == 12


def test_transactions_cash_and_portfolio(client):
    c, _ = client
    r = c.post("/api/portfolio/transactions", json={"portfolio": "fictional", "date": "2025-10-01", "symbol": "HDFCBANK",
                                                     "type": "BUY", "quantity": 5, "price": 950})
    assert r.status_code == 200
    bad = c.post("/api/portfolio/transactions", json={"portfolio": "fictional", "date": "2025-10-02",
                                                       "symbol": "HDFCBANK", "type": "SELL", "quantity": 50, "price": 950})
    assert bad.status_code == 400 and "only 5 held" in bad.json()["detail"]
    assert c.post("/api/cash", json={"portfolio": "fictional", "action": "set", "amount": 12345}).json()["available"] == 12345
    p = c.get("/api/portfolio?name=fictional").json()
    assert {h["symbol"] for h in p["valuation"]["holdings"]} == {"TCS.NS", "HDFCBANK.NS"}
    assert p["performance"]["status"] == "ok"


def test_import_dry_run_over_the_api(client):
    c, _ = client
    r = c.post("/api/portfolio/import", json={"portfolio": "x", "dry_run": True,
                                              "csv": "date,symbol,type,quantity,price\n2025-01-02,TCS,BUY,1,4000\n"}).json()
    assert r["accepted"] == 1 and r["dry_run"] is True
    assert c.get("/api/portfolio?name=x&perf=false").json()["transactions"] == []


def test_stock_detail_has_series_fundamentals_and_technicals(client):
    c, _ = client
    s = c.get("/api/stock/TCS").json()
    assert s["symbol"] == "TCS.NS" and len(s["series"]) > 300
    assert s["series"][-1]["s200"] is not None
    assert s["fundamentals"]["status"] == "ok" and s["technicals"]["status"] == "ok"


def test_research_job_runs_and_the_plan_is_served(client):
    c, _ = client
    jid = c.post("/api/research", json={"portfolio": "fictional", "refresh": False, "shortlist": 2}).json()["job"]
    j = wait(c, jid)
    assert j["status"] == "done", j.get("error")
    rep = c.get("/api/research/latest").json()
    assert rep["run_id"] == j["result"]["run_id"]
    agents = c.get(f"/api/research/{rep['run_id']}/agents").json()
    assert {a["agent"] for a in agents} >= {"critical_reviewer", "market_intelligence"}
    md = c.get("/api/report/latest").text
    assert md.startswith("# Investment research") and "## What to do" in md
    assert "<table>" in c.get("/api/report/latest?fmt=html").text
    assert c.get("/api/recommendations").json()["rows"]


def test_a_token_is_required_when_set(tmp_path, monkeypatch):
    monkeypatch.setenv("III_TOKEN", "s3cret-value")
    c = TestClient(app_mod.create_app(db_path=str(tmp_path / "t.db")))
    assert c.get("/api/health").status_code == 401
    assert c.get("/api/health", headers={"X-III-Token": "s3cret-value"}).status_code == 200
    assert c.get("/").status_code == 200     # the page itself carries no data


def test_a_non_local_bind_needs_a_token(monkeypatch):
    monkeypatch.delenv("III_TOKEN", raising=False)
    with pytest.raises(SystemExit):
        app_mod.check_bind("0.0.0.0")
    app_mod.check_bind("127.0.0.1")
    monkeypatch.setenv("III_TOKEN", "x" * 32)
    app_mod.check_bind("0.0.0.0")


# ------------------------------------------------------------------ reports

REP = {"data_as_of": "2026-12-10", "generated_at": "now", "run_id": 1,
       "market_verdict": {"regime": "bullish trend", "market_risk": "normal"},
       "existing_portfolio": {"rows": [], "cash": {"available": 1234567.5, "confirmed": False}, "concerns": []},
       "best_new_opportunities": [{"rank": 1, "symbol": "X.NS", "name": "<script>alert(1)</script>",
                                   "industry": "IT | <b>", "price": 10, "pe": 12, "quality": 80, "stance": "uptrend",
                                   "recommendation": "WAIT"}],
       "proposed_purchases": [], "proposed_sales": [], "capital_allocation": {}, "what_to_do": ["Confirm cash."],
       "decisions": [], "agent_consensus": {}, "limitations": {"disclaimer": "Not advice."}}


def test_markdown_report_has_every_section_and_indian_grouping():
    md = render.markdown(REP)
    for s in ("Market verdict", "Existing portfolio", "Best new opportunities", "Proposed purchases",
              "Proposed sales", "Capital allocation", "What to do", "Why", "Agent consensus",
              "Model and data limitations"):
        assert f"## {s}" in md, s
    assert "Rs 12,34,567.50" in md and "**not confirmed**" in md


def test_html_report_escapes_third_party_text():
    html = render.html_doc(render.markdown(REP), "t")
    assert "<script>" not in html and "&lt;b&gt;" in html
    assert "src=" not in html, "no external resources"


def test_csv_export_flattens_nested_values():
    text = render.to_csv([{"a": 1, "b": {"x": 2}}, {"a": 3, "c": [1]}])
    assert text.splitlines()[0] == "a,b,c" and '"{""x"": 2}"' in text


# ---------------------------------------------------------------------- cli

def test_cli_cash_portfolio_export_backup_and_profile(capsys, tmp_path):
    assert cli.main(["cash", "set", "50000"]) == 0
    assert cli.main(["portfolio", "add", "TCS", "BUY", "--quantity", "2", "--price", "3000", "--date",
                     "2025-01-06"]) == 0
    assert cli.main(["portfolio", "txns"]) == 0
    assert "BUY" in capsys.readouterr().out
    out = tmp_path / "tx.csv"
    assert cli.main(["export", "transactions", "--out", str(out)]) == 0
    assert "TCS.NS" in out.read_text()
    assert cli.main(["profile", "set", "max_position_pct=15"]) == 0
    assert cli.main(["profile", "set", "auto_execute=true"]) == 1
    assert "prohibited" in capsys.readouterr().out
    assert cli.main(["backup"]) == 0
    assert cli.main(["portfolio", "add", "TCS", "SELL", "--quantity", "9", "--price", "3000",
                     "--date", "2025-02-03"]) == 1
    assert "only 2 held" in capsys.readouterr().out


def test_cli_doctor_offline(capsys):
    assert cli.main(["doctor", "--integrity"]) == 0
    out = capsys.readouterr().out
    assert "database integrity ok" in out and "outside the repository: True" in out
