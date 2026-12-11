# User guide

How to install, run and rely on India Investment Intelligence day to day.
It is written for the person using the product, not for a developer.

The product is research for you to evaluate. It is not investment advice,
and it never places, modifies or cancels an order. You place orders yourself
in Groww (or any broker), then record them here.

## 0. The primary way: ask Claude Code

Since V2, the main interface is Claude Code itself: open the repository,
start `claude`, and ask in plain English. See
[DAILY_RESEARCH_GUIDE.md](DAILY_RESEARCH_GUIDE.md) for the routine and
example requests. The commands below remain available, and the research
agents use them as their tools.

## 1. Install (Windows)

You need Python 3.13 or 3.14 from python.org (tick "Add python.exe to PATH"
or use the `py` launcher), and Git.

```powershell
git clone https://github.com/YushBytes/India-Investment-Intelligence.git
cd India-Investment-Intelligence
git checkout india-migration
.\setup.ps1            # add -Dev to also run the test suite and the dependency audit
```

`setup.ps1` creates `.venv` inside the project, installs the pinned
dependencies, creates your private data folder and runs `iii doctor`. If
PowerShell refuses to run scripts, run once:
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

In the commands below, `iii` means `.venv\Scripts\iii.exe` (or just `iii`
after activating with `.venv\Scripts\Activate.ps1`).

### Where your data lives

Everything private (portfolio, cash, prices, reports, logs, backups, models)
is under `%LOCALAPPDATA%\IndiaInvestmentIntelligence`. Set the environment
variable `III_HOME` to use another folder. A folder inside the project is
refused, so private data cannot end up in git.

## 2. First run

```powershell
iii update --universe nifty500     # about 8 minutes the first time; later runs are quick
iii cash set 25000                 # the balance Groww shows you
iii portfolio import my-trades.csv --dry-run
iii portfolio import my-trades.csv
.\start.ps1                        # dashboard at http://127.0.0.1:8765
```

## 3. Daily routine

1. `.\start.ps1` (or `iii update --prices-only`) after the market closes.
2. Confirm cash: `iii cash set <amount>`.
3. Read the market: Market page, or `iii market`.
4. Run the plan: Plan page, "Run full research", or `iii plan`.
5. Read "What to do". Every purchase has an entry range, a maximum price, a
   quantity and an invalidation level; it is only valid inside its range.
6. Place any orders yourself in Groww.
7. Record what you actually did: Portfolio page, or
   `iii portfolio add TCS BUY --quantity 3 --price 3200 --charges 23.6 --date 2026-12-11`.
8. Check alerts on later days: `iii alerts`.

## 4. Recording your portfolio

| Event | Command |
| --- | --- |
| Buy | `iii portfolio add SBIN BUY --quantity 10 --price 812.5 --charges 15 --date 2026-12-11` |
| Sell | `iii portfolio add SBIN SELL --quantity 5 --price 860 --charges 32 --date 2027-01-20` |
| Dividend received | `iii portfolio add ITC DIVIDEND --amount 160 --date 2026-06-10` |
| Bonus 1:1 | `iii portfolio add HDFCBANK BONUS --ratio 1:1 --date 2025-08-26` |
| Split 1 into 2 | `iii portfolio add RELIANCE SPLIT --ratio 2:1 --date 2024-10-28` |
| Cash | `iii cash set 25000`, `iii cash deposit 5000`, `iii cash withdraw 2000` |
| Review | `iii portfolio show`, `iii portfolio perf` |
| Undo | `iii portfolio txns`, then `iii portfolio delete --id N` |

Rules the ledger enforces: whole shares only; you cannot sell more than you
held on that date; the same transaction cannot be recorded twice (use
`--order-id` for genuinely separate fills); sale proceeds settle T+1 and are
not counted as available cash until then.

**Importing a broker export.** Start from
`investintel/data/transactions_template.csv`. For a Groww or other export,
map its column names:

```powershell
iii portfolio import export.csv --map "Trade Date=date,Symbol=symbol,Type=type,Quantity=quantity,Price=price" --dry-run
```

No Groww export layout is assumed by the software, because none has been
verified; always dry-run first and read the rejected rows.

**Unrecorded splits and bonuses.** If a holding's recorded cost is far from
the split-adjusted price on the day you bought it, the portfolio view warns
you and the plan holds that position until you record the corporate action.

## 5. Screening and research

```powershell
iii scan --universe nifty500 --strategy qarp
iii scan --universe niftymidcap150 --strategy growth --top 15
iii analyze TCS
```

Universes: nifty50, niftynext50, nifty100, nifty200, nifty500,
niftymidcap150, niftysmallcap250, niftymicrocap250, niftytotalmarket,
niftybank, niftyit, niftyfmcg, nse_all, etfs, watchlist.

Strategies: quality, value, growth, garp, momentum, qarp, dividend,
turnaround, earnings_acceleration, low_volatility, sector_rotation,
long_term_accumulation. Their weights are interpretable defaults, not fitted
to past returns.

Every scan reports "analysed N of M". A stock whose data could not be
fetched is listed as failed, never as a filter result.

## 6. How a recommendation is made

Eleven agents each do one job: market intelligence, fundamental research,
technical analysis, valuation, market scanner, news and sentiment,
quantitative models, portfolio management, risk management, an independent
critical reviewer and the strategy agent. A BUY must pass ten gates
(sufficient data, freshness, business quality, defensible valuation, a
thesis, an explicit downside, portfolio suitability, a feasible order,
independent review, and an edge over simply owning NIFTYBEES). The reviewer
can only downgrade. When nothing passes, the plan says to hold cash or stage
into NIFTYBEES. The Agents page shows every agent's evidence and the tools
it actually used.

## 7. Settings

`iii profile show`; change with `iii profile set max_position_pct=12
cash_reserve_pct=10 risk_tolerance=conservative` (numbers and lists are read as JSON), or
on the Settings page. Automatic execution, intraday, F&O, margin, MTF,
leverage and short selling cannot be enabled.

Charges and tax come from `investintel/data/cost_schedule.json`, verified
against groww.in/pricing on 11 December 2026. When rates change, store a
corrected schedule as the `cost_schedule` setting.

## 8. Quantitative research and backtesting

```powershell
iii models train --horizon 6        # needs the NIFTY 500 price history stored
iii models list
```

Models are validated walk-forward against simple baselines. No model is
used in recommendations unless it passes every rule, including a
point-in-time universe, which is not available from free sources. So far
none is approved, and the quantitative agent abstains. Backtests print a
survivorship-bias estimate; compare strategies with the equal-weight
universe, not the index.

## 9. Manual data the providers do not have

Promoter holding and pledge, GNPA, NNPA, CASA, capital adequacy, provision
coverage and forward EPS have no free programmatic source. Import them with
their source from NSE/BSE filings or the company's disclosures:

```powershell
iii fundamentals import my-figures.csv   # template: investintel/data/supplementary_template.csv
```

## 10. Reports, exports, backups

```powershell
iii report --format html                # latest plan as a printable page
iii export recommendations --out recs.csv
iii export transactions --out txns.csv
iii backup                              # into III_HOME\backups
iii restore <path-to-backup.db>         # the replaced database is kept aside
```

## 11. Optional: language-model narrative

Off by default and never needed. To add a plain-English summary to the plan:
install `pip install anthropic`, set `ANTHROPIC_API_KEY` in your environment
(never in a file in the project), and run
`iii profile set llm_provider=anthropic`. The narrative cannot change any
recommendation or number. API calls cost money on your Anthropic account.

## 11a. Research runs and past recommendations (V2)

```powershell
iii session                         # time, NSE session, data and cash freshness
iii research history                # past Claude research runs
iii research show --run 7           # agents, gate results and theses of one run
iii research audit --run 7          # which agents ran, hook confirmation, evidence by tier
iii thesis review                   # open recommendations against NIFTY 50
iii thesis review TCS --all
```

## 12. Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| `iii doctor` fails a dependency | re-run `.\setup.ps1` |
| "price history unavailable" for a symbol | Yahoo has no data for it (it happens for some new listings); nothing to fix |
| A source "paused after consecutive failures" | the circuit breaker; it retries after 5 minutes |
| Plan says cash is not confirmed | `iii cash set <amount>` |
| Prices are a day behind | normal before the evening bhavcopy is published; `iii update --prices-only` later |
| Dashboard asks for a token | you set `III_TOKEN`; paste the same value |
| Fundamentals look wrong | check the data-quality grade and "provider_inconsistency" flags; import correct figures manually, which take precedence |

Logs are JSON lines in `III_HOME\logs\iii.log`, with secrets, amounts and
quantities redacted.

## 13. Security and privacy

- The dashboard listens on 127.0.0.1. Listening on any other address is
  refused unless `III_TOKEN` is set, and then every API call needs it.
- No broker credentials are ever requested or stored.
- News and filings are treated as untrusted text; nothing in them is acted
  on, and the dashboard inserts all third-party text as text, not HTML.
- Every network request goes through one guarded transport (HTTPS only,
  declared hosts, timeouts, size limits), except the optional Anthropic SDK.

## 14. Known limitations

- No real-time prices: end-of-day (NSE/BSE bhavcopy) or delayed (Yahoo).
- Yahoo Finance endpoints are unofficial and can change without notice.
- Fundamentals: about four years and five quarters, basis (consolidated or
  standalone) not stated, no filing dates; provider inconsistencies happen
  and are flagged.
- No FII/DII flows, CPI, GDP or repo-rate series.
- Index constituent files carry no weights and no history, so ETF overlap is
  by membership and every backtest has survivorship bias.
- News sentiment is a lexicon baseline, not validated on Indian news.
- Exchange holiday calendars beyond 2026 are not yet published.
