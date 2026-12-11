"""India Investment Intelligence: the research application built on indiacore.

indiacore (phases 2 and 3) is the market foundation: calendar, symbols, INR
money, provenance and the market data service. It stays standard library only.

investintel (phases 4 to 15) is the application: fundamentals, technicals,
the screener, the portfolio, risk and allocation, news and macro, the
research agents, quantitative research, reports, the CLI and the dashboard.
It may use the third-party dependencies listed in docs/ARCHITECTURE.md
(ADR-01).

It never places, modifies or cancels a brokerage order (ADR-10).
"""

__version__ = "0.4.0"
