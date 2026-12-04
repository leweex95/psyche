"""Portable durable chunk tests with SQLite and controlled provider responses."""

from contextlib import closing
import sqlite3

import pytest

from psyche.memory.durable_extraction import DurableExtractor
from psyche.memory.extractor import ExtractedMemory, ExtractionResult
from psyche.memory.verification import VerificationResult
from psyche.storage import database as storage


TEXT = "A synthetic reminder to review my study schedule."


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "sqlcipher_module", lambda: sqlite3)
    monkeypatch.setattr(storage, "load_or_create_key", lambda _path: b"synthetic".ljust(32, b"-"))
    with closing(storage.Database(tmp_path)) as database:
        yield database


class ControlledProvider:
    async def generate_structured(self, _messages, _response_model):
        return ExtractionResult(items=[ExtractedMemory(
            statement=TEXT,
            evidence_quote=TEXT,
            category="belief",
            importance=3,
            claimant="user",
            epistemic_status="user_reported",
            source_stance="asserted",
            extraction_certainty="clear",
            recurrence="unknown",
            uncertainty=False,
        )])


class ControlledVerifier:
    enabled = True

    def __init__(self, *, failure=False, before_response=None):
        self.failure = failure
        self.before_response = before_response

    async def verify_many(self, candidates, **_kwargs):
        if self.before_response:
            self.before_response()
        return [
            VerificationResult(
                verdict="indeterminate", status="quarantined", provider_error="TimeoutError",
            ) if self.failure else VerificationResult(verdict="supported", status="verified", supported=True)
            for _ in candidates
        ]


class FailOneCommit:
    def __init__(self, connection):
        self.connection = connection
        self.armed = False
        self.failures = 0

    def __getattr__(self, name):
        return getattr(self.connection, name)

    def commit(self):
        if self.armed:
            self.armed = False
            self.failures += 1
            raise sqlite3.OperationalError("synthetic commit failure")
        return self.connection.commit()


@pytest.mark.parametrize("stage", ["candidates", "verification_audit"])
async def test_failed_chunk_commit_restores_depth_and_resumes(db, monkeypatch, stage):
    doc_id = db.import_document("synthetic.txt", TEXT, "synthetic-commit-failure")
    verifier = ControlledVerifier(failure=stage == "verification_audit")
    extractor = DurableExtractor(ControlledProvider(), db, verifier=verifier, verification_enabled=True)
    job_id = extractor.create_job("imported_document", doc_id, TEXT)
    connection = FailOneCommit(db.conn)
    monkeypatch.setattr(db, "conn", connection)
    method = (
        "save_verification_audit" if stage == "verification_audit" else "mark_extraction_chunk_completed"
    )
    original = getattr(db, method)

    def fail_commit_after_write(*args, **kwargs):
        value = original(*args, **kwargs)
        connection.armed = True
        return value

    with monkeypatch.context() as patch:
        patch.setattr(db, method, fail_commit_after_write)
        failed = await extractor.process_job(job_id, require_source=True)
    assert connection.failures == 1
    assert failed["chunks_failed"] == 1
    assert db._transaction_depth == 0
    assert not db.conn.in_transaction
    assert db.list_memories("pending") == []
    assert db.list_verification_audits(source_id=doc_id) == []
    assert db.get_extraction_job(job_id)["status"] == "failed"

    verifier.failure = False
    resumed = await extractor.process_job(job_id, require_source=True)
    assert resumed["added"] == 1
    assert db.get_extraction_job(job_id)["status"] == "completed"
    assert len(db.list_verification_audits(source_id=doc_id)) == 1


async def test_deletion_during_verification_skips_candidate_and_audit_writes(db):
    doc_id = db.import_document("synthetic.txt", TEXT, "synthetic-delete")
    verifier = ControlledVerifier(before_response=lambda: db.delete_document(doc_id))
    extractor = DurableExtractor(ControlledProvider(), db, verifier=verifier, verification_enabled=True)

    result = await extractor.process_source("imported_document", doc_id, TEXT, require_source=True)

    assert result["added"] == 0
    assert db.get_extraction_job(result["job_id"])["status"] == "cancelled"
    assert db.list_memories("pending") == []
    assert db.list_verification_audits(source_id=doc_id) == []


async def test_same_connection_source_cancellation_survives_candidate_transaction(db, monkeypatch):
    session_id = db.create_session()
    source_id = db.add_message(session_id, "user", TEXT)
    extractor = DurableExtractor(ControlledProvider(), db)
    job_id = extractor.create_job("session_message", source_id, TEXT)
    exists = db.extraction_source_exists

    def cancel_during_source_guard(source_type, message_id):
        if db._in_transaction():
            db.cancel_extraction_jobs_for_source(message_id, {source_type})
            return False
        return exists(source_type, message_id)

    monkeypatch.setattr(db, "extraction_source_exists", cancel_during_source_guard)
    result = await extractor.process_job(job_id, require_source=True)

    assert result["added"] == 0
    assert db.get_extraction_job(job_id)["status"] == "cancelled"
    assert db.get_extraction_chunks(job_id)[0]["status"] == "cancelled"
    assert db.list_memories() == []
    assert db.list_verification_audits(source_id=source_id) == []
    assert not db.conn.in_transaction
