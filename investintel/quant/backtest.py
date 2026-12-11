"""Historical portfolio replay with execution a person could actually have had.

    signal      computed at a month-end close from data up to that close
    execution   at the NEXT session's open, plus slippage, never at the
                signal's own close
    sizing      whole shares, from cash actually held; sells settle before
                buys in the same rebalance only because both happen at the
                same open in this model (T+1 makes real sale cash arrive a
                day later; with monthly rebalancing the difference is small
                and is stated as an approximation)
    costs       the same dated charge schedule the planner uses, per order
    liquidity   an order is capped at a share of the stock's 20-day average
                traded value
    prices      adjusted opens and closes, so dividends are approximately
                reinvested

Strategies are score functions: given the history up to a date, return a
score per symbol; the top N are held equal-weight. Baselines: NIFTY 50
(index level, no costs), equal-weight universe, momentum, low volatility,
and a monthly SIP into the benchmark.

Biases that remain and are printed with every result: survivorship (today's
constituents), and no historical index membership.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import numpy as np
import pandas as pd

from ..risk import costs as cs
from .features import month_ends

ScoreFn = Callable[[pd.DataFrame, pd.Timestamp], pd.Series]

BIASES = ["survivorship: universe is today's constituents; delisted and dropped stocks are missing",
          "no historical index membership is available",
          "adjusted prices approximate dividend reinvestment",
          "sale proceeds are treated as available at the same open (real settlement is T+1)"]


def momentum_score(close: pd.DataFrame, d: pd.Timestamp) -> pd.Series:
    h = close.loc[:d]
    if len(h) < 253:
        return pd.Series(dtype=float)
    return (h.iloc[-22] / h.iloc[-253] - 1).dropna()


def low_vol_score(close: pd.DataFrame, d: pd.Timestamp) -> pd.Series:
    h = close.loc[:d].iloc[-61:]
    if len(h) < 61:
        return pd.Series(dtype=float)
    return -np.log(h / h.shift(1)).std().dropna()


def equal_weight_score(close: pd.DataFrame, d: pd.Timestamp) -> pd.Series:
    row = close.loc[:d].iloc[-1]
    return row.dropna() * 0 + 1


def prob_score(oos: pd.DataFrame) -> ScoreFn:
    """Use out-of-sample model probabilities recorded at each decision date."""
    by_date = {d: g.set_index("symbol")["p"] for d, g in oos.groupby("date")}

    def fn(close: pd.DataFrame, d: pd.Timestamp) -> pd.Series:
        return by_date.get(d, pd.Series(dtype=float))
    return fn


@dataclass
class Result:
    name: str
    equity: pd.Series
    trades: int = 0
    costs_paid: float = 0.0
    turnover: float = 0.0
    skipped_liquidity: int = 0
    notes: list[str] = field(default_factory=list)

    def stats(self, rf: float = 0.07) -> dict:
        e = self.equity.dropna()
        if len(e) < 30:
            return {"name": self.name, "status": "insufficient_data"}
        yrs = (e.index[-1] - e.index[0]).days / 365.25
        r = e.pct_change().dropna()
        cagr = (e.iloc[-1] / e.iloc[0]) ** (1 / yrs) - 1 if yrs > 0 else float("nan")
        vol = r.std() * np.sqrt(252)
        dd = float((e / e.cummax() - 1).min())
        yearly = e.resample("YE").last().pct_change().dropna()
        return {"name": self.name, "start": str(e.index[0].date()), "end": str(e.index[-1].date()),
                "years": round(yrs, 2), "cagr": round(float(cagr), 4), "volatility": round(float(vol), 4),
                "sharpe": round(float((cagr - rf) / vol), 3) if vol else None,
                "max_drawdown": round(dd, 4), "calmar": round(float(cagr / abs(dd)), 3) if dd else None,
                "final_value": round(float(e.iloc[-1]), 2), "trades": int(self.trades),
                "costs_paid": round(float(self.costs_paid), 2),
                "annual_turnover": round(float(self.turnover / yrs), 3) if yrs > 0 else None,
                "orders_capped_by_liquidity": self.skipped_liquidity,
                "yearly_returns": {str(k.year): round(float(v), 4) for k, v in yearly.items()},
                "notes": self.notes}


def run(name: str, score: ScoreFn, close: pd.DataFrame, open_: pd.DataFrame, volume: pd.DataFrame,
        start: pd.Timestamp, top_n: int = 15, capital: float = 1_000_000.0, slippage_bps: float = 10.0,
        liquidity_share: float = 0.05, schedule: cs.Schedule | None = None) -> Result:
    sched = schedule or cs.load()
    close, open_ = close.sort_index(), open_.reindex(close.index)
    # yesterday's close and liquidity, precomputed: a rebalance at today's open
    # can only know them, not today's
    adv_prev = (close * volume.reindex(close.index)).rolling(20, min_periods=10).mean().shift(1)
    # value holdings at the last known price: a missing bar is not a stock worth zero
    mark = close.ffill()
    prev_close = mark.shift(1)
    idx = close.index
    dates = [d for d in month_ends(idx) if d >= start]
    cash, shares = capital, pd.Series(0.0, index=close.columns)
    equity = pd.Series(np.nan, index=idx)
    res = Result(name, equity)
    slip = slippage_bps / 10000.0
    targets: dict[pd.Timestamp, pd.Series] = {}
    for d in dates:
        s = score(close, d)
        s = s[s.index.isin(close.columns)].dropna()
        live = close.loc[d, s.index].notna()
        s = s[live[live].index]
        pos = idx.get_loc(d)
        if pos + 1 < len(idx):
            targets[idx[pos + 1]] = s.sort_values(ascending=False).head(top_n)
    for t in idx[idx >= start]:
        if t in targets:
            pick = targets[t]
            px = open_.loc[t]
            value = cash + float((shares * prev_close.loc[t].fillna(0)).sum())
            want = pd.Series(0.0, index=close.columns)
            if len(pick):
                want[pick.index] = value / len(pick)
            # sells first
            for sym in shares.index[shares > 0]:
                p = px.get(sym)
                if p is None or np.isnan(p):
                    continue
                target_sh = np.floor(want[sym] / (p * (1 + slip))) if want[sym] > 0 else 0.0
                sell = shares[sym] - target_sh
                if sell > 0:
                    fill = p * (1 - slip)
                    v = sell * fill
                    ch = cs.charges(sched, "SELL", v)["total"]
                    cash += v - ch
                    shares[sym] -= sell
                    res.trades += 1
                    res.costs_paid += ch
                    res.turnover += v / max(value, 1)
            for sym in pick.index:
                p = px.get(sym)
                if p is None or np.isnan(p) or p <= 0:
                    continue
                fill = p * (1 + slip)
                gap = want[sym] - shares[sym] * fill
                cap = liquidity_share * adv_prev.at[t, sym]
                if cap == cap and cap > 0 and gap > cap:
                    gap = cap
                    res.skipped_liquidity += 1
                q = np.floor(min(gap, cash) / fill)
                while q > 0 and q * fill + cs.charges(sched, "BUY", q * fill)["total"] > cash:
                    q -= 1
                if q > 0:
                    v = q * fill
                    ch = cs.charges(sched, "BUY", v)["total"]
                    cash -= v + ch
                    shares[sym] += q
                    res.trades += 1
                    res.costs_paid += ch
                    res.turnover += v / max(value, 1)
        equity[t] = cash + float((shares * mark.loc[t].fillna(0)).sum())
    res.equity = equity.loc[equity.index >= start]
    res.notes = list(BIASES)
    return res


def index_curve(bench: pd.Series, start: pd.Timestamp, capital: float = 1_000_000.0) -> Result:
    b = bench.loc[bench.index >= start].dropna()
    return Result("NIFTY 50 index (no costs, not investable directly)", b / b.iloc[0] * capital,
                  notes=["index level, no costs; an ETF tracking it would trail slightly"])


def sip(name: str, price: pd.Series, start: pd.Timestamp, monthly: float = 10_000.0,
        schedule: cs.Schedule | None = None) -> dict:
    """A monthly SIP into one instrument, whole units, charges included; reports XIRR."""
    from ..portfolio.analytics import xirr
    sched = schedule or cs.load()
    p = price.loc[price.index >= start].dropna()
    units, cash, flows = 0.0, 0.0, []
    for d in month_ends(p.index):
        cash += monthly
        flows.append((d.date(), -monthly))
        px = float(p.loc[d])
        q = np.floor(cash / px)
        while q > 0 and q * px + cs.charges(sched, "BUY", q * px)["total"] > cash:
            q -= 1
        if q > 0:
            cash -= q * px + cs.charges(sched, "BUY", q * px)["total"]
            units += q
    final = units * float(p.iloc[-1]) + cash
    flows.append((p.index[-1].date(), final))
    invested = -sum(a for _, a in flows[:-1])
    return {"name": name, "monthly": monthly, "months": len(flows) - 1, "invested": round(invested, 2),
            "final_value": round(final, 2), "xirr": (round(x, 4) if (x := xirr(flows)) is not None else None)}
