"""The nine specialist agents. Each reads engines through context tools only.

Thresholds that turn measurements into a stance are stated in each agent and
are interpretable conventions, not fitted parameters.
"""

from __future__ import annotations

from .base import NEGATIVE, NEUTRAL, POSITIVE, Agent, Finding

def effective_position_limit(profile, n_holdings: int) -> float:
    """The position limit, widened for small portfolios.

    With five holdings a 10% cap would call every position oversized. The
    effective limit is the larger of the profile's cap and 1.5 times an equal
    weight, so concentration is judged against the portfolio actually held.
    """
    if n_holdings <= 0:
        return profile.max_position_pct
    return max(profile.max_position_pct, 1.5 * (100.0 - profile.cash_reserve_pct) / n_holdings)


# --------------------------------------------------------------- 1. market


class MarketIntelligenceAgent(Agent):
    name = "market_intelligence"
    responsibility = "market regime, breadth, sector strength and macro risks"
    tools = ("macro", "breadth", "market_news")

    def analyse(self, ctx, subject, f: Finding) -> Finding:
        from ..macro import market as mk
        snap = ctx.macro()
        if "^NSEI" not in snap["series"]:
            return f.abstain("NIFTY 50 series unavailable: " + snap["failed"].get("^NSEI", "no data"))
        br = ctx.breadth()
        reg = mk.regime(snap, br)
        sectors = mk.sector_performance(snap)
        news = ctx.market_news()
        n = snap["series"]["^NSEI"]
        f.add("NIFTY 50 level", n["last"], "yahoo_chart ^NSEI", n["date"], "reported")
        for v in reg["trend"]["votes"] + reg["risk_appetite"]["votes"]:
            if v["vote"]:
                f.add(f"{v['signal']} votes {v['vote']}: {v['evidence']}", v["value"], "yahoo_chart",
                      n["date"], "observation")
        f.add(reg["volatility"]["evidence"], None, "yahoo_chart ^INDIAVIX", n["date"], "observation")
        if br.get("status") == "ok":
            f.add(f"breadth: {br['pct_above_200dma']}% above 200-day ({br['coverage']})", br["pct_above_200dma"],
                  "price store", ctx.last_session().isoformat(), "calculated")
        trend, risk, vol = reg["trend"]["label"], reg["risk_appetite"]["label"], reg["volatility"]["label"]
        if trend == "bearish" or (risk == "risk_off" and vol == "high_volatility"):
            f.stance, market_risk = NEGATIVE, "high"
        elif trend == "bullish" and risk == "risk_on":
            f.stance, market_risk = POSITIVE, "moderate" if vol == "high_volatility" else "normal"
        else:
            f.stance, market_risk = NEUTRAL, "elevated" if vol == "high_volatility" else "normal"
        f.score = round(reg["trend"]["confidence"] * 100, 1)
        f.conclusion = f"{reg['summary']}; market risk {market_risk}"
        if snap["failed"]:
            f.concerns.append(f"{len(snap['failed'])} macro series unavailable: {', '.join(list(snap['failed'])[:5])}")
        f.limitations += [f"{k}: {v}" for k, v in snap["unavailable"].items()]
        f.data_quality = "good" if len(snap["failed"]) <= 3 else "limited"
        f.detail = {"regime": reg, "market_risk": market_risk, "sectors": sectors, "breadth": br,
                    "indices": mk.public(snap)["series"], "news_ingest": news}
        return f


# ---------------------------------------------------------- 2. fundamental


class FundamentalResearchAgent(Agent):
    name = "fundamental_research"
    responsibility = "business quality, growth, earnings quality, financial health"
    tools = ("fundamentals",)

    def analyse(self, ctx, subject, f: Finding) -> Finding:
        rep = ctx.fundamentals(subject)
        if rep.get("status") == "not_applicable":
            f.status, f.stance = "executed", "not_applicable"
            f.conclusion = rep["reason"]
            return f
        if rep.get("status") != "ok":
            return f.abstain(rep.get("reason", "fundamentals unavailable"))
        dq = rep["data_quality"]
        if dq["grade"] == "insufficient":
            return f.abstain("fewer than two annual periods of statements")
        q, g = rep["scores"]["quality"], rep["scores"]["growth"]
        fam = rep["classification"]["family"]
        f.add(f"classified as {fam} ({rep['classification']['method']})", fam, "NSE industry file", None, "observation")
        f.add(f"quality score {q['score']} from {q['criteria_available']}/{q['criteria_total']} criteria",
              q["score"], "fundamentals engine", dq.get("latest_period_end"), "calculated")
        f.add(f"growth score {g['score']} from {g['criteria_available']}/{g['criteria_total']} criteria",
              g["score"], "fundamentals engine", dq.get("latest_period_end"), "calculated")
        vals = rep["metrics"]["values"]
        for m in ("roe", "roce", "roa", "operating_margin", "revenue_cagr", "net_income_cagr", "debt_to_equity",
                  "cash_conversion_3y", "nim_proxy", "credit_cost", "promoter_pledge_pct", "gnpa_pct"):
            if m in vals:
                v = vals[m]
                f.add(f"{m} {v['value']:.2f}{v['unit']} ({v['period']})", v["value"],
                      "manual import" if v["kind"] == "manual" else "yahoo_fundamentals",
                      None, "reported" if v["kind"] in ("reported", "manual") else "calculated")
        high = [x for x in rep["red_flags"] if x["severity"] == "high"]
        for x in rep["red_flags"]:
            f.concerns.append(f"{x['code']}: {x['detail']}")
        qs, gs = q["score"] or 0, g["score"] or 0
        if high:
            f.stance = NEGATIVE
        elif qs >= 60 and q["completeness"] >= 0.4:
            f.stance = POSITIVE if gs >= 35 or g["score"] is None else NEUTRAL
        elif qs < 40:
            f.stance = NEGATIVE
        else:
            f.stance = NEUTRAL
        f.score = round(0.65 * qs + 0.35 * gs, 1) if q["score"] is not None else None
        f.conclusion = (f"{fam}: quality {q['score']}, growth {g['score']}"
                        + (f", {len(high)} serious red flag(s)" if high else ""))
        f.data_quality = dq["grade"]
        if dq["grade"] != "good":
            f.limitations.append(f"data quality {dq['grade']}: freshness {dq['freshness']}, "
                                 f"{len(dq.get('inconsistencies', []))} provider inconsistencies")
        f.limitations.append("statement basis (consolidated or standalone) not stated by the provider")
        f.detail = {"report": rep}
        return f


# ------------------------------------------------------------ 3. technical


class TechnicalAnalysisAgent(Agent):
    name = "technical_analysis"
    responsibility = "trend, momentum, entry zone, support, invalidation"
    tools = ("technicals",)

    def analyse(self, ctx, subject, f: Finding) -> Finding:
        t = ctx.technicals(subject)
        if t.get("status") != "ok":
            return f.abstain(t.get("reason", t.get("status", "no technical data")))
        last = t["data"]["last_day"]
        tr, mo, vo = t["trend"], t["momentum"], t["volatility"]
        f.add(f"close {tr['close']} vs 200-day {tr['sma200']}", tr["close"], "price store", last, "reported")
        f.add(f"stance {t['stance']}; timeframes daily {t['timeframes']['daily']}, weekly "
              f"{t['timeframes']['weekly']}, monthly {t['timeframes']['monthly']}", t["stance"], "technicals engine",
              last, "observation")
        f.add(f"RSI14 {mo['rsi14']}, 12-1 momentum {mo['momentum_12_1']}%", mo["rsi14"], "technicals engine", last)
        rel = t["relative"].get("nifty", {})
        if rel.get("status") == "ok":
            f.add(f"6-month return versus NIFTY 50 {rel['excess_6m_pp']} pp", rel["excess_6m_pp"],
                  "technicals engine", last)
        f.add(f"volatility regime {vo['regime']}, 60-day {vo['hv60']}", vo["hv60"], "technicals engine", last)
        lv = t.get("levels")
        if lv:
            f.add(f"entry zone {lv['entry_zone']}, max {lv['max_entry_price']}, invalidation "
                  f"{lv['invalidation_price']} ({lv['invalidation_basis']})", lv["entry_zone"],
                  "technicals engine", last, "calculated")
            if lv["extended_above_zone"]:
                f.concerns.append("price is extended above the entry zone; buying now chases the move")
        if vo["regime"] == "high":
            f.concerns.append("volatility is in its top fifth of three years")
        if t["data"]["notes"]:
            f.limitations += t["data"]["notes"]
        f.stance = POSITIVE if t["stance"] == "uptrend" else NEGATIVE if t["stance"] == "downtrend" else NEUTRAL
        f.score = t["score"]["value"]
        f.conclusion = f"{t['stance']}, score {t['score']['value']}" + (
            "; extended above entry zone" if lv and lv["extended_above_zone"] else "")
        f.data_quality = "good" if not t["data"]["notes"] else "limited"
        f.limitations.append("technical observations describe past prices; they are not forecasts")
        f.detail = {"report": t}
        return f


# ------------------------------------------------------------ 4. valuation


class ValuationAgent(Agent):
    name = "valuation"
    responsibility = "valuation range, peer and history comparison, scenario downside"
    tools = ("fundamentals",)

    def analyse(self, ctx, subject, f: Finding) -> Finding:
        rep = ctx.fundamentals(subject)
        if rep.get("status") == "not_applicable":
            f.stance, f.conclusion = "not_applicable", rep["reason"]
            return f
        if rep.get("status") != "ok" or not rep.get("valuation"):
            return f.abstain(rep.get("reason", "no price or no statements to value"))
        v = rep["valuation"]
        px = (rep.get("price") or {})
        mult = {k: m["value"] for k, m in v["multiples"].items() if m["status"] == "ok"}
        for k in ("pe", "pb", "ev_ebitda", "peg", "dividend_yield", "fcf_yield"):
            if k in mult:
                f.add(f"{k} {mult[k]:.2f}", mult[k], "fundamentals engine", px.get("date"), "calculated")
        fv = v.get("fair_value_range")
        score_parts = []
        if fv:
            f.add(f"{fv['method']}: bear {fv['low']:.0f}, base {fv['base']:.0f}, bull {fv['high']:.0f} vs price "
                  f"{fv['price']:.2f}", [fv["low"], fv["base"], fv["high"]], "valuation model", px.get("date"),
                  "assumption")
            mos = fv["margin_of_safety_at_price_pct"]
            score_parts.append(min(max(50 + (mos or 0), 0), 100))
            if fv["low"] < fv["price"]:
                f.concerns.append(f"bear-case value {fv['low']:.0f} is {(fv['low'] / fv['price'] - 1) * 100:.0f}% "
                                  "below the price")
        rd = v.get("reverse_dcf") or {}
        hist_g = (rep["metrics"]["values"].get("revenue_cagr") or {}).get("value")
        if rd.get("implied_growth") is not None:
            ig = rd["implied_growth"] * 100
            f.add(f"price implies {ig:.1f}% a year FCF growth for five years; historical revenue CAGR "
                  f"{hist_g if hist_g is None else round(hist_g, 1)}%", ig, "reverse DCF", px.get("date"), "assumption")
            if hist_g is not None and ig > hist_g + 8:
                f.concerns.append("the price needs growth well above the company's own history")
        peers = rep.get("peer_comparison") or {}
        for k in ("pe", "pb"):
            c = peers.get(k) or {}
            if c.get("status") == "ok":
                f.add(f"{k} cheaper than {c['cheapness_percentile']:.0f}% of {c['peers']} same-family peers "
                      f"(median {c['peer_median']:.1f})", c["cheapness_percentile"], "latest scan", None, "calculated")
                score_parts.append(c["cheapness_percentile"])
        hist = rep.get("historical_valuation") or {}
        if hist.get("status") == "ok" and mult.get("pe"):
            prem = (mult["pe"] / hist["median"] - 1) * 100
            f.add(f"P/E {mult['pe']:.1f} vs own median {hist['median']:.1f} ({prem:+.0f}%)", prem,
                  "historical P/E", None, "calculated")
            score_parts.append(min(max(50 - prem, 0), 100))
        if not score_parts:
            return f.abstain("no valuation model, peer set or history produced a comparable measure")
        f.score = round(sum(score_parts) / len(score_parts), 1)
        f.stance = POSITIVE if f.score >= 60 else NEGATIVE if f.score < 35 else NEUTRAL
        f.conclusion = f"valuation score {f.score} from {len(score_parts)} measure(s)"
        f.limitations.append("DCF and residual-income values depend on stated assumptions; read them as ranges")
        if (peers.get("pe") or {}).get("status") != "ok":
            f.limitations.append("no peer comparison: run a market scan first so peers are available")
        f.data_quality = rep["data_quality"]["grade"]
        f.detail = {"valuation": v, "peers": peers, "historical": hist}
        return f


# -------------------------------------------------------------- 5. scanner


class MarketScannerAgent(Agent):
    name = "market_scanner"
    responsibility = "systematic screening of the configured universe, with coverage"
    tools = ("scan",)
    timeout_seconds = 3600.0

    def analyse(self, ctx, subject, f: Finding) -> Finding:
        r = ctx.scan()
        if r.get("status") == "unavailable":
            return f.abstain(r["reason"])
        cov = r["coverage"]
        f.add(cov["statement"], cov["analysed"], f"scan run {r.get('run_id')}", r.get("data_as_of"), "observation")
        for row in r["top"][:10]:
            f.add(f"#{row['rank']} {row['symbol']} composite {row['composite']} ({', '.join(row['reasons'][:2])})",
                  row["composite"], f"scan run {r.get('run_id')}", row.get("price_day"), "calculated")
        f.stance = NEUTRAL
        f.score = round(cov["analysed"] / max(r["universe_size"], 1) * 100, 1)
        f.conclusion = f"{cov['ranked']} ranked of {r['universe_size']} in {r['universe']}"
        if not cov["complete"]:
            f.concerns.append(f"{cov['failed']} instrument(s) could not be analysed; coverage is incomplete")
        f.limitations.append("factor weights are interpretable defaults, not fitted to returns")
        f.data_quality = "good" if cov["complete"] else "limited"
        f.detail = {"scan": r}
        return f


# ----------------------------------------------------------------- 6. news


class NewsSentimentAgent(Agent):
    name = "news_sentiment"
    responsibility = "recent news, corporate events, sentiment, contradictions, catalysts"
    tools = ("news",)

    def analyse(self, ctx, subject, f: Finding) -> Finding:
        v = ctx.news(subject)
        ing = v.get("ingest") or {}
        if ing and ing.get("failed_sources"):
            f.concerns.append(f"feeds unavailable: {', '.join(ing['failed_sources'])}")
        if v.get("status") != "ok":
            f.stance, f.score = NEUTRAL, None
            f.conclusion = "no relevant news in the last three weeks"
            f.limitations.append("absence of news in free feeds is not evidence of no events")
            return f
        f.add(f"{v['items']} items, weighted headline sentiment {v['weighted_sentiment']}", v["weighted_sentiment"],
              "RSS feeds", None, "observation")
        for h in v["headlines"][:5]:
            f.add(h["title"], h["sentiment"], h["source"], h["published_at"], "observation")
        if v["governance_or_regulatory"]:
            f.concerns += [f"governance/regulatory: {t}" for t in v["governance_or_regulatory"]]
        if v["conflicting_reports"]:
            f.concerns.append(f"{len(v['conflicting_reports'])} day(s) with conflicting reports across sources")
        s = v["weighted_sentiment"]
        f.stance = NEGATIVE if v["governance_or_regulatory"] or s < -0.25 else POSITIVE if s > 0.25 else NEUTRAL
        f.score = round(50 + 50 * s, 1)
        f.conclusion = f"sentiment {s:+.2f} across {v['items']} items; catalysts: {len(v['catalysts'])}"
        f.limitations += ["lexicon sentiment, not validated on labelled Indian news",
                          "headlines only; no article bodies or exchange filings"]
        f.data_quality = "limited"
        f.detail = {"news": v}
        return f


# ---------------------------------------------------------------- 7. quant


class QuantAgent(Agent):
    name = "quantitative_ml"
    responsibility = "validated model probabilities; abstain when no model is approved"
    tools = ("quant",)

    def analyse(self, ctx, subject, f: Finding) -> Finding:
        r = ctx.quant(subject)
        if r.get("status") != "ok":
            return f.abstain(r.get("reason", r.get("status")))
        p = r["probability_outperform"]
        f.add(f"model {r['model']} (id {r['model_id']}): probability of beating NIFTY 50 over "
              f"{r['horizon_days']} days {p:.2f}", p, "model registry", None, "model")
        f.score = round(p * 100, 1)
        f.stance = POSITIVE if p >= 0.58 else NEGATIVE if p <= 0.42 else NEUTRAL
        f.conclusion = f"probability of outperforming {p:.2f}"
        f.limitations.append("trained on today's index members only (survivorship bias); see the model report")
        f.detail = r
        return f


# ------------------------------------------------------------ 8. portfolio


class PortfolioAgent(Agent):
    name = "portfolio_management"
    responsibility = "holdings, concentration, overlap, performance"
    tools = ("portfolio", "performance", "lookthrough")

    def analyse(self, ctx, subject, f: Finding) -> Finding:
        v = ctx.portfolio()
        cash = v["cash"]
        f.add(f"available cash Rs {cash['available']:,.2f}" + ("" if cash["confirmed"] else " (not confirmed)"),
              cash["available"], "private ledger", v["as_of"], "reported")
        if not v["holdings"]:
            f.stance, f.conclusion = NEUTRAL, "no holdings recorded"
            if not cash["confirmed"]:
                f.concerns.append("cash balance has never been confirmed; plans use Rs 0 until it is")
            f.detail = {"valuation": v}
            return f
        perf = ctx.performance()
        from ..portfolio import analytics as pa
        overlap = pa.etf_overlap(v["holdings"], ctx.lookthrough)
        conc = v["concentration"]
        f.add(f"{len(v['holdings'])} holdings worth Rs {v['market_value']:,.2f}; largest {conc['largest_position_pct']}%",
              v["market_value"], "private ledger + price store", v["as_of"], "calculated")
        if perf.get("xirr_pct") is not None:
            f.add(f"XIRR {perf['xirr_pct']}% vs {perf['benchmark']} {perf['benchmark_xirr_pct']}% on the same "
                  "cash flows", perf["xirr_pct"], "portfolio analytics", v["as_of"], "calculated")
        pf = ctx.profile
        limit = effective_position_limit(pf, len(v["holdings"]))
        over = [h for h in v["holdings"] if (h["weight_pct"] or 0) > limit]
        for h in over:
            f.concerns.append(f"{h['symbol']} is {h['weight_pct']}% of holdings, above the effective {limit:.1f}% "
                              f"limit for {len(v['holdings'])} holdings")
        for ca in v.get("unrecorded_corporate_actions", []):
            f.concerns.append(f"{ca['symbol']}: recorded cost {ca['recorded_unit_cost']} vs adjusted price "
                              f"{ca['adjusted_close_that_day']} on {ca['bought']}; an unrecorded split or bonus "
                              f"(about {ca['likely_ratio']}) makes its quantity and P&L wrong")
        for sec_name, w in v["sector_allocation_pct"].items():
            if w > pf.max_sector_pct:
                f.concerns.append(f"{sec_name} is {w}% of holdings, above the {pf.max_sector_pct}% limit")
        for o in overlap:
            f.concerns.append(f"{o['etf']} already holds {', '.join(o['also_held_directly'])} (membership overlap)")
        if v["unpriced"]:
            f.concerns.append(f"unpriced holdings: {', '.join(v['unpriced'])}")
        f.stance = NEGATIVE if over else NEUTRAL
        f.score = round(100 - min((conc["hhi"] or 0) * 100, 100), 1)
        f.conclusion = f"{len(v['holdings'])} holdings, effective positions {conc['effective_positions']}"
        f.data_quality = "good" if not v["unpriced"] else "limited"
        f.detail = {"valuation": v, "performance": perf, "overlap": overlap}
        return f


# ----------------------------------------------------------------- 9. risk


class RiskManagementAgent(Agent):
    name = "risk_management"
    responsibility = "portfolio and position risk, profile constraints, stress"
    tools = ("portfolio", "risk")

    def analyse(self, ctx, subject, f: Finding) -> Finding:
        v = ctx.portfolio()
        weights = tuple(sorted((h["symbol"], h["weight_pct"] / 100) for h in v["holdings"] if h.get("weight_pct")))
        if not weights:
            f.stance, f.conclusion = NEUTRAL, "no priced holdings; risk is that of cash"
            f.detail = {"profile_limits": ctx.profile.model_dump()}
            return f
        r = ctx.risk(weights)
        if r.get("status") != "ok" or r["stats"].get("status") != "ok":
            return f.abstain("not enough price history for the holdings")
        st = r["stats"]
        f.add(f"volatility {st['volatility']:.1%}, max drawdown {st['max_drawdown']:.1%} over {st['window']}",
              st["volatility"], "risk engine", None, "calculated")
        f.add(f"1-day 95% VaR {st['var_95_1d']:.2%}, expected shortfall {st['expected_shortfall_95_1d']:.2%}",
              st["var_95_1d"], "risk engine", None, "calculated")
        if r.get("beta") is not None:
            f.add(f"beta to NIFTY 50 {r['beta']:.2f}", r["beta"], "risk engine", None, "calculated")
        for s in r["stress_tests"]:
            if "portfolio_change_pct" in s:
                f.add(f"stress {s['scenario']} ({s['kind']}): {s['portfolio_change_pct']}%",
                      s["portfolio_change_pct"], "risk engine", None,
                      "calculated" if s["kind"] == "historical" else "assumption")
        ceiling = {"conservative": 0.18, "moderate": 0.25, "aggressive": 0.35}[ctx.profile.risk_tolerance]
        if st["volatility"] > ceiling:
            f.concerns.append(f"portfolio volatility {st['volatility']:.0%} exceeds the {ceiling:.0%} guide for a "
                              f"{ctx.profile.risk_tolerance} profile")
        f.stance = NEGATIVE if f.concerns else NEUTRAL
        f.score = round(max(0, 100 - st["volatility"] * 200), 1)
        f.conclusion = f"volatility {st['volatility']:.1%}, beta {r.get('beta') or 0:.2f}"
        f.limitations += r["assumptions"]
        f.data_quality = "good" if not r["missing_history"] else "limited"
        f.detail = {"risk": r, "volatility_guide": ceiling}
        return f


SPECIALISTS = [MarketIntelligenceAgent, FundamentalResearchAgent, TechnicalAnalysisAgent, ValuationAgent,
               MarketScannerAgent, NewsSentimentAgent, QuantAgent, PortfolioAgent, RiskManagementAgent]
PER_SYMBOL = [FundamentalResearchAgent, TechnicalAnalysisAgent, ValuationAgent, NewsSentimentAgent, QuantAgent]

