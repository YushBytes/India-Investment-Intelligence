# India Investment Intelligence

A local, private investment research and portfolio intelligence system for
Indian equity investors: NSE-wide screening, company fundamentals and
valuation, technical analysis, news and macro context, a private portfolio
ledger, risk and capital allocation, eleven research agents with an
independent reviewer, honestly validated quantitative research, a command
line, and a local dashboard.

**It is research for you to evaluate, not investment advice, and it is not
an automated trading system. It never places, modifies or cancels an order.**
You act on its research yourself in your broker app (Groww, for its owner)
and record what you did.

- [Daily research with Claude Code](docs/DAILY_RESEARCH_GUIDE.md): the primary way to use it (V2)
- [User guide](docs/USER_GUIDE.md): install, daily routine, every command
- [Research architecture](docs/RESEARCH_ARCHITECTURE.md), [protocol](docs/RESEARCH_PROTOCOL.md),
  [agent audit](docs/AGENT_AUDIT.md), [agent matrix](docs/AGENT_CAPABILITY_MATRIX.md),
  [data sources](docs/DATA_SOURCE_REGISTRY.md)
- [Architecture](docs/ARCHITECTURE.md): layers and decisions (ADR-01 to ADR-10)
- [Performance](docs/PERFORMANCE.md): measured figures
- [Skill matrix](docs/SKILL_MATRIX.md): what happened to the inherited skills
- [Roadmap](docs/PROJECT_ROADMAP.md) and [implementation tracker](docs/IMPLEMENTATION_TRACKER.md)

## Using it: open Claude Code and ask (V2)

Open the repository in Claude Code and type an investment question in plain
English, for example:

> Analyse today's Indian stock market comprehensively, review my portfolio,
> systematically screen the NIFTY 500, execute all relevant research agents,
> verify current financial information and give me the best
> research-supported investment action plan for my available capital.

`CLAUDE.md` routes the request to one of ten skills (`.claude/skills/`). The
session checks the IST time, NSE session and data freshness, and confirms
your cash. It screens the whole universe with the tested screener, then
launches twelve specialised Claude subagents (`.claude/agents/`) in
parallel where they are independent:

- market and macroeconomic intelligence;
- stock screening;
- fundamental, technical, valuation, news and quantitative research;
- portfolio and risk;
- an independent critical reviewer and a chief strategist.

Each agent records its findings with cited, registered evidence, and the
twelve deterministic quality gates check every proposed action. A
SubagentStart/Stop hook records which agents actually ran, and the result
is a fourteen-section report. No server, dashboard or separate API key is
needed. The `iii` command line and the dashboard still work as before.

## Project Vision

Answer the questions a long-term Indian investor actually asks, with
evidence, and say so when the evidence is not good enough:

- What is the market doing today, and which sectors are strengthening?
- Which companies across the NSE are high quality at a defensible price?
- Should I buy, accumulate, hold, wait, reduce, sell or avoid, and at what
  price does the idea stop being valid?
- Is this stock genuinely better than simply owning NIFTYBEES?
- Is my portfolio too concentrated, and how should I deploy new cash?
- How have my decisions and the system's recommendations performed?

The system optimises for research quality and capital preservation, not for
producing a BUY every day. Holding cash or staging into an index ETF is a
legitimate answer, and it gives that answer when no stock passes every gate.

## Current Features

| Area | What it does |
| --- | --- |
| Market data | `indiacore`: NSE/BSE calendars, symbols, INR money, provenance, Yahoo and the exchanges' end-of-day bhavcopy files, validation, freshness and caching |
| Price store | 20 years of validated daily history per symbol, whole-market daily updates from one NSE bhavcopy request, re-base and corporate-action detection |
| Fundamentals | Statements from Yahoo plus manual import; growth, margins, ROE/ROCE/ROIC, leverage, liquidity, cash conversion, earnings quality; lender ratios for banks and NBFCs; provider-inconsistency checks |
| Valuation | P/E, P/B, EV multiples, PEG, yields, peer percentiles, own-history P/E, DCF with scenarios and sensitivity, reverse DCF, residual income for financials; every assumption labelled |
| Technicals | Validated indicators (RSI checked against an independent Wilder implementation), structure, relative strength, multi-timeframe trend, entry zone and invalidation level |
| Screener | Ten stages over NIFTY 50 to NIFTY Total Market, every NSE equity, ETFs or a watchlist; 12 strategies; failures, exclusions and rankings kept apart; "analysed N of M" always reported |
| Portfolio | Private ledger (FIFO, T+1 settlement, splits, bonuses, duplicates), CSV import with column mapping, XIRR, time-weighted return, NIFTYBEES replay of your own cash flows, ETF overlap, unrecorded corporate-action detection |
| Risk and allocation | Volatility, beta, drawdown, Sharpe/Sortino/Calmar, VaR and expected shortfall, stress tests, Ledoit-Wolf covariance; whole-share purchase plans with charges, reserve and limits; dated, editable charge and tax schedule |
| News and macro | ET, Mint, RBI and Yahoo RSS; event detection; lexicon sentiment; 24 index, sector, currency, commodity and global series; breadth; regime with evidence |
| Agents | Eleven deterministic agents, an orchestrator with timeouts and failure isolation, ten quality gates, a reviewer that can only downgrade, a full audit trail |
| Quant | Point-in-time features, walk-forward validation with purging, baselines, promotion rules, realistic backtests with survivorship-bias reporting |
| Claude Code research (V2) | `CLAUDE.md` routing, ten workflow skills, twelve least-privilege subagents, session and freshness check, evidence registry with source tiers and injection screening, twelve quality gates, report checks, hook-verified agent execution, private research memory and thesis follow-up |
| Interfaces | `iii` command line, Markdown/HTML/JSON/CSV reports, local FastAPI dashboard, six `india-*` plugin skills, end-of-day alerts |

## Architecture

```
  Claude Code: CLAUDE.md -> skills -> 12 subagents   (primary, V2)
  research support: session, evidence, gates, memory, hooks, report checks
  -----------------------------------------------------------------------
  iii CLI  |  dashboard (FastAPI + plain JS)  |  Claude skills (india-*)
  -----------------------------------------------------------------------
  agents: market, fundamental, technical, valuation, scanner, news,
          quant, portfolio, risk, critical reviewer, strategy
  -----------------------------------------------------------------------
  engines: fundamentals  technicals  screener  portfolio  risk  news
           macro  quant  reports  alerts
  -----------------------------------------------------------------------
  data:    universe (NSE files)  fundamentals  news RSS  macro series
           price store
  -----------------------------------------------------------------------
  indiacore: calendar, symbols, money, provenance, market data service,
             providers, the one guarded network transport
  -----------------------------------------------------------------------
  storage: SQLite and files under III_HOME, never inside the repository
```

`indiacore/` (phases 2 and 3) stays standard library only. `investintel/`
(phases 4 to 15) is the application and uses NumPy, pandas, SciPy,
scikit-learn, Pydantic and FastAPI; the reasons are in
[ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Supported Providers

Every source was verified against the live endpoint before its adapter was
written. `python -m indiacore.providers.live_probe` and `iii doctor --live`
re-check them.

| Source | Official | Used for | Notes |
| --- | --- | --- | --- |
| Yahoo chart | no | daily history, index and macro series, splits | unofficial; split-adjusted close plus a dividend-adjusted close |
| Yahoo fundamentals timeseries | no | statements | about four annual periods and five quarters; basis not stated |
| NSE bhavcopy | **yes** | whole-market end-of-day prices | end-of-day only, unadjusted |
| BSE bhavcopy | **yes** | BSE end-of-day prices | end-of-day only |
| NSE index constituent, equity and ETF files | **yes** | universes, industries, ETF list | today's lists; no weights, no history |
| Economic Times, Mint RSS | no | market headlines | headlines and links only |
| RBI press releases RSS | **yes** | monetary policy and regulatory events | |
| Yahoo per-ticker RSS | no | company headlines | |
| Manual CSV/JSON import | n/a | anything else | promoter holding and pledge, GNPA, NNPA, CASA, CAR, PCR, forward EPS |
| NSE and BSE quote and announcement APIs | yes | **not used** | HTTP 403 to a plain client; not circumvented |

**Yahoo Finance is unofficial.** An undocumented endpoint with no published
delay, no service level and no guarantee of continued access; nothing from it
is ever classified as a live price. **NSE and BSE bhavcopy data is end-of-day
only**: the file exists after the session closes.

## Completed Phases

| Phase | Name | Commits |
| --- | --- | --- |
| 1 | Repository audit | audit only |
| 2 | India market foundation | `137c19e` |
| 3 | Indian market data infrastructure | `a2f3cc2`, fix `810c682` |
| 4 | Fundamentals and valuation | `7d90f0d`, `047b05b` |
| 5 | Technical analysis | `78b9117` |
| 6 | Scanner and screener | `44c379f` |
| 7 | Portfolio management | `7473bfd` |
| 8 | Risk and allocation | `310d473` |
| 9 | News, sentiment and macro | `9f46c09` |
| 10 | Multi-agent decision engine | `28fb906` |
| 11 | Inherited skill migration | `15d0a94` |
| 12 | CLI, reports and dashboard | `cbbff89` |
| 13 | Quantitative research and backtesting | `dda5d19` |
| 14 | Performance, reliability and security | `a32e469` |
| 15 | Documentation, deployment and release | `608086c` and the documentation commit that follows it |

## Roadmap

All fifteen planned phases are complete, and the V2 Claude Code-native
upgrade is tracked in
[CLAUDE_NATIVE_IMPLEMENTATION_TRACKER.md](docs/CLAUDE_NATIVE_IMPLEMENTATION_TRACKER.md). Work that remains, because it
depends on data or access this project does not have:

- a point-in-time universe (historical index membership and delisted
  stocks), without which no forecasting model can be approved;
- a licensed real-time or exchange data feed;
- programmatic shareholding (promoter pledge) and bank asset-quality data;
- FII/DII flows, CPI, GDP and repo-rate series from a verified source;
- 2027 exchange holidays, once NSE publishes its circular;
- a labelled Indian financial-news dataset to validate sentiment.

## Installation

Windows PowerShell, Python 3.13 or 3.14:

```powershell
git clone https://github.com/YushBytes/India-Investment-Intelligence.git
cd India-Investment-Intelligence
git checkout india-migration
.\setup.ps1          # -Dev also runs the tests and the dependency audit
.\start.ps1          # dashboard at http://127.0.0.1:8765
```

Elsewhere: `python -m venv .venv`, `pip install -r requirements.txt`,
`pip install --no-deps -e .`, then `iii doctor`.

Private data goes to `%LOCALAPPDATA%\IndiaInvestmentIntelligence` (or
`III_HOME`), never into the repository. See the
[user guide](docs/USER_GUIDE.md) for the daily routine and every command.

## Testing

```powershell
python -m pytest -q          # offline and deterministic: 1,100+ tests
python -m ruff check investintel
python -m pip_audit -r requirements.txt
python -m investintel.bench  # performance on your stored data
```

The suite never reaches the network: every provider takes a transport and
the tests pass recorded responses. GitHub Actions runs the tests on Windows
and Linux with Python 3.13 and 3.14, plus lint, a dependency audit, a
dashboard syntax check and a packaging check; live source checks run only on
manual request.

## Data Limitations

- **There is no verified real-time quote provider.** Prices are end-of-day
  or delayed and always shown with their date.
- **Yahoo Finance is unofficial** and may change without notice.
- **NSE and BSE bhavcopy data is end-of-day only.**
- **Fundamentals are thin**: about four years, no filing dates (SEBI
  deadlines are used as a conservative point-in-time date), basis not
  stated. Provider contradictions occur (for example HDFC Bank's equity
  moving -29% then +46% across consecutive quarters) and are flagged.
- **No programmatic promoter pledge, GNPA, CASA or capital adequacy data**;
  these are manual imports.
- **ETF classification is incomplete** from price providers; NSE's ETF file
  is used instead, and ETF look-through is by index membership because no
  free source publishes weights.
- **Survivorship bias**: index files are today's members, so every backtest
  is optimistic and no model is approved for recommendations.
- **Future holiday calendars may be unavailable**: only verified years ship
  (2026), and an unverified year raises rather than guessing.
- **News sentiment** is a lexicon baseline not validated on Indian news.

## Safety

**This is an investment research and decision-support tool. It is not an
automated trading system.**

- No code path places, modifies or cancels an order (ADR-10). No broker
  credentials are requested or stored.
- The profile schema refuses automatic execution, intraday trading, futures
  and options, margin, MTF, leverage and short selling.
- External content (news, filings) is untrusted data and never acted on.
- The dashboard binds to 127.0.0.1; any other address requires a token.
- Logs redact secrets, amounts and quantities.
- Nothing here is financial advice. Investment decisions and their
  consequences are the user's own.

## Attribution

This project began as a migration of
[Jakeschincariol/day-trader-skill](https://github.com/Jakeschincariol/day-trader-skill),
an MIT-licensed pack of eleven US day-trading skills for Claude. Its history
is preserved as the first commit, its eleven skills are kept with their tests
in [legacy/us-day-trader](legacy/us-day-trader), and its MIT licence and
copyright notice are retained unchanged in [LICENSE](LICENSE).

## Licence

MIT. See [LICENSE](LICENSE). Copyright for the original day-trading skill pack
remains with its author, as the MIT licence requires.
