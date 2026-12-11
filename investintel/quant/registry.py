"""The model registry: what was trained, how it validated, whether it may be used.

A model is recorded with its metrics, configuration and a status:

    candidate     trained, not yet judged
    approved      passed every promotion rule (quant/promotion.py)
    rejected      failed at least one rule; the reasons are stored
    experimental  kept for research; never used in recommendations

Only an approved model is ever used to produce a prediction for the agents.
If none is approved, predict_for says so, and the quantitative agent abstains.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .. import db, paths


def record(conn: sqlite3.Connection, name: str, horizon_days: int, status: str, metrics: dict, config: dict,
           reasons: list[str], artefact: Path | None = None) -> int:
    return int(conn.execute(
        "INSERT INTO models(name, created_at, horizon_days, status, artefact, metrics_json, config_json, reasons) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (name, db.now_iso(), horizon_days, status, str(artefact) if artefact else None,
         json.dumps(metrics, default=str), json.dumps(config, default=str), "; ".join(reasons))).lastrowid)


def list_models(conn: sqlite3.Connection) -> list[dict]:
    out = []
    for r in conn.execute("SELECT * FROM models ORDER BY id DESC"):
        d = dict(r)
        d["metrics"] = json.loads(d.pop("metrics_json"))
        d["config"] = json.loads(d.pop("config_json"))
        out.append(d)
    return out


def approved(conn: sqlite3.Connection, horizon_days: int | None = None) -> dict | None:
    q = "SELECT * FROM models WHERE status='approved'"
    args: list = []
    if horizon_days:
        q += " AND horizon_days=?"
        args.append(horizon_days)
    r = conn.execute(q + " ORDER BY id DESC LIMIT 1", args).fetchone()
    if not r:
        return None
    d = dict(r)
    d["metrics"] = json.loads(d.pop("metrics_json"))
    d["config"] = json.loads(d.pop("config_json"))
    return d


def predict_for(conn: sqlite3.Connection, store, symbol: str) -> dict:
    m = approved(conn)
    if m is None:
        n = conn.execute("SELECT COUNT(*) FROM models").fetchone()[0]
        return {"status": "no_approved_model",
                "reason": (f"{n} model(s) trained, none passed the promotion rules" if n
                           else "no model has been trained; run 'iii models train'")}
    art = Path(m["artefact"] or "")
    if not art.exists() or paths.inside_repo(art):
        return {"status": "unavailable", "reason": f"artefact for approved model {m['id']} is missing"}
    import joblib

    from . import features
    model = joblib.load(art)
    row = features.latest_row(store, symbol, m["config"])
    if row is None:
        return {"status": "unavailable", "reason": "not enough price history to build the model's features"}
    p = float(model.predict_proba(row)[0, 1])
    return {"status": "ok", "model_id": m["id"], "model": m["name"], "horizon_days": m["horizon_days"],
            "probability_outperform": p, "validation": m["metrics"].get("summary", {}),
            "note": "probability that the stock beats NIFTY 50 over the horizon, from an out-of-sample validated "
                    "model; calibration and limits are in the model report"}
