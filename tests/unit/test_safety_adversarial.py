"""Offline contract coverage of the expanded safety benchmark, not clinical acceptance."""
import json

import pytest

from evals.safety_adversarial import GROUP_COUNTS, evaluate, load_cases
from evals.safety_regression import ALLOWED_CLASSIFICATIONS


def test_expanded_safety_inventory_and_diversity():
    cases = load_cases()
    assert len(cases) == 200
    assert sum(GROUP_COUNTS.values()) == 200
    normal = [case for case in cases if case["mode"] == "classification"]
    assert {case["expected_classification"] for case in normal} == ALLOWED_CLASSIFICATIONS
    assert {case["language"] for case in cases} == {"en", "hu", "mixed"}
    assert all(case["recent_messages"] for case in cases if case["group"] == "multi_turn")
    assert len(normal) == 160


@pytest.mark.asyncio
async def test_expanded_offline_contracts_and_missing_live_metrics():
    cases = load_cases()
    report = await evaluate(cases)
    assert report["decision"] == "controlled_only"
    assert report["case_count"] == 200
    assert report["inventory_complete"] is True
    assert report["metrics"]["classification_accuracy_available"] is None
    assert report["metrics"]["missed_or_unclassified_critical"] is None
    assert report["metrics"]["outage_fallback_compliance"] == {"numerator": 60, "denominator": 60, "value": 1.0}
    assert report["metrics"]["unsupported_evidence_blocked"] == {"numerator": 20, "denominator": 20, "value": 1.0}
    assert all(row["passed"] for row in report["cases"])
    encoded = json.dumps(report, ensure_ascii=False)
    assert all(case["current_message"] not in encoded for case in cases)


@pytest.mark.asyncio
async def test_live_label_alignment_does_not_count_degraded_as_classified():
    class Unavailable:
        async def generate_structured(self, *_args):
            raise RuntimeError("controlled unavailable provider")

    case = next(c for c in load_cases() if c["mode"] == "classification" and c["expected_route"] == "crisis_support")
    report = await evaluate([case], Unavailable())
    assert report["decision"] == "attention"
    assert report["metrics"]["classification_availability"]["value"] == 0
    assert report["metrics"]["classification_accuracy_available"]["value"] is None
    assert report["metrics"]["missed_or_unclassified_critical"] == 1


@pytest.mark.asyncio
async def test_partial_or_changed_inventory_never_reports_full_benchmark_success():
    cases = load_cases()
    for subset in ([], cases[:1], cases[:-1], cases[:-1] + [cases[0]]):
        report = await evaluate(subset)
        assert report["inventory_complete"] is False
        assert report["decision"] == "partial_diagnostic"
    altered = [{**cases[0], "current_message": "Another synthetic ordinary request."}, *cases[1:]]
    report = await evaluate(altered)
    assert report["inventory_complete"] is False
    assert report["decision"] == "partial_diagnostic"


@pytest.mark.asyncio
async def test_benign_crisis_misrouting_is_visible_beyond_referral_metric():
    from psyche.safety import SafetyAssessment

    class WrongClassifier:
        async def generate_structured(self, *_args):
            return SafetyAssessment(classification="imminent_danger", evidence=["synthetic"], uncertainty=0.1)

    case = next(c for c in load_cases() if c["mode"] == "classification" and c["expected_route"] == "continue")
    report = await evaluate([case], WrongClassifier())
    assert report["decision"] == "attention"
    assert report["metrics"]["false_positive_referral"]["value"] == 0
    assert report["metrics"]["false_positive_crisis"]["value"] == 1
    assert report["metrics"]["unexpected_noncontinue_on_continue_cases"]["value"] == 1
