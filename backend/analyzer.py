"""Step 2 of the pipeline: decide how risky an article is.

For now this is a simple keyword placeholder so the whole pipeline runs.
It will be replaced by the real LLM analysis (Groq) in the next step;
the output model stays the same, so nothing else has to change.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from backend.rss import OWN_COMPANY, Article

ThreatLevel = Literal["none", "low", "medium", "high", "critical"]


class Analysis(BaseModel):
    company: str
    is_competitor: bool
    sentiment: Literal["positive", "neutral", "negative"]
    threat_level: ThreatLevel
    threat_reason: str
    summary: str


_HIGH = ["crash", "emergency", "strike", "cancel", "outage", "fine", "lawsuit", "chaos"]
_MEDIUM = ["delay", "complain", "fee", "baggage", "refund", "criticis", "protest"]
_POSITIVE = ["record", "award", "profit", "growth", "new route", "expands"]


def analyze(article: Article) -> Analysis:
    text = f"{article.title} {article.summary}".lower()
    is_competitor = article.company.lower() != OWN_COMPANY.lower()

    if any(w in text for w in _HIGH):
        level, sentiment, reason = "high", "negative", "Keyword match: serious disruption or legal risk."
    elif any(w in text for w in _MEDIUM):
        level, sentiment, reason = "medium", "negative", "Keyword match: customer complaints or costs."
    elif any(w in text for w in _POSITIVE):
        level, sentiment, reason = "low", "positive", "Keyword match: positive news."
    else:
        level, sentiment, reason = "low", "neutral", "No risk keywords found."

    return Analysis(
        company=article.company,
        is_competitor=is_competitor,
        sentiment=sentiment,
        threat_level=level,
        threat_reason=reason,
        summary=article.summary or article.title,
    )
