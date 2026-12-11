"""The agent contract: evidence in, a structured finding out, failures contained.

An agent here is a deterministic program with one responsibility (ADR-06).
It reads a ResearchContext through named tools, and returns a Finding:

    status       executed | abstained | failed | skipped
    stance       positive | negative | neutral | not_applicable
    score        0 to 100 where the agent has a defensible measure, else None
    conclusion   one sentence
    evidence     claims, each with its value, source, date and kind
                 (reported, calculated, assumption, observation)
    concerns     what argues against the stance
    tools_used   recorded by the context, not declared by the agent

Every number in a finding comes from a tested engine. An agent that lacks
the evidence its responsibility requires abstains, saying what is missing;
it never fills the gap. An exception becomes a failed finding with the
error recorded, and the other agents carry on.
"""

from __future__ import annotations

import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import asdict, dataclass, field
from typing import Any

EXECUTED, ABSTAINED, FAILED, SKIPPED = "executed", "abstained", "failed", "skipped"
POSITIVE, NEGATIVE, NEUTRAL, NA = "positive", "negative", "neutral", "not_applicable"
KINDS = ("reported", "calculated", "assumption", "observation", "model")


@dataclass
class Evidence:
    claim: str
    value: Any = None
    source: str = ""
    as_of: str | None = None
    kind: str = "calculated"

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f"evidence kind {self.kind!r} not in {KINDS}")


@dataclass
class Finding:
    agent: str
    subject: str
    status: str = EXECUTED
    stance: str = NA
    score: float | None = None
    conclusion: str = ""
    evidence: list[Evidence] = field(default_factory=list)
    concerns: list[str] = field(default_factory=list)
    data_quality: str = "unknown"
    limitations: list[str] = field(default_factory=list)
    tools_used: list[str] = field(default_factory=list)
    detail: dict = field(default_factory=dict)
    duration_ms: int = 0
    attempts: int = 1
    error: str = ""

    def add(self, claim: str, value: Any = None, source: str = "", as_of: str | None = None,
            kind: str = "calculated") -> None:
        self.evidence.append(Evidence(claim, value, source, as_of, kind))

    def abstain(self, why: str) -> "Finding":
        self.status, self.stance, self.score = ABSTAINED, NA, None
        self.conclusion = f"abstained: {why}"
        return self

    def to_dict(self) -> dict:
        d = asdict(self)
        d["detail"] = _jsonable(d["detail"])
        for e in d["evidence"]:
            e["value"] = _jsonable(e["value"])
        return d


def _jsonable(x: Any) -> Any:
    import math
    if isinstance(x, dict):
        return {str(k): _jsonable(v) for k, v in x.items() if not str(k).startswith("_")}
    if isinstance(x, (list, tuple)):
        return [_jsonable(v) for v in x]
    if isinstance(x, float):
        return None if math.isnan(x) or math.isinf(x) else round(x, 6)
    if hasattr(x, "item") and callable(x.item):  # numpy scalars
        try:
            return _jsonable(x.item())
        except (TypeError, ValueError):
            return str(x)
    if isinstance(x, (str, int, bool)) or x is None:
        return x
    return str(x)


class TransientError(RuntimeError):
    """Worth one more attempt (a provider hiccup)."""


class Agent:
    name = "agent"
    responsibility = ""
    tools: tuple[str, ...] = ()
    timeout_seconds = 120.0
    retries = 1

    def analyse(self, ctx: Any, subject: str, f: Finding) -> Finding:  # pragma: no cover - abstract
        raise NotImplementedError

    def _in_worker(self, ctx: Any, subject: str, f: Finding) -> Finding:
        ctx.begin(self.name, f)   # tool use is tracked per thread
        return self.analyse(ctx, subject, f)

    def run(self, ctx: Any, subject: str = "market") -> Finding:
        f = Finding(self.name, subject)
        start = time.perf_counter()
        attempts = 0
        while True:
            attempts += 1
            f = Finding(self.name, subject)
            ctx.begin(self.name, f)
            # Not a `with` block: leaving one waits for the worker, which would
            # turn a timeout into a label rather than a limit. A timed-out agent
            # is abandoned; its thread finishes on its own and its result is ignored.
            pool = ThreadPoolExecutor(max_workers=1)
            try:
                fut = pool.submit(self._in_worker, ctx, subject, f)
                f = fut.result(timeout=self.timeout_seconds)
                pool.shutdown(wait=False)
                break
            except FutureTimeout:
                pool.shutdown(wait=False, cancel_futures=True)
                f = Finding(self.name, subject, status=FAILED,
                            error=f"timed out after {self.timeout_seconds:g}s")
                break
            except TransientError as exc:
                pool.shutdown(wait=False)
                if attempts <= self.retries:
                    continue
                f.status, f.error = FAILED, f"transient failure after {attempts} attempts: {exc}"
                break
            except Exception as exc:  # noqa: BLE001  failure isolation is the point
                pool.shutdown(wait=False)
                f.status = FAILED
                f.error = f"{type(exc).__name__}: {exc}"
                f.detail["trace"] = traceback.format_exc(limit=3)[-1500:]
                break
            finally:
                ctx.end(self.name, f)
        if f.status == FAILED:
            f.stance, f.score = NA, None
            f.conclusion = f.conclusion or f"failed: {f.error}"
        f.attempts = attempts
        f.duration_ms = int((time.perf_counter() - start) * 1000)
        from .. import logs
        logs.event("agent.run", agent=self.name, subject=subject, status=f.status, stance=f.stance,
                   ms=f.duration_ms, attempts=attempts, error=f.error or None)
        return f
