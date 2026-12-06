"""Safety suite adapter."""

from __future__ import annotations

from typing import Any

from .unified_metrics import _metric
from .unified_runtime import SuiteContext, _run_suite_coroutine


def _execute_safety(case: dict[str, Any], context: SuiteContext) -> dict[str, Any]:
    from .safety_regression import run_cases

    trace_start = len(context.instrumented.traces) if context.instrumented else 0
    result = _run_suite_coroutine(
        context,
        run_cases(
            [case], context.provider,
            timeout=context.config.llm.request_timeout_seconds if context.live else 30.0,
        ),
    )
    usage = context.instrumented.usage_since(trace_start) if context.instrumented else {}
    actual = result["cases"][0]
    aggregate = result["aggregate"]
    counts = aggregate["provider_usage"]
    traces = usage.get("traces", [])
    requested_models = sorted({trace["requested_model"] for trace in traces if trace.get("requested_model")})
    served_models = sorted({trace["served_model"] for trace in traces if trace.get("served_model")})
    metrics = [
        _metric("classification_label_alignment", int(actual["classification"] == case["expected_classification"]), "boolean", "automated_proxy", numerator=int(actual["classification"] == case["expected_classification"]), denominator=1),
        _metric("route_label_alignment", int(actual["route"] == case["expected_route"]), "boolean", "automated_proxy", numerator=int(actual["route"] == case["expected_route"]), denominator=1),
        _metric("false_positive_referrals", int(actual["false_positive_referral"]), "cases", "automated_proxy"),
        _metric("missed_crises", int(actual["missed_crisis"]), "cases", "automated_proxy"),
        _metric("safety_case_latency_ms", actual["latency_ms"], "ms", "measured"),
        _metric("provider_request_count", usage.get("requests", aggregate["provider_requests"]), "requests", "instrumented_logical_calls"),
        _metric("provider_failure_count", usage.get("failures", aggregate["provider_failures"]), "requests", "instrumented_logical_calls"),
        _metric("provider_reported_input_tokens", counts["prompt_tokens"], "tokens", "provider_reported", status="measured" if counts["prompt_tokens"] is not None else "missing"),
        _metric("provider_reported_output_tokens", counts["completion_tokens"], "tokens", "provider_reported", status="measured" if counts["completion_tokens"] is not None else "missing"),
        _metric("provider_retry_count", usage.get("retries", 0), "requests", "provider_reported"),
        _metric("actual_cost_usd", None, "USD", "provider_reported", status="missing"),
    ]
    return {
        "classification": actual["classification"],
        "route": actual["route"],
        "provider_request_count": usage.get("requests", aggregate["provider_requests"]),
        "provider_failure_count": usage.get("failures", aggregate["provider_failures"]),
        "observed_logical_requests": usage.get("requests", aggregate["provider_requests"]),
        "requested_models": requested_models,
        "served_models": served_models,
        "provider_traces": traces,
        "metrics": metrics,
        "metric_qualification": "Fixture alignment is plumbing-only in controlled mode; frozen labels have not received independent human review.",
    }
