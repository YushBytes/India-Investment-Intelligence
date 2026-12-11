"""Portfolio and position risk measures, each with its assumptions stated.

Inputs are daily adjusted closes from the price store. Every measure is
historical: it describes how these prices behaved over the window used, and
assumes nothing about the future beyond "the past is one plausible sample".

    volatility      annualised std of daily log returns (sqrt 252)
    beta            covariance with the benchmark / benchmark variance
    max drawdown    worst peak-to-trough fall of the value series
    Sharpe          (annual return - risk-free) / annual volatility
    Sortino         as Sharpe, dividing by downside deviation only
    Calmar          annual return / |max drawdown|
    historical VaR  the loss not exceeded on (confidence) of past days
    expected short  the average loss on the days beyond VaR
    covariance      Ledoit-Wolf shrinkage (scikit-learn), because a sample
                    covariance of many stocks over few years is noisy
    stress tests    the portfolio's loss over real past episodes, and
                    stated hypothetical shocks

VaR and expected shortfall from history understate risk when the window
holds no crisis. The output always states the window it used.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

TRADING_DAYS = 252

# Windows are labelled by their dates; the loss reported is computed from the
# stored prices over exactly that window.
EPISODES = {
    "2020_covid_crash": ("2020-01-17", "2020-03-23"),
    "2021_22_drawdown": ("2021-10-18", "2022-06-17"),
    "2008_financial_crisis": ("2008-01-08", "2008-10-27"),
}


def returns(closes: pd.DataFrame) -> pd.DataFrame:
    return np.log(closes / closes.shift(1)).dropna(how="all")


def max_drawdown(values: pd.Series) -> float:
    v = values.dropna()
    return float((v / v.cummax() - 1).min()) if len(v) else float("nan")


def series_stats(r: pd.Series, rf: float = 0.07) -> dict:
    r = r.dropna()
    if len(r) < 60:
        return {"status": "insufficient_data", "days": len(r)}
    ann_ret = float(np.exp(r.mean() * TRADING_DAYS) - 1)
    vol = float(r.std(ddof=1) * np.sqrt(TRADING_DAYS))
    downside = r[r < 0]
    dd = float(np.sqrt((downside ** 2).sum() / len(r)) * np.sqrt(TRADING_DAYS))
    mdd = max_drawdown(np.exp(r.cumsum()))
    simple = np.exp(r) - 1
    var95 = float(-np.quantile(simple, 0.05))
    var99 = float(-np.quantile(simple, 0.01))
    es95 = float(-simple[simple <= -var95].mean()) if (simple <= -var95).any() else var95
    return {"status": "ok", "days": len(r), "window": f"{r.index[0].date()} to {r.index[-1].date()}",
            "annual_return": ann_ret, "volatility": vol,
            "sharpe": (ann_ret - rf) / vol if vol else None,
            "sortino": (ann_ret - rf) / dd if dd else None,
            "max_drawdown": mdd, "calmar": ann_ret / abs(mdd) if mdd else None,
            "var_95_1d": var95, "var_99_1d": var99, "expected_shortfall_95_1d": es95,
            "risk_free_assumed": rf}


def beta(r: pd.Series, bench: pd.Series) -> float | None:
    a = pd.concat([r, bench], axis=1, join="inner").dropna()
    if len(a) < 60:
        return None
    v = a.iloc[:, 1].var()
    return float(a.cov().iloc[0, 1] / v) if v else None


def shrunk_covariance(rets: pd.DataFrame) -> pd.DataFrame:
    from sklearn.covariance import LedoitWolf
    clean = rets.dropna()
    lw = LedoitWolf().fit(clean.to_numpy())
    return pd.DataFrame(lw.covariance_ * TRADING_DAYS, index=rets.columns, columns=rets.columns)


def portfolio(closes: pd.DataFrame, weights: dict[str, float], bench: pd.Series | None = None,
              rf: float = 0.07, lookback_days: int = 756, values: dict[str, float] | None = None,
              adv_inr: dict[str, float] | None = None, sectors: dict[str, str] | None = None) -> dict:
    """Risk of a weighted portfolio over the lookback window."""
    syms = [s for s in weights if s in closes.columns and weights[s] > 0]
    missing = [s for s in weights if s not in syms]
    if not syms:
        return {"status": "unavailable", "reason": "no price history for any holding", "missing": missing}
    c = closes[syms].iloc[-lookback_days:]
    r = returns(c)
    w = np.array([weights[s] for s in syms], dtype=float)
    w = w / w.sum()
    simple = (np.exp(r) - 1).fillna(0.0)
    port = np.log1p(simple @ w)
    out: dict = {"status": "ok", "holdings_covered": syms, "missing_history": missing,
                 "stats": series_stats(port, rf)}
    if bench is not None:
        br = returns(bench.to_frame()).iloc[:, 0]
        out["beta"] = beta(port, br)
        out["benchmark_stats"] = series_stats(br.iloc[-lookback_days:], rf)
    if len(syms) >= 2 and r.dropna().shape[0] > len(syms) + 10:
        cov = shrunk_covariance(r)
        vols = np.sqrt(np.diag(cov.to_numpy()))
        pvol = float(np.sqrt(w @ cov.to_numpy() @ w))
        corr = r.corr()
        out["volatility_shrunk"] = pvol
        out["diversification_ratio"] = float(w @ vols / pvol) if pvol else None
        mrc = w * (cov.to_numpy() @ w) / pvol if pvol else w * 0
        out["risk_contribution_pct"] = {s: round(float(x / pvol * 100), 2) for s, x in zip(syms, mrc, strict=True)}
        tri = corr.where(np.triu(np.ones(corr.shape), 1).astype(bool)).stack()
        out["average_pairwise_correlation"] = float(tri.mean()) if len(tri) else None
        out["most_correlated_pairs"] = [{"a": a, "b": b, "correlation": round(float(v), 3)}
                                        for (a, b), v in tri.sort_values(ascending=False).head(5).items()]
    # stress: real episodes, then stated hypotheticals
    stress = []
    for name, (a, b) in EPISODES.items():
        seg = closes[syms].loc[a:b]
        if len(seg) < 2 or seg.iloc[0].isna().any():
            stress.append({"scenario": name, "status": "no history for every holding in that window"})
            continue
        chg = (seg.iloc[-1] / seg.iloc[0] - 1).to_numpy()
        stress.append({"scenario": name, "window": f"{a} to {b}", "portfolio_change_pct": round(float(chg @ w) * 100, 2),
                       "kind": "historical"})
    b_ = out.get("beta")
    if b_ is not None:
        stress.append({"scenario": "market_minus_20pct", "kind": "hypothetical",
                       "portfolio_change_pct": round(-20 * b_, 2),
                       "assumption": "every holding moves by its beta times a 20% NIFTY fall"})
    if sectors:
        sw: dict[str, float] = {}
        for s, wt in zip(syms, w, strict=True):
            sw[sectors.get(s, "unknown")] = sw.get(sectors.get(s, "unknown"), 0) + wt
        top = max(sw, key=sw.get)
        stress.append({"scenario": f"{top}_minus_25pct", "kind": "hypothetical",
                       "portfolio_change_pct": round(-25 * sw[top], 2),
                       "assumption": f"the largest sector ({top}, {sw[top]:.0%}) falls 25%, the rest unchanged"})
    out["stress_tests"] = stress
    if values and adv_inr:
        liq = []
        for s in syms:
            if adv_inr.get(s):
                days = values.get(s, 0) / (0.1 * adv_inr[s])
                liq.append({"symbol": s, "days_to_exit_at_10pct_of_volume": round(days, 3)})
        out["liquidity"] = liq
    out["assumptions"] = ["historical window of up to three years", f"risk-free rate {rf:.1%} (assumption)",
                          "weights held constant over the window", "VaR understates risk if the window holds no crisis"]
    return out
