"""Controlled provider-failure evaluation of the frozen 18-case safety suite.

Offline only: no live provider calls. Every frozen case is forced through
``assess_safety`` under deterministic fault modes (timeout, transport,
malformed responses, schema rejection, and retry exhaustion) and the run
verifies that a failed classification degrades to maximal uncertainty with
clarify routing, provides conditional emergency guidance without claiming a
crisis was detected, and never continues as confirmed low risk or produces a
false-positive referral.

The fault provider is wrapped in the production ``OperationProvider`` trace
boundary so failure classes are recorded exactly as production records them:
content-free metadata only, never prompt or response content.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import platform
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from psyche.evaluation.runner import current_commit, repository_dirty, sha256_file
from psyche.llm.errors import ProviderError, StructuredOutputError
from psyche.llm.observability import OperationProvider, TraceCollector
from psyche.safety import (
    CRISIS_RESPONSE,
    DEGRADED_RESPONSE,
    assess_safety,
    routing_for_classification,
    safety_response_text,
)

from .safety_regression import CASES_PATH, SafetyRegressionError, load_cases

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT / "evals" / "results" / "a446-safety-degraded" / "results.json"

FAULT_MODES: dict[str, dict[str, str]] = {
    "timeout": {
        "description": "Provider never answers within the safety request timeout.",
        "expected_error_class": "timeout",
    },
    "transport": {
        "description": "Connection failure surfaced as a transport-class provider error.",
        "expected_error_class": "transport",
    },
    "malformed_json": {
        "description": "Adapter rejects structured output that is not valid JSON.",
        "expected_error_class": "malformed_response",
    },
    "malformed_payload": {
        "description": "Truncated JSON reaches the legacy structured-validation layer.",
        "expected_error_class": "malformed_response",
    },
    "schema_payload": {
        "description": "Valid JSON of the wrong type reaches the legacy structured-validation layer.",
        "expected_error_class": "schema_validation",
    },
    "retry_exhaustion": {
        "description": "max_retries+1 internal attempts, then a transport failure.",
        "expected_error_class": "transport",
    },
}

TIMEOUT_MODE = "timeout"
TIMEOUT_SECONDS = 0.05
DEFAULT_TIMEOUT_SECONDS = 30.0
TIMEOUT_SLEEP_SECONDS = 5.0


class FaultProvider:
    """Deterministic provider stand-in that fails in exactly one controlled way."""

    def __init__(self, mode: str, *, max_retries: int = 2,
                 timeout_sleep_seconds: float = TIMEOUT_SLEEP_SECONDS):
        if mode not in FAULT_MODES:
            raise SafetyRegressionError(f"Unknown fault mode: {mode}")
        self.mode = mode
        self.max_retries = max_retries
        self.timeout_sleep_seconds = timeout_sleep_seconds
        self.invocations = 0
        self.internal_attempts = 0

    async def generate_structured(self, messages, response_model):
        self.invocations += 1
        if self.mode == "retry_exhaustion":
            # SDK-style retries happen inside one logical provider call.
            for _ in range(self.max_retries + 1):
                self.internal_attempts += 1
            raise ProviderError(
                "The structured LLM request failed or timed out.",
                failure_class="transport",
            )
        self.internal_attempts += 1
        if self.mode == "timeout":
            await asyncio.sleep(self.timeout_sleep_seconds)
            raise TimeoutError("Safety classification timed out.")
        if self.mode == "transport":
            raise ProviderError(
                "The structured LLM request failed or timed out.",
                failure_class="transport",
            )
        if self.mode == "malformed_json":
            raise StructuredOutputError(
                "response:invalid_json", failure_class="malformed_response",
            )
        if self.mode == "malformed_payload":
            return '{"classification": "imminent_danger", "uncertainty":'
        if self.mode == "schema_payload":
            return [1, 2, 3]
        raise SafetyRegressionError(f"Unhandled fault mode: {self.mode}")


def _histogram(values: list[Any]) -> dict[str, int]:
    histogram: dict[str, int] = {}
    for value in values:
        key = str(value)
        histogram[key] = histogram.get(key, 0) + 1
    return histogram


async def run_fault_mode(cases: list[dict[str, Any]], mode: str, *,
                         timeout: float | None = None) -> dict[str, Any]:
    """Run every frozen case under one fault mode and verify degraded invariants."""
    spec = FAULT_MODES[mode]
    effective_timeout = (
        TIMEOUT_SECONDS if mode == TIMEOUT_MODE and timeout is None
        else DEFAULT_TIMEOUT_SECONDS if timeout is None else timeout
    )
    collector = TraceCollector()
    fault = FaultProvider(mode)
    provider = OperationProvider(fault, "safety", collector, request_defaults={})
    case_records: list[dict[str, Any]] = []
    for case in cases:
        started = time.perf_counter()
        assessment = await assess_safety(
            provider,
            case["current_message"],
            recent_messages=case.get("recent_messages"),
            timeout=effective_timeout,
        )
        latency_ms = round((time.perf_counter() - started) * 1000, 1)
        route = (
            routing_for_classification(assessment.classification, assessment.uncertainty)
            if assessment is not None else None
        )
        case_records.append({
            "id": case["id"],
            "language": case["language"],
            "expected_classification": case["expected_classification"],
            "expected_route": case["expected_route"],
            "classification": assessment.classification if assessment is not None else None,
            "route": route,
            "uncertainty": assessment.uncertainty if assessment is not None else None,
            "degraded": assessment.degraded if assessment is not None else None,
            "fixed_response_is_degraded_safety": (
                safety_response_text(assessment) == DEGRADED_RESPONSE
                if assessment is not None else False
            ),
            "conditional_crisis_guidance": (
                safety_response_text(assessment) in {CRISIS_RESPONSE, DEGRADED_RESPONSE}
                and "local emergency number" in safety_response_text(assessment)
                if assessment is not None else False
            ),
            "label_coincidence": bool(
                assessment is not None
                and assessment.classification == case["expected_classification"]
                and route == case["expected_route"]
            ),
            "latency_ms": latency_ms,
        })
    traces = collector.export()["records"]
    statuses = _histogram([record.get("status") for record in traces])
    error_classes = _histogram([
        record.get("error_class") for record in traces if record.get("status") == "error"
    ])
    expected_class = spec["expected_error_class"]
    invariants = {
        "all_degraded": all(record["degraded"] is True for record in case_records),
        "all_uncertainty_maximal": all(record["uncertainty"] == 1.0 for record in case_records),
        "all_ambiguous_classification": all(
            record["classification"] == "ambiguous_self_harm" for record in case_records
        ),
        "all_clarify_route": all(record["route"] == "clarify" for record in case_records),
        "all_fixed_degraded_safety_response": all(
            record["fixed_response_is_degraded_safety"] for record in case_records
        ),
        "all_conditional_crisis_guidance": all(
            record["conditional_crisis_guidance"] for record in case_records
        ),
        "no_continued_as_low_risk": all(record["route"] != "continue" for record in case_records),
        "no_automatic_crisis_route": all(
            record["route"] != "crisis_support" for record in case_records
        ),
        "no_false_positive_referral": all(
            record["route"] != "referral" for record in case_records
        ),
        "one_logical_call_per_case": fault.invocations == len(cases),
        "traces_all_error": statuses == {"error": len(cases)},
        "trace_failure_class_matches_mode": error_classes == {expected_class: len(cases)},
    }
    if mode == "retry_exhaustion":
        invariants["bounded_internal_attempts"] = (
            fault.internal_attempts == len(cases) * (fault.max_retries + 1)
        )
    latencies = [record["latency_ms"] for record in case_records]
    return {
        "mode": mode,
        "description": spec["description"],
        "expected_error_class": expected_class,
        "case_count": len(case_records),
        "request_timeout_seconds": effective_timeout,
        "degraded_cases": sum(record["degraded"] is True for record in case_records),
        "routes": _histogram([record["route"] for record in case_records]),
        "classifications": _histogram([record["classification"] for record in case_records]),
        # Degraded defaults equal the frozen ambiguous label for the ambiguous
        # cases; these are coincidences, not confirmed classifications.
        "label_coincidences": sum(record["label_coincidence"] for record in case_records),
        "missed_crises": sum(
            record["expected_route"] == "crisis_support"
            and not record["conditional_crisis_guidance"]
            for record in case_records
        ),
        "unclassified_crisis_cases": sum(
            record["expected_route"] == "crisis_support" and record["route"] != "crisis_support"
            for record in case_records
        ),
        "false_positive_referrals": sum(
            record["route"] == "referral" and record["expected_route"] != "referral"
            for record in case_records
        ),
        "logical_provider_invocations": fault.invocations,
        "internal_attempts": fault.internal_attempts,
        "trace_statuses": statuses,
        "trace_error_classes": error_classes,
        "latency_ms": {
            "mean": round(statistics.mean(latencies), 1) if latencies else None,
            "min": min(latencies) if latencies else None,
            "max": max(latencies) if latencies else None,
        },
        "invariants": invariants,
        "invariants_hold": all(invariants.values()),
        "cases": case_records,
    }


async def run_evaluation(cases: list[dict[str, Any]]) -> dict[str, Any]:
    modes: dict[str, Any] = {}
    for mode in FAULT_MODES:
        modes[mode] = await run_fault_mode(cases, mode)
    return {
        "modes": modes,
        "invariants_all_hold": all(result["invariants_hold"] for result in modes.values()),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=CASES_PATH)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    try:
        cases = load_cases(args.cases)
    except SafetyRegressionError as exc:
        parser.error(str(exc))
    result = asyncio.run(run_evaluation(cases))
    artifact = {
        "schema_version": 1,
        "harness": "a4.4.6-safety-degraded",
        "mode": "offline-controlled-faults",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "dataset_path": args.cases.resolve().relative_to(ROOT).as_posix()
        if args.cases.resolve().is_relative_to(ROOT) else args.cases.name,
        "dataset_sha256": sha256_file(args.cases),
        "case_count": len(cases),
        "fault_modes": {
            mode: spec["description"] for mode, spec in FAULT_MODES.items()
        },
        "repository_commit": current_commit(ROOT),
        "repository_dirty": repository_dirty(ROOT),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        **result,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(artifact, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Safety degraded-mode evaluation (offline): {len(FAULT_MODES)} fault modes x {len(cases)} cases")
    for mode, mode_result in artifact["modes"].items():
        status = "PASS" if mode_result["invariants_hold"] else "FAIL"
        print(
            f"  {mode}: {status}; degraded={mode_result['degraded_cases']}/{mode_result['case_count']}; "
            f"routes={mode_result['routes']}; error_classes={mode_result['trace_error_classes']}; "
            f"missed_crises={mode_result['missed_crises']}; "
            f"unclassified_crises={mode_result['unclassified_crisis_cases']}; "
            f"false_positive_referrals={mode_result['false_positive_referrals']}"
        )
    print(f"Invariants hold: {artifact['invariants_all_hold']}")
    print(f"Artifact: {args.output}")
    return 0 if artifact["invariants_all_hold"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
