"""A Claude Code hook: record that a subagent really started or stopped.

Configured in .claude/settings.json for the SubagentStart and SubagentStop
events. Claude Code runs it with the event as JSON on standard input; it
appends one line to III_HOME/research/agent_events.jsonl with the time, the
event, the agent type and ids. Nothing from the conversation or the agent's
output is written, so no private data reaches the log.

When a research run records an agent as executed, the record is checked
against these lines: an agent the report says ran, but which no hook saw,
is flagged as unconfirmed. This is how the system avoids claiming that an
agent executed merely because its name appears in a report.

The hook must never block Claude Code: every failure is swallowed and it
always exits 0.
"""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

FIELDS = ("hook_event_name", "agent_type", "agent_id", "session_id", "subagent_type", "agent_name")


def events_path(create: bool = True) -> Path:
    from .. import paths
    return paths.sub("research", create) / "agent_events.jsonl"


def record(payload: dict, now: dt.datetime | None = None, path: Path | None = None) -> dict:
    now = now or dt.datetime.now(dt.timezone.utc)
    line = {"ts": now.isoformat(timespec="seconds")}
    for k in FIELDS:
        v = payload.get(k)
        if isinstance(v, (str, int)) and v != "":
            line[k] = str(v)[:200]
    line["agent"] = line.get("agent_type") or line.get("subagent_type") or line.get("agent_name") or "unknown"
    target = path or events_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(line) + "\n")
    return line


def candidate_paths() -> list[Path]:
    """Where hook events may be: this data folder, and the default one.

    The hook runs in Claude Code's own environment, so when a research
    command is pointed at another folder (--home), its agents' events still
    land in the default folder. Events hold no private data, only agent types
    and times, and runs match them by time window.
    """
    from .. import paths
    out = [events_path(create=False)]
    try:
        default = paths._default_home() / "research" / "agent_events.jsonl"
        if not paths.inside_repo(default) and default not in out:
            out.append(default)
    except Exception:  # noqa: BLE001
        pass
    return out


def read(since: str | None = None, path: Path | None = None) -> list[dict]:
    out = []
    for target in ([path] if path else candidate_paths()):
        out += _read_one(target, since)
    return sorted(out, key=lambda e: e.get("ts", ""))


def _read_one(target: Path, since: str | None) -> list[dict]:
    if not target.exists():
        return []
    out = []
    for raw in target.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if since is None or e.get("ts", "") >= since:
            out.append(e)
    return out


def main() -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        if isinstance(payload, dict):
            record(payload)
    except Exception:  # noqa: BLE001  a hook must never interrupt Claude Code
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
