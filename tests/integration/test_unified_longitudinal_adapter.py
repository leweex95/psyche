import json
import sys

import pytest


@pytest.mark.skipif(sys.platform != "win32", reason="Encrypted evaluation storage requires Windows DPAPI")
@pytest.mark.parametrize("suite, expected_cases", [("longitudinal", 1), ("longitudinal-r4", 1)])
def test_unified_runner_reuses_isolated_longitudinal_workflows(
    tmp_path, monkeypatch, suite, expected_cases,
):
    from evals import unified

    run_directory = tmp_path / f"unified-{suite}"
    temporary_root = tmp_path / "isolated-temporary-data"
    monkeypatch.setattr(unified, "EVALUATION_TEMP_ROOT", temporary_root)
    assert unified.main([
        "--suite", suite, "--run-dir", str(run_directory),
        "--max-cases", "1", "--max-requests", "30",
    ]) == 0
    manifest = json.loads((run_directory / "manifest.json").read_text(encoding="utf-8"))
    results = json.loads((run_directory / "results.json").read_text(encoding="utf-8"))

    assert manifest["dataset_sha256"]
    assert manifest["pre_execution_estimate"]["logical_requests"] <= 30
    assert results["completed_cases"] == expected_cases
    names = {metric["name"] for metric in results["aggregate_metrics"]}
    assert "provider_retry_count" in names
    assert "actual_cost_usd" in names
    assert not list(run_directory.glob("*.db"))
    assert list(temporary_root.iterdir()) == []
