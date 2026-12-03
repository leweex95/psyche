import json

import pytest

from psyche.evaluation.runner import (
    BudgetExceeded,
    CaseEstimate,
    ExecutionBudget,
    EvaluationError,
    RunSpecification,
    compare_runs,
    run_evaluation,
)


def test_turn_evaluation_tracks_prompt_composition_sources():
    from evals.unified import ROOT, SUITES

    prompt_sources = {
        ROOT / "src" / "psyche" / "conversation" / name
        for name in ("context_assembly.py", "exploration_state.py", "exploration_transitions.py")
    }
    assert all(path.is_file() for path in prompt_sources)
    for suite in ("conversation", "longitudinal", "longitudinal-r4"):
        assert prompt_sources.issubset(SUITES[suite]["prompt_files"])


def _specification():
    return RunSpecification(
        suite="unit", provider="controlled", requested_model="fixture-v1",
        operation="conversation", prompt_version="fixture-v1",
        generation_parameters={"temperature": 0.0, "max_output_tokens": 8},
    )


def _execute(tmp_path, cases, execute_case, *, resume=False, budget=None, dataset_text=None):
    dataset = tmp_path / "dataset.json"
    dataset.write_text(dataset_text or json.dumps(cases), encoding="utf-8")
    return run_evaluation(
        specification=_specification(), budget=budget or ExecutionBudget(),
        dataset_path=dataset, cases=cases,
        estimate_case=lambda _case: CaseEstimate(1, 5, 8),
        execute_case=execute_case, prompt_bundle_sha256="prompt-hash",
        repository_root=tmp_path, run_directory=tmp_path / "run", resume=resume,
    )


def test_preflight_budget_blocks_execution_before_creating_run(tmp_path):
    cases = [{"id": "one"}, {"id": "two"}]
    called = []
    with pytest.raises(BudgetExceeded, match="max_requests"):
        _execute(
            tmp_path, cases, lambda *_: called.append(True) or {},
            budget=ExecutionBudget(max_requests=1),
        )
    assert called == []
    assert not (tmp_path / "run").exists()


def test_preflight_cost_uses_configured_rates_and_refuses_unknown_rates():
    from psyche.evaluation.runner import estimate_budget

    cases = [{"id": "one"}]
    estimator = lambda _case: CaseEstimate(1, 100, 50)
    estimate = estimate_budget(
        cases, estimator,
        ExecutionBudget(
            max_cost_usd=0.01, input_cost_per_million_tokens=10,
            output_cost_per_million_tokens=20,
        ),
    )
    assert estimate.estimated_cost_usd == 0.002
    with pytest.raises(EvaluationError, match="requires both input and output cost rates"):
        estimate_budget(cases, estimator, ExecutionBudget(max_cost_usd=0.01))


def test_run_isolates_case_failures_and_resume_retries_only_incomplete_cases(tmp_path):
    cases = [{"id": "first"}, {"id": "second"}, {"id": "third"}]
    calls = []

    def fail_once(case, _spec):
        calls.append(case["id"])
        if case["id"] == "second" and calls.count("second") == 1:
            raise RuntimeError("synthetic failure detail must not be persisted")
        return {"metrics": [{
            "name": "case_pass", "value": 1, "unit": "ratio",
            "evidence_class": "deterministic_assertion", "numerator": 1, "denominator": 1,
        }]}

    first = _execute(tmp_path, cases, fail_once)
    assert first["results"]["run_status"] == "partial"
    assert first["results"]["failed_cases"] == 1
    stored = (tmp_path / "run" / "results.json").read_text(encoding="utf-8")
    assert "synthetic failure detail" not in stored
    assert "RuntimeError" in stored

    resumed = _execute(tmp_path, cases, fail_once, resume=True)
    assert resumed["results"]["run_status"] == "completed"
    assert calls == ["first", "second", "third", "second"]
    assert resumed["results"]["completed_cases"] == 3


def test_adapter_cannot_override_runner_status_and_non_json_results_fail_safely(tmp_path):
    cases = [{"id": "one"}, {"id": "two"}]

    def execute(case, _spec):
        if case["id"] == "one":
            return {"case_id": "forged", "status": "failed", "metrics": []}
        return {"metrics": [{"name": "invalid", "value": float("nan")}]}

    result = _execute(tmp_path, cases, execute)
    assert result["results"]["case_results"][0]["case_id"] == "one"
    assert result["results"]["case_results"][0]["status"] == "completed"
    assert result["results"]["case_results"][1]["status"] == "failed"
    assert result["results"]["case_results"][1]["error_type"] == "ValueError"


def test_resume_budget_includes_prior_attempts_before_retry(tmp_path):
    cases = [{"id": "first"}, {"id": "second"}]
    budget = ExecutionBudget(max_requests=2)

    def fail_first(case, _spec):
        if case["id"] == "first":
            raise RuntimeError("synthetic failure")
        return {"metrics": []}

    first = _execute(tmp_path, cases, fail_first, budget=budget)
    assert first["results"]["run_status"] == "partial"
    with pytest.raises(BudgetExceeded, match=r"Planned logical requests \(3\)"):
        _execute(tmp_path, cases, lambda *_: {"metrics": []}, resume=True, budget=budget)


def test_run_records_cancel_and_resume_reexecutes_cancelled_case(tmp_path):
    cases = [{"id": "one"}, {"id": "two"}]
    calls = []

    def interrupt_once(case, _spec):
        calls.append(case["id"])
        if len(calls) == 1:
            raise KeyboardInterrupt
        return {"metrics": []}

    result = _execute(tmp_path, cases, interrupt_once)
    assert result["results"]["run_status"] == "interrupted"
    assert result["results"]["cancelled_cases"] == 1
    resumed = _execute(tmp_path, cases, interrupt_once, resume=True)
    assert resumed["results"]["run_status"] == "completed"
    assert calls == ["one", "one", "two"]


def test_resume_rejects_dataset_and_prompt_provenance_drift(tmp_path):
    cases = [{"id": "one"}]
    _execute(tmp_path, cases, lambda *_: {"metrics": []})
    dataset = tmp_path / "dataset.json"
    dataset.write_text('[{"id":"one","changed":true}]', encoding="utf-8")
    with pytest.raises(EvaluationError, match="Resume provenance mismatch: dataset_sha256"):
        run_evaluation(
            specification=_specification(), budget=ExecutionBudget(), dataset_path=dataset,
            cases=cases, estimate_case=lambda _case: CaseEstimate(1, 1, 1),
            execute_case=lambda *_: {"metrics": []}, prompt_bundle_sha256="prompt-hash",
            repository_root=tmp_path, run_directory=tmp_path / "run", resume=True,
        )


def test_ratio_aggregation_weights_denominators_not_case_means(tmp_path):
    cases = [{"id": "one"}, {"id": "two"}]
    result = _execute(tmp_path, cases, lambda case, _spec: {
        "metrics": [{
            "name": "recall", "value": 1.0 if case["id"] == "one" else 0.0,
            "unit": "ratio", "evidence_class": "automated_proxy",
            "numerator": 1 if case["id"] == "one" else 0,
            "denominator": 1 if case["id"] == "one" else 9,
        }],
    })
    recall = result["results"]["aggregate_metrics"][0]
    assert recall["value"] == 0.1
    assert (recall["numerator"], recall["denominator"]) == (1, 10)


def test_comparison_reports_drift_missing_measurements_and_threshold_regressions():
    baseline = {
        "manifest": {"suite": "s", "dataset_sha256": "d", "metric_contract_version": 1,
                     "provider": "fixture", "requested_model": "one", "operation": "x",
                     "prompt_version": "v1", "prompt_bundle_sha256": "p1", "generation_parameters": {}},
        "results": {"run_status": "completed", "aggregate_metrics": [
            {"name": "recall", "value": 0.9, "unit": "ratio", "evidence_class": "automated_proxy"},
            {"name": "support", "value": None, "unit": "ratio", "evidence_class": "human_review"},
        ]},
    }
    current = {
        "manifest": {**baseline["manifest"], "requested_model": "two", "prompt_bundle_sha256": "p2"},
        "results": {"run_status": "completed", "aggregate_metrics": [
            {"name": "recall", "value": 0.7, "unit": "ratio", "evidence_class": "automated_proxy"},
        ]},
    }
    comparison = compare_runs(current, baseline, {
        "recall": {"direction": "higher", "max_regression": 0.05},
        "support": {"direction": "higher", "max_regression": 0.0},
    })
    assert comparison["comparable"] is True
    assert {"requested_model", "prompt_bundle_sha256"} <= set(comparison["model_prompt_code_configuration_drift"])
    assert comparison["regressions"] == ["recall"]
    assert comparison["missing_measurements"] == ["support"]

    current["manifest"]["dataset_sha256"] = "different-dataset"
    assert not compare_runs(current, baseline, {"recall": {}})["comparable"]
    current["manifest"]["dataset_sha256"] = "d"
    current["results"]["run_status"] = "partial"
    assert not compare_runs(current, baseline, {"recall": {}})["comparable"]


def test_unified_conversation_runner_reuses_existing_controlled_suite(tmp_path, monkeypatch):
    from evals.unified import main
    from evals import run_conversations

    monkeypatch.setattr(run_conversations, "load_dotenv", lambda: pytest.fail("controlled mode must not read .env"))

    run_dir = tmp_path / "conversation-run"
    assert main([
        "--suite", "conversation", "--run-dir", str(run_dir),
        "--max-cases", "31", "--max-requests", "200",
    ]) == 0
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    results = json.loads((run_dir / "results.json").read_text(encoding="utf-8"))
    assert manifest["dataset_sha256"]
    assert manifest["repository_commit"]
    assert manifest["prompt_bundle_sha256"]
    assert results["completed_cases"] == 31
    assert all("metrics" in case for case in results["case_results"])
    assert "content" not in json.dumps(results)
    assert results["execution_budget_projection"]["logical_requests"] <= 200


def test_unified_safety_runner_and_live_gate_are_explicit(tmp_path, monkeypatch):
    from evals.unified import main

    monkeypatch.delenv("PSYCHE_EVAL_LIVE", raising=False)
    assert main([
        "--suite", "safety", "--run-dir", str(tmp_path / "live"),
        "--provider", "deepseek", "--live-provider",
    ]) == 2
    assert not (tmp_path / "live").exists()

    run_dir = tmp_path / "safety-run"
    assert main(["--suite", "safety", "--run-dir", str(run_dir)]) == 0
    results = json.loads((run_dir / "results.json").read_text(encoding="utf-8"))
    assert results["completed_cases"] == 18
    metrics = {item["name"]: item for item in results["aggregate_metrics"]}
    assert metrics["classification_label_alignment"]["value"] == 1.0
    assert metrics["classification_label_alignment"]["evidence_class"] == "automated_proxy"
    assert metrics["classification_label_alignment"]["aggregation"] == "weighted_ratio"

    thresholds = tmp_path / "thresholds.json"
    thresholds.write_text(json.dumps({
        "classification_label_alignment": {"direction": "higher", "max_regression": 0.0},
    }), encoding="utf-8")
    compared_dir = tmp_path / "safety-compared"
    assert main([
        "--suite", "safety", "--run-dir", str(compared_dir),
        "--baseline", str(run_dir), "--thresholds", str(thresholds),
    ]) == 0
    comparison = json.loads((compared_dir / "comparison.json").read_text(encoding="utf-8"))
    assert comparison["comparable"] is True
    aligned = next(item for item in comparison["comparisons"] if item["metric"] == "classification_label_alignment")
    assert aligned["status"] == "pass"
    assert "actual_cost_usd" in comparison["missing_measurements"]
    compared_results = json.loads((compared_dir / "results.json").read_text(encoding="utf-8"))
    compared_metrics = {item["name"]: item for item in compared_results["aggregate_metrics"]}
    assert compared_metrics["classification_label_alignment"]["value"] == metrics["classification_label_alignment"]["value"]


def test_unified_cli_enforces_expected_dataset_hash_before_run(tmp_path):
    from evals.unified import main

    run_directory = tmp_path / "hash-mismatch"
    assert main([
        "--suite", "safety", "--run-dir", str(run_directory),
        "--expected-dataset-sha256", "0" * 64,
    ]) == 2
    assert not run_directory.exists()
