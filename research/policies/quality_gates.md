# Recommendation quality gates

Enforced by `iii research gate` (`investintel/research/gates.py`). The gates
read the evidence registry, the recorded outputs of the other agents, the
private ledger, the profile and the cost schedule. They never rely on the
strategist's own description of what other agents concluded.

| # | Gate | Passes when |
| --- | --- | --- |
| 1 | Market data quality | a registered price record (tier 3 or better, not unverified or conflicting) with a date, within 2% of the stored close for that date |
| 2 | Data freshness | the price is at most 2 NSE sessions behind the last completed session; no cited evidence is stale |
| 3 | Verified fundamentals | at least one fundamentals or shareholding record, tier 1 or 2, marked verified or corroborated |
| 4 | Business quality | the fundamental-research agent ran and recorded `quality_verdict` strong or adequate |
| 5 | Reasonable valuation | the valuation agent ran and recorded attractive or fair; bear, base and bull scenarios each with assumptions; entry low <= entry high <= maximum price; maximum price <= base-case value and <= the valuation agent's maximum |
| 6 | Identifiable thesis | a thesis of substance resting on at least three registered records from at least two categories, not only prices, technicals, news or analyst targets |
| 7 | Explicit downside | a bear case and an invalidation price below the entry range |
| 8 | Portfolio suitability | the portfolio agent ran; the resulting position is within the profile cap (new) or the small-portfolio limit capped at twice the cap (existing); the sector within the sector cap |
| 9 | Feasible allocation | cash confirmed today and matching the ledger; whole shares; quantity x limit price + charges within the budget left after the cash reserve and higher-priority purchases; at least the minimum order; latest price not above the maximum |
| 10 | Independent review | the critical reviewer ran and recorded approve or approve-with-conditions with nothing unresolved, and the submission reports that verdict faithfully |
| 11 | Alternatives compared | compared at least with NIFTYBEES (or the index) and holding cash |
| 12 | No unresolved contradiction | no open contradiction; no cited evidence marked conflicting or rejected; no unresolved material negative from the news agent; no model forecast without an approved model; no unregistered or other-run citations; no prohibited content |

Outcomes: all twelve pass, the action stands. Any failure downgrades: an
existing holding to HOLD; a new name to AVOID if business quality failed
on a weak verdict, otherwise WAIT. Gates never upgrade. SELL and REDUCE
need two registered evidence records, a stated reason, reviewer approval
and a quantity no larger than the holding; otherwise HOLD.

Not reasons to buy on their own: a fall in price, a low RSI, popularity,
analyst targets, positive news, a model prediction, agreement among agents.
