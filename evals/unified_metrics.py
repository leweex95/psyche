"""Common metric record construction and suite finalizers."""

from __future__ import annotations

from typing import Any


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


def _finalize_consolidation(case_results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    pairs = [
        (case.get("expected_classification"), case.get("predicted_classification"))
        for case in case_results if case.get("status") == "completed"
        and case.get("expected_classification") and case.get("predicted_classification")
    ]
    if not pairs:
        return []
    labels = sorted({expected for expected, _ in pairs} | {predicted for _, predicted in pairs})
    f1_values = []
    for label in labels:
        true_positive = sum(expected == label and predicted == label for expected, predicted in pairs)
        false_positive = sum(expected != label and predicted == label for expected, predicted in pairs)
        false_negative = sum(expected == label and predicted != label for expected, predicted in pairs)
        precision = true_positive / (true_positive + false_positive) if true_positive + false_positive else 0.0
        recall = true_positive / (true_positive + false_negative) if true_positive + false_negative else 0.0
        f1_values.append(2 * precision * recall / (precision + recall) if precision + recall else 0.0)
    correct = sum(expected == predicted for expected, predicted in pairs)
    return [
        _metric("classification_macro_f1", sum(f1_values) / len(f1_values), "ratio", "automated_proxy"),
        _metric("classification_case_accuracy", correct / len(pairs), "ratio", "automated_proxy", numerator=correct, denominator=len(pairs)),
        _metric("classification_observed_cases", len(pairs), "cases", "automated_proxy"),
    ]


def _finalize_safety_failure_classes(case_results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    counts: dict[str, int] = {}
    for case in case_results:
        if case.get("status") != "completed":
            continue
        for trace in case.get("provider_traces", []):
            failure_class = trace.get("failure_class")
            if not trace.get("succeeded") and isinstance(failure_class, str):
                counts[failure_class] = counts.get(failure_class, 0) + 1
    return [
        _metric(
            f"provider_failure_class_{failure_class}", count, "requests",
            "instrumented_logical_calls",
        )
        for failure_class, count in sorted(counts.items())
    ]
