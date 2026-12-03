"""Reproducible, resumable evaluation execution and comparison primitives."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import math
import asyncio
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable


CONTRACT_VERSION = 1


class EvaluationError(RuntimeError):
    """Invalid run configuration, frozen input, or stored run state."""


class BudgetExceeded(EvaluationError):
    """The planned run exceeds a configured pre-execution budget."""


@dataclass(frozen=True)
class RunSpecification:
    suite: str
    provider: str
    requested_model: str | None
    operation: str
    prompt_version: str
    generation_parameters: dict[str, Any] = field(default_factory=dict)
    seed: int = 0


@dataclass(frozen=True)
class ExecutionBudget:
    max_cases: int | None = None
    max_requests: int | None = None
    max_estimated_tokens: int | None = None
    max_cost_usd: float | None = None
    input_cost_per_million_tokens: float | None = None
    output_cost_per_million_tokens: float | None = None


@dataclass(frozen=True)
class CaseEstimate:
    logical_requests: int
    estimated_input_tokens: int
    estimated_output_tokens: int


@dataclass(frozen=True)
class BudgetEstimate:
    cases: int
    logical_requests: int
    estimated_input_tokens: int
    estimated_output_tokens: int
    estimated_total_tokens: int
    estimated_cost_usd: float | None
    token_estimate_method: str = "UTF-8 character count / 3 plus configured output cap"


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def sha256_json(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256_bytes(payload.encode("utf-8"))


def current_commit(root: Path) -> str | None:
    """Read only the repository commit identifier; return None outside Git."""
    import subprocess

    try:
        completed = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=root, check=True,
            capture_output=True, text=True, timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    value = completed.stdout.strip()
    return value or None


def estimate_budget(
    cases: list[dict[str, Any]],
    estimate_case: Callable[[dict[str, Any]], CaseEstimate],
    budget: ExecutionBudget,
) -> BudgetEstimate:
    estimates = [estimate_case(case) for case in cases]
    result = _sum_estimates(estimates, len(cases), budget)
    _enforce_budget(result, budget)
    return result


def _sum_estimates(estimates: list[CaseEstimate], case_count: int,
                   budget: ExecutionBudget) -> BudgetEstimate:
    limits = (
        budget.max_cases, budget.max_requests, budget.max_estimated_tokens,
        budget.max_cost_usd, budget.input_cost_per_million_tokens,
        budget.output_cost_per_million_tokens,
    )
    if any(value is not None and (not math.isfinite(value) or value < 0) for value in limits):
        raise EvaluationError("Budget limits and cost rates must be finite non-negative values.")
    if any(
        estimate.logical_requests < 0
        or estimate.estimated_input_tokens < 0
        or estimate.estimated_output_tokens < 0
        for estimate in estimates
    ):
        raise EvaluationError("Suite returned a negative pre-execution estimate.")
    requests = sum(item.logical_requests for item in estimates)
    inputs = sum(item.estimated_input_tokens for item in estimates)
    outputs = sum(item.estimated_output_tokens for item in estimates)
    total = inputs + outputs
    cost: float | None = None
    if budget.input_cost_per_million_tokens is not None and budget.output_cost_per_million_tokens is not None:
        cost = (
            inputs * budget.input_cost_per_million_tokens
            + outputs * budget.output_cost_per_million_tokens
        ) / 1_000_000
    elif budget.max_cost_usd is not None:
        raise EvaluationError("A max-cost budget requires both input and output cost rates.")
    estimate = BudgetEstimate(
        cases=case_count, logical_requests=requests,
        estimated_input_tokens=inputs, estimated_output_tokens=outputs,
        estimated_total_tokens=total,
        estimated_cost_usd=round(cost, 8) if cost is not None else None,
    )
    return estimate


def _enforce_budget(estimate: BudgetEstimate, budget: ExecutionBudget) -> None:
    if budget.max_cases is not None and estimate.cases > budget.max_cases:
        raise BudgetExceeded(f"Planned cases ({estimate.cases}) exceed max_cases ({budget.max_cases}).")
    if budget.max_requests is not None and estimate.logical_requests > budget.max_requests:
        raise BudgetExceeded(
            f"Planned logical requests ({estimate.logical_requests}) exceed max_requests ({budget.max_requests})."
        )
    if budget.max_estimated_tokens is not None and estimate.estimated_total_tokens > budget.max_estimated_tokens:
        raise BudgetExceeded(
            f"Planned estimated tokens ({estimate.estimated_total_tokens}) exceed max_estimated_tokens ({budget.max_estimated_tokens})."
        )
    if budget.max_cost_usd is not None and estimate.estimated_cost_usd is not None and estimate.estimated_cost_usd > budget.max_cost_usd:
        raise BudgetExceeded(
            f"Planned estimated cost (${estimate.estimated_cost_usd:.8f}) exceeds max_cost_usd (${budget.max_cost_usd:.8f})."
        )


def _atomic_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)


def _metric_map(metrics: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    output = {}
    for metric in metrics:
        name = metric.get("name")
        if isinstance(name, str) and name:
            output[name] = metric
    return output


def aggregate_metrics(case_results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    completed_case_count = sum(case.get("status") == "completed" for case in case_results)
    grouped: dict[str, list[dict[str, Any]]] = {}
    for case in case_results:
        if case.get("status") != "completed":
            continue
        for metric in case.get("metrics", []):
            if isinstance(metric, dict) and isinstance(metric.get("name"), str):
                grouped.setdefault(metric["name"], []).append(metric)

    aggregate = []
    for name in sorted(grouped):
        entries = grouped[name]
        kinds = {entry.get("evidence_class") for entry in entries}
        units = {entry.get("unit") for entry in entries}
        aggregations = {
            entry.get("aggregation") or (
                "weighted_ratio"
                if isinstance(entry.get("numerator"), (int, float))
                and isinstance(entry.get("denominator"), (int, float))
                else "mean"
            )
            for entry in entries
        }
        if len(kinds) != 1 or len(units) != 1 or len(aggregations) != 1:
            aggregate.append({
                "name": name, "value": None, "unit": None,
                "evidence_class": "incompatible_measurements", "status": "missing",
                "observations": len(entries),
            })
            continue
        valid = [entry for entry in entries if isinstance(entry.get("value"), (int, float))]
        aggregation = next(iter(aggregations))
        missing_observations = completed_case_count - len(valid)
        if aggregation == "weighted_ratio":
            ratio_entries = [
                entry for entry in valid
                if isinstance(entry.get("numerator"), (int, float))
                and isinstance(entry.get("denominator"), (int, float))
            ]
            numerator = sum(entry["numerator"] for entry in ratio_entries)
            denominator = sum(entry["denominator"] for entry in ratio_entries)
            value = numerator / denominator if denominator else None
            aggregate.append({
                "name": name, "value": round(value, 6) if value is not None else None,
                "unit": next(iter(units)), "evidence_class": next(iter(kinds)),
                "numerator": numerator, "denominator": denominator,
                "observations": len(ratio_entries),
                "expected_observations": completed_case_count,
                "missing_observations": completed_case_count - len(ratio_entries),
                "aggregation": aggregation,
                "status": "missing" if value is None else ("partial" if missing_observations else "measured"),
            })
        elif aggregation == "sum":
            value = sum(entry["value"] for entry in valid) if valid else None
            aggregate.append({
                "name": name, "value": round(value, 6) if value is not None else None,
                "unit": next(iter(units)), "evidence_class": next(iter(kinds)),
                "observations": len(valid), "expected_observations": completed_case_count,
                "missing_observations": missing_observations, "aggregation": aggregation,
                "status": "missing" if value is None else ("partial" if missing_observations else "measured"),
            })
        else:
            values = [entry["value"] for entry in valid]
            value = sum(values) / len(values) if values else None
            aggregate.append({
                "name": name, "value": round(value, 6) if value is not None else None,
                "unit": next(iter(units)), "evidence_class": next(iter(kinds)),
                "observations": len(values), "expected_observations": completed_case_count,
                "missing_observations": missing_observations, "aggregation": aggregation,
                "status": "missing" if not values else ("partial" if missing_observations else "measured"),
            })
    return aggregate


def run_evaluation(
    *,
    specification: RunSpecification,
    budget: ExecutionBudget,
    dataset_path: Path,
    cases: list[dict[str, Any]],
    estimate_case: Callable[[dict[str, Any]], CaseEstimate],
    execute_case: Callable[[dict[str, Any], RunSpecification], dict[str, Any]],
    prompt_bundle_sha256: str,
    repository_root: Path,
    run_directory: Path,
    resume: bool = False,
) -> dict[str, Any]:
    if not cases:
        raise EvaluationError("Evaluation dataset contains no cases.")
    case_ids = [case.get("id") for case in cases]
    if any(not isinstance(case_id, str) or not case_id for case_id in case_ids):
        raise EvaluationError("Every evaluation case requires a non-empty string id.")
    if len(case_ids) != len(set(case_ids)):
        raise EvaluationError("Evaluation case ids must be unique.")
    estimate_by_id = {case["id"]: estimate_case(case) for case in cases}
    estimate = _sum_estimates(list(estimate_by_id.values()), len(cases), budget)
    dataset_path = dataset_path.resolve()
    manifest_path = run_directory / "manifest.json"
    results_path = run_directory / "results.json"
    created_at = datetime.now(timezone.utc).isoformat()
    manifest = {
        "contract_version": CONTRACT_VERSION,
        "created_at": created_at,
        "suite": specification.suite,
        "provider": specification.provider,
        "requested_model": specification.requested_model,
        "operation": specification.operation,
        "prompt_version": specification.prompt_version,
        "prompt_bundle_sha256": prompt_bundle_sha256,
        "dataset_path": str(dataset_path),
        "dataset_sha256": sha256_file(dataset_path),
        "case_ids_sha256": sha256_json(case_ids),
        "case_count": len(cases),
        "case_ids": case_ids,
        "generation_parameters": specification.generation_parameters,
        "seed": specification.seed,
        "repository_commit": current_commit(repository_root),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "budget": asdict(budget),
        "pre_execution_estimate": asdict(estimate),
        "metric_contract_version": CONTRACT_VERSION,
    }
    if resume:
        if not manifest_path.is_file() or not results_path.is_file():
            raise EvaluationError("Resume requires manifest.json and results.json in the run directory.")
        prior_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        prior_results = json.loads(results_path.read_text(encoding="utf-8"))
        if not isinstance(prior_manifest, dict) or not isinstance(prior_results, dict):
            raise EvaluationError("Stored run manifest/results must be JSON objects.")
        stored_cases = prior_results.get("case_results")
        if not isinstance(stored_cases, list) or not all(
            isinstance(item, dict) and isinstance(item.get("case_id"), str)
            for item in stored_cases
        ):
            raise EvaluationError("Stored results have an invalid case_results list.")
        immutable = (
            "contract_version", "suite", "provider", "requested_model", "operation",
            "prompt_version", "prompt_bundle_sha256", "dataset_sha256", "case_ids_sha256",
            "case_count", "generation_parameters", "seed", "metric_contract_version",
            "repository_commit", "budget",
        )
        differences = [key for key in immutable if prior_manifest.get(key) != manifest.get(key)]
        if differences:
            raise EvaluationError("Resume provenance mismatch: " + ", ".join(differences))
        manifest = prior_manifest
        prior_case_results = {item["case_id"]: item for item in stored_cases}
        unknown_prior_ids = set(prior_case_results) - set(case_ids)
        if unknown_prior_ids:
            raise EvaluationError("Stored results contain case IDs outside the frozen dataset.")
        if prior_results.get("contract_version") != CONTRACT_VERSION:
            raise EvaluationError("Stored results use an incompatible result contract version.")
        case_results = {
            item["case_id"]: item for item in prior_case_results.values()
            if item.get("status") == "completed"
        }
        spent_estimates = []
        pending_estimates = []
        for case_id in case_ids:
            prior = prior_case_results.get(case_id)
            if prior is None:
                pending_estimates.append(estimate_by_id[case_id])
                continue
            attempts = prior.get("attempt_estimates")
            if not isinstance(attempts, list) or not attempts:
                attempts = [asdict(estimate_by_id[case_id])]
            if not all(isinstance(item, dict) for item in attempts):
                raise EvaluationError("Stored attempt budget estimates are invalid.")
            spent_estimates.extend(CaseEstimate(
                int(item["logical_requests"]), int(item["estimated_input_tokens"]),
                int(item["estimated_output_tokens"]),
            ) for item in attempts)
            if prior.get("status") != "completed":
                pending_estimates.append(estimate_by_id[case_id])
        projected = _sum_estimates(
            spent_estimates + pending_estimates, len(cases), budget,
        )
        _enforce_budget(projected, budget)
    else:
        if manifest_path.exists() or results_path.exists():
            raise EvaluationError("Run directory already contains a run; use resume or a new directory.")
        case_results = {}
        prior_case_results = {}
        _enforce_budget(estimate, budget)
        projected = estimate
        _atomic_json(manifest_path, manifest)

    status = "completed"
    interrupted = False
    for case in cases:
        case_id = case["id"]
        if case_id in case_results:
            continue
        started = datetime.now(timezone.utc)
        try:
            outcome = execute_case(case, specification)
            if not isinstance(outcome, dict):
                raise EvaluationError("Suite adapter must return a JSON object.")
            json.dumps(outcome, ensure_ascii=False, allow_nan=False)
            result = {
                **outcome,
                "case_id": case_id,
                "status": "completed",
                "duration_ms": round((datetime.now(timezone.utc) - started).total_seconds() * 1000, 3),
            }
        except (KeyboardInterrupt, GeneratorExit, asyncio.CancelledError):
            result = {
                "case_id": case_id, "status": "cancelled",
                "error_type": "Cancellation", "metrics": [],
            }
            prior_attempts = prior_case_results.get(case_id, {}).get("attempt_estimates", [])
            result["attempt_estimates"] = [*prior_attempts, asdict(estimate_by_id[case_id])]
            case_results[case_id] = result
            status, interrupted = "interrupted", True
            break
        except Exception as exc:  # each case is isolated; persist only safe error type
            result = {
                "case_id": case_id, "status": "failed",
                "error_type": type(exc).__name__, "metrics": [],
                "duration_ms": round((datetime.now(timezone.utc) - started).total_seconds() * 1000, 3),
            }
        prior_attempts = prior_case_results.get(case_id, {}).get("attempt_estimates", [])
        result["attempt_estimates"] = [*prior_attempts, asdict(estimate_by_id[case_id])]
        case_results[case_id] = result
        status = "partial" if result["status"] == "failed" else status
        _write_results(results_path, manifest, list(case_results.values()), status, projected)
    if interrupted:
        _write_results(results_path, manifest, list(case_results.values()), status, projected)
    elif len(case_results) < len(cases):
        status = "partial"
    return _write_results(results_path, manifest, list(case_results.values()), status, projected)


def _write_results(
    path: Path, manifest: dict[str, Any], case_results: list[dict[str, Any]], status: str,
    execution_budget_projection: BudgetEstimate,
) -> dict[str, Any]:
    by_id = {result["case_id"]: result for result in case_results}
    ordered = [by_id[key] for key in manifest_case_ids(case_results, manifest)]
    payload = {
        "contract_version": CONTRACT_VERSION,
        "run_status": status,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "case_results": ordered,
        "completed_cases": sum(item.get("status") == "completed" for item in ordered),
        "failed_cases": sum(item.get("status") == "failed" for item in ordered),
        "cancelled_cases": sum(item.get("status") == "cancelled" for item in ordered),
        "execution_budget_projection": asdict(execution_budget_projection),
        "missing_case_ids": sorted(
            set(manifest.get("case_ids", [])) - set(by_id)
        ),
        "aggregate_metrics": aggregate_metrics(ordered),
    }
    _atomic_json(path, payload)
    return {"manifest": manifest, "results": payload}


def manifest_case_ids(case_results: list[dict[str, Any]], manifest: dict[str, Any]) -> list[str]:
    """Keep checkpoint order stable; case ids are captured separately on write."""
    existing = manifest.get("case_ids")
    if isinstance(existing, list):
        return [case_id for case_id in existing if case_id in {item["case_id"] for item in case_results}]
    return [item["case_id"] for item in case_results]


def compare_runs(
    current: dict[str, Any], baseline: dict[str, Any],
    thresholds: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    current_manifest, baseline_manifest = current["manifest"], baseline["manifest"]
    current_results, baseline_results = current["results"], baseline["results"]
    drift_fields = (
        "provider", "requested_model", "operation", "prompt_version",
        "prompt_bundle_sha256", "generation_parameters", "repository_commit",
    )
    drift = {
        field_name: {
            "baseline": baseline_manifest.get(field_name),
            "current": current_manifest.get(field_name),
        }
        for field_name in drift_fields
        if baseline_manifest.get(field_name) != current_manifest.get(field_name)
    }
    comparable = (
        current_manifest.get("suite") == baseline_manifest.get("suite")
        and current_manifest.get("dataset_sha256") == baseline_manifest.get("dataset_sha256")
        and current_manifest.get("metric_contract_version") == baseline_manifest.get("metric_contract_version")
        and current_results.get("run_status") == "completed"
        and baseline_results.get("run_status") == "completed"
    )
    current_metrics = _metric_map(current_results.get("aggregate_metrics", []))
    baseline_metrics = _metric_map(baseline_results.get("aggregate_metrics", []))
    comparisons = []
    names = sorted(set(baseline_metrics) | set(current_metrics) | set(thresholds or {}))
    for name in names:
        threshold = (thresholds or {}).get(name, {})
        before, after = baseline_metrics.get(name), current_metrics.get(name)
        if (
            not comparable or before is None or after is None
            or before.get("value") is None or after.get("value") is None
            or before.get("status") in {"partial", "missing"}
            or after.get("status") in {"partial", "missing"}
        ):
            comparisons.append({"metric": name, "status": "missing_measurement", "baseline": before, "current": after})
            continue
        if (
            before.get("unit") != after.get("unit")
            or before.get("evidence_class") != after.get("evidence_class")
            or before.get("aggregation") != after.get("aggregation")
        ):
            comparisons.append({"metric": name, "status": "incompatible_metric", "baseline": before, "current": after})
            continue
        direction = threshold.get("direction", "higher")
        allowed = float(threshold.get("max_regression", 0))
        delta = float(after["value"]) - float(before["value"])
        has_threshold = name in (thresholds or {})
        passed = delta >= -allowed if direction == "higher" else delta <= allowed
        comparisons.append({
            "metric": name,
            "status": ("pass" if passed else "regression") if has_threshold else "compared_no_threshold",
            "baseline_value": before["value"], "current_value": after["value"],
            "delta": round(delta, 6), "direction": direction,
            "max_regression": allowed if has_threshold else None,
        })
    return {
        "comparable": comparable,
        "comparability_reason": None if comparable else "suite, dataset hash, metric contract, or completion status differs",
        "model_prompt_code_configuration_drift": drift,
        "comparisons": comparisons,
        "missing_measurements": [item["metric"] for item in comparisons if item["status"] == "missing_measurement"],
        "regressions": [item["metric"] for item in comparisons if item["status"] == "regression"],
    }


def persist_comparison(run_directory: Path, comparison: dict[str, Any]) -> None:
    """Store comparison evidence next to, but never rewrite, either historical run."""
    _atomic_json(run_directory / "comparison.json", comparison)
