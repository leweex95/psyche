import json
import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from psyche.memory.extractor import (
    EXTRACTION_PROMPT_VERSION,
    ExtractedMemory,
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
    assert EXTRACTION_PROMPT_VERSION == "extraction-v8"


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


def test_storage_compatibility_aliases_import():
    from psyche.storage import extraction_jobs

    assert extraction_jobs.ExtractionJobStore is extraction_jobs.ExtractionJobManager
    assert extraction_jobs.JobProcessor is extraction_jobs.ExtractionJobProcessor
