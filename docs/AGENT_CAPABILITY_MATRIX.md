# Agent capability matrix (V2)

Twelve Claude Code subagents, defined in `.claude/agents/`. Each runs as a
separate subagent with its own context, launched by the orchestrating
session (in parallel where independent). None can write files or launch
other agents. "Web" means WebSearch and WebFetch; whether a site is
reachable is decided at run time and failures are recorded.

| # | Agent | Type | Tools | Live web research | Deterministic engines used | Verdict fields read by the gates | Main limitations |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | market-intelligence | Claude subagent | Bash, Read, Grep, Glob, Web | yes | `iii tool market` (regime, breadth, sectors, 24 series) | regime, deployment stance (context) | no licensed real-time feed; NSE pages may refuse automated access |
| 2 | macro-intelligence | Claude subagent | Bash, Read, Grep, Glob, Web | yes | `iii tool market` (USD/INR, crude, US series) | sector implications (context) | official releases are monthly or quarterly; FII/DII only where a page is reachable |
| 3 | stock-screener | Claude subagent | Bash, Read, Grep, Glob | no (engine data) | `iii scan` (ten stages, twelve strategies) | coverage (report check) | today's index lists (survivorship); Yahoo fundamentals |
| 4 | fundamental-research | Claude subagent | Bash, Read, Grep, Glob, Web | yes | `iii tool fundamentals` | `quality_verdict` (gate 4) | Yahoo statements unofficial; filings may be PDFs or blocked |
| 5 | technical-analysis | Claude subagent | Bash, Read, Grep, Glob | no | `iii tool technicals` | entry range, invalidation | end-of-day data only |
| 6 | valuation-analyst | Claude subagent | Bash, Read, Grep, Glob, Web | yes | `iii tool valuation` (multiples, peers, DCF, reverse DCF, residual income) | `valuation_verdict`, `max_acceptable_price` (gate 5) | assumptions are stated, not forecast |
| 7 | news-catalyst | Claude subagent | Bash, Read, Grep, Glob, Web | yes | `iii tool news` (RSS, events, lexicon) | `material_negative_unresolved` (gate 12) | exchange announcement pages often refuse automated access |
| 8 | quant-research | Claude subagent | Bash, Read, Grep, Glob | no | `iii tool quant`, `iii models list/train` | `uses_model_forecast` (gate 12) | no model approved (no point-in-time universe) |
| 9 | portfolio-intelligence | Claude subagent | Bash, Read, Grep, Glob | no | `iii portfolio show/perf`, `iii tool portfolio` | must complete (gate 8) | only as current as the owner's confirmation |
| 10 | risk-allocation | Claude subagent | Bash, Read, Grep, Glob | no | `iii tool risk`, `iii tool allocate`, `iii tool charges` | sizing (gate 9 re-checks) | charge schedule dated 2026-12-11 |
| 11 | critical-reviewer | Claude subagent | Bash, Read, Grep, Glob, Web | yes | its own `iii tool` calls for re-verification | `verdict`, `unresolved` (gate 10) | same data limits as the agents it checks |
| 12 | chief-strategist | Claude subagent | Bash, Read, Grep, Glob | no | `iii tool allocate/charges` | submits; is checked by all gates | cannot override gates |

Verification of each role:

- Static: `tests/test_claude_config.py` checks every definition (names,
  tools, denied tools, contracts, real CLI commands).
- Deterministic: `tests/test_research_v2.py` checks the registry, gates,
  memory, hooks and report checks, including adversarial cases.
- Live: the acceptance run recorded in
  `CLAUDE_NATIVE_IMPLEMENTATION_TRACKER.md` (which agents ran, hook
  confirmation, evidence by tier, gate outcomes).

The phase 10 deterministic classes are listed in `AGENT_AUDIT.md`; they are
now tools, not agents.
