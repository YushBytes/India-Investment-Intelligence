"""Transaction charges and capital gains tax, from a dated, editable schedule.

The schedule (investintel/data/cost_schedule.json) records the date it was
verified, its sources and its caveats. The owner can replace it in settings
without touching code, and every estimate this module returns carries the
schedule's verification date so a stale schedule is visible.

These are estimates for planning. The contract note is the authority.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from .. import db

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "data" / "cost_schedule.json"


@dataclass
class Schedule:
    raw: dict

    @property
    def verified_on(self) -> str:
        return self.raw.get("verified_on", "unknown")

    def p(self, key: str) -> float:
        return float(self.raw[key]) / 100.0


def load(conn: sqlite3.Connection | None = None) -> Schedule:
    if conn is not None:
        override = db.get_setting(conn, "cost_schedule")
        if override:
            return Schedule(override)
    return Schedule(json.loads(DEFAULT_PATH.read_text(encoding="utf-8")))


def _brokerage(s: Schedule, value: float) -> float:
    b = value * s.p("brokerage_pct")
    return min(max(b, float(s.raw["brokerage_min_inr"])), float(s.raw["brokerage_max_inr"]))


def charges(s: Schedule, side: str, value: float, exchange: str = "NSE") -> dict:
    """Charges on one order of `value` rupees. side is BUY or SELL."""
    if value <= 0:
        return {"total": 0.0, "value": 0.0}
    side = side.upper()
    brok = _brokerage(s, value)
    stt = value * s.p("stt_buy_pct" if side == "BUY" else "stt_sell_pct")
    stamp = value * s.p("stamp_duty_buy_pct") if side == "BUY" else 0.0
    exch = value * float(s.raw["exchange_txn_pct"].get(exchange, s.raw["exchange_txn_pct"]["NSE"])) / 100.0
    sebi = value * s.p("sebi_fee_pct")
    ipft = value * s.p("ipft_pct")
    dp = float(s.raw["dp_charge_per_sell_inr"]) if side == "SELL" else 0.0
    gst = (brok + exch + sebi + ipft + dp) * s.p("gst_pct")
    parts = {"brokerage": brok, "stt": stt, "stamp_duty": stamp, "exchange": exch, "sebi": sebi, "ipft": ipft,
             "dp": dp, "gst": gst}
    total = sum(parts.values())
    return {"side": side, "value": round(value, 2), **{k: round(v, 2) for k, v in parts.items()},
            "total": round(total, 2), "pct_of_value": round(total / value * 100, 4),
            "schedule_verified_on": s.verified_on}


def capital_gains_tax(s: Schedule, lots: list[dict], ltcg_already_realised_this_fy: float = 0.0) -> dict:
    """Estimate tax on realised lots: [{'gain': .., 'holding_days': ..}].

    Short-term and long-term gains are netted within their own buckets (a
    simplification: Indian set-off rules also allow short-term losses against
    long-term gains, applied here; long-term losses only offset long-term
    gains). Surcharge is not modelled; cess is.
    """
    t = s.raw["tax"]
    stg = sum(x["gain"] for x in lots if x["holding_days"] <= t["long_term_after_days"])
    ltg = sum(x["gain"] for x in lots if x["holding_days"] > t["long_term_after_days"])
    if stg < 0 and ltg > 0:  # short-term losses may be set off against long-term gains
        offset = min(-stg, ltg)
        stg += offset
        ltg -= offset
    exemption_left = max(float(t["ltcg_annual_exemption_inr"]) - max(ltcg_already_realised_this_fy, 0.0), 0.0)
    taxable_lt = max(ltg - exemption_left, 0.0)
    cess = 1 + t["cess_pct"] / 100
    st_tax = max(stg, 0.0) * t["stcg_pct"] / 100 * cess
    lt_tax = taxable_lt * t["ltcg_pct"] / 100 * cess
    return {"short_term_gain": round(stg, 2), "long_term_gain": round(ltg, 2),
            "ltcg_exemption_applied": round(min(max(ltg, 0.0), exemption_left), 2),
            "estimated_tax": round(st_tax + lt_tax, 2), "stcg_tax": round(st_tax, 2), "ltcg_tax": round(lt_tax, 2),
            "assumptions": f"STCG {t['stcg_pct']}%, LTCG {t['ltcg_pct']}% above Rs {t['ltcg_annual_exemption_inr']:,} "
                           f"a year, {t['cess_pct']}% cess, no surcharge; schedule verified {s.verified_on}",
            "note": "an estimate for planning, not tax advice"}
