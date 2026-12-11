# Architecture

This document records how the system is built and why. Each decision names
the facts that drove it. Decisions are numbered so that later documents and
commit messages can refer to them.

## Layers

```
                 +-------------------------------------------------+
  user           |  iii CLI          dashboard (FastAPI + static UI) |
                 +-------------------------------------------------+
  decisions      |  agents/  eleven research agents + orchestrator  |
                 |  reports/ daily plan, stock report, audit         |
                 +-------------------------------------------------+
  engines        |  fundamentals/  technicals/  screener/  news/     |
                 |  macro/  portfolio/  risk/  quant/                |
                 +-------------------------------------------------+
  data           |  investintel.sources (universe, fundamentals,     |
                 |  news, macro)   investintel.prices (price store)  |
                 +-------------------------------------------------+
  foundation     |  indiacore: calendar, symbols, INR money,         |
                 |  provenance, market data service, providers,      |
                 |  the one network transport                        |
                 +-------------------------------------------------+
  storage        |  SQLite + files under III_HOME (outside the repo) |
                 +-------------------------------------------------+
```

`indiacore` (phases 2 and 3) is unchanged in role: it is the market
foundation, standard library only, Python 3.8 floor, and its repository
tests still hold it to that. `investintel` (phases 4 to 15) is the
application built on it.

## Decisions

### ADR-01: a second package with third-party dependencies

The original roadmap kept everything to the standard library. The owner
authorised reconsidering that. The analytics in phases 5, 8 and 13
(rolling-window indicators over thousands of series, covariance shrinkage,
constrained optimisation, walk-forward model evaluation) are exactly what
NumPy, pandas, SciPy and scikit-learn exist for, and hand-written versions
would be slower and less trustworthy.

Decision: `indiacore` stays standard library only. A new package,
`investintel`, may depend on:

| Dependency | Why | Licence |
| --- | --- | --- |
| numpy | vectorised numerics | BSD-3 |
| pandas | time series alignment and resampling | BSD-3 |
| scipy | root finding (XIRR, reverse DCF), SLSQP optimisation | BSD-3 |
| scikit-learn | ML baselines, Ledoit-Wolf shrinkage, calibration | BSD-3 |
| fastapi + uvicorn | local dashboard API | MIT / BSD-3 |
| pydantic | validated settings and API schemas | MIT |
| httpx | FastAPI's test client only (dev) | BSD-3 |
| pytest | test runner (dev) | MIT |

Rejected: SQLAlchemy (the schema is small and sqlite3 with explicit
migrations is enough), Polars (pandas is already required and adequate at
this data size), XGBoost/LightGBM (scikit-learn's HistGradientBoosting covers
gradient boosting without a native dependency), PyTorch and transformer
models (no data volume that would justify them, see ADR-09), React with a
build step (see ADR-07).

Python floor for `investintel`: 3.10. Verified on 3.14.

### ADR-02: all network access goes through the indiacore transport

Every new source (index constituent files, fundamentals, RSS, macro series)
uses `indiacore.providers.transport.HttpTransport`, which enforces HTTPS, a
declared host list, a timeout, a size limit and header-free errors. Tests
inject `FixtureTransport`. A repository test asserts that no module in
`investintel` imports `urllib.request`, `http.client`, `requests`, `httpx`
or `socket` directly.

One documented exception: the optional LLM narrative (ADR-06) uses the
official `anthropic` SDK, which has its own HTTPS client. It is an optional
extra, imported only when the owner enables narratives in the profile and
sets `ANTHROPIC_API_KEY`, and the key is read from the environment only.

### ADR-03: private data lives under III_HOME, never in the repository

`III_HOME` defaults to `%LOCALAPPDATA%\IndiaInvestmentIntelligence` on
Windows and `~/.local/share/india-investment-intelligence` elsewhere. The
path is refused if it resolves inside the repository. The portfolio
database, backups, reports, the price store, caches, model artefacts and
logs all live there. `.gitignore` additionally ignores `*.db`, `*.sqlite`
and `.env`, as a second line of defence.

### ADR-04: SQLite with numbered migrations

One database file, `iii.db`, holds the portfolio, transactions, cash
ledger, snapshots, the price store, fundamentals, news, scan runs, agent
runs, recommendations and model registry. Migrations are numbered SQL
scripts applied in order and recorded in `schema_migrations`. Money is
stored as integer paise, as in `indiacore.money`.

### ADR-05: data sources, verified before use (11 December 2026)

| Need | Source | Status | Notes |
| --- | --- | --- | --- |
| Index constituents | `nsearchives.nseindia.com/content/indices/ind_*list.csv` | official, works | NIFTY 50/100/200/500 and more; symbol, ISIN, NSE industry. No weights |
| Equity master | `nsearchives.nseindia.com/content/equities/EQUITY_L.csv` | official, works | every NSE-listed equity, series, ISIN, face value |
| ETF master | `nsearchives.nseindia.com/content/equities/eq_etfseclist.csv` | official, works | ETF symbol and underlying. Fixes the phase 3 ETF classification gap |
| Daily prices | Yahoo chart via indiacore; NSE/BSE bhavcopy | unofficial / official | Yahoo carries adjusted close and dividend and split events |
| Fundamentals | Yahoo `ws/fundamentals-timeseries` | unofficial, works | about 4 annual periods and 5 quarters. No filing dates, basis not stated |
| Fundamentals | manual CSV/JSON import | always available | for anything Yahoo lacks |
| Promoter holding, pledge, GNPA, NNPA, CASA, CAR, PCR | none programmatic | **unavailable** | NSE and BSE APIs answer 403. Manual import only |
| Corporate filings, XBRL | NSE/BSE corporate APIs | **unavailable** | 403 to a plain client; not bypassed |
| News | Yahoo per-ticker RSS, Economic Times and Mint market RSS, RBI press releases RSS | public RSS, works | headlines and links only |
| Macro | Yahoo chart: ^NSEI, ^BSESN, ^NSEBANK, ^INDIAVIX, sector indices, INR=X, BZ=F, ^GSPC, ^TNX, GC=F | unofficial, works | |
| FII/DII flows | NSE API | **unavailable** | 403 |
| CPI, GDP, repo rate series | no verified free API | **unavailable** | RBI press releases are ingested as news events instead |
| Yahoo quoteSummary | | **unusable** | HTTP 401 without a session crumb. Not worked around |

### ADR-06: agents are deterministic programs; an LLM is optional narrative

Each of the eleven agents is a separate class with its own input schema,
the engine functions it is allowed to call, an output schema, evidence
requirements and failure behaviour. Every number an agent reports comes from
a tested engine. The orchestrator records what actually ran. When an LLM
provider is configured, it may only write a narrative over the structured
findings, its output is labelled as such, and it cannot change a
recommendation, a number or a gate. With no LLM configured, nothing is
simulated: the narrative field is absent and the report says so.

### ADR-07: dashboard without a JavaScript build step

The dashboard is FastAPI serving JSON plus a static single-page interface
written in plain ES modules and CSS, with charts drawn as inline SVG. No
CDN, no npm install, no bundler. Reasons: local-first and offline, one
language toolchain for the owner to maintain on Windows, nothing to fetch at
runtime, and the interface is a set of tables and charts that does not need
a component framework. Node is not required to run or test the product.

### ADR-08: bars are adjusted from Yahoo's adjusted close, never silently

Indicators, risk and backtests use a series adjusted by the ratio
`adj_close / close` applied to OHLC. A day-on-day move beyond the
phase 3 split threshold that the adjustment does not explain marks the
series `unadjusted_corporate_action`, and technical indicators refuse to
compute over it rather than computing a misleading value.

### ADR-09: quantitative models must earn their place

Point-in-time fundamentals are not available (Yahoo gives about four years
without filing dates), and historical index membership is not available
(the constituent file is today's list). The quantitative layer therefore:

* trains only on price-derived features, which are available at every
  historical decision date;
* states survivorship bias in every result, because the universe is today's
  NIFTY 500;
* uses walk-forward evaluation with a purge gap equal to the label horizon;
* promotes a model only if it beats the simple baselines out of sample, is
  calibrated, and is stable across folds. A model that fails is recorded as
  rejected and is not used by the agents.

### ADR-10: no execution path

There is no code that places, modifies or cancels an order with any broker.
The profile schema refuses `auto_execute`, intraday, F&O, margin, MTF and
leverage. Recommendations are research for a person to act on manually in
Groww, after which the person records the transaction.

### ADR-11 to ADR-15: the Claude Code-native layer (V2)

Claude Code is the primary interface; the deterministic agents become tools;
subagents never write files; evidence IDs are scoped to a run; agent
execution is evidenced by SubagentStart/Stop hooks. See
[RESEARCH_ARCHITECTURE.md](RESEARCH_ARCHITECTURE.md).
