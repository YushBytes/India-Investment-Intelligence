"""Screening strategies: factor weights plus hard filters.

A strategy is a weighting over factor percentiles and a few hard filters.
The weights below are interpretable defaults chosen so each strategy means
what its name says. They are NOT fitted or optimised, and nothing here
claims they are; the quantitative layer (phase 13) evaluates price-based
factors historically and reports what it finds. Weights are configurable.

Factors (each a percentile rank, 0 to 100, within the analysed set):

    quality      fundamentals quality scorecard
    growth       fundamentals growth scorecard
    value        mean percentile of the family-relative value measures
    momentum     12-1 month momentum and 6-month return versus NIFTY 50
    trend        technical condition count
    low_vol      inverse 60-day volatility
    dividend     dividend yield
    accel        earnings acceleration / latest quarterly profit growth
    recovery     improvement from a depressed level (for turnaround)
"""

from __future__ import annotations

from dataclasses import dataclass, field

FACTORS = ("quality", "growth", "value", "momentum", "trend", "low_vol", "dividend", "accel", "recovery")


@dataclass(frozen=True)
class Strategy:
    name: str
    description: str
    weights: dict[str, float]
    filters: dict[str, float] = field(default_factory=dict)
    min_weight_coverage: float = 0.6
    allow_loss_makers: bool = False

    def normalised(self) -> dict[str, float]:
        tot = sum(self.weights.values())
        return {k: v / tot for k, v in self.weights.items() if v > 0}

    def to_dict(self) -> dict:
        return {"name": self.name, "description": self.description, "weights": self.normalised(),
                "filters": dict(self.filters), "min_weight_coverage": self.min_weight_coverage,
                "weights_basis": "interpretable defaults, not fitted to returns; configurable"}


STRATEGIES: dict[str, Strategy] = {s.name: s for s in [
    Strategy("quality", "High return on capital, clean balance sheet, good cash conversion",
             {"quality": 0.6, "growth": 0.15, "value": 0.1, "trend": 0.15}, {"min_quality": 60}),
    Strategy("value", "Cheap relative to sector peers and to modelled value, with acceptable quality",
             {"value": 0.6, "quality": 0.25, "trend": 0.15}, {"min_quality": 40}),
    Strategy("growth", "Sustained revenue and earnings growth",
             {"growth": 0.55, "quality": 0.2, "momentum": 0.15, "trend": 0.1}, {"min_growth": 50}),
    Strategy("garp", "Growth at a reasonable price",
             {"growth": 0.4, "value": 0.35, "quality": 0.15, "trend": 0.1}, {"min_growth": 40}),
    Strategy("momentum", "Strong 12-1 month momentum and relative strength, in an established uptrend",
             {"momentum": 0.6, "trend": 0.3, "quality": 0.1}, {"require_uptrend": 1}),
    Strategy("qarp", "Quality at a reasonable price",
             {"quality": 0.45, "value": 0.3, "growth": 0.1, "trend": 0.15}, {"min_quality": 55}),
    Strategy("dividend", "Sustainable dividend yield from profitable companies",
             {"dividend": 0.5, "quality": 0.3, "low_vol": 0.2}, {"min_quality": 45, "min_dividend_yield": 1.5}),
    Strategy("turnaround", "Improving earnings from a depressed base, price recovering",
             {"recovery": 0.5, "accel": 0.3, "trend": 0.2}, {}, allow_loss_makers=True),
    Strategy("earnings_acceleration", "Accelerating quarterly profit growth",
             {"accel": 0.55, "growth": 0.2, "trend": 0.25}, {}),
    Strategy("low_volatility", "Lower price volatility with acceptable quality",
             {"low_vol": 0.6, "quality": 0.3, "value": 0.1}, {"min_quality": 45}),
    Strategy("sector_rotation", "Stocks in sectors with the strongest relative momentum",
             {"momentum": 0.5, "trend": 0.3, "quality": 0.2}, {"sector_momentum_top_n": 5}),
    Strategy("long_term_accumulation", "Durable quality and growth for staged long-term buying",
             {"quality": 0.4, "growth": 0.25, "value": 0.25, "low_vol": 0.1}, {"min_quality": 55}),
]}


def get(name: str, overrides: dict[str, float] | None = None) -> Strategy:
    if name not in STRATEGIES:
        raise KeyError(f"unknown strategy {name!r}; choose from {sorted(STRATEGIES)}")
    s = STRATEGIES[name]
    if overrides:
        bad = set(overrides) - set(FACTORS)
        if bad:
            raise KeyError(f"unknown factors {sorted(bad)}")
        w = dict(s.weights)
        w.update(overrides)
        s = Strategy(s.name + "*", s.description + " (custom weights)", w, s.filters, s.min_weight_coverage,
                     s.allow_loss_makers)
    return s
