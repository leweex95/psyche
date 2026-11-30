import sqlite3

from psyche.storage.extraction_jobs_mixin import ExtractionJobsMixin
from psyche.storage.migrations import MigrationsMixin


class AuditTestStore(MigrationsMixin, ExtractionJobsMixin):
    LEGACY_MEMORY_CATEGORY_MAP = {}

    def __init__(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self._transaction_depth = 0
        self._migrate()

    @staticmethod
    def now():
        return "2026-11-30T00:00:00+00:00"

    def _commit(self):
        if self._transaction_depth <= 0:
            self.conn.commit()


def test_verification_audit_is_non_retrieval_metadata_and_tracks_review_lifecycle():
    store = AuditTestStore()
    job_id = store.create_extraction_job("document", "doc-1", "fingerprint", [(0, 10)])
    store.conn.execute(
        "INSERT INTO memories (id, category, statement, epistemic_status, importance, confidence, "
        "status, source_id, created_at, updated_at) VALUES "
        "('memory-1','belief','synthetic statement','user_reported',3,1.0,'pending','doc-1','now','now')"
    )
    audit_id = store.save_verification_audit(
        job_id=job_id,
        chunk_index=0,
        candidate_index=0,
        candidate_version="sha256:synthetic",
        source_type="document",
        source_id="doc-1",
        source_span="char:0-10",
        memory_id="memory-1",
        verdict="partially_supported",
        reasons=["synthetic unresolved qualifier"],
        verifier_model="scripted-provider",
        prompt_version="semantic-verification-v1",
    )
    store.conn.commit()

    audit = store.list_verification_audits("memory-1")[0]
    assert audit["id"] == audit_id
    assert audit["reasons"] == ["synthetic unresolved qualifier"]
    assert audit["partial_reviewed"] is False
    columns = {row[1] for row in store.conn.execute("PRAGMA table_info(verification_audits)")}
    assert not {"statement", "candidate_text", "evidence_text"}.intersection(columns)

    assert not store.review_partial_verification("memory-1", "short")
    assert store.review_partial_verification("memory-1", "Reviewed the unresolved qualifier.")
    reviewed = store.list_verification_audits("memory-1")[0]
    assert reviewed["partial_reviewed"] is True
    assert reviewed["partial_reviewed_at"]

    store.invalidate_verification_audits_for_memory("memory-1")
    assert store.list_verification_audits("memory-1") == []
    invalidated = store.list_verification_audits("memory-1", include_invalidated=True)
    assert invalidated[0]["lifecycle"] == "invalidated"
