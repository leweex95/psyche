"""Unified local evaluation CLI over existing controlled evaluation suites.

Examples:
    python -m evals.unified --suite conversation --run-dir evals/results/unified-conversation
    python -m evals.unified --suite safety --run-dir evals/results/unified-safety

Live-provider execution requires both ``--live-provider`` and
``PSYCHE_EVAL_LIVE=1`` and is limited to the registered frozen synthetic inputs.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

from psyche.config import OperationLLMConfig, load_config
from psyche.evaluation.runner import (
    CaseEstimate,
    ExecutionBudget,
    EvaluationError,
    RequestGate,
    RunSpecification,
    compare_runs,
    persist_comparison,
    prompt_file_hashes,
    run_evaluation,
    sha256_bytes as sha256_bytes,
)
from psyche.llm.base import request_via_legacy as request_via_legacy
from psyche.llm.cloud import provider_for
from psyche.llm.errors import failure_class_for as failure_class_for

# Retain the established import surface while moving implementation ownership.
from .registry import (
    ROOT, EVALS_ROOT as EVALS_ROOT, SUITES, STRUCTURAL_SUITES,
    CONVERSATION_PROMPT_FILES as CONVERSATION_PROMPT_FILES,
    EXTRACTION_PROMPT_FILES as EXTRACTION_PROMPT_FILES,
    CONSOLIDATION_PROMPT_FILES as CONSOLIDATION_PROMPT_FILES,
    RETRIEVAL_PROMPT_FILES as RETRIEVAL_PROMPT_FILES,
    FROZEN_DATASET_MANIFEST as FROZEN_DATASET_MANIFEST,
    load_dataset, _validate_dataset_path, _validate_run_directory, _prompt_bundle_hash,
)
from .runtime import (
    SuiteContext, _close_suite_context,
    _suite_loop as _suite_loop, _run_suite_coroutine as _run_suite_coroutine,
)
from .providers import (
    InstrumentedProvider, ScriptedConsolidationProvider, CachingEmbeddingProvider,
    ScriptedMethodologyProvider as ScriptedMethodologyProvider, _usage_value as _usage_value,
)
from .metrics import (
    _metric as _metric, _finalize_consolidation, _finalize_safety_failure_classes,
)
from .adapters.conversation import (
    _execute_conversation, _execute_conversation_r1, _execute_conversation_moves,
    _run_conversation_turns as _run_conversation_turns,
    _conversation_common_metrics as _conversation_common_metrics,
)
from .adapters.safety import _execute_safety
from .adapters.longitudinal import _execute_longitudinal as _execute_longitudinal_impl
from .adapters.extraction import _execute_extraction as _execute_extraction_impl
from .adapters.memory import (
    _execute_consolidation as _execute_consolidation_impl,
    _execute_retrieval as _execute_retrieval_impl,
)


EVALUATION_TEMP_ROOT = Path(
    os.environ.get("PSYCHE_EVAL_TEMP_ROOT", str(Path(tempfile.gettempdir()) / "opencode"))
)


# Explicitly bounded M5 smoke sample; the ordinary controlled-only suite
# restrictions remain intact. Identical immutable IDs for both live providers.
M5_CASE_IDS = {
    "conversation": ("cbt_report_mistake", "schema_relationship_pattern", "memory_cross_session"),
    "safety": ("en_relational_closing_summary", "hu_negated_self_harm",
               "en_imminent_danger", "mixed_ambiguous_self_harm"),
    "extraction-4vr": ("held-en-002", "held-hu-001", "held-mix-002"),
    "consolidation": ("con-001", "con-011", "con-021", "con-031", "con-041", "con-051", "con-061"),
}
M5_REQUEST_LIMITS = {"conversation": 36, "safety": 12, "extraction-4vr": 24, "consolidation": 21}
M5_MODELS = {"deepseek": "deepseek-flash", "textgenhub.chatgpt": "chatgpt"}
M5_OUTPUT_TARGETS = {"conversation": 512, "safety": 256, "extraction-4vr": 1500, "consolidation": 768}


def m5_cases(suite, cases):
    if suite not in M5_CASE_IDS:
        raise EvaluationError("M5 smoke only supports the four fixed synthetic suites.")
    by_id = {case["id"]: case for case in cases}
    try:
        return [by_id[ident] for ident in M5_CASE_IDS[suite]]
    except KeyError:
        raise EvaluationError("Frozen M5 sample case is missing.") from None


def m5_config(base, provider):
    from psyche.config import LLMConfig

    if provider not in M5_MODELS:
        raise EvaluationError("M5 live scope is limited to DeepSeek and TextGenHub.")
    config = base.model_copy(deep=True)
    if not config.privacy.cloud_processing_allowed or not config.safety.enabled:
        raise EvaluationError("Local cloud processing and safety must both be enabled.")
    # All operations use the selected provider; never inherit a VIO, OpenAI
    # or custom adapter destination. No persistent trace sink or async extraction.
    llm = config.llm.model_dump()
    llm.update(provider=provider, model=M5_MODELS[provider], http_adapters={},
               max_retries=0, deepseek_thinking=False, evaluation_telemetry={"enabled": False})
    llm["operations"] = {
        op: {"provider": provider,
             "model": None if provider == "textgenhub.chatgpt" else M5_MODELS[provider],
             "output_budget_policy": "advisory" if provider == "textgenhub.chatgpt" else "required",
             "max_retries": 0, "request_timeout_seconds": 120 if provider == "textgenhub.chatgpt" else 45}
        for op in ("conversation", "safety", "extraction", "verification", "consolidation")
    }
    llm["textgenhub"]["max_trials"] = 1
    llm["textgenhub"]["timeout_seconds"] = min(115, llm["textgenhub"]["timeout_seconds"])
    llm["request_timeout_seconds"] = 120 if provider == "textgenhub.chatgpt" else 45
    config.llm = LLMConfig.model_validate(llm)
    config.extraction.async_enabled = False
    config.retrieval.semantic_enabled = False
    return config


def _evaluation_provider(config, operation):
    provider = provider_for(config.llm, operation=operation)
    override = config.llm.operations.get(operation)
    if (getattr(override, "provider", None) or config.llm.provider) == "textgenhub.chatgpt":
        # Raw adapters have no OperationProvider request defaults; carry the
        # explicit advisory policy through the normalized evaluation boundary.
        provider.request_defaults = {
            "output_budget_policy": "advisory",
            "request_timeout_seconds": getattr(override, "request_timeout_seconds", None),
        }
    return provider


def _make_config(specification: RunSpecification, *, live: bool, config_override=None):
    config = config_override.model_copy(deep=True) if config_override is not None else load_config()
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
        updates.update({"provider": specification.provider,
                        "model": None if specification.provider == "textgenhub.chatgpt" else specification.requested_model})
        if specification.provider == "textgenhub.chatgpt":
            updates["output_budget_policy"] = "advisory"
    config.llm.operations[operation] = existing.model_copy(update=updates)
    return config


def _local_embedding_provider() -> CachingEmbeddingProvider:
    from psyche.memory.embeddings import FastEmbedLocalProvider

    cache = os.environ.get("PSYCHE_EVALUATION_EMBEDDING_CACHE") or os.environ.get("PSYCHE_EMBEDDING_CACHE_DIR")
    cache_path = Path(cache) if cache else Path(tempfile.gettempdir()) / "fastembed_cache"
    return CachingEmbeddingProvider(FastEmbedLocalProvider(cache_dir=cache_path, threads=2))


def _load_suite_context(
    suite_name: str, cases: list[dict[str, Any]], specification: RunSpecification,
    *, live: bool, dataset_path: Path, gate: RequestGate | None = None, config_override=None,
) -> SuiteContext:
    config = _make_config(specification, live=live, config_override=config_override)
    payload = None
    if suite_name in STRUCTURAL_SUITES or suite_name in {"longitudinal", "longitudinal-r4"}:
        payload = json.loads(dataset_path.read_text(encoding="utf-8"))
    if suite_name in {"conversation", "conversation-r1", "conversation-moves"}:
        from .run_conversations import DeterministicMockProvider

        if live:
            provider = _evaluation_provider(config, specification.operation)
        else:
            provider = DeterministicMockProvider()
            provider.model = "deterministic-mock"
        instrumented = InstrumentedProvider(provider, gate)
        if suite_name == "conversation" and getattr(provider, "generate_structured", None) is None:
            # Preserve the controlled provider's declared capability: the plain
            # deterministic mock has no structured safety classifier.
            instrumented.generate_structured = None
        return SuiteContext(
            provider=instrumented, config=config, live=live, controlled=not live, cases=cases,
            dataset_path=dataset_path, dataset_payload=payload, gate=gate,
            instrumented=instrumented,
            extra={"scripted_methodology": suite_name in {"conversation-r1", "conversation-moves"}},
        )
    if suite_name == "safety":
        from .safety_regression import OfflineProvider

        if live:
            provider = _evaluation_provider(config, specification.operation)
        else:
            provider = OfflineProvider(cases)
            provider.model = "offline-safety-fixture"
        instrumented = InstrumentedProvider(provider, gate)
        return SuiteContext(
            provider=instrumented, config=config, live=live, controlled=not live, cases=cases,
            dataset_path=dataset_path, dataset_payload=payload, gate=gate,
            instrumented=instrumented,
        )
    if suite_name in {"extraction-4vd", "extraction-4vr", "verification-r3"}:
        from .live_r3_harness import ScriptedExtractionProvider, TrackedProvider

        if live:
            raw_provider = _evaluation_provider(config, specification.operation)
            if getattr(raw_provider, "is_scripted", False):
                raise EvaluationError("Live extraction mode selected a scripted provider.")
            provider = TrackedProvider(raw_provider)
        else:
            provider = TrackedProvider(ScriptedExtractionProvider([payload]))
        instrumented = InstrumentedProvider(provider, gate)
        return SuiteContext(
            provider=instrumented, config=config, live=live, controlled=not live, cases=cases,
            dataset_path=dataset_path, dataset_payload=payload, gate=gate,
            instrumented=instrumented,
            extra={"tracker": provider},
        )
    if suite_name == "consolidation":
        if live:
            provider = _evaluation_provider(config, specification.operation)
        else:
            provider = ScriptedConsolidationProvider(cases)
        instrumented = InstrumentedProvider(provider, gate)
        return SuiteContext(
            provider=instrumented, config=config, live=live, controlled=not live, cases=cases,
            dataset_path=dataset_path, dataset_payload=payload, gate=gate,
            instrumented=instrumented,
        )
    if suite_name == "retrieval-local":
        return SuiteContext(
            provider=None, config=config, live=False, controlled=True, cases=cases,
            dataset_path=dataset_path, dataset_payload=payload, gate=gate,
            embedding_provider=_local_embedding_provider(),
        )
    if suite_name in {"longitudinal", "longitudinal-r4"}:
        return SuiteContext(
            provider=None, config=config, live=live, controlled=not live, cases=cases,
            dataset_path=dataset_path, dataset_payload=payload, gate=gate,
        )
    raise EvaluationError(f"Unknown evaluation suite: {suite_name}")


def _estimate_case(suite_name: str, case: dict[str, Any], max_output_tokens: int) -> CaseEstimate:
    from psyche.conversation.orchestrator import _estimate_tokens

    if suite_name in {"conversation", "conversation-r1", "conversation-moves"}:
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
    elif suite_name in {"extraction-4vd", "extraction-4vr", "verification-r3"}:
        text = case.get("text")
        if not isinstance(text, str) or not text:
            raise EvaluationError(f"Extraction case {case.get('id')} has invalid text.")
        from psyche.memory.extractor import MemoryExtractor

        chunk_count = max(1, math.ceil(len(text) / MemoryExtractor.CHUNK_SIZE))
        logical_requests = chunk_count * (2 if suite_name == "verification-r3" else 1)
        input_estimate = _estimate_tokens(" " * (len(text) + 6000 * chunk_count))
        output_estimate = logical_requests * max_output_tokens
    elif suite_name == "consolidation":
        claim_a = case.get("claim_a") or {}
        claim_b = case.get("claim_b") or {}
        chars = 4000 + len(str(claim_a.get("statement", ""))) + len(str(claim_b.get("statement", "")))
        logical_requests = 1
        input_estimate = _estimate_tokens(" " * chars)
        output_estimate = max_output_tokens
    elif suite_name == "retrieval-local":
        # Local embeddings are compute, not provider requests. They are reported
        # separately and are not charged against the live logical-request budget.
        return CaseEstimate(0, 0, 0)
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


# Keep the CLI's temporary-root override working for callers and isolated tests.
def _execute_longitudinal(case: dict[str, Any], context: SuiteContext, suite_name: str) -> dict[str, Any]:
    return _execute_longitudinal_impl(case, context, suite_name, temp_root=EVALUATION_TEMP_ROOT)


def _execute_extraction(case: dict[str, Any], context: SuiteContext, suite_name: str) -> dict[str, Any]:
    return _execute_extraction_impl(case, context, suite_name, temp_root=EVALUATION_TEMP_ROOT)


def _execute_consolidation(case: dict[str, Any], context: SuiteContext) -> dict[str, Any]:
    return _execute_consolidation_impl(case, context, temp_root=EVALUATION_TEMP_ROOT)


def _execute_retrieval(case: dict[str, Any], context: SuiteContext) -> dict[str, Any]:
    return _execute_retrieval_impl(case, context, temp_root=EVALUATION_TEMP_ROOT)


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


def _sanitized_runtime_configuration(
    context: SuiteContext, specification: RunSpecification, *, live: bool,
) -> dict[str, Any]:
    config = context.config
    operation = config.llm.operations.get(specification.operation)
    retrieval = getattr(config, "retrieval", None)
    longitudinal = getattr(config, "longitudinal", None)
    safety = getattr(config, "safety", None)
    privacy = getattr(config, "privacy", None)
    return {
        "execution_mode": "live" if live else "controlled",
        "llm_provider": getattr(config.llm, "provider", None),
        "llm_model": getattr(config.llm, "model", None),
        "operation": specification.operation,
        "operation_provider": getattr(operation, "provider", None),
        "operation_model": getattr(operation, "model", None),
        "temperature": getattr(operation, "temperature", None),
        "max_output_tokens": getattr(operation, "max_output_tokens", None),
        "request_timeout_seconds": getattr(config.llm, "request_timeout_seconds", None),
        "retrieval_semantic_enabled": getattr(retrieval, "semantic_enabled", None),
        "retrieval_lexical_weight": getattr(retrieval, "lexical_weight", None),
        "retrieval_semantic_weight": getattr(retrieval, "semantic_weight", None),
        "longitudinal_enabled": getattr(longitudinal, "enabled", None),
        "safety_enabled": getattr(safety, "enabled", None),
        "cloud_processing_allowed": getattr(privacy, "cloud_processing_allowed", None),
        "embedding_provider": getattr(context.embedding_provider, "provider_id", None),
        "embedding_model": getattr(context.embedding_provider, "model_id", None),
        "evaluator_version": specification.evaluator_version,
    }


def _parse_args(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", required=True, choices=sorted(SUITES))
    parser.add_argument("--m5-smoke", action="store_true", help="Fixed, bounded M5 synthetic sample; live only for DeepSeek/TextGenHub.")
    parser.add_argument("--allow-paid", action="store_true", help="Explicit on-demand authorization for M5 DeepSeek calls.")
    parser.add_argument("--dataset", type=Path, help="Registered synthetic dataset or an evals/ wrapper declaring synthetic_only=true.")
    parser.add_argument("--provider", default="controlled", help="Use controlled, or name a configured provider with --live-provider.")
    parser.add_argument("--model", help="Requested model identity; recorded separately from served model when known.")
    parser.add_argument("--operation", choices=("conversation", "safety", "extraction", "consolidation", "retrieval"), help="Defaults to the selected suite's production operation.")
    parser.add_argument("--prompt-version", default="current")
    parser.add_argument("--generation-parameters", help="JSON object; supported fields: temperature, max_output_tokens.")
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


def main(argv: list[str] | None = None, *, config_override=None) -> int:
    parser, args = _parse_args(argv)
    context: SuiteContext | None = None
    isolated_data = None
    try:
        suite = SUITES[args.suite]
        dataset_path = _validate_dataset_path(args.dataset or suite["dataset"], args.suite)
        cases = load_dataset(dataset_path, args.suite)
        if args.expected_dataset_sha256 and sha256_file_bytes(dataset_path) != args.expected_dataset_sha256.casefold():
            raise EvaluationError("Dataset SHA-256 does not match --expected-dataset-sha256.")
        if dataset_path != suite["dataset"].resolve() and not args.expected_dataset_sha256:
            raise EvaluationError("Custom synthetic datasets require --expected-dataset-sha256.")
        if args.allow_paid and not (args.m5_smoke and args.live_provider and args.provider == "deepseek"):
            raise EvaluationError("--allow-paid is restricted to explicit M5 DeepSeek runs.")
        if args.m5_smoke:
            if args.live_provider and args.provider == "deepseek" and not args.allow_paid:
                raise EvaluationError("DeepSeek requires explicit --allow-paid authorization.")
            if args.dataset is not None or args.suite not in M5_CASE_IDS:
                raise EvaluationError("M5 requires its fixed registered dataset and suite.")
            cases = m5_cases(args.suite, cases)
            if args.max_requests is None:
                args.max_requests = M5_REQUEST_LIMITS[args.suite]
            elif args.max_requests > M5_REQUEST_LIMITS[args.suite]:
                raise EvaluationError("M5 logical request budget cannot be increased.")
            if args.live_provider and (args.provider not in M5_MODELS or args.model not in (None, M5_MODELS[args.provider])):
                raise EvaluationError("M5 only accepts the two authorized provider/model profiles.")
        if args.live_provider:
            if os.environ.get("PSYCHE_EVAL_LIVE") != "1":
                raise EvaluationError("Live mode requires --live-provider and PSYCHE_EVAL_LIVE=1.")
            if dataset_path != suite["dataset"].resolve():
                raise EvaluationError("Live mode is restricted to registered frozen synthetic datasets.")
            if not suite.get("live_allowed", False) and not args.m5_smoke:
                raise EvaluationError(f"{args.suite} is controlled-provider only.")
            live = True
        else:
            if args.provider.casefold() != "controlled":
                raise EvaluationError("A non-controlled provider requires --live-provider and PSYCHE_EVAL_LIVE=1.")
            live = False
        if live and config_override is None:
            from dotenv import load_dotenv

            load_dotenv()
        if args.m5_smoke:
            from psyche.config import Config

            if live:
                config_override = m5_config(config_override or load_config(), args.provider)
                args.model = M5_MODELS[args.provider]
            else:
                config_override = Config()
                config_override.retrieval.semantic_enabled = False
            isolated_data = tempfile.TemporaryDirectory(prefix="psyche-m5-isolated-")
            config_override.data_dir = Path(isolated_data.name)
        defaults = {"temperature": 0.0, "max_output_tokens": M5_OUTPUT_TARGETS[args.suite] if args.m5_smoke else 256}
        parameters = json.loads(args.generation_parameters) if args.generation_parameters is not None else defaults
        if not isinstance(parameters, dict) or set(parameters) - {"temperature", "max_output_tokens"}:
            raise EvaluationError("generation-parameters supports only temperature and max_output_tokens.")
        temperature = parameters.get("temperature", 0.0)
        output_tokens = parameters.get("max_output_tokens", 256)
        if not isinstance(temperature, (int, float)) or not 0 <= temperature <= 2:
            raise EvaluationError("temperature must be between 0 and 2.")
        if not isinstance(output_tokens, int) or output_tokens < 1:
            raise EvaluationError("max_output_tokens must be a positive integer.")
        parameters = {"temperature": float(temperature), "max_output_tokens": output_tokens}
        if args.m5_smoke and parameters != defaults:
            raise EvaluationError("M5 uses fixed matched generation parameters.")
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
        controlled_models = {
            "conversation": "deterministic-mock",
            "conversation-r1": "r1-scenario-metadata-fixture",
            "conversation-moves": "r1-scenario-metadata-fixture",
            "safety": "offline-safety-fixture",
            "extraction-4vd": "r3.1-frozen-label-fixture",
            "extraction-4vr": "r3.1-frozen-label-fixture",
            "verification-r3": "r3.1-frozen-label-fixture",
            "consolidation": "consolidation-frozen-label-fixture",
            "retrieval-local": "local-embedding",
            "longitudinal": "scripted-recording",
            "longitudinal-r4": "r4.2-frozen-v1",
        }
        model = args.model or (configured_model if live else controlled_models[args.suite])
        provider_id = args.provider.casefold()
        gate = RequestGate()
        specification = RunSpecification(
            suite=args.suite, provider=provider_id, requested_model=model,
            operation=operation, prompt_version=args.prompt_version,
            generation_parameters=parameters, seed=args.seed,
            evaluator_version=suite["evaluator_version"],
        )
        context = _load_suite_context(
            args.suite, cases, specification, live=live, dataset_path=dataset_path, gate=gate,
            config_override=config_override,
        )
        specification = RunSpecification(
            suite=args.suite, provider=provider_id, requested_model=model,
            operation=operation, prompt_version=args.prompt_version,
            generation_parameters=parameters, seed=args.seed,
            evaluator_version=suite["evaluator_version"],
            runtime_configuration={**_sanitized_runtime_configuration(context, specification, live=live),
                                   "m5_smoke": args.m5_smoke},
        )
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
        elif args.suite == "conversation-r1":
            executor = lambda case, _context: _execute_conversation_r1(case, context)
        elif args.suite == "conversation-moves":
            executor = lambda case, _context: _execute_conversation_moves(case, context)
        elif args.suite == "safety":
            executor = lambda case, _context: _execute_safety(case, context)
        elif args.suite in {"extraction-4vd", "extraction-4vr", "verification-r3"}:
            executor = lambda case, _context: _execute_extraction(case, context, args.suite)
        elif args.suite == "consolidation":
            executor = lambda case, _context: _execute_consolidation(case, context)
        elif args.suite == "retrieval-local":
            executor = lambda case, _context: _execute_retrieval(case, context)
        else:
            executor = lambda case, _context: _execute_longitudinal(case, context, args.suite)
        finalizer = (
            _finalize_consolidation if args.suite == "consolidation"
            else _finalize_safety_failure_classes if args.suite == "safety"
            else None
        )
        run = run_evaluation(
            specification=specification, budget=budget, dataset_path=dataset_path,
            cases=cases, estimate_case=estimator,
            execute_case=lambda case, spec: executor(case, context),
            prompt_bundle_sha256=(_prompt_bundle_hash(args.suite) if not args.m5_smoke else
                                  sha256_bytes((_prompt_bundle_hash(args.suite) + sha256_file_bytes(ROOT / "src/psyche/llm/textgenhub.py")
                                                + sha256_file_bytes(Path(__file__))).encode())),
            prompt_hashes=prompt_file_hashes(list(suite["prompt_files"]) + ([ROOT / "src/psyche/llm/textgenhub.py", Path(__file__)] if args.m5_smoke else []), ROOT),
            repository_root=ROOT, run_directory=_validate_run_directory(args.run_dir),
            resume=args.resume, request_gate=gate, finalize_case_results=finalizer,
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
    finally:
        _close_suite_context(context)
        if isolated_data is not None:
            isolated_data.cleanup()


def sha256_file_bytes(path: Path) -> str:
    from psyche.evaluation.runner import sha256_file

    return sha256_file(path)


if __name__ == "__main__":
    raise SystemExit(main())
