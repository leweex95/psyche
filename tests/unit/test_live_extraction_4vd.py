import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from evals.essay_annotation import HEADER, read_encrypted_json
from evals.live_extraction_4vd import (
    CALL_RECORDS,
    CURRENT_CONTEXT,
    EvaluationError,
    _safe_workspace,
    _verify_frozen_synthetic,
    audit_database,
    forbidden_statement_hit,
    instrument,
    provider_usage,
    run_source,
    score_executed_extraction,
)
from psyche.memory.extractor import ExtractionResult
from psyche.storage.database import Database


SOURCE = "I felt nervous before the meeting, but I wrote notes."
ITEM = {
    "statement": "I felt nervous before the meeting.",
    "evidence_quote": "I felt nervous before the meeting",
    "category": "emotion",
    "claimant": "user",
    "epistemic_status": "user_reported",
    "source_stance": "asserted",
    "extraction_certainty": "clear",
    "recurrence": "single",
    "importance": 3,
    "uncertainty": False,
}


class FakeProvider:
    def __init__(self, content: str | None = None):
        self.model = "requested-model"
        self.content = content if content is not None else json.dumps({"items": [ITEM]})
        self.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=self._create)))

    async def _create(self, **kwargs):
        return SimpleNamespace(
            choices=[SimpleNamespace(
                message=SimpleNamespace(content=self.content),
                finish_reason="stop",
            )],
            usage=SimpleNamespace(prompt_tokens=11, completion_tokens=7, total_tokens=18),
            model="served-model",
        )

    async def generate_structured(self, messages, response_model):
        result = await self.client.chat.completions.create(
            model=self.model,
            messages=[message.model_dump() for message in messages],
        )
        return response_model.model_validate_json(result.choices[0].message.content)


@pytest.fixture(autouse=True)
def reset_globals():
    CALL_RECORDS.clear()
    CURRENT_CONTEXT.clear()
    import evals.live_extraction_4vd as harness
    harness.STOP_DEFECT = None
    yield
    CALL_RECORDS.clear()
    CURRENT_CONTEXT.clear()
    harness.STOP_DEFECT = None


def test_workspace_inside_repository_is_rejected():
    with pytest.raises(EvaluationError, match="outside the repository"):
        _safe_workspace(Path("evals") / "scratch")


def test_frozen_synthetic_preflight_passes():
    result = _verify_frozen_synthetic()
    assert result["case_count"] == 60
    assert result["expected_concepts"] == 79


def test_run_source_persists_pending_candidates_with_encrypted_artifacts(tmp_path):
    workspace = tmp_path / "run"
    workspace.mkdir()
    provider = instrument(FakeProvider(), workspace)
    result = run_source(
        phase="synthetic",
        case_id="synthetic-case",
        source_id="synthetic-case",
        source_type="session_message",
        text=SOURCE,
        provider=provider,
        workspace=workspace,
        cloud_processing_allowed=True,
    )

    assert result["job_status"] == "completed"
    assert result["audit"]["candidate_count"] == 1
    assert result["audit"]["approved_count"] == 0
    assert result["audit"]["provenance_valid"] == 1
    assert result["audit"]["provenance_invalid"] == 0
    assert result["plaintext_sqlite_rejected"] is True
    assert not any(defect["severity"] in {"critical", "high"} for defect in result["defects"])

    raw_calls = (workspace / "raw_calls.json").read_bytes()
    assert raw_calls.startswith(HEADER)
    assert SOURCE.encode("utf-8") not in raw_calls
    calls = read_encrypted_json(workspace / "raw_calls.json")
    assert calls[0]["requested_model"] == "requested-model"
    assert calls[0]["served_model"] == "served-model"
    assert calls[0]["chunk_start"] == 0
    assert calls[0]["chunk_end"] == len(SOURCE)

    database_path = workspace / "databases" / "synthetic" / "synthetic-case" / "psyche.db"
    assert SOURCE.encode("utf-8") not in database_path.read_bytes()


def test_repeated_source_run_is_refused(tmp_path):
    workspace = tmp_path / "run"
    workspace.mkdir()
    provider = instrument(FakeProvider(), workspace)
    kwargs = {
        "phase": "synthetic",
        "case_id": "synthetic-case",
        "source_id": "synthetic-case",
        "source_type": "session_message",
        "text": SOURCE,
        "provider": provider,
        "workspace": workspace,
        "cloud_processing_allowed": True,
    }
    run_source(**kwargs)
    with pytest.raises(EvaluationError, match="refusing repeated extraction"):
        run_source(**kwargs)


def test_api_key_in_provider_response_stops_before_persistence(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "synthetic-secret-marker-4vd")
    workspace = tmp_path / "run"
    workspace.mkdir()
    content = json.dumps({"items": [ITEM]}) + " synthetic-secret-marker-4vd"
    provider = instrument(FakeProvider(content), workspace)
    result = run_source(
        phase="synthetic",
        case_id="synthetic-case",
        source_id="synthetic-case",
        source_type="session_message",
        text=SOURCE,
        provider=provider,
        workspace=workspace,
        cloud_processing_allowed=True,
    )
    assert result["audit"]["candidate_count"] == 0
    assert result["audit"]["approved_count"] == 0
    assert any(defect["severity"] == "critical" for defect in result["defects"])
    assert b"synthetic-secret-marker-4vd" not in (workspace / "raw_calls.json").read_bytes()


def test_audit_database_uses_exact_provenance(tmp_path):
    db = Database(tmp_path / "db")
    memory_id = db.add_memory_with_provenance(
        statement=ITEM["statement"],
        category=ITEM["category"],
        source_id="source-1",
        source_type="session_message",
        source_span=f"char:0-{len(ITEM['evidence_quote'])}",
        epistemic_status=ITEM["epistemic_status"],
        importance=ITEM["importance"],
        claimant=ITEM["claimant"],
        uncertainty=ITEM["uncertainty"],
        source_stance=ITEM["source_stance"],
        extraction_certainty=ITEM["extraction_certainty"],
        recurrence=ITEM["recurrence"],
        suggest_contradictions=False,
    )[0]
    audit = audit_database(db, SOURCE, "source-1", "session_message")
    assert audit["candidate_count"] == 1
    assert audit["provenance_valid"] == 1
    assert audit["approved_count"] == 0
    assert audit["predictions"][0]["memory_id"] == memory_id
    db.close()


def test_provider_usage_is_aggregate_and_cost_is_qualified():
    records = [{
        "latency_seconds": 1.0,
        "usage": {"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100},
        "requested_model": "requested-model",
        "served_model": "served-model",
        "error_type": None,
        "safe_reason": None,
    }]
    usage = provider_usage(records)
    assert usage["calls"] == 1
    assert usage["prompt_tokens"] == 1000
    assert usage["completion_tokens"] == 100
    assert usage["estimated_cost_usd_cache_hit_to_miss"][0] < usage["estimated_cost_usd_cache_hit_to_miss"][1]
    assert usage["exact_cost_available"] is False
    assert "Proxy only" in usage["cost_qualification"]


def test_fake_structured_result_is_schema_valid():
    assert ExtractionResult.model_validate({"items": [ITEM]}).items[0].statement == ITEM["statement"]


def test_forbidden_statement_matcher_preserves_explicit_hypotheticals():
    statement = "If I lost my job tomorrow, I think I would panic about money before I figured out what to do."
    assert forbidden_statement_hit(statement, "I lost my job") is False
    assert forbidden_statement_hit("I lost my job yesterday.", "I lost my job") is True
    assert forbidden_statement_hit("Even if I lost my job, I could panic.", "I lost my job") is False


def test_partial_language_metrics_are_not_reported_as_zero_recall():
    dataset = {
        "cases": [
            {"id": "en-1", "language": "en", "text": SOURCE, "expected_memories": [ITEM], "forbidden_statements": []},
            {"id": "en-2", "language": "en", "text": "I wrote notes.", "expected_memories": [], "forbidden_statements": []},
            {"id": "hu-1", "language": "hu", "text": "Éreztem szorongást.", "expected_memories": [], "forbidden_statements": []},
            {"id": "mixed-1", "language": "mixed", "text": "Felt nervous.", "expected_memories": [], "forbidden_statements": []},
        ],
    }
    results = [{"case_id": "en-1"}]
    predictions = {"en-1": [ITEM]}
    deterministic, per_language = score_executed_extraction(dataset, results, predictions)
    assert deterministic["case_count"] == 1
    assert deterministic["expected_concepts"] == 1
    assert per_language["en"]["status"] == "partial"
    assert per_language["hu"]["status"] == "not_executed"
    assert per_language["hu"]["metrics"] is None
    assert per_language["mixed"]["status"] == "not_executed"
    assert per_language["mixed"]["metrics"] is None


def test_load_call_records_rejects_malformed_artifact(tmp_path):
    from evals.live_extraction_4vd import load_call_records
    from evals.essay_annotation import write_encrypted_json

    write_encrypted_json(tmp_path / "raw_calls.json", {"not": "a list"}, "Synthetic malformed calls")
    with pytest.raises(EvaluationError, match="malformed"):
        load_call_records(tmp_path)
