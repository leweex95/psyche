"""Extraction-job persistence mixin for Database.

Kept in its own module so agents can navigate job and chunk state without
reading all of storage/database.py.
"""

import uuid


class ExtractionJobsMixin:
    """Durable extraction jobs and chunk state."""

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
        self.conn.execute(
            "UPDATE extraction_job_chunks SET status='pending', updated_at=? WHERE status='running'",
            (now,),
        )
        self.conn.execute(
            "UPDATE extraction_jobs SET status='pending', updated_at=? WHERE status='running'",
            (now,),
        )
        self.conn.commit()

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
        self.conn.commit()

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
        self.conn.commit()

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
        self.conn.commit()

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
            self.conn.execute(
                "UPDATE extraction_jobs SET status='cancelled', updated_at=? WHERE id=?",
                (now, job_id),
            )
            self.conn.execute(
                "UPDATE extraction_job_chunks SET status='cancelled', updated_at=? "
                "WHERE job_id=? AND status IN ('pending','running','failed')",
                (now, job_id),
            )
        self.conn.commit()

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

