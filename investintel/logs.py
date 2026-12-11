"""Structured logs with redaction, written under III_HOME/logs.

Each line is one JSON object: time, level, event, and fields. Before a line
is written, redact() removes:

* the values of secret environment variables (ANTHROPIC_API_KEY, III_TOKEN
  and anything named *_KEY, *_TOKEN, *_SECRET or *PASSWORD*);
* strings shaped like API keys and bearer tokens;
* query strings from URLs (a provider key can travel in one);
* rupee amounts and share quantities, so a log shared for debugging does not
  disclose holdings or cash.

Logs record what ran, how long it took and what failed. They never record
holdings, transactions or balances on purpose; the amount redaction is a
second line of defence.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import threading
import time
from contextlib import contextmanager

from . import paths

_SECRET_ENV = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD)", re.I)
_PATTERNS = [
    (re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}"), "[redacted-key]"),
    (re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]{8,}"), "Bearer [redacted]"),
    (re.compile(r"(?i)(x-iii-token|x-api-key|authorization)([\"':= ]+)[^\s,\"'}]+"), r"\1\2[redacted]"),
    (re.compile(r"(https?://[^\s?\"']+)\?[^\s\"']*"), r"\1?[query-redacted]"),
    (re.compile(r"(?i)(rs\.?|inr|₹)\s?-?[\d,]+(\.\d+)?"), r"\1 [amount]"),
    (re.compile(r"(?i)\b(quantity|qty|shares|cash|amount|value|balance)([\"':= ]+)-?[\d,.]+"), r"\1\2[n]"),
]


def _secret_values() -> list[str]:
    return [v for k, v in os.environ.items() if _SECRET_ENV.search(k) and v and len(v) >= 6]


def redact(text: str) -> str:
    out = str(text)
    for v in _secret_values():
        out = out.replace(v, "[redacted-secret]")
    for pat, rep in _PATTERNS:
        out = pat.sub(rep, out)
    return out


_SENSITIVE_FIELDS = re.compile(r"(?i)^(quantity|qty|shares|cash|amount|value|balance|price|pnl|invested)$")


def redact_obj(x, key: str = ""):
    """Redact inside a structure before it is encoded, so the line stays valid JSON."""
    if isinstance(x, dict):
        return {k: redact_obj(v, str(k)) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [redact_obj(v, key) for v in x]
    if isinstance(x, (int, float)) and not isinstance(x, bool) and _SENSITIVE_FIELDS.match(key):
        return "[n]"
    if isinstance(x, str):
        return redact(x)
    return x


LEVELS = {10: "DEBUG", 20: "INFO", 30: "WARNING", 40: "ERROR", 50: "CRITICAL"}
MAX_BYTES = 2_000_000
BACKUPS = 5
_LOCK = threading.Lock()


def _path():
    return paths.logs_dir() / "iii.log"


def _rotate(path) -> None:
    if not path.exists() or path.stat().st_size < MAX_BYTES:
        return
    for n in range(BACKUPS - 1, 0, -1):
        src = path.with_name(f"iii.log.{n}")
        if src.exists():
            src.replace(path.with_name(f"iii.log.{n + 1}"))
    path.replace(path.with_name("iii.log.1"))


def event(name: str, level: int = logging.INFO, **fields) -> None:
    """Append one redacted JSON line. Never raises: logging must not break the work.

    Written directly rather than through the logging module, so that a
    dependency reconfiguring logging (dictConfig disables existing loggers by
    default) cannot silence or redirect this log.
    """
    threshold = getattr(logging, os.environ.get("III_LOG_LEVEL", "INFO").upper(), logging.INFO)
    if level < threshold:
        return
    body = {"time": dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds"),
            "level": LEVELS.get(level, str(level)), "event": name, **fields}
    try:
        line = json.dumps(redact_obj(body), default=str)
        with _LOCK:
            path = _path()
            _rotate(path)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(line + chr(10))
    except Exception:  # noqa: BLE001
        pass


@contextmanager
def timed(name: str, **fields):
    """Log the duration and outcome of a block."""
    t = time.perf_counter()
    try:
        yield
    except Exception as exc:
        event(name, logging.ERROR, outcome="failed", seconds=round(time.perf_counter() - t, 3),
              error=f"{type(exc).__name__}: {exc}", **fields)
        raise
    event(name, outcome="ok", seconds=round(time.perf_counter() - t, 3), **fields)


def reset() -> None:
    """Kept for tests; the log holds no open handles between events."""
