# Implementation tracker

The resumable record of the phase 4 to 15 build. Read this first after any
interruption. Architecture decisions are in [ARCHITECTURE.md](ARCHITECTURE.md).

**Branch:** `india-migration`
**Interpreter used for verification:** Python 3.14 (`py -3.14`), Windows 11.
**Baseline at start (11 December 2026):** HEAD `4ada352`, 798 tests passing.

## Status

| Phase | Name | Status |
| --- | --- | --- |
| 4 | Fundamentals and valuation | done (`7d90f0d`, `047b05b`) |
| 5 | Technical analysis | done (`78b9117`) |
| 6 | Scanner and screener | done (`44c379f`) |
| 7 | Portfolio management | done (`7473bfd`) |
| 8 | Risk and allocation | done (`310d473`) |
| 9 | News, sentiment, macro | done (`9f46c09`) |
| 10 | Multi-agent decision engine | done (`28fb906`) |
| 11 | Inherited skill migration | done (`15d0a94`) |
| 12 | CLI, reports, dashboard | done (`cbbff89`) |
| 13 | Quant research and backtesting | done (`dda5d19`) |
| 14 | Performance, reliability, security | done (`a32e469`) |
| 15 | Documentation, deployment, release | done (`608086c`, `6aef820`, docs) |

## Completed tasks

- Inspected repository, branch, remotes, tests (798 passing).
- Verified external sources live (ADR-05).
- Fixed a phase 3 defect: `validate_bar` raised on 29 February bars
  (commit `810c682`).
- Wrote ARCHITECTURE.md with ADR-01 to ADR-10.
- Phase 4: statements, Yahoo and manual sources, metrics, sector routing,
  valuation (multiples, DCF, reverse DCF, residual income), analysis API.
  Found and flagged real provider inconsistencies (HDFC Bank equity).
- Phase 5: price store (Yahoo history validated bar by bar, NSE bhavcopy
  daily append, re-base detection), indicators, structure, report.
- Phase 6: NSE universes (NIFTY 50 to Total Market, all NSE equities, ETFs),
  12 strategies, ten-stage pipeline with failed/excluded/ranked separation.
  Live NIFTY 50 scan: 50 of 50 analysed, 40 ranked. Found that a Yahoo
  fundamentals request window ending in 2100 returns empty series; fixed.

- Phase 7: ledger (FIFO, T+1, splits/bonuses, duplicates), import, XIRR/TWR,
  benchmark replay, ETF overlap, unrecorded corporate action detection.
- Phase 8: dated cost/tax schedule verified against groww.in/pricing,
  risk metrics, stress tests, allocation, whole-share planner.
- Phase 9: RSS news (ET, Mint, RBI, Yahoo), events, lexicon sentiment,
  macro series, breadth, regime with evidence.
- Phase 10: eleven agents, orchestrator, reviewer, audit trail, optional
  LLM narrative (not exercised live).
- Phase 13: features, walk-forward with purge, promotion rules, backtester.
  Live result on NIFTY 500 (499 symbols, 63,169 labelled rows, 14 folds):
  random forest passed every statistical rule (AUC 0.544 vs momentum 0.524)
  but is EXPERIMENTAL because the universe is survivorship-biased; no model
  approved. Equal-weight today's members beat NIFTY 50 by 11.0 pp a year
  since 2013, an estimate of that bias.

## Pending tasks

See the status table. Each phase lists its acceptance criteria in its
section below when it starts.

## Known limitations (running list)

- No programmatic source for promoter holding, pledging, GNPA, NNPA, CASA,
  CAR or PCR. Manual import only.
- Fundamentals: about four annual periods and five quarters; no filing
  dates; consolidated or standalone basis not stated by the provider.
- No FII/DII, CPI, GDP or repo-rate series.
- Index constituent files carry no weights, so ETF look-through is by
  membership, not weight.

## External dependencies and blockers

- Yahoo Finance endpoints are unofficial and may change without notice.
- Optional LLM narrative needs an API key the owner supplies; never required.

## Final state (11 December 2026)

- 1,004 tests passing offline; lint clean; pip-audit clean on the pins.
- setup.ps1 -Dev verified in a fresh virtual environment.
- End-to-end acceptance on a fresh data folder with live data and the
  FICTIONAL sample portfolio: doctor --live, update (NIFTY 50, 0
  fundamentals unavailable, 95 news items), import (7 rows), cash, plan
  (35 s), HTML report, alerts, performance, backup. Two defects found and
  fixed (6aef820): TWR across bonuses, limit price wording.
- No forecasting model approved (point-in-time universe unavailable).
- The dashboard pages were not rendered in a browser; every endpoint was
  verified against a live server.

## Next action

Push india-migration to origin and check the CI run. Remaining work is
data-dependent and listed in README "Roadmap".
