import json
from pathlib import Path

import pytest

from evals.essay_annotation import (
    HEADER,
    ROOT,
    AnnotationError,
    create_scaffold,
    create_status,
    freeze_annotations,
    initialize_annotations,
    read_encrypted_json,
    validate_annotations,
    verify_frozen_annotations,
    write_encrypted_json,
)


SYNTHETIC_ESSAY = (
    "First I felt nervous before a meeting. I wrote notes.\n\n"
    "Then I spoke up. I still felt tense."
)


def _scaffold(tmp_path: Path) -> tuple[Path, Path]:
    essay = tmp_path / "synthetic_essay.md"
    essay.write_text(SYNTHETIC_ESSAY, encoding="utf-8")
    workspace = tmp_path / "workspace"
    create_scaffold(essay, workspace, authorize_local_processing=True)
    return essay, workspace


def _concept(text: str, sentence_id: str, quote: str) -> dict:
    start = text.index(quote)
    return {
        "id": "c001",
        "sentence_ids": [sentence_id],
        "statement": quote,
        "evidence_quote": quote,
        "evidence_start": start,
        "evidence_end": start + len(quote),
        "domain": "mood_affect",
        "section_id": "1",
        "threads": ["synthetic-test"],
        "category": "emotion",
        "claimant": "user",
        "epistemic_status": "user_reported",
        "source_stance": "asserted",
        "extraction_certainty": "clear",
        "recurrence": "single",
        "temporal_scope": "current",
        "importance": 3,
        "profile_eligible": True,
        "acceptable_alternatives": [],
        "forbidden_inferences": [],
    }


def test_status_and_scaffold_are_encrypted_and_aggregate_only(tmp_path):
    essay = tmp_path / "synthetic_essay.md"
    essay.write_text(SYNTHETIC_ESSAY, encoding="utf-8")
    workspace = tmp_path / "workspace"

    status = create_status(essay, workspace, authorize_local_processing=True)
    scaffold_result = create_scaffold(essay, workspace, authorize_local_processing=True)

    assert status["essay_sha256_recorded"] is True
    assert status["external_processing_authorized"] is False
    assert scaffold_result["content_stored"] is False
    assert scaffold_result["paragraph_count"] == 2
    assert scaffold_result["sentence_count"] == 4

    for name in ("status.json", "scaffold.json"):
        raw = (workspace / name).read_bytes()
        assert raw.startswith(HEADER)
        with pytest.raises((json.JSONDecodeError, UnicodeDecodeError)):
            json.loads(raw)

    scaffold = read_encrypted_json(workspace / "scaffold.json")
    assert scaffold["paragraphs"]
    assert scaffold["sentences"]
    assert "text" not in scaffold
    assert SYNTHETIC_ESSAY not in json.dumps(scaffold)


def test_local_processing_requires_explicit_flag(tmp_path):
    essay = tmp_path / "synthetic_essay.md"
    essay.write_text(SYNTHETIC_ESSAY, encoding="utf-8")
    with pytest.raises(AnnotationError, match="authorize-local-processing"):
        create_status(essay, tmp_path / "workspace", authorize_local_processing=False)


def test_workspace_inside_repository_is_rejected(tmp_path):
    essay = tmp_path / "synthetic_essay.md"
    essay.write_text(SYNTHETIC_ESSAY, encoding="utf-8")
    with pytest.raises(AnnotationError, match="outside the repository"):
        create_status(essay, ROOT / "scratch", authorize_local_processing=True)


def test_annotation_validation_and_freeze_use_exact_offsets(tmp_path):
    essay, workspace = _scaffold(tmp_path)
    scaffold = read_encrypted_json(workspace / "scaffold.json")
    initialize_annotations(workspace, authorize_local_processing=True)
    annotation = read_encrypted_json(workspace / "annotations.json")
    concept = _concept(SYNTHETIC_ESSAY, scaffold["sentences"][0]["id"], "I felt nervous before a meeting.")
    annotation["concepts"] = [concept]
    annotation["profile_coverage"] = ["mood_affect"]
    write_encrypted_json(workspace / "annotations.json", annotation, "Synthetic annotation test")

    result = validate_annotations(essay, workspace, authorize_local_processing=True)
    assert result["valid"] is True, result["errors"]
    assert result["concept_count"] == 1
    assert result["sentence_coverage"] == {"annotated": 1, "total": 4}

    frozen = freeze_annotations(essay, workspace, authorize_local_processing=True)
    assert frozen["status"] == "frozen"
    frozen_annotation = read_encrypted_json(workspace / "frozen_annotations.json")
    assert frozen_annotation["review_status"] == "frozen"
    assert len(frozen_annotation["reference_sha256"]) == 64
    verified = verify_frozen_annotations(essay, workspace, authorize_local_processing=True)
    assert verified["valid"] is True
    assert verified["concept_count"] == 1

    concept["evidence_quote"] = "This text is not in the synthetic essay."
    write_encrypted_json(workspace / "annotations.json", annotation, "Synthetic annotation test")
    invalid = validate_annotations(essay, workspace, authorize_local_processing=True)
    assert invalid["valid"] is False
    assert any("evidence quote" in error for error in invalid["errors"])
    assert "This text is not in the synthetic essay" not in json.dumps(invalid)
