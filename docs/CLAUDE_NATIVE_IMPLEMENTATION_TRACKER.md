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
| L | Tests and live evaluation | In progress | see below |
| M | Security and privacy | Complete | `research/policies/security_and_privacy.md` |
| N | Commit, push, CI | Pending | |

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

## Live evaluation

Recorded below after the run.

## Resume checklist

1. `git status`, `git log --oneline -5`, compare with `origin/india-migration`.
2. `.venv/Scripts/python.exe -m pytest -q` (install `requirements-dev.txt` if
   pytest is missing).
3. Continue at the first phase not marked Complete.
