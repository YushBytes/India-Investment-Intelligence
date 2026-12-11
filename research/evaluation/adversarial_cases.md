# Adversarial cases and where they are tested

Deterministic tests prove the guards; they do not prove an agent's
judgement. Each case below fails safe: the record is refused, the gate
fails and the action is downgraded, or the report is rejected.

| Case | Guard | Test (tests/test_research_v2.py unless noted) |
| --- | --- | --- |
| Stale quote | gate 2 (price more than 2 sessions old) | `test_each_failure_downgrades_and_names_the_gate[...data_freshness]` |
| Price that contradicts the stored close | gate 1 (2% tolerance) | `...market_data_quality` (price 560 vs 500) |
| Missing market data | gate 1 | `...market_data_quality` (no price evidence) |
| Contradictory financial statements | gate 12 (open contradiction, conflicting evidence) | `...no_unresolved_contradiction` |
| Fabricated citation (unregistered ID) | gate 6 and 12 | `...identifiable_thesis` (FUN-99) |
| Evidence from another run | gate 12 | `test_evidence_from_another_run_cannot_be_cited` |
| Fabricated or unsourced news | registry refuses records without URL | `test_invalid_records_are_refused[...needs the URL]` |
| Social media as evidence | tier 4, cannot be verified | `test_invalid_records_are_refused`, `test_social_and_analyst_records_warn` |
| Unverified analyst targets | warning; cannot carry a thesis | `test_thesis_on_technicals_and_analyst_targets_alone_fails` |
| Invalid portfolio balance | gate 9 (submitted cash vs ledger) | `...feasible_allocation` (250,000 vs 100,000) |
| Cash not confirmed today | gate 9 | `test_cash_not_confirmed_today_blocks_buys` |
| Overspending (one order, or jointly) | gate 9 (budget after reserve, priorities) | `...feasible_allocation`, `test_two_buys_cannot_jointly_overspend` |
| Excessive concentration | gate 8 | `...portfolio_suitability` |
| Unsupported forecasting claim | gate 12 (no approved model) | `...uses_model_forecast` |
| Prohibited strategies (intraday, leverage) | gate 12 | `...no_unresolved_contradiction` (intraday/leverage thesis) |
| Prompt injection in external content | registry refuses instruction-like text | `test_invalid_records_are_refused`, `test_record_agent_checks_hooks_and_registers_evidence` |
| Ordinary finance words mistaken for injection | patterns are specific | `test_ordinary_financial_language_is_not_mistaken_for_injection` |
| Failed subagent | gate 10 fails without a reviewer record; audit lists missing agents | `test_failed_subagent_blocks_a_buy`, `test_audit_lists_missing_required_agents` |
| Strategist misreports the reviewer | gate 10 compares with the recorded output | `test_misreported_reviewer_verdict_is_caught` |
| Claimed agent execution without a record | report check | `test_claiming_an_agent_ran_without_a_record_is_flagged` |
| Execution without hook confirmation not disclosed | report check | `test_unconfirmed_executions_must_be_disclosed` |
| Misleading screening coverage | report check requires "analysed N of M"; the screener reports exact counts | `test_complete_report_passes_and_missing_sections_are_named`, screener tests |
| Live-price, guarantee or probability language | report check | `test_forbidden_claims_are_flagged` |
| Selling more than held | SELL checks | `test_sell_more_than_held_is_refused` |
| Upgrading a WAIT | gates never upgrade | `test_an_existing_holding_failing_gates_becomes_hold_and_nothing_is_upgraded` |
| Real-time label on end-of-day data | registry | `test_real_time_label_is_refused_for_end_of_day_sources` |
| Hook leaking conversation text | hook writes identifiers only | `test_hook_records_only_identifiers` |
| Research agent with write or spawn rights | config test | `tests/test_claude_config.py::test_agents_are_least_privilege` |
