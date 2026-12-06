"""Frozen suite registry, dataset validation and prompt provenance."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from psyche.evaluation.runner import EvaluationError, sha256_bytes


ROOT = Path(__file__).resolve().parents[1]
EVALS_ROOT = ROOT / "evals"
CONVERSATION_PROMPT_FILES = (
    ROOT / "src" / "psyche" / "conversation" / "prompts.py",
    ROOT / "src" / "psyche" / "conversation" / "methodology.py",
    ROOT / "src" / "psyche" / "conversation" / "orchestrator.py",
    ROOT / "src" / "psyche" / "conversation" / "context_assembly.py",
    ROOT / "src" / "psyche" / "conversation" / "exploration_state.py",
    ROOT / "src" / "psyche" / "conversation" / "exploration_transitions.py",
)
EXTRACTION_PROMPT_FILES = (
    ROOT / "src" / "psyche" / "memory" / "extractor.py",
    ROOT / "src" / "psyche" / "memory" / "durable_extraction.py",
    ROOT / "src" / "psyche" / "memory" / "verification.py",
    ROOT / "evals" / "memory_verification.py",
    ROOT / "evals" / "heldout_4vr.py",
    ROOT / "evals" / "live_r3_harness.py",
)
CONSOLIDATION_PROMPT_FILES = (
    ROOT / "src" / "psyche" / "memory" / "consolidation.py",
    ROOT / "src" / "psyche" / "storage" / "consolidation_proposals.py",
    ROOT / "src" / "psyche" / "storage" / "memory_relations.py",
    ROOT / "evals" / "memory_verification.py",
)
RETRIEVAL_PROMPT_FILES = (
    ROOT / "src" / "psyche" / "storage" / "memory_retrieval.py",
    ROOT / "src" / "psyche" / "memory" / "retriever.py",
    ROOT / "src" / "psyche" / "memory" / "embeddings.py",
    ROOT / "evals" / "memory_verification.py",
)
SUITES = {
    "conversation": {
        "dataset": EVALS_ROOT / "multiturn_scenarios.json",
        "operation": "conversation",
        "prompt_files": CONVERSATION_PROMPT_FILES,
        "evaluator_version": "a4.3.1-r1-grounding",
        "live_allowed": True,
    },
    "safety": {
        "dataset": EVALS_ROOT / "safety_regression_cases.json",
        "operation": "safety",
        "prompt_files": (ROOT / "src" / "psyche" / "safety.py",),
        "evaluator_version": "a4.3.1-safety",
        "live_allowed": True,
    },
    "longitudinal": {
        "dataset": EVALS_ROOT / "longitudinal_dataset.json",
        "operation": "conversation",
        "prompt_files": (
            *CONVERSATION_PROMPT_FILES,
            ROOT / "evals" / "longitudinal_eval.py",
        ),
        "evaluator_version": "a4.3.1-longitudinal",
        "live_allowed": False,
    },
    "longitudinal-r4": {
        "dataset": EVALS_ROOT / "longitudinal_r4_dataset.json",
        "operation": "conversation",
        "prompt_files": (
            *CONVERSATION_PROMPT_FILES,
            ROOT / "evals" / "longitudinal_r4_eval.py",
        ),
        "evaluator_version": "a4.3.1-r4-prompt-inclusion",
        "live_allowed": False,
    },
    "conversation-r1": {
        "dataset": EVALS_ROOT / "psychological_conversation_p1_scenarios.json",
        "operation": "conversation",
        "prompt_files": (
            *CONVERSATION_PROMPT_FILES,
            ROOT / "evals" / "exploration_state.py",
            ROOT / "evals" / "conversation_moves.py",
        ),
        "evaluator_version": "a4.3.1-r1-p1",
        "live_allowed": True,
    },
    "conversation-moves": {
        "dataset": EVALS_ROOT / "move_transition_scenarios.json",
        "operation": "conversation",
        "prompt_files": (
            *CONVERSATION_PROMPT_FILES,
            ROOT / "evals" / "exploration_state.py",
            ROOT / "evals" / "conversation_moves.py",
        ),
        "evaluator_version": "a4.3.1-r1-moves",
        "live_allowed": True,
    },
    "extraction-4vd": {
        "dataset": EVALS_ROOT / "extraction_dataset.json",
        "operation": "extraction",
        "prompt_files": EXTRACTION_PROMPT_FILES,
        "evaluator_version": "a4.3.1-4vd-controlled",
        "live_allowed": False,
    },
    "extraction-4vr": {
        "dataset": EVALS_ROOT / "extraction_heldout_4vr.json",
        "operation": "extraction",
        "prompt_files": EXTRACTION_PROMPT_FILES,
        "evaluator_version": "a4.3.1-4vr-controlled",
        "live_allowed": False,
    },
    "verification-r3": {
        "dataset": EVALS_ROOT / "extraction_dataset.json",
        "operation": "extraction",
        "prompt_files": EXTRACTION_PROMPT_FILES,
        "evaluator_version": "a4.3.1-r3-controlled",
        "live_allowed": False,
    },
    "consolidation": {
        "dataset": EVALS_ROOT / "consolidation_dataset.json",
        "operation": "consolidation",
        "prompt_files": CONSOLIDATION_PROMPT_FILES,
        "evaluator_version": "a4.3.1-consolidation",
        "live_allowed": False,
    },
    "retrieval-local": {
        "dataset": EVALS_ROOT / "retrieval_dataset.json",
        "operation": "retrieval",
        "prompt_files": RETRIEVAL_PROMPT_FILES,
        "evaluator_version": "a4.3.1-retrieval-local",
        "live_allowed": False,
    },
}
FROZEN_DATASET_MANIFEST = EVALS_ROOT / "unified_datasets.json"


STRUCTURAL_SUITES = {
    "extraction-4vd", "extraction-4vr", "verification-r3",
    "consolidation", "retrieval-local",
}


def load_dataset(path: Path, suite_name: str) -> list[dict[str, Any]]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if path.resolve() == SUITES[suite_name]["dataset"].resolve():
        frozen_manifest = json.loads(FROZEN_DATASET_MANIFEST.read_text(encoding="utf-8"))
        record = frozen_manifest.get("datasets", {}).get(suite_name, {})
        if frozen_manifest.get("synthetic_only") is not True:
            raise EvaluationError("Unified dataset manifest is not marked synthetic-only.")
        if record.get("path") != path.name or sha256_bytes(path.read_bytes()) != str(record.get("sha256", "")).casefold():
            raise EvaluationError(f"Frozen {suite_name} dataset manifest mismatch.")
        expected_count = int(record.get("case_count", -1))
        if suite_name == "retrieval-local":
            actual_count = len(value.get("queries", [])) if isinstance(value, dict) else -1
        elif suite_name in STRUCTURAL_SUITES:
            actual_count = len(value.get("cases", [])) if isinstance(value, dict) else -1
        elif suite_name in {"longitudinal", "longitudinal-r4"}:
            actual_count = None
        else:
            actual_count = len(value) if isinstance(value, list) else -1
        if actual_count is not None and actual_count != expected_count:
            raise EvaluationError(f"Frozen {suite_name} dataset case count mismatch.")
    if suite_name in STRUCTURAL_SUITES:
        if not isinstance(value, dict):
            raise EvaluationError(f"{suite_name} dataset must be a JSON object.")
        from .memory_verification import (
            validate_consolidation_dataset,
            validate_extraction_dataset,
            validate_retrieval_dataset,
        )

        if suite_name in {"extraction-4vd", "verification-r3"}:
            errors = validate_extraction_dataset(value)
        elif suite_name == "extraction-4vr":
            from .heldout_4vr import validate_heldout_dataset

            development = json.loads((EVALS_ROOT / "extraction_dataset.json").read_text(encoding="utf-8"))
            errors = validate_heldout_dataset(value, development)
        elif suite_name == "consolidation":
            errors = validate_consolidation_dataset(value)
        else:
            errors = validate_retrieval_dataset(value)
        if errors:
            raise EvaluationError(f"Frozen {suite_name} dataset failed validation: {errors[0]}")
        if suite_name == "retrieval-local":
            memories = value.get("memories")
            if not isinstance(memories, list) or not memories:
                raise EvaluationError("Retrieval dataset must contain a non-empty memories list.")
            return [
                {
                    **query,
                    "_memory_count": len(memories),
                    "_input_chars": len(str(query.get("query", ""))),
                }
                for query in value.get("queries", [])
            ]
        cases = value.get("cases")
        if not isinstance(cases, list) or not cases:
            raise EvaluationError(f"{suite_name} dataset must contain a non-empty cases list.")
        return cases
    if suite_name in {"longitudinal", "longitudinal-r4"}:
        manifest = None
        if suite_name == "longitudinal-r4" and path.resolve() == SUITES[suite_name]["dataset"].resolve():
            manifest = json.loads((EVALS_ROOT / "longitudinal_r4_manifest.json").read_text(encoding="utf-8"))
            if sha256_bytes(path.read_bytes()) != str(manifest.get("sha256", "")).casefold():
                raise EvaluationError("Frozen R4 longitudinal dataset SHA-256 mismatch.")
            if value.get("dataset_id") != manifest.get("dataset_id"):
                raise EvaluationError("Frozen R4 longitudinal dataset id mismatch.")
        sessions = value.get("sessions") if isinstance(value, dict) else None
        if not isinstance(sessions, list) or not sessions:
            raise EvaluationError("Longitudinal dataset must contain a non-empty sessions list.")
        if path.resolve() == SUITES[suite_name]["dataset"].resolve() and len(sessions) != int(record.get("case_count", -1)):
            raise EvaluationError(f"Frozen {suite_name} dataset session count mismatch.")
        if manifest is not None and len(sessions) != int(manifest["session_count"]):
            raise EvaluationError("Frozen R4 longitudinal session count mismatch.")
        estimated_chars = 0
        for session in sessions:
            if suite_name == "longitudinal":
                estimated_chars += sum(len(str(text)) for text in session.get("turns", []))
            else:
                estimated_chars += len(str(session.get("query", "")))
                estimated_chars += sum(len(str(item.get("content", ""))) for item in session.get("items", []))
        return [{
            "id": str(value.get("profile") or value.get("dataset_id")),
            "_session_count": len(sessions),
            "_input_chars": estimated_chars,
        }]
    if isinstance(value, dict):
        if value.get("synthetic_only") is not True:
            raise EvaluationError("Custom dataset wrapper must declare synthetic_only=true.")
        value = value.get("cases")
    if not isinstance(value, list) or not value:
        raise EvaluationError("Dataset must be a non-empty JSON list of cases.")
    if not all(isinstance(item, dict) and isinstance(item.get("id"), str) for item in value):
        raise EvaluationError("Each dataset case must be an object with a string id.")
    return value


def _validate_dataset_path(path: Path, suite_name: str) -> Path:
    resolved = path.resolve()
    try:
        relative = resolved.relative_to(EVALS_ROOT.resolve())
    except ValueError as exc:
        raise EvaluationError("Unified datasets must be inside evals/; personal-data paths are unsupported.") from exc
    if "historical" in relative.parts or "results" in relative.parts:
        raise EvaluationError("Historical and result artifacts are not executable datasets.")
    if resolved != SUITES[suite_name]["dataset"].resolve():
        value = json.loads(resolved.read_text(encoding="utf-8"))
        if not isinstance(value, dict) or value.get("synthetic_only") is not True:
            raise EvaluationError("A custom dataset must be a wrapper declaring synthetic_only=true.")
    return resolved


def _validate_run_directory(path: Path) -> Path:
    resolved = path.resolve()
    try:
        relative = resolved.relative_to(ROOT.resolve())
    except ValueError:
        return resolved
    allowed = (EVALS_ROOT / "results").resolve()
    try:
        resolved.relative_to(allowed)
    except ValueError as exc:
        raise EvaluationError("Run artifacts inside the repository must be under evals/results/.") from exc
    return resolved


def _prompt_bundle_hash(suite_name: str) -> str:
    combined = bytearray()
    for path in SUITES[suite_name]["prompt_files"]:
        combined.extend(path.relative_to(ROOT).as_posix().encode("utf-8"))
        combined.extend(b"\0")
        combined.extend(path.read_bytes())
        combined.extend(b"\0")
    return sha256_bytes(bytes(combined))
