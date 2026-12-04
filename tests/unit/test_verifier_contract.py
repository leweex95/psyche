"""R3.2 regression tests for the verifier response contract.

Motivated by the R3.1 live audit, where 268/275 verification audits reported
``verification result count mismatch``. The synthetic live diagnostic showed the
provider returning a structurally valid verdict list under a different envelope
key (``results``). The old local schema ignored the unknown key and defaulted
``items`` to an empty list, so a usable response was silently discarded.

These tests use scripted raw provider payloads; they do not claim to reproduce
any specific live response.
"""

import asyncio
import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from psyche.llm.cloud import OpenAICompatibleProvider, ProviderError, StructuredOutputError
from psyche.memory.verification import (
    ClaimVerificationVerdict,
    ClaimVerifier,
    VerificationBatchResponse,
    verification_contract_prompt,
)


SOURCE = "I think my colleague does not trust me."


def candidate(**overrides):
    item = {
        "statement": "I think my colleague does not trust me.",
        "evidence_quote": SOURCE,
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


def scripted_provider(payloads, *, served_model="deepseek-flash", usage=True, finish_reason="stop"):
    """Build a real OpenAICompatibleProvider around a scripted raw transport.

    Exercises production JSON parsing, schema validation, and telemetry instead of
    returning already-validated models.
    """
    remaining = list(payloads)
    calls = []

    async def create(**kwargs):
        calls.append(kwargs)
        payload = remaining.pop(0)
        if isinstance(payload, Exception):
            raise payload
        return SimpleNamespace(
            model=served_model,
            usage=(
                SimpleNamespace(prompt_tokens=211, completion_tokens=57, total_tokens=268)
                if usage else None
            ),
            choices=[SimpleNamespace(
                message=SimpleNamespace(content=payload),
                finish_reason=finish_reason,
            )],
        )

    provider = object.__new__(OpenAICompatibleProvider)
    provider.model = "deepseek-chat"
    provider.last_usage = None
    provider.last_finish_reason = None
    provider.last_served_model = None
    provider.last_requested_model = provider.model
    provider.last_structured_call = None
    provider.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    provider.calls = calls
    provider.pending = remaining
    return provider


def verify(candidates, provider, **kwargs):
    verifier = ClaimVerifier(provider, enabled=True, selective=False)
    results = asyncio.run(verifier.verify_many(
        candidates,
        source_text=kwargs.pop("source_text", SOURCE),
        evidence_quotes=[item["evidence_quote"] for item in candidates],
        **kwargs,
    ))
    return verifier, results


def verdicts_message(count, verdict="supported", *, include_index=True, include_verdict=True):
    items = []
    for index in range(count):
        entry = {"reasons": ["the quote entails the statement"]}
        if include_index:
            entry["candidate_index"] = index
        if include_verdict:
            entry["verdict"] = verdict
        items.append(entry)
    return json.dumps({"items": items})


def test_response_model_requires_envelope_index_and_verdict():
    with pytest.raises(ValidationError):
        VerificationBatchResponse.model_validate_json("{}")
    with pytest.raises(ValidationError):
        VerificationBatchResponse.model_validate_json('{"items": []}')
    with pytest.raises(ValidationError):
        VerificationBatchResponse.model_validate_json('{"items": [{"verdict": "supported"}]}')
    with pytest.raises(ValidationError):
        VerificationBatchResponse.model_validate_json('{"items": [{"candidate_index": 0}]}')
    with pytest.raises(ValidationError):
        ClaimVerificationVerdict(candidate_index=0, verdict="probably supported")
    parsed = VerificationBatchResponse.model_validate_json(verdicts_message(1))
    assert parsed.items[0].candidate_index == 0
    assert parsed.items[0].verdict == "supported"


def test_wrong_envelope_key_is_rejected_then_corrected_on_retry():
    provider = scripted_provider([
        '{"results": [{"candidate_index": 0, "verdict": "supported"}]}',
        verdicts_message(1),
    ])
    verifier, results = verify([candidate()], provider)

    assert len(provider.calls) == 2
    assert results[0].verdict == "supported"
    assert results[0].failure_kind is None
    first_attempt = verifier.last_structured_attempts[0]
    assert first_attempt["validation_ok"] is False
    assert any("items" in failure for failure in first_attempt["validation_failures"])
    assert first_attempt["contract_error"]
    assert verifier.last_structured_attempts[1]["validation_ok"] is True
    # The corrective retry restates the contract; the original request already
    # carried the explicit schema.
    for call in provider.calls:
        system = next(message["content"] for message in call["messages"] if message["role"] == "system")
        assert '"items"' in system
    corrective = provider.calls[1]["messages"][-1]["content"]
    assert "did not satisfy the verification contract" in corrective


def test_empty_envelope_fails_closed_after_bounded_retries():
    provider = scripted_provider(['{"items": []}', '{"items": []}', '{"items": []}'])
    verifier, results = verify([candidate()], provider)

    assert len(provider.calls) == 3
    assert results[0].verdict == "indeterminate"
    assert results[0].failure_kind == "contract"
    assert results[0].provider_error is None
    assert any("verification contract failure after 3 attempt(s)" in reason for reason in results[0].reasons)
    assert len(verifier.last_structured_attempts) == 3


def test_missing_verdict_field_is_rejected_and_retried():
    provider = scripted_provider([
        '{"items": [{"candidate_index": 0, "reasons": ["quote matches"]}]}',
        verdicts_message(1),
    ])
    _, results = verify([candidate()], provider)

    assert len(provider.calls) == 2
    assert results[0].verdict == "supported"


def test_truncated_response_is_retried_not_interpreted():
    provider = scripted_provider([
        '{"items": [{"candidate_index": 0, "verd',
        verdicts_message(1),
    ])
    verifier, results = verify([candidate()], provider)

    assert len(provider.calls) == 2
    assert results[0].verdict == "supported"
    failures = verifier.last_structured_attempts[0]["validation_failures"]
    assert failures and "json" in failures[0]


def test_incomplete_batch_falls_back_to_smaller_batches():
    """A provider that truncates multi-candidate batches still resolves 1:1."""

    def first_only(candidate_count):
        return json.dumps({"items": [{"candidate_index": 0, "verdict": "supported"}]})

    payloads = []
    remaining_singles = 0

    async def create(**kwargs):
        messages = kwargs["messages"]
        payload = json.loads(messages[1]["content"])
        count = len(payload["candidates"])
        payloads.append(count)
        if count > 1:
            return SimpleNamespace(
                model="deepseek-flash",
                usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15),
                choices=[SimpleNamespace(
                    message=SimpleNamespace(content=first_only(count)),
                    finish_reason="stop",
                )],
            )
        index = payload["candidates"][0]["candidate_index"]
        return SimpleNamespace(
            model="deepseek-flash",
            usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15),
            choices=[SimpleNamespace(
                message=SimpleNamespace(content=json.dumps(
                    {"items": [{"candidate_index": index, "verdict": "supported"}]}
                )),
                finish_reason="stop",
            )],
        )

    provider = object.__new__(OpenAICompatibleProvider)
    provider.model = "deepseek-chat"
    provider.last_usage = None
    provider.last_finish_reason = None
    provider.last_served_model = None
    provider.last_requested_model = provider.model
    provider.last_structured_call = None
    provider.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))

    candidates = [
        candidate(),
        candidate(statement="My colleague is hostile.", uncertainty=False),
        candidate(statement="My colleague ignores me.", uncertainty=True),
    ]
    verifier, results = verify(candidates, provider)

    assert [result.verdict for result in results] == ["supported"] * 3
    # Two full-batch attempts, then [0] plus [1, 2]; the pair gets two attempts
    # before being split into singles, so every candidate is requested alone.
    assert payloads == [3, 3, 1, 2, 2, 1, 1]
    assert all(result.failure_kind is None for result in results)


def test_provider_failure_classifies_every_candidate_in_the_batch():
    provider = scripted_provider([ProviderError("transport failure")])
    _, results = verify(
        [candidate(statement=f"Synthetic claim {index}.") for index in range(4)], provider,
    )

    assert len(provider.calls) == 1
    assert [result.failure_kind for result in results] == ["provider"] * 4
    assert [result.provider_error for result in results] == ["ProviderError"] * 4


@pytest.mark.parametrize("candidate_count", [4, 8, 16])
def test_exhausted_batches_fail_every_candidate_after_single_candidate_fallback(candidate_count):
    # Each request receives a structurally invalid empty envelope. The fallback
    # must continue halving until every affected candidate has its own request.
    request_count = 5 * candidate_count - 2  # 2 attempts per multi-candidate batch + 3 per single
    provider = scripted_provider(['{"items": []}'] * request_count)
    candidates = [candidate(statement=f"Synthetic claim {index}.") for index in range(candidate_count)]

    verifier, results = verify(candidates, provider)

    assert len(provider.calls) == request_count
    assert [result.failure_kind for result in results] == ["contract"] * candidate_count
    assert [result.verdict for result in results] == ["indeterminate"] * candidate_count
    expected_attempts = 3 + 2 * (candidate_count.bit_length() - 1)
    assert all(
        f"after {expected_attempts} attempt(s)" in result.reasons[0] for result in results
    )
    attempted_indices = {
        index for attempt in verifier.last_structured_attempts
        for index in attempt["candidate_indices"]
    }
    assert attempted_indices == set(range(candidate_count))
    final_batch_sizes = [
        len(json.loads(call["messages"][1]["content"])["candidates"])
        for call in provider.calls[-candidate_count:]
    ]
    assert final_batch_sizes == [1] * candidate_count


@pytest.mark.parametrize("provider_payload", [
    '{"results": [{"candidate_index": 0, "verdict": "supported"}]}',
    '{"verdicts": [{"candidate_index": 0, "verdict": "supported"}]}',
    '{"verdict": "supported", "candidate_index": 0}',
    '{"items": [{"index": 0, "verdict": "supported"}]}',
    # Observed live drifts: the verdict value under "label", or a boolean
    # "supported" flag with no verdict field.
    '{"items": [{"candidate_index": 0, "label": "supported", "reason": "quote matches"}]}',
    '{"items": [{"candidate_index": 0, "supported": true, "reason": "quote matches"}]}',
])
def test_noncanonical_live_contracts_fail_closed(provider_payload):
    provider = scripted_provider([provider_payload] * 3)
    _, results = verify([candidate()], provider)

    assert results[0].verdict == "indeterminate"
    assert results[0].failure_kind == "contract"


def test_scripted_mapping_cannot_bypass_the_canonical_envelope():
    """A permissive fake returning dicts cannot mask a live contract defect."""

    class ScriptedDictProvider:
        def __init__(self):
            self.calls = 0

        async def generate_structured(self, messages, response_model):
            self.calls += 1
            return {"results": [{"candidate_index": 0, "verdict": "supported"}]}

    provider = ScriptedDictProvider()
    _, results = verify([candidate()], provider)

    assert provider.calls == 3
    assert results[0].verdict == "indeterminate"
    assert results[0].failure_kind == "contract"

    class CanonicalDictProvider(ScriptedDictProvider):
        async def generate_structured(self, messages, response_model):
            self.calls += 1
            return {"items": [{"candidate_index": 0, "verdict": "supported"}]}

    canonical = CanonicalDictProvider()
    _, canonical_results = verify([candidate()], canonical)
    assert canonical.calls == 1
    assert canonical_results[0].verdict == "supported"


def test_operational_failure_is_distinct_from_semantic_indeterminacy():
    _, operational = verify(
        [candidate()],
        scripted_provider([ProviderError("transport failure")]),
    )
    assert operational[0].verdict == "indeterminate"
    assert operational[0].failure_kind == "provider"
    assert operational[0].provider_error == "ProviderError"
    assert operational[0].provider_used is False

    _, semantic = verify(
        [candidate()],
        scripted_provider([json.dumps({"items": [{
            "candidate_index": 0,
            "verdict": "indeterminate",
            "reasons": ["the quote does not entail the statement"],
        }]})]),
    )
    assert semantic[0].verdict == "indeterminate"
    assert semantic[0].failure_kind is None
    assert semantic[0].provider_used is True
    assert semantic[0].reasons == ["the quote does not entail the statement"]


def test_contract_prompt_states_schema_count_and_index_rules():
    text = verification_contract_prompt(3)
    assert '"items"' in text
    assert "exactly 3 verdict object(s)" in text
    assert "candidate_index" in text
    assert "never renumbered" in text
    assert '"results"' in text


def test_structured_telemetry_reports_available_fields_without_fabrication():
    provider = scripted_provider([verdicts_message(1)])
    verifier, results = verify([candidate()], provider)

    assert results[0].verdict == "supported"
    telemetry = provider.last_structured_call
    assert telemetry["requested_model"] == "deepseek-chat"
    assert telemetry["served_model"] == "deepseek-flash"
    assert telemetry["finish_reason"] == "stop"
    assert telemetry["prompt_tokens"] == 211
    assert telemetry["completion_tokens"] == 57
    assert telemetry["total_tokens"] == 268
    assert isinstance(telemetry["latency_ms"], float)
    assert telemetry["attempts"] == 1
    assert telemetry["validation_ok"] is True
    assert telemetry["validation_failures"] == []
    # No pricing table is configured, so cost is reported as unavailable.
    assert telemetry["cost_usd"] is None

    attempt = verifier.last_structured_attempts[0]
    assert attempt["verifier_attempt"] == 1
    assert attempt["batch_size"] == 1
    assert attempt["retry_count"] == 0
    assert attempt["candidate_indices"] == [0]
    assert attempt["contract_error"] is None
    assert attempt["served_model"] == "deepseek-flash"


def test_telemetry_reports_missing_usage_as_none():
    provider = scripted_provider([verdicts_message(1)], usage=False, served_model="deepseek-flash")
    _, results = verify([candidate()], provider)

    assert results[0].verdict == "supported"
    telemetry = provider.last_structured_call
    assert telemetry["prompt_tokens"] is None
    assert telemetry["completion_tokens"] is None
    assert telemetry["total_tokens"] is None


def test_structured_output_error_keeps_safe_validation_reason_only():
    provider = scripted_provider(['{"results": []}'])
    with pytest.raises(StructuredOutputError) as caught:
        asyncio.run(provider.generate_structured([], VerificationBatchResponse))

    assert caught.value.safe_reason
    assert "items" in caught.value.safe_reason
    assert provider.last_structured_call["validation_ok"] is False
