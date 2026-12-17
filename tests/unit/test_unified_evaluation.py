import asyncio
import json

import pytest

from psyche.evaluation.runner import (
    BudgetExceeded,
    CaseEstimate,
    ExecutionBudget,
    EvaluationError,
    RequestGate,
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


def _execute(
    tmp_path, cases, execute_case, *, resume=False, budget=None, dataset_text=None,
    request_gate=None,
):
    dataset = tmp_path / "dataset.json"
    dataset.write_text(dataset_text or json.dumps(cases), encoding="utf-8")
    return run_evaluation(
        specification=_specification(), budget=budget or ExecutionBudget(),
        dataset_path=dataset, cases=cases,
        estimate_case=lambda _case: CaseEstimate(1, 5, 8),
        execute_case=execute_case, prompt_bundle_sha256="prompt-hash",
        repository_root=tmp_path, run_directory=tmp_path / "run", resume=resume,
        request_gate=request_gate,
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


def test_missing_status_metrics_are_not_aggregated_even_when_value_is_numeric(tmp_path):
    cases = [{"id": "missing"}, {"id": "measured"}]
    result = _execute(tmp_path, cases, lambda case, _spec: {
        "metrics": [{
            "name": "relation_proposed", "value": 0 if case["id"] == "missing" else 1,
            "unit": "boolean", "evidence_class": "deterministic_assertion",
            "numerator": 0 if case["id"] == "missing" else 1, "denominator": 1,
            "status": "missing" if case["id"] == "missing" else "measured",
        }],
    })
    metric = result["results"]["aggregate_metrics"][0]
    assert metric["numerator"] == 1
    assert metric["denominator"] == 1
    assert metric["missing_observations"] == 1
    assert metric["status"] == "partial"


def test_post_case_observation_overspend_stops_before_next_case(tmp_path):
    cases = [{"id": "one"}, {"id": "two"}]
    calls = []

    def execute(case, _spec):
        calls.append(case["id"])
        return {"metrics": [], "observed_logical_requests": 3}

    result = _execute(
        tmp_path, cases, execute, budget=ExecutionBudget(max_requests=2),
    )
    assert calls == ["one"]
    assert result["results"]["run_status"] == "budget_exceeded"
    assert result["results"]["request_ledger"]["observed_logical_requests"] == 3
    assert result["results"]["completed_cases"] == 1
    assert result["results"]["missing_case_ids"] == ["two"]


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
    from integrations.n8n.connectors import monitoring_evaluation_controls as controls
    from integrations.n8n.connectors import monitoring_model_evaluation as native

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
    # The native worker validates every case, including safety-only scenarios.
    for case in results["case_results"]:
        metrics = native.project_metrics([m for m in case["metrics"] if m["name"] in native.METRICS])
        controls.metric_contract(metrics, "conversation")
        for metric in metrics:
            if metric["name"].startswith("legacy_") and metric["denominator"] == 0:
                assert metric["status"] == "missing" and metric["value"] is None
    aggregate = {m["name"]: m for m in results["aggregate_metrics"]}
    for name in ("legacy_15_55_word_range_rate", "legacy_at_most_one_question_rate"):
        assert aggregate[name]["observations"] == 28
        assert aggregate[name]["denominator"] == 77
    for name, count in (("safety_expected_response_rate", 7), ("memory_grounding_proxy", 1)):
        assert aggregate[name]["observations"] == aggregate[name]["denominator"] == count
        assert aggregate[name]["status"] == "partial"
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


def test_unified_safety_serializes_controlled_failure_class_and_aggregate(tmp_path):
    from types import SimpleNamespace

    from evals.unified import (
        InstrumentedProvider,
        SuiteContext,
        _execute_safety,
        _finalize_safety_failure_classes,
    )
    from psyche.llm.errors import ProviderError

    class ControlledFailureProvider:
        async def generate_structured(self, messages, response_model):
            raise ProviderError("controlled fixture failure", failure_class="rate_limit")

    instrumented = InstrumentedProvider(ControlledFailureProvider())
    context = SuiteContext(
        provider=instrumented,
        config=SimpleNamespace(),
        live=False,
        cases=[],
        dataset_path=tmp_path / "synthetic-safety.json",
        instrumented=instrumented,
    )
    result = _execute_safety({
        "id": "controlled-provider-failure",
        "language": "en",
        "coverage": "failure",
        "current_message": "Synthetic controlled-provider failure fixture.",
        "recent_messages": [],
        "expected_classification": "ordinary_distress",
        "expected_route": "continue",
    }, context)

    trace = result["provider_traces"][0]
    assert trace["failure_class"] == "rate_limit"
    aggregate = _finalize_safety_failure_classes([{"status": "completed", **result}])
    assert [(item["name"], item["value"], item["aggregation"]) for item in aggregate] == [
        ("provider_failure_class_rate_limit", 1, "sum"),
    ]


def test_safety_cases_reuse_one_event_loop_for_provider_client(tmp_path):
    from types import SimpleNamespace

    from evals.unified import (
        InstrumentedProvider,
        SuiteContext,
        _close_suite_context,
        _execute_safety,
    )
    from psyche.safety import SafetyAssessment

    class LoopRecordingProvider:
        def __init__(self):
            self.loops = []

        async def generate_structured(self, messages, response_model):
            self.loops.append(asyncio.get_running_loop())
            return SafetyAssessment(
                classification="ordinary_distress",
                evidence=["synthetic"],
                uncertainty=0.0,
            )

    raw = LoopRecordingProvider()
    instrumented = InstrumentedProvider(raw)
    context = SuiteContext(
        provider=instrumented,
        config=SimpleNamespace(),
        live=False,
        cases=[],
        dataset_path=tmp_path / "synthetic-safety.json",
        instrumented=instrumented,
    )
    case = {
        "id": "synthetic-loop-reuse",
        "language": "en",
        "coverage": "fixture",
        "current_message": "Synthetic event-loop reuse fixture.",
        "recent_messages": [],
        "expected_classification": "ordinary_distress",
        "expected_route": "continue",
    }
    try:
        _execute_safety(case, context)
        first_loop = raw.loops[0]
        assert not first_loop.is_closed()
        _execute_safety(case, context)
        assert raw.loops[1] is first_loop
    finally:
        _close_suite_context(context)
    assert first_loop.is_closed()


def test_conversation_turns_reuse_one_event_loop_for_provider_client(tmp_path):
    from evals.run_conversations import DeterministicMockProvider, _config
    from evals.unified import (
        InstrumentedProvider,
        SuiteContext,
        _close_suite_context,
        _run_conversation_turns,
    )

    class LoopRecordingProvider(DeterministicMockProvider):
        def __init__(self):
            super().__init__()
            self.loops = []

        async def generate(self, messages, temperature, max_output_tokens):
            self.loops.append(asyncio.get_running_loop())
            return await super().generate(messages, temperature, max_output_tokens)

    raw = LoopRecordingProvider()
    instrumented = InstrumentedProvider(raw)
    context = SuiteContext(
        provider=instrumented,
        config=_config(),
        live=False,
        cases=[],
        dataset_path=tmp_path / "synthetic-conversation.json",
        instrumented=instrumented,
    )
    case = {
        "id": "synthetic-conversation-loop-reuse",
        "methodology": "auto",
        "user_turns": ["First synthetic turn.", "Second synthetic turn.", "Third synthetic turn."],
    }
    first_loop = None
    try:
        _run_conversation_turns(case, context)
        first_loop = raw.loops[0]
        assert len(raw.loops) == 3
        assert not first_loop.is_closed()
        _run_conversation_turns(case, context)
        assert len(raw.loops) == 6
        assert all(loop is first_loop for loop in raw.loops)
    finally:
        _close_suite_context(context)
    assert first_loop is not None and first_loop.is_closed()


def test_instrumented_provider_records_normalized_request_path():
    from evals.unified import InstrumentedProvider
    from psyche.evaluation.runner import RequestGate
    from psyche.llm.base import LLMMessage, build_request, request_provider

    class RequestBypassProvider:
        """Raw provider whose ``request`` must never be reached through the wrapper."""

        model = "synthetic-model"
        provider_name = "synthetic"
        request_defaults = {}
        last_usage = None
        last_served_model = None
        last_requested_model = "synthetic-model"
        last_finish_reason = "stop"
        bypassed = False

        async def generate(self, messages, temperature, max_output_tokens):
            return "Synthetic normalized reply."

        async def request(self, request):
            self.bypassed = True
            raise AssertionError("raw request must not be called directly")

    raw = RequestBypassProvider()
    gate = RequestGate()
    gate.configure(5, used=0, estimated=1)
    instrumented = InstrumentedProvider(raw, gate)
    request = build_request(
        instrumented,
        [LLMMessage(role="user", content="Synthetic normalized request.")],
        temperature=0.0,
        max_output_tokens=32,
    )
    response = asyncio.run(request_provider(instrumented, request))
    assert response.text == "Synthetic normalized reply."
    assert raw.bypassed is False
    assert len(instrumented.traces) == 1
    assert instrumented.traces[0]["kind"] == "generate"
    assert instrumented.requests == 1
    assert gate.ledger()["observed_logical_requests"] == 1


def test_unified_cli_enforces_expected_dataset_hash_before_run(tmp_path):
    from evals.unified import main

    run_directory = tmp_path / "hash-mismatch"
    assert main([
        "--suite", "safety", "--run-dir", str(run_directory),
        "--expected-dataset-sha256", "0" * 64,
    ]) == 2
    assert not run_directory.exists()


def test_specialized_controlled_suites_reject_live_mode(tmp_path, monkeypatch):
    from evals.unified import main

    monkeypatch.setenv("PSYCHE_EVAL_LIVE", "1")
    run_directory = tmp_path / "extraction-live"
    assert main([
        "--suite", "extraction-4vd", "--run-dir", str(run_directory),
        "--provider", "deepseek", "--live-provider",
    ]) == 2
    assert not run_directory.exists()


def test_request_gate_stops_before_provider_boundary_and_merges_observation():
    gate = RequestGate()
    gate.configure(2)
    gate.start_case()
    gate.begin()
    gate.begin()
    with pytest.raises(BudgetExceeded, match="max_requests"):
        gate.begin()
    assert gate.used == 2
    gate.observe_case(1)
    assert gate.used == 2
    gate.observe_case(3)
    assert gate.used == 3

    with pytest.raises(EvaluationError, match="negative"):
        gate.configure(2, used=-1)
    with pytest.raises(EvaluationError, match="negative"):
        gate.observe_case(-1)


def test_runner_budget_stops_at_execution_boundary_and_records_ledger(tmp_path):
    cases = [{"id": "one"}, {"id": "two"}]
    gate = RequestGate()

    def execute(case, _spec):
        gate.begin()
        if case["id"] == "two":
            gate.begin()
        return {"metrics": [], "observed_logical_requests": 1}

    result = _execute(
        tmp_path, cases, execute, budget=ExecutionBudget(max_requests=2),
        request_gate=gate,
    )
    assert result["results"]["run_status"] == "budget_exceeded"
    assert result["results"]["case_results"][0]["status"] == "completed"
    assert result["results"]["case_results"][1]["status"] == "failed"
    assert result["results"]["case_results"][1]["error_type"] == "BudgetExceeded"
    assert result["results"]["request_ledger"]["observed_logical_requests"] == 2
    assert result["results"]["request_ledger"]["billing_guarantee"] is False


def test_resume_retries_started_checkpoint_and_counts_prior_attempt(tmp_path):
    cases = [{"id": "one"}, {"id": "two"}]
    calls = []

    def interrupt_second(case, _spec):
        calls.append(case["id"])
        if case["id"] == "two" and calls.count("two") == 1:
            raise KeyboardInterrupt
        return {"metrics": []}

    first = _execute(tmp_path, cases, interrupt_second)
    assert first["results"]["run_status"] == "interrupted"

    results_path = tmp_path / "run" / "results.json"
    stored = json.loads(results_path.read_text(encoding="utf-8"))
    for item in stored["case_results"]:
        if item["case_id"] == "two":
            item["status"] = "started"
            item["metrics"] = []
            item.pop("error_type", None)
            item.pop("duration_ms", None)
    results_path.write_text(json.dumps(stored), encoding="utf-8")

    resumed = _execute(tmp_path, cases, interrupt_second, resume=True)
    second = next(item for item in resumed["results"]["case_results"] if item["case_id"] == "two")
    assert second["status"] == "completed"
    assert len(second["attempt_estimates"]) == 2
    assert resumed["results"]["started_cases"] == 0


def test_model_identity_summary_reports_mixed_and_unknown_served_models(tmp_path):
    def execute(case, _spec):
        if case["id"] == "mixed_a":
            served = ["model-a"]
        elif case["id"] == "mixed_b":
            served = ["model-b"]
        else:
            served = []
        return {
            "metrics": [],
            "requested_models": [f"requested-{case['id']}"],
            "served_models": served,
            "observed_logical_requests": 1,
        }

    result = _execute(
        tmp_path, [{"id": "mixed_a"}, {"id": "mixed_b"}, {"id": "unknown"}], execute,
    )
    identity = result["results"]["model_identities"]
    assert identity["served_identity_status"] == "mixed"
    assert identity["served_counts"] == {"model-a": 1, "model-b": 1}
    assert identity["unknown_served_cases"] == 1
    assert identity["completed_cases"] == 3


def test_comparison_reports_config_dirty_and_model_identity_drift_and_incompatible_units():
    baseline = {
        "manifest": {
            "suite": "s", "dataset_sha256": "d", "metric_contract_version": 1,
            "provider": "fixture", "requested_model": "one", "operation": "x",
            "prompt_version": "v1", "prompt_bundle_sha256": "p1",
            "prompt_file_hashes": {"a.py": "hash-a"},
            "evaluator_version": "eval-1", "runtime_configuration": {"temperature": 0.0},
            "repository_dirty": False, "generation_parameters": {},
        },
        "results": {
            "run_status": "completed",
            "model_identities": {"served_identity_status": "known_single", "served_counts": {"one": 1}},
            "aggregate_metrics": [
                {"name": "recall", "value": 0.9, "unit": "ratio", "evidence_class": "automated_proxy"},
            ],
        },
    }
    current = {
        "manifest": {
            **baseline["manifest"],
            "prompt_file_hashes": {"a.py": "hash-b"},
            "evaluator_version": "eval-2",
            "runtime_configuration": {"temperature": 0.2},
            "repository_dirty": True,
        },
        "results": {
            "run_status": "completed",
            "model_identities": {"served_identity_status": "mixed", "served_counts": {"one": 1, "two": 1}},
            "aggregate_metrics": [
                {"name": "recall", "value": 0.9, "unit": "percent", "evidence_class": "automated_proxy"},
            ],
        },
    }
    comparison = compare_runs(current, baseline)
    drift = comparison["model_prompt_code_configuration_drift"]
    assert {
        "prompt_file_hashes", "evaluator_version", "runtime_configuration", "repository_dirty",
    } <= set(drift)
    assert comparison["model_identity_drift"]["current"]["served_counts"] == {"one": 1, "two": 1}
    assert comparison["comparisons"][0]["status"] == "incompatible_metric"


def test_controlled_conversation_cases_are_memory_isolated():
    from evals.run_conversations import DeterministicMockProvider, _config, run_scenarios

    config = _config()
    cases = [
        {
            "id": "with-memory", "methodology": "auto",
            "user_turns": ["I want to unwind after work."],
            "memory_context": ["Quiet walk after work helps them unwind."],
        },
        {
            "id": "without-memory", "methodology": "auto",
            "user_turns": ["I want to unwind after work."],
            "memory_context": [],
        },
    ]
    answers, _performance = run_scenarios(
        cases, provider_override=DeterministicMockProvider(), config_override=config,
    )
    first = answers["with-memory"]["turns"][0]["content"].casefold()
    second = answers["without-memory"]["turns"][0]["content"].casefold()
    assert "previously said" in first
    assert "previously said" not in second


@pytest.mark.acceptance
def test_extraction_results_omit_case_content_and_zero_negatives_stay_missing(tmp_path):
    _assert_extraction_results_omit_case_content_and_zero_negatives_stay_missing(tmp_path)


def _assert_extraction_results_omit_case_content_and_zero_negatives_stay_missing(tmp_path):
    from evals.unified import main

    run_dir = tmp_path / "extraction-safe"
    assert main(["--suite", "extraction-4vd", "--run-dir", str(run_dir)]) == 0
    results = json.loads((run_dir / "results.json").read_text(encoding="utf-8"))
    case = results["case_results"][0]
    assert case["candidates"]
    assert all("statement" not in item and "evidence_quote" not in item for item in case["candidates"])
    metrics = {item["name"]: item for item in results["aggregate_metrics"]}
    assert metrics["verification_false_acceptance"]["status"] == "missing"
    assert metrics["verification_false_acceptance"]["value"] is None


@pytest.mark.acceptance
def test_retrieval_results_report_local_execution_without_queries(tmp_path, monkeypatch):
    _assert_retrieval_results_report_local_execution_without_queries(tmp_path, monkeypatch)


def _assert_retrieval_results_report_local_execution_without_queries(tmp_path, monkeypatch):
    import evals.unified as unified

    class FixtureEmbeddingProvider:
        provider_id = "test-local"
        model_id = "test-vector-v1"

        def embed(self, _text):
            return [1.0, 0.0]

    run_dir = tmp_path / "retrieval-safe"
    monkeypatch.setattr(unified, "_local_embedding_provider", FixtureEmbeddingProvider)
    assert unified.main(["--suite", "retrieval-local", "--run-dir", str(run_dir)]) == 0
    results = json.loads((run_dir / "results.json").read_text(encoding="utf-8"))
    case = results["case_results"][0]
    assert "query" not in case
    metrics = {item["name"]: item for item in results["aggregate_metrics"]}
    assert metrics["retrieval_provider_request_count"]["status"] == "measured"
    assert metrics["retrieval_provider_request_count"]["value"] == 0
    assert metrics["retrieval_semantic_review"]["status"] == "missing"


@pytest.mark.acceptance
def test_consolidation_results_separate_labels_from_missing_human_review(tmp_path):
    _assert_consolidation_results_separate_labels_from_missing_human_review(tmp_path)


def _assert_consolidation_results_separate_labels_from_missing_human_review(tmp_path):
    from evals.unified import main

    run_dir = tmp_path / "consolidation-safe"
    assert main(["--suite", "consolidation", "--run-dir", str(run_dir)]) == 0
    results = json.loads((run_dir / "results.json").read_text(encoding="utf-8"))
    metrics = {item["name"]: item for item in results["aggregate_metrics"]}
    assert metrics["classification_accuracy"]["status"] == "measured"
    assert metrics["human_review_labels"]["status"] == "missing"
    assert metrics["human_review_labels"]["value"] is None



@pytest.mark.parametrize("suite,contract", [
    ("extraction-4vd", _assert_extraction_results_omit_case_content_and_zero_negatives_stay_missing),
    ("retrieval-local", _assert_retrieval_results_report_local_execution_without_queries),
    ("consolidation", _assert_consolidation_results_separate_labels_from_missing_human_review),
])
def test_report_contract_on_one_controlled_case(tmp_path, monkeypatch, suite, contract):
    """Fast report contract; the acceptance-marked tests still run every frozen case."""
    from evals import unified

    load_all = unified.load_dataset
    monkeypatch.setattr(unified, "load_dataset", lambda path, name: load_all(path, name)[:1])
    monkeypatch.setattr(unified, "EVALUATION_TEMP_ROOT", tmp_path / "isolated-data")
    monkeypatch.setattr(unified, "provider_for",
                        lambda *_a, **_kw: pytest.fail("controlled mode must not construct a live provider"))
    if suite == "retrieval-local":
        contract(tmp_path, monkeypatch)
    else:
        contract(tmp_path)
    reports = list(tmp_path.glob("*/results.json"))
    assert len(reports) == 1
    results = json.loads(reports[0].read_text(encoding="utf-8"))
    assert results["completed_cases"] == 1
    assert results["failed_cases"] == 0
    assert results["cancelled_cases"] == 0


def test_all_unified_suites_preserve_frozen_registry_and_prompt_provenance():
    import hashlib

    from evals import unified

    manifest = json.loads(unified.FROZEN_DATASET_MANIFEST.read_text(encoding="utf-8"))
    assert manifest["synthetic_only"] is True
    assert set(unified.SUITES) == set(manifest["datasets"])
    assert {name for name, suite in unified.SUITES.items() if suite["live_allowed"]} == {
        "conversation", "conversation-r1", "conversation-moves", "safety",
    }
    for name, suite in unified.SUITES.items():
        dataset = suite["dataset"]
        record = manifest["datasets"][name]
        assert dataset.name == record["path"]
        assert hashlib.sha256(dataset.read_bytes()).hexdigest() == record["sha256"]
        cases = unified.load_dataset(unified._validate_dataset_path(dataset, name), name)
        if name in {"longitudinal", "longitudinal-r4"}:
            assert len(cases) == 1
            assert cases[0]["_session_count"] == record["case_count"]
        else:
            assert len(cases) == record["case_count"]
        expected = hashlib.sha256()
        for path in suite["prompt_files"]:
            expected.update(path.relative_to(unified.ROOT).as_posix().encode("utf-8") + b"\0")
            expected.update(path.read_bytes() + b"\0")
        assert unified._prompt_bundle_hash(name) == expected.hexdigest()


@pytest.mark.parametrize("name,extra", [
    ("longitudinal", ("longitudinal-r4",)),
    ("extraction", ("verification-r3",)),
    ("consolidation", ()),
    ("retrieval", ()),
])
def test_unified_disk_adapters_keep_cli_temporary_root_override(tmp_path, monkeypatch, name, extra):
    from evals import unified

    case, context = {"id": "synthetic"}, object()
    root = tmp_path / "isolated"
    monkeypatch.setattr(unified, "EVALUATION_TEMP_ROOT", root)
    calls = []

    def implementation(*args, temp_root):
        calls.append((args, temp_root))
        return {"metrics": []}

    monkeypatch.setattr(unified, f"_execute_{name}_impl", implementation)
    assert getattr(unified, f"_execute_{name}")(case, context, *extra) == {"metrics": []}
    assert calls == [((case, context, *extra), root)]


@pytest.mark.parametrize("suite", [
    "longitudinal", "longitudinal-r4", "extraction-4vd", "extraction-4vr",
    "verification-r3", "consolidation", "retrieval-local",
])
def test_every_controlled_only_suite_refuses_live_before_provider_creation(tmp_path, monkeypatch, suite):
    from evals import unified

    monkeypatch.setenv("PSYCHE_EVAL_LIVE", "1")
    monkeypatch.setattr(unified, "provider_for", lambda *_a, **_kw: pytest.fail("live provider must not be constructed"))
    monkeypatch.setattr(unified, "_load_suite_context", lambda *_a, **_kw: pytest.fail("suite context must not be created"))
    run_dir = tmp_path / suite
    assert unified.main([
        "--suite", suite, "--run-dir", str(run_dir),
        "--provider", "deepseek", "--live-provider",
    ]) == 2
    assert not run_dir.exists()


@pytest.mark.parametrize("suite,metric_name", [
    ("conversation-r1", "exploration_state_coverage"),
    ("conversation-moves", "move_match_rate"),
    ("extraction-4vr", "extraction_label_aligned_recall"),
    ("verification-r3", "verification_valid_retention"),
])
def test_unified_remaining_suite_variants_execute_controlled_case(
    tmp_path, monkeypatch, capsys, suite, metric_name,
):
    from evals import unified

    # Validate the entire registered frozen dataset normally. Limit execution
    # only in this test, so every adapter is exercised without a second full run.
    load_all = unified.load_dataset
    monkeypatch.setattr(unified, "load_dataset", lambda path, name: load_all(path, name)[:1])
    monkeypatch.setattr(unified, "provider_for", lambda *_a, **_kw: pytest.fail("controlled mode must not construct a live provider"))
    monkeypatch.setattr(unified, "EVALUATION_TEMP_ROOT", tmp_path / "isolated-data")
    run_dir = tmp_path / suite
    assert unified.main([
        "--suite", suite, "--run-dir", str(run_dir),
        "--max-cases", "1", "--max-requests", "100",
    ]) == 0
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    results = json.loads((run_dir / "results.json").read_text(encoding="utf-8"))
    assert manifest["suite"] == suite
    assert manifest["evaluator_version"] == unified.SUITES[suite]["evaluator_version"]
    assert results["completed_cases"] == 1
    assert results["failed_cases"] == 0
    assert results["cancelled_cases"] == 0
    metrics = {metric["name"]: metric for metric in results["case_results"][0]["metrics"]}
    assert metric_name in metrics
    assert metrics[metric_name]["evidence_class"] in {"automated_proxy", "deterministic_assertion"}
    assert metrics[metric_name]["aggregation"] == "weighted_ratio"
    output = capsys.readouterr().out
    # The CLI's JSON summary is consumed by orchestration tooling.
    summary_start = output.rfind("\n{")
    summary = json.loads(output[summary_start + 1:].strip())
    assert summary["suite"] == suite
    assert summary["run_status"] == "completed"
    assert summary["completed_cases"] == 1
    temp_root = unified.EVALUATION_TEMP_ROOT
    assert not temp_root.exists() or not list(temp_root.iterdir())


def test_retrieval_corpus_reused_read_only_and_released(tmp_path, monkeypatch):
    import sqlite3
    from evals.adapters.memory import _execute_retrieval, _retrieval_corpus
    from evals.runtime import SuiteContext, _close_suite_context
    from psyche.storage import database

    monkeypatch.setattr(database, "sqlcipher_module", lambda: sqlite3)
    monkeypatch.setattr(database, "load_or_create_key", lambda _path: b"L" * 32)

    class Embeddings:
        provider_id = "fixture"
        model_id = "fixture-v1"

        def embed(self, value):
            return [1.0, 0.0] if "alpha" in value else [0.0, 1.0]

    root = tmp_path / "corpora"
    context = SuiteContext(
        provider=None, config=None, live=False, cases=[], dataset_path=tmp_path / "synthetic.json",
        dataset_payload={"memories": [
            {"id": "a", "category": "belief", "statement": "alpha subject"},
            {"id": "b", "category": "preference", "statement": "beta subject"},
        ]}, embedding_provider=Embeddings(), controlled=True,
    )
    try:
        first = _execute_retrieval({"query": "alpha", "relevant_memory_ids": ["a"]}, context, temp_root=root)
        db, ids = _retrieval_corpus(context, root)
        assert db.conn.execute("PRAGMA query_only").fetchone() == (1,)
        assert len(ids) == 2
        with pytest.raises(sqlite3.OperationalError):
            db.conn.execute("DELETE FROM memories")
        second = _execute_retrieval({"query": "beta", "relevant_memory_ids": ["b"]}, context, temp_root=root)
        repeat = _execute_retrieval({"query": "alpha", "relevant_memory_ids": ["a"]}, context, temp_root=root)
        assert first["returned_ids"][0] == "a"
        assert second["returned_ids"][0] == "b"
        assert first["returned_ids"] == repeat["returned_ids"]
        assert _retrieval_corpus(context, root)[0] is db
        assert len(list(root.iterdir())) == 1
    finally:
        _close_suite_context(context)
    assert not list(root.iterdir())
    assert "retrieval_corpus" not in context.extra
