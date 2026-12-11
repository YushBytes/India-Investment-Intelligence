"""Phase 14: redaction, structured logs, and the security defaults."""

import json

from investintel import cli, logs, paths


def test_secrets_and_amounts_are_redacted(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-abcdefghijklmnop123")
    monkeypatch.setenv("III_TOKEN", "my-dashboard-token-value")
    text = ("key sk-ant-abcdefghijklmnop123 token my-dashboard-token-value "
            "url https://api.example.com/v1/x?apikey=SECRET123 X-III-Token: abcdefgh12 "
            "cash Rs 12,34,567.50 quantity=40 Authorization: Bearer abc.def.ghijkl")
    out = logs.redact(text)
    for leaked in ("sk-ant-abcdef", "my-dashboard-token-value", "SECRET123", "12,34,567", "=40", "abc.def.ghijkl",
                   "abcdefgh12"):
        assert leaked not in out, leaked
    assert "[query-redacted]" in out and "[amount]" in out


def test_log_lines_are_json_and_live_outside_the_repository():
    logs.event("unit.test", answer=42, note="Rs 5,000 spent")
    path = paths.logs_dir() / "iii.log"
    assert not paths.inside_repo(path)
    line = json.loads(path.read_text(encoding="utf-8").strip().splitlines()[-1])
    assert line["event"] == "unit.test" and line["answer"] == 42 and "5,000" not in line["note"]


def test_cli_commands_are_logged_with_timing():
    assert cli.main(["cash", "show"]) == 0
    lines = [json.loads(x) for x in (paths.logs_dir() / "iii.log").read_text(encoding="utf-8").splitlines()]
    rec = [x for x in lines if x["event"] == "cli.cash"][-1]
    assert rec["outcome"] == "ok" and rec["seconds"] >= 0
    assert all("available" not in json.dumps(x) for x in lines), "balances are never logged"


def test_failed_sources_are_logged_without_the_query_string(make_fetcher):
    from indiacore.providers import transport as tr
    from investintel import net
    f = make_fetcher({"x": tr.HttpError(500, "Server Error", url="https://query1.finance.yahoo.com/x?k=SECRETQ")})
    try:
        f.get("yahoo_fundamentals", "https://query1.finance.yahoo.com/x?k=SECRETQ")
    except net.SourceUnavailable:
        pass
    text = (paths.logs_dir() / "iii.log").read_text(encoding="utf-8")
    assert "source.failure" in text and "SECRETQ" not in text
