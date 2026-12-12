# Claude Code-native upgrade (V2): implementation tracker

Resume point for any session. Branch `india-migration`; started from
`7bfc9af`. Push only to `origin` (YushBytes); never to upstream, never force.

| Phase | Scope | Status | Evidence |
| --- | --- | --- | --- |
| A | Repository and agent audit | Complete | `docs/AGENT_AUDIT.md` |
| B | CLAUDE.md, `.claude/` agents, skills, settings (hooks) | Complete | `tests/test_claude_config.py` |
| C | Twelve subagents with contracts and least privilege | Complete | `.claude/agents/*.md` |
| D | Session check, evidence registry, source tiers, freshness | Complete | `investintel/research/session.py`, `evidence.py` |
| E | Orchestration workflow (stages 1 to 9) and audit record | Complete | `.claude/skills/daily-research/SKILL.md`, `memory.py`, `hooks.py` |
| F | Market-wide screening rules for agents | Complete | `stock-screener` agent; coverage in report checks |
| G | Twelve quality gates | Complete | `investintel/research/gates.py`, adversarial tests |
| H | Ten skills | Complete | `.claude/skills/*` |
| I | Research memory and thesis follow-up | Complete | `memory.py`, `iii thesis review` |
| J | Report format and checks | Complete | `research/workflows/report_template.md`, `report.py` |
| K | Modes, budgets, efficiency | Complete | `research/workflows/research_modes.md` |
| L | Tests and live evaluation | Partial: tests complete; live run stopped at stage 2 (usage limit, then low memory) | see below |
| M | Security and privacy | Complete | `research/policies/security_and_privacy.md` |
| N | Commit, push, CI | Complete | `fddf6e1`, `ce86fa6`, `5b99033`; CI 48808808471 green |

## Verified facts about the environment (11 December 2026)

- Claude Code 2.1.318. Project subagents in `.claude/agents/*.md`
  (frontmatter `name`, `description`, `tools`, `disallowedTools`, `model`),
  skills in `.claude/skills/NAME/SKILL.md`, `CLAUDE.md` loaded at start,
  hooks in `.claude/settings.json`. Source: code.claude.com docs
  (sub-agents, skills, memory, permissions, hooks), checked in this session.
- A session that was already running did not pick up newly created
  `.claude/agents` (the agent types were not listed). New definitions take
  effect in a new session, so the live evaluation runs in a fresh one.
- Subagents get WebSearch and WebFetch only if their `tools` list them.
  This setup gives them to six of the twelve.

## Live evaluation (11 December 2026): partial, stopped by external limits

The procedure in `research/evaluation/live_evaluation.md` was used. A fresh
non-interactive Claude Code session ran the exact acceptance prompt against
a separate data folder with the FICTIONAL sample portfolio and fictional
cash, with a narrow allowlist. **The run did not reach the end.**

| Attempt | What happened |
| --- | --- |
| 1 | The fresh session saw all twelve agents, ran `iii session` and `research start`, and launched four stage-2 agents in parallel; hooks recorded their start and stop. Subagents wrote compound shell commands (`cd ... && ...; echo $?`, variables, redirects), which the permission system refused. The agents reported `failed` with "none has been guessed" rather than inventing output. Fixed: a one-command-per-call rule in every agent and skill, and `--out FILE` on `iii scan` and `iii tool`. Run abandoned. |
| 2 | No permission denials. Stage 2 ran in parallel (hook-confirmed). Results below. Then the account's 5-hour usage limit (HTTP 429) stopped the session; the macro agent was cut off mid-task and returned partial output marked incomplete. |
| 2, resumed | Resumed after the limit reset; the orchestrator recorded the market agent's output and relaunched the macro agent in the background. Claude Code then stopped the process because the computer was critically low on memory. Not restarted without the owner's request. |

Stage-2 results from the live run (FICTIONAL portfolio):

- market-intelligence, completed, hook-confirmed: end-of-day closes for
  11 Dec 2026 (NIFTY 50 25,921.80, +0.79%; SENSEX 84,605.19; NIFTY BANK
  64,552.90); trend bullish, breadth weak (49.6% above the 200-day
  average); S&P 500 fell 2.91% on 10 Dec. It disagreed with the engine and
  raised market risk from normal to elevated, giving staged deployment.
  Twenty-one evidence records, three web sources opened.
- stock-screener, completed: both strategies analysed 499 of 500 NIFTY 500
  instruments (BAGMANE failed: no stored prices) and ranked 336; nine names
  across seven industries proposed for deep research (LUPIN, BLS, IEX,
  NATIONALUM, LICI, ECLERX, ALKEM, HEROMOTOCO, SAGILITY).
- portfolio-intelligence, completed: holdings worth Rs 43,540.50 against
  Rs 47,563.40 invested; XIRR -5.25% against NIFTYBEES 6.31% on the same cash
  flows; Financial Services 44.05% of holdings, above the 30% sector limit;
  preliminary HOLD on all five.
- macro-intelligence: cut off by the usage limit; partial output only.

A defect found by the live run and fixed: the market agent gave
`limitations` as a string, and the registry refused all 21 records. A string
is now accepted as a one-item list. Re-validating the agent's records gives
20 accepted and 1 correctly refused: its observation date read "unstated
session, likely 2026-12-10 (unconfirmed)", which is not a date.

Not demonstrated live: stages 4 to 9 (deep research, risk sizing, critical
review, synthesis, gates, final report). They are covered by deterministic
and adversarial tests only, which do not prove agent judgement. A full
comprehensive run costs more than one 5-hour usage window on this plan
(attempt 2 used it up during stage 2), so it should be run when the plan
allows, or in standard mode.

## Resume checklist

1. `git status`, `git log --oneline -5`, compare with `origin/india-migration`.
2. `.venv/Scripts/python.exe -m pytest -q` (install `requirements-dev.txt` if
   pytest is missing).
3. Continue at the first phase not marked Complete.

## Operational audit (12 December 2026): complete nine-stage run

Run in this Claude Code session (which listed all twelve agent types and ten
skills), against a separate data folder holding a FICTIONAL investor: Rs 15,000
cash, no holdings. Small-portfolio demo profile: 20% max position, 40% max
sector, 2 tranches. Under the default profile (10% cap, 3 tranches, Rs 1,000
minimum order), no order is possible for a Rs 15,000 empty portfolio: the engine
skips even NIFTYBEES ("order Rs 296 below the Rs 1,000 minimum").

- Run 1: 05:31 to 06:05 UTC (33 minutes), at most two agents at a time. All
  twelve agents ran and were recorded. 24 hook events confirm every start and
  stop. 107 evidence records were stored (tier 1: 4, tier 2: 79, tier 3: 24).
  Stages 1 to 9 are complete; report check passed; 8 theses recorded.
- Screening: two strategies, each analysed 499 of 500 NIFTY 500 instruments
  (BAGMANE: no stored prices), 163 excluded, 336 ranked; 7 names researched.
- Outcome: no stock passed. NIFTYBEES tranche 1 was proposed as BUY and the
  gates downgraded it to WAIT: the close of 295.96 is above the 295.20 maximum
  (not executable now), and its price record was refused.
- Controlled disagreement tests (6 controlled BUYs on run 1's real records) were
  all downgraded, each by the gate for its conflict. Valuation above the
  valuation agent's maximum, concentration (37% against 20%), an unresolved
  negative news finding, an unapproved model forecast, and a misreported
  reviewer verdict each failed their gate.

Defects found by the audit and fixed (tests added):
- Monthly periods (`2026-10`) were refused as non-ISO dates. Periods written in
  words now give a warning; prices still need an exact date.
- Agents have no clock and estimated retrieval times later than the real time.
  The registry refused those records (correct); the agent rule now says to copy
  `now_ist` from `iii session`. The strategist still ignored it once.
- The schema required `conclusion` on market-level findings. Now optional.
- The company-specific gates made an index ETF impossible to buy. ETFs
  confirmed on NSE's ETF list are now judged as index exposure for gates 3 to 5.
- Gate 6's reason did not mention unregistered citations. It now does.

Known remaining issues: agents put summary objects into `findings` (contract
warnings only; the gates read per-symbol items). Tier-1 filings were often
unreachable (404, timeouts). Gate 3 then fails every stock whose figures are
corroborated only by aggregators.
