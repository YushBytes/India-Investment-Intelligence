"""Structured output contracts, exported as JSON Schema to research/schemas/.

The agent definitions in .claude/agents/ refer to these files. The tests
check the exported files match these models, so the contract an agent reads
is the contract the code enforces.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from .. import paths
from . import evidence as ev
from . import gates as gt

OUT_DIR = paths.REPO_ROOT / "research" / "schemas"


class SymbolFinding(BaseModel):
    """One instrument's result from a per-symbol agent. Verdict fields depend on the agent."""
    symbol: str
    conclusion: str = ""   # market- and macro-level findings carry their conclusion at the top level
    quality_verdict: Literal["strong", "adequate", "weak", "insufficient_data"] | None = None
    valuation_verdict: Literal["attractive", "fair", "expensive", "insufficient_data"] | None = None
    max_acceptable_price: float | None = None
    base_value_per_share: float | None = None
    entry_verdict: Literal["attractive", "acceptable", "extended", "unfavourable", "insufficient_data"] | None = None
    entry_low: float | None = None
    entry_high: float | None = None
    invalidation_price: float | None = None
    material_negative_unresolved: bool | None = None
    decision: Literal["BUY", "ACCUMULATE", "HOLD", "WAIT", "REDUCE", "SELL", "AVOID"] | None = None
    evidence_ids: list[str] = []
    concerns: list[str] = []
    model_config = {"extra": "allow"}


class Review(BaseModel):
    symbol: str
    verdict: Literal["approve", "approve_with_conditions", "reject"]
    challenges: list[str] = []
    unresolved: list[str] = []
    independent_checks: list[str] = Field(default_factory=list, description="what the reviewer re-checked itself")
    model_config = {"extra": "allow"}


class AgentOutput(BaseModel):
    agent: str
    run_id: int
    status: Literal["completed", "partial", "failed"]
    conclusion: str
    evidence_quality: Literal["high", "medium", "low", "insufficient"]
    as_of: str = Field(description="IST timestamp of the analysis")
    findings: list[SymbolFinding] = []
    reviews: list[Review] = []
    evidence_ids: list[str] = []
    tools_used: list[str] = Field(default_factory=list, description="exact commands and tools actually run")
    sources_opened: list[str] = Field(default_factory=list, description="URLs actually opened, never guessed")
    disagreements: list[str] = []
    limitations: list[str] = []
    model_config = {"extra": "allow"}


def all_schemas() -> dict[str, dict]:
    return {"evidence_record.schema.json": ev.schema(),
            "recommendation_submission.schema.json": gt.schema(),
            "agent_output.schema.json": AgentOutput.model_json_schema()}


def export(out_dir: Path = OUT_DIR) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name, sch in all_schemas().items():
        p = out_dir / name
        p.write_text(json.dumps(sch, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        written.append(p)
    return written


def validate_output(data: dict) -> list[str]:
    """Problems with an agent's output; empty when it matches the contract."""
    try:
        AgentOutput(**data)
        return []
    except ValueError as exc:
        return [str(exc)[:1500]]
