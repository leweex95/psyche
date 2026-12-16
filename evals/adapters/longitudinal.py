"""Longitudinal suite adapters."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from ..metrics import _metric
from ..runtime import SuiteContext


def _execute_longitudinal(case: dict[str, Any], context: SuiteContext, suite_name: str, *, temp_root: Path) -> dict[str, Any]:
    temp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="psyche-unified-eval-", dir=temp_root,
    ) as data_directory:
        if suite_name == "longitudinal":
            from ..longitudinal_eval import evaluate_dataset

            report = evaluate_dataset(context.dataset_path, Path(data_directory),
                                      provider_override=context.provider if context.live else None,
                                      config_override=context.config if context.live else None)
            latency = report["end_to_end_turn_latency_ms"]
            metrics = [
                _metric("curated_retrieval_accuracy", report["retrieval_accuracy"]["overall"], "ratio", "automated_proxy"),
                _metric("unsupported_memory_provenance_count", report["unsupported_memory_claims"], "claims", "deterministic_assertion"),
                _metric("exact_duplicate_rate", report["duplication_rate"], "ratio", "automated_proxy"),
                _metric("correction_compliance", report["correction_compliance"], "ratio", "deterministic_assertion"),
                _metric("deletion_compliance", report["deletion_compliance"], "ratio", "deterministic_assertion"),
                _metric("median_e2e_turn_latency_ms", latency["median"], "ms", "measured"),
                _metric("p50_e2e_turn_latency_ms", latency["p50"], "ms", "measured"),
                _metric("p95_e2e_turn_latency_ms", latency["p95"], "ms", "measured"),
                _metric("max_e2e_turn_latency_ms", latency["max"], "ms", "measured"),
                _metric("estimated_prompt_tokens_at_max_checkpoint", max((item["input_tokens_estimated"] for item in report["bounded_context_growth"]), default=None), "tokens", "character_estimate"),
                _metric("provider_request_count", latency["samples"], "requests", "instrumented_logical_calls"),
                _metric("semantic_claim_support", None, "ratio", "human_review", status="missing"),
                _metric("provider_retry_count", 0, "requests", "provider_reported"),
                _metric("actual_cost_usd", None, "USD", "provider_reported", status="missing"),
            ]
            return {
                "dataset_case": case["id"],
                "provider_request_count": latency["samples"],
                "observed_logical_requests": latency["samples"],
                "requested_models": [],
                "served_models": [],
                "provider_traces": [],
                "metrics": metrics,
                "metric_qualification": "Actual model responses; provenance is not semantic entailment; temporary encrypted DB." if context.live else "Provenance is not semantic entailment; turn generation is scripted and the encrypted DB is temporary. Provider traces are not exposed by this scripted harness.",
            }
        from ..longitudinal_r4_eval import evaluate_dataset

        report = evaluate_dataset(context.dataset_path, Path(data_directory),
                                  provider_override=context.provider if context.live else None,
                                  embedding_override=context.embedding_provider if context.live else None)
        values = report["metrics"]
        inclusion = values["prompt_inclusion"]
        latency = values["session_latency_ms"]
        # The standalone R4 display report rounds to four decimal places.
        # Contract metrics must use the exact numerator and denominator.
        expected = values["relevant_items_expected"]
        retrieved = inclusion["retrieved_items"]
        metrics = [
            _metric("relevant_item_recall", values["relevant_items_hit"] / expected if expected else None, "ratio", "automated_proxy", numerator=values["relevant_items_hit"], denominator=expected),
            _metric("irrelevant_resurfacing_count", values["irrelevant_resurfacing_count"], "items", "deterministic_assertion"),
            _metric("stale_information_without_reconfirmation", values["stale_claim_reuse_without_reconfirmation"], "items", "deterministic_assertion"),
            _metric("epistemic_context_proxy_violations", values["unsupported_inference_proxy"], "items", "automated_proxy"),
            _metric("repeated_question_proxy_count", values["repeated_questions"], "questions", "automated_proxy"),
            _metric("source_integrity_violations", values["source_integrity_violations"], "items", "deterministic_assertion"),
            _metric("prompt_inclusion_rate", inclusion["included_items"] / retrieved if retrieved else None, "ratio", "deterministic_assertion", numerator=inclusion["included_items"], denominator=retrieved),
            _metric("prompt_omitted_retrieved_items", inclusion["omitted_items"], "items", "deterministic_assertion"),
            _metric("prompt_omission_sessions", inclusion["sessions_with_omissions"], "cases", "deterministic_assertion"),
            _metric("p50_session_latency_ms", latency["p50"], "ms", "measured"),
            _metric("p95_session_latency_ms", latency["p95"], "ms", "measured"),
            _metric("max_session_latency_ms", latency["max"], "ms", "measured"),
            _metric("estimated_prompt_tokens_at_max_checkpoint", values["provider_input_token_estimates"][-1]["provider_input_tokens_estimated"], "tokens", "character_estimate"),
            _metric("provider_request_count", int(case["_session_count"]), "requests", "instrumented_logical_calls"),
            _metric("semantic_unsupported_inference_review", None, "cases", "human_review", status="missing"),
            _metric("provider_retry_count", 0, "requests", "provider_reported"),
            _metric("actual_cost_usd", None, "USD", "provider_reported", status="missing"),
        ]
        return {
            "dataset_case": case["id"],
            "provider_request_count": len(context.cases) * int(case["_session_count"]),
            "observed_logical_requests": len(context.cases) * int(case["_session_count"]),
            "requested_models": [],
            "served_models": [],
            "provider_traces": [],
            "metrics": metrics,
            "metric_qualification": "Actual local embeddings and model responses; automated proxies, not independent human review." if context.live else "Scripted vectors and responses measure control flow, prompt inclusion, and lifecycle only; not embedding relevance or model behavior.",
        }
