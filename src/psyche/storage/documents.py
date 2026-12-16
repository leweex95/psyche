"""Document and segment storage mixin for Database.

Kept in its own module so agents can navigate document import, transcript
segments, and source deletion without reading all of storage/database.py.
"""

from contextlib import contextmanager
import uuid


class DocumentsMixin:
    """Imported documents, transcript segments, and source deletion."""

    @contextmanager
    def document_import_transaction(self):
        """Commit a local source, segments and review candidates as one unit."""
        if self._in_transaction():
            raise RuntimeError("Document import requires its own transaction")
        self.conn.execute("BEGIN IMMEDIATE")
        self._transaction_depth += 1
        try:
            yield
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            raise
        finally:
            self._transaction_depth -= 1

    def import_document(self, filename: str, content: str, content_hash: str) -> str | None:
        if self.conn.execute("SELECT 1 FROM documents WHERE content_hash=?", (content_hash,)).fetchone():
            return None
        document_id = str(uuid.uuid4())
        self.conn.execute("INSERT INTO documents VALUES (?, ?, ?, ?, ?)",
                          (document_id, filename, content_hash, self.now(), content))
        self._commit()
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
        self._commit()

    def get_document_segments(self, document_id: str) -> list[tuple]:
        return self.conn.execute(
            "SELECT ordinal, start_seconds, end_seconds, text FROM document_segments "
            "WHERE document_id=? ORDER BY ordinal", (document_id,),
        ).fetchall()

    def delete_document(self, document_id: str) -> bool:
        return self.delete_source(document_id, {"document", "imported_document"})

    def delete_source(self, source_id: str, source_types: set[str] | None = None) -> bool:
        """Delete a source and atomically invalidate dependencies that cite it.

        Multi-source memories survive with their remaining provenance. A source
        deletion does not overwrite an existing rejection or supersession status.
        """
        source_types = source_types or {"document", "imported_document", "session_message"}
        if not source_types:
            return False
        depth = getattr(self, "_transaction_depth", 0)
        try:
            if depth == 0:
                self.conn.execute("BEGIN IMMEDIATE")
            self._transaction_depth = depth + 1
            links = self.conn.execute(
                "SELECT memory_id FROM memory_sources WHERE source_id=? AND source_type IN ("
                + ",".join("?" for _ in source_types) + ")",
                (source_id, *sorted(source_types)),
            ).fetchall()
            document = self.conn.execute("SELECT 1 FROM documents WHERE id=?", (source_id,)).fetchone()
            message = self.conn.execute(
                "SELECT session_id FROM messages WHERE id=?", (source_id,),
            ).fetchone()
            if document and source_types.intersection({"document", "imported_document"}):
                self.conn.execute("DELETE FROM documents WHERE id=?", (source_id,))
            elif message and "session_message" in source_types:
                dependent_context_ids = {
                    row[0] for row in self.conn.execute(
                        "SELECT context_id FROM active_context_sources WHERE message_id=?", (source_id,),
                    ).fetchall()
                }
                # A correction's previous_content can duplicate a retired
                # source even after its active provenance link was replaced.
                # Preserve independent corrected content and status events,
                # but remove unproven historical before-values atomically.
                self.conn.execute(
                    "UPDATE active_context_events SET previous_content=NULL "
                    "WHERE context_id IN (SELECT context_id FROM active_context_events "
                    "WHERE message_id=? UNION SELECT context_id FROM active_context_sources "
                    "WHERE message_id=?)", (source_id, source_id),
                )
                summary_sessions = [row[0] for row in self.conn.execute(
                    "SELECT session_id FROM session_summary_sources WHERE message_id=?", (source_id,),
                ).fetchall()]
                for summary_session in summary_sessions:
                    self.conn.execute("UPDATE sessions SET summary=NULL WHERE id=?", (summary_session,))
                    self.conn.execute(
                        "DELETE FROM session_summary_sources WHERE session_id=?", (summary_session,),
                    )
                # Methodology objective/rationale and the legacy JSON column have
                # no message-level provenance; discard that cached state on deletion.
                self.conn.execute(
                    "DELETE FROM session_methodology_state WHERE session_id=?", (message[0],),
                )
                invalidate_longitudinal = getattr(self, "invalidate_longitudinal_dependencies", None)
                if invalidate_longitudinal is not None:
                    invalidate_longitudinal(source_id)
                else:
                    self.conn.execute(
                        "DELETE FROM longitudinal_items WHERE NOT EXISTS ("
                        "SELECT 1 FROM longitudinal_item_sources WHERE item_id=longitudinal_items.id)"
                    )
                self.conn.execute("DELETE FROM messages WHERE id=?", (source_id,))
                self._delete_orphaned_active_context(dependent_context_ids)
                invalidate = getattr(self, "invalidate_exploration_state_for_source", None)
                if invalidate is not None:
                    invalidate(source_id, source_session_id=message[0])
            else:
                self._transaction_depth = depth
                if depth == 0:
                    self.conn.rollback()
                return False

            self.conn.execute(
                "DELETE FROM memory_sources WHERE source_id=? AND source_type IN ("
                + ",".join("?" for _ in source_types) + ")",
                (source_id, *sorted(source_types)),
            )
            self.delete_verification_audits_for_source(source_id, source_types)
            self.cancel_extraction_jobs_for_source(source_id, source_types)
            self.invalidate_memory_relations_for_source(source_id)
            self.invalidate_consolidation_proposals_for_source(source_id)
            for memory_id in {row[0] for row in links}:
                remaining = self.conn.execute(
                    "SELECT source_id, source_type, source_span FROM memory_sources "
                    "WHERE memory_id=? ORDER BY created_at LIMIT 1", (memory_id,),
                ).fetchone()
                current = self.conn.execute(
                    "SELECT status, source_id, source_type FROM memories WHERE id=?", (memory_id,),
                ).fetchone()
                if current is None:
                    continue
                if remaining:
                    self.conn.execute(
                        "UPDATE memories SET source_id=?, source_type=?, source_span=?, updated_at=? WHERE id=?",
                        (*remaining, self.now(), memory_id),
                    )
                    deletion_state = "source link removed; independent provenance remains"
                else:
                    self.conn.execute(
                        "UPDATE memories SET source_id='', source_type='deleted', source_span=NULL, updated_at=? WHERE id=?",
                        (self.now(), memory_id),
                    )
                    self._purge_profiles_for_memory(memory_id)
                    if current[0] in {"pending", "approved"}:
                        self.set_memory_status(memory_id, "deleted")
                    else:
                        self.delete_memory_embedding(memory_id)
                        self._sync_memory_fts(
                            memory_id,
                            self.conn.execute("SELECT statement FROM memories WHERE id=?", (memory_id,)).fetchone()[0],
                            self.conn.execute("SELECT category FROM memories WHERE id=?", (memory_id,)).fetchone()[0],
                            current[0],
                        )
                    deletion_state = "source provenance removed"
                self.conn.execute(
                    "INSERT INTO memory_events VALUES (?, ?, 'SOURCE_DELETED', ?, ?, ?, ?)",
                    (str(uuid.uuid4()), memory_id,
                     f"{','.join(sorted(source_types))}:{source_id}", deletion_state,
                     current[0], self.now()),
                )
            self._transaction_depth = depth
            if depth == 0:
                self.conn.commit()
            self._invalidate_context_snapshot()
            return True
        except Exception:
            self._transaction_depth = depth
            if depth == 0:
                self.conn.rollback()
            raise
