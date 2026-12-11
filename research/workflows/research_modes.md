# Research modes and budgets

| | Quick | Standard | Comprehensive |
| --- | --- | --- | --- |
| Used for | market overview, portfolio update, brief stock check, thesis review | daily research, discovery, deep research on named stocks, portfolio review | full-market screening, best opportunities, capital allocation, independent multi-agent verification |
| Data | stored data if current; refresh essentials | refresh prices for the instruments involved | refresh the universe's prices if more than one session behind |
| Screening | none, or the stored scan | full universe, one or two strategies | full universe, two or more strategies |
| Shortlist | named instruments | 5 to 10 deep | 20 to 30 shortlisted, 5 to 10 deep, holdings added |
| Agents | the one or two the question needs | the specialists the question needs plus the critical reviewer | all twelve |
| Gates | when an action is proposed | when an action is proposed | always |
| Report | sections 1, 2, 12, 14 | the sections the question needs | all fourteen |
| Typical time | a few minutes | 10 to 20 minutes | 20 to 60 minutes |

Rules:

- Comprehensive is the default when the owner asks for complete market
  analysis, the best available opportunities or how to deploy capital.
- A requested mode is never silently downgraded. When data or tools prevent
  full execution, the report says exactly what was not done and weakens the
  conclusion.
- Budgets are defaults, not quotas. Fewer deep-research names when few
  deserve it; more when the evidence is close. Never a minimum number of
  BUYs.
- Efficiency: deterministic screening covers the universe (one engine pass,
  not hundreds of LLM calls); independent agents run in parallel; the price
  store, the HTTP cache and today's scan are reused; agents receive the
  outputs they depend on instead of re-fetching them.
- Timeouts and retries: an agent that fails is recorded as failed and
  retried at most once for a transient cause; the other agents continue.
