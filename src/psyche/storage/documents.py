"""Document and segment storage mixin for Database.

Kept in its own module so agents can navigate document import, transcript
segments, and source deletion without reading all of storage/database.py.
"""

import uuid


class DocumentsMixin:
    """Imported documents, transcript segments, and source deletion."""

    def import_document(self, filename: str, content: str, content_hash: str) -> str | None:
        if self.conn.execute("SELECT 1 FROM documents WHERE content_hash=?", (content_hash,)).fetchone():
            return None
        document_id = str(uuid.uuid4())
        self.conn.execute("INSERT INTO documents VALUES (?, ?, ?, ?, ?)",
                          (document_id, filename, content_hash, self.now(), content))
        self.conn.commit()
        return document_id

    def has_document_hash(self, content_hash: str) -> bool:
        return self.conn.execute("SELECT 1 FROM documents WHERE content_hash=?", (content_hash,)).fetchone() is not None

    def documents(self):
        return self.conn.execute("SELECT id, filename, content FROM documents ORDER BY imported_at").fetchall()

    def get_document(self, document_id: str):
        return self.conn.execute("SELECT id, filename, content FROM documents WHERE id=?",
                                 (document_id,)).fetchone()

    def add_document_segments(self, document_id: str, segments: list[dict]) -> None:
        """Persist timestamped transcript evidence in the encrypted database."""
        self.conn.executemany(
            "INSERT INTO document_segments (document_id, ordinal, start_seconds, end_seconds, text) "
            "VALUES (?, ?, ?, ?, ?)",
            [(document_id, index, float(segment["start"]), float(segment["end"]), segment["text"])
             for index, segment in enumerate(segments)],
        )
        self.conn.commit()

    def get_document_segments(self, document_id: str) -> list[tuple]:
        return self.conn.execute(
            "SELECT ordinal, start_seconds, end_seconds, text FROM document_segments "
            "WHERE document_id=? ORDER BY ordinal", (document_id,),
        ).fetchall()

    def delete_document(self, document_id: str) -> bool:
        return self.delete_source(document_id, {"document", "imported_document"})

    def delete_source(self, source_id: str, source_types: set[str] | None = None) -> bool:
        """Delete an imported document or transcript message and its dependent evidence links."""
        source_types = source_types or {"document", "imported_document", "session_message"}
        if not source_types:
            return False
        links = self.conn.execute(
            "SELECT memory_id FROM memory_sources WHERE source_id=? AND source_type IN ("
            + ",".join("?" for _ in source_types) + ")",
            (source_id, *sorted(source_types)),
        ).fetchall() if source_types else []
        document = self.conn.execute("SELECT 1 FROM documents WHERE id=?", (source_id,)).fetchone()
        message = self.conn.execute("SELECT 1 FROM messages WHERE id=?", (source_id,)).fetchone()
        if document and source_types.intersection({"document", "imported_document"}):
            self.conn.execute("DELETE FROM documents WHERE id=?", (source_id,))
        elif message and "session_message" in source_types:
            dependent_context_ids = {
                row[0] for row in self.conn.execute(
                    "SELECT context_id FROM active_context_sources WHERE message_id=?", (source_id,),
                ).fetchall()
            }
            summary_sessions = [row[0] for row in self.conn.execute(
                "SELECT session_id FROM session_summary_sources WHERE message_id=?", (source_id,),
            ).fetchall()]
            for summary_session in summary_sessions:
                self.conn.execute("UPDATE sessions SET summary=NULL WHERE id=?", (summary_session,))
                self.conn.execute(
                    "DELETE FROM session_summary_sources WHERE session_id=?", (summary_session,),
                )
            self.conn.execute("DELETE FROM messages WHERE id=?", (source_id,))
            self._delete_orphaned_active_context(dependent_context_ids)
            invalidate = getattr(self, "invalidate_exploration_state_for_source", None)
            if invalidate is not None:
                invalidate(source_id)
        elif not (document or message):
            return False
        self.conn.execute(
            "DELETE FROM memory_sources WHERE source_id=? AND source_type IN ("
            + ",".join("?" for _ in source_types) + ")",
            (source_id, *sorted(source_types)),
        )
        self.delete_verification_audits_for_source(source_id, source_types)
        affected = {row[0] for row in links}
        self.cancel_extraction_jobs_for_source(source_id, source_types)
        self.conn.commit()
        for memory_id in affected:
            remaining = self.conn.execute(
                "SELECT source_id, source_type, source_span FROM memory_sources "
                "WHERE memory_id=? ORDER BY created_at LIMIT 1", (memory_id,)
            ).fetchone()
            current = self.conn.execute("SELECT status FROM memories WHERE id=?", (memory_id,)).fetchone()
            if remaining:
                self.conn.execute(
                    "UPDATE memories SET source_id=?, source_type=?, source_span=?, updated_at=? WHERE id=?",
                    (*remaining, self.now(), memory_id),
                )
                self.conn.commit()
            else:
                self.conn.execute(
                    "UPDATE memories SET source_id='', source_type='deleted', source_span=NULL, updated_at=? WHERE id=?",
                    (self.now(), memory_id),
                )
                self.conn.commit()
            if not remaining and current and current[0] != "deleted":
                self.set_memory_status(memory_id, "deleted")
        return True
