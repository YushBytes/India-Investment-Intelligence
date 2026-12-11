"""Headline understanding: entities, events, sentiment. Rules, stated openly.

External text is data. Nothing here executes, follows, or obeys anything in a
headline; text is cleaned of control characters, capped in length and only
ever matched against patterns.

Sentiment is a transparent lexicon baseline with negation handling, written
for Indian market headlines. It has NOT been validated against an
independently labelled Indian financial news dataset, because none was
available to this project; `evaluate()` exists so it can be measured when
one is supplied. Finance-domain transformer models (FinBERT and similar) were
considered and not installed: they need PyTorch, are trained on US and
European text, and their accuracy on Indian headlines is unmeasured too.
An LLM can be asked for sentiment through the optional adapter, labelled as
such. Positive sentiment is not treated as a prediction of positive returns
anywhere in this system.
"""

from __future__ import annotations

import re
import unicodedata

MAX_TEXT = 600

EVENT_RULES: list[tuple[str, str]] = [
    ("earnings", r"\b(q[1-4]( ?fy\d+)?|quarterly|results|earnings|net profit|pat|ebitda)\b"),
    ("earnings_beat", r"\b(beats?|tops?|exceeds?|above) (street|estimates?|expectations?)\b"),
    ("earnings_miss", r"\b(miss(es|ed)?|below|falls? short of) (street |the )?(estimates?|expectations?)\b"),
    ("guidance", r"\b(guidance|outlook|forecast)s?\b"),
    ("dividend", r"\b(dividend|payout)\b"),
    ("split", r"\bstock split|split\b"),
    ("bonus", r"\bbonus (issue|shares?)\b"),
    ("buyback", r"\bbuy-?back\b"),
    ("acquisition", r"\b(acquir(e|es|ed|ing)|acquisition|takeover|stake (purchase|buy))\b"),
    ("merger", r"\b(merger|merge|amalgamation|demerger)\b"),
    ("order_win", r"\b(order|contract)s? (win|worth|from|of rs|bags?|secures?)|\bbags? .*order|wins? .*(order|contract)\b"),
    ("management_change", r"\b(ceo|cfo|md|chairman|managing director|resigns?|appoint(s|ed|ment)|steps down)\b"),
    ("regulatory_action", r"\b(sebi|rbi|cci|nclt|ed raid|penalty|fine[ds]?|ban(s|ned)?|show cause|probe|investigation)\b"),
    ("credit_rating", r"\b(crisil|icra|care ratings|india ratings|moody'?s|fitch)\b"
                      r"|\brating\b.*\b(upgrade|downgrade|reaffirm|outlook)|\b(upgrade[ds]?|downgrade[ds]?)\b.*\brating"),
    ("promoter_transaction", r"\b(promoter|block deal|bulk deal|stake sale|offloads?|pledge[ds]?)\b"),
    ("governance_concern", r"\b(fraud|auditor resign|forensic|whistle-?blower|default(s|ed)?|insolvency|irregularit)\w*"),
    ("monetary_policy", r"\b(repo rate|monetary policy|mpc|rate cut|rate hike|policy rate)\b"),
]

POSITIVE = set("""
beat beats tops surge surges soar soars jump jumps rally rallies gain gains rise rises rose climb climbs
record high upgrade upgraded upgrades strong robust growth grows grew profit profits expands expansion
wins win bags secures approval approved outperform buy bullish recovery rebound rebounds boost boosts
dividend bonus buyback raises raised higher accelerates beat-estimates surplus inflows
""".split())
NEGATIVE = set("""
miss misses missed fall falls fell drop drops dropped plunge plunges slump slumps decline declines
loss losses weak weaker downgrade downgraded downgrades cut cuts slashes probe penalty fine fined
fraud default defaults resign resigns resigned lower slowdown slows bearish sell-off selloff crash
crashes concern concerns warning warns pressure outflows ban banned raid lawsuit delay delays
""".split())
NEGATORS = {"not", "no", "never", "without", "fails", "failed", "unable"}

_WORD = re.compile(r"[a-z][a-z\-']*")


def clean(text: str) -> str:
    """Strip HTML tags and control characters, normalise and cap length."""
    t = re.sub(r"<[^>]{0,500}>", " ", text or "")
    t = "".join(ch for ch in unicodedata.normalize("NFKC", t) if unicodedata.category(ch)[0] != "C" or ch == " ")
    t = re.sub(r"\s+", " ", t).strip()
    return t[:MAX_TEXT]


def events(text: str) -> list[str]:
    low = text.lower()
    return [name for name, pat in EVENT_RULES if re.search(pat, low)]


def sentiment(text: str) -> dict:
    words = _WORD.findall(text.lower())
    score = 0
    hits = []
    for i, w in enumerate(words):
        pol = 1 if w in POSITIVE else -1 if w in NEGATIVE else 0
        if not pol:
            continue
        if any(x in NEGATORS for x in words[max(0, i - 3):i]):
            pol = -pol
        score += pol
        hits.append(w)
    norm = max(min(score / 3.0, 1.0), -1.0)
    label = "positive" if norm > 0.15 else "negative" if norm < -0.15 else "neutral"
    return {"score": round(norm, 3), "label": label, "terms": hits, "method": "lexicon baseline"}


GENERIC = set("""bank finance capital power steel cement energy motors industries india indian
infra infrastructure housing life insurance general fertilisers chemicals foods textiles pharma
technologies systems solutions services enterprises holdings investments ventures""".split())

_SUFFIX = re.compile(r"\b(limited|ltd\.?|ltd|india|industries|corporation|corp\.?|company|co\.?|"
                     r"enterprises|of india|the)\b", re.I)


class EntityMapper:
    """Map headlines to NSE companies by ticker and by distinctive name."""

    def __init__(self, instruments: list[dict]):
        self.by_name: list[tuple[re.Pattern, str]] = []
        self.by_ticker: list[tuple[re.Pattern, str]] = []
        for inst in instruments:
            sym, name = inst["symbol"], inst.get("name") or ""
            short = re.sub(r"\s+", " ", _SUFFIX.sub(" ", name)).strip(" .,&")
            # A single generic word ("Bank" from "Bank of India") would match
            # unrelated headlines, so the full name is required instead.
            if (" " not in short and (len(short) < 6 or short.lower() in GENERIC)) and name:
                short = re.sub(r"\s+(limited|ltd\.?)$", "", name.strip(), flags=re.I)
            if len(short) >= 4 and short.lower() not in GENERIC:
                self.by_name.append((re.compile(r"\b" + re.escape(short) + r"\b", re.I), sym))
            # bare tickers only when distinctive: 5+ characters, or matched in upper case
            if len(sym) >= 5 and sym.isalpha():
                self.by_ticker.append((re.compile(r"\b" + re.escape(sym) + r"\b"), sym))

    def find(self, text: str) -> list[str]:
        found = []
        for pat, sym in self.by_name + self.by_ticker:
            if pat.search(text) and sym not in found:
                found.append(sym)
        return found


def evaluate(labelled: list[tuple[str, str]]) -> dict:
    """Accuracy and per-class recall of the baseline on (text, label) pairs."""
    if not labelled:
        return {"status": "no labelled data"}
    correct = 0
    per: dict[str, list[int]] = {}
    for text, label in labelled:
        got = sentiment(text)["label"]
        correct += got == label
        per.setdefault(label, [0, 0])
        per[label][0] += got == label
        per[label][1] += 1
    return {"status": "ok", "n": len(labelled), "accuracy": round(correct / len(labelled), 3),
            "recall": {k: round(a / b, 3) for k, (a, b) in per.items()}}
