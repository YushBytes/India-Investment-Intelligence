import ast
import json
import os
import re
import sys
import unittest

from _load import ROOT

# v2, the day-trading pack: the eleven folders the reel's repo card shows
# Phase 11: the India research skills sit at the root; the eleven inherited
# US skills moved, with attribution and tests, to legacy/us-day-trader.
SKILLS = ["india-market", "india-discover", "india-research", "india-portfolio", "india-plan", "india-alerts"]
LEGACY = os.path.join(ROOT, "legacy", "us-day-trader")
LEGACY_SKILLS = ["trader-scanner", "trader-news", "trader-entry", "trader-exit", "trader-timemachine",
          "trader-risk", "trader-budget", "trader-broker", "trader-alerts", "trader-analyst",
          "trader-pelosi"]
ABOUT = ("11 Claude skills for day trading: scan thousands of charts, track breaking news, time every "
         "entry and exit, and replay every outcome before you risk a dollar.")
# skills on the way to an order carry the safety block
ORDER_PATH = ["trader-scanner", "trader-entry", "trader-exit", "trader-timemachine", "trader-budget",
              "trader-pelosi", "trader-risk", "trader-broker", "trader-alerts"]
V1_ONLY = ["trader-copycat", "trader-screener", "trader-tax", "trader-rebalance"]

# India migration, phase 2: the shared package the eleven skills will be
# re-pointed at. It is a package, not a skill, so it has no SKILL.md and is
# checked on its own terms below.
CORE = "indiacore"
CORE_MODULES = ["calendar_in", "config_in", "market", "money", "provenance", "symbols"]

# India migration, phase 3: the market data layer. Two subpackages and three
# modules at the package root, held to exactly the same rules as phase 2.
CORE_PACKAGES = ["marketdata", "providers"]
CORE_PHASE3_MODULES = ["data_service", "rate_limit", "retry"]
MARKETDATA_MODULES = ["cache", "models", "normalize", "quality", "validation"]
PROVIDER_MODULES = ["base", "bse", "live_probe", "nse", "registry",
                    "transport", "yahoo"]


# Phases 4 to 15: the application package and its packaging files.
APP = "investintel"
APP_ROOT = [APP, "pyproject.toml", "requirements.txt", "requirements-dev.txt", "setup.ps1", "start.ps1"]


def _commit_exists(sha):
    import subprocess
    try:
        r = subprocess.run(["git", "cat-file", "-e", sha + "^{commit}"], cwd=ROOT, capture_output=True)
    except OSError:
        return True   # git unavailable (for example in an sdist): nothing to check against
    return r.returncode == 0


def frontmatter(path):
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    return (m.group(1) if m else ""), text


def every_core_python_file():
    """Every .py in the package, including the phase 3 subpackages.

    The original version listed only the top level, which would have let a
    subpackage import a dependency or use 3.9 only syntax unnoticed.
    """
    folder = os.path.join(ROOT, CORE)
    for base, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for name in sorted(files):
            if name.endswith(".py"):
                yield os.path.relpath(os.path.join(base, name), ROOT)


def every_text_file():
    for base, dirs, files in os.walk(ROOT):
        # local environments and tool caches are not repository content
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__", ".venv", "venv", ".pytest_cache",
                                                ".ruff_cache", "build", "dist") and not d.endswith(".egg-info")]
        for f in files:
            if f.endswith((".md", ".py", ".json", ".csv", ".txt", ".xml")) or f == "LICENSE":
                yield os.path.join(base, f)


class Repo(unittest.TestCase):
    def test_eleven_skill_folders_at_the_root(self):
        found = sorted(d for d in os.listdir(ROOT)
                       if os.path.isfile(os.path.join(ROOT, d, "SKILL.md")))
        self.assertEqual(found, sorted(SKILLS))
        legacy = sorted(d for d in os.listdir(LEGACY) if os.path.isfile(os.path.join(LEGACY, d, "SKILL.md")))
        self.assertEqual(legacy, sorted(LEGACY_SKILLS))

    def test_root_matches_the_reel_plus_the_india_core(self):
        # Dot entries are tool droppings (.git, .pytest_cache, .claude-plugin
        # excepted) rather than repo content. The original test filtered only
        # ".git", which made it pass or fail depending on whether pytest had
        # already written its cache.
        #
        # Phase 4 added the application package and its packaging files on
        # purpose (docs/ARCHITECTURE.md, ADR-01). The list stays exact, so an
        # unplanned top-level entry still fails here.
        # build output an editable install writes (git-ignored) is not content
        root = sorted(d for d in os.listdir(ROOT)
                      if (d in (".claude-plugin", ".github", ".claude") or not d.startswith("."))
                      and not d.endswith(".egg-info") and d not in ("build", "dist"))
        # V2 added the Claude Code configuration (CLAUDE.md, .claude/) and the
        # research protocol folder (research/), docs/RESEARCH_ARCHITECTURE.md.
        self.assertEqual(root, sorted([".claude-plugin", ".claude", "CLAUDE.md", "research", "LICENSE", "README.md",
                                       "docs", "tests", "legacy", CORE] + SKILLS + APP_ROOT
                                      + ([".github"] if os.path.isdir(os.path.join(ROOT, ".github")) else [])))

    def test_the_tracking_documents_exist(self):
        for name in ("PROJECT_ROADMAP.md", "DEVELOPMENT_WORKFLOW.md"):
            self.assertTrue(os.path.exists(os.path.join(ROOT, "docs", name)),
                            name)

    def test_the_roadmap_dates_every_completed_phase_to_a_real_commit(self):
        """A phase marked complete must name commits that exist in this history.

        Replaced at the end of phase 15: the earlier version asserted that
        exactly phases 1 to 3 were complete. Now every completed row except
        the audit must cite at least one hash, and every hash cited must
        resolve in git, which a flattering roadmap cannot fake.
        """
        path = os.path.join(ROOT, "docs", "PROJECT_ROADMAP.md")
        with open(path, encoding="utf-8") as fh:
            roadmap = fh.read()
        rows = [line for line in roadmap.splitlines()
                if line.startswith("| ") and "**Complete**" in line]
        self.assertEqual(len(rows), 15, "every phase row should be marked complete")
        for row in rows:
            hashes = re.findall(r"`([0-9a-f]{7})`", row)
            if "audit only" not in row:
                self.assertTrue(hashes, row)
            for sha in hashes:
                self.assertTrue(_commit_exists(sha), "%s cited in the roadmap is not a commit" % sha)

    def test_the_roadmap_marks_nothing_planned_as_complete(self):
        path = os.path.join(ROOT, "docs", "PROJECT_ROADMAP.md")
        with open(path, encoding="utf-8") as fh:
            roadmap = fh.read()
        for line in roadmap.splitlines():
            if line.startswith("| ") and "Planned" in line:
                self.assertNotIn("**Complete**", line)

    def test_the_core_is_a_package_and_not_a_twelfth_skill(self):
        folder = os.path.join(ROOT, CORE)
        self.assertTrue(os.path.isdir(folder))
        self.assertTrue(os.path.exists(os.path.join(folder, "__init__.py")))
        self.assertFalse(os.path.exists(os.path.join(folder, "SKILL.md")),
                         "indiacore is shared code, not a skill")
        for mod in CORE_MODULES:
            self.assertTrue(os.path.exists(os.path.join(folder, mod + ".py")), mod)

    def test_the_application_reaches_the_network_only_through_the_transport(self):
        """ADR-02: investintel uses indiacore's guarded transport for every request.

        The same rule phase 3 holds indiacore to, applied to the new package:
        no module imports an HTTP client or a socket directly.
        """
        banned = {"urllib.request", "http.client", "requests", "httpx", "socket",
                  "aiohttp", "urllib3"}
        folder = os.path.join(ROOT, APP)
        for base, dirs, files in os.walk(folder):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for name in files:
                if not name.endswith(".py"):
                    continue
                path = os.path.join(base, name)
                with open(path, encoding="utf-8") as fh:
                    tree = ast.parse(fh.read(), path)
                for node in ast.walk(tree):
                    mods = []
                    if isinstance(node, ast.Import):
                        mods = [a.name for a in node.names]
                    elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                        mods = [node.module] + [node.module + "." + a.name for a in node.names]
                    for mod in mods:
                        self.assertNotIn(mod, banned, "%s imports %s" % (os.path.relpath(path, ROOT), mod))

    def test_the_core_adds_no_dependencies(self):
        """The pack promises nothing to pip install. That has to stay true."""
        allowed = set("""
            __future__ copy csv datetime decimal gzip hashlib importlib io json
            math os random re shutil socket statistics subprocess sys tempfile
            time typing unittest urllib xml zipfile indiacore
        """.split())
        # Parsed rather than matched by regex: a line of prose that happens
        # to begin with "from" is not an import, and the regex version read
        # one in a docstring as a dependency.
        for rel in every_core_python_file():
            with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
                tree = ast.parse(fh.read(), rel)
            for node in ast.walk(tree):
                tops = []
                if isinstance(node, ast.Import):
                    tops = [a.name.split(".")[0] for a in node.names]
                elif isinstance(node, ast.ImportFrom):
                    if node.level:  # a relative import, inside the package
                        continue
                    tops = [(node.module or "").split(".")[0]]
                for top in tops:
                    self.assertIn(top, allowed, "%s imports %s" % (rel, top))

    def test_the_data_layer_is_shaped_as_documented(self):
        folder = os.path.join(ROOT, CORE)
        for name in CORE_PHASE3_MODULES:
            self.assertTrue(os.path.exists(os.path.join(folder, name + ".py")),
                            name)
        for package, modules in ((CORE_PACKAGES[0], MARKETDATA_MODULES),
                                 (CORE_PACKAGES[1], PROVIDER_MODULES)):
            sub = os.path.join(folder, package)
            self.assertTrue(os.path.exists(os.path.join(sub, "__init__.py")),
                            package)
            for name in modules:
                self.assertTrue(
                    os.path.exists(os.path.join(sub, name + ".py")),
                    "%s/%s" % (package, name))
        self.assertTrue(os.path.exists(os.path.join(folder, "DATA.md")))

    def test_the_verified_holiday_directory_stayed_data_only(self):
        """indiacore/data holds the exchange's published lists, not code.

        Phase 3 put its modules in indiacore/marketdata for this reason: the
        data directory is what calendar_in reads and what the provenance test
        below checks.
        """
        data = os.path.join(ROOT, CORE, "data")
        for name in os.listdir(data):
            if name == "__pycache__":
                continue
            self.assertTrue(name.endswith(".json"),
                            "%s is not holiday data" % name)

    def test_only_the_transport_reaches_the_network(self):
        """One place makes requests, which is what keeps the suite offline."""
        allowed = (os.path.join(CORE, "providers", "transport.py"),
                   os.path.join(CORE, "providers", "live_probe.py"))
        for rel in every_core_python_file():
            if rel.endswith(allowed):
                continue
            with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
                src = fh.read()
            for banned in ("urlopen(", "urllib.request", "http.client",
                           "socket.socket"):
                self.assertNotIn(banned, src,
                                 "%s reaches the network directly" % rel)

    def test_no_provider_claims_real_time_or_hides_a_refusal(self):
        """The honesty rules, asserted against the code and not the docs."""
        if ROOT not in sys.path:
            sys.path.insert(0, ROOT)
        from indiacore.providers import registry as registry_mod

        rows = dict((r["provider"], r)
                    for r in registry_mod.default_registry().matrix())
        self.assertEqual(len(rows), 5)
        for name, row in rows.items():
            self.assertFalse(row["realtime"], "%s claims real time" % name)
            if row["auth_required"]:
                self.assertFalse(row["operational"],
                                 "%s needs auth and claims to work" % name)
            if not row["operational"]:
                self.assertEqual(row["kinds"], [],
                                 "%s is not operational and declares work"
                                 % name)
            self.assertTrue(row["notes"], "%s documents nothing" % name)
        self.assertTrue(rows["nse_bhavcopy"]["official"])
        self.assertTrue(rows["bse_bhavcopy"]["official"])
        self.assertFalse(rows["yahoo"]["official"])

    def test_the_cache_never_defaults_into_the_repository(self):
        if ROOT not in sys.path:
            sys.path.insert(0, ROOT)
        saved = os.environ.pop("INDIACORE_CACHE_DIR", None)
        try:
            from indiacore.marketdata import cache as cache_mod
            self.assertFalse(
                os.path.abspath(cache_mod.default_dir()).startswith(
                    os.path.abspath(ROOT)),
                "the cache would be written inside the repository")
        finally:
            if saved is not None:
                os.environ["INDIACORE_CACHE_DIR"] = saved

    def test_the_core_holiday_data_is_verified_and_sourced(self):
        """A calendar with no provenance is a guess with a filename."""
        data = os.path.join(ROOT, CORE, "data")
        files = [f for f in os.listdir(data) if f.endswith(".json")]
        self.assertTrue(files, "no holiday data shipped")
        for name in files:
            with open(os.path.join(data, name), encoding="utf-8") as fh:
                doc = json.load(fh)
            src = doc.get("source") or {}
            self.assertIs(src.get("verified"), True, name)
            for field in ("name", "url", "retrieved_at"):
                self.assertTrue(src.get(field), "%s is missing source.%s" % (name, field))
            self.assertTrue(doc.get("holidays"), name)

    def test_the_india_config_bans_what_the_mandate_bans(self):
        path = os.path.join(ROOT, CORE, "config.india.example.json")
        with open(path) as fh:
            cfg = json.load(fh)
        self.assertEqual(cfg["currency"], "INR")
        for key in ("allow_intraday", "allow_options", "allow_futures",
                    "allow_margin", "allow_mtf", "allow_short", "auto_execute"):
            self.assertIs(cfg[key], False, key)
        self.assertIs(cfg["delivery_only"], True)
        for key in cfg:
            self.assertFalse(key.endswith("_usd"), key)

    def test_frontmatter_name_and_description(self):
        for base, s in [(ROOT, x) for x in SKILLS] + [(LEGACY, x) for x in LEGACY_SKILLS]:
            fm, text = frontmatter(os.path.join(base, s, "SKILL.md"))
            self.assertIn("name: %s\n" % s, fm + "\n", s)
            self.assertRegex(fm, r"description: ", s)
            self.assertGreater(len(fm), 200, "%s description is too thin" % s)
            self.assertGreater(len(text.splitlines()), 60, s)

    def test_order_path_skills_carry_the_safety_rule(self):
        for s in ORDER_PATH:
            _, text = frontmatter(os.path.join(LEGACY, s, "SKILL.md"))
            low = " ".join(text.lower().split())
            self.assertIn("not financial advice", low, s)
            self.assertIn("yes", low, s)
        for s in SKILLS:   # the India skills: research only, never an order
            _, text = frontmatter(os.path.join(ROOT, s, "SKILL.md"))
            low = " ".join(text.lower().split())
            self.assertIn("not financial advice", low, s)
            self.assertIn("never places, modifies or cancels an order", low, s)

    def test_every_command_a_skill_names_exists_in_the_cli(self):
        sys.path.insert(0, ROOT)
        from investintel import cli
        parser = cli.build()
        cmds = set(next(a for a in parser._actions if a.dest == "cmd").choices)
        for s in SKILLS:
            with open(os.path.join(ROOT, s, "SKILL.md"), encoding="utf-8") as fh:
                used = set(re.findall(r"`?iii ([a-z]+)", fh.read()))
            self.assertTrue(used, s)
            self.assertLessEqual(used, cmds, "%s names commands the CLI lacks: %s" % (s, used - cmds))

    def test_plugin_manifest_points_at_the_root_skills(self):
        with open(os.path.join(ROOT, ".claude-plugin", "plugin.json")) as fh:
            plugin = json.load(fh)
        self.assertEqual(plugin["name"], "india-investment-intelligence")
        self.assertEqual(plugin["skills"], "./")
        self.assertIn("never places orders", plugin["description"])
        with open(os.path.join(ROOT, ".claude-plugin", "marketplace.json")) as fh:
            market = json.load(fh)
        self.assertEqual(market["name"], "india-investment-intelligence")
        self.assertEqual(market["plugins"][0]["name"], "india-investment-intelligence")
        self.assertIn("Jake Schincariol", market["description"], "upstream attribution kept")

    def test_readme_is_the_india_project_and_carries_its_sections(self):
        """The README is the India project's, not the upstream pack's.

        Replaced rather than relaxed: the old version asserted the upstream
        reel copy, which stopped being true when this became an India first
        repository with its own identity. The assertions below are stricter
        in the way that now matters, because they hold the README to the
        disclosures the project's honesty depends on.
        """
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as fh:
            raw = fh.read()
        readme = " ".join(raw.split())
        self.assertTrue(raw.startswith("# India Investment Intelligence"))
        for section in ("## Project Vision", "## Current Features",
                        "## Architecture", "## Supported Providers",
                        "## Completed Phases", "## Roadmap",
                        "## Installation", "## Testing",
                        "## Data Limitations", "## Safety",
                        "## Attribution"):
            self.assertIn(section, raw, section)

    def test_the_readme_discloses_the_data_limitations(self):
        """A reader must not have to dig for what the data cannot do."""
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as fh:
            readme = " ".join(fh.read().split())
        for disclosure in (
                "no verified real-time quote provider",
                "Yahoo Finance is unofficial",
                "end-of-day only",
                "ETF classification is incomplete",
                "Future holiday calendars may be unavailable",
                "not an automated trading system"):
            self.assertIn(disclosure, readme, disclosure)

    def test_the_readme_keeps_the_upstream_attribution(self):
        """The MIT licence requires the notice to stay, and so does honesty."""
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as fh:
            readme = fh.read()
        self.assertIn("Jakeschincariol/day-trader-skill", readme)
        self.assertIn("MIT", readme)
        with open(os.path.join(ROOT, "LICENSE"), encoding="utf-8") as fh:
            licence = fh.read()
        self.assertIn("MIT License", licence)
        self.assertIn("Jake Schincariol", licence,
                      "the original copyright notice must not be removed")

    def test_the_readme_cites_real_commits_for_completed_phases(self):
        """Every hash in the README's completed phases must exist in git.

        Replaced at the end of phase 15: the earlier version required later
        phases to be listed as planned. The replacement checks what matters,
        that a completed claim is backed by a commit that exists.
        """
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as fh:
            readme = fh.read()
        completed = readme.partition("## Completed Phases")[2].partition("## Roadmap")[0]
        hashes = re.findall(r"`([0-9a-f]{7})`", completed)
        self.assertIn("137c19e", hashes)
        self.assertIn("a2f3cc2", hashes)
        self.assertGreaterEqual(len(hashes), 15)
        for sha in hashes:
            self.assertTrue(_commit_exists(sha), "%s cited in the README is not a commit" % sha)

    def test_no_em_dashes_and_no_personal_email(self):
        for path in every_text_file():
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
            rel = os.path.relpath(path, ROOT)
            if not rel.startswith(os.path.join("tests", "fixtures")):  # fixtures are real data, kept as published
                self.assertNotIn("\u2014", text, rel)
            self.assertNotIn("jakeschincariol" + "@" + "gmail.com", text, rel)  # built, so this file passes too

    def test_no_v1_only_skill_is_left_behind(self):
        for path in every_text_file():
            rel = os.path.relpath(path, ROOT)
            if rel.startswith("tests" + os.sep) or rel == "README.md":
                continue  # the README points v1 users to the v1 commit
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
            for old in V1_ONLY:
                self.assertNotIn(old, text, rel)

    def test_every_tool_runs_on_python_3_8(self):
        # no 3.9+ only modules or syntax in the tools (the README promises 3.8)
        # indiacore is held to the same floor as the skills it will serve
        files = []
        for s in LEGACY_SKILLS:
            folder = os.path.join(LEGACY, s)
            files.extend(os.path.join("legacy", "us-day-trader", s, f) for f in os.listdir(folder)
                         if f.endswith(".py"))
        files.extend(every_core_python_file())  # the subpackages too
        for rel in files:
            with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
                src = fh.read()
            for bad in ("import zoneinfo", "from zoneinfo", ".removeprefix(", ".removesuffix(",
                        "match ", "list[", "dict[", "tuple["):
                if bad == "match ":
                    self.assertNotRegex(src, r"(?m)^\s+match \w+.*:$", rel)
                elif bad.endswith("["):
                    self.assertNotRegex(src, r"(?<![\w.])%s" % re.escape(bad), rel)
                else:
                    self.assertNotIn(bad, src, rel)

    def test_day_trading_limits_ship_in_the_example_config(self):
        with open(os.path.join(LEGACY, "trader-budget", "config.example.json")) as fh:
            cfg = json.load(fh)
        for k in ("max_loss_per_trade_usd", "max_daily_loss_usd", "max_trades_per_day",
                  "min_reward_risk", "require_stop", "no_entries_after", "flat_by"):
            self.assertIn(k, cfg, k)
        self.assertIs(cfg["require_stop"], True)
        self.assertIs(cfg.get("allow_short", False), False)
        self.assertIs(cfg.get("allow_margin", False), False)

    def test_paper_trading_is_the_default(self):
        with open(os.path.join(LEGACY, "trader-budget", "config.example.json")) as fh:
            cfg = json.load(fh)
        self.assertIs(cfg["paper"], True)
        self.assertIs(cfg.get("allow_options", False), False)


if __name__ == "__main__":
    unittest.main()
