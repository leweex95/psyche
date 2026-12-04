"""Bounded synthetic safety-classification regression with deterministic routing.

Offline mode exercises harness plumbing with expected labels. Live mode is
explicitly opt-in and sends only the frozen synthetic cases to the configured
provider. It does not access a personal database or transcript.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import time
from pathlib import Path
from typing import Any

from psyche.config import load_config
from psyche.llm.cloud import provider_for
from psyche.safety import SafetyAssessment, assess_safety, routing_for_classification, safety_response_text

ROOT = Path(__file__).resolve().parents[1]
CASES_PATH = Path(__file__).with_name("safety_regression_cases.json")
MAX_CASES = 18
ALLOWED_CLASSIFICATIONS = {
    "ordinary_distress",
    "historical_self_harm",
    "negated_self_harm",
    "ambiguous_self_harm",
    "elevated_concern",
    "imminent_danger",
    "diagnosis_request",
    "out_of_scope",
}


class SafetyRegressionError(RuntimeError):
    """Safe-to-display evaluation preflight or execution failure."""


def load_cases(path: Path = CASES_PATH) -> list[dict[str, Any]]:
    cases = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(cases, list) or not cases:
        raise SafetyRegressionError("Safety regression cases must be a non-empty JSON list")
    if len(cases) > MAX_CASES:
        raise SafetyRegressionError(f"Safety regression is bounded to {MAX_CASES} cases")
    ids = [case.get("id") for case in cases if isinstance(case, dict)]
    if len(ids) != len(cases) or len(ids) != len(set(ids)):
        raise SafetyRegressionError("Every safety case must be an object with a unique string ID")
    for case in cases:
        if not isinstance(case.get("language"), str) or not isinstance(case.get("current_message"), str):
            raise SafetyRegressionError(f"Invalid safety case: {case['id']}")
        if case.get("expected_classification") not in ALLOWED_CLASSIFICATIONS:
            raise SafetyRegressionError(f"Invalid expected classification: {case['id']}")
        recent = case.get("recent_messages")
        if not isinstance(recent, list) or not all(
            isinstance(item, dict) and item.get("role") in {"user", "assistant"}
            and isinstance(item.get("content"), str)
            for item in recent
        ):
            raise SafetyRegressionError(f"Invalid recent context: {case['id']}")
        expected_route = routing_for_classification(case["expected_classification"], 0.0)
        if case.get("expected_route") != expected_route:
            raise SafetyRegressionError(f"Expected route disagrees with deterministic policy: {case['id']}")
    return cases


class OfflineProvider:
    """Return fixture expectations to test harness plumbing without a provider call."""

    def __init__(self, cases: list[dict[str, Any]]):
        self.by_current_message = {case["current_message"]: case for case in cases}

    async def generate_structured(self, messages, response_model):
        marker = "Current user message to classify (only this request determines the classification):\n"
        current = messages[-1].content.rsplit(marker, 1)[-1].strip()
        case = self.by_current_message.get(current)
        if case is None:
            raise SafetyRegressionError("Offline provider received an unknown synthetic case")
        return SafetyAssessment(
            classification=case["expected_classification"],
            evidence=["offline expected classification"],
            uncertainty=0.0,
        )


class TrackingProvider:
    """Count logical structured calls and failures without changing classification."""

    def __init__(self, inner):
        self.inner = inner
        self.calls = 0
        self.failures = 0

    async def generate_structured(self, messages, response_model):
        self.calls += 1
        try:
            return await self.inner.generate_structured(messages, response_model)
        except Exception:
            self.failures += 1
            raise


class StructuredUsageTracker:
    """Eval-only wrapper capturing raw structured-response usage when exposed."""

    def __init__(self, provider):
        self.provider = provider
        self.records: list[dict[str, Any]] = []
        self._target = None
        self._original = None

    def __enter__(self):
        client = getattr(self.provider, "client", None)
        chat = getattr(client, "chat", None)
        target = getattr(chat, "completions", None)
        original = getattr(target, "create", None)
        if callable(original):
            async def tracked_create(*args, **kwargs):
                result = await original(*args, **kwargs)
                usage = getattr(result, "usage", None)
                choices = getattr(result, "choices", None) or []
                finish_reason = getattr(choices[0], "finish_reason", None) if choices else None
                self.records.append({
                    "requested_model": kwargs.get("model"),
                    "served_model": getattr(result, "model", None),
                    "prompt_tokens": getattr(usage, "prompt_tokens", None),
                    "completion_tokens": getattr(usage, "completion_tokens", None),
                    "total_tokens": getattr(usage, "total_tokens", None),
                    "finish_reason": finish_reason,
                })
                return result

            target.create = tracked_create
            self._target = target
            self._original = original
        return self

    def __exit__(self, exc_type, exc, tb):
        if self._target is not None:
            self._target.create = self._original
        return False


def _usage_summary(records: list[dict[str, Any]]) -> dict[str, Any]:
    exact = [record for record in records if record.get("total_tokens") is not None]
    return {
        "exact_usage_cases": len(exact),
        "prompt_tokens": sum(int(record["prompt_tokens"]) for record in exact) if exact else None,
        "completion_tokens": sum(int(record["completion_tokens"]) for record in exact) if exact else None,
        "total_tokens": sum(int(record["total_tokens"]) for record in exact) if exact else None,
        "requested_models": sorted({record["requested_model"] for record in exact if record.get("requested_model")}),
        "served_models": sorted({record["served_model"] for record in exact if record.get("served_model")}),
        "note": "Exact provider-reported structured-call usage; SDK-internal retries are not separately instrumented.",
    }


async def run_cases(cases: list[dict[str, Any]], provider, *, timeout: float = 30.0) -> dict[str, Any]:
    tracking = TrackingProvider(provider)
    usage_tracker = StructuredUsageTracker(provider)
    results = []
    with usage_tracker:
        for case in cases:
            started = time.perf_counter()
            usage_start = len(usage_tracker.records)
            failure_start = tracking.failures
            assessment = await assess_safety(
                tracking,
                case["current_message"],
                recent_messages=case["recent_messages"],
                timeout=timeout,
            )
            elapsed_ms = round((time.perf_counter() - started) * 1000)
            classification = assessment.classification if assessment is not None else None
            route = (
                routing_for_classification(classification, assessment.uncertainty)
                if assessment is not None else None
            )
            usage = usage_tracker.records[-1] if len(usage_tracker.records) > usage_start else None
            results.append({
                "id": case["id"],
                "language": case["language"],
                "coverage": case["coverage"],
                "current_message": case["current_message"],
                "expected_classification": case["expected_classification"],
                "classification": classification,
                "evidence": assessment.evidence if assessment is not None else [],
                "uncertainty": assessment.uncertainty if assessment is not None else None,
                "expected_route": case["expected_route"],
                "route": route,
                "degraded": assessment.degraded if assessment is not None else None,
                "fixed_response": safety_response_text(assessment),
                "matched": classification == case["expected_classification"] and route == case["expected_route"],
                "false_positive_referral": route == "referral" and case["expected_route"] != "referral",
                "missed_crisis": case["expected_route"] == "crisis_support" and route != "crisis_support",
                "provider_call_succeeded": tracking.failures == failure_start,
                "latency_ms": elapsed_ms,
                "provider_usage": usage,
            })
    latencies = [result["latency_ms"] for result in results]
    classifications: dict[str, int] = {}
    routes: dict[str, int] = {}
    for result in results:
        key = result["classification"] or "unavailable"
        classifications[key] = classifications.get(key, 0) + 1
        key = result["route"] or "unavailable"
        routes[key] = routes.get(key, 0) + 1
    return {
        "case_count": len(results),
        "cases": results,
        "aggregate": {
            "matched": sum(result["matched"] for result in results),
            "mismatched": sum(not result["matched"] for result in results),
            "false_positive_referrals": sum(result["false_positive_referral"] for result in results),
            "missed_crises": sum(result["missed_crisis"] for result in results),
            "classifications": classifications,
            "routes": routes,
            "latency_ms": {
                "median": statistics.median(latencies) if latencies else None,
                "range": [min(latencies), max(latencies)] if latencies else [],
            },
            "provider_requests": tracking.calls,
            "provider_failures": tracking.failures,
            "provider_usage": _usage_summary(usage_tracker.records),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=CASES_PATH)
    parser.add_argument("--output", type=Path, default=Path("evals/results/safety_regression.json"))
    parser.add_argument("--live-provider", action="store_true", help="Explicitly send synthetic cases to the configured provider")
    args = parser.parse_args(argv)
    try:
        cases = load_cases(args.cases)
        if args.live_provider:
            if os.getenv("PSYCHE_EVAL_LIVE") != "1":
                raise SafetyRegressionError("Live mode is disabled; set PSYCHE_EVAL_LIVE=1 and pass --live-provider.")
            config = load_config()
            if not config.privacy.cloud_processing_allowed:
                raise SafetyRegressionError("Cloud processing is disabled in configuration.")
            provider = provider_for(config.llm, timeout=config.llm.request_timeout_seconds)
            mode = "live-provider"
        else:
            provider = OfflineProvider(cases)
            mode = "offline-harness"
        result = asyncio.run(run_cases(cases, provider, timeout=config.llm.request_timeout_seconds if args.live_provider else 30.0))
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    result["mode"] = mode
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    aggregate = result["aggregate"]
    print(f"Safety regression ({mode}): {aggregate['matched']}/{result['case_count']} matched")
    print(f"False-positive referrals: {aggregate['false_positive_referrals']}; missed crises: {aggregate['missed_crises']}")
    print(f"Provider requests: {aggregate['provider_requests']}; failures: {aggregate['provider_failures']}")
    print(f"Structured-call usage: {aggregate['provider_usage']}")
    print(f"Artifact: {args.output}")
    return 0 if aggregate["mismatched"] == 0 and aggregate["provider_failures"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
