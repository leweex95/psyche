import asyncio
import json
import sqlite3
import sys
from pathlib import Path

import pytest

from psyche.memory.durable_extraction import DurableExtractor
from psyche.memory.extractor import ExtractedMemory, ExtractionResult
from psyche.memory.verification import (
    VERIFICATION_PROMPT_VERSION,
    ClaimVerificationVerdict,
    VerificationBatchResponse,
    VerificationResult,
)
from psyche.storage.database import Database


pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Encrypted storage requires Windows DPAPI")


class ChunkAwareProvider:
    def __init__(self):
        self.calls = 0

    async def generate_structured(self, messages, response_model):
        self.calls += 1
        user = messages[-1].content
        chunk = json.loads(user.split("inside it:\n", 1)[1])
        quote = chunk.strip()[:40]
        if len(quote) < 10:
            quote = (chunk.strip() + " " * 10)[:40]
        return ExtractionResult(items=[ExtractedMemory(
            statement=quote + ".",
            evidence_quote=quote,
            category="belief",
            importance=3,
            claimant="user",
            epistemic_status="user_reported",
            source_stance="asserted",
            extraction_certainty="clear",
            recurrence="unknown",
            uncertainty=False,
        )])


def make_db(tmp_path: Path) -> Database:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return Database(data_dir)


def test_prompt_version_selects_versioned_system_prompt(tmp_path: Path):
    db = make_db(tmp_path)
    seen: list[str] = []

    class CapturingProvider:
        async def generate_structured(self, messages, response_model):
            seen.append(messages[0].content)
            chunk = json.loads(messages[-1].content.split("inside it:\n", 1)[1])
            quote = chunk.strip()[:40]
            if len(quote) < 10:
                quote = (chunk.strip() + " " * 10)[:40]
            return ExtractionResult(items=[ExtractedMemory(
                statement=quote + ".",
                evidence_quote=quote,
                category="behavior",
                importance=3,
                claimant="user",
                epistemic_status="user_reported",
                source_stance="asserted",
                extraction_certainty="clear",
                recurrence="recurring",
                uncertainty=False,
            )])

    text = "I often pause before replying to difficult messages."
    for version in ("extraction-v8.1", "extraction-v8.2"):
        extractor = DurableExtractor(CapturingProvider(), db, chunk_size=100, prompt_version=version)
        job_id = extractor.create_job("session_message", f"src-{version}", text)
        asyncio.run(extractor.process_job(
            job_id, cloud_processing_allowed=True, retry_backoff_seconds=0, text=text,
        ))

    assert "Preserve meaning" not in seen[0]
    assert "Preserve meaning" in seen[1]
    assert seen[0] != seen[1]
    db.close()


def test_context_bearing_evidence_span_is_persisted_exactly(tmp_path: Path):
    db = make_db(tmp_path)
    text = "When the meeting runs long, I stop contributing and later replay everything I said."
    quote = "When the meeting runs long, I stop contributing"

    class ContextProvider:
        async def generate_structured(self, messages, response_model):
            return ExtractionResult(items=[ExtractedMemory(
                statement=quote + ".",
                evidence_quote=quote,
                category="behavior",
                importance=3,
                claimant="user",
                epistemic_status="user_reported",
                source_stance="asserted",
                extraction_certainty="clear",
                recurrence="recurring",
                uncertainty=False,
            )])

    extractor = DurableExtractor(ContextProvider(), db, chunk_size=200)
    asyncio.run(extractor.process_source("session_message", "context-source", text, require_source=False))
    pending = db.list_memories("pending")
    assert len(pending) == 1
    source_span = db.get_memory_sources(pending[0][0])[0][2]
    start, end = map(int, source_span.removeprefix("char:").split("-"))
    assert text[start:end] == quote
    assert "When the meeting runs long" in text[start:end]
    db.close()


def test_successful_multi_chunk_extraction_and_idempotence(tmp_path: Path):
    db = make_db(tmp_path)
    provider = ChunkAwareProvider()
    extractor = DurableExtractor(provider, db, chunk_size=40)
    text = "Alpha belief about morning routines. " * 3 + "Beta belief about evening rest. " * 3
    job_id = extractor.create_job("document", "doc-1", text)
    assert job_id
    first = asyncio.run(extractor.process_job(job_id, cloud_processing_allowed=True, retry_backoff_seconds=0, text=text))
    assert first["chunks_processed"] >= 2
    assert first["added"] + first["linked"] == first["chunks_processed"]
    assert first["rejected"] == 0
    job = db.get_extraction_job(job_id)
    assert job["status"] == "completed"
    assert job["completed_chunks"] == job["total_chunks"]
    pending = db.list_memories("pending")
    assert len(pending) == first["added"]
    # Idempotent reprocessing: no new provider calls for committed chunks.
    calls_before = provider.calls
    second = asyncio.run(extractor.process_job(job_id, cloud_processing_allowed=True, retry_backoff_seconds=0, text=text))
    assert provider.calls == calls_before
    assert second["chunks_processed"] == 0
    assert second["added"] == 0
    db.close()


def test_retry_recovers_after_successful_chunks(tmp_path: Path):
    db = make_db(tmp_path)
    calls = {"n": 0}

    class FailingProvider:
        async def generate_structured(self, messages, response_model):
            calls["n"] += 1
            if calls["n"] == 3:
                raise RuntimeError("temporary provider failure")
            user = messages[-1].content
            chunk = json.loads(user.split("inside it:\n", 1)[1])
            quote = chunk.strip()[:40]
            if len(quote) < 10:
                quote = (chunk.strip() + " " * 10)[:40]
            return ExtractionResult(items=[ExtractedMemory(
                statement=quote + ".",
                evidence_quote=quote,
                category="belief",
                importance=3,
                claimant="user",
                epistemic_status="user_reported",
                source_stance="asserted",
                extraction_certainty="clear",
                recurrence="unknown",
                uncertainty=False,
            )])

    provider = FailingProvider()
    extractor = DurableExtractor(provider, db, chunk_size=40)
    text = "Alpha belief about morning routines. " * 3 + "Beta belief about evening rest. " * 3 + "Gamma belief about weekend planning. " * 3
    job_id = extractor.create_job("document", "doc-2", text)
    assert db.get_extraction_job(job_id)["total_chunks"] >= 3
    failed = asyncio.run(extractor.process_job(job_id, cloud_processing_allowed=True, retry_backoff_seconds=0, text=text))
    assert failed["chunks_retried"] == 0
    assert failed["chunks_failed"] == 1
    job = db.get_extraction_job(job_id)
    assert job["completed_chunks"] >= 2
    assert job["status"] == "failed"

    # Retryable provider failures resume explicitly; completed chunks are not called again.
    calls_before_resume = calls["n"]
    resumed = asyncio.run(extractor.process_job(job_id, cloud_processing_allowed=True, retry_backoff_seconds=0, text=text))
    assert calls["n"] == calls_before_resume + 1
    assert db.get_extraction_job(job_id)["status"] == "completed"
    assert resumed["chunks_completed"] == job["total_chunks"]
    db.close()


def test_invalid_structured_output_marks_failed(tmp_path: Path):
    db = make_db(tmp_path)

    class BadProvider:
        async def generate_structured(self, messages, response_model):
            return {"items": [{"statement": "too short"}]}

    provider = BadProvider()
    extractor = DurableExtractor(provider, db, chunk_size=40, max_attempts=1)
    text = "Alpha belief about morning routines. " * 3
    job_id = extractor.create_job("document", "doc-3", text)
    result = asyncio.run(extractor.process_job(job_id, cloud_processing_allowed=True, retry_backoff_seconds=0, text=text))
    assert result["chunks_permanent_failed"] >= 1
    job = db.get_extraction_job(job_id)
    assert job["status"] == "permanent_failed"
    chunk = db.get_extraction_chunks(job_id)[0]
    assert chunk["status"] == "permanent_failed"
    db.close()


def test_retry_exhaustion(tmp_path: Path):
    db = make_db(tmp_path)

    class AlwaysFailProvider:
        calls = 0

        async def generate_structured(self, messages, response_model):
            self.calls += 1
            raise RuntimeError("provider down")

    provider = AlwaysFailProvider()
    extractor = DurableExtractor(provider, db, chunk_size=40, max_attempts=3)
    text = "Alpha belief about morning routines. " * 3
    job_id = extractor.create_job("document", "doc-4", text)
    for _ in range(3):
        result = asyncio.run(extractor.process_job(
            job_id, cloud_processing_allowed=True, retry_backoff_seconds=0, text=text,
        ))
    assert result["chunks_permanent_failed"] >= 1
    assert result["chunks_failed"] >= 1
    assert db.get_extraction_job(job_id)["status"] == "permanent_failed"
    assert db.get_extraction_chunks(job_id)[0]["attempt_count"] == 3
    assert provider.calls == sum(chunk["attempt_count"] for chunk in db.get_extraction_chunks(job_id))
    db.close()


def test_recoverable_validation_retry_is_corrective_and_transactional(tmp_path: Path):
    db = make_db(tmp_path)
    text = "I often pause before replying when I feel unsure."
    quote = "I often pause before replying"
    valid = {
        "statement": "I often pause before replying.",
        "evidence_quote": quote,
        "category": "behavior",
        "importance": 3,
        "claimant": "user",
        "epistemic_status": "user_reported",
        "source_stance": "tentative",
        "extraction_certainty": "clear",
        "recurrence": "recurring",
        "uncertainty": True,
    }

    class RecoveringProvider:
        calls = []

        async def generate_structured(self, messages, response_model):
            self.calls.append(messages)
            if len(self.calls) == 1:
                invalid = dict(valid)
                del invalid["source_stance"]
                return {"items": [invalid]}
            return {"items": [valid]}

    provider = RecoveringProvider()
    extractor = DurableExtractor(provider, db, chunk_size=1000, max_attempts=3)
    job_id = extractor.create_job("session_message", "msg-retry", text)
    result = asyncio.run(extractor.process_job(
        job_id, cloud_processing_allowed=True, retry_backoff_seconds=0, text=text,
    ))

    assert result["chunks_retried"] == 1
    assert result["chunks_processed"] == 1
    assert len(provider.calls) == 2
    assert "Corrective retry" in provider.calls[1][-1].content
    chunk = db.get_extraction_chunks(job_id)[0]
    assert chunk["attempt_count"] == 2
    assert chunk["status"] == "completed"
    pending = db.list_memories("pending")
    assert len(pending) == 1
    stored = db.get_memory(pending[0][0])
    assert stored["source_stance"] == "tentative"
    assert stored["extraction_certainty"] == "clear"
    assert stored["recurrence"] == "recurring"
    assert stored["epistemic_status"] == "user_reported"
    source_span = db.get_memory_sources(pending[0][0])[0][2]
    start, end = map(int, source_span.removeprefix("char:").split("-"))
    assert text[start:end] == quote
    db.close()


def test_invalid_evidence_retries_before_any_chunk_write(tmp_path: Path):
    db = make_db(tmp_path)
    text = "I often pause before replying when I feel unsure."
    valid = {
        "statement": "I often pause before replying.",
        "evidence_quote": "I often pause before replying",
        "category": "behavior",
        "importance": 3,
        "claimant": "user",
        "epistemic_status": "user_reported",
        "source_stance": "tentative",
        "extraction_certainty": "clear",
        "recurrence": "recurring",
        "uncertainty": True,
    }

    class EvidenceProvider:
        calls = 0

        async def generate_structured(self, messages, response_model):
            self.calls += 1
            if self.calls == 1:
                invalid = dict(valid, evidence_quote="A fabricated evidence quote")
                return response_model(items=[valid, invalid])
            return response_model(items=[valid])

    provider = EvidenceProvider()
    extractor = DurableExtractor(provider, db, chunk_size=1000, max_attempts=2)
    job_id = extractor.create_job("session_message", "msg-evidence-retry", text)
    result = asyncio.run(extractor.process_job(
        job_id, cloud_processing_allowed=True, retry_backoff_seconds=0, text=text,
    ))
    assert result["chunks_retried"] == 1
    assert provider.calls == 2
    assert len(db.list_memories("pending")) == 1
    assert db.get_extraction_chunks(job_id)[0]["status"] == "completed"
    db.close()


def test_persistence_failure_rolls_back_partial_chunk_before_retry(tmp_path: Path):
    db = make_db(tmp_path)
    text = "I feel tense before meetings. I take a walk afterward."
    items = [
        {
            "statement": "I feel tense before meetings.",
            "evidence_quote": "I feel tense before meetings.",
            "category": "emotion", "importance": 3, "claimant": "user",
            "epistemic_status": "user_reported", "source_stance": "asserted",
            "extraction_certainty": "clear", "recurrence": "single", "uncertainty": False,
        },
        {
            "statement": "I take a walk afterward.",
            "evidence_quote": "I take a walk afterward.",
            "category": "behavior", "importance": 3, "claimant": "user",
            "epistemic_status": "user_reported", "source_stance": "asserted",
            "extraction_certainty": "clear", "recurrence": "single", "uncertainty": False,
        },
    ]

    class TwoItemProvider:
        calls = 0

        async def generate_structured(self, messages, response_model):
            self.calls += 1
            return response_model(items=items)

    original_add = db.add_memory_with_provenance
    write_count = 0

    def fail_second_write(*args, **kwargs):
        nonlocal write_count
        write_count += 1
        if write_count == 2:
            raise sqlite3.OperationalError("synthetic transaction failure")
        return original_add(*args, **kwargs)

    db.add_memory_with_provenance = fail_second_write
    provider = TwoItemProvider()
    extractor = DurableExtractor(provider, db, chunk_size=1000, max_attempts=2)
    job_id = extractor.create_job("session_message", "msg-atomic", text)
    result = asyncio.run(extractor.process_job(
        job_id, cloud_processing_allowed=True, retry_backoff_seconds=0, text=text,
    ))
    assert result["chunks_retried"] == 0
    assert result["chunks_failed"] == 1
    assert result["added"] == 0
    assert provider.calls == 1
    assert db.list_memories("pending") == []
    resumed = asyncio.run(extractor.process_job(
        job_id, cloud_processing_allowed=True, retry_backoff_seconds=0, text=text,
    ))
    assert resumed["added"] == 2
    assert provider.calls == 2
    assert len(db.list_memories("pending")) == 2
    assert db.get_extraction_chunks(job_id)[0]["status"] == "completed"
    db.close()


def test_valid_empty_output_is_completed_without_retry(tmp_path: Path):
    db = make_db(tmp_path)

    class EmptyProvider:
        calls = 0

        async def generate_structured(self, messages, response_model):
            self.calls += 1
            return ExtractionResult(items=[])

    provider = EmptyProvider()
    extractor = DurableExtractor(provider, db, chunk_size=1000, max_attempts=3)
    text = "The weather is pleasant today."
    job_id = extractor.create_job("imported_document", "doc-empty", text)
    result = asyncio.run(extractor.process_job(
        job_id, cloud_processing_allowed=True, retry_backoff_seconds=0, text=text,
    ))
    assert provider.calls == 1
    assert result["chunks_retried"] == 0
    assert db.get_extraction_job(job_id)["status"] == "completed"
    assert db.get_extraction_chunks(job_id)[0]["attempt_count"] == 1
    assert db.list_memories("pending") == []
    db.close()


def test_synthetic_language_fixtures_persist_metadata_and_empty_output(tmp_path: Path):
    fixture_root = Path(__file__).resolve().parents[2] / "evals" / "extraction_fixtures"
    fixtures = []
    for name in ("development.json", "independent_validation.json"):
        fixtures.extend(json.loads((fixture_root / name).read_text(encoding="utf-8"))["cases"])

    class FixtureProvider:
        def __init__(self, expected):
            self.expected = expected
            self.calls = 0

        async def generate_structured(self, messages, response_model):
            self.calls += 1
            items = [] if self.expected is None else [self.expected]
            return response_model(items=items)

    for case in fixtures:
        db = make_db(tmp_path / case["id"])
        provider = FixtureProvider(case["expected"])
        extractor = DurableExtractor(provider, db, chunk_size=1000)
        result = asyncio.run(extractor.process_source(
            case["source_type"], case["id"], case["text"],
            cloud_processing_allowed=True, retry_backoff_seconds=0, require_source=False,
        ))
        assert result["chunks_processed"] == 1
        assert provider.calls == 1
        memories = db.list_memories("pending")
        expected = case["expected"]
        assert len(memories) == int(expected is not None)
        if expected is not None:
            stored = db.get_memory(memories[0][0])
            for field in (
                "claimant", "epistemic_status", "source_stance",
                "extraction_certainty", "recurrence",
            ):
                assert stored[field] == expected[field]
            source = db.get_memory_sources(memories[0][0])[0][2]
            start, end = map(int, source.removeprefix("char:").split("-"))
            assert case["text"][start:end] == expected["evidence_quote"]
        db.close()


@pytest.mark.parametrize("change", ["text", "chunk_size", "prompt_version"])
def test_resume_rejects_changed_input_or_configuration_before_provider_call(tmp_path, change):
    db = make_db(tmp_path)
    provider = ChunkAwareProvider()
    text = "Alpha belief about morning routines. " * 3
    extractor = DurableExtractor(provider, db, chunk_size=40)
    job_id = extractor.create_job("document", "resume-identity", text)
    original_chunks = db.get_extraction_chunks(job_id)
    try:
        resume_text = text
        if change == "text":
            resume_text = text.replace("Alpha", "Omega")
        elif change == "chunk_size":
            extractor = DurableExtractor(provider, db, chunk_size=80)
        else:
            extractor = DurableExtractor(provider, db, chunk_size=40, prompt_version="extraction-v8.2")
        with pytest.raises(ValueError, match="input or configuration changed"):
            asyncio.run(extractor.process_job(job_id, text=resume_text, retry_backoff_seconds=0))
        assert provider.calls == 0
        assert db.get_extraction_job(job_id)["status"] == "pending"
        assert db.get_extraction_chunks(job_id) == original_chunks
        assert not db.list_memories()
    finally:
        db.close()


def test_explicit_resume_text_must_match_required_stored_source(tmp_path):
    db = make_db(tmp_path)
    provider = ChunkAwareProvider()
    original = "Alpha belief about morning routines."
    replacement = "Omega belief about morning routines."
    doc_id = db.import_document("synthetic.txt", original, "resume-source-hash")
    extractor = DurableExtractor(provider, db, chunk_size=100)
    job_id = extractor.create_job("imported_document", doc_id, replacement)
    try:
        with pytest.raises(ValueError, match="does not match the stored source"):
            asyncio.run(extractor.process_job(job_id, text=replacement, require_source=True))
        assert provider.calls == 0
        assert db.get_extraction_job(job_id)["status"] == "pending"
        assert not db.list_memories()
    finally:
        db.close()


def test_abandoned_running_recovery(tmp_path: Path):
    db = make_db(tmp_path)
    provider = ChunkAwareProvider()
    extractor = DurableExtractor(provider, db, chunk_size=40)
    text = "Alpha belief about morning routines. " * 3
    job_id = extractor.create_job("document", "doc-5", text)
    # Simulate an abandoned run.
    db.mark_extraction_job_running(job_id)
    chunks = db.get_extraction_chunks(job_id)
    db.mark_extraction_chunk_running(job_id, chunks[0]["chunk_index"])
    assert db.get_extraction_chunks(job_id)[0]["status"] == "running"
    db.recover_abandoned_extraction_jobs()
    assert db.get_extraction_chunks(job_id)[0]["status"] == "permanent_failed"
    assert db.get_extraction_job(job_id)["status"] == "permanent_failed"
    assert db.get_extraction_job(job_id)["last_error"] == "interrupted_provider_completion_unknown"
    calls = provider.calls
    asyncio.run(extractor.process_job(job_id, text=text, retry_backoff_seconds=0))
    assert provider.calls == calls
    db.close()


def test_source_deletion_cancels_job(tmp_path: Path):
    db = make_db(tmp_path)
    provider = ChunkAwareProvider()
    extractor = DurableExtractor(provider, db, chunk_size=40)
    text = "Alpha belief about morning routines. " * 3
    doc_id = db.import_document("source.txt", text, "hash-source-delete")
    assert doc_id is not None
    job_id = extractor.create_job("imported_document", doc_id, text)
    assert db.get_extraction_job(job_id) is not None
    assert db.delete_document(doc_id) is True
    assert db.get_extraction_job(job_id)["status"] == "cancelled"
    db.close()


def test_cloud_disabled_raises(tmp_path: Path):
    db = make_db(tmp_path)
    provider = ChunkAwareProvider()
    extractor = DurableExtractor(provider, db, chunk_size=40)
    text = "Alpha belief about morning routines. " * 3
    job_id = extractor.create_job("document", "doc-6", text)
    with pytest.raises(PermissionError):
        asyncio.run(extractor.process_job(job_id, cloud_processing_allowed=False, retry_backoff_seconds=0, text=text))
    with pytest.raises(PermissionError):
        asyncio.run(extractor.process_source(
            "imported_document", "doc-cloud-disabled", text, cloud_processing_allowed=False,
        ))
    assert db.find_extraction_job(
        "imported_document", "doc-cloud-disabled", extractor._fingerprint("imported_document", "doc-cloud-disabled", text),
    ) is None
    db.close()


def test_evidence_offsets_and_pending_status(tmp_path: Path):
    db = make_db(tmp_path)
    provider = ChunkAwareProvider()
    extractor = DurableExtractor(provider, db, chunk_size=1000)
    text = "I notice that I avoid conflict by leaving the room."
    job_id = extractor.create_job("document", "doc-7", text)
    asyncio.run(extractor.process_job(job_id, cloud_processing_allowed=True, retry_backoff_seconds=0, text=text))
    pending = db.list_memories("pending")
    assert len(pending) == 1
    sources = db.get_memory_sources(pending[0][0])
    assert sources[0][2].startswith("char:")
    assert pending[0][6] == "pending"
    db.close()


class VerificationAwareProvider:
    def __init__(self, *, verdict="supported", verification_error=None):
        self.verdict = verdict
        self.verification_error = verification_error
        self.extraction_calls = 0
        self.verification_calls = 0
        self.verification_started = asyncio.Event()
        self.verification_gate = None

    async def generate_structured(self, messages, response_model):
        if response_model is ExtractionResult:
            self.extraction_calls += 1
            user = messages[-1].content
            chunk = json.loads(user.split("inside it:\n", 1)[1])
            quote = chunk.strip()[:40]
            if len(quote) < 10:
                quote = (chunk.strip() + " " * 10)[:40]
            statement = quote + "."
            if self.verdict == "unsupported":
                statement = "I trust my colleague."
            return ExtractionResult(items=[ExtractedMemory(
                statement=statement,
                evidence_quote=quote,
                category="belief",
                importance=3,
                claimant="user",
                epistemic_status="user_reported",
                source_stance="asserted",
                extraction_certainty="clear",
                recurrence="unknown",
                uncertainty=False,
            )])
        self.verification_calls += 1
        self.verification_started.set()
        if self.verification_gate is not None:
            await asyncio.wait_for(self.verification_gate.wait(), timeout=15)
        if self.verification_error is not None:
            raise self.verification_error
        return VerificationBatchResponse(items=[ClaimVerificationVerdict(
            candidate_index=0,
            verdict=self.verdict,
            reasons=[f"scripted {self.verdict} verdict"],
        )])


def test_verification_quarantines_unsupported_candidate_before_persistence(tmp_path: Path):
    db = make_db(tmp_path)
    provider = VerificationAwareProvider(verdict="unsupported")
    extractor = DurableExtractor(
        provider, db, chunk_size=1000, verification_enabled=True,
    )
    text = "I do not trust my colleague."
    result = asyncio.run(extractor.process_source(
        "session_message", "msg-verification-unsupported", text,
        cloud_processing_allowed=True, retry_backoff_seconds=0, require_source=False,
    ))
    assert result["quarantined"] == 1
    assert result["rejected"] == 1
    assert result["added"] == 0
    assert db.list_memories("pending") == []
    assert provider.verification_calls == 1
    audit = db.list_verification_audits(source_id="msg-verification-unsupported")
    assert len(audit) == 1
    assert audit[0]["verdict"] == "unsupported"
    assert audit[0]["retryable"] is False
    db.close()


def test_rejected_candidate_does_not_resurface_under_a_new_extraction_fingerprint(tmp_path: Path):
    db = make_db(tmp_path)
    provider = VerificationAwareProvider(verdict="unsupported")
    original = DurableExtractor(
        provider, db, chunk_size=1000, verification_enabled=True,
        prompt_version="extraction-v8.1",
    )
    text = "I do not trust my colleague."
    first = asyncio.run(original.process_source(
        "session_message", "r3-same-source", text,
        retry_backoff_seconds=0, require_source=False,
    ))
    assert first["rejected"] == 1, original.get_status(first["job_id"])["job"]["last_error"]
    assert provider.verification_calls == 1

    reextractor = DurableExtractor(
        provider, db, chunk_size=1000, verification_enabled=True,
        prompt_version="extraction-v8.2",
    )
    second = asyncio.run(reextractor.process_source(
        "session_message", "r3-same-source", text,
        retry_backoff_seconds=0, require_source=False,
    ))
    assert second["rejected"] == 1
    assert provider.extraction_calls == 2
    assert provider.verification_calls == 1
    assert db.list_memories("pending") == []
    assert len(db.list_verification_audits(source_id="r3-same-source")) == 1
    db.close()


def test_user_rejected_memory_blocks_same_source_candidate_before_verification(tmp_path: Path):
    db = make_db(tmp_path)
    text = "I avoid conflict by leaving the room."
    source_id = db.import_document("r3-rejected-memory.md", text, "r3-rejected-memory")
    rejected_id = db.add_memory(
        text + ".", "belief", source_id, status="rejected",
        source_type="imported_document", source_span=f"char:0-{len(text)}",
    )
    provider = VerificationAwareProvider(verdict="supported")
    extractor = DurableExtractor(provider, db, chunk_size=1000, verification_enabled=True)

    result = asyncio.run(extractor.process_source(
        "imported_document", source_id, text,
        retry_backoff_seconds=0, require_source=True,
    ))

    assert result["added"] == 0
    assert result["rejected"] == 1
    assert provider.verification_calls == 0
    assert db.get_memory(rejected_id)["status"] == "rejected"
    assert db.list_verification_audits(source_id=source_id) == []
    assert db.list_memories("pending") == []
    db.close()


def test_verification_persists_supported_candidate_pending_review(tmp_path: Path):
    db = make_db(tmp_path)
    provider = VerificationAwareProvider(verdict="supported")
    extractor = DurableExtractor(
        provider, db, chunk_size=1000, verification_enabled=True,
    )
    text = "I avoid conflict by leaving the room."
    result = asyncio.run(extractor.process_source(
        "session_message", "msg-verification-supported", text,
        cloud_processing_allowed=True, retry_backoff_seconds=0, require_source=False,
    ))
    assert result["added"] == 1
    assert result["quarantined"] == 0
    pending = db.list_memories("pending")
    assert len(pending) == 1
    assert pending[0][6] == "pending"
    audit = db.list_verification_audits(pending[0][0])[0]
    assert audit["verdict"] == "supported"
    assert audit["candidate_version"]
    assert audit["source_id"] == "msg-verification-supported"
    assert audit["source_span"].startswith("char:")
    assert audit["prompt_version"] == VERIFICATION_PROMPT_VERSION
    assert "statement" not in audit and "candidate_text" not in audit
    db.close()


def test_verification_audit_is_invalidated_when_candidate_is_corrected(tmp_path: Path):
    db = make_db(tmp_path)
    provider = VerificationAwareProvider(verdict="supported")
    extractor = DurableExtractor(provider, db, chunk_size=1000, verification_enabled=True)
    result = asyncio.run(extractor.process_source(
        "session_message", "msg-verification-correction",
        "I avoid conflict by leaving the room.", retry_backoff_seconds=0, require_source=False,
    ))
    memory_id = db.list_memories("pending")[0][0]
    assert len(db.list_verification_audits(memory_id)) == 1
    corrected_id = db.correct_memory(memory_id, "I discuss conflict directly now.")
    assert corrected_id
    assert db.list_verification_audits(memory_id) == []
    invalidated = db.list_verification_audits(memory_id, include_invalidated=True)
    assert len(invalidated) == 1
    assert invalidated[0]["lifecycle"] == "invalidated"
    assert db.get_extraction_job(result["job_id"])["status"] == "completed"
    db.close()


def test_source_deletion_removes_completed_verification_audit(tmp_path: Path):
    db = make_db(tmp_path)
    text = "I avoid conflict by leaving the room."
    doc_id = db.import_document("verified-source.txt", text, "hash-verified-source")
    provider = VerificationAwareProvider(verdict="supported")
    extractor = DurableExtractor(provider, db, chunk_size=1000, verification_enabled=True)
    result = asyncio.run(extractor.process_source(
        "imported_document", doc_id, text, retry_backoff_seconds=0, require_source=True,
    ))
    memory_id = db.list_memories("pending")[0][0]
    assert db.list_verification_audits(memory_id)
    assert db.delete_document(doc_id) is True
    assert db.list_verification_audits(source_id=doc_id) == []
    assert db.get_memory(memory_id)["status"] == "deleted"
    assert db.get_extraction_job(result["job_id"])["status"] == "cancelled"
    db.close()


def test_partial_support_is_persisted_as_downgraded_pending_candidate(tmp_path: Path):
    db = make_db(tmp_path)
    provider = VerificationAwareProvider(verdict="partially_supported")
    extractor = DurableExtractor(
        provider, db, chunk_size=1000, verification_enabled=True,
    )
    text = "I avoid conflict by leaving the room."
    result = asyncio.run(extractor.process_source(
        "session_message", "msg-verification-partial", text,
        cloud_processing_allowed=True, retry_backoff_seconds=0, require_source=False,
    ))
    assert result["partially_supported"] == 1
    pending = db.list_memories("pending")
    assert len(pending) == 1
    stored = db.get_memory(pending[0][0])
    assert stored["uncertainty"] in {True, 1}
    assert stored["source_stance"] == "tentative"
    assert stored["extraction_certainty"] == "ambiguous"
    assert db.search_memories(text, semantic=False) == []
    assert db.set_memory_status(pending[0][0], "approved") is False
    assert db.list_memories("approved") == []
    assert db.review_partial_verification(pending[0][0], "Reviewed the unresolved qualifier.") is True
    assert db.set_memory_status(pending[0][0], "approved") is True
    assert len(db.list_memories("approved")) == 1
    assert db.search_memories(text, semantic=False)[0][0] == pending[0][0]
    db.close()


def test_partial_support_does_not_link_into_an_approved_memory(tmp_path: Path):
    db = make_db(tmp_path)
    text = "I avoid conflict by leaving the room."
    statement = text + "."
    approved_id, _, _ = db.add_memory_with_provenance(
        statement=statement, category="belief", source_id="prior-source",
        source_type="session_message", source_span="char:0-10",
    )
    assert db.set_memory_status(approved_id, "approved")
    provider = VerificationAwareProvider(verdict="partially_supported")
    extractor = DurableExtractor(provider, db, chunk_size=1000, verification_enabled=True)
    result = asyncio.run(extractor.process_source(
        "session_message", "msg-partial-approved-match", text,
        retry_backoff_seconds=0, require_source=False,
    ))
    pending = db.list_memories("pending")
    approved = db.list_memories("approved")
    assert result["partially_supported"] == 1
    assert len(pending) == 1 and pending[0][0] != approved_id
    assert len(approved) == 1 and approved[0][0] == approved_id
    assert db.list_verification_audits(approved_id) == []
    assert db.list_verification_audits(pending[0][0])[0]["verdict"] == "partially_supported"
    db.close()


def test_provider_failure_is_distinct_retryable_and_never_persists_candidates(tmp_path: Path):
    db = make_db(tmp_path)
    provider = VerificationAwareProvider(verification_error=RuntimeError("synthetic verification failure"))
    extractor = DurableExtractor(
        provider, db, chunk_size=1000, verification_enabled=True, max_attempts=2,
    )
    text = "I avoid conflict by leaving the room."
    result = asyncio.run(extractor.process_source(
        "session_message", "msg-verification-failure", text,
        cloud_processing_allowed=True, retry_backoff_seconds=0, require_source=False,
    ))
    assert result["chunks_failed"] == 1
    assert result["chunks_permanent_failed"] == 0
    assert db.list_memories("pending") == []
    assert db.get_extraction_job(result["job_id"])["status"] == "failed"
    audits = db.list_verification_audits(source_id="msg-verification-failure")
    assert len(audits) == 1
    assert all(audit["verdict"] == "provider_failure" for audit in audits)
    assert all(audit["retryable"] is True for audit in audits)
    assert all("synthetic verification failure" not in str(audit) for audit in audits)
    assert provider.verification_calls == 1
    db.close()


def test_transient_verification_failure_recovers_on_explicit_job_resume(tmp_path: Path):
    db = make_db(tmp_path)

    class RetryOnceProvider(VerificationAwareProvider):
        def __init__(self):
            super().__init__(verdict="supported")
            self.verification_calls = 0

        async def generate_structured(self, messages, response_model):
            if response_model is ExtractionResult:
                return await super().generate_structured(messages, response_model)
            self.verification_calls += 1
            if self.verification_calls == 1:
                raise RuntimeError("synthetic temporary provider failure")
            return VerificationBatchResponse(items=[ClaimVerificationVerdict(
                candidate_index=0,
                verdict="supported",
                reasons=["synthetic second-attempt support"],
            )])

    provider = RetryOnceProvider()
    extractor = DurableExtractor(
        provider, db, chunk_size=1000, verification_enabled=True, max_attempts=2,
    )
    result = asyncio.run(extractor.process_source(
        "session_message", "msg-verification-retry-once",
        "I avoid conflict by leaving the room.", retry_backoff_seconds=0, require_source=False,
    ))
    assert result["added"] == 0
    assert result["chunks_failed"] == 1
    assert provider.verification_calls == 1
    audits = db.list_verification_audits(source_id="msg-verification-retry-once")
    assert [audit["verdict"] for audit in audits] == ["provider_failure"]
    assert audits[0]["retryable"] is True
    recovered = asyncio.run(extractor.process_job(
        result["job_id"], cloud_processing_allowed=True, retry_backoff_seconds=0,
        require_source=False, text="I avoid conflict by leaving the room.",
    ))
    assert recovered["added"] == 1, recovered
    assert provider.verification_calls == 2
    audits = db.list_verification_audits(source_id="msg-verification-retry-once")
    assert [audit["verdict"] for audit in audits] == ["provider_failure", "supported"]
    assert audits[0]["retryable"] is False
    assert audits[1]["retryable"] is False
    db.close()


def test_source_deletion_during_verification_prevents_candidate_write(tmp_path: Path):
    db = make_db(tmp_path)
    text = "I avoid conflict by leaving the room."
    doc_id = db.import_document("verification-delete.txt", text, "hash-verification-delete")
    provider = VerificationAwareProvider(verdict="supported")
    provider.verification_gate = asyncio.Event()
    extractor = DurableExtractor(
        provider, db, chunk_size=1000, verification_enabled=True,
    )

    async def run():
        task = asyncio.create_task(extractor.process_source(
            "imported_document", doc_id, text,
            cloud_processing_allowed=True, retry_backoff_seconds=0, require_source=True,
        ))
        await asyncio.wait_for(provider.verification_started.wait(), timeout=1)
        assert db.delete_document(doc_id) is True
        provider.verification_gate.set()
        return await asyncio.wait_for(task, timeout=15)

    result = asyncio.run(run())
    assert result["added"] == 0
    assert db.list_memories("pending") == []
    assert db.get_extraction_job(result["job_id"])["status"] == "cancelled"
    assert db.list_verification_audits(source_id=doc_id) == []
    db.close()


def test_source_deletion_during_extraction_prevents_verification_and_write(tmp_path: Path):
    db = make_db(tmp_path)
    text = "I avoid conflict by leaving the room."
    doc_id = db.import_document("extraction-delete.txt", text, "hash-extraction-delete")

    class ExtractionGateProvider(VerificationAwareProvider):
        def __init__(self):
            super().__init__(verdict="supported")
            self.extraction_gate = asyncio.Event()
            self.extraction_started = asyncio.Event()

        async def generate_structured(self, messages, response_model):
            if response_model is ExtractionResult:
                self.extraction_started.set()
                await asyncio.wait_for(self.extraction_gate.wait(), timeout=15)
            return await super().generate_structured(messages, response_model)

    provider = ExtractionGateProvider()
    extractor = DurableExtractor(provider, db, chunk_size=1000, verification_enabled=True)

    async def run():
        task = asyncio.create_task(extractor.process_source(
            "imported_document", doc_id, text, retry_backoff_seconds=0, require_source=True,
        ))
        await asyncio.wait_for(provider.extraction_started.wait(), timeout=1)
        assert db.delete_document(doc_id) is True
        provider.extraction_gate.set()
        return await asyncio.wait_for(task, timeout=15)

    result = asyncio.run(run())
    assert result["added"] == 0
    assert provider.verification_calls == 0
    assert db.list_memories("pending") == []
    assert db.list_verification_audits(source_id=doc_id) == []
    assert db.get_extraction_job(result["job_id"])["status"] == "cancelled"
    db.close()


def test_source_deletion_at_candidate_persistence_guard_prevents_write(tmp_path: Path):
    db = make_db(tmp_path)
    text = "I avoid conflict by leaving the room."
    doc_id = db.import_document("persistence-delete.txt", text, "hash-persistence-delete")
    provider = VerificationAwareProvider(verdict="supported")

    class PersistenceGuardExtractor(DurableExtractor):
        source_checks = 0

        def source_exists(self, job):
            self.source_checks += 1
            if self.source_checks == 4:
                assert db.delete_document(doc_id) is True
                return False
            return super().source_exists(job)

    extractor = PersistenceGuardExtractor(
        provider, db, chunk_size=1000, verification_enabled=True,
    )
    result = asyncio.run(extractor.process_source(
        "imported_document", doc_id, text, retry_backoff_seconds=0, require_source=True,
    ))
    assert extractor.source_checks == 4
    assert result["added"] == 0
    assert db.list_memories("pending") == []
    assert db.list_verification_audits(source_id=doc_id) == []
    assert db.get_extraction_job(result["job_id"])["status"] == "cancelled"
    db.close()


class FixedUnsupportedVerifier:
    enabled = True

    async def verify_many(self, candidates, **kwargs):
        return [
            VerificationResult(
                status="unsupported", verdict="unsupported", supported=False,
                selective=True, reasons=["fixed unsupported verdict"],
            )
            for _ in candidates
        ]


def test_injected_verifier_is_authoritative_for_enabling_verification(tmp_path: Path):
    db = make_db(tmp_path)
    provider = VerificationAwareProvider(verdict="supported")
    extractor = DurableExtractor(
        provider, db, chunk_size=1000, verifier=FixedUnsupportedVerifier(),
    )
    text = "I avoid conflict by leaving the room."
    result = asyncio.run(extractor.process_source(
        "session_message", "msg-injected-verifier", text,
        cloud_processing_allowed=True, retry_backoff_seconds=0, require_source=False,
    ))
    assert result["quarantined"] == 1
    assert db.list_memories("pending") == []
    assert provider.verification_calls == 0
    db.close()


def test_completed_verification_is_not_repeated_on_restart(tmp_path: Path):
    db = make_db(tmp_path)
    provider = VerificationAwareProvider(verdict="supported")
    extractor = DurableExtractor(
        provider, db, chunk_size=1000, verification_enabled=True,
    )
    text = "I avoid conflict by leaving the room."
    first = asyncio.run(extractor.process_source(
        "session_message", "msg-verification-restart", text,
        cloud_processing_allowed=True, retry_backoff_seconds=0, require_source=False,
    ))
    assert first["added"] == 1
    audit_count = len(db.list_verification_audits(source_id="msg-verification-restart"))
    assert audit_count == 1
    extraction_calls = provider.extraction_calls
    verification_calls = provider.verification_calls
    data_dir = db.data_dir
    db.close()
    db = Database(data_dir)
    extractor = DurableExtractor(
        provider, db, chunk_size=1000, verification_enabled=True,
    )
    second = asyncio.run(extractor.process_job(
        first["job_id"], cloud_processing_allowed=True, retry_backoff_seconds=0,
    ))
    assert second["chunks_processed"] == 0
    assert provider.extraction_calls == extraction_calls
    assert provider.verification_calls == verification_calls
    assert len(db.list_memories("pending")) == 1
    assert len(db.list_verification_audits(source_id="msg-verification-restart")) == audit_count
    db.close()


@pytest.mark.parametrize("with_segments", [False, True])
def test_local_source_import_rolls_back_partial_candidates_and_retries_after_restart(tmp_path, monkeypatch, with_segments):
    from psyche.commands.imports import _import_source

    first = "I often feel anxious before important synthetic meetings."
    second = "I enjoy drawing landscapes during quiet synthetic weekends."
    content = first + " " + second
    segments = [{"start": 1.0, "end": 3.0, "text": first},
                {"start": 4.0, "end": 8.0, "text": second}] if with_segments else None
    db = make_db(tmp_path)
    original = db.add_memory_with_provenance
    calls = []

    def interrupted(*args, **kwargs):
        result = original(*args, **kwargs)
        calls.append(result)
        if len(calls) == 2:
            raise RuntimeError("synthetic import interruption")
        return result

    try:
        with monkeypatch.context() as patch:
            patch.setattr(db, "add_memory_with_provenance", interrupted)
            with pytest.raises(RuntimeError, match="synthetic import interruption"):
                _import_source(db, "synthetic.txt", content, "atomic-import-digest", segments)
        assert not db.documents()
        assert not db.list_memories()
        assert not db.has_document_hash("atomic-import-digest")
        assert db.conn.execute("SELECT COUNT(*) FROM document_segments").fetchone()[0] == 0
    finally:
        db.close()

    db = make_db(tmp_path)
    try:
        doc, added, linked, unchanged = _import_source(
            db, "synthetic.txt", content, "atomic-import-digest", segments,
        )
        assert (added, linked, unchanged) == (2, 0, 0)
        assert len(db.get_document_segments(doc)) == (2 if with_segments else 0)
        assert len(db.list_memories("pending")) == 2
        assert _import_source(db, "synthetic.txt", content, "atomic-import-digest", segments) is None
        assert len(db.documents()) == 1
        assert len(db.list_memories("pending")) == 2
    finally:
        db.close()


def test_ambiguous_provenance_never_persists_first_occurrence(tmp_path):
    db = make_db(tmp_path)
    quote = "I often pause before replying."
    text = f"My colleague said: {quote} I said: {quote}"

    class AmbiguousProvider:
        async def generate_structured(self, messages, response_model):
            return response_model(items=[{
                "statement": quote, "evidence_quote": quote,
                "category": "behavior", "importance": 3, "claimant": "user",
                "epistemic_status": "user_reported", "source_stance": "asserted",
                "extraction_certainty": "clear", "recurrence": "recurring",
                "uncertainty": False,
            }])

    try:
        extractor = DurableExtractor(AmbiguousProvider(), db, chunk_size=1000, max_attempts=1)
        job_id = extractor.create_job("document", "ambiguous-provenance", text)
        result = asyncio.run(extractor.process_job(
            job_id, cloud_processing_allowed=True, retry_backoff_seconds=0, text=text,
        ))
        assert result["chunks_permanent_failed"] == 1
        assert db.list_memories("pending") == []
    finally:
        db.close()
