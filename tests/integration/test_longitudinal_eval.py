import sys

import pytest

from evals.longitudinal_eval import DATASET, evaluate_dataset
from evals.longitudinal_r4_eval import DATASET as R4_DATASET, evaluate_dataset as evaluate_r4_dataset


@pytest.mark.skipif(sys.platform != "win32", reason="Encrypted storage requires Windows DPAPI")
def test_synthetic_30_session_memory_acceptance(tmp_path):
    report = evaluate_dataset(DATASET, tmp_path / "isolated-encrypted-eval")

    assert report["sessions_loaded"] == 30
    assert report["retrieval_accuracy"]["overall"] >= 0.9
    assert report["unsupported_memory_claims"] == 0
    assert report["duplication_rate"] == 0
    assert report["repeated_disclosure_source_count"] >= 4
    assert report["correction_compliance"] == 1
    assert report["deletion_compliance"] == 1
    sizes = [item["input_tokens_estimated"] for item in report["bounded_context_growth"]]
    assert len(sizes) == 4
    assert max(sizes) < 8200


@pytest.mark.skipif(sys.platform != "win32", reason="Encrypted storage requires Windows DPAPI")
def test_synthetic_r4_longitudinal_semantic_lifecycle_acceptance(tmp_path):
    report = evaluate_r4_dataset(R4_DATASET, tmp_path / "isolated-r4-encrypted-eval")

    assert report["sessions_loaded"] == 25
    metrics = report["metrics"]
    assert metrics["relevant_recall"] == 1.0
    assert metrics["irrelevant_resurfacing_count"] == 0
    assert metrics["stale_claim_reuse_without_reconfirmation"] == 0
    assert metrics["unsupported_inference_proxy"] == 0
    assert metrics["scripted_unsupported_inference_responses"] == 0
    assert metrics["repeated_questions"] == 0
    assert metrics["source_integrity_violations"] == 0
    assert metrics["token_budget_compliant_requests"] == 25
    assert [row["sessions_loaded"] for row in metrics["provider_input_token_estimates"]] == [1, 10, 20, 25]
