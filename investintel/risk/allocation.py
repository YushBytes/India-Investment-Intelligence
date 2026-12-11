"""Capital allocation: target weights, then whole-share purchase plans.

Weighting schemes, none of which needs a forecast of returns:

    equal          1/N
    inverse_vol    weight proportional to 1 / volatility
    risk_parity    equal risk contribution (solved numerically)
    min_variance   lowest variance under the position caps (SLSQP)

Expected returns are deliberately not an input: small-sample mean
estimates are the least reliable number in finance, and an optimiser fed
with them concentrates into its estimation error.

The purchase planner turns weights into an order list a person can place:
whole shares only, charges included, a cash reserve kept, the position and
sector limits respected, no order below the minimum practical size, and a
staged first tranche when the profile asks for staged investing. The plan
spends only confirmed, settled cash. Pending sale proceeds are reported and
never spent.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from . import costs as cs


def equal(symbols: list[str]) -> dict[str, float]:
    return {s: 1 / len(symbols) for s in symbols} if symbols else {}


def inverse_vol(cov: pd.DataFrame) -> dict[str, float]:
    iv = 1 / np.sqrt(np.diag(cov.to_numpy()))
    return dict(zip(cov.index, iv / iv.sum(), strict=True))


def _capped(n: int, cap: float):
    return [(0.0, min(cap, 1.0))] * n


def risk_parity(cov: pd.DataFrame, cap: float = 1.0) -> dict[str, float]:
    from scipy.optimize import minimize
    S = cov.to_numpy()
    n = len(S)

    def obj(w):
        pv = w @ S @ w
        rc = w * (S @ w) / pv
        return float(((rc - 1 / n) ** 2).sum())

    res = minimize(obj, np.full(n, 1 / n), bounds=_capped(n, cap), method="SLSQP",
                   constraints=[{"type": "eq", "fun": lambda w: w.sum() - 1}], options={"ftol": 1e-12})
    w = np.clip(res.x, 0, None)
    return dict(zip(cov.index, w / w.sum(), strict=True))


def min_variance(cov: pd.DataFrame, cap: float = 1.0) -> dict[str, float]:
    from scipy.optimize import minimize
    S = cov.to_numpy()
    n = len(S)
    if cap * n < 1:
        raise ValueError(f"a {cap:.0%} cap cannot hold {n} names fully invested")
    res = minimize(lambda w: float(w @ S @ w), np.full(n, 1 / n), bounds=_capped(n, cap), method="SLSQP",
                   constraints=[{"type": "eq", "fun": lambda w: w.sum() - 1}], options={"ftol": 1e-14})
    w = np.clip(res.x, 0, None)
    return dict(zip(cov.index, w / w.sum(), strict=True))


@dataclass
class Order:
    symbol: str
    side: str
    quantity: int
    price: float
    value: float
    charges: float
    reason: str
    max_price: float | None = None
    entry_zone: list[float] | None = None

    def to_dict(self) -> dict:
        return {k: (round(v, 2) if isinstance(v, float) else v) for k, v in self.__dict__.items()}


@dataclass
class Plan:
    available_cash: float
    reserve: float
    budget: float
    orders: list[Order] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
    pending_settlement: float = 0.0
    notes: list[str] = field(default_factory=list)
    resulting_weights_pct: dict[str, float] = field(default_factory=dict)
    resulting_sector_pct: dict[str, float] = field(default_factory=dict)

    @property
    def spend(self) -> float:
        return sum(o.value + o.charges for o in self.orders if o.side == "BUY")

    def to_dict(self) -> dict:
        charges = sum(o.charges for o in self.orders)
        return {"available_cash": round(self.available_cash, 2), "cash_reserve_kept": round(self.reserve, 2),
                "budget": round(self.budget, 2),
                "proposed_investment": round(sum(o.value for o in self.orders if o.side == "BUY"), 2),
                "estimated_charges": round(charges, 2), "total_outlay": round(self.spend, 2),
                "remaining_cash": round(self.available_cash - self.spend, 2),
                "pending_settlement_not_used": round(self.pending_settlement, 2),
                "orders": [o.to_dict() for o in self.orders], "skipped": self.skipped,
                "resulting_weights_pct": self.resulting_weights_pct,
                "resulting_sector_pct": self.resulting_sector_pct, "notes": self.notes}


def plan_purchases(available_cash: float, targets: dict[str, float], prices: dict[str, float],
                   holdings_value: dict[str, float], sectors: dict[str, str], profile,
                   schedule: cs.Schedule | None = None, pending_settlement: float = 0.0,
                   max_prices: dict[str, float] | None = None, entry_zones: dict[str, list[float]] | None = None,
                   reasons: dict[str, str] | None = None, staged: bool = True) -> Plan:
    """Whole-share orders toward target weights of the total portfolio.

    targets: {symbol: target weight 0..1 of the whole portfolio after buying}.
    """
    sched = schedule or cs.load()
    reasons = reasons or {}
    invested = sum(holdings_value.values())
    total = invested + available_cash
    reserve = total * profile.cash_reserve_pct / 100
    budget = max(available_cash - reserve, 0.0)
    plan = Plan(available_cash, min(reserve, available_cash), budget, pending_settlement=pending_settlement)
    if pending_settlement:
        plan.notes.append(f"Rs {pending_settlement:,.2f} of sale proceeds is unsettled and is not spent in this plan")
    if budget <= 0:
        plan.notes.append("no budget after the cash reserve; nothing to buy")
        return plan
    cap = profile.max_position_pct / 100
    sector_cap = profile.max_sector_pct / 100
    tranche = 1.0 / profile.staged_tranches if staged and profile.staged_tranches > 1 else 1.0
    if tranche < 1:
        plan.notes.append(f"staged investing: this plan buys tranche 1 of {profile.staged_tranches} of each gap")
    sector_val: dict[str, float] = {}
    for s, v in holdings_value.items():
        sector_val[sectors.get(s, "unknown")] = sector_val.get(sectors.get(s, "unknown"), 0) + v
    for sec_name, v in sector_val.items():
        if v > sector_cap * total:
            plan.notes.append(f"{sec_name} is already above the {profile.max_sector_pct:.0f}% sector limit "
                              f"({v / total:.1%}); no further purchases there")
    remaining = budget
    per_order_cap = available_cash * profile.max_single_purchase_pct_of_cash / 100
    for sym, tw in sorted(targets.items(), key=lambda kv: -kv[1]):
        px = prices.get(sym)
        if not px or px <= 0:
            plan.skipped.append({"symbol": sym, "reason": "no current price"})
            continue
        mx = (max_prices or {}).get(sym)
        if mx is not None and px > mx:
            plan.skipped.append({"symbol": sym, "reason": f"price {px:.2f} is above the maximum acceptable {mx:.2f}; wait"})
            continue
        tw = min(tw, cap)
        have = holdings_value.get(sym, 0.0)
        gap = max(tw * total - have, 0.0) * tranche
        sec = sectors.get(sym, "unknown")
        sec_room = max(sector_cap * total - sector_val.get(sec, 0.0), 0.0)
        want = min(gap, sec_room, remaining, per_order_cap)
        qty = int(want // px)
        while qty > 0:
            ch = cs.charges(sched, "BUY", qty * px)["total"]
            if qty * px + ch <= remaining + 1e-9:
                break
            qty -= 1
        if qty <= 0:
            why = ("sector limit reached" if sec_room < px else "position already at target" if gap < px
                   else "one share costs more than the remaining budget")
            plan.skipped.append({"symbol": sym, "reason": why})
            continue
        value = qty * px
        if value < profile.min_order_value_inr:
            plan.skipped.append({"symbol": sym, "reason": f"order Rs {value:,.0f} below the Rs "
                                                          f"{profile.min_order_value_inr:,.0f} minimum"})
            continue
        ch = cs.charges(sched, "BUY", value)
        plan.orders.append(Order(sym, "BUY", qty, px, value, ch["total"], reasons.get(sym, ""), mx,
                                 (entry_zones or {}).get(sym)))
        remaining -= value + ch["total"]
        holdings_value = {**holdings_value, sym: have + value}
        sector_val[sec] = sector_val.get(sec, 0) + value
    if plan.spend > available_cash + 1e-6:  # an invariant, checked even under python -O
        raise RuntimeError("a plan must never spend more than the available cash")
    new_total = sum(holdings_value.values()) + (available_cash - plan.spend)
    plan.resulting_weights_pct = {s: round(v / new_total * 100, 2) for s, v in
                                  sorted(holdings_value.items(), key=lambda kv: -kv[1]) if v}
    plan.resulting_weights_pct["CASH"] = round((available_cash - plan.spend) / new_total * 100, 2)
    plan.resulting_sector_pct = {k: round(v / new_total * 100, 2) for k, v in
                                 sorted(sector_val.items(), key=lambda kv: -kv[1]) if v}
    return plan


def rebalance_trims(holdings: list[dict], profile, schedule: cs.Schedule | None = None,
                    sectors: dict[str, str] | None = None) -> list[dict]:
    """Sales that would bring an over-limit position back to the cap.

    Proceeds are estimated after charges and marked as settling T+1, so no
    purchase plan can spend them today.
    """
    sched = schedule or cs.load()
    total = sum(h["market_value"] or 0 for h in holdings)
    cap = profile.max_position_pct / 100
    out = []
    for h in holdings:
        if not h.get("market_value") or not h.get("price"):
            continue
        w = h["market_value"] / total if total else 0
        if w > cap * 1.1:   # a 10% band avoids trading on small drift
            excess = h["market_value"] - cap * total
            qty = math.ceil(excess / h["price"])
            qty = min(qty, int(h["quantity"]))
            value = qty * h["price"]
            ch = cs.charges(sched, "SELL", value)
            out.append({"symbol": h["symbol"], "quantity": qty, "current_weight_pct": round(w * 100, 2),
                        "target_weight_pct": profile.max_position_pct, "estimated_proceeds": round(value - ch["total"], 2),
                        "charges": ch["total"], "settlement": "T+1; not available for purchases today",
                        "reason": f"position {w:.1%} exceeds the {profile.max_position_pct:.0f}% limit"})
    return out
