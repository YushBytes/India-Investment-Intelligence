# Performance

Every figure here was measured on one machine on 11 December 2026; none is a
target or an estimate. Re-measure on your own machine with
`python -m investintel.bench`.

**Machine:** Windows 11, AMD Ryzen (Family 25 Model 80), Python 3.14.6.
**Data:** the NIFTY 500 universe, 500 symbols, 1,830,236 stored daily bars.

## Measured

| Workload | Time | Notes |
| --- | --- | --- |
| Cold NIFTY 500 scan, first run | 502 s | 454 s of it downloading 20 years of prices and the statements for 500 companies, at the sources' politeness intervals (about one request a second) |
| Warm NIFTY 500 scan, no network | 46 s | 499 of 500 analysed; peak process memory 168 MB |
| Technical analysis, one stock | 123 ms | mean over 100 stocks |
| Full research run, warm, no network | 7.7 s | market, portfolio, risk, scanner reuse, 11 instruments through five agents each, review, allocation; peak 237 MB |
| Full research run, live data, scan reused | 38 s | measured during phase 10, including fetching macro series and news |
| Model training and backtests, NIFTY 500 | 80 to 91 s | 63,169 labelled rows, three candidates and two baselines over 14 walk-forward folds, plus seven backtests |
| `iii doctor` (process start to finish) | 3.9 s | without `--integrity` |

## Changes made because of measurement

The first benchmark run (phase 14) found two real costs, both fixed:

| Workload | Before | After | Change |
| --- | --- | --- | --- |
| Technical analysis per stock | about 2 s | 123 ms | analyse the last 1,100 sessions, which covers the longest lookback (a three-year volatility percentile), instead of 20 years |
| Warm NIFTY 500 scan | 232 s | 46 s | same change, applied in the screener's technicals stage |
| `iii doctor` | 42 s | 3.9 s | the full SQLite integrity scan of 1.8 million rows is now `iii doctor --integrity` |

The "before" figures were taken with tracemalloc on, which itself slows
Python, so they overstate the gain somewhat; the "after" figures are clean.

## Where the time goes

Daily use is dominated by the network. The price store makes repeat runs
cheap: a daily update appends the whole market from one NSE bhavcopy request
per session, fundamentals are reused for seven days by default, and a
research run reuses the day's scan. Requests are deliberately spaced
(Yahoo about one a second, NSE archives one every two seconds); the
screener fetches fundamentals in a worker thread in parallel with prices,
because the two use separate rate limiters.
