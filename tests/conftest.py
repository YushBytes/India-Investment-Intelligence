"""Shared pytest fixtures for the investintel suite.

Every test runs with III_HOME pointed at a temporary folder, so no test can
read or write the owner's real portfolio database, and nothing is written
into the repository. Network access goes through FixtureTransport only.
"""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

FIX = ROOT / "tests" / "fixtures" / "investintel"


@pytest.fixture(autouse=True)
def _private_home(tmp_path, monkeypatch):
    monkeypatch.setenv("III_HOME", str(tmp_path / "iii-home"))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    from investintel import logs, net
    net.set_default_fetcher(None)
    logs.reset()
    yield
    logs.reset()
    net.set_default_fetcher(None)


@pytest.fixture
def conn():
    from investintel import db
    c = db.connect(":memory:")
    yield c
    c.close()


@pytest.fixture
def make_fetcher(tmp_path):
    """make_fetcher({url_fragment: path_or_bytes_or_exception}) -> Fetcher."""
    from indiacore.providers.transport import FixtureTransport
    from investintel.net import Fetcher

    def build(routes, use_cache=False, clock=None):
        kw = {"clock": clock} if clock else {}
        return Fetcher(transport=FixtureTransport({k: (str(v) if isinstance(v, Path) else v)
                                                   for k, v in routes.items()}),
                       cache_dir=tmp_path / "http-cache", use_cache=use_cache,
                       sleeper=lambda s: None, **kw)
    return build
