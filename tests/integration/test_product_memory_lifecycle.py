"""Repeatable synthetic product-level architecture acceptance (A3)."""

import asyncio
import hashlib
import json
import re
import statistics
import sys
import time
import tracemalloc
from types import SimpleNamespace

import pytest

from psyche.conversation.orchestrator import ConversationOrchestrator
from psyche.memory.consolidation import SemanticConsolidator
from psyche.memory.durable_extraction import DurableExtractor
from psyche.memory.embeddings import MemoryEmbeddingService
from psyche.memory.extraction_worker import AsyncExtractionWorker
from psyche.memory.extractor import ExtractedMemory
from psyche.storage.database import Database


class ControlledLocalEmbeddings:
    """Deterministic synthetic vectors; not model-quality evidence."""

    provider_id = "a3-controlled-local"
    model_id = "a3-token-hash-v1"

    def embed(self, text):
        vector = [0.0] * 64
        for token in re.findall(r"[\w-]+", text.casefold()):
            slot = int.from_bytes(hashlib.sha256(token.encode()).digest()[:2], "big") % len(vector)
            vector[slot] += 1.0
        if not any(vector):
            vector[0] = 1.0
        return vector


class ControlledProviderBase:
    """Controlled conversation and extraction responses for the production path."""

    def __init__(self, metrics, *, emit_longitudinal=True):
        self.metrics = metrics
        self.emit_longitudinal = emit_longitudinal
        self.current_quote = ""
        self.last_payload = ""
        self.last_response = ""

    async def generate(self, messages, _temperature, _max_output_tokens):
        self.metrics["provider_calls"] += 1
        try:
            self.last_payload = "\n".join(message.content for message in messages)
            self.metrics["max_context_utf8_bytes"] = max(
                self.metrics["max_context_utf8_bytes"],
                len(self.last_payload.encode("utf-8")),
            )
            latest_user = next(message.content for message in reversed(messages) if message.role == "user")
            match = re.search(r"\[message_id=([^\]]+)\]", latest_user)
            assert match, "production provider payload must identify the current source message"
            source_id = match.group(1)
            statement = latest_user.split("] ", 1)[-1]
            exploration = None
            if self.emit_longitudinal:
                exploration = {"disclosures": [{"text": statement, "source_message_id": source_id}]}
            metadata = {
                "selected": "supportive",
                "rationale": "Controlled synthetic response.",
                "confidence": 0.8,
                "needs_clarification": False,
                "exploration": exploration,
            }
            self.last_response = f"<methodology>{json.dumps(metadata)}</methodology>Controlled synthetic reply."
            return self.last_response
        except Exception:
            self.metrics["failures"] += 1
            raise

    def extraction_item(self):
        return {
            "statement": self.current_quote,
            "evidence_quote": self.current_quote,
            "category": "behavior",
            "importance": 3,
            "claimant": "user",
            "epistemic_status": "user_reported",
            "source_stance": "asserted",
            "extraction_certainty": "clear",
            "recurrence": "single",
            "uncertainty": False,
        }


class ControlledModelProvider(ControlledProviderBase):
    """One controlled implementation returns constructed response models."""

    async def generate_structured(self, _messages, response_model):
        self.metrics["structured_calls"] += 1
        try:
            return response_model(items=[self.extraction_item()])
        except Exception:
            self.metrics["failures"] += 1
            raise


class ControlledMappingProvider(ControlledProviderBase):
    """Equivalent controlled implementation returns validated mapping output."""

    async def generate_structured(self, _messages, _response_model):
        self.metrics["structured_calls"] += 1
        try:
            return {"items": [self.extraction_item()]}
        except Exception:
            self.metrics["failures"] += 1
            raise


class ControlledConsolidationProvider:
    async def generate_structured(self, messages, response_model):
        payload = json.loads(messages[-1].content.split("\n", 1)[1])
        candidate = payload["candidate"]
        existing = payload["existing"][0]
        evidence = list(dict.fromkeys(candidate["source_ids"] + existing["source_ids"]))
        return response_model(items=[{
            "candidate_id": candidate["candidate_id"],
            "existing_memory_id": existing["existing_memory_id"],
            "classification": "RELATED",
            "rationale": "Controlled synthetic integration output.",
            "evidence_refs": evidence,
            "classifier_uncertainty": False,
            "classifier_certainty": "clear",
            "proposed_relation_type": "RELATED_TO",
        }])


def _config(data_dir):
    return SimpleNamespace(
        data_dir=data_dir,
        privacy=SimpleNamespace(cloud_processing_allowed=False),
        safety=SimpleNamespace(enabled=False),
        llm=SimpleNamespace(temperature=0.0, max_output_tokens=128),
        context=SimpleNamespace(
            safety_instructions_tokens=1200,
            methodology_tokens=700,
            profile_tokens=600,
            retrieved_memories_tokens=900,
            recent_conversation_tokens=500,
            max_recent_messages=8,
            active_context_tokens=200,
            exploration_tokens=700,
        ),
        retrieval=SimpleNamespace(
            weights=None,
            max_memories=4,
            semantic_enabled=True,
            lexical_weight=0.4,
            semantic_weight=0.6,
            graph_neighbors=0,
        ),
        embeddings=None,
        longitudinal=SimpleNamespace(enabled=True),
    )


def _directory_size(path):
    return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())


@pytest.mark.acceptance
@pytest.mark.skipif(sys.platform != "win32", reason="Encrypted storage requires Windows DPAPI")
def test_memory_lifecycle_at_100_sessions(tmp_path):
    """Establish capacity on the production composition path."""
    _assert_a3_lifecycle(tmp_path, ControlledModelProvider, session_count=100)


@pytest.mark.skipif(sys.platform != "win32", reason="Encrypted storage requires Windows DPAPI")
def test_mapping_response_preserves_memory_lifecycle(tmp_path):
    """Exercise the same durable lifecycle with legacy mapping responses."""
    # Eight sessions cover both longitudinal seeds and make the top-four
    # retrieval check selective. Scale is covered by the 100-session case.
    _assert_a3_lifecycle(tmp_path, ControlledMappingProvider, session_count=8)


def _assert_a3_lifecycle(tmp_path, provider_type, *, session_count):
    data_dir = tmp_path / "data"
    db = Database(data_dir)
    controlled_embeddings = ControlledLocalEmbeddings()
    db.embedding_provider = controlled_embeddings
    embedding_service = MemoryEmbeddingService(db, controlled_embeddings)
    config = _config(data_dir)
    metrics = {
        "provider_calls": 0,
        "structured_calls": 0,
        "max_context_utf8_bytes": 0,
        "failures": 0,
    }
    db_size_before = _directory_size(data_dir)
    tracemalloc.start()
    retrieval_ms = []
    item_ids = []
    source_ids = []
    first_orchestrator = None
    first_provider = None

    for index in range(session_count):
        session_id = db.create_session()
        statement = f"A3 synthetic session {index:03d} records a short pause after synthetic work."
        provider = provider_type(metrics, emit_longitudinal=index < 2)
        orchestrator = ConversationOrchestrator(db, provider, config)
        response = asyncio.run(orchestrator.process_turn(session_id, statement))
        assert response == "Controlled synthetic reply."
        source_id = orchestrator._exploration_lifecycle._current_user_message_id
        assert source_id
        source_ids.append(source_id)

        provider.current_quote = statement
        extractor = DurableExtractor(provider, db, chunk_size=1000)
        result = asyncio.run(extractor.process_source(
            "session_message", source_id, statement, cloud_processing_allowed=True,
            retry_backoff_seconds=0, require_source=True,
        ))
        assert result["added"] == 1
        candidates = [row for row in db.list_memories("pending") if row[2] == statement]
        assert len(candidates) == 1
        memory_id = candidates[0][0]
        assert db.set_memory_status(memory_id, "approved")
        assert embedding_service.embed_memory(memory_id)
        item_ids.append(memory_id)
        db.end_session(session_id)

        if index == 0:
            first_orchestrator = orchestrator
            first_provider = provider

    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert len(db.list_longitudinal_items()) == 2
    assert len(set(item_ids)) == session_count
    approved_count, distinct_count = db.conn.execute(
        "SELECT COUNT(*), COUNT(DISTINCT statement) FROM memories WHERE status='approved'",
    ).fetchone()
    assert (approved_count, distinct_count) == (session_count, session_count)

    for index, memory_id in enumerate(item_ids):
        query = f"short pause synthetic work session {index:03d}"
        started = time.perf_counter_ns()
        retrieved = db.search_memories(
            query, embedding_provider=controlled_embeddings, semantic=True,
            generate_missing_embeddings=False, lexical_weight=0.4, semantic_weight=0.6,
            limit=4,
        )
        retrieval_ms.append((time.perf_counter_ns() - started) / 1_000_000)
        assert memory_id in {row[0] for row in retrieved}

    # Consolidation uses the production classifier/review/apply path and controlled output.
    consolidation_source = db.import_document(
        "a3-synthetic-note.md", "A3 synthetic related note.", "a3-synthetic-note-hash",
    )
    candidate_id = db.add_memory(
        "A3 synthetic related note.", "behavior", consolidation_source, status="pending",
    )
    assert db.set_memory_status(candidate_id, "approved")
    assert embedding_service.embed_memory(candidate_id)
    proposals = asyncio.run(SemanticConsolidator(
        ControlledConsolidationProvider(), db,
    ).classify_candidate(candidate_id, cloud_processing_allowed=True))
    assert len(proposals) == 1
    proposal_id = proposals[0]["id"]
    assert db.review_consolidation_proposal(proposal_id, True)
    assert db.apply_consolidation_proposal(proposal_id)
    relations = [item for item in db.get_memory_relations(candidate_id) if item[0]]
    accepted = next(item for item in relations if item[11] == "accepted")
    related_id = accepted[3] if accepted[1] == candidate_id else accepted[1]
    graph_results = db.search_memories(
        "A3 synthetic related note", embedding_provider=controlled_embeddings,
        semantic=True, generate_missing_embeddings=False, graph_neighbors=1, limit=4,
    )
    assert any(row[0] == candidate_id for row in graph_results)
    assert any(row[0] == related_id for row in graph_results)

    # Correction replaces the approved representation and its vector.
    corrected_text = "A3 corrected synthetic pause after synthetic work."
    corrected_id = db.correct_memory(item_ids[1], corrected_text)
    assert corrected_id and db.get_memory_embedding(item_ids[1]) is None
    assert embedding_service.embed_memory(corrected_id)
    assert db.get_memory_embedding(corrected_id) is not None

    # Delete through a separate SQLCipher handle while the original orchestrator
    # still holds its prior ExplorationState. Inspect the subsequent real payload.
    invalidated_marker = "A3 synthetic session 000 records a short pause after synthetic work."
    assert invalidated_marker in str(first_orchestrator.last_exploration)
    external_db = Database(data_dir)
    assert external_db.delete_source(source_ids[0], {"session_message"})
    external_db.close()
    persisted_exploration = json.dumps(db.get_exploration_state(first_orchestrator._exploration_lifecycle._current_session_id))
    assert source_ids[0] not in persisted_exploration
    assert invalidated_marker not in persisted_exploration
    followup = asyncio.run(first_orchestrator.process_turn(
        first_orchestrator._exploration_lifecycle._current_session_id,
        "A3 clean follow-up without the deleted source detail.",
    ))
    assert followup == "Controlled synthetic reply."
    assert invalidated_marker not in first_provider.last_payload
    assert db.get_memory(item_ids[0])["status"] == "deleted"
    assert db.get_memory_embedding(item_ids[0]) is None
    assert db.get_memory(corrected_id)["status"] == "approved"
    assert db.get_memory_embedding(corrected_id) is not None

    # Restart establishes that correction/deletion and extraction/review state are durable.
    expected_size = _directory_size(data_dir)
    db.close()
    restarted = Database(data_dir)
    assert restarted.get_memory(item_ids[0])["status"] == "deleted"
    assert restarted.get_memory_embedding(item_ids[0]) is None
    assert restarted.get_memory(corrected_id)["status"] == "approved"
    assert restarted.get_memory_embedding(corrected_id) is not None
    assert len(restarted.list_longitudinal_items()) == 2  # surviving session 001 + clean follow-up
    assert any(row[0] == corrected_id for row in restarted.search_memories(
        corrected_text, embedding_provider=controlled_embeddings,
        semantic=True, generate_missing_embeddings=False, limit=100,
    ))
    restarted.close()

    p95_ms = statistics.quantiles(retrieval_ms, n=20)[18]
    growth_bytes = expected_size - db_size_before
    assert p95_ms < 250.0
    assert metrics["max_context_utf8_bytes"] < 128 * 1024
    assert peak_bytes < 128 * 1024 * 1024
    assert growth_bytes < 8 * 1024 * 1024
    assert metrics["failures"] == 0
    assert metrics["provider_calls"] == session_count + 1
    assert metrics["structured_calls"] == session_count

    print(json.dumps({
        "a3_provider": provider_type.__name__,
        "sessions": session_count,
        "storage_growth_bytes": growth_bytes,
        "retrieval_latency_p95_ms": round(p95_ms, 3),
        "max_provider_context_utf8_bytes": metrics["max_context_utf8_bytes"],
        "python_tracemalloc_peak_bytes": peak_bytes,
        "provider_failures": metrics["failures"],
        "approved_duplicate_records": approved_count - distinct_count,
        "conversation_provider_calls": metrics["provider_calls"],
        "controlled_extraction_calls": metrics["structured_calls"],
    }, sort_keys=True))


@pytest.mark.skipif(sys.platform != "win32", reason="Encrypted storage requires Windows DPAPI")
def test_provider_failure_interruption_restart_and_worker_shutdown(tmp_path):
    """Verify deferred known failure recovery, uncertain interruption quarantine, and worker shutdown."""
    db = Database(tmp_path / "data")
    statement = "Synthetic recovery routine records a short pause after demanding work."
    session_id = db.create_session()
    source_id = db.add_message(session_id, "user", statement)
    provider_metrics = {"failures": 0, "calls": 0}

    class FailOnceProvider:
        async def generate_structured(self, _messages, response_model):
            provider_metrics["calls"] += 1
            if provider_metrics["calls"] == 1:
                provider_metrics["failures"] += 1
                raise RuntimeError("synthetic controlled provider outage")
            return response_model(items=[ExtractedMemory(
                statement=statement,
                evidence_quote=statement,
                category="behavior",
                importance=3,
                claimant="user",
                epistemic_status="user_reported",
                source_stance="asserted",
                extraction_certainty="clear",
                recurrence="single",
                uncertainty=False,
            )])

    provider = FailOnceProvider()
    extractor = DurableExtractor(provider, db, chunk_size=1000)
    failed_once_job = extractor.create_job("session_message", source_id, statement)
    deferred = asyncio.run(extractor.process_job(
        failed_once_job, cloud_processing_allowed=True, retry_backoff_seconds=0,
        require_source=True,
    ))
    assert deferred["chunks_retried"] == 0
    assert deferred["chunks_failed"] == 1
    assert db.get_extraction_job(failed_once_job)["status"] == "failed"
    assert provider_metrics == {"failures": 1, "calls": 1}
    retried = asyncio.run(extractor.process_job(
        failed_once_job, cloud_processing_allowed=True, retry_backoff_seconds=0,
        require_source=True,
    ))
    assert retried["chunks_completed"] == 1
    assert provider_metrics == {"failures": 1, "calls": 2}
    assert db.get_extraction_job(failed_once_job)["status"] == "completed"

    interrupted_session = db.create_session()
    interrupted_source = db.add_message(interrupted_session, "user", statement)

    class RestartProvider:
        """Same provider identity before and after restart; only behavior changes."""

        def __init__(self, *, block=False):
            self.block = block
            self.started = asyncio.Event()

        async def generate_structured(self, _messages, response_model):
            if self.block:
                self.started.set()
                await asyncio.Event().wait()
            return response_model(items=[ExtractedMemory(
                statement=statement,
                evidence_quote=statement,
                category="behavior",
                importance=3,
                claimant="user",
                epistemic_status="user_reported",
                source_stance="asserted",
                extraction_certainty="clear",
                recurrence="single",
                uncertainty=False,
            )])

    blocking_provider = RestartProvider(block=True)
    interrupted_extractor = DurableExtractor(blocking_provider, db, chunk_size=1000)
    interrupted_job = interrupted_extractor.create_job("session_message", interrupted_source, statement)

    async def cancel_and_restart():
        task = asyncio.create_task(interrupted_extractor.process_job(
            interrupted_job, cloud_processing_allowed=True, require_source=True,
        ))
        started_task = asyncio.create_task(blocking_provider.started.wait())
        try:
            done, _ = await asyncio.wait(
                {task, started_task}, timeout=15, return_when=asyncio.FIRST_COMPLETED,
            )
            if task in done:
                await task  # Surface an early extraction exception rather than hanging.
                pytest.fail("Extraction completed before reaching the blocking provider")
            assert started_task in done, "Extraction did not reach the blocking provider within 15s"
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert db.get_extraction_job(interrupted_job)["status"] == "running"
        finally:
            started_task.cancel()
            task.cancel()
            await asyncio.gather(started_task, task, return_exceptions=True)
            db.close()

        recovered_db = Database(tmp_path / "data")
        try:
            restarted = RestartProvider()
            async def no_replay(*_args, **_kwargs):
                pytest.fail("An uncertain interrupted extraction must not be replayed")
            restarted.generate_structured = no_replay
            recovered_extractor = DurableExtractor(restarted, recovered_db, chunk_size=1000)
            worker = AsyncExtractionWorker(recovered_extractor)
            worker.start()
            await asyncio.wait_for(worker.close(), timeout=15)
            assert recovered_db.get_extraction_job(interrupted_job)["status"] == "permanent_failed"
            assert recovered_db.get_extraction_chunks(interrupted_job)[0]["status"] == "permanent_failed"
            assert recovered_db.get_extraction_job(interrupted_job)["last_error"] == "interrupted_provider_completion_unknown"
            assert recovered_db.get_extraction_job(interrupted_job)["completed_chunks"] == 0
        finally:
            recovered_db.close()

    asyncio.run(cancel_and_restart())
    print(json.dumps({
        "a3_resilience": "deferred-provider-recovery/interruption/restart/worker-shutdown",
        "controlled_provider_failures": provider_metrics["failures"],
        "controlled_provider_calls": provider_metrics["calls"],
        "retried_job": "completed",
        "interrupted_job_after_restart": "permanent_failed_unknown_no_replay",
        "worker_shutdown": "drained and released ownership",
    }, sort_keys=True))


@pytest.fixture(autouse=True)
def _isolate_legacy_disabled_safety_fixture(monkeypatch):
    # These pre-existing tests isolate downstream, non-safety behavior.
    from tests.safety_fixture import isolate_disabled_safety_for_non_safety_test
    isolate_disabled_safety_for_non_safety_test(monkeypatch)
