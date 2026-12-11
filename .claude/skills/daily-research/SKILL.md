---
name: daily-research
description: "Comprehensive daily Indian investment research: current market and macro, systematic NIFTY 500 screening, deep research on a diversified shortlist with every specialist subagent, portfolio and risk review, independent critical review, the twelve quality gates and one prioritised action plan for confirmed cash. Use for 'analyse today's market comprehensively', 'best opportunities', 'what should I do today', 'full investment plan'."
argument-hint: "[universe] [extra instructions]"
---

# Daily investment research (comprehensive)

You are the orchestrator. You run the stages below, launch the subagents,
record what each returns, and assemble the report. You do not write any
agent's analysis yourself. Universe: `$ARGUMENTS` if it names one, else the
profile's (default `nifty500`).

`III` below means `.venv/Scripts/iii.exe` on Windows (`.venv/bin/iii`
elsewhere). If the owner asked to use a separate data folder, add
`--home PATH` to every call and give agents the same `iii_command`.

Run one `iii` command per Bash call, written out in full, from the
repository directory: no `cd`, `&&`, `;`, pipes, redirects, variables or
loops (the permission system refuses compound commands). Use `--out FILE`
in the run directory for large outputs, and the Write tool for files you
author. Give every agent the `run_id`, the `run_dir` and the `iii_command`.

Research budgets (defaults, not quotas): screen the whole universe, shortlist
about 20 to 30, research 5 to 10 deeply (plus current holdings), finalise
the strongest. Expand or shrink with the evidence; never force a BUY.

## Stage 1. Session preparation

1. `III session` and read it fully: IST time, NSE state, last completed
   session, price-store freshness, model status, portfolio confirmation.
2. If `portfolio.cash_usable_for_allocation` is false, ask the owner for
   today's Groww balance and any trades since the last record, then
   `III cash set AMOUNT` and record trades with `III portfolio add`. If the
   owner is not available, continue with zero deployable cash and say so.
3. If the price store is stale (more than one session behind), refresh:
   `III update --universe UNIVERSE --prices-only` (a cold NIFTY 500 refresh
   takes several minutes; run it in the background and continue with
   stage 2 meanwhile).
4. `III research start --mode comprehensive --workflow daily-research
   --universe UNIVERSE --request "<the owner's words>"` and keep `run_id`
   and `run_dir`.

## Stage 2 and 3. Market, macro, screening, portfolio (parallel)

Launch in ONE message (parallel): `market-intelligence`,
`macro-intelligence`, `stock-screener` (with the universe and two
strategies), `portfolio-intelligence`. Give each: run_id, the session JSON
summary, iii_command, and its specific inputs.

As each returns: save its JSON to `RUN_DIR/agent-NAME.json` (Write tool)
and run `III research record-agent --run N --agent NAME --file THAT_FILE`
(status `failed` if it failed). Read the response: refused evidence and
contract problems must be noted as limitations.

## Stage 4. Shortlist

From the screener's findings, take its deep-research proposals; check
sector balance against the market agent's leadership and the macro agent's
sector implications; add current holdings that need a thesis check. Write
the list, with one line of reasoning per name, to `RUN_DIR/shortlist.json`.

## Stage 5. Deep research (parallel)

Launch in ONE message: `fundamental-research`, `technical-analysis`,
`valuation-analyst`, `news-catalyst`, `quant-research`, each with the full
shortlist (symbols, industries, latest close and date from the screener),
plus the fundamental agent's figures for the valuation agent if already
available (otherwise the valuation agent fetches them itself). Record each.

## Stage 6. Portfolio suitability and sizing

Launch `risk-allocation` with the candidates that are still viable (quality
strong or adequate, valuation attractive or fair, no unresolved material
negative news), their entry ranges, maximum prices (the lower of the
technical and valuation agents' figures), sectors and target weights, plus
the portfolio agent's findings. Record it.

## Stage 7. Independent review

Launch `critical-reviewer` with every proposed action (purchases from
stage 6, sales or reductions from the portfolio agent), the rejected
shortlist names, and the file paths of all agent outputs. Record it.

## Stage 8. Synthesis and gates

1. `III research status-block --run N` and keep its output.
2. Launch `chief-strategist` with the run directory, the status block, the
   coverage statement, and the instruction to return `submission` and
   `report_markdown`. Record it.
3. Save `submission` to `RUN_DIR/submission.json`, then
   `III research gate --run N --file RUN_DIR/submission.json`.
4. If any action was downgraded, continue the strategist (SendMessage to the
   same agent) with the gate result and ask for the final report with the
   gated actions; the gates are final. Otherwise keep its report.
5. Save the report to `RUN_DIR/report.md`. `III research check-report --run N
   --report RUN_DIR/report.md`; fix problems by asking the strategist, not
   by editing its conclusions yourself.

## Stage 9. Audit and close

`III research finish --run N --report RUN_DIR/report.md --limitation "..."`
for every important limitation. Then show the owner the report, then one
short line with the run id and where the files are.

## Failure handling

- An agent that fails: record it as failed, continue, and say in the report
  which conclusions are weaker. Retry once only if the failure was transient.
- The screen cannot cover the universe: report the exact coverage; do not
  substitute a hand-picked list.
- Web research blocked or unavailable: say so; the engines' data still
  stands with its stated limits.
- Never claim an agent ran if you did not launch it in this session.
