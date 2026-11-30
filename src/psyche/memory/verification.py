"""Default-off selective verification for extracted candidate claims.

This module is deterministic and offline. It does not call a provider. It checks
whether a candidate's proposed statement is actually supported by its quoted
evidence, with emphasis on high-stakes interpretation, attribution, uncertainty,
negation, conditionality, and historical context. Verification never approves a
candidate or promotes a model hypothesis to a user-reported fact.
"""

from __future__ import annotations

import copy
import re
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable

HEDGE_TOKENS = (
    "i think", "i guess", "maybe", "might", "could", "possibly", "perhaps",
    "not sure", "don't know", "do not know", "still don't know", "whether",
    "if ", "would", "may be", "seems", "appears", "probably",
)
NEGATION_TOKENS = (
    "not", "no ", "never", "n't", "neither", "nor", "without", "nem ", "nincs",
)
CONDITIONAL_TOKENS = ("if ", "whether", "unless", "suppose", "imagine", "could be")
HISTORICAL_TOKENS = (
    "used to", "in the past", "earlier", "previously", "back then", "when i was",
    "as a child", "growing up", "at the time",
)
THIRD_PARTY_MENTAL_STATE_PATTERNS = (
    re.compile(r"\b(?:she|he|they|my (?:mother|father|parent|therapist|doctor|colleague|friend|partner|boss))\s+(?:is|are|feels?|thinks?|believes?|trusts?|wants?|hates?|loves?)\b", re.I),
    re.compile(r"\b(?:she|he|they|my \w+)\s+(?:doesn'?t|does not|isn'?t|is not)\s+(?:trust|like|respect|care)\b", re.I),
    re.compile(r"\bmy \w+\s+(?:is|seems|appears)\s+(?:hostile|paranoid|depressed|anxious|angry)\b", re.I),
)
HIGH_STAKES_CATEGORIES = {"interpretation", "belief", "unresolved_question"}
HIGH_STAKES_STANCES = {"tentative", "disputed", "unknown"}


def _as_dict(candidate: Any) -> dict[str, Any]:
    if isinstance(candidate, dict):
        return copy.deepcopy(candidate)
    if hasattr(candidate, "model_dump"):
        return copy.deepcopy(candidate.model_dump())
    if hasattr(candidate, "__dataclass_fields__"):
        return copy.deepcopy(asdict(candidate))
    try:
        return copy.deepcopy(vars(candidate))
    except TypeError:
        return {"value": candidate}


def _text(value: Any) -> str:
    return str(value or "").strip()


def _contains_any(text: str, tokens: Iterable[str]) -> bool:
    lowered = text.casefold()
    return any(token.casefold() in lowered for token in tokens)


def _normalize_status(status: str) -> str:
    return status.strip().lower().replace("-", "_").replace(" ", "_")


@dataclass
class VerificationResult:
    """Auditable result of one selective candidate verification."""

    verification_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    status: str = "supported"
    supported: bool = True
    selective: bool = False
    auto_approved: bool = False
    review_status: str = "pending"
    reasons: list[str] = field(default_factory=list)
    checks: dict[str, bool] = field(default_factory=dict)
    original: dict[str, Any] = field(default_factory=dict)
    candidate: dict[str, Any] | None = None
    quarantined_candidate: dict[str, Any] | None = None

    @property
    def verified_candidate(self) -> dict[str, Any] | None:
        return self.candidate

    @property
    def revised_candidate(self) -> dict[str, Any] | None:
        return self.candidate

    @property
    def rejection_reasons(self) -> list[str]:
        return list(self.reasons)

    @property
    def downgraded(self) -> bool:
        return self.status == "downgraded"

    @property
    def quarantined(self) -> bool:
        return self.status == "quarantined"

    @property
    def rejected(self) -> bool:
        return self.status == "rejected"

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["verified_candidate"] = self.verified_candidate
        data["revised_candidate"] = self.revised_candidate
        data["rejection_reasons"] = self.rejection_reasons
        return data


class ClaimVerifier:
    """Deterministic, default-enabled core verifier.

    Configuration gating is separate: production callers should only invoke this
    when their default-off verification flag is enabled.
    """

    def __init__(self, *, enabled: bool = True, selective: bool = True) -> None:
        self.enabled = bool(enabled)
        self.selective = bool(selective)

    @staticmethod
    def requires_verification(candidate: Any) -> bool:
        """Return whether a candidate merits a selective semantic check."""
        item = _as_dict(candidate)
        category = _text(item.get("category")).lower()
        claimant = _text(item.get("claimant")).lower()
        stance = _text(item.get("source_stance")).lower()
        statement = _text(item.get("statement"))
        evidence = _text(item.get("evidence_quote"))
        uncertainty = bool(item.get("uncertainty", False))

        if category in HIGH_STAKES_CATEGORIES:
            return True
        if claimant != "user":
            return True
        if stance in HIGH_STAKES_STANCES:
            return True
        if uncertainty:
            return True
        if _contains_any(evidence, HEDGE_TOKENS + CONDITIONAL_TOKENS + NEGATION_TOKENS + HISTORICAL_TOKENS):
            return True
        if any(pattern.search(statement) for pattern in THIRD_PARTY_MENTAL_STATE_PATTERNS):
            return True
        if evidence and (len(evidence) < max(10, len(statement) // 2)):
            return True
        return False

    @staticmethod
    def _annotate(item: dict[str, Any], status: str, reasons: list[str]) -> dict[str, Any]:
        result = copy.deepcopy(item)
        result["verification_status"] = status
        result["verification_reasons"] = list(reasons)
        result["review_status"] = "pending"
        result["auto_approved"] = False
        return result

    def verify(
        self,
        candidate: Any,
        *,
        source_text: str | None = None,
        evidence_quote: str | None = None,
        enabled: bool | None = None,
    ) -> VerificationResult:
        original = _as_dict(candidate)
        if enabled is None:
            enabled = self.enabled
        if not enabled:
            skipped = self._annotate(original, "skipped", ["verification disabled by configuration"])
            return VerificationResult(
                status="skipped",
                supported=True,
                selective=False,
                auto_approved=False,
                reasons=["verification disabled by configuration"],
                checks={},
                original=original,
                candidate=skipped,
            )

        quote = _text(evidence_quote if evidence_quote is not None else original.get("evidence_quote"))
        if not quote:
            quote = _text(original.get("evidence"))
        statement = _text(original.get("statement"))
        category = _text(original.get("category")).lower()
        claimant = _text(original.get("claimant")).lower()
        stance = _text(original.get("source_stance")).lower()
        uncertainty = bool(original.get("uncertainty", False))

        selective = self.selective and self.requires_verification(original)
        checks: dict[str, bool] = {}
        reasons: list[str] = []

        # Exact evidence is a hard, deterministic prerequisite.
        if source_text is not None:
            checks["evidence_exact_substring"] = quote in source_text
            if not checks["evidence_exact_substring"]:
                reasons.append("evidence_quote is not an exact substring of the source")
        else:
            checks["evidence_exact_substring"] = bool(quote)
            if not checks["evidence_exact_substring"]:
                reasons.append("missing evidence quote")

        # High-stakes semantic checks are selective; low-stakes candidates only
        # need exact evidence.
        if selective:
            checks["stance_preserved"] = not (
                _contains_any(quote, HEDGE_TOKENS)
                and not _contains_any(statement, HEDGE_TOKENS)
                and stance == "asserted"
            )
            if not checks["stance_preserved"]:
                reasons.append("tentative or qualified source stance was strengthened to asserted")

            checks["uncertainty_preserved"] = not (
                _contains_any(quote, HEDGE_TOKENS) and not uncertainty
            )
            if not checks["uncertainty_preserved"]:
                reasons.append("explicit source qualification was dropped from uncertainty")

            checks["negation_preserved"] = not (
                _contains_any(quote, NEGATION_TOKENS)
                and not _contains_any(statement, NEGATION_TOKENS)
            )
            if not checks["negation_preserved"]:
                reasons.append("negation present in evidence is absent from the statement")

            checks["conditional_preserved"] = not (
                _contains_any(quote, CONDITIONAL_TOKENS)
                and not _contains_any(statement, CONDITIONAL_TOKENS)
            )
            if not checks["conditional_preserved"]:
                reasons.append("conditional or open branch in evidence was resolved in the statement")

            checks["historical_context_preserved"] = not (
                _contains_any(quote, HISTORICAL_TOKENS)
                and not _contains_any(statement, HISTORICAL_TOKENS)
                and category in {"personal_history", "event", "belief"}
            )
            if not checks["historical_context_preserved"]:
                reasons.append("historical context in evidence was dropped from the statement")

            third_party_mental_state = any(pattern.search(statement) for pattern in THIRD_PARTY_MENTAL_STATE_PATTERNS)
            checks["third_party_mental_state_qualified"] = not (
                third_party_mental_state
                and not (category == "interpretation" and stance in {"tentative", "disputed"} and uncertainty)
            )
            if not checks["third_party_mental_state_qualified"]:
                reasons.append("a third party's mental state was stated as fact rather than a tentative interpretation")

        all_checks_pass = all(checks.values()) if checks else True
        hard_failure = not checks.get("evidence_exact_substring", True)

        if hard_failure:
            status = "rejected"
            supported = False
            candidate = None
            quarantined = None
        elif selective and not all_checks_pass:
            # Quarantine the highest-risk unsupported claims; downgrade the rest.
            if checks.get("third_party_mental_state_qualified") is False:
                status = "quarantined"
                supported = False
                candidate = None
                quarantined = self._annotate(original, "quarantined", reasons)
            else:
                status = "downgraded"
                supported = False
                candidate = self._downgrade(original, reasons)
                quarantined = None
        else:
            status = "supported"
            supported = True
            candidate = self._annotate(original, "supported", [])
            quarantined = None

        return VerificationResult(
            status=status,
            supported=supported,
            selective=selective,
            auto_approved=False,
            review_status="pending",
            reasons=reasons,
            checks=checks,
            original=original,
            candidate=candidate,
            quarantined_candidate=quarantined,
        )

    @staticmethod
    def _downgrade(item: dict[str, Any], reasons: list[str]) -> dict[str, Any]:
        result = ClaimVerifier._annotate(item, "downgraded", reasons)
        result["uncertainty"] = True
        if result.get("source_stance") in {"asserted", "unknown", None, ""}:
            result["source_stance"] = "tentative"
        result["extraction_certainty"] = "ambiguous"
        if any(pattern.search(_text(result.get("statement"))) for pattern in THIRD_PARTY_MENTAL_STATE_PATTERNS):
            result["category"] = "interpretation"
        return result

    def verify_many(
        self,
        candidates: Iterable[Any],
        *,
        source_text: str | None = None,
        evidence_quotes: Iterable[str] | None = None,
    ) -> list[VerificationResult]:
        quotes = list(evidence_quotes) if evidence_quotes is not None else None
        results: list[VerificationResult] = []
        for index, candidate in enumerate(candidates):
            quote = quotes[index] if quotes is not None and index < len(quotes) else None
            results.append(self.verify(candidate, source_text=source_text, evidence_quote=quote))
        return results


# Backwards-compatible aliases and convenience functions.
Verifier = ClaimVerifier
CandidateVerifier = ClaimVerifier
ClaimSupportVerifier = ClaimVerifier
SemanticVerifier = ClaimVerifier
VerificationEngine = ClaimVerifier


def requires_verification(candidate: Any) -> bool:
    return ClaimVerifier.requires_verification(candidate)


def verify_candidate(candidate: Any, *args: Any, **kwargs: Any) -> VerificationResult:
    return ClaimVerifier().verify(candidate, *args, **kwargs)


def verify_candidate_claim(candidate: Any, *args: Any, **kwargs: Any) -> VerificationResult:
    return verify_candidate(candidate, *args, **kwargs)


def verify_claim(candidate: Any, *args: Any, **kwargs: Any) -> VerificationResult:
    return verify_candidate(candidate, *args, **kwargs)


def verify_memory_candidate(candidate: Any, *args: Any, **kwargs: Any) -> VerificationResult:
    return verify_candidate(candidate, *args, **kwargs)


def verify_extracted_memory(candidate: Any, *args: Any, **kwargs: Any) -> VerificationResult:
    return verify_candidate(candidate, *args, **kwargs)


def verify_candidates(candidates: Iterable[Any], *args: Any, **kwargs: Any) -> list[VerificationResult]:
    return ClaimVerifier().verify_many(candidates, *args, **kwargs)


def verify_claims(candidates: Iterable[Any], *args: Any, **kwargs: Any) -> list[VerificationResult]:
    return verify_candidates(candidates, *args, **kwargs)


def selective_verification(candidate: Any) -> bool:
    return requires_verification(candidate)


def needs_verification(candidate: Any) -> bool:
    return requires_verification(candidate)


def should_verify(candidate: Any) -> bool:
    return requires_verification(candidate)


__all__ = [
    "ClaimVerifier",
    "Verifier",
    "CandidateVerifier",
    "ClaimSupportVerifier",
    "SemanticVerifier",
    "VerificationEngine",
    "VerificationResult",
    "requires_verification",
    "needs_verification",
    "should_verify",
    "selective_verification",
    "verify_candidate",
    "verify_candidate_claim",
    "verify_claim",
    "verify_memory_candidate",
    "verify_extracted_memory",
    "verify_candidates",
    "verify_claims",
]
