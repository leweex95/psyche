"""Typed, conservative Auto-method selection for the current conversation objective."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field


class MethodRecommendation(BaseModel):
    selected: Literal["cbt", "schema", "supportive"]
    rationale: str = Field(min_length=1, max_length=300)
    confidence: float = Field(ge=0, le=1)
    needs_clarification: bool


_STOPWORDS = {
    "about", "after", "again", "also", "been", "being", "because", "could",
    "does", "feel", "from", "have", "just", "like", "maybe", "more", "much",
    "that", "them", "then", "there", "they", "this", "with", "would", "your",
}
_DOMAINS = {
    "work": {"work", "job", "manager", "team", "meeting", "office", "boss", "career"},
    "family": {"family", "parent", "mother", "father", "sibling", "child", "children"},
    "relationship": {"partner", "dating", "relationship", "friend", "friends", "marriage"},
    "health": {"health", "sleep", "doctor", "medication", "symptom", "pain"},
}
_TOPIC_TRANSITIONS = ("separately", "new topic", "another issue", "different question", "unrelated")


def topic_terms(text: str) -> set[str]:
    return {
        word for word in re.findall(r"[a-z]+", text.casefold())
        if len(word) >= 4 and word not in _STOPWORDS
    }


def materially_changed(previous: str | None, current: str) -> bool:
    if not previous:
        return True
    old, new = topic_terms(previous), topic_terms(current)
    if len(new) < 3:
        return False
    if len(old & new) / max(1, len(old | new)) >= 0.20:
        return False
    if any(marker in current.casefold() for marker in _TOPIC_TRANSITIONS):
        return True
    old_domains = {name for name, words in _DOMAINS.items() if old & words}
    new_domains = {name for name, words in _DOMAINS.items() if new & words}
    return bool(old_domains and new_domains and old_domains.isdisjoint(new_domains))


def recommend_method(text: str) -> MethodRecommendation:
    """A transparent rule-based selector; confidence is heuristic, not clinical."""
    normalized = text.casefold()
    asks_cbt = bool(re.search(r"\b(?:cbt|thought record|evidence for|evidence against)\b", normalized))
    asks_schema = bool(re.search(r"\b(?:schema|recurring pattern|longstanding pattern)\b", normalized))
    specific_thought = bool(re.search(
        r"\b(?:i keep thinking|automatic thought|what if|evidence|made a mistake|i'm .* because)\b",
        normalized,
    ))
    recurring_pattern = bool(re.search(
        r"\b(?:often|usually|keep doing|recurring|pattern|for years|longstanding|every relationship)\b",
        normalized,
    ))
    if asks_cbt or (specific_thought and not asks_schema):
        return MethodRecommendation(
            selected="cbt",
            rationale="The current request centers on a specific thought or examining evidence.",
            confidence=0.78 if asks_cbt else 0.68,
            needs_clarification=False,
        )
    if asks_schema or recurring_pattern:
        return MethodRecommendation(
            selected="schema",
            rationale="The current request describes an explicitly recurring pattern.",
            confidence=0.78 if asks_schema else 0.66,
            needs_clarification=False,
        )
    return MethodRecommendation(
        selected="supportive",
        rationale="The user's immediate objective is not clear enough to choose a structured approach.",
        confidence=0.55,
        needs_clarification=True,
    )
