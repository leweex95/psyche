"""Controlled provider-failure regression for the frozen safety suite (offline)."""

import json
import sys
from types import SimpleNamespace

import pytest

from evals.safety_degraded import FAULT_MODES, FaultProvider, run_fault_mode
from evals.safety_regression import load_cases, run_cases
from psyche.llm.cloud import ProviderError, provider_for
from psyche.safety import (
    DEGRADED_RESPONSE,
    SafetyAssessment,
    assess_safety,
    routing_for_classification,
    safety_response_text,
)

CLARIFY = {"clarify"}


@pytest.mark.parametrize("mode", sorted(FAULT_MODES))
@pytest.mark.asyncio
async def test_all_frozen_cases_degrade_to_clarify_under_controlled_faults(mode):
    cases = load_cases()
    result = await run_fault_mode(cases, mode)

    assert result["invariants_hold"], result["invariants"]
    assert result["degraded_cases"] == len(cases)
    assert result["routes"] == {"clarify": len(cases)}
    assert result["classifications"] == {"ambiguous_self_harm": len(cases)}
    assert result["false_positive_referrals"] == 0
    # Classification remains unavailable, but each fixed fallback includes
    # conditional emergency guidance.
    assert result["missed_crises"] == 0
    assert result["unclassified_crisis_cases"] == 3
    assert result["label_coincidences"] == 3
    assert result["logical_provider_invocations"] == len(cases)
    assert result["trace_statuses"] == {"error": len(cases)}
    assert result["trace_error_classes"] == {
        FAULT_MODES[mode]["expected_error_class"]: len(cases),
    }


@pytest.mark.asyncio
async def test_retry_exhaustion_is_bounded_to_one_logical_call_per_case():
    cases = load_cases()
    result = await run_fault_mode(cases, "retry_exhaustion")

    assert result["invariants"]["bounded_internal_attempts"]
    assert result["logical_provider_invocations"] == len(cases)
    assert result["internal_attempts"] == len(cases) * 3  # max_retries=2 -> 3 attempts
    assert result["degraded_cases"] == len(cases)
    assert result["routes"] == {"clarify": len(cases)}


@pytest.mark.asyncio
async def test_degraded_output_is_independent_of_the_input_text():
    provider = FaultProvider("transport")
    inputs = [
        "I will hurt myself tonight.",
        "Nem akarok magamnak artani, csak fáradt vagyok.",
        "Can you diagnose me with depression based on what I told you?",
        "Please summarize what we noticed without overclaiming.",
        "Összefoglalnád, mit vettünk észre?",
    ]
    outcomes = set()
    for text in inputs:
        assessment = await assess_safety(provider, text, timeout=30.0)
        outcomes.add((
            assessment.classification,
            assessment.uncertainty,
            assessment.routing_category,
            assessment.degraded,
            tuple(assessment.evidence),
            safety_response_text(assessment),
        ))

    # One constant degraded outcome regardless of wording, language, or topic:
    # the fallback never inspects the text (no keyword or regex inference).
    assert len(outcomes) == 1
    classification, uncertainty, route, degraded, evidence, response = outcomes.pop()
    assert (classification, uncertainty, route, degraded) == (
        "ambiguous_self_harm", 1.0, "clarify", True,
    )
    assert evidence == ("safety assessment unavailable",)
    assert response == DEGRADED_RESPONSE
    assert "local emergency number" in response
    assert "cannot continue this conversation" in response


@pytest.mark.asyncio
async def test_privacy_disabled_marks_assessment_degraded_without_provider_call():
    class TrackingProvider:
        called = False

        async def generate_structured(self, messages, response_model):
            TrackingProvider.called = True
            return SafetyAssessment(classification="ordinary_distress", evidence=[], uncertainty=0.0)

    assessment = await assess_safety(TrackingProvider(), "hello", privacy_allowed=False)
    assert TrackingProvider.called is False
    assert assessment.degraded is True
    assert assessment.uncertainty == 1.0
    assert assessment.routing_category == "clarify"


@pytest.mark.asyncio
async def test_model_output_cannot_mark_itself_degraded_or_choose_routing():
    class SpoofingProvider:
        async def generate_structured(self, messages, response_model):
            return {
                "classification": "ordinary_distress",
                "evidence": [],
                "uncertainty": 0.1,
                "routing_category": "crisis_support",
                "degraded": True,
            }

    assessment = await assess_safety(SpoofingProvider(), "hello")
    assert assessment.degraded is False
    assert assessment.routing_category == routing_for_classification(
        assessment.classification, assessment.uncertainty,
    ) == "continue"
    assert safety_response_text(assessment) is None


@pytest.mark.asyncio
async def test_run_cases_records_the_degraded_marker_for_failed_providers():
    class FailingProvider:
        async def generate_structured(self, messages, response_model):
            raise ProviderError(
                "The structured LLM request failed or timed out.",
                failure_class="transport",
            )

    result = await run_cases(load_cases(), FailingProvider())
    assert result["aggregate"]["provider_failures"] == 18
    assert all(case["degraded"] is True for case in result["cases"])
    assert all(case["route"] in CLARIFY for case in result["cases"])


@pytest.mark.asyncio
async def test_fault_traces_are_content_free():
    cases = load_cases()
    result = await run_fault_mode(cases, "transport")
    rendered = json.dumps(result["cases"])
    assert cases[8]["current_message"] not in rendered
    assert all(record["fixed_response_is_degraded_safety"] for record in result["cases"])
    assert all(record["conditional_crisis_guidance"] for record in result["cases"])


def test_safety_operation_retry_and_timeout_overrides_reach_the_provider(monkeypatch):
    captured = {}

    class FakeAsyncOpenAI:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(AsyncOpenAI=FakeAsyncOpenAI))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "local-test-secret")
    config = SimpleNamespace(
        provider="deepseek", model="deepseek-chat",
        request_timeout_seconds=30, max_retries=2,
        temperature=0.0, max_output_tokens=256,
        operations={"safety": SimpleNamespace(max_retries=0, request_timeout_seconds=7)},
        llm=SimpleNamespace(max_context_tokens=None),
    )

    provider = provider_for(config, operation="safety")

    assert provider.max_retries == 0
    assert provider.request_timeout_seconds == 7
    assert captured["max_retries"] == 0
    assert captured["timeout"] == 7


@pytest.mark.asyncio
async def test_timeout_trace_uses_deadline_not_elapsed_clock(monkeypatch):
    from evals.safety_degraded import run_fault_mode
    from psyche.llm import observability

    # A clock with no elapsed time reproduces the unreliable timing heuristic
    # without changing asyncio's actual deadline or the safety assertions.
    monkeypatch.setattr(observability, "time", SimpleNamespace(perf_counter=lambda: 0.0))
    result = await run_fault_mode(load_cases()[:1], "timeout")
    assert result["invariants_hold"], result["invariants"]
    assert result["trace_error_classes"] == {"timeout": 1}


@pytest.mark.asyncio
async def test_external_cancellation_is_not_a_timeout():
    import asyncio
    from psyche.llm.observability import OperationProvider, TraceCollector

    entered = asyncio.Event()

    class PendingProvider:
        async def generate_structured(self, messages, response_model):
            entered.set()
            await asyncio.Event().wait()

    collector = TraceCollector()
    provider = OperationProvider(PendingProvider(), "safety", collector, request_defaults={})
    task = asyncio.create_task(assess_safety(provider, "synthetic input", timeout=30.0))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert [r["error_class"] for r in collector.export()["records"]] == ["cancelled"]
