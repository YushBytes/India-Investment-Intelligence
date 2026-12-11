# Daily research guide (Claude Code)

## One-time setup

```powershell
git clone https://github.com/YushBytes/India-Investment-Intelligence.git
cd India-Investment-Intelligence
git checkout india-migration
.\setup.ps1                                  # creates .venv and your private data folder
.venv\Scripts\iii.exe update --universe nifty500   # first price history, about 8 minutes
```

Record your portfolio once (later, only changes):

```powershell
.venv\Scripts\iii.exe portfolio import my-trades.csv --dry-run
.venv\Scripts\iii.exe portfolio import my-trades.csv
```

Or simply tell Claude your holdings and it will record them with
`iii portfolio add` after you confirm.

## Every day

1. Open the repository in VS Code and start Claude Code (`claude`).
2. Type your request in plain English. Claude reads `CLAUDE.md`, picks the
   workflow, checks the time and market session, asks you to confirm
   today's cash if needed, and runs the agents. No server, dashboard or API
   key is needed.
3. Read the report. Place any order yourself in Groww, inside the entry
   range and below the maximum price.
4. Tell Claude what you actually bought or sold so the ledger stays true
   (or `iii portfolio add ...`).

Claude Code asks permission before running commands and fetching web pages
unless you allow them. To approve the research tools once, add rules such
as `Bash(.venv/Scripts/iii.exe *)`, `WebSearch` and `WebFetch` through
`/permissions`. That is your choice; the repository does not ship them.

## Example requests

- Comprehensive: "Analyse today's Indian stock market comprehensively,
  review my portfolio, systematically screen the NIFTY 500, execute all
  relevant research agents, verify current financial information and give
  me the best research-supported investment action plan for my available
  capital."
- Stock discovery: "Screen the NIFTY Midcap 150 for quality companies at
  reasonable valuations and research the best five."
- Portfolio review: "Review my portfolio. Is anything broken? Should I trim
  anything?"
- Capital allocation: "I have Rs 30,000 to invest this month. How should I
  deploy it?"
- Individual stock: "Do deep research on Polycab. Is it a buy at today's
  price?"
- Compare: "Compare HDFC Bank, ICICI Bank and Kotak Mahindra Bank for a
  three-year holding."
- Past recommendations: "Why did we recommend Persistent last month, and has
  the thesis changed?"
- Market only: "How is the Indian market today and what did the RBI say?"

Skills can also be called directly: `/daily-research`, `/market-overview`,
`/stock-discovery`, `/deep-research TCS`, `/portfolio-review`,
`/allocate-capital 30000`, `/compare-investments TCS INFY`,
`/recommendation-audit`, `/quant-research`, `/thesis-monitor PERSISTENT`.

## What you get

A report with fourteen sections: status (date, session, data freshness,
coverage, agents executed), market verdict, portfolio verdict, top
opportunities, prioritised action plan (entry range, maximum price,
quantity, amount), theses, scenarios, capital allocation, agent findings,
independent review, rejected alternatives, what to do, invalidation and
monitoring, sources and limitations. Run files stay in your private data
folder; `iii research history` lists past runs and `iii thesis review`
tracks past recommendations against NIFTY 50.

A comprehensive run takes roughly 20 to 60 minutes and uses your Claude
Code plan's usage; quick questions take a few minutes.
