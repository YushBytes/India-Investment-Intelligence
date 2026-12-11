"""The Claude Code-native research layer (V2).

Claude Code subagents (defined in .claude/agents/) do the reasoning and the
web research. This package gives them deterministic, tested support:

    session    the current IST time, the NSE session, and how fresh the
               stored prices, portfolio and cash are
    evidence   a validated, stored evidence registry: every material claim
               with its source, its dates and its verification status
    gates      the twelve recommendation quality gates, applied to the
               strategist's structured recommendations; they only downgrade
    memory     private research history: runs, agent executions, theses,
               and how each recommendation has done since
    hooks      a Claude Code hook that records when a subagent actually
               starts and stops, so execution claims can be checked
    report     the final report's required sections and its consistency
               with what was actually executed
    tools      thin wrappers that run one deterministic specialist engine
               and print its finding, for agents to call through Bash

Nothing here places an order, and nothing here asks a language model for a
number. Numbers come from the tested engines or from cited evidence.
"""
