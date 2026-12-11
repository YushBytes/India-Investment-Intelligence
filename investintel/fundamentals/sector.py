"""Which analysis family a company belongs to.

The base classification is NSE's own industry field from the index
constituent files. NSE files lenders, insurers, asset managers and exchanges
together under "Financial Services", and those businesses must not be
analysed with the same ratios, so that one industry is split further:

* the company name, with an explicit list of patterns;
* otherwise a financial company is treated as an NBFC, the most common case.

Reported deposits do not make a company a bank: deposit-taking NBFCs (Bajaj
Finance is one) report deposits too. Deposits are used only as a tiebreaker
when NSE gives no industry at all.

Every classification records how it was reached, so a wrong one can be seen
and corrected with an override.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

BANK = "bank"
NBFC = "nbfc"
INSURANCE = "insurance"
CAPITAL_MARKETS = "capital_markets"
IT = "it"
PHARMA = "pharma_healthcare"
FMCG = "fmcg"
TELECOM = "telecom"
MANUFACTURING = "manufacturing"
INFRASTRUCTURE = "infrastructure"
ENERGY = "energy"
UTILITIES = "utilities"
CONSUMER = "consumer"
ETF = "etf"
OTHER = "other"

FAMILIES = (BANK, NBFC, INSURANCE, CAPITAL_MARKETS, IT, PHARMA, FMCG, TELECOM, MANUFACTURING,
            INFRASTRUCTURE, ENERGY, UTILITIES, CONSUMER, ETF, OTHER)

# Lenders: balance-sheet businesses where EV, EBITDA and current ratio mean nothing.
LENDERS = (BANK, NBFC)
FINANCIALS = (BANK, NBFC, INSURANCE, CAPITAL_MARKETS)

INDUSTRY_FAMILY = {
    "Information Technology": IT,
    "Healthcare": PHARMA,
    "Fast Moving Consumer Goods": FMCG,
    "Telecommunication": TELECOM,
    "Capital Goods": MANUFACTURING,
    "Automobile and Auto Components": MANUFACTURING,
    "Chemicals": MANUFACTURING,
    "Metals & Mining": MANUFACTURING,
    "Textiles": MANUFACTURING,
    "Forest Materials": MANUFACTURING,
    "Construction Materials": MANUFACTURING,
    "Construction": INFRASTRUCTURE,
    "Realty": INFRASTRUCTURE,
    "Oil Gas & Consumable Fuels": ENERGY,
    "Power": UTILITIES,
    "Consumer Durables": CONSUMER,
    "Consumer Services": CONSUMER,
    "Media Entertainment & Publication": CONSUMER,
    "Services": OTHER,
    "Diversified": OTHER,
    "ETF": ETF,
}

_BANK_NAME = re.compile(r"\bbank\b", re.I)
_INSURANCE_NAME = re.compile(r"insurance|assurance|\blife\b|reinsurance", re.I)
_CAPMKT_NAME = re.compile(
    r"asset management|\bamc\b|exchange|depository|depositories|securities|broking|"
    r"capital markets|registry|computer age management|wealth|\bcams\b|360 one|^bse\b|"
    r"multi commodity|central depository|\bcdsl\b|\bmcx\b", re.I)


@dataclass(frozen=True)
class Classification:
    family: str
    industry: str
    method: str

    def to_dict(self) -> dict:
        return {"family": self.family, "industry": self.industry, "method": self.method}


def classify(industry: str, name: str = "", has_deposits: bool = False,
             override: str | None = None) -> Classification:
    industry = industry or "unknown"
    if override:
        if override not in FAMILIES:
            raise ValueError(f"unknown family {override!r}")
        return Classification(override, industry, "manual override")
    if industry == "Financial Services":
        if _BANK_NAME.search(name or ""):
            return Classification(BANK, industry, "NSE industry Financial Services; name says bank")
        if _INSURANCE_NAME.search(name or ""):
            return Classification(INSURANCE, industry,
                                  "NSE industry Financial Services; name says insurance")
        if _CAPMKT_NAME.search(name or ""):
            return Classification(CAPITAL_MARKETS, industry,
                                  "NSE industry Financial Services; name matches capital markets")
        return Classification(NBFC, industry,
                              "NSE industry Financial Services; no bank, insurer or capital-markets "
                              "marker, treated as an NBFC")
    fam = INDUSTRY_FAMILY.get(industry)
    if fam:
        return Classification(fam, industry, f"NSE industry {industry}")
    if has_deposits and industry == "unknown":
        if _BANK_NAME.search(name or ""):
            return Classification(BANK, industry, "no NSE industry; reports deposits and name says bank")
        return Classification(NBFC, industry, "no NSE industry; reports deposits, treated as a lender")
    return Classification(OTHER, industry, "industry not known to NSE files used; generic analysis")
