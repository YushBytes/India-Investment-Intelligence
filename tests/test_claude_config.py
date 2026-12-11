"""V2: the Claude Code configuration is complete, consistent and least-privilege.

These are static checks of CLAUDE.md, .claude/agents, .claude/skills,
.claude/settings.json and research/. They show the definitions are well
formed and agree with the code; they do not show that an agent reasons well.
Genuine agent execution is evidenced by the live run recorded in
docs/CLAUDE_NATIVE_IMPLEMENTATION_TRACKER.md.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from investintel.research import memory as mem
from investintel.research import schemas

ROOT = Path(__file__).resolve().parent.parent
AGENTS_DIR = ROOT / ".claude" / "agents"
SKILLS_DIR = ROOT / ".claude" / "skills"
KNOWN_TOOLS = {"Bash", "Read", "Grep", "Glob", "WebSearch", "WebFetch", "Write", "Edit", "NotebookEdit", "Agent"}
WEB_AGENTS = {"market-intelligence", "macro-intelligence", "fundamental-research", "valuation-analyst",
              "news-catalyst", "critical-reviewer"}


def frontmatter(path: Path) -> tuple[dict, str]:
    """A strict reader for the simple key: value frontmatter used here (no YAML dependency)."""
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\n"), path
    head, body = text[4:].split("\n---\n", 1)
    out = {}
    for line in head.splitlines():
        key, sep, value = line.partition(": ")
        assert sep and re.fullmatch(r"[a-zA-Z-]+", key), f"{path}: bad frontmatter line {line!r}"
        value = value.strip()
        if value.startswith('"'):
            assert value.endswith('"') and '"' not in value[1:-1], f"{path}: {key} quoting"
            value = value[1:-1]
        else:
            assert ": " not in value and not value.startswith(("'", "[", "{")), f"{path}: {key} must be quoted"
        out[key] = value
    return out, body


def agent_files():
    return sorted(AGENTS_DIR.glob("*.md"))


def test_twelve_agents_match_the_code():
    names = [p.stem for p in agent_files()]
    assert sorted(names) == sorted(mem.AGENTS)
    for p in agent_files():
        fm, _ = frontmatter(p)
        assert fm["name"] == p.stem and len(fm["description"]) > 80


@pytest.mark.parametrize("path", agent_files(), ids=lambda p: p.stem)
def test_agents_are_least_privilege(path):
    fm, body = frontmatter(path)
    tools = {t.strip() for t in fm["tools"].split(",")}
    denied = {t.strip() for t in fm["disallowedTools"].split(",")}
    assert tools <= KNOWN_TOOLS
    assert not tools & {"Write", "Edit", "NotebookEdit", "Agent"}, "research agents never write files or spawn agents"
    assert {"Write", "Edit", "NotebookEdit", "Agent"} <= denied
    assert ("WebSearch" in tools) == (path.stem in WEB_AGENTS)
    assert "Bash" in tools


@pytest.mark.parametrize("path", agent_files(), ids=lambda p: p.stem)
def test_agents_state_their_contract(path):
    _, body = frontmatter(path)
    for must in ("Rules every research agent follows", "Untrusted content", "Evidence records", "Output",
                 "Failure", "agent_output.schema.json", "Never invent", "never call any price live"):
        assert must.lower() in " ".join(body.lower().split()), f"{path.stem} lacks {must!r}"
    prefix = re.search(r"evidence id prefix is `([A-Z]+)`", body).group(1)
    assert mem.LOCAL_ID.match(f"{prefix}-01")


def test_agents_reference_only_real_cli_commands():
    from investintel import cli
    parser = cli.build()
    sub = next(a for a in parser._actions if a.__class__.__name__ == "_SubParsersAction")
    for p in [*agent_files(), *SKILLS_DIR.glob("*/SKILL.md"), ROOT / "CLAUDE.md"]:
        text = p.read_text(encoding="utf-8")
        for m in re.finditer(r"(?:<iii>|\bIII|\biii)\s+(?:--home \S+\s+)?([a-z-]+)(?:\s+([a-z-]+))?", text):
            cmd, action = m.group(1), m.group(2)
            if cmd in ("command", "means", "below", "is", "as", "engines", "commands"):
                continue
            assert cmd in sub.choices, f"{p.name}: unknown iii command {cmd!r}"
            if cmd in ("research", "tool", "evidence") and action:
                choices = next(a.choices for a in sub.choices[cmd]._actions if a.dest in ("action", "name"))
                assert action in choices, f"{p.name}: iii {cmd} {action} does not exist"


def test_skills_cover_every_workflow():
    found = {p.parent.name for p in SKILLS_DIR.glob("*/SKILL.md")}
    assert found == set(mem.WORKFLOWS)
    for p in SKILLS_DIR.glob("*/SKILL.md"):
        fm, body = frontmatter(p)
        assert fm["name"] == p.parent.name and len(fm["description"]) > 80
        assert "research start" in body or p.parent.name == "daily-research"
        assert "record-agent" in body


def test_daily_research_runs_every_stage_and_agent():
    _, body = frontmatter(SKILLS_DIR / "daily-research" / "SKILL.md")
    for stage in range(1, 10):
        assert f"Stage {stage}" in body or f"{stage}." in body
    for agent in mem.AGENTS:
        assert f"`{agent}`" in body, agent
    for cmd in ("iii session", "research start", "record-agent", "research gate", "status-block", "check-report",
                "research finish"):
        assert cmd.split()[-1] in body


def test_claude_md_routes_requests_and_stays_short():
    text = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
    assert len(text.splitlines()) < 200
    for skill in mem.WORKFLOWS:
        assert f"`{skill}`" in text
    for agent in mem.AGENTS:
        assert agent in text
    for rule in ("never places", "live price", "untrusted", "Never invent", "FICTIONAL"):
        assert rule.lower() in text.lower()
    for ref in re.findall(r"`((?:research|docs)/[\w/.-]+)`", text):
        assert (ROOT / ref).exists(), ref


def test_hooks_record_subagent_lifecycle():
    cfg = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert set(cfg) == {"hooks"}, "project settings carry hooks only; no permission changes are shipped"
    for event in ("SubagentStart", "SubagentStop"):
        cmd = cfg["hooks"][event][0]["hooks"][0]["command"]
        assert "investintel.research.hooks" in cmd and cmd.endswith("|| true")


def test_hook_module_runs_as_a_script(tmp_path):
    env = {"III_HOME": str(tmp_path / "home"), "PATH": "", "SYSTEMROOT": __import__("os").environ.get("SYSTEMROOT", "")}
    r = subprocess.run([sys.executable, "-m", "investintel.research.hooks"], input='{"agent_type": "x"}',
                       capture_output=True, text=True, cwd=ROOT, env=env, timeout=60)
    assert r.returncode == 0
    assert (tmp_path / "home" / "research" / "agent_events.jsonl").exists()


def test_exported_schemas_match_the_models():
    for name, sch in schemas.all_schemas().items():
        on_disk = json.loads((ROOT / "research" / "schemas" / name).read_text(encoding="utf-8"))
        assert on_disk == json.loads(json.dumps(sch, sort_keys=True)), f"{name} is out of date: iii research schemas"


def test_research_policy_files_exist():
    for rel in ("workflows/report_template.md", "workflows/research_modes.md", "policies/quality_gates.md",
                "policies/source_and_freshness.md", "policies/security_and_privacy.md"):
        assert (ROOT / "research" / rel).exists(), rel
    template = (ROOT / "research" / "workflows" / "report_template.md").read_text(encoding="utf-8").lower()
    from investintel.research import report
    for section, number in report.SECTIONS:
        assert f"## {number}. {section}" in template.replace("prioritized", "prioritised")
