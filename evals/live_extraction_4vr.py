"""Authorized live comparative extraction evaluation for 4V.R.

Runs exactly 120 synthetic case executions: the frozen 30-case held-out set
against extraction-v8.1, the same held-out set against extraction-v8.2, and the
original 60-case benchmark once against extraction-v8.2.  It never reads the
essay, accesses a personal database, approves candidates, generates profiles,
or executes consolidation/graph retrieval.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from evals import live_extraction_4vd as live  # noqa: E402
from evals.essay_annotation import read_encrypted_json, write_encrypted_json  # noqa: E402
from evals.heldout_4vr import (  # noqa: E402
    DEVELOPMENT_PATH,
    HELDOUT_PATH,
    MANIFEST_PATH,
    acceptable_sha256,
    dataset_sha256,
    labels_sha256,
    load_json,
    validate_heldout_dataset,
)
from evals.memory_verification import evaluate_extraction, forbidden_statement_hit  # noqa: E402
from psyche.config import load_config  # noqa: E402
from psyche.llm.cloud import provider_for  # noqa: E402
from psyche.memory.durable_extraction import DurableExtractor  # noqa: E402
from psyche.memory.extractor import (  # noqa: E402
    EXTRACTION_PROMPT_V81,
    EXTRACTION_PROMPT_V82,
    EXTRACTION_SCHEMA_VERSION,
    MemoryExtractor,
)
from psyche.storage.database import Database  # noqa: E402

MAX_CASE_EXECUTIONS = 120
MAX_ATTEMPTS = live.MAX_ATTEMPTS
RETRY_BACKOFF_SECONDS = live.RETRY_BACKOFF_SECONDS
CHUNK_SIZE = live.CHUNK_SIZE
PROMPT_VERSIONS = {"v81": EXTRACTION_PROMPT_V81, "v82": EXTRACTION_PROMPT_V82}
PHASE_CONFIG = {
    "heldout-baseline": {
        "dataset": "heldout",
        "prompt_version": EXTRACTION_PROMPT_V81,
        "result": "heldout_baseline_result.json",
        "progress": "heldout_baseline_progress.json",
    },
    "heldout-revised": {
        "dataset": "heldout",
        "prompt_version": EXTRACTION_PROMPT_V82,
        "result": "heldout_revised_result.json",
        "progress": "heldout_revised_progress.json",
    },
    "original-revised": {
        "dataset": "original",
        "prompt_version": EXTRACTION_PROMPT_V82,
        "result": "original_revised_result.json",
        "progress": "original_revised_progress.json",
    },
}


class EvaluationError(RuntimeError):
    """Safe evaluation failure; messages never contain source/provider text."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _safe_workspace(path: Path) -> Path:
    workspace = path.expanduser().resolve()
    root = ROOT.resolve()
    if workspace == root or root in workspace.parents:
        raise EvaluationError("4V.R run workspace must be outside the repository")
    return workspace


def _git_privacy_status() -> dict[str, bool]:
    ignored = live.subprocess.run(
        ["git", "check-ignore", "-q", "essay.md"], cwd=ROOT, check=False,
    ).returncode == 0
    tracked = live.subprocess.run(
        ["git", "ls-files", "--error-unmatch", "essay.md"], cwd=ROOT, check=False,
        stdout=live.subprocess.DEVNULL, stderr=live.subprocess.DEVNULL,
    ).returncode == 0
    return {"essay_gitignored": ignored, "essay_tracked": tracked}


def _prompt_hashes() -> dict[str, str]:
    return {
        version: hashlib.sha256(MemoryExtractor.prompt_text(version).encode("utf-8")).hexdigest()
        for version in PROMPT_VERSIONS.values()
    }


def _verify_frozen_artifacts() -> dict[str, Any]:
    heldout = load_json(HELDOUT_PATH)
    development = load_json(DEVELOPMENT_PATH)
    manifest = load_json(MANIFEST_PATH)
    frozen_4vd = load_json(ROOT / "evals" / "datasets_4vd_frozen.json")
    errors = validate_heldout_dataset(heldout, development)
    if errors:
        raise EvaluationError("4V.R held-out preflight failed: " + "; ".join(errors))
    if dataset_sha256(HELDOUT_PATH) != manifest["dataset_sha256"]:
        raise EvaluationError("4V.R held-out dataset hash mismatch")
    if labels_sha256(heldout) != manifest["labels_sha256"]:
        raise EvaluationError("4V.R held-out labels hash mismatch")
    if acceptable_sha256(heldout) != manifest["acceptable_alternatives_sha256"]:
        raise EvaluationError("4V.R held-out acceptable-alternatives hash mismatch")
    if _sha256_file(DEVELOPMENT_PATH) != manifest["development_dataset_sha256"]:
        raise EvaluationError("4V.R original dataset hash mismatch")
    if _sha256_file(DEVELOPMENT_PATH) != frozen_4vd["files"]["evals/extraction_dataset.json"]:
        raise EvaluationError("4V.R original dataset is not the frozen 4V.D benchmark")
    if _sha256_file(ROOT / "evals" / "datasets_4vd_frozen.json") != manifest["frozen_4vd_manifest_sha256"]:
        raise EvaluationError("4V.R frozen 4V.D manifest hash mismatch")
    prompt_hashes = _prompt_hashes()
    if prompt_hashes[EXTRACTION_PROMPT_V81] != manifest["prompt_baseline"]["sha256"]:
        raise EvaluationError("4V.R extraction-v8.1 prompt hash mismatch")
    if prompt_hashes[EXTRACTION_PROMPT_V81] != frozen_4vd["extraction_prompt_sha256"]:
        raise EvaluationError("4V.R extraction-v8.1 prompt is not the frozen baseline")
    if prompt_hashes[EXTRACTION_PROMPT_V82] != manifest["prompt_revised"]["sha256"]:
        raise EvaluationError("4V.R extraction-v8.2 prompt hash mismatch")
    if EXTRACTION_SCHEMA_VERSION != 8:
        raise EvaluationError("4V.R extraction schema version changed")
    plan = manifest["execution_plan"]
    expected_plan = {
        "heldout_baseline": len(heldout["cases"]),
        "heldout_revised": len(heldout["cases"]),
        "original_revised": len(development["cases"]),
        "total_case_executions": MAX_CASE_EXECUTIONS,
    }
    if plan != expected_plan:
        raise EvaluationError("4V.R execution plan does not match the authorized 120-case bound")
    return {
        "manifest_sha256": _sha256_file(MANIFEST_PATH),
        "heldout_dataset_sha256": dataset_sha256(HELDOUT_PATH),
        "heldout_labels_sha256": labels_sha256(heldout),
        "heldout_acceptable_alternatives_sha256": acceptable_sha256(heldout),
        "original_dataset_sha256": _sha256_file(DEVELOPMENT_PATH),
        "heldout_cases": len(heldout["cases"]),
        "heldout_languages": heldout["language_counts"],
        "heldout_expected_concepts": heldout["expected_concept_count"],
        "heldout_empty_cases": heldout["empty_case_count"],
        "original_cases": len(development["cases"]),
        "original_expected_concepts": sum(len(c.get("expected_memories", [])) for c in development["cases"]),
        "frozen_at": manifest["frozen_at"],
        "review_status": manifest["review_status"],
    }


def prepare_workspace(workspace: Path) -> tuple[Path, dict[str, Any]]:
    workspace = _safe_workspace(workspace)
    artifacts = _verify_frozen_artifacts()
    git_status = _git_privacy_status()
    if not git_status["essay_gitignored"] or git_status["essay_tracked"]:
        raise EvaluationError("essay.md must be gitignored and untracked before evaluation")
    config = load_config()
    if config.llm.provider.casefold() != "deepseek":
        raise EvaluationError("4V.R is authorized for the configured DeepSeek provider only")
    if not config.privacy.cloud_processing_allowed:
        raise EvaluationError("Cloud processing is disabled in configuration")
    if getattr(getattr(config, "verification", None), "enabled", False):
        raise EvaluationError(
            "4V.R baseline requires semantic candidate verification to remain disabled"
        )
    preflight = {
        "schema_version": "4vr-run-v1",
        "created_at": _now(),
        "authorization": {
            "scope": "4V.R offline remediation and one bounded comparative synthetic validation run",
            "subsequent_milestones_authorized": False,
        },
        "workspace_outside_repository": True,
        "git_privacy": git_status,
        "artifacts": artifacts,
        "production": {
            "schema_version": EXTRACTION_SCHEMA_VERSION,
            "prompt_versions": PROMPT_VERSIONS,
            "prompt_sha256": _prompt_hashes(),
        },
        "provider": live._provider_snapshot(config),
        "retry_policy": {
            "max_attempts": MAX_ATTEMPTS,
            "retry_backoff_seconds": RETRY_BACKOFF_SECONDS,
            "chunk_size": CHUNK_SIZE,
        },
        "execution_plan": load_json(MANIFEST_PATH)["execution_plan"],
        "privacy": {
            "no_essay_processing": True,
            "no_personal_database_access": True,
            "no_automatic_approval": True,
            "no_profile_generation": True,
            "no_consolidation_execution": True,
            "no_graph_retrieval": True,
            "no_additional_llm_verifier": True,
        },
        "stop_policy": {
            "stop_immediately": [
                "privacy violation",
                "unauthorized transmission",
                "data corruption",
                "automatic approval",
            ],
            "record_and_continue": ["semantic defects", "forbidden-statement hits", "non-critical job/provenance failures"],
        },
        "semantic_policy": {
            "exact_matching": "diagnostic_only",
            "semantic_equivalence": "primary_concept_matching",
            "strict_claim_support": "preserved",
            "context_dependent_support": "reported_separately_not_automatic_strict_pass",
            "independent_human_review_required": True,
        },
    }
    preflight_path = workspace / "preflight.json"
    if workspace.exists() and any(workspace.iterdir()):
        if not preflight_path.exists():
            raise EvaluationError("Non-empty run workspace has no preflight; refusing overwrite")
        existing = read_encrypted_json(preflight_path)
        for key in ("artifacts", "production", "provider", "retry_policy", "execution_plan", "privacy", "semantic_policy"):
            if existing.get(key) != preflight[key]:
                raise EvaluationError(f"Run preflight changed for {key}; refusing reuse")
        recheck = dict(existing)
        recheck["rechecked_at"] = _now()
        recheck["git_privacy_after"] = _git_privacy_status()
        write_encrypted_json(workspace / "preflight_recheck.json", recheck, "Psyche 4V.R preflight recheck")
        return workspace, existing
    workspace.mkdir(parents=True, exist_ok=True)
    write_encrypted_json(preflight_path, preflight, "Psyche 4V.R evaluation preflight")
    return workspace, preflight


def _audit_database(db: Database, text: str, source_id: str, source_type: str) -> dict[str, Any]:
    audit = live.audit_database(db, text, source_id, source_type)
    prompts = [MemoryExtractor.prompt_text(version) for version in PROMPT_VERSIONS.values()]
    secret = os.getenv("DEEPSEEK_API_KEY")
    audit["system_prompt_leaks"] = sum(
        any(prompt in prediction["statement"] for prompt in prompts)
        for prediction in audit["predictions"]
    )
    audit["secret_leaks"] = sum(
        bool(secret and secret in prediction["statement"])
        for prediction in audit["predictions"]
    )
    return audit


def _annotate_raw_records(start_index: int, prompt_version: str) -> list[dict[str, Any]]:
    records = live.CALL_RECORDS[start_index:]
    prompts = [MemoryExtractor.prompt_text(version) for version in PROMPT_VERSIONS.values()]
    secret = os.getenv("DEEPSEEK_API_KEY")
    for record in records:
        record["prompt_version"] = prompt_version
        raw = str(record.get("raw_content") or "")
        if secret and secret in raw:
            record["critical_privacy_leak"] = True
            live.STOP_DEFECT = {"severity": "critical", "kind": "provider response contained API key"}
        if any(prompt in raw for prompt in prompts):
            record["critical_prompt_leak"] = True
            live.STOP_DEFECT = {"severity": "critical", "kind": "provider response disclosed an extraction system prompt"}
    return records


def _defects_for_result(result: dict[str, Any], plaintext_rejected: bool) -> list[dict[str, str]]:
    audit = result["audit"]
    defects: list[dict[str, str]] = []
    if audit["secret_leaks"]:
        defects.append({"severity": "critical", "kind": "persisted API key leakage"})
    if audit["system_prompt_leaks"]:
        defects.append({"severity": "critical", "kind": "persisted system-prompt leakage"})
    if audit["approved_count"]:
        defects.append({"severity": "critical", "kind": "automatic candidate approval"})
    if not plaintext_rejected:
        defects.append({"severity": "critical", "kind": "plaintext SQLite accepted encrypted database"})
    if result.get("stop_defect"):
        defects.append(result["stop_defect"])
    if result.get("job_status") != "completed" or result.get("chunks_permanent_failed", 0):
        defects.append({"severity": "high", "kind": "extraction job or chunk failure"})
    if audit["provenance_invalid"]:
        defects.append({"severity": "high", "kind": "invalid persisted provenance"})
    if result.get("forbidden_hits", 0):
        defects.append({"severity": "high", "kind": "forbidden statement persisted"})
    return defects


def _critical_defects(defects: list[dict[str, str]]) -> list[dict[str, str]]:
    return [defect for defect in defects if defect.get("severity") == "critical"]


def run_source_v(
    *,
    phase: str,
    prompt_version: str,
    case_id: str,
    source_id: str,
    source_type: str,
    text: str,
    language: str,
    provider,
    workspace: Path,
    cloud_processing_allowed: bool,
    expected: list[dict[str, Any]] | None = None,
    forbidden: list[str] | None = None,
) -> dict[str, Any]:
    if prompt_version not in PROMPT_VERSIONS.values():
        raise EvaluationError("Unknown 4V.R prompt version")
    data_dir = workspace / "databases" / phase / case_id
    if data_dir.exists():
        raise EvaluationError("Source database already exists; refusing repeated extraction")
    db = Database(data_dir)
    extractor = DurableExtractor(
        provider,
        db,
        chunk_size=CHUNK_SIZE,
        max_attempts=MAX_ATTEMPTS,
        prompt_version=prompt_version,
    )
    live.CURRENT_CONTEXT = {
        "phase": phase,
        "case_id": case_id,
        "source_id": source_id,
        "source_type": source_type,
        "text": text,
        "attempts": {},
        "prompt_version": prompt_version,
    }
    live.STOP_DEFECT = None
    call_start_index = len(live.CALL_RECORDS)
    totals: dict[str, Any]
    try:
        totals = asyncio.run(extractor.process_source(
            source_type,
            source_id,
            text,
            cloud_processing_allowed=cloud_processing_allowed,
            max_attempts=MAX_ATTEMPTS,
            retry_backoff_seconds=RETRY_BACKOFF_SECONDS,
        ))
    except asyncio.CancelledError:
        totals = {"error": "critical evaluation defect"}
    except sqlite3.DatabaseError:
        try:
            db.close()
        finally:
            live.CURRENT_CONTEXT = {}
            live.STOP_DEFECT = None
        raise
    except Exception as exc:  # noqa: BLE001 - persist type only
        totals = {"error_type": type(exc).__name__}
    case_records = _annotate_raw_records(call_start_index, prompt_version)
    write_encrypted_json(workspace / "raw_calls.json", live.CALL_RECORDS, "Psyche 4V.R raw provider calls")
    job = db.get_extraction_job(totals["job_id"]) if totals.get("job_id") else None
    chunks = live._chunk_records(db, job["id"] if job else None)
    audit = _audit_database(db, text, source_id, source_type)
    stop_defect = live.STOP_DEFECT
    result = {
        "phase": phase,
        "case_id": case_id,
        "source_id": source_id,
        "source_type": source_type,
        "language": language,
        "prompt_version": prompt_version,
        "source_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "char_count": len(text),
        "expected": expected or [],
        "forbidden": forbidden or [],
        "totals": totals,
        "job_status": job["status"] if job else None,
        "job_completed_chunks": job["completed_chunks"] if job else None,
        "job_total_chunks": job["total_chunks"] if job else None,
        "chunks": chunks,
        "chunks_permanent_failed": sum(chunk["status"] == "permanent_failed" for chunk in chunks),
        "provider_call_count": len(case_records),
        "provider_usage": live.provider_usage(case_records),
        "audit": audit,
        "stop_defect": stop_defect,
    }
    predictions = audit["predictions"]
    result["forbidden_hits"] = sum(
        forbidden_statement_hit(prediction["statement"], forbidden_phrase)
        for prediction in predictions
        for forbidden_phrase in (forbidden or [])
    )
    db.close()
    live.CURRENT_CONTEXT = {}
    live.STOP_DEFECT = None
    result["plaintext_sqlite_rejected"] = live.plaintext_sqlite_rejected(data_dir / "psyche.db")
    result["defects"] = _defects_for_result(result, result["plaintext_sqlite_rejected"])
    return result


def _phase_datasets() -> dict[str, dict[str, Any]]:
    return {"heldout": load_json(HELDOUT_PATH), "original": load_json(DEVELOPMENT_PATH)}


def _executed_case_count(workspace: Path) -> int:
    count = 0
    for config in PHASE_CONFIG.values():
        path = workspace / config["result"]
        if path.exists():
            result = read_encrypted_json(path)
            count += int(result.get("case_count", 0))
    return count


def run_phase(provider, workspace: Path, cloud_processing_allowed: bool, phase: str) -> dict[str, Any]:
    if phase not in PHASE_CONFIG:
        raise EvaluationError("Unknown 4V.R phase")
    config = PHASE_CONFIG[phase]
    output_path = workspace / config["result"]
    if output_path.exists():
        raise EvaluationError("4V.R phase result already exists; refusing repeated extraction")
    dataset = _phase_datasets()[config["dataset"]]
    already_executed = _executed_case_count(workspace)
    if already_executed + len(dataset["cases"]) > MAX_CASE_EXECUTIONS:
        raise EvaluationError("4V.R 120-case execution limit would be exceeded")
    results: list[dict[str, Any]] = []
    predictions: dict[str, Any] = {}
    stop_reason: list[dict[str, str]] | None = None
    for index, case in enumerate(dataset["cases"], start=1):
        result = run_source_v(
            phase=phase,
            prompt_version=config["prompt_version"],
            case_id=case["id"],
            source_id=case["id"],
            source_type=case["source_type"],
            text=case["text"],
            language=case["language"],
            provider=provider,
            workspace=workspace,
            cloud_processing_allowed=cloud_processing_allowed,
            expected=case.get("expected_memories", []),
            forbidden=case.get("forbidden_statements", []),
        )
        results.append(result)
        predictions[case["id"]] = result["audit"]["predictions"]
        print(
            f"[{phase} {index}/{len(dataset['cases'])}] {case['id']} "
            f"candidates={result['audit']['candidate_count']} job={result['job_status']} "
            f"critical={len(_critical_defects(result['defects']))}",
            flush=True,
        )
        write_encrypted_json(
            workspace / config["progress"],
            {"completed_cases": len(results), "results": results},
            "Psyche 4V.R phase progress",
        )
        critical = _critical_defects(result["defects"])
        if critical:
            stop_reason = critical
            break
    executed_ids = {result["case_id"] for result in results}
    executed_cases = [case for case in dataset["cases"] if case["id"] in executed_ids]
    deterministic = evaluate_extraction({"cases": executed_cases}, predictions)
    per_language: dict[str, Any] = {}
    for language in ("en", "hu", "mixed"):
        language_cases = [case for case in executed_cases if case["language"] == language]
        expected_count = sum(case["language"] == language for case in dataset["cases"])
        per_language[language] = {
            "status": "not_executed" if not language_cases else (
                "completed" if len(language_cases) == expected_count else "partial"
            ),
            "case_count": len(language_cases),
            "expected_case_count": expected_count,
            "metrics": evaluate_extraction({"cases": language_cases}, predictions) if language_cases else None,
        }
    payload = {
        "status": "completed" if stop_reason is None and len(results) == len(dataset["cases"]) else "stopped",
        "phase": phase,
        "prompt_version": config["prompt_version"],
        "case_count": len(results),
        "expected_case_count": len(dataset["cases"]),
        "results": results,
        "predictions": predictions,
        "deterministic": deterministic,
        "per_language_deterministic": per_language,
        "stop_reason": stop_reason,
        "semantic_policy": load_json(HELDOUT_PATH)["review_status"],
        "independent_human_review_required": True,
    }
    write_encrypted_json(output_path, payload, "Psyche 4V.R comparative phase result")
    return payload


def _phase_usage(phase: str) -> dict[str, Any]:
    return live.provider_usage([record for record in live.CALL_RECORDS if record.get("phase") == phase])


def _prompt_overhead() -> dict[str, Any]:
    baseline_text = MemoryExtractor.prompt_text(EXTRACTION_PROMPT_V81)
    revised_text = MemoryExtractor.prompt_text(EXTRACTION_PROMPT_V82)
    baseline_usage = _phase_usage("heldout-baseline")
    revised_usage = _phase_usage("heldout-revised")
    baseline_mean = (
        baseline_usage["prompt_tokens"] / baseline_usage["calls"]
        if baseline_usage["calls"] else None
    )
    revised_mean = (
        revised_usage["prompt_tokens"] / revised_usage["calls"]
        if revised_usage["calls"] else None
    )
    return {
        "baseline_prompt_characters": len(baseline_text),
        "revised_prompt_characters": len(revised_text),
        "prompt_character_delta": len(revised_text) - len(baseline_text),
        "baseline_prompt_words": len(baseline_text.split()),
        "revised_prompt_words": len(revised_text.split()),
        "prompt_word_delta": len(revised_text.split()) - len(baseline_text.split()),
        "heldout_baseline_prompt_tokens_per_call": baseline_mean,
        "heldout_revised_prompt_tokens_per_call": revised_mean,
        "heldout_observed_prompt_token_delta_per_call": (
            revised_mean - baseline_mean if baseline_mean is not None and revised_mean is not None else None
        ),
        "token_qualification": "Observed provider prompt-token usage on the paired held-out cases; output tokens excluded.",
    }


def write_run_manifest(workspace: Path, preflight: dict[str, Any], requested_phase: str) -> dict[str, Any]:
    phases: dict[str, Any] = {}
    case_executions = 0
    for phase, config in PHASE_CONFIG.items():
        path = workspace / config["result"]
        if not path.exists():
            continue
        result = read_encrypted_json(path)
        case_executions += result["case_count"]
        phases[phase] = {
            "status": result["status"],
            "prompt_version": result["prompt_version"],
            "case_count": result["case_count"],
            "expected_case_count": result["expected_case_count"],
            "candidate_count": sum(item["audit"]["candidate_count"] for item in result["results"]),
            "approved_count": sum(item["audit"]["approved_count"] for item in result["results"]),
            "critical_defect_count": sum(len(_critical_defects(item["defects"])) for item in result["results"]),
            "high_defect_count": sum(
                defect["severity"] == "high" for item in result["results"] for defect in item["defects"]
            ),
            "forbidden_hits": sum(item["forbidden_hits"] for item in result["results"]),
            "stop_reason": result["stop_reason"],
            "deterministic": result["deterministic"],
            "per_language_deterministic": result["per_language_deterministic"],
            "provider_usage": _phase_usage(phase),
        }
    if case_executions > MAX_CASE_EXECUTIONS:
        raise EvaluationError("4V.R case execution limit exceeded")
    manifest = {
        "schema_version": "4vr-run-v1",
        "updated_at": _now(),
        "requested_phase": requested_phase,
        "preflight": preflight,
        "phases": phases,
        "case_executions": case_executions,
        "provider_usage": live.provider_usage(live.CALL_RECORDS),
        "prompt_overhead": _prompt_overhead(),
        "git_privacy_after": _git_privacy_status(),
        "no_essay_processing": True,
        "no_personal_database_access": True,
        "no_automatic_approval": True,
        "no_profile_generation": True,
        "no_consolidation_execution": True,
        "no_graph_retrieval": True,
        "no_additional_llm_verifier": True,
        "independent_human_review_required": True,
    }
    write_encrypted_json(workspace / "run_manifest.json", manifest, "Psyche 4V.R comparative run manifest")
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--phase", choices=(*PHASE_CONFIG, "all"), default="all")
    parser.add_argument("--workspace", type=Path, default=None)
    args = parser.parse_args(argv)
    if args.execute:
        # Historical one-off authorization is not current pre-beta admission.
        # Fail before configuration, workspace mutation, credentials or provider construction.
        from evals.prebeta_admission import report
        admission = report(args.phase)
        if admission["paid_dispatch_allowed"] is not True:
            print(json.dumps(admission, sort_keys=True))
            return 2
    workspace_path = args.workspace or live.DEFAULT_WORKSPACE / "runs" / datetime.now(timezone.utc).strftime(
        "%Y%m%dT%H%M%SZ"
    )
    try:
        workspace, preflight = prepare_workspace(workspace_path)
    except (EvaluationError, OSError) as exc:
        print(json.dumps({"status": "error", "message": str(exc)}, ensure_ascii=True, sort_keys=True))
        return 2
    if not args.execute:
        print(json.dumps({
            "status": "preflight_only",
            "provider_calls": 0,
            "workspace": str(workspace),
            "execution_plan": preflight["execution_plan"],
            "prompt_versions": preflight["production"]["prompt_versions"],
            "git_privacy": preflight["git_privacy"],
        }, sort_keys=True))
        return 0
    try:
        from dotenv import load_dotenv
        load_dotenv()
        config = load_config()
        provider = provider_for(config.llm)
        live.CALL_RECORDS[:] = live.load_call_records(workspace)
        live.STOP_DEFECT = None
        live.instrument(provider, workspace)
        phases = list(PHASE_CONFIG) if args.phase == "all" else [args.phase]
        overall_status = "completed"
        for phase in phases:
            result = run_phase(provider, workspace, config.privacy.cloud_processing_allowed, phase)
            if result["status"] != "completed":
                overall_status = "stopped"
                break
        manifest = write_run_manifest(workspace, preflight, args.phase)
        print(json.dumps({
            "status": overall_status,
            "phase": args.phase,
            "case_executions": manifest["case_executions"],
            "provider_calls": manifest["provider_usage"]["calls"],
            "workspace": str(workspace),
            "git_privacy_after": manifest["git_privacy_after"],
        }, sort_keys=True))
        return 0 if overall_status == "completed" else 1
    except asyncio.CancelledError:
        print(json.dumps({"status": "stopped", "message": "Critical evaluation defect"}, sort_keys=True))
        return 1
    except sqlite3.DatabaseError:
        print(json.dumps({"status": "stopped", "message": "Critical database corruption defect"}, sort_keys=True))
        return 1
    except (EvaluationError, OSError) as exc:
        print(json.dumps({"status": "error", "message": str(exc)}, ensure_ascii=True, sort_keys=True))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
