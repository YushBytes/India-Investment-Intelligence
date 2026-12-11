"""Where private data lives: under III_HOME, never inside the repository.

ADR-03. The portfolio, the price store, caches, reports, model artefacts,
backups and logs are all personal or bulky, and none of them belongs in
version control. The default is a per-user application data folder. A path
that resolves inside the repository is refused, so a misconfigured
environment variable cannot quietly start writing holdings next to the code.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
APP_DIR_NAME = "IndiaInvestmentIntelligence"


class PathError(RuntimeError):
    """A data location was refused."""


def _default_home() -> Path:
    if sys.platform.startswith("win"):
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser(r"~\AppData\Local")
        return Path(base) / APP_DIR_NAME
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return Path(base) / "india-investment-intelligence"


def inside_repo(path: Path) -> bool:
    try:
        path.resolve().relative_to(REPO_ROOT)
        return True
    except ValueError:
        return False


def home(create: bool = True) -> Path:
    """The data root. III_HOME overrides the default."""
    raw = os.environ.get("III_HOME")
    path = Path(raw).expanduser() if raw else _default_home()
    if inside_repo(path):
        raise PathError(
            f"III_HOME resolves to {path.resolve()}, which is inside the repository. "
            "Private portfolio data must never be stored where it can be committed. "
            "Choose a folder outside the repository.")
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


def sub(name: str, create: bool = True) -> Path:
    path = home(create) / name
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


def db_path() -> Path:
    return home() / "iii.db"


def cache_dir() -> Path:
    return sub("cache")


def reports_dir() -> Path:
    return sub("reports")


def backups_dir() -> Path:
    return sub("backups")


def models_dir() -> Path:
    return sub("models")


def logs_dir() -> Path:
    return sub("logs")
