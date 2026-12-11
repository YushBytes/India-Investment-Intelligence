"""Walk-forward evaluation, baselines and the promotion rules.

Question asked of every model: does the probability that a stock beats NIFTY
50 over the next h months carry information that simple rules do not?

Validation is walk-forward. For each test year, the model trains on every
decision date whose label was fully known before the test year began: a
training row's label ends h months after its date, so rows within h months
of the test start are purged. Nothing from the test year, or overlapping it,
is used to fit or tune. Hyperparameters are fixed in advance (no tuning on
test folds), which is the simplest way to keep tuning honest.

Candidates (interpretable first): regularised logistic regression, a
shallow random forest, shallow gradient boosting. Baselines every candidate
must beat: the base rate (always predict the training share of winners)
and a momentum rule (probability = 12-1 momentum percentile that month).

Promotion rules (all must hold, out of sample):
    enough data         at least 5,000 labelled rows and 4 test folds
    discrimination      mean AUC at least 0.53
    beats momentum      mean AUC above the momentum rule's by 0.005
    probabilistic skill Brier score below the base-rate Brier score
    ranking             mean monthly rank IC above 0.02, positive in 60% of folds
    stability           top-decile excess return positive in 60% of folds
    calibration         expected calibration error at most 0.05
    data coverage       the test universe is point-in-time (historical index
                        membership, delisted stocks included)

The last rule is a data condition, not a statistic. The NSE constituent
files are today's lists, so every validation here runs on survivors. A
model can pass every statistical rule on such data and still be measuring
survivorship. Until a point-in-time universe is available, a model that
passes the statistics is recorded as experimental: shown in research
reports, never used in recommendations.

A model that fails any rule is recorded as rejected with its reasons and is
never used by the agents. The thresholds are conventions chosen before
seeing results, documented here so they cannot drift to fit a result.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .features import FEATURES

RULES = {"require_point_in_time_universe": True, "min_rows": 5000, "min_folds": 4, "min_auc": 0.53, "auc_margin_over_momentum": 0.005,
         "min_rank_ic": 0.02, "min_positive_fold_share": 0.6, "max_ece": 0.05}


def candidates() -> dict:
    from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    return {
        "logistic_l2": lambda: make_pipeline(StandardScaler(), LogisticRegression(C=0.1, max_iter=2000)),
        "random_forest": lambda: RandomForestClassifier(n_estimators=200, max_depth=5, min_samples_leaf=100,
                                                        n_jobs=-1, random_state=7),
        "gradient_boosting": lambda: HistGradientBoostingClassifier(max_depth=3, learning_rate=0.05, max_iter=200,
                                                                    min_samples_leaf=200, random_state=7),
    }


def ece(p: np.ndarray, y: np.ndarray, bins: int = 10) -> float:
    edges = np.linspace(0, 1, bins + 1)
    err, n = 0.0, len(p)
    for a, b in zip(edges[:-1], edges[1:], strict=True):
        m = (p >= a) & (p < b if b < 1 else p <= b)
        if m.any():
            err += m.sum() / n * abs(p[m].mean() - y[m].mean())
    return float(err)


def calibration_table(p: np.ndarray, y: np.ndarray, bins: int = 10) -> list[dict]:
    edges = np.linspace(0, 1, bins + 1)
    out = []
    for a, b in zip(edges[:-1], edges[1:], strict=True):
        m = (p >= a) & (p < b if b < 1 else p <= b)
        if m.sum() >= 20:
            out.append({"bin": f"{a:.1f}-{b:.1f}", "n": int(m.sum()), "predicted": round(float(p[m].mean()), 3),
                        "observed": round(float(y[m].mean()), 3)})
    return out


def _fold_metrics(df: pd.DataFrame, prob: np.ndarray) -> dict:
    from scipy.stats import spearmanr
    from sklearn.metrics import brier_score_loss, roc_auc_score
    y = df["y"].to_numpy()
    d = df.assign(p=prob)
    ics = []
    tops = []
    for _, g in d.groupby("date"):
        if len(g) >= 20 and g["p"].nunique() > 1:
            ics.append(spearmanr(g["p"], g["fwd_excess"]).statistic)
            cut = g["p"].quantile(0.9)
            tops.append(g.loc[g["p"] >= cut, "fwd_excess"].mean() - g["fwd_excess"].mean())
    return {"n": len(df), "auc": float(roc_auc_score(y, prob)) if len(np.unique(y)) > 1 else float("nan"),
            "brier": float(brier_score_loss(y, prob)),
            "rank_ic": float(np.nanmean(ics)) if ics else float("nan"),
            "top_decile_excess": float(np.nanmean(tops)) if tops else float("nan"),
            "hit_rate": float(((prob > 0.5) == (y > 0.5)).mean())}


@dataclass
class Evaluation:
    horizon_months: int
    folds: list[dict] = field(default_factory=list)
    oos: pd.DataFrame | None = None
    summary: dict = field(default_factory=dict)


def walk_forward(pnl: pd.DataFrame, horizon_months: int, first_test_year: int | None = None,
                 min_train_rows: int = 2000) -> dict[str, Evaluation]:
    data = pnl.dropna(subset=["y"]).sort_values("date")
    years = sorted(data["date"].dt.year.unique())
    if first_test_year is None:
        first_test_year = years[0] + 4 if len(years) > 5 else (years[-1] + 1)
    models = candidates()
    evals = {name: Evaluation(horizon_months) for name in list(models) + ["momentum_rule", "base_rate"]}
    oos_parts: dict[str, list] = {k: [] for k in evals}
    for yr in [y for y in years if y >= first_test_year]:
        test_start = pd.Timestamp(dt.date(yr, 1, 1))
        train = data[data["label_date"] < test_start]
        test = data[data["date"].dt.year == yr]
        if len(train) < min_train_rows or len(test) < 100 or train["y"].nunique() < 2:
            continue
        X, y = train[FEATURES].to_numpy(), train["y"].to_numpy()
        Xt = test[FEATURES].to_numpy()
        probs = {}
        for name, make in models.items():
            m = make()
            m.fit(X, y)
            probs[name] = m.predict_proba(Xt)[:, 1]
        probs["momentum_rule"] = test.groupby("date")["mom_12_1"].rank(pct=True).to_numpy()
        probs["base_rate"] = np.full(len(test), y.mean())
        for name, p in probs.items():
            fm = _fold_metrics(test, p)
            fm["year"] = yr
            fm["train_rows"] = len(train)
            fm["purged_after"] = str(test_start.date())
            evals[name].folds.append(fm)
            oos_parts[name].append(test[["date", "symbol", "fwd_excess", "y"]].assign(p=p))
    for name, ev in evals.items():
        if not ev.folds:
            ev.summary = {"status": "insufficient_data"}
            continue
        ev.oos = pd.concat(oos_parts[name], ignore_index=True)
        f = pd.DataFrame(ev.folds)
        p, y = ev.oos["p"].to_numpy(), ev.oos["y"].to_numpy()
        ev.summary = {
            "folds": len(f), "rows": int(f["n"].sum()), "years": [int(x) for x in f["year"]],
            "auc_mean": float(f["auc"].mean()), "auc_std": float(f["auc"].std(ddof=0)),
            "brier_mean": float(f["brier"].mean()),
            "rank_ic_mean": float(f["rank_ic"].mean()),
            "rank_ic_positive_share": float((f["rank_ic"] > 0).mean()),
            "top_decile_excess_mean": float(f["top_decile_excess"].mean()),
            "top_decile_positive_share": float((f["top_decile_excess"] > 0).mean()),
            "ece": ece(np.clip(p, 0, 1), y) if name not in ("momentum_rule",) else None,
            "calibration": calibration_table(np.clip(p, 0, 1), y) if name != "momentum_rule" else [],
        }
    return evals


def promote(name: str, evals: dict[str, Evaluation], rules: dict | None = None,
            point_in_time_universe: bool = False) -> tuple[str, list[str]]:
    r = {**RULES, **(rules or {})}
    s = evals[name].summary
    if s.get("status") == "insufficient_data":
        return "rejected", ["not enough history for walk-forward evaluation"]
    mom, base = evals["momentum_rule"].summary, evals["base_rate"].summary
    fails = []
    if s["rows"] < r["min_rows"] or s["folds"] < r["min_folds"]:
        fails.append(f"only {s['rows']} out-of-sample rows in {s['folds']} folds")
    if not s["auc_mean"] >= r["min_auc"]:
        fails.append(f"mean AUC {s['auc_mean']:.3f} below {r['min_auc']}")
    if mom.get("auc_mean") is not None and not s["auc_mean"] >= mom["auc_mean"] + r["auc_margin_over_momentum"]:
        fails.append(f"AUC {s['auc_mean']:.3f} does not beat the momentum rule ({mom['auc_mean']:.3f}) by "
                     f"{r['auc_margin_over_momentum']}")
    if base.get("brier_mean") is not None and not s["brier_mean"] < base["brier_mean"]:
        fails.append(f"Brier {s['brier_mean']:.4f} not better than the base rate ({base['brier_mean']:.4f})")
    if not (s["rank_ic_mean"] > r["min_rank_ic"] and s["rank_ic_positive_share"] >= r["min_positive_fold_share"]):
        fails.append(f"rank IC {s['rank_ic_mean']:.3f}, positive in {s['rank_ic_positive_share']:.0%} of folds")
    if not s["top_decile_positive_share"] >= r["min_positive_fold_share"]:
        fails.append(f"top decile beat the universe in only {s['top_decile_positive_share']:.0%} of folds")
    if s["ece"] is not None and not s["ece"] <= r["max_ece"]:
        fails.append(f"calibration error {s['ece']:.3f} above {r['max_ece']}")
    if fails:
        return "rejected", fails
    if r["require_point_in_time_universe"] and not point_in_time_universe:
        return "experimental", ["passed every statistical rule, but was validated on today's index members "
                                "only (survivorship bias); not used in recommendations until a point-in-time "
                                "universe is available"]
    return "approved", []


def fit_final(pnl: pd.DataFrame, name: str):
    data = pnl.dropna(subset=["y"])
    m = candidates()[name]()
    m.fit(data[FEATURES].to_numpy(), data["y"].to_numpy())
    return m


def importance(pnl: pd.DataFrame, name: str, model) -> list[dict]:
    """Permutation importance on the latest two years (a description, not a causal claim)."""
    from sklearn.inspection import permutation_importance
    data = pnl.dropna(subset=["y"])
    recent = data[data["date"] >= data["date"].max() - pd.Timedelta(days=730)]
    if len(recent) < 500:
        return []
    res = permutation_importance(model, recent[FEATURES].to_numpy(), recent["y"].to_numpy(), n_repeats=3,
                                 random_state=7, scoring="roc_auc")
    out = [{"feature": f, "importance": round(float(v), 4)} for f, v in zip(FEATURES, res.importances_mean,
                                                                            strict=True)]
    return sorted(out, key=lambda x: -x["importance"])
