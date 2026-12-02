import asyncio
import json

import pytest

from psyche.memory.verification import (
    ClaimVerificationVerdict,
    ClaimVerifier,
    VerificationBatchResponse,
    requires_verification,
)


def candidate(**overrides):
    item = {
        "statement": "I think my colleague does not trust me.",
        "evidence_quote": "I think my colleague does not trust me.",
        "category": "interpretation",
        "claimant": "user",
        "epistemic_status": "user_reported",
        "source_stance": "tentative",
        "extraction_certainty": "clear",
        "recurrence": "unknown",
        "importance": 3,
        "uncertainty": True,
    }
    item.update(overrides)
    return item


class ScriptedVerifierProvider:
    def __init__(self, verdicts, *, error=None):
        self.verdicts = verdicts
        self.error = error
        self.calls = []

    async def generate_structured(self, messages, response_model):
        self.calls.append(messages)
        if self.error is not None:
            raise self.error
        return VerificationBatchResponse(items=[
            ClaimVerificationVerdict(
                candidate_index=index,
                verdict=verdict,
                reasons=[f"reason for {verdict}"],
                dimensions={"negation": verdict == "supported"},
            )
            for index, verdict in enumerate(self.verdicts)
        ])


def test_supported_semantic_verdict_is_not_auto_approved():
    provider = ScriptedVerifierProvider(["supported"])
    result = asyncio.run(ClaimVerifier(provider, enabled=True).verify(
        candidate(), source_text="I think my colleague does not trust me.",
    ))
    assert result.verdict == "supported"
    assert result.status == "supported"
    assert result.supported is True
    assert result.auto_approved is False
    assert result.review_status == "pending"
    assert result.candidate["review_status"] == "pending"
    assert result.candidate["auto_approved"] is False
    assert result.quarantined is False


def test_contradictory_claim_with_valid_quote_is_unsupported_and_quarantined():
    source = "I do not trust my colleague."
    provider = ScriptedVerifierProvider(["unsupported"])
    result = asyncio.run(ClaimVerifier(provider, enabled=True).verify(
        candidate(
            statement="I trust my colleague.",
            evidence_quote=source,
            source_stance="asserted",
            uncertainty=False,
            category="belief",
        ),
        source_text=source,
    ))
    assert result.verdict == "unsupported"
    assert result.supported is False
    assert result.quarantined is True
    assert result.candidate is None
    assert result.quarantined_candidate is not None
    assert result.quarantined_candidate["review_status"] == "pending"
    assert result.auto_approved is False


def test_partial_support_is_downgraded_not_supported():
    provider = ScriptedVerifierProvider(["partially_supported"])
    result = asyncio.run(ClaimVerifier(provider, enabled=True).verify(
        candidate(), source_text="I think my colleague does not trust me.",
    ))
    assert result.verdict == "partially_supported"
    assert result.supported is False
    assert result.downgraded is True
    assert result.candidate["uncertainty"] is True
    assert result.candidate["source_stance"] == "tentative"
    assert result.candidate["extraction_certainty"] == "ambiguous"
    assert result.auto_approved is False


def test_empty_evidence_is_quarantined_without_provider_call():
    provider = ScriptedVerifierProvider(["supported"])
    result = asyncio.run(ClaimVerifier(provider, enabled=True).verify(
        candidate(evidence_quote=""), source_text="I think my colleague does not trust me.",
    ))
    assert result.verdict == "indeterminate"
    assert result.quarantined is True
    assert provider.calls == []
    assert any("evidence quote is empty" in reason for reason in result.reasons)


def test_missing_source_is_indeterminate_without_provider_call():
    provider = ScriptedVerifierProvider(["supported"])
    result = asyncio.run(ClaimVerifier(provider, enabled=True).verify(candidate()))
    assert result.verdict == "indeterminate"
    assert result.quarantined is True
    assert provider.calls == []
    assert any("source text is missing" in reason for reason in result.reasons)


def test_order_only_verdicts_fail_closed_after_bounded_retries():
    class OrderedProvider:
        def __init__(self):
            self.calls = 0

        async def generate_structured(self, messages, response_model):
            self.calls += 1
            return {"items": [
                {"verdict": "supported"},
                {"verdict": "unsupported"},
            ]}

    provider = OrderedProvider()
    results = asyncio.run(ClaimVerifier(provider, enabled=True).verify_many(
        [candidate(), candidate(statement="My colleague is hostile.")],
        source_text="I think my colleague does not trust me.",
    ))
    assert [result.verdict for result in results] == ["indeterminate", "indeterminate"]
    assert all(
        any("verification contract failure" in reason for reason in result.reasons)
        for result in results
    )
    assert all(result.failure_kind == "contract" for result in results)
    # Two same-batch attempts, then each candidate is retried alone (three
    # single-candidate attempts) before the contract failure becomes terminal.
    assert provider.calls == 8


def test_candidates_from_the_same_source_are_batched_into_one_call():
    provider = ScriptedVerifierProvider(["supported", "unsupported"])
    verifier = ClaimVerifier(provider, enabled=True)
    candidates = [
        candidate(statement="I think my colleague does not trust me."),
        candidate(
            statement="My colleague is hostile.",
            evidence_quote="I think my colleague does not trust me.",
            source_stance="asserted",
            uncertainty=False,
        ),
    ]
    results = asyncio.run(verifier.verify_many(
        candidates, source_text="I think my colleague does not trust me.",
    ))
    assert len(provider.calls) == 1
    assert [result.verdict for result in results] == ["supported", "unsupported"]


@pytest.mark.parametrize(
    ("text", "verdict", "reason"),
    [
        ("I do not trust my colleague.", "unsupported", "negation is reversed"),
        ("If I lost my job, I would panic.", "unsupported", "conditional branch was resolved"),
        ("I used to feel safe at work.", "unsupported", "historical context was dropped"),
        ("A kollégám nem bízik bennem.", "unsupported", "attribution was changed"),
        ("I felt nervous, de aztán megnyugodtam.", "partially_supported", "mixed-language qualifier was weakened"),
    ],
)
def test_multilingual_and_semantic_dimensions_are_provider_assessed(text, verdict, reason):
    provider = ScriptedVerifierProvider([verdict])
    result = asyncio.run(ClaimVerifier(provider, enabled=True).verify(
        candidate(statement=text, evidence_quote=text), source_text=text,
    ))
    assert result.verdict == verdict
    assert result.reasons == [f"reason for {verdict}"]
    assert result.auto_approved is False


def test_third_party_attribution_is_assessed_semantically():
    source = 'My therapist said, "You avoid conflict."'
    provider = ScriptedVerifierProvider(["unsupported"])
    result = asyncio.run(ClaimVerifier(provider, enabled=True).verify(
        candidate(
            statement="My therapist believes I avoid conflict.",
            evidence_quote=source,
            category="interpretation",
            claimant="therapist",
            source_stance="asserted",
            uncertainty=False,
        ),
        source_text=source,
    ))
    assert result.verdict == "unsupported"
    assert result.quarantined is True


class DimensionFailureProvider:
    async def generate_structured(self, messages, response_model):
        return VerificationBatchResponse(items=[ClaimVerificationVerdict(
            candidate_index=0,
            verdict="supported",
            reasons=["the quote is related"],
            dimensions={"negation": False},
        )])


def test_failed_semantic_dimension_downgrades_a_supported_verdict():
    result = asyncio.run(ClaimVerifier(
        DimensionFailureProvider(), enabled=True,
    ).verify(candidate(), source_text="I think my colleague does not trust me."))
    assert result.verdict == "partially_supported"
    assert result.supported is False
    assert result.quarantined is False
    assert result.candidate["uncertainty"] is True
    assert any("failed semantic dimension" in reason for reason in result.reasons)


def test_invalid_source_span_is_quarantined_without_provider_call():
    provider = ScriptedVerifierProvider(["supported"])
    result = asyncio.run(ClaimVerifier(provider, enabled=True).verify(
        candidate(),
        source_text="I think my colleague does not trust me.",
        source_span="char:0-999",
    ))
    assert result.verdict == "indeterminate"
    assert result.quarantined is True
    assert provider.calls == []
    assert any("outside the source" in reason for reason in result.reasons)


def test_boolean_provider_verdict_is_supported_safely():
    class BooleanProvider:
        async def generate_structured(self, messages, response_model):
            return False

    result = asyncio.run(ClaimVerifier(
        BooleanProvider(), enabled=True,
    ).verify(candidate(), source_text="I think my colleague does not trust me."))
    assert result.verdict == "indeterminate"
    assert result.quarantined is True
    assert result.auto_approved is False


def test_provider_failure_is_indeterminate_and_quarantined():
    provider = ScriptedVerifierProvider([], error=RuntimeError("synthetic provider failure"))
    result = asyncio.run(ClaimVerifier(provider, enabled=True).verify(
        candidate(), source_text="I think my colleague does not trust me.",
    ))
    assert result.verdict == "indeterminate"
    assert result.quarantined is True
    assert result.provider_used is False
    assert result.provider_error == "RuntimeError"
    assert result.failure_kind == "provider"
    assert result.auto_approved is False


def test_evidence_must_match_the_referenced_source_span_exactly():
    provider = ScriptedVerifierProvider(["supported"])
    quote = "I think my colleague does not trust me."
    result = asyncio.run(ClaimVerifier(provider, enabled=True).verify(
        candidate(evidence_quote=quote),
        source_text="x" + quote,
        source_span=f"char:0-{len(quote)}",
    ))
    assert result.verdict == "indeterminate"
    assert provider.calls == []
    assert any("exactly match" in reason for reason in result.reasons)


def test_noncanonical_verdict_fails_closed():
    provider = ScriptedVerifierProvider(["probably supported"])
    result = asyncio.run(ClaimVerifier(provider, enabled=True).verify(
        candidate(), source_text="I think my colleague does not trust me.",
    ))
    assert result.verdict == "indeterminate"


def test_duplicate_explicit_candidate_indices_fail_closed_for_the_batch():
    class DuplicateIndices:
        async def generate_structured(self, messages, response_model):
            return {"items": [
                {"candidate_index": 0, "verdict": "supported"},
                {"candidate_index": 0, "verdict": "unsupported"},
            ]}

    verifier = ClaimVerifier(DuplicateIndices(), enabled=True)
    results = asyncio.run(verifier.verify_many(
        [candidate(), candidate(statement="My colleague is hostile.")],
        source_text="I think my colleague does not trust me.",
    ))
    assert [item.verdict for item in results] == ["indeterminate", "indeterminate"]
    assert all(item.failure_kind == "contract" for item in results)
    assert any("contract failure" in reason for item in results for reason in item.reasons)
    # The duplicate-index contract error is captured, not lost to a generic reason.
    assert any(
        attempt.get("contract_error") == "verification candidate-index mapping is invalid"
        for attempt in verifier.last_structured_attempts
    )


def test_complete_explicit_candidate_mapping_handles_reordered_results():
    class ReorderedProvider:
        async def generate_structured(self, messages, response_model):
            return {"items": [
                {"candidate_index": 1, "verdict": "unsupported"},
                {"candidate_index": 0, "verdict": "supported"},
            ]}

    results = asyncio.run(ClaimVerifier(ReorderedProvider(), enabled=True).verify_many(
        [candidate(), candidate(statement="My colleague is hostile.")],
        source_text="I think my colleague does not trust me.",
    ))
    assert [item.verdict for item in results] == ["supported", "unsupported"]


def test_disabled_verification_does_not_call_provider():
    provider = ScriptedVerifierProvider(["unsupported"])
    result = asyncio.run(ClaimVerifier(provider, enabled=False).verify(
        candidate(), source_text="I think my colleague does not trust me.",
    ))
    assert result.status == "skipped"
    assert result.provider_used is False
    assert provider.calls == []
    assert result.auto_approved is False


def test_cloud_gate_quarantines_without_provider_call():
    provider = ScriptedVerifierProvider(["supported"])
    result = asyncio.run(ClaimVerifier(
        provider, enabled=True, cloud_processing_allowed=False,
    ).verify(candidate(), source_text="I think my colleague does not trust me."))
    assert result.verdict == "indeterminate"
    assert result.quarantined is True
    assert provider.calls == []


def test_requires_verification_uses_metadata_not_keyword_guessing():
    assert requires_verification(candidate()) is True
    assert requires_verification(candidate(
        statement="I like quiet mornings.",
        evidence_quote="I like quiet mornings.",
        category="preference",
        claimant="user",
        source_stance="asserted",
        uncertainty=False,
    )) is False


def test_module_level_helpers_accept_provider_and_enabled():
    from psyche.memory.verification import verify_candidate, verify_candidates

    provider = ScriptedVerifierProvider(["supported"])
    result = asyncio.run(verify_candidate(
        candidate(), source_text="I think my colleague does not trust me.",
        provider=provider, enabled=True,
    ))
    assert result.verdict == "supported"

    provider = ScriptedVerifierProvider(["unsupported"])
    results = asyncio.run(verify_candidates(
        [candidate()], source_text="I think my colleague does not trust me.",
        provider=provider, enabled=True,
    ))
    assert results[0].verdict == "unsupported"


def test_verification_result_is_serializable():
    provider = ScriptedVerifierProvider(["unsupported"])
    result = asyncio.run(ClaimVerifier(provider, enabled=True).verify(
        candidate(), source_text="I think my colleague does not trust me.",
    ))
    data = result.to_dict()
    assert data["verification_id"]
    assert data["verdict"] == "unsupported"
    assert data["action"] == "quarantined"
    assert data["quarantined"] is True
    assert json.dumps(data, default=str)
