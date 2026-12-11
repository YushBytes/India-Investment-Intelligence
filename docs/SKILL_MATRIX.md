# Skill capability matrix

Phase 11 examined each of the eleven inherited skills individually. They
now live in `legacy/us-day-trader/` with their attribution and their tests,
and the plugin exposes six India research skills that drive the tested
`investintel` engine through the `iii` command line.

## Inherited skills

| Skill | Original purpose | Classification | Where its useful part lives now |
| --- | --- | --- | --- |
| trader-scanner | Nasdaq symbol directory, intraday breakout scans | Architectural replacement | `investintel.screener` (NSE universes, ten stages, coverage reporting); skill **india-discover**. Its "No setups" on a dead feed is what motivated the failed/excluded/ranked separation |
| trader-news | Yahoo headlines and SEC 8-K filings | Indian adaptation | `investintel.news` (ET, Mint, RBI and Yahoo RSS, event rules, sentiment, conflicts); used by **india-research** and **india-plan**. NSE/BSE announcement APIs answer 403 and are not used |
| trader-analyst | SEC EDGAR XBRL earnings | Architectural replacement | `investintel.fundamentals` (Yahoo timeseries plus manual import, sector-aware metrics, valuation); skill **india-research** |
| trader-alerts | Intraday stop, target and opening-bell alerts on NYSE hours | Indian adaptation | `investintel.alerts` (entry zone, maximum price, invalidation, review date on NSE end-of-day closes); skill **india-alerts** |
| trader-entry | Opening-range breakout timing on 1 to 5 minute bars | Incompatible with the profile (intraday) | Deprecated. The idea of a defined entry is kept as the technicals entry zone and maximum acceptable price |
| trader-exit | Intraday stop and 2R target | Incompatible with the profile (intraday) | Deprecated. Replaced by the invalidation level and review date attached to every recommendation |
| trader-timemachine | 10,000 simulated intraday sessions | Architectural replacement | `investintel.quant` (walk-forward validation and historical portfolio backtests on daily data) |
| trader-risk | Per-trade and daily loss limits for day trades | Architectural replacement | `investintel.risk` (portfolio risk, stress tests) and the profile limits; enforced by the risk agent and the reviewer |
| trader-budget | Share sizing for one bracket order | Architectural replacement | `investintel.risk.allocation` (whole-share plans from settled cash, charges, reserve, position and sector limits) |
| trader-broker | Order placement through Alpaca, with approval | Incompatible (execution) | Deprecated. No execution path exists anywhere (ADR-10). The owner records trades they placed themselves |
| trader-pelosi | US congressional STOCK Act disclosures | Incompatible (no Indian analogue) | Deprecated, not ported. The nearest Indian signal, promoter transactions and pledges, appears as a news event type and as manually imported pledge data |

US assumptions removed from the product path: NYSE hours and holidays, the
US daylight-saving rule, SEC EDGAR, Nasdaq symbol directories, USD-named
configuration, intraday bars as the unit of decision, and Alpaca.

## India skills

| Skill | Commands | Engine modules | Tested by |
| --- | --- | --- | --- |
| india-market | `iii market` | `macro.market`, `agents` (market intelligence) | `test_investintel_news_macro.py`, `test_investintel_agents.py` |
| india-discover | `iii scan` | `screener`, `sources.universe` | `test_investintel_screener.py` |
| india-research | `iii analyze`, `iii fundamentals import` | `fundamentals`, `technicals`, `news`, `agents` | `test_investintel_fundamentals.py`, `test_investintel_technicals.py`, `test_investintel_agents.py` |
| india-portfolio | `iii portfolio`, `iii cash` | `portfolio` | `test_investintel_portfolio.py`, `test_investintel_app.py` |
| india-plan | `iii plan`, `iii report` | `agents.orchestrator`, `risk`, `reports` | `test_investintel_agents.py`, `test_investintel_app.py` |
| india-alerts | `iii alerts` | `alerts` | `test_investintel_app.py` |

`tests/test_repo.py` checks that every `iii` command a skill tells Claude to
run exists in the command-line parser, so a skill cannot drift away from the
code it drives.
