import sys
from pathlib import Path

import pytest

from evals.longitudinal_eval import DATASET, evaluate_dataset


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
