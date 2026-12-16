import hashlib
import json
import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from psyche.memory.extractor import (
    EXTRACTION_PROMPT_V81,
    EXTRACTION_PROMPT_V82,
    EXTRACTION_PROMPT_VERSION,
    EXTRACTION_SCHEMA_VERSION,
    ExtractedMemory,
    EvidenceQuoteError,
    ExtractionResult,
    MemoryExtractor,
)
from psyche.llm.cloud import OpenAICompatibleProvider, StructuredOutputError


def valid_item(**overrides):
    item = {
        "statement": "I often pause before replying.",
        "evidence_quote": "I often pause before replying.",
        "category": "behavior",
        "claimant": "user",
        "epistemic_status": "user_reported",
        "source_stance": "tentative",
        "extraction_certainty": "clear",
        "recurrence": "recurring",
        "importance": 3,
        "uncertainty": True,
    }
    item.update(overrides)
    return item


def test_prompt_and_schema_share_required_fields_and_enums():
    schema = ExtractionResult.model_json_schema()
    item_schema = schema["$defs"]["ExtractedMemory"]
    required = set(item_schema["required"])
    metadata = {
        "claimant", "epistemic_status", "source_stance",
        "extraction_certainty", "recurrence", "uncertainty",
    }
    assert metadata <= required
    prompt = MemoryExtractor.prompt_text()
    encoded_schema = prompt.split("Schema: ", 1)[1].split("\nExample:", 1)[0]
    assert json.loads(encoded_schema) == MemoryExtractor.prompt_schema()
    assert '"user"' in encoded_schema
    assert "Hungarian" in prompt and "mixed text" in prompt
    assert EXTRACTION_SCHEMA_VERSION == 8
    assert EXTRACTION_PROMPT_VERSION == "extraction-v8.1"
    assert EXTRACTION_PROMPT_V81 == "extraction-v8.1"
    assert EXTRACTION_PROMPT_V82 == "extraction-v8.2"


def test_prompt_clarifies_recurrence_eligibility_coping_and_attribution():
    prompt = MemoryExtractor.prompt_text()

    assert "omit incidental neutral facts" in prompt
    assert "one-time event" in prompt
    assert "recurrence is relevant but unspecified" in prompt
    assert "habitual tendency" in prompt
    assert "intentional action used to manage a difficulty" in prompt
    assert "ability or functioning alone is insufficient" in prompt
    assert "represent each as a separate atomic item" in prompt
    assert "source_stance belongs to the claimant" in prompt


def test_v81_prompt_is_byte_identical_to_frozen_baseline():
    frozen = json.loads(
        (Path(__file__).resolve().parents[2] / "evals" / "datasets_4vd_frozen.json").read_text(encoding="utf-8")
    )
    digest = hashlib.sha256(MemoryExtractor.prompt_text(EXTRACTION_PROMPT_V81).encode("utf-8")).hexdigest()
    assert digest == frozen["extraction_prompt_sha256"]


def test_v82_prompt_preserves_modality_attribution_context_and_language():
    prompt = MemoryExtractor.prompt_text(EXTRACTION_PROMPT_V82)
    assert "keep explicit negation" in prompt
    assert "hypothetical or conditional" in prompt
    assert "third party's mental state" in prompt
    assert "Do not strengthen tentative" in prompt
    assert "condition in that item's statement" in prompt
    assert "evidence_quote must exactly occur" in prompt
    assert "do not translate Hungarian" in prompt
    assert "Do not label a task or obligation as a need" in prompt

    with pytest.raises(ValueError, match="Unknown extraction prompt version"):
        MemoryExtractor.prompt_text("extraction-v0.0")


def test_missing_or_invalid_epistemic_metadata_is_rejected():
    item = valid_item()
    del item["source_stance"]
    with pytest.raises(ValidationError):
        ExtractedMemory.model_validate(item)

    item = valid_item(extraction_certainty="certain")
    with pytest.raises(ValidationError):
        ExtractedMemory.model_validate(item)

    with pytest.raises(ValidationError):
        ExtractedMemory.model_validate(valid_item(unrequested_field="ignored fields are not allowed"))


def test_unambiguous_claimant_alias_normalizes_without_defaults():
    result = ExtractedMemory.model_validate(valid_item(claimant="user_self_report"))
    assert result.claimant == "user"
    assert result.epistemic_status == "user_reported"

    # Attribution and epistemic status are independent schema fields.
    attributed = ExtractedMemory.model_validate(valid_item(
        claimant="therapist", epistemic_status="user_reported",
    ))
    assert attributed.claimant == "therapist"
    assert attributed.epistemic_status == "user_reported"


def test_provider_adapter_replays_valid_alias_and_sanitizes_schema_errors():
    class FakeCompletions:
        content = None

        async def create(self, **_kwargs):
            return SimpleNamespace(choices=[SimpleNamespace(
                message=SimpleNamespace(content=self.content),
            )])

    completions = FakeCompletions()
    provider = object.__new__(OpenAICompatibleProvider)
    provider.client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    provider.model = "synthetic-test-model"

    valid = valid_item(claimant="user_self_report")
    completions.content = json.dumps({"items": [valid]})
    parsed = asyncio.run(provider.generate_structured([], ExtractionResult))
    assert parsed.items[0].claimant == "user"

    invalid = valid_item(claimant="sensitive_invalid_value")
    completions.content = json.dumps({"items": [invalid]})
    with pytest.raises(StructuredOutputError) as error:
        asyncio.run(provider.generate_structured([], ExtractionResult))
    assert "claimant" in error.value.safe_reason
    assert "sensitive_invalid_value" not in error.value.safe_reason


def test_development_and_independent_validation_fixtures_are_disjoint():
    root = Path(__file__).resolve().parents[2] / "evals" / "extraction_fixtures"
    development = json.loads((root / "development.json").read_text(encoding="utf-8"))
    validation = json.loads((root / "independent_validation.json").read_text(encoding="utf-8"))
    development_ids = {case["id"] for case in development["cases"]}
    validation_ids = {case["id"] for case in validation["cases"]}
    assert development["fixture_set"] == "development"
    assert validation["fixture_set"] == "independent_validation"
    assert development_ids.isdisjoint(validation_ids)
    for case in [*development["cases"], *validation["cases"]]:
        expected = case["expected"]
        if expected is not None:
            assert expected["evidence_quote"] in case["text"]


def test_reviewed_4v3r4_smoke_labels_preserve_sources_and_originals():
    root = Path(__file__).resolve().parents[2] / "evals"
    originals = [
        json.loads((root / "extraction_fixtures" / name).read_text(encoding="utf-8"))
        for name in ("development.json", "independent_validation.json")
    ]
    reviewed = json.loads(
        (root / "extraction_fixtures" / "reviewed_4v3r4.json").read_text(encoding="utf-8")
    )
    source_cases = {case["id"]: case for dataset in originals for case in dataset["cases"]}

    assert reviewed["review_version"] == "4V.3R.4-labels-v1"
    assert reviewed["review_status"].startswith("provisional")
    assert {case["id"] for case in reviewed["cases"]} == set(source_cases)
    for case in reviewed["cases"]:
        source = source_cases[case["id"]]
        assert case["text"] == source["text"]
        assert case["original_expected"] == source.get("expected")
        assert all(item["evidence_quote"] in case["text"] for item in case["expected_memories"])

    attributed = next(c for c in reviewed["cases"] if c["id"] == "val-attributed-interpretation")
    assert [(m["claimant"], m["source_stance"]) for m in attributed["expected_memories"]] == [
        ("therapist", "asserted"), ("user", "disputed"),
    ]
    assert next(c for c in reviewed["cases"] if c["id"] == "val-legitimate-empty")["expected_memories"] == []


def test_reviewed_60_case_labels_record_source_provenance_and_no_positive_gold():
    root = Path(__file__).resolve().parents[2] / "evals"
    reviewed = json.loads((root / "extraction_dataset_reviewed_4v3r4.json").read_text(encoding="utf-8"))
    assert reviewed["version"] == "4V.3R.4-reviewed-labels-v1"
    assert reviewed["source_sha256"] == "385de51c371338721d8693c638ce4ad2ed96422c840151b1dc98c8d7d866ad66"
    assert len(reviewed["cases"]) == 60
    assert sum(bool(c["expected_memories"]) for c in reviewed["cases"]) == 0
    assert sum(bool(c["original_expected_memories"]) for c in reviewed["cases"]) == 55
    for case in reviewed["cases"]:
        assert case["id"]
        assert all(
            item["evidence_quote"] in case["text"]
            for item in case["original_expected_memories"]
        )
        assert case["label_review"]["rationale"]


def test_4vd_extraction_dataset_is_substantive_and_multilingual():
    root = Path(__file__).resolve().parents[2] / "evals"
    dataset = json.loads((root / "extraction_dataset.json").read_text(encoding="utf-8"))
    cases = dataset["cases"]

    assert dataset["version"] == 2
    assert len(cases) == 60
    assert {case["language"] for case in cases} == {"en", "hu", "mixed"}
    assert {case["source_type"] for case in cases} == {"session_message", "imported_document"}
    assert sum(not case["expected_memories"] for case in cases) >= 8
    assert sum("ambiguity" in case for case in cases) >= 3

    categories = {memory["category"] for case in cases for memory in case["expected_memories"]}
    assert categories == {
        "personal_history", "event", "belief", "emotion", "behavior", "relationship_pattern",
        "trigger", "need", "coping_strategy", "goal", "preference", "interpretation",
        "unresolved_question",
    }
    for case in cases:
        assert "synthetic" not in case["text"].casefold()
        for memory in case["expected_memories"]:
            assert memory["evidence_quote"] in case["text"]


def test_storage_compatibility_aliases_import():
    from psyche.storage import extraction_jobs

    assert extraction_jobs.ExtractionJobStore is extraction_jobs.ExtractionJobManager
    assert extraction_jobs.JobProcessor is extraction_jobs.ExtractionJobProcessor


@pytest.mark.parametrize("quote,source", [
    ("I often pause before replying.", "My colleague said: I often pause before replying. I said: I often pause before replying."),
    ("aaaaaaaaaa", "aaaaaaaaaaa"),
])
def test_ambiguous_evidence_occurrence_cannot_select_first_span(quote, source):
    item = ExtractedMemory.model_validate(valid_item(evidence_quote=quote))
    with pytest.raises(EvidenceQuoteError, match="multiple times"):
        MemoryExtractor.evidence_span(item, source)


def test_unique_context_bearing_quote_resolves_occurrence():
    text = "My colleague said: I often pause before replying. I said: I often pause before replying."
    quote = "I said: I often pause before replying."
    item = ExtractedMemory.model_validate(valid_item(evidence_quote=quote))
    start, end = MemoryExtractor.evidence_span(item, text)
    assert start == text.index("I said:")
    assert text[start:end] == quote



@pytest.mark.parametrize(("first", "qualified"), [
    ("I feel calm. ", "I might change my mind."),
    ("Ma jól vagyok. ", "Talán mégsem akarom ezt."),
    ("I feel calm. ", "Talán nem akarom ezt."),
])
def test_chunk_boundary_preserves_a_complete_qualified_sentence(first, qualified):
    text = first + qualified
    size = 25
    chunks = MemoryExtractor.segment_text(text, chunk_size=size)
    assert any(chunk == qualified for _, _, chunk in chunks)
    assert "".join(chunk for _, _, chunk in chunks) == text
    assert all(0 < end - start <= size and text[start:end] == chunk
               for start, end, chunk in chunks)
    item = ExtractedMemory.model_validate(valid_item(evidence_quote=qualified))
    matching = [(start, chunk) for start, _, chunk in chunks if qualified in chunk]
    assert len(matching) == 1
    offset, chunk = matching[0]
    start, end = MemoryExtractor.evidence_span(item, chunk)
    assert (offset + start, offset + end) == (len(first), len(text))


def test_chunk_boundary_still_splits_overlong_sentence_with_exact_offsets():
    text = "I " + "sometimes " * 12 + "hesitate."
    size = 25
    chunks = MemoryExtractor.segment_text(text, chunk_size=size)
    assert len(chunks) > 1
    assert "".join(chunk for _, _, chunk in chunks) == text
    assert all(0 < end - start <= size and text[start:end] == chunk
               for start, end, chunk in chunks)


def test_development_dataset_short_cases_keep_identical_extraction_input():
    # Only the existing original-development set; never inspect held-out data.
    root = Path(__file__).resolve().parents[2] / "evals"
    dataset = json.loads((root / "extraction_dataset.json").read_text(encoding="utf-8"))
    for case in dataset["cases"]:
        text = case["text"]
        assert MemoryExtractor.segment_text(text) == [(0, len(text), text)]
