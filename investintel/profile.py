"""The investment profile: preferences and limits, validated, stored privately.

Defaults describe a moderate, long-term delivery investor. Every field is
configurable through the CLI or the dashboard, and the profile is stored in
the private database, never in the repository.

Some things are not preferences. Automatic execution, intraday trading,
futures and options, margin, MTF and leverage are refused by the schema
itself: setting any of them true is a validation error, not a warning, so
no configuration path can turn them on (ADR-10).
"""

from __future__ import annotations

import sqlite3
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from . import db

PROHIBITED = ("auto_execute", "allow_intraday", "allow_fno", "allow_margin", "allow_mtf", "allow_leverage",
              "allow_short_selling")

STRATEGIES = ("quality", "value", "growth", "garp", "momentum", "qarp", "dividend", "turnaround",
              "earnings_acceleration", "low_volatility", "sector_rotation", "long_term_accumulation")


class InvestmentProfile(BaseModel):
    name: str = "default"
    risk_tolerance: Literal["conservative", "moderate", "aggressive"] = "moderate"
    horizon_years: float = Field(3.0, ge=0.5, le=30)
    instruments: list[Literal["equity", "etf"]] = ["equity", "etf"]

    # allocation limits
    max_position_pct: float = Field(10.0, gt=0, le=100)
    max_sector_pct: float = Field(30.0, gt=0, le=100)
    cash_reserve_pct: float = Field(5.0, ge=0, le=100)
    max_positions: int = Field(15, ge=1, le=100)
    min_order_value_inr: float = Field(1000.0, ge=0)
    max_single_purchase_pct_of_cash: float = Field(50.0, gt=0, le=100)
    staged_tranches: int = Field(3, ge=1, le=12)

    # screening
    universe: str = "nifty500"
    strategies: list[str] = ["qarp", "long_term_accumulation"]
    min_price_inr: float = Field(20.0, ge=0)
    min_avg_turnover_cr: float = Field(2.0, ge=0)
    min_market_cap_cr: float = Field(1000.0, ge=0)
    max_pe: float = Field(80.0, gt=0)
    max_debt_to_equity: float = Field(2.0, gt=0)
    max_promoter_pledge_pct: float = Field(20.0, ge=0, le=100)
    watchlist: list[str] = []
    benchmark: str = "NIFTYBEES.NS"

    # assumptions used by valuation and risk; stated as assumptions
    risk_free_rate: float = Field(0.07, ge=0, le=0.2)
    equity_risk_premium: float = Field(0.055, ge=0, le=0.2)

    # data refresh
    price_max_age_days: int = Field(1, ge=0)
    fundamentals_max_age_days: int = Field(7, ge=0)

    # optional narrative model; never required, never decides
    llm_provider: Literal["none", "anthropic"] = "none"
    llm_model: str = "claude-sonnet-5-5"

    # prohibited: present so a request to enable them fails loudly
    auto_execute: bool = False
    allow_intraday: bool = False
    allow_fno: bool = False
    allow_margin: bool = False
    allow_mtf: bool = False
    allow_leverage: bool = False
    allow_short_selling: bool = False

    model_config = {"extra": "forbid"}

    @field_validator(*PROHIBITED)
    @classmethod
    def _never(cls, v: bool, info):  # noqa: N805
        if v:
            raise ValueError(f"{info.field_name} is prohibited by design: this system is research only and "
                             "never trades, uses leverage, derivatives or intraday positions")
        return v

    @field_validator("strategies")
    @classmethod
    def _known(cls, v: list[str]) -> list[str]:
        bad = [s for s in v if s not in STRATEGIES]
        if bad:
            raise ValueError(f"unknown strategies {bad}; choose from {STRATEGIES}")
        return v

    @model_validator(mode="after")
    def _coherent(self):
        if self.max_position_pct > self.max_sector_pct:
            raise ValueError("max_position_pct cannot exceed max_sector_pct")
        if self.cash_reserve_pct + self.max_position_pct > 100:
            raise ValueError("cash reserve plus one maximum position exceeds 100%")
        return self


def load(conn: sqlite3.Connection) -> InvestmentProfile:
    raw = db.get_setting(conn, "profile")
    return InvestmentProfile(**raw) if raw else InvestmentProfile()


def save(conn: sqlite3.Connection, profile: InvestmentProfile) -> None:
    db.put_setting(conn, "profile", profile.model_dump())


def update(conn: sqlite3.Connection, **changes) -> InvestmentProfile:
    current = load(conn).model_dump()
    current.update(changes)
    p = InvestmentProfile(**current)
    save(conn, p)
    return p
