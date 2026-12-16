"""Extraction-job persistence mixin for Database.

Kept in its own module so agents can navigate job and chunk state without
reading all of storage/database.py.
"""

from collections.abc import Iterator
from contextlib import contextmanager
import json
import uuid


from .contracts import ExtractionCancelled


class ExtractionJobsMixin:
    """Durable extraction jobs and chunk state."""

    def extraction_source_exists(self, source_type: str, source_id: str) -> bool:
        if source_type in {"document", "imported_document"}:
            return self.get_document(source_id) is not None
        return self.conn.execute("SELECT 1 FROM messages WHERE id=?", (source_id,)).fetchone() is not None

    def get_extraction_source_text(self, source_type: str, source_id: str) -> str | None:
        if source_type in {"document", "imported_document"}:
            row = self.get_document(source_id)
            return row[2] if row is not None else None
        row = self.conn.execute("SELECT content FROM messages WHERE id=?", (source_id,)).fetchone()
        return row[0] if row is not None else None

    def set_extraction_job_max_attempts(self, job_id: str, max_attempts: int) -> None:
        self.conn.execute(
            "UPDATE extraction_jobs SET max_attempts=?, updated_at=? WHERE id=?",
            (max_attempts, self.now(), job_id),
        )
        self.conn.commit()

    @contextmanager
    def extraction_write_transaction(self, *, cancellation_job_id: str | None = None) -> Iterator[None]:
        """Keep the source guard, audit/candidate writes and chunk completion atomic."""
        self.conn.execute("BEGIN IMMEDIATE")
        self._transaction_depth += 1
        try:
            try:
                yield
            finally:
                self._transaction_depth -= 1
            self.conn.commit()
        except ExtractionCancelled:
            job = self.get_extraction_job(cancellation_job_id) if cancellation_job_id is not None else None
            if job is not None and job.get("status") == "cancelled":
                # The source guard can cancel the job on this connection before any candidate writes.
                self.conn.commit()
            else:
                self.conn.rollback()
            raise
        except Exception:
            self.conn.rollback()
            raise

    def rollback_extraction_attempt(self) -> None:
        self.conn.rollback()

    # ---- Extraction job methods (Iteration 3) ----
    def _job_row_to_dict(self, row):
        if row is None:
            return None
        keys = ["id", "source_type", "source_id", "input_fingerprint", "status",
                "attempt_count", "max_attempts", "total_chunks", "completed_chunks",
                "last_error", "created_at", "updated_at", "started_at", "completed_at"]
        return dict(zip(keys, row))

    def _chunk_row_to_dict(self, row):
        if row is None:
            return None
        keys = ["job_id", "chunk_index", "chunk_id", "start_offset", "end_offset",
                "status", "attempt_count", "last_error", "created_at", "updated_at",
                "completed_at"]
        return dict(zip(keys, row))

    def recover_abandoned_extraction_jobs(self) -> None:
        now = self.now()
        self.conn.execute("BEGIN IMMEDIATE")
        # An abandoned running chunk may already have reached an external
        # provider. No reliable submission proof exists, so retain terminal
        # uncertainty rather than automatically requeue it.
        self.conn.execute(
            "UPDATE extraction_job_chunks SET status='permanent_failed', "
            "last_error='interrupted_provider_completion_unknown', updated_at=? "
            "WHERE status='running' AND job_id IN "
            "(SELECT id FROM extraction_jobs WHERE status='running')",
            (now,),
        )
        self.conn.execute(
            "UPDATE extraction_jobs SET status='permanent_failed', "
            "last_error='interrupted_provider_completion_unknown', completed_at=?, updated_at=? "
            "WHERE status='running' AND id IN (SELECT job_id FROM extraction_job_chunks "
            "WHERE last_error='interrupted_provider_completion_unknown')",
            (now, now),
        )
        # A process can die before starting a chunk, or after a complete local
        # commit; those jobs have no interrupted in-flight chunk to replay.
        self.conn.execute(
            "UPDATE extraction_jobs SET status='pending', updated_at=? WHERE status='running'",
            (now,),
        )
        self.conn.execute(
            "UPDATE extraction_job_chunks SET status='cancelled', updated_at=? "
            "WHERE status='running' AND job_id IN "
            "(SELECT id FROM extraction_jobs WHERE status='cancelled')",
            (now,),
        )
        self._commit()

    def find_extraction_job(self, source_type: str, source_id: str, fingerprint: str):
        row = self.conn.execute(
            "SELECT id, source_type, source_id, input_fingerprint, status, attempt_count, "
            "max_attempts, total_chunks, completed_chunks, last_error, created_at, updated_at, "
            "started_at, completed_at FROM extraction_jobs "
            "WHERE source_type=? AND source_id=? AND input_fingerprint=?",
            (source_type, source_id, fingerprint),
        ).fetchone()
        return self._job_row_to_dict(row)

    def create_extraction_job(self, source_type: str, source_id: str, fingerprint: str,
                             chunks: list, max_attempts: int = 3) -> str:
        job_id = str(uuid.uuid4())
        now = self.now()
        self.conn.execute(
            "INSERT INTO extraction_jobs (id, source_type, source_id, input_fingerprint, "
            "status, attempt_count, max_attempts, total_chunks, completed_chunks, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, 'pending', 0, ?, ?, 0, ?, ?)",
            (job_id, source_type, source_id, fingerprint, max_attempts, len(chunks), now, now),
        )
        for index, (start, end) in enumerate(chunks):
            self.conn.execute(
                "INSERT INTO extraction_job_chunks (job_id, chunk_index, chunk_id, start_offset, "
                "end_offset, status, attempt_count, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, 'pending', 0, ?, ?)",
                (job_id, index, f"{job_id}:{index}", int(start), int(end), now, now),
            )
        self.conn.commit()
        return job_id

    def get_extraction_job(self, job_id: str):
        row = self.conn.execute(
            "SELECT id, source_type, source_id, input_fingerprint, status, attempt_count, "
            "max_attempts, total_chunks, completed_chunks, last_error, created_at, updated_at, "
            "started_at, completed_at FROM extraction_jobs WHERE id=?",
            (job_id,),
        ).fetchone()
        return self._job_row_to_dict(row)

    def get_extraction_chunks(self, job_id: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT job_id, chunk_index, chunk_id, start_offset, end_offset, status, "
            "attempt_count, last_error, created_at, updated_at, completed_at "
            "FROM extraction_job_chunks WHERE job_id=? ORDER BY chunk_index",
            (job_id,),
        ).fetchall()
        return [self._chunk_row_to_dict(row) for row in rows]

    def mark_extraction_job_running(self, job_id: str) -> None:
        now = self.now()
        self.conn.execute(
            "UPDATE extraction_jobs SET status='running', attempt_count=attempt_count+1, "
            "started_at=COALESCE(started_at, ?), updated_at=? WHERE id=?",
            (now, now, job_id),
        )
        self.conn.commit()

    def mark_extraction_chunk_running(self, job_id: str, chunk_index: int) -> None:
        now = self.now()
        self.conn.execute(
            "UPDATE extraction_job_chunks SET status='running', attempt_count=attempt_count+1, "
            "updated_at=? WHERE job_id=? AND chunk_index=?",
            (now, job_id, chunk_index),
        )
        self.conn.commit()

    def mark_extraction_chunk_completed(self, job_id: str, chunk_index: int) -> None:
        now = self.now()
        self.conn.execute(
            "UPDATE extraction_job_chunks SET status='completed', completed_at=?, updated_at=? "
            "WHERE job_id=? AND chunk_index=?",
            (now, now, job_id, chunk_index),
        )
        self.conn.execute(
            "UPDATE verification_audits SET retryable=0 WHERE job_id=? AND chunk_index=? "
            "AND verdict='provider_failure' AND lifecycle='current'",
            (job_id, chunk_index),
        )
        self._commit()

    def mark_extraction_chunk_failed(self, job_id: str, chunk_index: int, error: str,
                                    permanent: bool = False) -> None:
        now = self.now()
        status = "permanent_failed" if permanent else "failed"
        self.conn.execute(
            "UPDATE extraction_job_chunks SET status=?, last_error=?, updated_at=? "
            "WHERE job_id=? AND chunk_index=?",
            (status, (error or "")[:500], now, job_id, chunk_index),
        )
        self.conn.execute(
            "UPDATE extraction_jobs SET last_error=?, updated_at=? WHERE id=?",
            ((error or "")[:500], now, job_id),
        )
        if permanent:
            self.conn.execute(
                "UPDATE verification_audits SET retryable=0 WHERE job_id=? AND chunk_index=? "
                "AND verdict='provider_failure' AND lifecycle='current'",
                (job_id, chunk_index),
            )
        self._commit()

    def update_extraction_job_counts(self, job_id: str) -> None:
        now = self.now()
        completed = self.conn.execute(
            "SELECT COUNT(*) FROM extraction_job_chunks WHERE job_id=? AND status='completed'",
            (job_id,),
        ).fetchone()[0]
        self.conn.execute(
            "UPDATE extraction_jobs SET completed_chunks=?, updated_at=? WHERE id=?",
            (completed, now, job_id),
        )
        self._commit()

    def mark_extraction_job_completed(self, job_id: str) -> None:
        now = self.now()
        self.conn.execute(
            "UPDATE extraction_jobs SET status='completed', completed_at=?, updated_at=? WHERE id=?",
            (now, now, job_id),
        )
        self.conn.commit()

    def mark_extraction_job_failed(self, job_id: str, error: str, permanent: bool = False) -> None:
        now = self.now()
        status = "permanent_failed" if permanent else "failed"
        self.conn.execute(
            "UPDATE extraction_jobs SET status=?, last_error=?, updated_at=? WHERE id=?",
            (status, (error or "")[:500], now, job_id),
        )
        self.conn.commit()

    def cancel_extraction_jobs_for_source(self, source_id: str, source_types: set | None = None) -> None:
        source_types = source_types or set()
        now = self.now()
        if source_types:
            placeholders = ",".join("?" for _ in source_types)
            job_ids = [r[0] for r in self.conn.execute(
                f"SELECT id FROM extraction_jobs WHERE source_id=? AND source_type IN ({placeholders})",
                (source_id, *sorted(source_types)),
            ).fetchall()]
        else:
            job_ids = [r[0] for r in self.conn.execute(
                "SELECT id FROM extraction_jobs WHERE source_id=?", (source_id,),
            ).fetchall()]
        for job_id in job_ids:
            self.invalidate_verification_audits_for_job(job_id)
            self.conn.execute(
                "UPDATE extraction_jobs SET status='cancelled', updated_at=? WHERE id=?",
                (now, job_id),
            )
            self.conn.execute(
                "UPDATE extraction_job_chunks SET status='cancelled', updated_at=? "
                "WHERE job_id=? AND status IN ('pending','running','failed')",
                (now, job_id),
            )
        self._commit()

    def supersede_unfinished_extraction_jobs_for_source(
        self, source_id: str, source_types: set | None = None,
    ) -> None:
        """Retire only unfinished jobs when a new extraction fingerprint is created."""
        source_types = source_types or set()
        clauses = ["source_id=?", "status IN ('pending','running','failed')"]
        args: list[str] = [source_id]
        if source_types:
            clauses.append("source_type IN (" + ",".join("?" for _ in source_types) + ")")
            args.extend(sorted(source_types))
        job_ids = [row[0] for row in self.conn.execute(
            "SELECT id FROM extraction_jobs WHERE " + " AND ".join(clauses), tuple(args),
        ).fetchall()]
        now = self.now()
        for job_id in job_ids:
            self.invalidate_verification_audits_for_job(job_id)
            self.conn.execute(
                "UPDATE extraction_jobs SET status='superseded', updated_at=? WHERE id=?",
                (now, job_id),
            )
            self.conn.execute(
                "UPDATE extraction_job_chunks SET status='cancelled', updated_at=? "
                "WHERE job_id=? AND status IN ('pending','running','failed')",
                (now, job_id),
            )
        self._commit()

    def save_verification_audit(self, *, job_id: str, chunk_index: int,
                                candidate_index: int, candidate_version: str,
                                source_type: str, source_id: str, source_span: str,
                                verdict: str, reasons: list[str], verifier_model: str,
                                prompt_version: str, attempt: int = 1,
                                retryable: bool = False, memory_id: str | None = None,
                                commit: bool = True) -> str:
        """Store a non-retrieval audit pointer; candidate/source text is never copied."""
        audit_id = str(uuid.uuid4())
        self.conn.execute(
            "INSERT INTO verification_audits (id, job_id, chunk_index, candidate_index, "
            "candidate_version, source_type, source_id, source_span, memory_id, verdict, "
            "reasons, verifier_model, prompt_version, attempt, retryable, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (audit_id, job_id, chunk_index, candidate_index, candidate_version,
             source_type, source_id, source_span, memory_id, verdict,
             json.dumps(list(reasons), ensure_ascii=False), verifier_model,
             prompt_version, max(1, int(attempt)), int(bool(retryable)), self.now()),
        )
        if commit:
            self._commit()
        return audit_id

    def has_current_rejection(self, *, source_type: str, source_id: str,
                               source_span: str, candidate_version: str) -> bool:
        """Match a prior rejection only to the same candidate and exact evidence.

        This is a provenance-scoped re-extraction guard, not a topic/keyword
        blacklist. A different source or span remains eligible for explicit review.
        """
        return self.conn.execute(
            "SELECT 1 FROM verification_audits WHERE source_type=? AND source_id=? "
            "AND source_span=? AND candidate_version=? AND verdict='unsupported' "
            "AND lifecycle='current' LIMIT 1",
            (source_type, source_id, source_span, candidate_version),
        ).fetchone() is not None

    def list_verification_audits(self, memory_id: str | None = None,
                                 *, source_id: str | None = None,
                                 include_invalidated: bool = False) -> list[dict]:
        """Read audit metadata for review only; this table is not memory retrieval."""
        clauses, args = [], []
        if memory_id is not None:
            clauses.append("memory_id=?")
            args.append(memory_id)
        if source_id is not None:
            clauses.append("source_id=?")
            args.append(source_id)
        if not include_invalidated:
            clauses.append("lifecycle='current'")
        sql = ("SELECT id, job_id, chunk_index, candidate_index, candidate_version, "
               "source_type, source_id, source_span, memory_id, verdict, reasons, "
               "verifier_model, prompt_version, attempt, retryable, lifecycle, "
               "partial_reviewed, created_at, partial_reviewed_at FROM verification_audits")
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at, id"
        keys = ("id", "job_id", "chunk_index", "candidate_index", "candidate_version",
                "source_type", "source_id", "source_span", "memory_id", "verdict",
                "reasons", "verifier_model", "prompt_version", "attempt", "retryable",
                "lifecycle", "partial_reviewed", "created_at", "partial_reviewed_at")
        result = []
        for row in self.conn.execute(sql, args).fetchall():
            item = dict(zip(keys, row))
            try:
                item["reasons"] = json.loads(item["reasons"])
            except (TypeError, json.JSONDecodeError):
                item["reasons"] = []
            item["retryable"] = bool(item["retryable"])
            item["partial_reviewed"] = bool(item["partial_reviewed"])
            result.append(item)
        return result

    def invalidate_verification_audits_for_job(self, job_id: str) -> None:
        self.conn.execute(
            "UPDATE verification_audits SET lifecycle='invalidated', invalidated_at=?, "
            "partial_reviewed=0 WHERE job_id=? AND lifecycle='current'",
            (self.now(), job_id),
        )

    def invalidate_verification_audits_for_memory(self, memory_id: str) -> None:
        self.conn.execute(
            "UPDATE verification_audits SET lifecycle='invalidated', invalidated_at=?, "
            "partial_reviewed=0 WHERE memory_id=? AND lifecycle='current'",
            (self.now(), memory_id),
        )

    def delete_verification_audits_for_source(self, source_id: str,
                                              source_types: set[str] | None = None) -> None:
        if source_types:
            placeholders = ",".join("?" for _ in source_types)
            self.conn.execute(
                f"DELETE FROM verification_audits WHERE source_id=? AND source_type IN ({placeholders})",
                (source_id, *sorted(source_types)),
            )
        else:
            self.conn.execute("DELETE FROM verification_audits WHERE source_id=?", (source_id,))

    def review_partial_verification(self, memory_id: str, review_note: str) -> bool:
        """Record explicit human review of partial-support gaps before approval."""
        note = " ".join((review_note or "").split())
        if len(note) < 8:
            return False
        rows = self.conn.execute(
            "SELECT id FROM verification_audits WHERE memory_id=? AND lifecycle='current' "
            "AND verdict='partially_supported' AND partial_reviewed=0",
            (memory_id,),
        ).fetchall()
        if not rows:
            return False
        # The note is an audit action, not memory content; only its presence is retained.
        self.conn.execute(
            "UPDATE verification_audits SET partial_reviewed=1, partial_reviewed_at=? WHERE memory_id=? "
            "AND lifecycle='current' AND verdict='partially_supported'",
            (self.now(), memory_id),
        )
        self._commit()
        return True

    def list_extraction_jobs(self, status: str | None = None):
        sql = ("SELECT id, source_type, source_id, input_fingerprint, status, attempt_count, "
               "max_attempts, total_chunks, completed_chunks, last_error, created_at, updated_at, "
               "started_at, completed_at FROM extraction_jobs")
        args = ()
        if status is not None:
            sql += " WHERE status=?"
            args = (status,)
        rows = self.conn.execute(sql + " ORDER BY updated_at", args).fetchall()
        return [self._job_row_to_dict(row) for row in rows]
