"""Local-only essay annotation scaffolding for 4V.D.

This module never calls a provider and never prints essay content. It creates a
DPAPI-encrypted workspace outside the repository, builds deterministic sentence
offsets/IDs, validates human or explicitly authorized-model annotations, and
freezes a reference copy before extraction.

Semantic annotation is intentionally not automated. External model access to
the essay requires separate explicit authorization.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from evals.memory_verification import (
    CERTAINTIES,
    CLAIMANTS,
    EPISTEMIC_STATUSES,
    EXTRACTION_CATEGORIES,
    RECURRENCES,
    SOURCE_STANCES,
)

HEADER = b"PSYCHE4VD1\n"
SCHEMA_VERSION = "4vd-annotation-v1"
DEFAULT_WORKSPACE = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "PsycheEval" / "4vd"
TEMPORAL_SCOPES = {"historical", "current", "both", "unclear"}
ANNOTATOR_TYPES = {"human", "authorized_model"}
PSYCHOLOGICAL_DOMAINS = {
    "mood_affect",
    "self_worth_perfectionism",
    "work_career",
    "money_security_control",
    "loneliness_intimacy",
    "social_avoidance",
    "environment_relocation",
    "enjoyment_motivation",
    "autonomy_control_rest",
    "comparison_resentment",
    "strengths_resources",
    "unmet_needs",
    "uncertainty_formulation",
}


class AnnotationError(RuntimeError):
    """Safe annotation failure; messages never contain source text."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _require_windows_dpapi() -> None:
    if sys.platform != "win32":
        raise AnnotationError("DPAPI-encrypted annotation artifacts require Windows")


def _protect(payload: bytes, description: str) -> bytes:
    _require_windows_dpapi()
    try:
        import win32crypt
        protected = win32crypt.CryptProtectData(payload, description, None, None, None, 0)
        return HEADER + protected
    except Exception as exc:
        raise AnnotationError("Could not encrypt annotation artifact with DPAPI") from exc


def _unprotect(blob: bytes) -> bytes:
    _require_windows_dpapi()
    if not blob.startswith(HEADER):
        raise AnnotationError("Annotation artifact is not a DPAPI-protected 4V.D file")
    try:
        import win32crypt
        return win32crypt.CryptUnprotectData(blob[len(HEADER):], None, None, None, 0)[1]
    except Exception as exc:
        raise AnnotationError("Could not decrypt annotation artifact with DPAPI") from exc


def write_encrypted_json(path: Path, value: Any, description: str) -> None:
    payload = _canonical_json(value).encode("utf-8")
    blob = _protect(payload, description)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_bytes(blob)
    temporary.replace(path)


def read_encrypted_json(path: Path) -> Any:
    if not path.exists():
        raise AnnotationError(f"Encrypted artifact is missing: {path.name}")
    try:
        return json.loads(_unprotect(path.read_bytes()).decode("utf-8"))
    except AnnotationError:
        raise
    except Exception as exc:
        raise AnnotationError(f"Encrypted artifact is not valid JSON: {path.name}") from exc


def _safe_workspace(path: Path) -> Path:
    workspace = path.expanduser().resolve()
    root = ROOT.resolve()
    if workspace == root or root in workspace.parents:
        raise AnnotationError("Annotation workspace must be outside the repository")
    return workspace


def _read_essay(path: Path) -> str:
    if not path.exists():
        raise AnnotationError("essay.md is missing")
    if not path.is_file():
        raise AnnotationError("essay.md must be a file")
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise AnnotationError("essay.md must be UTF-8 text") from exc
    if not text.strip():
        raise AnnotationError("essay.md is empty")
    return text


def _paragraphs(text: str) -> list[dict[str, Any]]:
    paragraphs: list[dict[str, Any]] = []
    offset = 0
    index = 0
    for line in text.splitlines(keepends=True):
        content = line.rstrip("\r\n")
        end = offset + len(content)
        if content.strip():
            index += 1
            paragraphs.append({
                "id": f"p{index:03d}",
                "start": offset,
                "end": end,
                "sentence_ids": [],
            })
        offset += len(line)
    return paragraphs


def _sentences(text: str, paragraphs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    sentences: list[dict[str, Any]] = []
    serial = 0
    for paragraph in paragraphs:
        content = text[paragraph["start"]:paragraph["end"]]
        cursor = 0
        local_index = 0

        def append_segment(start: int, end: int) -> None:
            nonlocal serial, local_index
            while start < end and content[start].isspace():
                start += 1
            while end > start and content[end - 1].isspace():
                end -= 1
            if start >= end:
                return
            serial += 1
            local_index += 1
            sentence_id = f"{paragraph['id']}-s{local_index:02d}"
            sentences.append({
                "id": sentence_id,
                "paragraph_id": paragraph["id"],
                "start": paragraph["start"] + start,
                "end": paragraph["start"] + end,
            })
            paragraph["sentence_ids"].append(sentence_id)

        for match in re.finditer(r"[.!?](?=\s|$)", content):
            append_segment(cursor, match.end())
            cursor = match.end()
        append_segment(cursor, len(content))
    return sentences


def create_status(essay_path: Path, workspace: Path, authorize_local_processing: bool) -> dict[str, Any]:
    if not authorize_local_processing:
        raise AnnotationError("Local essay processing requires --authorize-local-processing")
    workspace = _safe_workspace(workspace)
    text = _read_essay(essay_path)
    payload = text.encode("utf-8")
    paragraphs = _paragraphs(text)
    status = {
        "schema_version": SCHEMA_VERSION,
        "created_at": _now(),
        "essay_path": "essay.md",
        "essay_sha256": _sha256_bytes(payload),
        "char_count": len(text),
        "word_count": len(re.findall(r"\S+", text)),
        "paragraph_count": len(paragraphs),
        "local_processing_authorized": True,
        "external_processing_authorized": False,
        "semantic_annotation_complete": False,
    }
    write_encrypted_json(workspace / "status.json", status, "Psyche 4V.D essay status")
    return {
        "status": "recorded",
        "essay_sha256_recorded": True,
        "char_count": status["char_count"],
        "word_count": status["word_count"],
        "paragraph_count": status["paragraph_count"],
        "external_processing_authorized": False,
        "semantic_annotation_complete": False,
    }


def create_scaffold(essay_path: Path, workspace: Path, authorize_local_processing: bool) -> dict[str, Any]:
    if not authorize_local_processing:
        raise AnnotationError("Local essay processing requires --authorize-local-processing")
    workspace = _safe_workspace(workspace)
    text = _read_essay(essay_path)
    payload = text.encode("utf-8")
    paragraphs = _paragraphs(text)
    sentences = _sentences(text, paragraphs)
    scaffold = {
        "schema_version": SCHEMA_VERSION,
        "created_at": _now(),
        "essay_path": "essay.md",
        "essay_sha256": _sha256_bytes(payload),
        "char_count": len(text),
        "paragraphs": paragraphs,
        "sentences": sentences,
    }
    write_encrypted_json(workspace / "scaffold.json", scaffold, "Psyche 4V.D essay scaffold")
    return {
        "status": "scaffold_created",
        "essay_sha256_recorded": True,
        "char_count": len(text),
        "paragraph_count": len(paragraphs),
        "sentence_count": len(sentences),
        "content_stored": False,
    }


def initialize_annotations(workspace: Path, authorize_local_processing: bool) -> dict[str, Any]:
    if not authorize_local_processing:
        raise AnnotationError("Local annotation initialization requires --authorize-local-processing")
    workspace = _safe_workspace(workspace)
    scaffold = read_encrypted_json(workspace / "scaffold.json")
    annotation = {
        "schema_version": SCHEMA_VERSION,
        "essay_sha256": scaffold["essay_sha256"],
        "annotator_type": "human",
        "review_status": "draft",
        "created_at": _now(),
        "concepts": [],
    }
    write_encrypted_json(workspace / "annotations.json", annotation, "Psyche 4V.D essay annotations")
    return {"status": "annotation_template_created", "concept_count": 0}


def validate_annotations(
    essay_path: Path,
    workspace: Path,
    authorize_local_processing: bool,
) -> dict[str, Any]:
    if not authorize_local_processing:
        raise AnnotationError("Local essay validation requires --authorize-local-processing")
    workspace = _safe_workspace(workspace)
    text = _read_essay(essay_path)
    scaffold = read_encrypted_json(workspace / "scaffold.json")
    annotation = read_encrypted_json(workspace / "annotations.json")
    errors: list[str] = []

    if scaffold.get("schema_version") != SCHEMA_VERSION:
        errors.append("scaffold schema version mismatch")
    if annotation.get("schema_version") != SCHEMA_VERSION:
        errors.append("annotation schema version mismatch")
    essay_hash = _sha256_bytes(text.encode("utf-8"))
    if scaffold.get("essay_sha256") != essay_hash or annotation.get("essay_sha256") != essay_hash:
        errors.append("essay hash mismatch; annotation is stale")
    if annotation.get("annotator_type") not in ANNOTATOR_TYPES:
        errors.append("annotator_type must be human or authorized_model")
    if annotation.get("review_status") not in {"draft", "reviewed", "frozen"}:
        errors.append("invalid review_status")

    sentence_ids = {sentence["id"] for sentence in scaffold.get("sentences", [])}
    concepts = annotation.get("concepts")
    if not isinstance(concepts, list) or not concepts:
        errors.append("concepts must be a non-empty list")
        concepts = []

    seen_ids: set[str] = set()
    annotated_sentences: set[str] = set()
    categories: set[str] = set()
    claimants: set[str] = set()
    temporal_scopes: set[str] = set()
    domains: set[str] = set()
    threads: set[str] = set()

    for index, concept in enumerate(concepts, start=1):
        concept_id = concept.get("id", f"index-{index}") if isinstance(concept, dict) else f"index-{index}"
        prefix = f"concept {concept_id}"
        if not isinstance(concept, dict):
            errors.append(f"{prefix}: must be an object")
            continue
        if not isinstance(concept.get("id"), str) or not re.fullmatch(r"c\d{3,}", concept["id"]):
            errors.append(f"{prefix}: id must match cNNN")
        elif concept["id"] in seen_ids:
            errors.append(f"{prefix}: duplicate id")
        else:
            seen_ids.add(concept["id"])

        refs = concept.get("sentence_ids")
        if not isinstance(refs, list) or not refs:
            errors.append(f"{prefix}: sentence_ids must be non-empty")
        else:
            for reference in refs:
                if reference not in sentence_ids:
                    errors.append(f"{prefix}: unknown sentence id")
                else:
                    annotated_sentences.add(reference)

        start = concept.get("evidence_start")
        end = concept.get("evidence_end")
        quote = concept.get("evidence_quote")
        if not isinstance(start, int) or not isinstance(end, int) or not (0 <= start < end <= len(text)):
            errors.append(f"{prefix}: invalid evidence offsets")
        elif not isinstance(quote, str) or quote != text[start:end]:
            errors.append(f"{prefix}: evidence quote does not match offsets")

        if not isinstance(concept.get("statement"), str) or not concept["statement"].strip():
            errors.append(f"{prefix}: statement must be non-empty text")
        domain = concept.get("domain")
        if domain not in PSYCHOLOGICAL_DOMAINS:
            errors.append(f"{prefix}: invalid psychological domain")
        else:
            domains.add(domain)
        if not isinstance(concept.get("section_id"), str) or not concept["section_id"].strip():
            errors.append(f"{prefix}: section_id must be non-empty text")
        concept_threads = concept.get("threads", [])
        if not isinstance(concept_threads, list) or any(
            not isinstance(item, str) or not item.strip() for item in concept_threads
        ):
            errors.append(f"{prefix}: threads must be a list of non-empty text")
        else:
            threads.update(concept_threads)
        category = concept.get("category")
        if category not in EXTRACTION_CATEGORIES:
            errors.append(f"{prefix}: invalid category")
        else:
            categories.add(category)
        claimant = concept.get("claimant")
        if claimant not in CLAIMANTS:
            errors.append(f"{prefix}: invalid claimant")
        else:
            claimants.add(claimant)
        if concept.get("epistemic_status") not in EPISTEMIC_STATUSES:
            errors.append(f"{prefix}: invalid epistemic_status")
        if concept.get("source_stance") not in SOURCE_STANCES:
            errors.append(f"{prefix}: invalid source_stance")
        if concept.get("extraction_certainty") not in CERTAINTIES:
            errors.append(f"{prefix}: invalid extraction_certainty")
        if concept.get("recurrence") not in RECURRENCES:
            errors.append(f"{prefix}: invalid recurrence")
        temporal_scope = concept.get("temporal_scope")
        if temporal_scope not in TEMPORAL_SCOPES:
            errors.append(f"{prefix}: invalid temporal_scope")
        else:
            temporal_scopes.add(temporal_scope)
        importance = concept.get("importance")
        if not isinstance(importance, int) or isinstance(importance, bool) or not 1 <= importance <= 5:
            errors.append(f"{prefix}: importance must be an integer from 1 to 5")
        if not isinstance(concept.get("profile_eligible"), bool):
            errors.append(f"{prefix}: profile_eligible must be boolean")
        for list_field in ("acceptable_alternatives", "forbidden_inferences"):
            if not isinstance(concept.get(list_field, []), list):
                errors.append(f"{prefix}: {list_field} must be a list")

    profile_coverage = annotation.get("profile_coverage", [])
    if not isinstance(profile_coverage, list) or any(
        not isinstance(item, str) or item not in PSYCHOLOGICAL_DOMAINS for item in profile_coverage
    ):
        errors.append("profile_coverage must be a list of known psychological domains")
        profile_coverage = []
    missing_profile_domains = sorted(set(profile_coverage) - domains)
    if missing_profile_domains:
        errors.append("profile_coverage contains domains without reference concepts")

    return {
        "valid": not errors,
        "concept_count": len(concepts),
        "sentence_coverage": {
            "annotated": len(annotated_sentences),
            "total": len(sentence_ids),
        },
        "categories": sorted(categories),
        "claimants": sorted(claimants),
        "temporal_scopes": sorted(temporal_scopes),
        "domains": sorted(domains),
        "profile_coverage": sorted(set(profile_coverage)),
        "missing_profile_domains": missing_profile_domains,
        "threads": sorted(threads),
        "errors": errors,
    }


def freeze_annotations(
    essay_path: Path,
    workspace: Path,
    authorize_local_processing: bool,
) -> dict[str, Any]:
    if not authorize_local_processing:
        raise AnnotationError("Local annotation freezing requires --authorize-local-processing")
    workspace = _safe_workspace(workspace)
    result = validate_annotations(essay_path, workspace, authorize_local_processing)
    if not result["valid"]:
        raise AnnotationError("Cannot freeze invalid annotations; run validate first")
    annotation = read_encrypted_json(workspace / "annotations.json")
    reference_payload = {
        "essay_sha256": annotation["essay_sha256"],
        "profile_coverage": annotation.get("profile_coverage", []),
        "concepts": annotation["concepts"],
    }
    annotation["reference_sha256"] = _sha256_bytes(_canonical_json(reference_payload).encode("utf-8"))
    annotation["review_status"] = "frozen"
    annotation["frozen_at"] = _now()
    frozen_path = workspace / "frozen_annotations.json"
    write_encrypted_json(frozen_path, annotation, "Psyche 4V.D frozen essay annotations")
    try:
        frozen_path.chmod(frozen_path.stat().st_mode & ~0o222)
    except OSError:
        pass
    return {
        "status": "frozen",
        "concept_count": len(annotation["concepts"]),
        "reference_sha256_recorded": True,
        "external_processing_authorized": False,
    }


def verify_frozen_annotations(
    essay_path: Path,
    workspace: Path,
    authorize_local_processing: bool,
) -> dict[str, Any]:
    """Verify the frozen reference hash without exposing annotation content."""
    if not authorize_local_processing:
        raise AnnotationError("Frozen-reference verification requires --authorize-local-processing")
    workspace = _safe_workspace(workspace)
    text = _read_essay(essay_path)
    annotation = read_encrypted_json(workspace / "frozen_annotations.json")
    errors: list[str] = []
    if annotation.get("schema_version") != SCHEMA_VERSION:
        errors.append("frozen annotation schema version mismatch")
    if annotation.get("review_status") != "frozen":
        errors.append("annotation is not frozen")
    essay_hash = _sha256_bytes(text.encode("utf-8"))
    if annotation.get("essay_sha256") != essay_hash:
        errors.append("frozen annotation essay hash mismatch")
    reference_payload = {
        "essay_sha256": annotation.get("essay_sha256"),
        "profile_coverage": annotation.get("profile_coverage", []),
        "concepts": annotation.get("concepts"),
    }
    expected_hash = _sha256_bytes(_canonical_json(reference_payload).encode("utf-8"))
    if annotation.get("reference_sha256") != expected_hash:
        errors.append("frozen reference hash mismatch")
    concepts = annotation.get("concepts")
    if not isinstance(concepts, list) or not concepts:
        errors.append("frozen annotation has no concepts")
        concepts = []
    return {
        "valid": not errors,
        "concept_count": len(concepts),
        "reference_sha256_recorded": bool(annotation.get("reference_sha256")),
        "errors": errors,
    }


def _add_common_arguments(parser: argparse.ArgumentParser, *, include_essay: bool) -> None:
    if include_essay:
        parser.add_argument("--essay", type=Path, default=ROOT / "essay.md")
    parser.add_argument("--workspace", type=Path, default=DEFAULT_WORKSPACE)
    parser.add_argument("--authorize-local-processing", action="store_true")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command in ("status", "scaffold", "validate", "freeze"):
        _add_common_arguments(subparsers.add_parser(command), include_essay=True)
    _add_common_arguments(subparsers.add_parser("init"), include_essay=False)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "status":
            result = create_status(args.essay, args.workspace, args.authorize_local_processing)
        elif args.command == "scaffold":
            result = create_scaffold(args.essay, args.workspace, args.authorize_local_processing)
        elif args.command == "init":
            result = initialize_annotations(args.workspace, args.authorize_local_processing)
        elif args.command == "validate":
            result = validate_annotations(args.essay, args.workspace, args.authorize_local_processing)
        elif args.command == "freeze":
            result = freeze_annotations(args.essay, args.workspace, args.authorize_local_processing)
        else:
            raise AnnotationError("Unknown command")
    except AnnotationError as exc:
        print(json.dumps({"status": "error", "message": str(exc)}, ensure_ascii=True))
        return 2
    except OSError:
        print(json.dumps({"status": "error", "message": "Local artifact I/O failed"}, ensure_ascii=True))
        return 2
    print(json.dumps(result, ensure_ascii=True, sort_keys=True))
    return 0 if result.get("valid", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
