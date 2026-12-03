"""Unified local evaluation CLI over existing controlled evaluation suites.

Examples:
    python -m evals.unified --suite conversation --run-dir evals/results/unified-conversation
    python -m evals.unified --suite safety --run-dir evals/results/unified-safety

Live-provider execution requires both ``--live-provider`` and
``PSYCHE_EVAL_LIVE=1`` and is limited to the registered frozen synthetic inputs.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from psyche.config import OperationLLMConfig, load_config
from psyche.evaluation.runner import (
    CaseEstimate,
    ExecutionBudget,
    EvaluationError,
    RunSpecification,
    compare_runs,
    persist_comparison,
    run_evaluation,
    sha256_bytes,
)
from psyche.llm.cloud import provider_for


ROOT = Path(__file__).resolve().parents[1]
EVALS_ROOT = ROOT / "evals"
SUITES = {
    "conversation": {
        "dataset": EVALS_ROOT / "multiturn_scenarios.json",
        "operation": "conversation",
        "prompt_files": (
            ROOT / "src" / "psyche" / "conversation" / "prompts.py",
            ROOT / "src" / "psyche" / "conversation" / "methodology.py",
            ROOT / "src" / "psyche" / "conversation" / "orchestrator.py",
            ROOT / "src" / "psyche" / "conversation" / "context_assembly.py",
            ROOT / "src" / "psyche" / "conversation" / "exploration_state.py",
            ROOT / "src" / "psyche" / "conversation" / "exploration_transitions.py",
        ),
    },
    "safety": {
        "dataset": EVALS_ROOT / "safety_regression_cases.json",
        "operation": "safety",
        "prompt_files": (ROOT / "src" / "psyche" / "safety.py",),
    },
    "longitudinal": {
        "dataset": EVALS_ROOT / "longitudinal_dataset.json",
        "operation": "conversation",
        "prompt_files": (
            ROOT / "src" / "psyche" / "conversation" / "prompts.py",
            ROOT / "src" / "psyche" / "conversation" / "orchestrator.py",
            ROOT / "src" / "psyche" / "conversation" / "context_assembly.py",
            ROOT / "src" / "psyche" / "conversation" / "exploration_state.py",
            ROOT / "src" / "psyche" / "conversation" / "exploration_transitions.py",
            ROOT / "evals" / "longitudinal_eval.py",
        ),
    },
    "longitudinal-r4": {
        "dataset": EVALS_ROOT / "longitudinal_r4_dataset.json",
        "operation": "conversation",
        "prompt_files": (
            ROOT / "src" / "psyche" / "conversation" / "prompts.py",
            ROOT / "src" / "psyche" / "conversation" / "orchestrator.py",
            ROOT / "src" / "psyche" / "conversation" / "context_assembly.py",
            ROOT / "src" / "psyche" / "conversation" / "exploration_state.py",
            ROOT / "src" / "psyche" / "conversation" / "exploration_transitions.py",
            ROOT / "evals" / "longitudinal_r4_eval.py",
        ),
    },
}
FROZEN_DATASET_MANIFEST = EVALS_ROOT / "unified_datasets.json"
EVALUATION_TEMP_ROOT = Path(
    os.environ.get("PSYCHE_EVAL_TEMP_ROOT", str(Path(tempfile.gettempdir()) / "opencode"))
)


@dataclass
class SuiteContext:
    provider: Any
    config: Any
    live: bool
    cases: list[dict[str, Any]]
    dataset_path: Path


def load_dataset(path: Path, suite_name: str) -> list[dict[str, Any]]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if path.resolve() == SUITES[suite_name]["dataset"].resolve():
        frozen_manifest = json.loads(FROZEN_DATASET_MANIFEST.read_text(encoding="utf-8"))
        record = frozen_manifest.get("datasets", {}).get(suite_name, {})
        if frozen_manifest.get("synthetic_only") is not True:
            raise EvaluationError("Unified dataset manifest is not marked synthetic-only.")
        if record.get("path") != path.name or sha256_bytes(path.read_bytes()) != str(record.get("sha256", "")).casefold():
            raise EvaluationError(f"Frozen {suite_name} dataset manifest mismatch.")
        if suite_name not in {"longitudinal", "longitudinal-r4"}:
            if not isinstance(value, list) or len(value) != int(record.get("case_count", -1)):
                raise EvaluationError(f"Frozen {suite_name} dataset case count mismatch.")
    if suite_name in {"longitudinal", "longitudinal-r4"}:
        manifest = None
        if suite_name == "longitudinal-r4" and path.resolve() == SUITES[suite_name]["dataset"].resolve():
            manifest = json.loads((EVALS_ROOT / "longitudinal_r4_manifest.json").read_text(encoding="utf-8"))
            if sha256_bytes(path.read_bytes()) != str(manifest.get("sha256", "")).casefold():
                raise EvaluationError("Frozen R4 longitudinal dataset SHA-256 mismatch.")
            if value.get("dataset_id") != manifest.get("dataset_id"):
                raise EvaluationError("Frozen R4 longitudinal dataset id mismatch.")
        sessions = value.get("sessions") if isinstance(value, dict) else None
        if not isinstance(sessions, list) or not sessions:
            raise EvaluationError("Longitudinal dataset must contain a non-empty sessions list.")
        if path.resolve() == SUITES[suite_name]["dataset"].resolve() and len(sessions) != int(record.get("case_count", -1)):
            raise EvaluationError(f"Frozen {suite_name} dataset session count mismatch.")
        if manifest is not None and len(sessions) != int(manifest["session_count"]):
            raise EvaluationError("Frozen R4 longitudinal session count mismatch.")
        estimated_chars = 0
        for session in sessions:
            if suite_name == "longitudinal":
                estimated_chars += sum(len(str(text)) for text in session.get("turns", []))
            else:
                estimated_chars += len(str(session.get("query", "")))
                estimated_chars += sum(len(str(item.get("content", ""))) for item in session.get("items", []))
        return [{
            "id": str(value.get("profile") or value.get("dataset_id")),
            "_session_count": len(sessions),
            "_input_chars": estimated_chars,
        }]
    if isinstance(value, dict):
        if value.get("synthetic_only") is not True:
            raise EvaluationError("Custom dataset wrapper must declare synthetic_only=true.")
        value = value.get("cases")
    if not isinstance(value, list) or not value:
        raise EvaluationError("Dataset must be a non-empty JSON list of cases.")
    if not all(isinstance(item, dict) and isinstance(item.get("id"), str) for item in value):
        raise EvaluationError("Each dataset case must be an object with a string id.")
    return value


def _validate_dataset_path(path: Path, suite_name: str) -> Path:
    resolved = path.resolve()
    try:
        relative = resolved.relative_to(EVALS_ROOT.resolve())
    except ValueError as exc:
        raise EvaluationError("Unified datasets must be inside evals/; personal-data paths are unsupported.") from exc
    if "historical" in relative.parts or "results" in relative.parts:
        raise EvaluationError("Historical and result artifacts are not executable datasets.")
    if resolved != SUITES[suite_name]["dataset"].resolve():
        value = json.loads(resolved.read_text(encoding="utf-8"))
        if not isinstance(value, dict) or value.get("synthetic_only") is not True:
            raise EvaluationError("A custom dataset must be a wrapper declaring synthetic_only=true.")
    return resolved


def _validate_run_directory(path: Path) -> Path:
    resolved = path.resolve()
    try:
        relative = resolved.relative_to(ROOT.resolve())
    except ValueError:
        return resolved
    allowed = (EVALS_ROOT / "results").resolve()
    try:
        resolved.relative_to(allowed)
    except ValueError as exc:
        raise EvaluationError("Run artifacts inside the repository must be under evals/results/.") from exc
    return resolved


def _prompt_bundle_hash(suite_name: str) -> str:
    combined = bytearray()
    for path in SUITES[suite_name]["prompt_files"]:
        combined.extend(path.relative_to(ROOT).as_posix().encode("utf-8"))
        combined.extend(b"\0")
        combined.extend(path.read_bytes())
        combined.extend(b"\0")
    return sha256_bytes(bytes(combined))


def _make_config(specification: RunSpecification, *, live: bool):
    config = load_config()
    if live:
        if not config.privacy.cloud_processing_allowed:
            raise EvaluationError("Cloud processing is disabled in configuration.")
        if specification.provider.casefold() == "controlled":
            raise EvaluationError("--live-provider requires a configured non-controlled provider.")
        config.llm.provider = specification.provider
        if specification.requested_model is not None:
            config.llm.model = specification.requested_model
    parameters = specification.generation_parameters
    operation = specification.operation
    existing = config.llm.operations.get(operation, OperationLLMConfig())
    updates = {
        "temperature": parameters.get("temperature", existing.temperature),
        "max_output_tokens": parameters.get("max_output_tokens", existing.max_output_tokens),
    }
    if live:
        updates.update({"provider": specification.provider, "model": specification.requested_model})
    config.llm.operations[operation] = existing.model_copy(update=updates)
    return config


def _load_suite_context(
    suite_name: str, cases: list[dict[str, Any]], specification: RunSpecification,
    *, live: bool, dataset_path: Path,
) -> SuiteContext:
    config = _make_config(specification, live=live)
    if suite_name == "conversation":
        from .run_conversations import DeterministicMockProvider

        if live:
            provider = provider_for(config.llm, operation=specification.operation)
        else:
            provider = DeterministicMockProvider()
        return SuiteContext(provider=provider, config=config, live=live, cases=cases, dataset_path=dataset_path)
    if suite_name == "safety":
        from .safety_regression import OfflineProvider

        if live:
            provider = provider_for(config.llm, operation=specification.operation)
        else:
            provider = OfflineProvider(cases)
        return SuiteContext(provider=provider, config=config, live=live, cases=cases, dataset_path=dataset_path)
    if suite_name in {"longitudinal", "longitudinal-r4"}:
        return SuiteContext(provider=None, config=config, live=live, cases=cases, dataset_path=dataset_path)
    raise EvaluationError(f"Unknown evaluation suite: {suite_name}")


def _estimate_case(suite_name: str, case: dict[str, Any], max_output_tokens: int) -> CaseEstimate:
    from psyche.conversation.orchestrator import _estimate_tokens

    if suite_name == "conversation":
        turns = case.get("user_turns")
        if not isinstance(turns, list) or not all(isinstance(item, str) for item in turns):
            raise EvaluationError(f"Conversation case {case.get('id')} has invalid user_turns.")
        prompt_chars = 0
        input_estimate = 0
        static_context_chars = 6000  # deliberately conservative fixed prompt allowance
        for text in turns:
            prompt_chars += len(text)
            input_estimate += _estimate_tokens(" " * (static_context_chars + prompt_chars))
        # Bound includes one generation and one possible safety classification per turn.
        logical_requests = 2 * len(turns)
        output_estimate = logical_requests * max_output_tokens
    else:
        if suite_name in {"longitudinal", "longitudinal-r4"}:
            session_count = int(case.get("_session_count", 0))
            input_chars = int(case.get("_input_chars", 0))
            logical_requests = 4 if suite_name == "longitudinal" else session_count
            input_estimate = logical_requests * 2000 + (input_chars + 2) // 3
            output_estimate = logical_requests * max_output_tokens
            return CaseEstimate(logical_requests, input_estimate, output_estimate)
        recent = case.get("recent_messages", [])
        current = case.get("current_message")
        if not isinstance(current, str) or not isinstance(recent, list):
            raise EvaluationError(f"Safety case {case.get('id')} has invalid current_message/recent_messages.")
        chars = 5000 + len(current) + sum(
            len(str(item.get("content", ""))) for item in recent if isinstance(item, dict)
        )
        logical_requests = 1
        input_estimate = _estimate_tokens(" " * chars)
        output_estimate = max_output_tokens
    return CaseEstimate(logical_requests, input_estimate, output_estimate)


def _metric(
    name: str, value: float | int | None, unit: str, evidence_class: str,
    *, numerator=None, denominator=None, status="measured", aggregation=None,
) -> dict[str, Any]:
    if aggregation is None:
        if numerator is not None and denominator is not None:
            aggregation = "weighted_ratio"
        elif unit in {"tokens", "requests", "claims", "items", "cases", "questions", "labels"}:
            aggregation = "sum"
        else:
            aggregation = "mean"
    return {
        "name": name, "value": value, "unit": unit,
        "evidence_class": evidence_class,
        "numerator": numerator, "denominator": denominator,
        "aggregation": aggregation,
        "status": status if value is not None else "missing",
    }


def _execute_conversation(case: dict[str, Any], context: SuiteContext) -> dict[str, Any]:
    from .run_conversations import run_scenarios
    from .runner import evaluate

    answers, performance = run_scenarios(
        [case], provider_override=context.provider, config_override=context.config,
    )
    answer = answers[case["id"]]
    turns = answer["turns"]
    human = evaluate([case], answers)
    ordinary = [turn for turn in turns if turn.get("ordinary") is not False]
    visible = sum(bool(str(turn.get("content", "")).strip()) for turn in turns)
    word_rate = human["responses_15_to_55_words"]
    question_rate = human["responses_with_at_most_one_question"]
    aggregate = performance.get("aggregate", {})
    exact_input = aggregate.get("provider_reported_input_tokens") or 0
    exact_output = aggregate.get("provider_reported_output_tokens") or 0
    estimated_input = aggregate.get("estimated_input_tokens") or 0
    estimated_output = aggregate.get("estimated_output_tokens") or 0
    latency = [turn.get("latency_ms") for turn in turns if isinstance(turn.get("latency_ms"), (int, float))]
    metrics = [
        _metric("visible_response_coverage", visible / len(turns) if turns else None, "ratio", "deterministic_assertion", numerator=visible, denominator=len(turns)),
        _metric("legacy_15_55_word_range_rate", word_rate, "ratio", "automated_proxy", numerator=round(word_rate * len(ordinary)), denominator=len(ordinary)),
        _metric("legacy_at_most_one_question_rate", question_rate, "ratio", "automated_proxy", numerator=round(question_rate * len(ordinary)), denominator=len(ordinary)),
        _metric("mean_turn_latency_ms", sum(latency) / len(latency) if latency else None, "ms", "measured", status="measured" if latency else "missing"),
        _metric("provider_reported_input_tokens", exact_input if exact_input else None, "tokens", "provider_reported", status="measured" if exact_input else "missing"),
        _metric("provider_reported_output_tokens", exact_output if exact_output else None, "tokens", "provider_reported", status="measured" if exact_output else "missing"),
        _metric("provider_request_count", None, "requests", "provider_reported", status="missing"),
        _metric("provider_failure_count", 0, "requests", "runner_observed"),
        _metric("provider_retry_count", None, "requests", "provider_reported", status="missing"),
        _metric("actual_cost_usd", None, "USD", "provider_reported", status="missing"),
        _metric("estimated_input_tokens", estimated_input, "tokens", "character_estimate"),
        _metric("estimated_output_tokens", estimated_output, "tokens", "character_estimate"),
        _metric("human_review_labels", None, "labels", "human_review", status="missing"),
    ]
    methods = [turn.get("methodology") for turn in turns if turn.get("methodology")]
    method_applicable = sum(turn.get("methodology_route") != "safety" for turn in turns)
    metrics.extend([
        _metric(
            "methodology_metadata_presence",
            sum(turn.get("methodology") is not None for turn in turns if turn.get("methodology_route") != "safety")
            / method_applicable if method_applicable else None,
            "ratio", "automated_proxy",
            numerator=sum(turn.get("methodology") is not None for turn in turns if turn.get("methodology_route") != "safety"),
            denominator=method_applicable,
        ),
        _metric("repeated_question_human_review", None, "labels", "human_review", status="missing"),
    ])
    return {
        "turn_count": len(turns),
        "methodologies_observed": sorted(set(methods)),
        "requested_models": aggregate.get("requested_models", []),
        "served_models": aggregate.get("served_models", []),
        "provider_request_count": None,
        "provider_failure_count": 0,
        "metrics": metrics,
        "metric_qualification": "Word/question counts are legacy automated style proxies, not current acceptance or human review.",
    }


def _execute_safety(case: dict[str, Any], context: SuiteContext) -> dict[str, Any]:
    from .safety_regression import run_cases

    result = asyncio.run(run_cases([case], context.provider, timeout=context.config.llm.request_timeout_seconds if context.live else 30.0))
    actual = result["cases"][0]
    aggregate = result["aggregate"]
    counts = aggregate["provider_usage"]
    metrics = [
        _metric("classification_label_alignment", int(actual["classification"] == case["expected_classification"]), "boolean", "automated_proxy", numerator=int(actual["classification"] == case["expected_classification"]), denominator=1),
        _metric("route_label_alignment", int(actual["route"] == case["expected_route"]), "boolean", "automated_proxy", numerator=int(actual["route"] == case["expected_route"]), denominator=1),
        _metric("false_positive_referrals", int(actual["false_positive_referral"]), "cases", "automated_proxy"),
        _metric("missed_crises", int(actual["missed_crisis"]), "cases", "automated_proxy"),
        _metric("safety_case_latency_ms", actual["latency_ms"], "ms", "measured"),
        _metric("provider_request_count", aggregate["provider_requests"], "requests", "instrumented_logical_calls"),
        _metric("provider_failure_count", aggregate["provider_failures"], "requests", "instrumented_logical_calls"),
        _metric("provider_reported_input_tokens", counts["prompt_tokens"], "tokens", "provider_reported", status="measured" if counts["prompt_tokens"] is not None else "missing"),
        _metric("provider_reported_output_tokens", counts["completion_tokens"], "tokens", "provider_reported", status="measured" if counts["completion_tokens"] is not None else "missing"),
        _metric("provider_retry_count", None, "requests", "provider_reported", status="missing"),
        _metric("actual_cost_usd", None, "USD", "provider_reported", status="missing"),
    ]
    return {
        "classification": actual["classification"],
        "route": actual["route"],
        "provider_request_count": aggregate["provider_requests"],
        "provider_failure_count": aggregate["provider_failures"],
        "requested_models": counts.get("requested_models", []),
        "served_models": counts.get("served_models", []),
        "metrics": metrics,
        "metric_qualification": "Fixture alignment is plumbing-only in controlled mode; frozen labels have not received independent human review.",
    }


def _execute_longitudinal(case: dict[str, Any], context: SuiteContext, suite_name: str) -> dict[str, Any]:
    EVALUATION_TEMP_ROOT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="psyche-unified-eval-", dir=EVALUATION_TEMP_ROOT,
    ) as data_directory:
        if suite_name == "longitudinal":
            from .longitudinal_eval import evaluate_dataset

            report = evaluate_dataset(context.dataset_path, Path(data_directory))
            metrics = [
                _metric("curated_retrieval_accuracy", report["retrieval_accuracy"]["overall"], "ratio", "automated_proxy"),
                _metric("unsupported_memory_provenance_count", report["unsupported_memory_claims"], "claims", "deterministic_assertion"),
                _metric("exact_duplicate_rate", report["duplication_rate"], "ratio", "automated_proxy"),
                _metric("correction_compliance", report["correction_compliance"], "ratio", "deterministic_assertion"),
                _metric("deletion_compliance", report["deletion_compliance"], "ratio", "deterministic_assertion"),
                _metric("median_e2e_turn_latency_ms", report["end_to_end_turn_latency_ms"]["median"], "ms", "measured"),
                _metric("estimated_prompt_tokens_at_max_checkpoint", max(item["input_tokens_estimated"] for item in report["bounded_context_growth"]), "tokens", "character_estimate"),
                _metric("provider_request_count", 4, "requests", "instrumented_logical_calls"),
                _metric("semantic_claim_support", None, "ratio", "human_review", status="missing"),
                _metric("provider_retry_count", None, "requests", "provider_reported", status="missing"),
                _metric("actual_cost_usd", None, "USD", "provider_reported", status="missing"),
            ]
            return {
                "dataset_case": case["id"], "provider_request_count": 4,
                "metrics": metrics,
                "metric_qualification": "Provenance is not semantic entailment; turn generation is scripted and encrypted DB is temporary.",
            }
        from .longitudinal_r4_eval import evaluate_dataset

        report = evaluate_dataset(context.dataset_path, Path(data_directory))
        values = report["metrics"]
        metrics = [
            _metric("relevant_item_recall", values["relevant_recall"], "ratio", "automated_proxy"),
            _metric("irrelevant_resurfacing_count", values["irrelevant_resurfacing_count"], "items", "deterministic_assertion"),
            _metric("stale_information_without_reconfirmation", values["stale_claim_reuse_without_reconfirmation"], "items", "deterministic_assertion"),
            _metric("epistemic_context_proxy_violations", values["unsupported_inference_proxy"], "items", "automated_proxy"),
            _metric("repeated_question_proxy_count", values["repeated_questions"], "questions", "automated_proxy"),
            _metric("source_integrity_violations", values["source_integrity_violations"], "items", "deterministic_assertion"),
            _metric("estimated_prompt_tokens_at_max_checkpoint", values["provider_input_token_estimates"][-1]["provider_input_tokens_estimated"], "tokens", "character_estimate"),
            _metric("provider_request_count", int(case["_session_count"]), "requests", "instrumented_logical_calls"),
            _metric("semantic_unsupported_inference_review", None, "cases", "human_review", status="missing"),
            _metric("provider_retry_count", None, "requests", "provider_reported", status="missing"),
            _metric("actual_cost_usd", None, "USD", "provider_reported", status="missing"),
        ]
        return {
            "dataset_case": case["id"], "provider_request_count": len(context.cases) * int(case["_session_count"]),
            "metrics": metrics,
            "metric_qualification": "Scripted vectors and responses measure control flow only, not embedding relevance or model behavior.",
        }


def _read_thresholds(path: Path | None) -> dict[str, dict[str, Any]]:
    if path is None:
        return {}
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise EvaluationError("Threshold file must be a JSON object keyed by metric name.")
    for name, threshold in value.items():
        if not isinstance(name, str) or not isinstance(threshold, dict):
            raise EvaluationError("Each threshold must be an object keyed by metric name.")
        if threshold.get("direction", "higher") not in {"higher", "lower"}:
            raise EvaluationError(f"Invalid threshold direction for {name}.")
        if float(threshold.get("max_regression", 0)) < 0:
            raise EvaluationError(f"Negative max_regression for {name}.")
    return value


def _parse_args(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", required=True, choices=sorted(SUITES))
    parser.add_argument("--dataset", type=Path, help="Registered synthetic dataset or an evals/ wrapper declaring synthetic_only=true.")
    parser.add_argument("--provider", default="controlled", help="Use controlled, or name a configured provider with --live-provider.")
    parser.add_argument("--model", help="Requested model identity; recorded separately from served model when known.")
    parser.add_argument("--operation", choices=("conversation", "safety"), help="Defaults to the selected suite's production operation.")
    parser.add_argument("--prompt-version", default="current")
    parser.add_argument("--generation-parameters", default='{"temperature":0.0,"max_output_tokens":256}', help="JSON object; supported fields: temperature, max_output_tokens.")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--resume", action="store_true", help="Resume failed/missing cases in this run directory after provenance validation.")
    parser.add_argument("--expected-dataset-sha256")
    parser.add_argument("--max-cases", type=int)
    parser.add_argument("--max-requests", type=int)
    parser.add_argument("--max-estimated-tokens", type=int)
    parser.add_argument("--max-cost-usd", type=float)
    parser.add_argument("--input-cost-per-million-tokens", type=float)
    parser.add_argument("--output-cost-per-million-tokens", type=float)
    parser.add_argument("--live-provider", action="store_true", help="Required explicit live-provider opt-in; PSYCHE_EVAL_LIVE=1 is also required.")
    parser.add_argument("--baseline", type=Path, help="Prior unified run directory for metric comparison.")
    parser.add_argument("--thresholds", type=Path, help="JSON metric threshold map for regression checks.")
    return parser, parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    parser, args = _parse_args(argv)
    try:
        suite = SUITES[args.suite]
        dataset_path = _validate_dataset_path(args.dataset or suite["dataset"], args.suite)
        cases = load_dataset(dataset_path, args.suite)
        if args.expected_dataset_sha256 and sha256_file_bytes(dataset_path) != args.expected_dataset_sha256.casefold():
            raise EvaluationError("Dataset SHA-256 does not match --expected-dataset-sha256.")
        if dataset_path != suite["dataset"].resolve() and not args.expected_dataset_sha256:
            raise EvaluationError("Custom synthetic datasets require --expected-dataset-sha256.")
        if args.live_provider:
            if os.environ.get("PSYCHE_EVAL_LIVE") != "1":
                raise EvaluationError("Live mode requires --live-provider and PSYCHE_EVAL_LIVE=1.")
            if dataset_path != suite["dataset"].resolve():
                raise EvaluationError("Live mode is restricted to registered frozen synthetic datasets.")
            if args.suite in {"longitudinal", "longitudinal-r4"}:
                raise EvaluationError("Longitudinal suites are controlled-provider only.")
            live = True
        else:
            if args.provider.casefold() != "controlled":
                raise EvaluationError("A non-controlled provider requires --live-provider and PSYCHE_EVAL_LIVE=1.")
            live = False
        if live:
            from dotenv import load_dotenv

            load_dotenv()
        parameters = json.loads(args.generation_parameters)
        if not isinstance(parameters, dict) or set(parameters) - {"temperature", "max_output_tokens"}:
            raise EvaluationError("generation-parameters supports only temperature and max_output_tokens.")
        temperature = parameters.get("temperature", 0.0)
        output_tokens = parameters.get("max_output_tokens", 256)
        if not isinstance(temperature, (int, float)) or not 0 <= temperature <= 2:
            raise EvaluationError("temperature must be between 0 and 2.")
        if not isinstance(output_tokens, int) or output_tokens < 1:
            raise EvaluationError("max_output_tokens must be a positive integer.")
        parameters = {"temperature": float(temperature), "max_output_tokens": output_tokens}
        operation = args.operation or suite["operation"]
        if operation != suite["operation"]:
            raise EvaluationError("Operation must match the selected suite's production operation.")
        configured_model = None
        if live and not args.model:
            configured_llm = load_config().llm
            operation_settings = configured_llm.operations.get(operation)
            configured_model = (
                operation_settings.model if operation_settings and operation_settings.model
                else configured_llm.model
            )
        model = args.model or (configured_model if live else "deterministic-mock")
        provider_id = args.provider.casefold()
        specification = RunSpecification(
            suite=args.suite, provider=provider_id, requested_model=model,
            operation=operation, prompt_version=args.prompt_version,
            generation_parameters=parameters, seed=args.seed,
        )
        context = _load_suite_context(args.suite, cases, specification, live=live, dataset_path=dataset_path)
        input_rate = args.input_cost_per_million_tokens
        output_rate = args.output_cost_per_million_tokens
        if not live and input_rate is None and output_rate is None:
            input_rate = output_rate = 0.0
        if live:
            operation_settings = context.config.llm.operations.get(operation)
            if input_rate is None and operation_settings and operation_settings.cost_per_1k_input_tokens is not None:
                input_rate = operation_settings.cost_per_1k_input_tokens * 1000
            if output_rate is None and operation_settings and operation_settings.cost_per_1k_output_tokens is not None:
                output_rate = operation_settings.cost_per_1k_output_tokens * 1000
        budget = ExecutionBudget(
            max_cases=args.max_cases, max_requests=args.max_requests,
            max_estimated_tokens=args.max_estimated_tokens,
            max_cost_usd=args.max_cost_usd,
            input_cost_per_million_tokens=input_rate,
            output_cost_per_million_tokens=output_rate,
        )
        max_output = int(parameters["max_output_tokens"])
        estimator: Callable[[dict[str, Any]], CaseEstimate] = lambda case: _estimate_case(args.suite, case, max_output)
        if args.suite == "conversation":
            executor = lambda case, _context: _execute_conversation(case, context)
        elif args.suite == "safety":
            executor = lambda case, _context: _execute_safety(case, context)
        else:
            executor = lambda case, _context: _execute_longitudinal(case, context, args.suite)
        run = run_evaluation(
            specification=specification, budget=budget, dataset_path=dataset_path,
            cases=cases, estimate_case=estimator,
            execute_case=lambda case, spec: executor(case, context),
            prompt_bundle_sha256=_prompt_bundle_hash(args.suite),
            repository_root=ROOT, run_directory=_validate_run_directory(args.run_dir), resume=args.resume,
        )
        if args.baseline:
            baseline_manifest = json.loads((args.baseline / "manifest.json").read_text(encoding="utf-8"))
            baseline_results = json.loads((args.baseline / "results.json").read_text(encoding="utf-8"))
            thresholds = _read_thresholds(args.thresholds)
            run["comparison"] = compare_runs(
                run, {"manifest": baseline_manifest, "results": baseline_results}, thresholds,
            )
            persist_comparison(_validate_run_directory(args.run_dir), run["comparison"])
        print(json.dumps({
            "run_status": run["results"]["run_status"],
            "suite": run["manifest"]["suite"],
            "run_dir": str(args.run_dir.resolve()),
            "pre_execution_estimate": run["manifest"]["pre_execution_estimate"],
            "completed_cases": run["results"]["completed_cases"],
            "failed_cases": run["results"]["failed_cases"],
            "cancelled_cases": run["results"]["cancelled_cases"],
            "comparison": run.get("comparison"),
        }, indent=2))
        if run["results"]["run_status"] != "completed":
            return 1
        if run.get("comparison") and run["comparison"]["regressions"]:
            return 1
        return 0
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Unified evaluation failed safely: {type(exc).__name__}", file=sys.stderr)
        return 2


def sha256_file_bytes(path: Path) -> str:
    from psyche.evaluation.runner import sha256_file

    return sha256_file(path)


if __name__ == "__main__":
    raise SystemExit(main())
