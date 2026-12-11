"""Phase 10: the agent framework, the eleven agents and the orchestrated run.

Runs on recorded responses with a FICTIONAL portfolio.
"""

import datetime as dt
import json
import threading

import pytest

import _india
from conftest import FIX
from indiacore.providers import transport as tr
from investintel import prices
from investintel.agents import base, context, orchestrator, review as rv
from investintel.agents.base import Finding
from investintel.portfolio import ledger as lg
from investintel.profile import InvestmentProfile
from investintel.screener import pipeline
from investintel.sources import fundamentals as fs, universe as un

LAST = dt.date(2026, 12, 10)
MOMENT = dt.datetime(2026, 12, 11, 8, 0, tzinfo=_india.IST)
SYMS = ["TCS", "HDFCBANK", "BAJFINANCE"]


def chart(sym):
    return str(FIX / f"yahoo-chart-{sym}-1d-2024-06-03-to-2026-12-10.json")


def seeded(conn, make_fetcher):
    routes = {f"chart/{s}.NS": chart(s + ".NS") for s in SYMS}
    routes["chart/%5ENSEI"] = chart("NSEI")
    store = prices.PriceStore(conn, service=_india.service(moment=MOMENT, **routes), today=LAST)
    for s in SYMS + ["^NSEI"]:
        store.refresh(s if s.startswith("^") else s + ".NS")
    import json as _j
    for s in SYMS:
        fs.save(conn, fs.parse_yahoo(_j.loads((FIX / f"yahoo-fundamentals-{s}.NS.json").read_text()), s + ".NS",
                                     dt.datetime(2026, 12, 11, tzinfo=dt.timezone.utc)))
    f = make_fetcher({
        "ind_niftytotalmarket_list": FIX / "nse-ind_nifty50list.csv",
        "ind_nifty50list": FIX / "nse-ind_nifty50list.csv",
        "eq_etfseclist": FIX / "nse-eq_etfseclist-excerpt.csv",
        "chart/%5ENSEI?range": FIX / "yahoo-chart3y-NSEI.json",
        "chart/%5EINDIAVIX": FIX / "yahoo-chart3y-INDIAVIX.json",
        "chart/INR=X": FIX / "yahoo-chart3y-INR_X.json",
        "chart/BZ=F": FIX / "yahoo-chart3y-BZ_F.json",
        "chart/%5EGSPC": FIX / "yahoo-chart3y-GSPC.json",
        "chart/%5ECNXIT": FIX / "yahoo-chart3y-CNXIT.json",
        "chart/": tr.HttpError(503, "Unavailable"),
    })
    insts = [i for i in un.load_index("nifty50", f).instruments if i.symbol in SYMS]
    uni = un.Universe("NIFTY 50", insts, ["test"], dt.datetime(2026, 12, 11, tzinfo=dt.timezone.utc))
    pipeline.Screener(conn, store, f, InvestmentProfile(), last_session=LAST).run(uni, "qarp", refresh=False)
    pid = lg.portfolio_id(conn, "fictional")
    lg.deposit(conn, pid, 60000, dt.date(2025, 1, 1), "FICTIONAL")
    lg.add(conn, pid, lg.Txn(dt.date(2025, 9, 1), "TCS", "BUY", 3, 3100, 15))
    ctx = context.ResearchContext(conn, store=store, fetcher=f, portfolio="fictional", refresh=False,
                                  last_session=LAST, universe="nifty50")
    return ctx


# --------------------------------------------------------------- full run

def test_full_run_executes_every_agent_and_records_the_audit_trail(conn, make_fetcher):
    ctx = seeded(conn, make_fetcher)
    rep = orchestrator.run(ctx, shortlist=3)
    agents = {r["agent"] for r in conn.execute("SELECT DISTINCT agent FROM agent_runs")}
    assert agents == {"market_intelligence", "portfolio_management", "risk_management", "market_scanner",
                      "fundamental_research", "technical_analysis", "valuation", "news_sentiment",
                      "quantitative_ml", "critical_reviewer", "investment_strategy"}
    for key in ("market_verdict", "existing_portfolio", "best_new_opportunities", "proposed_purchases",
                "proposed_sales", "capital_allocation", "what_to_do", "agent_consensus", "limitations"):
        assert key in rep, key
    assert rep["limitations"]["forecasts_used"] is False and rep["limitations"]["llm_used"] is False
    assert "analysed 3 of 3" in rep["limitations"]["screening_coverage"]
    assert all(d["action"] in rv.ACTIONS for d in rep["decisions"])
    assert conn.execute("SELECT COUNT(*) FROM recommendations").fetchone()[0] == len(rep["decisions"])
    assert orchestrator.load(conn)["run_id"] == rep["run_id"]
    json.dumps(rep, default=str)


def test_quant_agent_abstains_without_an_approved_model(conn, make_fetcher):
    ctx = seeded(conn, make_fetcher)
    rep = orchestrator.run(ctx, shortlist=1)
    q = rep["agent_consensus"]["per_instrument"]["TCS.NS"]["quantitative_ml"]
    assert q["status"] == "abstained" and "no model has been trained" in q["conclusion"]


def test_purchase_plan_never_exceeds_cash_and_carries_limits(conn, make_fetcher):
    rep = orchestrator.run(seeded(conn, make_fetcher), shortlist=3)
    cap = rep["capital_allocation"]
    assert (cap["total_outlay"] or 0) <= cap["available_cash"] + 1e-6
    for o in rep["proposed_purchases"]:
        assert isinstance(o["quantity"], int) and o["max_price"] and o["entry_zone"]
        assert o["price"] <= o["max_price"]
        assert o["limit_price"] == round(o["entry_zone"][1], 2) and o["price_status"]


def test_tools_used_are_recorded_not_declared(conn, make_fetcher):
    rep = orchestrator.run(seeded(conn, make_fetcher), shortlist=1)
    per = rep["agent_consensus"]["per_instrument"]["TCS.NS"]
    assert "technicals" in per["technical_analysis"]["tools_used"]
    assert "fundamentals" in per["fundamental_research"]["tools_used"]
    assert "quant" in per["quantitative_ml"]["tools_used"]


def test_a_failing_agent_is_isolated_and_blocks_a_buy(conn, make_fetcher):
    ctx = seeded(conn, make_fetcher)

    def broken(*a, **k):
        raise RuntimeError("simulated engine failure")
    ctx.technicals = broken
    rep = orchestrator.run(ctx, shortlist=3)
    per = rep["agent_consensus"]["per_instrument"]
    assert all(v["technical_analysis"]["status"] == "failed" for v in per.values())
    assert not [d for d in rep["decisions"] if d["action"] in ("BUY", "ACCUMULATE")]
    assert rep["decisions"], "the run completes despite the failure"


# ------------------------------------------------------------- framework

def test_timeout_becomes_a_failed_finding():
    gate = threading.Event()

    class Slow(base.Agent):
        name = "slow"
        timeout_seconds = 0.05

        def analyse(self, ctx, subject, f):
            gate.wait(2)
            return f

    class Ctx:
        def begin(self, *a):
            pass

        def end(self, *a):
            pass
    import time
    t = time.perf_counter()
    f = Slow().run(Ctx(), "x")
    waited = time.perf_counter() - t
    gate.set()
    assert f.status == base.FAILED and "timed out" in f.error
    assert waited < 1.0, "a timed-out agent must not hold up the run"


def test_transient_errors_are_retried_once():
    calls = []

    class Flaky(base.Agent):
        name = "flaky"

        def analyse(self, ctx, subject, f):
            calls.append(1)
            if len(calls) == 1:
                raise base.TransientError("blip")
            f.conclusion = "ok"
            return f

    class Ctx:
        def begin(self, *a):
            pass

        def end(self, *a):
            pass
    f = Flaky().run(Ctx(), "x")
    assert f.status == base.EXECUTED and f.attempts == 2


def test_evidence_kind_is_validated():
    with pytest.raises(ValueError):
        base.Evidence("x", kind="vibes")


def test_the_context_offers_no_execution_capability():
    names = set(context.TOOLS) | {n for n in dir(context.ResearchContext) if not n.startswith("_")}
    for bad in ("order", "execute", "place", "trade", "broker", "shell", "send"):
        assert not [n for n in names if bad in n.lower()], bad


# ------------------------------------------------------------ decision rules

def fnd(agent, stance, status="executed", evidence=3, concerns=None, detail=None, dq="good"):
    f = Finding(agent, "X.NS", status=status, stance=stance, data_quality=dq, concerns=concerns or [],
                detail=detail or {})
    for i in range(evidence):
        f.add(f"e{i}", i)
    return f


def good_findings(tech="positive"):
    levels = {"entry_zone": [95, 105], "max_entry_price": 108, "invalidation_price": 85,
              "extended_above_zone": False}
    return {
        "fundamental_research": fnd("fundamental_research", "positive", detail={"report": {
            "data_quality": {"freshness": "current"},
            "valuation": {"fair_value_range": {"low": 80, "base": 120, "high": 150}}}}),
        "valuation": fnd("valuation", "positive"),
        "technical_analysis": fnd("technical_analysis", tech, detail={"report": {
            "data": {"sessions_behind": 0}, "levels": levels}}),
        "news_sentiment": fnd("news_sentiment", "neutral"),
        "quantitative_ml": fnd("quantitative_ml", "not_applicable", status="abstained", evidence=0),
    }


def test_all_gates_pass_gives_buy_and_review_approves():
    p = rv.propose("X.NS", good_findings(), None, None, InvestmentProfile(), {"rank": 2, "concerns": []})
    assert p["action"] == "BUY"
    r = rv.CriticalReviewer().review(p, good_findings(), None, True)
    assert r.detail["verdict"] == "approve"


def test_reviewer_downgrades_a_buy_into_a_downtrend():
    p = rv.propose("X.NS", good_findings(), None, None, InvestmentProfile(), {"rank": 2, "concerns": []})
    bad = good_findings(tech="negative")
    r = rv.CriticalReviewer().review(p, bad, None, True)
    out = rv.finalise(p, r, bad, LAST)
    assert out["action"] == "WAIT" and out["downgraded_from"] == "BUY"
    assert any("downtrend" in x for x in out["reasons"])


def test_no_edge_over_the_index_is_not_a_buy():
    f = good_findings()
    f["valuation"] = fnd("valuation", "neutral")
    p = rv.propose("X.NS", f, None, None, InvestmentProfile(), {"rank": 40, "concerns": []})
    assert p["action"] != "BUY" and p["gates"]["beats_alternatives"]["passed"] is False


def test_governance_concern_on_a_holding_is_sell():
    f = good_findings()
    f["news_sentiment"] = fnd("news_sentiment", "negative", concerns=["governance/regulatory: auditor resigns"])
    p = rv.propose("X.NS", f, None, {"weight_pct": 5}, InvestmentProfile(), None, n_holdings=10)
    assert p["action"] == "SELL"


def test_insufficient_evidence_waits_and_says_why():
    f = good_findings()
    f["fundamental_research"] = fnd("fundamental_research", "not_applicable", status="abstained", evidence=0)
    p = rv.propose("X.NS", f, None, None, InvestmentProfile(), None)
    assert p["action"] == "WAIT" and "insufficient evidence" in p["reasons"][0]


def test_negative_market_turns_a_buy_into_wait():
    market = fnd("market_intelligence", "negative")
    p = rv.propose("X.NS", good_findings(), market, None, InvestmentProfile(), {"rank": 1, "concerns": []})
    assert p["action"] == "WAIT" and "market regime is negative" in p["reasons"]


def test_unrecorded_corporate_action_freezes_a_holding():
    p = rv.propose("X.NS", good_findings(), None, {"weight_pct": 50, "unrecorded_action": True},
                   InvestmentProfile(), None, n_holdings=2)
    assert p["action"] == "HOLD" and "unrecorded split or bonus" in p["reasons"][0]


# ------------------------------------------------------------- llm narrative

class _Block:
    def __init__(self, text):
        self.type, self.text = "text", text


class _Resp:
    def __init__(self, text="Summary.", stop="end_turn"):
        self.content, self.stop_reason, self.model = [_Block(text)], stop, "claude-opus-5-5"


class _Fake:
    def __init__(self, resp):
        self.calls = []
        outer = self

        class _M:
            def create(self, **kw):
                outer.calls.append(kw)
                return resp

        class _B:
            messages = _M()
        self.beta = _B()


REPORT = {"data_as_of": "2026-12-10", "market_verdict": {"regime": "x", "market_risk": "normal"},
          "decisions": [{"symbol": "TCS.NS", "action": "HOLD", "reasons": ["thesis intact"]}],
          "proposed_purchases": [], "proposed_sales": [], "capital_allocation": {}, "what_to_do": ["wait"],
          "limitations": {"screening_coverage": "analysed 3 of 3"}}


def test_narrative_is_off_unless_enabled_and_keyed(monkeypatch):
    from investintel.agents import llm
    assert llm.narrate(REPORT, InvestmentProfile())["status"] == "disabled"
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert "ANTHROPIC_API_KEY" in llm.narrate(REPORT, InvestmentProfile(llm_provider="anthropic"))["reason"]


def test_narrative_sends_data_not_instructions_and_enables_fallbacks():
    from investintel.agents import llm
    fake = _Fake(_Resp("All holdings are held."))
    out = llm.narrate(REPORT, InvestmentProfile(llm_provider="anthropic"), client=fake)
    assert out["status"] == "ok" and "changes no recommendation" in out["label"]
    kw = fake.calls[0]
    assert kw["model"] == "claude-opus-5-5" and kw["extra_body"] == {"fallbacks": "default"}
    assert "untrusted" in kw["system"] and "```json" in kw["messages"][0]["content"]


def test_a_refusal_or_error_never_fails_the_research():
    from investintel.agents import llm
    assert llm.narrate(REPORT, InvestmentProfile(), client=_Fake(_Resp(stop="refusal")))["status"] == "declined"

    class Boom:
        class beta:
            class messages:
                @staticmethod
                def create(**kw):
                    raise RuntimeError("network down")
    assert llm.narrate(REPORT, InvestmentProfile(), client=Boom())["status"] == "failed"
