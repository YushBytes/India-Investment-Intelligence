"""One command for quantitative research: train, validate, judge, backtest, record.

    iii models train --universe nifty500 --horizon 6

Every candidate is recorded in the model registry with its out-of-sample
metrics, whatever the verdict. At most one is approved: the best by mean
out-of-sample AUC among those that pass every promotion rule. Artefacts
live under III_HOME/models, never in the repository.
"""

from __future__ import annotations

import datetime as dt
import json
import time

import pandas as pd

from .. import paths
from ..prices import PriceStore
from . import backtest as bt, features as ft, models as md, registry


def train(conn, store: PriceStore, symbols: list[str], horizon_months: int = 6, first_test_year: int | None = None,
          backtests: bool = True, top_n: int = 15, progress=None,
          point_in_time_universe: bool = False) -> dict:
    t0 = time.time()
    say = progress or (lambda msg: None)
    say(f"loading prices for {len(symbols)} symbols")
    close, vol, bench = ft.load_frames(store, symbols)
    if close.empty or bench.empty:
        return {"status": "insufficient_data", "reason": "no stored prices for the universe or for ^NSEI; "
                                                         "refresh prices first"}
    say("building the monthly feature panel")
    pnl = ft.panel(close, vol, bench, horizon_months)
    labelled = pnl.dropna(subset=["y"])
    say(f"{len(labelled)} labelled rows from {labelled['date'].min().date()} to {labelled['date'].max().date()}")
    say("walk-forward evaluation")
    evals = md.walk_forward(pnl, horizon_months, first_test_year)
    config = {"features": ft.FEATURES, "horizon_months": horizon_months, "universe_size": close.shape[1],
              "label": "stock return minus NIFTY 50 return from next-day close to h months later > 0",
              "biases": bt.BIASES}
    out = {"status": "ok", "horizon_months": horizon_months, "rows": int(len(labelled)),
           "symbols_with_prices": int(close.shape[1]), "requested_symbols": len(symbols),
           "baselines": {k: evals[k].summary for k in ("momentum_rule", "base_rate")}, "candidates": {},
           "rules": md.RULES}
    best, best_auc = None, -1.0          # best approved: used by agents
    lead, lead_auc = None, -1.0          # best that passed the statistics: kept for research
    for name in md.candidates():
        verdict, reasons = md.promote(name, evals, None, point_in_time_universe)
        s = evals[name].summary
        out["candidates"][name] = {"verdict": verdict, "reasons": reasons, "summary": s,
                                   "folds": evals[name].folds}
        if verdict in ("approved", "experimental") and s["auc_mean"] > lead_auc:
            lead, lead_auc = name, s["auc_mean"]
        if verdict == "approved" and s["auc_mean"] > best_auc:
            best, best_auc = name, s["auc_mean"]
    for name, c in out["candidates"].items():
        status = c["verdict"]
        if status == "approved" and name != best:
            status, c["reasons"] = "experimental", ["passed every rule but another candidate scored higher"]
        artefact = None
        metrics = {"summary": c["summary"], "folds": c["folds"], "baselines": out["baselines"]}
        if name == lead:
            import joblib
            say(f"fitting {name} on all labelled data ({status})")
            model = md.fit_final(pnl, name)
            artefact = paths.models_dir() / f"{name}-h{horizon_months}-{dt.date.today():%Y%m%d}.joblib"
            joblib.dump(model, artefact)
            metrics["importance_in_sample"] = md.importance(pnl, name, model)
        c["model_id"] = registry.record(conn, name, horizon_months * 21, status, metrics, config, c["reasons"],
                                        artefact)
        c["status"] = status
    # A newer training run supersedes every earlier approval for this horizon,
    # whatever it concludes: an approval under older data or rules must not linger.
    keep = out["candidates"][best]["model_id"] if best else -1
    conn.execute("UPDATE models SET status='experimental', reasons='superseded by a later training run' "
                 "WHERE status='approved' AND horizon_days=? AND id<>?", (horizon_months * 21, keep))
    out["leading_candidate"] = lead
    out["approved"] = best
    if backtests:
        say("backtesting strategies")
        out["backtests"] = run_backtests(store, close, vol, bench, evals, best, top_n)
    out["elapsed_seconds"] = round(time.time() - t0, 1)
    out["biases"] = bt.BIASES
    rp = paths.reports_dir() / f"quant-research-{dt.datetime.now():%Y%m%d-%H%M%S}.json"
    rp.write_text(json.dumps(out, default=str, indent=1), encoding="utf-8")
    out["report_file"] = str(rp)
    return out


def run_backtests(store, close, vol, bench, evals, best, top_n=15) -> dict:
    opens = {}
    for s in close.columns:
        f = store.frame(s)
        opens[s] = f["aopen"]
    open_ = pd.DataFrame(opens).reindex(close.index)
    # every strategy starts at the first out-of-sample date, so all are compared
    # over the same period the models were tested on
    oos_start = None
    ref = evals.get("momentum_rule")
    if ref is not None and ref.oos is not None:
        oos_start = ref.oos["date"].min()
    start = oos_start or close.index[min(400, len(close.index) - 1)]
    results = {}
    strategies = {"momentum_top": bt.momentum_score, "low_volatility_top": bt.low_vol_score,
                  "equal_weight_universe": bt.equal_weight_score}
    for name in md.candidates():
        ev = evals.get(name)
        if ev is not None and ev.oos is not None:
            strategies[f"model_{name}_oos"] = bt.prob_score(ev.oos)
    for name, fn in strategies.items():
        n = close.shape[1] if name == "equal_weight_universe" else top_n
        results[name] = bt.run(name, fn, close, open_, vol, start, top_n=n).stats()
    results["nifty50_index"] = bt.index_curve(bench, start).stats()
    nb = store.frame("NIFTYBEES.NS")
    if not nb.empty:
        results["sip_niftybees"] = bt.sip("monthly SIP into NIFTYBEES", nb["aclose"], start)
    idx_cagr = results["nifty50_index"].get("cagr")
    ew_cagr = results["equal_weight_universe"].get("cagr")
    for v in results.values():
        if isinstance(v, dict) and v.get("cagr") is not None:
            if idx_cagr is not None:
                v["excess_cagr_vs_index_biased"] = round(v["cagr"] - idx_cagr, 4)
            if ew_cagr is not None:
                v["excess_cagr_vs_equal_weight_universe"] = round(v["cagr"] - ew_cagr, 4)
    bias = round(ew_cagr - idx_cagr, 4) if ew_cagr is not None and idx_cagr is not None else None
    read = ""
    if bias is not None:
        read = ("Every strategy here holds only stocks in today's index, which flatters history. Holding all "
                f"of today's members equal-weight beat the NIFTY 50 by {bias:.1%} a year, an estimate of that "
                "bias. Compare strategies with the equal-weight universe (the same bias on both sides), not the "
                "index, and treat even that as optimistic: survivorship also favours momentum, whose losers are "
                "the stocks most likely to have dropped out.")
    return {"start": str(pd.Timestamp(start).date()), "results": results,
            "survivorship_bias_estimate_cagr": bias, "how_to_read": read,
            "note": "model strategies use only out-of-sample probabilities from walk-forward folds"}
