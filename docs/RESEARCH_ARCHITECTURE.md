# Research architecture (V2, Claude Code-native)

## Principle

Language models reason; programs measure and guard. Claude Code subagents
do what needs judgement and current information: reading filings, judging
business quality, weighing evidence, challenging a thesis, writing the
plan. Tested Python engines produce every number and enforce every rule
that must not bend: coverage, freshness, evidence integrity, the twelve
gates, cash and position limits, charges, the audit trail.

```
 owner's request in Claude Code
        |
 CLAUDE.md routing  ->  skill (.claude/skills/<workflow>/SKILL.md)
        |                       the orchestrating Claude session
        |  iii session / research start           (stage 1)
        |
        +--> market-intelligence  macro-intelligence  stock-screener  portfolio-intelligence   (parallel)
        |        shortlist (screen of the whole universe, sector-balanced)
        +--> fundamental-research  technical-analysis  valuation-analyst  news-catalyst  quant-research   (parallel)
        +--> risk-allocation  ->  critical-reviewer  ->  chief-strategist
        |
        |  iii research record-agent  (each output + its evidence -> registry; hook check)
        |  iii research gate          (twelve deterministic gates; downgrade only)
        |  iii research check-report / finish   (sections, honesty, audit; theses stored)
        v
 report to the owner; run, evidence and theses kept privately under III_HOME
```

## Layers

| Layer | Where | Role |
| --- | --- | --- |
| Routing and orchestration | `CLAUDE.md`, `.claude/skills/` | recognise the request, pick the workflow and mode, run the stages, launch agents in parallel, record everything |
| Reasoning agents | `.claude/agents/` (12) | one role each; least-privilege tools; structured output contract; evidence records |
| Research support | `investintel/research/` | session, evidence registry, gates, memory, hooks, report checks, engine tools |
| Engines | `investintel/` (phases 4 to 14) and `indiacore/` | prices, universes, screener, fundamentals, valuation, technicals, news, macro, ledger, analytics, risk, allocation, models |
| Storage | SQLite and files under III_HOME | private; never inside the repository |

## Why agents cannot quietly invent things

- They can only cite evidence they registered; the registry refuses records
  without a URL or command, with impossible dates, or containing
  instruction-like text. Gate inputs referencing unknown IDs fail.
- The gates read the agents' recorded outputs, not the strategist's summary
  of them; a misreported reviewer verdict is detected.
- Prices are checked against the stored close for the stated date.
- Cash is checked against the ledger and must be confirmed today.
- A Claude Code hook writes a line whenever a subagent starts or stops;
  `record-agent` and the audit compare the run's records with those lines,
  and the report must disclose any unconfirmed execution.
- The report checker refuses live-price claims, guarantees, probabilities,
  and agent tables that claim executions the run did not record.

## What is and is not guaranteed

Guaranteed by code and tests: the checks above, the coverage arithmetic,
the allocation arithmetic, the downgrade-only rule, privacy of the data
folder. Not guaranteed by any test: that an agent's judgement is good, that
a web source is accurate, or that a scenario will come true. Those are why
the reviewer exists, why tier 1 sources are preferred and why every
conclusion carries its evidence and limitations.

## Decisions (continuing the ADRs in ARCHITECTURE.md)

- **ADR-11: Claude Code is the primary interface.** The dashboard and the
  `iii plan` pipeline remain and still work, but the research workflow runs
  inside Claude Code with no server, browser or separate API key.
- **ADR-12: deterministic agents become tools.** The phase 10 agent classes
  are wrapped by `iii tool` and called by reasoning agents; they are no
  longer described as AI agents.
- **ADR-13: subagents never write files.** Write, Edit, NotebookEdit and Agent
  are disallowed for every subagent; the orchestrator writes run files under
  III_HOME and records outputs through the CLI.
- **ADR-14: run-scoped evidence IDs.** Agents use local IDs (`FUN-03`); the
  registry stores `R<run>:FUN-03`, so evidence cannot leak between runs.
- **ADR-15: execution is evidenced by hooks.** SubagentStart/SubagentStop
  events are the independent record of which agents ran.
