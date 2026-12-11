# Live evaluation procedure

A live evaluation runs the real workflow in a fresh Claude Code session (so
`CLAUDE.md`, the agents, the skills and the hooks load as they would for the
owner), against a separate data folder holding an explicitly FICTIONAL
portfolio.

1. Copy market data only (no portfolio) into a new folder outside the
   repository and import `investintel/data/sample_portfolio_FICTIONAL.csv`;
   set a fictional cash balance for today.
2. Run Claude Code non-interactively in the repository with the acceptance
   prompt, a context note naming the data folder, and a narrow tool
   allowlist: `Bash(.venv/Scripts/iii.exe *)`, WebSearch, WebFetch, Read,
   Glob, Grep, Agent, Skill, SendMessage, TodoWrite, and Write/Edit limited
   to the data folder. Capture the stream as JSON lines.
3. Evidence of execution, independent of the report:
   - the stream's Agent tool calls (subagent type, start and result);
   - the hook log (`research/agent_events.jsonl`) lines in the run window;
   - `iii research audit --run N` (recorded executions, hook confirmation,
     evidence by tier, missing required agents);
   - `iii research show --run N` (gate results, theses).
4. Check: current date and session stated; prices labelled with their
   dates; macro figures labelled with their periods; screening coverage
   exact; financials verified against filings where reachable; reviewer
   verdicts recorded; gates applied; report passes `check-report`.
5. Record the outcome, including failures and blocked sources, in
   `docs/CLAUDE_NATIVE_IMPLEMENTATION_TRACKER.md`.

Real integration results (this procedure) are reported separately from
mocked or deterministic tests.
