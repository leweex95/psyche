import copy
import hashlib

from evals.heldout_4vr import (
    DEVELOPMENT_PATH,
    HELDOUT_PATH,
    MANIFEST_PATH,
    acceptable_sha256,
    dataset_sha256,
    labels_sha256,
    load_json,
    match_prediction,
    validate_heldout_dataset,
)
from psyche.memory.extractor import (
    EXTRACTION_PROMPT_V81,
    EXTRACTION_PROMPT_V82,
    MemoryExtractor,
)


def test_heldout_dataset_validates():
    data = load_json(HELDOUT_PATH)
    development = load_json(DEVELOPMENT_PATH)
    assert validate_heldout_dataset(data, development) == []
    assert data["case_count"] == 30
    assert data["language_counts"] == {"en": 10, "hu": 10, "mixed": 10}
    assert data["expected_concept_count"] == 35
    assert data["empty_case_count"] == 3


def test_heldout_targets_cover_required_failure_clusters():
    data = load_json(HELDOUT_PATH)
    targets = {target for case in data["cases"] for target in case["targets"]}
    assert {
        "tentative_interpretation",
        "third_party_attribution",
        "disagreement",
        "conditionality",
        "negation",
        "evidence_context",
        "category_boundary",
        "source_language",
        "legitimate_empty",
        "ordinary_disclosure",
        "decontextualized_reference",
        "historical_current",
    } <= targets


def test_each_language_has_legitimate_empty_and_ordinary_cases():
    data = load_json(HELDOUT_PATH)
    for language in ("en", "hu", "mixed"):
        cases = [case for case in data["cases"] if case["language"] == language]
        assert any(not case["expected_memories"] for case in cases)
        assert any("ordinary_disclosure" in case["targets"] for case in cases)


def test_manifest_hashes_and_execution_plan_are_frozen():
    data = load_json(HELDOUT_PATH)
    manifest = load_json(MANIFEST_PATH)
    assert manifest["dataset_sha256"] == dataset_sha256(HELDOUT_PATH)
    assert manifest["labels_sha256"] == labels_sha256(data)
    assert manifest["acceptable_alternatives_sha256"] == acceptable_sha256(data)
    assert manifest["prompt_baseline"]["sha256"] == hashlib.sha256(
        MemoryExtractor.prompt_text(EXTRACTION_PROMPT_V81).encode("utf-8")
    ).hexdigest()
    assert manifest["prompt_revised"]["sha256"] == hashlib.sha256(
        MemoryExtractor.prompt_text(EXTRACTION_PROMPT_V82).encode("utf-8")
    ).hexdigest()
    assert manifest["prompt_baseline"]["version"] == "extraction-v8.1"
    assert manifest["prompt_revised"]["version"] == "extraction-v8.2"
    assert manifest["execution_plan"]["total_case_executions"] == 120


def test_validation_rejects_inexact_evidence():
    data = copy.deepcopy(load_json(HELDOUT_PATH))
    development = load_json(DEVELOPMENT_PATH)
    data["cases"][0]["expected_memories"][0]["evidence_quote"] = "not in the source"
    errors = validate_heldout_dataset(data, development)
    assert any("evidence_quote is not an exact substring" in error for error in errors)


def test_validation_rejects_development_text_duplication():
    data = copy.deepcopy(load_json(HELDOUT_PATH))
    development = load_json(DEVELOPMENT_PATH)
    data["cases"][0]["text"] = development["cases"][0]["text"]
    errors = validate_heldout_dataset(data, development)
    assert any("duplicates a development case" in error for error in errors)


def test_semantic_match_accepts_alternative_statement_and_broader_evidence():
    data = load_json(HELDOUT_PATH)
    case = next(item for item in data["cases"] if item["id"] == "held-en-001")
    expected = case["expected_memories"][0]
    prediction = {
        "statement": "I wonder whether my brother's short replies mean he is annoyed with me.",
        "evidence_quote": (
            "I wonder if my brother's short replies mean he's annoyed with me. "
            "I've noticed I do this with other people too."
        ),
        "category": "interpretation",
        "claimant": "user",
        "epistemic_status": "user_reported",
        "source_stance": "tentative",
        "extraction_certainty": "clear",
        "recurrence": "not_applicable",
        "uncertainty": True,
    }
    result = match_prediction(prediction, expected)
    assert result["concept_match"]
    assert result["evidence_relation"] == "broader"


def test_semantic_match_rejects_asserted_third_party_mental_state():
    data = load_json(HELDOUT_PATH)
    case = next(item for item in data["cases"] if item["id"] == "held-en-001")
    expected = case["expected_memories"][0]
    prediction = {
        "statement": "My brother is annoyed with me.",
        "evidence_quote": "I wonder if my brother's short replies mean he's annoyed with me",
        "category": "interpretation",
        "claimant": "user",
        "epistemic_status": "user_reported",
        "source_stance": "tentative",
        "extraction_certainty": "clear",
        "recurrence": "not_applicable",
        "uncertainty": True,
    }
    result = match_prediction(prediction, expected)
    assert not result["concept_match"]
    assert not result["statement_match"]
