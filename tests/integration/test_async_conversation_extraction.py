import asyncio
import json
import sys
from types import SimpleNamespace

import pytest

from psyche.conversation.orchestrator import ConversationOrchestrator
from psyche.memory.durable_extraction import DurableExtractor
from psyche.memory.extractor import ExtractedMemory
from psyche.storage.database import Database


pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Encrypted storage requires Windows DPAPI")


class SyntheticExtractionProvider:
    model = "synthetic-extraction-model"

    def __init__(self, *, gate=None, fail_structured=False):
        self.gate = gate
        self.fail_structured = fail_structured
        self.started = asyncio.Event()
        self.structured_calls = 0

    async def generate(self, messages, temperature, max_output_tokens):
        return "A brief supportive reply."

    async def generate_structured(self, messages, response_model):
        self.structured_calls += 1
        self.started.set()
        if self.gate is not None:
            await asyncio.wait_for(self.gate.wait(), timeout=15)
        if self.fail_structured:
            raise RuntimeError("synthetic provider failure")
        chunk = json.loads(messages[-1].content.split("inside it:\n", 1)[1]).strip()
        return response_model(items=[ExtractedMemory(
            statement=chunk,
            evidence_quote=chunk,
            category="emotion",
            importance=3,
            claimant="user",
            epistemic_status="user_reported",
            source_stance="asserted",
            extraction_certainty="clear",
            recurrence="single",
            uncertainty=False,
        )])


def _config(*, async_enabled=True, cloud_allowed=True, max_concurrent_jobs=2):
    return SimpleNamespace(
        safety=SimpleNamespace(enabled=False),
        privacy=SimpleNamespace(cloud_processing_allowed=cloud_allowed),
        extraction=SimpleNamespace(
            async_enabled=async_enabled,
            max_concurrent_jobs=max_concurrent_jobs,
        ),
        llm=SimpleNamespace(temperature=0.5, max_output_tokens=200),
        retrieval=SimpleNamespace(weights=None, max_memories=12),
        context=SimpleNamespace(
            max_recent_messages=20, recent_conversation_tokens=3000,
            profile_tokens=1500, retrieved_memories_tokens=1500,
            active_context_tokens=500, safety_instructions_tokens=1200,
            methodology_tokens=2000, exploration_tokens=500,
        ),
    )


def _db(tmp_path):
    return Database(tmp_path / "data")


@pytest.mark.asyncio
async def test_delivered_turn_enqueues_without_waiting_for_semantic_extraction(tmp_path):
    db = _db(tmp_path)
    session_id = db.create_session()
    gate = asyncio.Event()
    provider = SyntheticExtractionProvider(gate=gate)
    orchestrator = ConversationOrchestrator(db, provider, _config())
    text = "I felt scared before the meeting."

    try:
        answer = await asyncio.wait_for(orchestrator.process_turn(session_id, text), timeout=0.5)
        assert answer == "A brief supportive reply."
        await asyncio.wait_for(provider.started.wait(), timeout=0.5)
        records = db.get_message_records(session_id)
        user = next(row for row in records if row["role"] == "user")
        assert any(row["role"] == "assistant" and row["delivery_status"] == "delivered" for row in records)
        jobs = db.list_extraction_jobs()
        assert len(jobs) == 1
        assert jobs[0]["source_type"] == "session_message"
        assert jobs[0]["source_id"] == user["id"]
        assert orchestrator.last_extraction_job_id == jobs[0]["id"]
    finally:
        gate.set()
        await orchestrator.close_extraction_worker()

    job = db.get_extraction_job(orchestrator.last_extraction_job_id)
    assert job["status"] == "completed"
    pending = db.list_memories("pending")
    assert len(pending) == 1
    assert pending[0][6] == "pending"
    sources = db.get_memory_sources(pending[0][0])
    assert [(source[0], source[1]) for source in sources] == [(user["id"], "session_message")]
    assert sources[0][2].startswith("char:")
    assert db.get_memory_relations(pending[0][0]) == []
    db.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("text", [
    "I felt scared.",
    "Munkahelyen feszültnek érzem magam.",
    "I felt nervous, de aztán sétáltam egyet.",
    "Ma szomorú vagyok.",
])
async def test_semantic_mode_accepts_short_english_hungarian_and_mixed_turns(tmp_path, text):
    db = _db(tmp_path)
    session_id = db.create_session()
    provider = SyntheticExtractionProvider()
    orchestrator = ConversationOrchestrator(db, provider, _config())

    await orchestrator.process_turn(session_id, text)
    await orchestrator.close_extraction_worker()

    jobs = db.list_extraction_jobs()
    assert len(jobs) == 1
    assert jobs[0]["status"] == "completed"
    pending = db.list_memories("pending")
    assert len(pending) == 1
    assert pending[0][2] == text
    db.close()


@pytest.mark.asyncio
async def test_default_mode_keeps_legacy_fallback_and_semantic_privacy_gate_bypasses_it(tmp_path):
    db = _db(tmp_path)
    legacy_calls = []
    original = db.extract_explicit_user_candidate

    def legacy(message_id, text):
        legacy_calls.append((message_id, text))
        return original(message_id, text)

    db.extract_explicit_user_candidate = legacy
    text = "I often feel tense before team meetings and worry I will be criticized."
    default_session = db.create_session()
    default_orchestrator = ConversationOrchestrator(db, SyntheticExtractionProvider(), _config(async_enabled=False))
    await default_orchestrator.process_turn(default_session, text)
    assert len(legacy_calls) == 1
    assert db.list_extraction_jobs() == []

    private_session = db.create_session()
    private_orchestrator = ConversationOrchestrator(
        db, SyntheticExtractionProvider(), _config(cloud_allowed=False),
    )
    await private_orchestrator.process_turn(private_session, text)
    await private_orchestrator.close_extraction_worker()
    assert len(legacy_calls) == 1
    assert db.list_extraction_jobs() == []
    db.close()


@pytest.mark.asyncio
async def test_restart_retains_uncertain_abandoned_job_without_replay(tmp_path):
    db = _db(tmp_path)
    session_id = db.create_session()
    text = "I avoid disagreement by leaving the room."
    message_id = db.add_message(session_id, "user", text)
    provider = SyntheticExtractionProvider()
    job_id = DurableExtractor(provider, db).create_job("session_message", message_id, text)
    db.mark_extraction_job_running(job_id)
    db.mark_extraction_chunk_running(job_id, 0)
    db.close()

    reopened = _db(tmp_path)
    resumed_provider = SyntheticExtractionProvider()
    orchestrator = ConversationOrchestrator(reopened, resumed_provider, _config())
    await orchestrator.start_extraction_worker()
    await orchestrator.close_extraction_worker()

    assert reopened.get_extraction_job(job_id)["status"] == "permanent_failed"
    assert reopened.get_extraction_job(job_id)["source_id"] == message_id
    assert reopened.get_extraction_job(job_id)["last_error"] == "interrupted_provider_completion_unknown"
    assert reopened.list_memories("pending") == []
    assert resumed_provider.structured_calls == 0
    assert len(reopened.list_extraction_jobs()) == 1
    reopened.close()


@pytest.mark.asyncio
async def test_duplicate_voice_delivery_enqueues_one_job_and_interruption_enqueues_none(tmp_path):
    db = _db(tmp_path)
    session_id = db.create_session()
    orchestrator = ConversationOrchestrator(db, SyntheticExtractionProvider(), _config())
    response = await orchestrator.respond_turn(session_id, "I felt nervous before the call.")
    assert db.list_extraction_jobs() == []
    orchestrator.persist_voice_response(session_id, response)
    orchestrator.persist_voice_response(session_id, response)
    await orchestrator.close_extraction_worker()
    assert len(db.list_extraction_jobs()) == 1

    interrupted_session = db.create_session()
    _ = [delta async for delta in orchestrator.stream_response_turn(
        interrupted_session, "I felt nervous before the call.",
    )]
    orchestrator.persist_interrupted_voice_response(interrupted_session, "I heard")
    assert len(db.list_extraction_jobs()) == 1
    db.close()


@pytest.mark.asyncio
async def test_failed_semantic_provider_is_deferred_for_explicit_resume(tmp_path):
    db = _db(tmp_path)
    session_id = db.create_session()
    provider = SyntheticExtractionProvider(fail_structured=True)
    orchestrator = ConversationOrchestrator(db, provider, _config())

    assert await orchestrator.process_turn(session_id, "I felt nervous before the call.")
    await orchestrator.close_extraction_worker()

    job = db.list_extraction_jobs()[0]
    assert job["status"] == "failed"
    assert job["last_error"] == "RuntimeError"
    assert db.get_extraction_chunks(job["id"])[0]["attempt_count"] == 1
    assert provider.structured_calls == 1
    assert db.list_memories("pending") == []
    db.close()


@pytest.mark.asyncio
async def test_failed_conversation_provider_does_not_enqueue(tmp_path):
    class FailedConversationProvider(SyntheticExtractionProvider):
        async def generate(self, messages, temperature, max_output_tokens):
            raise RuntimeError("conversation provider failed")

    db = _db(tmp_path)
    session_id = db.create_session()
    orchestrator = ConversationOrchestrator(db, FailedConversationProvider(), _config())

    with pytest.raises(RuntimeError):
        await orchestrator.process_turn(session_id, "I felt nervous before the call.")
    assert db.list_extraction_jobs() == []
    db.close()


@pytest.mark.asyncio
async def test_source_deletion_during_provider_await_prevents_candidate_write(tmp_path):
    db = _db(tmp_path)
    session_id = db.create_session()
    gate = asyncio.Event()
    provider = SyntheticExtractionProvider(gate=gate)
    orchestrator = ConversationOrchestrator(db, provider, _config())
    text = "I felt nervous before the call."

    try:
        await orchestrator.process_turn(session_id, text)
        await asyncio.wait_for(provider.started.wait(), timeout=0.5)
        user = next(row for row in db.get_message_records(session_id) if row["role"] == "user")
        assert db.delete_source(user["id"], {"session_message"}) is True
    finally:
        gate.set()
        await orchestrator.close_extraction_worker()

    job = db.list_extraction_jobs()[0]
    assert job["status"] == "cancelled"
    assert db.list_memories("pending") == []
    db.close()


@pytest.fixture(autouse=True)
def _isolate_legacy_disabled_safety_fixture(monkeypatch):
    # These pre-existing tests isolate downstream, non-safety behavior.
    from tests.safety_fixture import isolate_disabled_safety_for_non_safety_test
    isolate_disabled_safety_for_non_safety_test(monkeypatch)
