# Agent audit (V2, phase A)

Audited on 11 December 2026 at commit `7bfc9af` (branch `india-migration`),
before the Claude Code-native upgrade. Verified: the working tree matched
`origin/india-migration`; the suite was runnable once the pinned
`requirements-dev.txt` was installed into `.venv`; CI run 48767487131 was
recorded as green in the previous session.

## What the existing "agents" are

The eleven phase 10 agents in `investintel/agents/` are **deterministic
Python classes**. Each reads tested engines through a `ResearchContext`,
applies stated thresholds, and returns a `Finding` (status, stance, score,
evidence list, concerns, tools used). They run in threads with timeouts and
failure isolation. None of them uses a language model, none performs
open-ended reasoning, none reads the web beyond the fixed RSS and data
endpoints of the engines, and none can do research the code does not
already encode. The optional `agents/llm.py` writes a narrative from the
finished report through the Anthropic API (off by default, needs a paid API
key, cannot change any number or action).

They are valuable as measuring instruments and are kept unchanged. They are
not independently reasoning AI agents, and the V2 documentation no longer
calls them that.

## Capability matrix (before V2)

| Agent (class) | Actual implementation | Responsibilities | Tools (engines) | Data sources | Independent reasoning | Current information | LLM | Independent execution | Output verified | Limitations | V2 change |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Market intelligence (`MarketIntelligenceAgent`) | rule-based component | regime, breadth, sectors | macro, breadth, market_news | Yahoo chart (24 series), price store, RSS | no (fixed votes) | end-of-day series and RSS headlines | no | thread with timeout | engine tests | no FII/DII, no advance-decline, no event context | tool `iii tool market`; reasoning by the `market-intelligence` subagent |
| Fundamental research (`FundamentalResearchAgent`) | deterministic calculation | quality, growth, health | fundamentals | Yahoo timeseries (unofficial), manual imports | no | statements as fetched | no | yes | engine tests | ~4 years, basis unstated, no filings, no pledge/NPA | tool `iii tool fundamentals`; `fundamental-research` subagent verifies against filings |
| Technical analysis (`TechnicalAnalysisAgent`) | deterministic calculation | indicators, structure, entry | technicals | price store | no | latest stored close | no | yes | RSI checked against an independent implementation | indicators only | tool `iii tool technicals`; `technical-analysis` subagent |
| Valuation (`ValuationAgent`) | deterministic calculation | multiples, DCF, reverse DCF | fundamentals, peers | as fundamentals | no | as fundamentals | no | yes | engine tests | assumptions are defaults | tool `iii tool valuation`; `valuation-analyst` subagent |
| Market scanner (`MarketScannerAgent`) | wrapper around the screener | universe screen with coverage | scan | NSE files, price store, fundamentals | no | stored data | no | yes | coverage tests | survivorship in today's lists | used by the `stock-screener` subagent via `iii scan` |
| News and sentiment (`NewsSentimentAgent`) | rule-based component | headlines, events, lexicon sentiment | news | ET, Mint, RBI, Yahoo RSS | no | RSS only | no | yes | entity and event tests | no filings, lexicon not validated | tool `iii tool news`; `news-catalyst` subagent reads original announcements |
| Quantitative (`QuantAgent`) | wrapper around the model registry | approved-model prediction | quant | model registry | no | n/a | no | yes | walk-forward tests | no model approved (survivorship) | tool `iii tool quant`; `quant-research` subagent |
| Portfolio management (`PortfolioAgent`) | deterministic calculation | holdings, concentration, overlap, performance | portfolio, performance, lookthrough | private ledger, price store | no | ledger as recorded | no | yes | ledger tests | assumes the ledger is current | tool `iii tool portfolio`; `portfolio-intelligence` subagent checks confirmation |
| Risk management (`RiskManagementAgent`) | deterministic calculation | risk, stress, limits | portfolio, risk | price store, profile | no | stored data | no | yes | risk tests | n/a | tool `iii tool risk`, `iii tool allocate`; `risk-allocation` subagent |
| Critical reviewer (`review.review`) | rule-based component | ten gates, downgrade only | findings of the others | the other findings | no (rules) | no | no | function call | gate tests | cannot research independently | rules kept in `iii plan`; V2 `critical-reviewer` subagent re-verifies with its own tools; twelve gates in `iii research gate` |
| Investment strategy (`InvestmentStrategyAgent`) | rule-based component | action per instrument | findings | findings | no (rules) | no | no | function call | plan tests | rules, not synthesis | `chief-strategist` subagent; gates remain deterministic |
| LLM narrative (`agents/llm.py`) | optional LLM call | prose summary | Anthropic API | the finished report | yes, prose only | no | yes (paid API) | single call | cannot change numbers | needs a paid API key | not used by the V2 workflow |

Inherited skills: six `india-*` skills (phase 11) that run the CLI and the
deterministic pipeline, and eleven legacy US day-trading skills in
`legacy/us-day-trader/` (not loaded by the India workflow). There was no
`CLAUDE.md`, no `.claude/agents/`, no `.claude/skills/` and no project
settings.

## Reusable functionality (kept, now used as tools)

Price store and NSE/BSE bhavcopy updates; universes from NSE files; the ten-stage
screener with coverage and twelve strategies; fundamentals with lender
metrics and consistency checks; valuation with DCF, reverse DCF and residual
income; technical indicators and levels; news ingestion with event
detection; macro series and regime; the private ledger with FIFO, T+1,
splits and bonuses; analytics (XIRR, TWR, overlap); risk metrics and stress;
the allocation engine with Groww charges and whole shares; the model
registry with promotion rules; the guarded network transport.

## What V2 adds

- Twelve Claude Code subagents (`.claude/agents/`) that reason, research the
  web where their role needs it, call the engines above through `iii tool`,
  and return structured findings with registered evidence.
- An orchestration layer in Claude Code itself (`CLAUDE.md`, ten skills in
  `.claude/skills/`) that recognises requests and runs the workflow.
- Deterministic guards the agents cannot talk their way past: the session
  check, the evidence registry, the twelve gates, the report checker, and a
  SubagentStart/Stop hook that records which agents actually ran.
- Private research memory: runs, executions, evidence and theses, with
  follow-up against NIFTY 50.

See [AGENT_CAPABILITY_MATRIX.md](AGENT_CAPABILITY_MATRIX.md) for the
resulting twelve roles and [RESEARCH_ARCHITECTURE.md](RESEARCH_ARCHITECTURE.md)
for the design.
