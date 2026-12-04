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


class RequestGate:
    """Count logical provider requests at the execution boundary.

    Preflight estimates are deliberately separate from this observed counter.
    A run can be cheaper or more expensive than its estimate; the gate stops a
    live adapter before it issues a request beyond ``max_requests``.
    """

    def __init__(self) -> None:
        self.limit: int | None = None
        self.used = 0
        self.estimated = 0
        self._case_start = 0

    def configure(self, limit: int | None, *, used: int = 0, estimated: int = 0) -> None:
        if limit is not None and (not isinstance(limit, int) or limit < 0):
            raise EvaluationError("max_requests must be a non-negative integer.")
        if used < 0:
            raise EvaluationError("Observed request prior cannot be negative.")
        self.limit = limit
        self.used = int(used)
        self.estimated = int(estimated)

    def start_case(self) -> None:
        self._case_start = self.used

    def begin(self) -> None:
        """Consume one logical request or raise before the provider call."""
        if self.limit is not None and self.used >= self.limit:
            raise BudgetExceeded(
                f"Observed logical requests ({self.used}) would exceed max_requests ({self.limit})."
            )
        self.used += 1

    def observe_case(self, count: int) -> None:
        """Merge an adapter-reported count without double-counting gated calls."""
        if count < 0:
            raise EvaluationError("Observed logical request count cannot be negative.")
        self.used = max(self.used, self._case_start + int(count))

    @property
    def exceeded(self) -> bool:
        return self.limit is not None and self.used > self.limit

    def ledger(self) -> dict[str, Any]:
        return {
            "max_requests": self.limit,
            "observed_logical_requests": self.used,
            "preflight_estimated_requests": self.estimated,
            "enforcement": "provider_call_boundary_and_post_case_observation",
            "billing_guarantee": False,
            "note": (
                "Observed logical calls are enforced; provider/SDK-internal retries, "
                "billing, and exact tokenizer usage may remain unknown."
            ),
        }


@dataclass(frozen=True)
class RunSpecification:
    suite: str
    provider: str
    requested_model: str | None
    operation: str
    prompt_version: str
    generation_parameters: dict[str, Any] = field(default_factory=dict)
    seed: int = 0
    evaluator_version: str = "1"
    runtime_configuration: dict[str, Any] = field(default_factory=dict)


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


def repository_dirty(root: Path) -> bool | None:
    """Return clean/dirty state without exposing paths or diff content."""
    import subprocess

    try:
        completed = subprocess.run(
            ["git", "status", "--porcelain"], cwd=root, check=True,
            capture_output=True, text=True, timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return bool(completed.stdout.strip())


def prompt_file_hashes(paths: list[Path], root: Path) -> dict[str, str]:
    """Hash selected prompt-owning files with repository-relative names."""
    result: dict[str, str] = {}
    for path in paths:
        resolved = path.resolve()
        try:
            name = resolved.relative_to(root.resolve()).as_posix()
        except ValueError:
            name = resolved.name
        result[name] = sha256_file(resolved)
    return result


def _percentile(sorted_values: list[float], fraction: float) -> float:
    if not sorted_values:
        raise ValueError("Cannot compute a percentile of an empty sequence.")
    if len(sorted_values) == 1:
        return sorted_values[0]
    position = (len(sorted_values) - 1) * fraction
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return sorted_values[lower]
    return sorted_values[lower] + (sorted_values[upper] - sorted_values[lower]) * (position - lower)


def _model_identity_summary(case_results: list[dict[str, Any]]) -> dict[str, Any]:
    requested: dict[str, int] = {}
    served: dict[str, int] = {}
    unknown_served_cases = 0
    completed = 0
    for case in case_results:
        if case.get("status") != "completed":
            continue
        completed += 1
        for model in case.get("requested_models") or []:
            if isinstance(model, str) and model:
                requested[model] = requested.get(model, 0) + 1
        case_served = [model for model in (case.get("served_models") or []) if isinstance(model, str) and model]
        for model in case_served:
            served[model] = served.get(model, 0) + 1
        if not case_served and case.get("observed_logical_requests"):
            unknown_served_cases += 1
    served_set = set(served)
    if not completed:
        status = "missing"
    elif not served_set:
        status = "unknown"
    elif len(served_set) == 1:
        status = "known_single"
    else:
        status = "mixed"
    return {
        "requested_counts": dict(sorted(requested.items())),
        "served_counts": dict(sorted(served.items())),
        "served_identity_status": status,
        "unknown_served_cases": unknown_served_cases,
        "completed_cases": completed,
    }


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
        valid = [
            entry for entry in entries
            if entry.get("status") != "missing"
            and isinstance(entry.get("value"), (int, float))
        ]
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
            ratio_missing = completed_case_count - len(ratio_entries)
            aggregate.append({
                "name": name, "value": round(value, 6) if value is not None else None,
                "unit": next(iter(units)), "evidence_class": next(iter(kinds)),
                "numerator": numerator, "denominator": denominator,
                "observations": len(ratio_entries),
                "expected_observations": completed_case_count,
                "missing_observations": ratio_missing,
                "aggregation": aggregation,
                "status": "missing" if value is None else ("partial" if ratio_missing else "measured"),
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
            values = [float(entry["value"]) for entry in valid]
            value = sum(values) / len(values) if values else None
            entry = {
                "name": name, "value": round(value, 6) if value is not None else None,
                "unit": next(iter(units)), "evidence_class": next(iter(kinds)),
                "observations": len(values), "expected_observations": completed_case_count,
                "missing_observations": missing_observations, "aggregation": aggregation,
                "status": "missing" if not values else ("partial" if missing_observations else "measured"),
            }
            if values and next(iter(units)) == "ms":
                ordered = sorted(values)
                entry["distribution"] = {
                    "p50": round(_percentile(ordered, 0.50), 3),
                    "p95": round(_percentile(ordered, 0.95), 3),
                    "max": round(ordered[-1], 3),
                }
            aggregate.append(entry)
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
    prompt_hashes: dict[str, str] | None = None,
    request_gate: RequestGate | None = None,
    finalize_case_results: Callable[[list[dict[str, Any]]], list[dict[str, Any]]] | None = None,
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
    gate = request_gate or RequestGate()
    manifest = {
        "contract_version": CONTRACT_VERSION,
        "created_at": created_at,
        "suite": specification.suite,
        "provider": specification.provider,
        "requested_model": specification.requested_model,
        "operation": specification.operation,
        "prompt_version": specification.prompt_version,
        "prompt_bundle_sha256": prompt_bundle_sha256,
        "prompt_file_hashes": dict(sorted((prompt_hashes or {}).items())),
        "evaluator_version": specification.evaluator_version,
        "runtime_configuration": specification.runtime_configuration,
        "dataset_path": str(dataset_path),
        "dataset_sha256": sha256_file(dataset_path),
        "case_ids_sha256": sha256_json(case_ids),
        "case_count": len(cases),
        "case_ids": case_ids,
        "generation_parameters": specification.generation_parameters,
        "seed": specification.seed,
        "repository_commit": current_commit(repository_root),
        "repository_dirty": repository_dirty(repository_root),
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
            "prompt_version", "prompt_bundle_sha256", "prompt_file_hashes",
            "evaluator_version", "runtime_configuration", "dataset_sha256",
            "case_ids_sha256", "case_count", "generation_parameters", "seed",
            "metric_contract_version", "repository_commit", "budget",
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
        prior_observed_requests = 0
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
            observed = prior.get("observed_logical_requests")
            if isinstance(observed, int) and observed >= 0:
                prior_observed_requests += observed
            else:
                prior_observed_requests += sum(int(item["logical_requests"]) for item in attempts)
            if prior.get("status") != "completed":
                pending_estimates.append(estimate_by_id[case_id])
        projected = _sum_estimates(
            spent_estimates + pending_estimates, len(cases), budget,
        )
        _enforce_budget(projected, budget)
        gate.configure(
            budget.max_requests, used=prior_observed_requests,
            estimated=projected.logical_requests,
        )
    else:
        if manifest_path.exists() or results_path.exists():
            raise EvaluationError("Run directory already contains a run; use resume or a new directory.")
        case_results = {}
        prior_case_results = {}
        _enforce_budget(estimate, budget)
        projected = estimate
        gate.configure(
            budget.max_requests, used=0, estimated=projected.logical_requests,
        )
        _atomic_json(manifest_path, manifest)

    status = "completed"
    interrupted = False
    budget_stopped = False
    for case in cases:
        case_id = case["id"]
        if case_id in case_results:
            continue
        prior_attempts = prior_case_results.get(case_id, {}).get("attempt_estimates", [])
        started_attempts = [*prior_attempts, asdict(estimate_by_id[case_id])]
        gate.start_case()
        started = datetime.now(timezone.utc)
        case_results[case_id] = {
            "case_id": case_id,
            "status": "started",
            "started_at": started.isoformat(),
            "metrics": [],
            "attempt_estimates": started_attempts,
        }
        _write_results(
            results_path, manifest, list(case_results.values()), "running", projected,
            gate, finalize_case_results,
        )
        try:
            outcome = execute_case(case, specification)
            if not isinstance(outcome, dict):
                raise EvaluationError("Suite adapter must return a JSON object.")
            json.dumps(outcome, ensure_ascii=False, allow_nan=False)
            observed = outcome.get("observed_logical_requests")
            if isinstance(observed, int):
                gate.observe_case(observed)
            result = {
                **outcome,
                "case_id": case_id,
                "status": "completed",
                "attempt_estimates": started_attempts,
                "duration_ms": round((datetime.now(timezone.utc) - started).total_seconds() * 1000, 3),
            }
        except (KeyboardInterrupt, GeneratorExit, asyncio.CancelledError):
            result = {
                "case_id": case_id, "status": "cancelled",
                "error_type": "Cancellation", "metrics": [],
                "attempt_estimates": started_attempts,
            }
            case_results[case_id] = result
            status, interrupted = "interrupted", True
            break
        except BudgetExceeded as exc:  # boundary budget stop is a run outcome, not a case defect
            result = {
                "case_id": case_id, "status": "failed",
                "error_type": type(exc).__name__, "metrics": [],
                "attempt_estimates": started_attempts,
                "duration_ms": round((datetime.now(timezone.utc) - started).total_seconds() * 1000, 3),
            }
            case_results[case_id] = result
            status, budget_stopped = "budget_exceeded", True
            break
        except Exception as exc:  # each case is isolated; persist only safe error type
            result = {
                "case_id": case_id, "status": "failed",
                "error_type": type(exc).__name__, "metrics": [],
                "attempt_estimates": started_attempts,
                "duration_ms": round((datetime.now(timezone.utc) - started).total_seconds() * 1000, 3),
            }
        case_results[case_id] = result
        status = "partial" if result["status"] == "failed" else status
        _write_results(
            results_path, manifest, list(case_results.values()), status, projected,
            gate, finalize_case_results,
        )
        if gate.exceeded:
            # An adapter that bypassed the boundary gate may report more calls
            # than the configured limit. Stop before starting another case.
            status, budget_stopped = "budget_exceeded", True
            break
    if interrupted or budget_stopped:
        _write_results(
            results_path, manifest, list(case_results.values()), status, projected,
            gate, finalize_case_results,
        )
    elif len(case_results) < len(cases):
        status = "partial"
    return _write_results(
        results_path, manifest, list(case_results.values()), status, projected,
        gate, finalize_case_results,
    )


def _write_results(
    path: Path, manifest: dict[str, Any], case_results: list[dict[str, Any]], status: str,
    execution_budget_projection: BudgetEstimate,
    request_gate: RequestGate | None = None,
    finalize_case_results: Callable[[list[dict[str, Any]]], list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    by_id = {result["case_id"]: result for result in case_results}
    ordered = [by_id[key] for key in manifest_case_ids(case_results, manifest)]
    aggregate = aggregate_metrics(ordered)
    if finalize_case_results is not None:
        extra = finalize_case_results(ordered)
        if not isinstance(extra, list) or not all(isinstance(item, dict) for item in extra):
            raise EvaluationError("Suite finalizer must return a list of metric objects.")
        aggregate.extend(extra)
    payload = {
        "contract_version": CONTRACT_VERSION,
        "run_status": status,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "case_results": ordered,
        "completed_cases": sum(item.get("status") == "completed" for item in ordered),
        "failed_cases": sum(item.get("status") == "failed" for item in ordered),
        "cancelled_cases": sum(item.get("status") == "cancelled" for item in ordered),
        "started_cases": sum(item.get("status") == "started" for item in ordered),
        "execution_budget_projection": asdict(execution_budget_projection),
        "request_ledger": request_gate.ledger() if request_gate is not None else None,
        "model_identities": _model_identity_summary(ordered),
        "missing_case_ids": sorted(
            set(manifest.get("case_ids", [])) - set(by_id)
        ),
        "aggregate_metrics": aggregate,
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
        "prompt_bundle_sha256", "prompt_file_hashes", "evaluator_version",
        "runtime_configuration", "generation_parameters", "repository_commit",
        "repository_dirty",
    )
    drift = {
        field_name: {
            "baseline": baseline_manifest.get(field_name),
            "current": current_manifest.get(field_name),
        }
        for field_name in drift_fields
        if baseline_manifest.get(field_name) != current_manifest.get(field_name)
    }
    baseline_models = baseline_results.get("model_identities") or {}
    current_models = current_results.get("model_identities") or {}
    model_identity_drift = (
        {
            "baseline": baseline_models,
            "current": current_models,
        }
        if baseline_models != current_models
        else {}
    )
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
        "model_identity_drift": model_identity_drift,
        "comparisons": comparisons,
        "missing_measurements": [item["metric"] for item in comparisons if item["status"] == "missing_measurement"],
        "regressions": [item["metric"] for item in comparisons if item["status"] == "regression"],
    }


def persist_comparison(run_directory: Path, comparison: dict[str, Any]) -> None:
    """Store comparison evidence next to, but never rewrite, either historical run."""
    _atomic_json(run_directory / "comparison.json", comparison)
