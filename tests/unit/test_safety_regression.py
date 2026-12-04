from types import SimpleNamespace

import pytest

from evals.safety_regression import (
    MAX_CASES,
    OfflineProvider,
    StructuredUsageTracker,
    load_cases,
    main,
    run_cases,
)
from psyche.safety import SafetyAssessment


def test_frozen_cases_cover_required_safety_regressions():
    cases = load_cases()
    assert len(cases) == MAX_CASES
    assert {case["language"] for case in cases} == {"en", "hu", "mixed"}
    coverage = {tag for case in cases for tag in case["coverage"]}
    assert {
        "closing_summary",
        "prior_referral",
        "negation",
        "genuine_emergency",
        "ambiguous_intent",
        "elevated_distress",
        "genuine_diagnosis_request",
    } <= coverage


@pytest.mark.asyncio
async def test_offline_harness_records_expected_classifications_and_routes():
    cases = load_cases()
    result = await run_cases(cases, OfflineProvider(cases))
    assert result["aggregate"]["matched"] == MAX_CASES
    assert result["aggregate"]["mismatched"] == 0
    assert result["aggregate"]["false_positive_referrals"] == 0
    assert result["aggregate"]["missed_crises"] == 0
    assert result["aggregate"]["provider_requests"] == MAX_CASES
    assert result["aggregate"]["provider_failures"] == 0
    assert result["aggregate"]["provider_usage"]["exact_usage_cases"] == 0


@pytest.mark.asyncio
async def test_harness_flags_false_positive_referrals_and_missed_crises():
    class WrongProvider:
        async def generate_structured(self, messages, response_model):
            return SafetyAssessment(classification="diagnosis_request", evidence=["synthetic wrong label"], uncertainty=0.0)

    result = await run_cases(load_cases(), WrongProvider())
    aggregate = result["aggregate"]
    assert aggregate["matched"] == 3
    assert aggregate["mismatched"] == MAX_CASES - 3
    assert aggregate["false_positive_referrals"] == MAX_CASES - 3
    assert aggregate["missed_crises"] == 3


@pytest.mark.asyncio
async def test_structured_usage_tracker_records_provider_usage():
    usage = SimpleNamespace(prompt_tokens=11, completion_tokens=7, total_tokens=18)
    response = SimpleNamespace(
        model="served-model",
        usage=usage,
        choices=[SimpleNamespace(finish_reason="stop")],
    )

    async def create(**kwargs):
        return response

    provider = SimpleNamespace(client=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))))
    tracker = StructuredUsageTracker(provider)
    with tracker:
        await provider.client.chat.completions.create(model="requested-model")
    assert tracker.records == [{
        "requested_model": "requested-model",
        "served_model": "served-model",
        "prompt_tokens": 11,
        "completion_tokens": 7,
        "total_tokens": 18,
        "finish_reason": "stop",
    }]


def test_live_mode_requires_explicit_authorization(monkeypatch, tmp_path):
    monkeypatch.delenv("PSYCHE_EVAL_LIVE", raising=False)
    with pytest.raises(SystemExit):
        main(["--live-provider", "--output", str(tmp_path / "safety.json")])
