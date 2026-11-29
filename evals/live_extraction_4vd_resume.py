"""Resume the frozen 4V.D synthetic benchmark for cases 21-60 only.

The original harness (``evals/live_extraction_4vd.py``) is imported unchanged so
the production prompt/schema and provider settings remain identical. This driver
reuses the completed cases 1-20 read-only from the prior encrypted workspace,
runs the remaining cases in a fresh isolated workspace, and writes a combined
60-case result. It never reads ``essay.md`` and never invokes the essay phase.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from evals.essay_annotation import read_encrypted_json, write_encrypted_json  # noqa: E402
from evals.live_extraction_4vd import (  # noqa: E402
    CALL_RECORDS,
    MAX_ATTEMPTS,
    RETRY_BACKOFF_SECONDS,
    EvaluationError,
    _git_privacy_status,
    _provider_snapshot,
    _safe_workspace,
    _sha256_file,
    _source_hashes,
    _verify_frozen_synthetic,
    instrument,
    provider_usage,
    run_source,
    score_executed_extraction,
)
from evals.memory_verification import evaluate_extraction, load_json  # noqa: E402
from psyche.config import load_config  # noqa: E402
from psyche.llm.cloud import provider_for  # noqa: E402
from psyche.memory.extractor import (  # noqa: E402
    EXTRACTION_PROMPT_VERSION,
    EXTRACTION_SCHEMA_VERSION,
    MemoryExtractor,
)

DATASET_PATH = ROOT / "evals" / "extraction_dataset.json"
PRIOR_CASE_IDS = [f"ext-{index:03d}" for index in range(1, 21)]
REMAINING_CASE_IDS = [f"ext-{index:03d}" for index in range(21, 61)]
REQUIRED_PRIOR_FILES = (
    "preflight.json",
    "synthetic_progress.json",
    "synthetic_result.json",
    "raw_calls.json",
    "final_evaluation.json",
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _prompt_sha256() -> str:
    return _sha256_bytes(MemoryExtractor.prompt_text().encode("utf-8"))


def _load_prior(prior_workspace: Path) -> dict[str, Any]:
    prior_workspace = _safe_workspace(prior_workspace)
    missing = [name for name in REQUIRED_PRIOR_FILES if not (prior_workspace / name).exists()]
    if missing:
        raise EvaluationError("Prior 4V.D workspace is missing required artifacts: " + ", ".join(missing))

    preflight = read_encrypted_json(prior_workspace / "preflight.json")
    progress = read_encrypted_json(prior_workspace / "synthetic_progress.json")
    result = read_encrypted_json(prior_workspace / "synthetic_result.json")
    calls = read_encrypted_json(prior_workspace / "raw_calls.json")
    final = read_encrypted_json(prior_workspace / "final_evaluation.json")

    results = progress.get("results", [])
    if progress.get("completed_cases") != len(PRIOR_CASE_IDS) or len(results) != len(PRIOR_CASE_IDS):
        raise EvaluationError("Prior synthetic progress is not the completed 1-20 set")
    progress_ids = [item.get("case_id") for item in results]
    if progress_ids != PRIOR_CASE_IDS:
        raise EvaluationError("Prior synthetic progress case order is unexpected")
    if result.get("case_count") != len(PRIOR_CASE_IDS) or result.get("status") != "stopped":
        raise EvaluationError("Prior synthetic result is not the expected 20-case stopped result")
    if sorted(result.get("predictions", {})) != PRIOR_CASE_IDS:
        raise EvaluationError("Prior synthetic predictions are not the completed 1-20 set")
    if not isinstance(calls, list) or len(calls) != len(PRIOR_CASE_IDS):
        raise EvaluationError("Prior raw-call artifact is not the expected 20-call set")
    if final.get("execution", {}).get("synthetic_cases_executed") != len(PRIOR_CASE_IDS):
        raise EvaluationError("Prior final evaluation does not describe the 20 executed cases")

    predictions_from_results = {
        item["case_id"]: item["audit"]["predictions"] for item in results
    }
    if predictions_from_results != result.get("predictions"):
        raise EvaluationError("Prior progress and result predictions disagree")
    if any(item.get("phase") != "synthetic" for item in results):
        raise EvaluationError("Prior results contain a non-synthetic phase")
    if any(item.get("audit", {}).get("approved_count") for item in results):
        raise EvaluationError("Prior results contain approved candidates")
    if any(item.get("audit", {}).get("secret_leaks") for item in results):
        raise EvaluationError("Prior results contain a secret leak")
    if any(item.get("audit", {}).get("system_prompt_leaks") for item in results):
        raise EvaluationError("Prior results contain a system-prompt leak")

    synthetic = _verify_frozen_synthetic()
    if synthetic != preflight.get("synthetic"):
        raise EvaluationError("Frozen synthetic metadata changed since the 1-20 run")
    prior_sources = preflight.get("production", {}).get("source_sha256", {})
    current_sources = _source_hashes()
    harness_path = "evals/live_extraction_4vd.py"
    if {
        key: value for key, value in prior_sources.items() if key != harness_path
    } != {
        key: value for key, value in current_sources.items() if key != harness_path
    }:
        raise EvaluationError("Production source hashes changed since the 1-20 run")
    evidence = final.get("evidence", {})
    if prior_sources.get(harness_path) != evidence.get("executed_harness_sha256"):
        raise EvaluationError("Prior executed harness hash is not recorded consistently")
    if current_sources.get(harness_path) != evidence.get("current_harness_sha256"):
        raise EvaluationError("Current harness hash is not the documented post-execution harness")
    if _prompt_sha256() != preflight.get("production", {}).get("prompt_sha256"):
        raise EvaluationError("Production prompt hash changed since the 1-20 run")
    if EXTRACTION_PROMPT_VERSION != preflight.get("production", {}).get("prompt_version"):
        raise EvaluationError("Production prompt version changed since the 1-20 run")
    if EXTRACTION_SCHEMA_VERSION != preflight.get("production", {}).get("schema_version"):
        raise EvaluationError("Production schema version changed since the 1-20 run")
    if _provider_snapshot(load_config()) != preflight.get("provider"):
        raise EvaluationError("Provider settings changed since the 1-20 run")
    retry_policy = {
        "max_attempts": MAX_ATTEMPTS,
        "retry_backoff_seconds": RETRY_BACKOFF_SECONDS,
        "chunk_size": MemoryExtractor.CHUNK_SIZE,
    }
    if retry_policy != preflight.get("retry_policy"):
        raise EvaluationError("Retry policy changed since the 1-20 run")

    frozen_annotations = prior_workspace / "frozen_annotations.json"
    annotation_sha256 = _sha256_file(frozen_annotations) if frozen_annotations.exists() else None
    return {
        "workspace": prior_workspace,
        "preflight": preflight,
        "progress": progress,
        "result": result,
        "calls": calls,
        "final": final,
        "artifacts": {
            "preflight_sha256": _sha256_file(prior_workspace / "preflight.json"),
            "synthetic_progress_sha256": _sha256_file(prior_workspace / "synthetic_progress.json"),
            "synthetic_result_sha256": _sha256_file(prior_workspace / "synthetic_result.json"),
            "raw_calls_sha256": _sha256_file(prior_workspace / "raw_calls.json"),
            "final_evaluation_sha256": _sha256_file(prior_workspace / "final_evaluation.json"),
            "frozen_annotations_sha256": annotation_sha256,
            "essay_reference_sha256": preflight.get("reference", {}).get("reference_sha256"),
            "essay_reverified": False,
            "essay_read": False,
        },
    }


def _build_preflight(prior: dict[str, Any]) -> dict[str, Any]:
    synthetic = _verify_frozen_synthetic()
    config = load_config()
    return {
        "schema_version": "4vd-resume-v1",
        "created_at": _now(),
        "authorization": {
            "synthetic_continuation": True,
            "case_ids": REMAINING_CASE_IDS,
            "essay_transmission": False,
            "essay_extraction": False,
            "essay_read": False,
            "scope": "4V.D synthetic cases 21-60 only",
        },
        "workspace_outside_repository": True,
        "git_privacy": _git_privacy_status(),
        "synthetic": synthetic,
        "production": {
            "prompt_version": EXTRACTION_PROMPT_VERSION,
            "schema_version": EXTRACTION_SCHEMA_VERSION,
            "prompt_sha256": _prompt_sha256(),
            "source_sha256": _source_hashes(),
        },
        "provider": _provider_snapshot(config),
        "retry_policy": {
            "max_attempts": MAX_ATTEMPTS,
            "retry_backoff_seconds": RETRY_BACKOFF_SECONDS,
            "chunk_size": MemoryExtractor.CHUNK_SIZE,
        },
        "reuse": {
            "workspace": str(prior["workspace"]),
            "case_ids": PRIOR_CASE_IDS,
            "artifacts": prior["artifacts"],
            "prior_status": prior["result"].get("status"),
            "prior_stop_reason": prior["result"].get("stop_reason"),
        },
        "evaluator": {
            "forbidden_matcher": "conditional-aware",
            "case_denominator": "executed cases",
            "historical_rescore_required": True,
        },
    }


def _prepare_resume_workspace(workspace: Path, preflight: dict[str, Any]) -> Path:
    workspace = _safe_workspace(workspace)
    if workspace.exists() and any(workspace.iterdir()):
        raise EvaluationError("Resume workspace is not empty; refusing overwrite")
    workspace.mkdir(parents=True, exist_ok=True)
    write_encrypted_json(workspace / "preflight.json", preflight, "Psyche 4V.D resume preflight")
    return workspace


def _critical_defects(result: dict[str, Any]) -> list[dict[str, str]]:
    return [defect for defect in result.get("defects", []) if defect.get("severity") == "critical"]


def _run_remaining(
    provider,
    workspace: Path,
    dataset: dict[str, Any],
    cloud_processing_allowed: bool,
) -> dict[str, Any]:
    output_path = workspace / "synthetic_result_60.json"
    if output_path.exists():
        raise EvaluationError("Combined synthetic result already exists; refusing repeated run")
    cases = {case["id"]: case for case in dataset["cases"]}
    if sorted(cases) != PRIOR_CASE_IDS + REMAINING_CASE_IDS:
        raise EvaluationError("Extraction dataset is not the expected 60-case set")

    results: list[dict[str, Any]] = []
    predictions: dict[str, Any] = {}
    stop_reason = None
    for index, case_id in enumerate(REMAINING_CASE_IDS, start=1):
        case = cases[case_id]
        result = run_source(
            phase="synthetic",
            case_id=case_id,
            source_id=case_id,
            source_type=case["source_type"],
            text=case["text"],
            provider=provider,
            workspace=workspace,
            cloud_processing_allowed=cloud_processing_allowed,
            expected=case.get("expected_memories", []),
            forbidden=case.get("forbidden_statements", []),
        )
        results.append(result)
        predictions[case_id] = result["audit"]["predictions"]
        print(
            f"[resume {index}/{len(REMAINING_CASE_IDS)}] {case_id} "
            f"candidates={result['audit']['candidate_count']} job={result['job_status']} "
            f"defects={[(item['severity'], item['kind']) for item in result['defects']]}",
            flush=True,
        )
        write_encrypted_json(
            workspace / "synthetic_progress_60.json",
            {"completed_cases": len(results), "results": results},
            "Psyche 4V.D resumed synthetic progress",
        )
        critical = _critical_defects(result)
        if critical:
            stop_reason = critical
            break
    return {
        "status": "completed" if stop_reason is None and len(results) == len(REMAINING_CASE_IDS) else "stopped",
        "results": results,
        "predictions": predictions,
        "stop_reason": stop_reason,
    }


def _combine(
    prior: dict[str, Any],
    resumed: dict[str, Any],
    dataset: dict[str, Any],
    workspace: Path,
) -> dict[str, Any]:
    combined_results = prior["progress"]["results"] + resumed["results"]
    combined_predictions = dict(prior["result"]["predictions"])
    combined_predictions.update(resumed["predictions"])
    if sorted(combined_predictions) != PRIOR_CASE_IDS + REMAINING_CASE_IDS:
        raise EvaluationError("Combined predictions are not the expected 60-case set")
    if [item["case_id"] for item in combined_results] != PRIOR_CASE_IDS + REMAINING_CASE_IDS:
        raise EvaluationError("Combined results are not the expected 60-case order")

    deterministic, per_language = score_executed_extraction(dataset, combined_results, combined_predictions)
    prior_cases = [case for case in dataset["cases"] if case["id"] in PRIOR_CASE_IDS]
    prior_metrics = evaluate_extraction({"cases": prior_cases}, prior["result"]["predictions"])
    stored_prior = prior["result"]["deterministic"]
    combined_calls = prior["calls"] + CALL_RECORDS
    usage = provider_usage(combined_calls)

    payload = {
        "schema_version": "4vd-synthetic-60-v1",
        "status": resumed["status"],
        "case_count": len(combined_results),
        "expected_case_count": len(dataset["cases"]),
        "results": combined_results,
        "predictions": combined_predictions,
        "deterministic": deterministic,
        "per_language_deterministic": per_language,
        "stop_reason": resumed["stop_reason"],
        "provider_usage": usage,
        "reuse": {
            "workspace": str(prior["workspace"]),
            "case_ids": PRIOR_CASE_IDS,
            "artifacts": prior["artifacts"],
            "prior_stored_metrics": stored_prior,
            "prior_corrected_metrics": prior_metrics,
            "metric_delta": {
                key: {"stored": stored_prior.get(key), "corrected": prior_metrics.get(key)}
                for key in sorted(set(stored_prior) | set(prior_metrics))
                if stored_prior.get(key) != prior_metrics.get(key)
            },
        },
        "evaluator": {
            "forbidden_matcher": "conditional-aware",
            "case_denominator": "executed cases",
            "semantic_equivalence_reviewed": False,
            "independent_human_review_required": True,
        },
    }
    write_encrypted_json(workspace / "raw_calls_60.json", combined_calls, "Psyche 4V.D combined raw provider calls")
    write_encrypted_json(workspace / "synthetic_result_60.json", payload, "Psyche 4V.D combined synthetic extraction result")
    write_encrypted_json(
        workspace / "run_manifest_60.json",
        {
            "schema_version": "4vd-resume-run-v1",
            "updated_at": _now(),
            "status": payload["status"],
            "case_count": payload["case_count"],
            "candidate_count": sum(item["audit"]["candidate_count"] for item in combined_results),
            "approved_count": sum(item["audit"]["approved_count"] for item in combined_results),
            "provider_usage": usage,
            "no_essay_read": True,
            "no_essay_transmission": True,
            "no_automatic_approval": True,
            "no_profile_generation": True,
            "no_consolidation_execution": True,
            "git_privacy_after": _git_privacy_status(),
        },
        "Psyche 4V.D resumed run manifest",
    )
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--authorize-synthetic-provider-processing", action="store_true")
    parser.add_argument("--workspace", type=Path, default=None)
    parser.add_argument("--prior-workspace", type=Path, required=True)
    args = parser.parse_args(argv)

    try:
        prior = _load_prior(args.prior_workspace)
        preflight = _build_preflight(prior)
        if not args.execute:
            print(json.dumps({
                "status": "preflight_only",
                "provider_calls": 0,
                "prior_cases": len(PRIOR_CASE_IDS),
                "remaining_cases": len(REMAINING_CASE_IDS),
                "synthetic_cases": preflight["synthetic"]["case_count"],
                "essay_read": False,
                "git_privacy": preflight["git_privacy"],
            }, sort_keys=True))
            return 0
        if not args.authorize_synthetic_provider_processing:
            raise EvaluationError("Synthetic provider processing requires --authorize-synthetic-provider-processing")
        config = load_config()
        if config.llm.provider.casefold() != "deepseek":
            raise EvaluationError("4V.D is authorized for the configured DeepSeek provider only")
        if not config.privacy.cloud_processing_allowed:
            raise EvaluationError("Cloud processing is disabled in configuration")
        workspace = args.workspace or (
            Path.home() / "AppData" / "Local" / "PsycheEval" / "4vd" / "runs"
            / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-resume")
        )
        workspace = _prepare_resume_workspace(workspace, preflight)

        from dotenv import load_dotenv

        load_dotenv()
        provider = provider_for(config.llm)
        CALL_RECORDS.clear()
        instrument(provider, workspace)
        dataset = load_json(DATASET_PATH)
        resumed = _run_remaining(provider, workspace, dataset, config.privacy.cloud_processing_allowed)
        payload = _combine(prior, resumed, dataset, workspace)
        print(json.dumps({
            "status": payload["status"],
            "cases": payload["case_count"],
            "provider_calls": payload["provider_usage"]["calls"],
            "workspace": str(workspace),
            "git_privacy_after": _git_privacy_status(),
        }, sort_keys=True))
        return 0
    except (EvaluationError, OSError) as exc:
        print(json.dumps({"status": "error", "message": str(exc)}, ensure_ascii=True, sort_keys=True))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
