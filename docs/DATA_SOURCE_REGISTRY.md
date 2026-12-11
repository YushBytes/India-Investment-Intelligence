# Data source registry (V2)

How each kind of information reaches the research, and how it is labelled.
"Automated" means a tested provider in the code; "web research" means a
subagent reads it with WebSearch/WebFetch at run time (availability varies;
refusals are recorded, never circumvented); "manual" means the owner imports
it; "unavailable" means no permitted free source was found.

| Information | Automated provider | Web research (agents) | Manual import | Nature and freshness |
| --- | --- | --- | --- | --- |
| Daily prices, all NSE equities | NSE bhavcopy (official), Yahoo chart (unofficial) | exchange pages, media for the latest session | n/a | end-of-day; available after the close |
| Intraday or real-time quotes | none | delayed figures on media pages, labelled delayed | n/a | no verified real-time feed |
| Indices (NIFTY 50/500, SENSEX, NIFTY BANK, sectors), India VIX | Yahoo chart | NSE, BSE, niftyindices.com, media | n/a | end-of-day |
| Breadth | computed from the price store (% above 200-day) | advance-decline from NSE/BSE or media | n/a | end-of-day |
| Company financial statements | Yahoo fundamentals timeseries (unofficial, ~4 years) | company results, BSE/NSE filings, annual reports, presentations | `iii fundamentals import` | reporting period and filing date stated |
| Promoter holding and pledge | none | BSE/NSE shareholding pattern pages | supplementary CSV | quarterly |
| Bank asset quality (GNPA, NNPA, CASA, CAR, PCR) | none | results and investor presentations | supplementary CSV | quarterly |
| Corporate announcements | Yahoo per-ticker RSS (headlines) | BSE/NSE announcement pages, company releases | n/a | publication and event dates |
| Market and business news | ET, Mint, Yahoo RSS | reputable media | n/a | publication date |
| RBI policy, repo rate | RBI press-release RSS | rbi.org.in | n/a | decision date |
| CPI, WPI | none | MoSPI, Office of the Economic Adviser | n/a | monthly, with release date |
| GDP | none | MoSPI | n/a | quarterly, with release date |
| FII/FPI and DII flows | none (NSE APIs refuse plain clients) | NSDL FPI monitor, NSE/BSE pages or media | n/a | daily or monthly as published |
| USD/INR, crude, global indices, US yields | Yahoo chart | Federal Reserve, EIA, media | n/a | end-of-day |
| Fed and global macro | none | federalreserve.gov, IMF, World Bank, media | n/a | release dates |
| Index constituents (current) | NSE archive CSVs | niftyindices.com | n/a | today's lists, no weights |
| Historical constituents, delisted stocks (point-in-time) | none | NSE index-change press releases (not assembled into a dataset) | n/a | unavailable as a dataset; blocks model approval |
| Charges and tax | `investintel/data/cost_schedule.json` (verified 2026-12-11) | Groww pricing page | `cost_schedule` setting | dated schedule |
| Owner's holdings and cash | private ledger | n/a | `iii portfolio add/import`, `iii cash set` | confirmed by the owner; re-confirmed each run |

### Point-in-time universe: what was found (11 December 2026)

- `https://nsearchives.nseindia.com/content/indices/IndexInclExcl.xls` is
  reachable (HTTP 200, 820,736 bytes, Excel 97 format). Its document
  properties show it was last saved on 22 September 2020, so at best it
  records index inclusions and exclusions up to 2020. Reading it needs an
  `.xls` reader (`xlrd`), which is not a dependency today.
- Community reports (unverified) say niftyindices.com published monthly
  constituent files for all indices from April 2013 to March 2022, and only
  derivative-index constituents afterwards.
- The gap from 2020 to 2026 would have to be rebuilt from NSE index-change
  press releases, and delisted stocks' price histories are not in Yahoo.

Until a complete point-in-time universe is assembled and its price
histories obtained, the survivorship bias stays and no model is approved.
This is recorded as the main open data task.

Paid sources (exchange data feeds, Capitaline, CMIE Prowess, Bloomberg) are
not used; none is purchased without the owner's permission.
