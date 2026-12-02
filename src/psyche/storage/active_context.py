"""Active-context storage mixin for Database.

Kept in its own module so agents can navigate and edit it without reading the
whole storage/database.py file.
"""
import uuid


class ActiveContextMixin:
    ACTIVE_CONTEXT_CATEGORIES = {
        "ongoing_concern", "goal", "exercise", "unresolved_question", "preference",
        "boundary", "concern", "exercise_history",
    }
    ACTIVE_CONTEXT_STATUSES = {
        "active", "completed", "dismissed", "resolved", "reopened", "expired",
        "rejected",
    }

    def create_active_context(self, category: str, content: str,
                              source_message_id: str | None = None) -> str:
        """Store context only on an explicit user action; never infer it from a turn."""
        if category not in self.ACTIVE_CONTEXT_CATEGORIES:
            raise ValueError("Unsupported active-context category.")
        content = content.strip()
        if not content or len(content) > 2000:
            raise ValueError("Active-context text must contain 1–2000 characters.")
        message = None
        if source_message_id:
            message = self.conn.execute(
                "SELECT role FROM messages WHERE id=?", (source_message_id,),
            ).fetchone()
            if not message or message[0] != "user":
                raise ValueError("A source message must be an existing user message.")

        item_id, now = str(uuid.uuid4()), self.now()
        source_type = "session_message" if source_message_id else "user_direct"
        source_id = source_message_id or item_id
        source_span = "message" if source_message_id else "explicit-user-entry"
        try:
            self.conn.execute("BEGIN IMMEDIATE")
            self.conn.execute(
                "INSERT INTO active_context VALUES (?, ?, ?, 'active', ?, ?, ?)",
                (item_id, category, content, now, now, now),
            )
            self.conn.execute(
                "INSERT INTO active_context_sources "
                "(context_id, source_type, source_id, source_span, message_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (item_id, source_type, source_id, source_span, source_message_id, now),
            )
            self._record_active_context_event(
                item_id, "ADD", proposed_content=content, proposed_status="active",
                source_type=source_type, source_id=source_id, message_id=source_message_id,
                created_at=now,
            )
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise
        return item_id

    def _record_active_context_event(self, context_id: str, operation: str, *,
                                     previous_content: str | None = None,
                                     proposed_content: str | None = None,
                                     previous_status: str | None = None,
                                     proposed_status: str | None = None,
                                     source_type: str = "user_direct",
                                     source_id: str | None = None,
                                     message_id: str | None = None,
                                     created_at: str | None = None) -> None:
        source_id = source_id or str(uuid.uuid4())
        self.conn.execute(
            "INSERT INTO active_context_events VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (str(uuid.uuid4()), context_id, operation, previous_content, proposed_content,
             previous_status, proposed_status, source_type, source_id, message_id,
             created_at or self.now()),
        )

    def list_active_context(self, include_inactive: bool = False) -> list[dict]:
        sql = "SELECT id, category, content, status, created_at, updated_at, last_confirmed_at FROM active_context"
        args: tuple = ()
        if not include_inactive:
            sql += " WHERE status IN ('active', 'reopened')"
        rows = self.conn.execute(sql + " ORDER BY last_confirmed_at DESC, id", args).fetchall()
        items = []
        for row in rows:
            sources = self.conn.execute(
                "SELECT source_type, source_id, source_span FROM active_context_sources "
                "WHERE context_id=? ORDER BY created_at, source_id", (row[0],),
            ).fetchall()
            items.append({
                "id": row[0], "category": row[1], "content": row[2], "status": row[3],
                "created_at": row[4], "updated_at": row[5], "last_confirmed_at": row[6],
                "sources": [{"source_type": source[0], "source_id": source[1],
                             "source_span": source[2]} for source in sources],
            })
        return items

    def update_active_context(self, context_id: str, content: str,
                              source_message_id: str | None = None) -> bool:
        content = content.strip()
        if not content or len(content) > 2000:
            raise ValueError("Active-context text must contain 1–2000 characters.")
        current = self.conn.execute(
            "SELECT content, status FROM active_context WHERE id=?", (context_id,),
        ).fetchone()
        if not current:
            return False
        message = None
        if source_message_id:
            message = self.conn.execute(
                "SELECT role FROM messages WHERE id=?", (source_message_id,),
            ).fetchone()
            if not message or message[0] != "user":
                raise ValueError("A source message must be an existing user message.")
        now = self.now()
        try:
            self.conn.execute("BEGIN IMMEDIATE")
            self.conn.execute(
                "UPDATE active_context SET content=?, status='active', updated_at=?, "
                "last_confirmed_at=? WHERE id=?",
                (content, now, now, context_id),
            )
            self.conn.execute("DELETE FROM active_context_sources WHERE context_id=?", (context_id,))
            if source_message_id:
                self.conn.execute(
                    "INSERT INTO active_context_sources "
                    "(context_id, source_type, source_id, source_span, message_id, created_at) "
                    "VALUES (?, 'session_message', ?, 'message', ?, ?)",
                    (context_id, source_message_id, source_message_id, now),
                )
                source_type, source_id = "session_message", source_message_id
            else:
                direct_source_id = str(uuid.uuid4())
                self.conn.execute(
                    "INSERT INTO active_context_sources "
                    "(context_id, source_type, source_id, source_span, created_at) "
                    "VALUES (?, 'user_direct', ?, 'explicit-user-correction', ?)",
                    (context_id, direct_source_id, now),
                )
                source_type, source_id = "user_direct", direct_source_id
            self._record_active_context_event(
                context_id, "UPDATE", previous_content=current[0], proposed_content=content,
                previous_status=current[1], proposed_status="active", source_type=source_type,
                source_id=source_id, message_id=source_message_id, created_at=now,
            )
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise
        return True

    def set_active_context_status(self, context_id: str, status: str) -> bool:
        if status not in self.ACTIVE_CONTEXT_STATUSES:
            raise ValueError("Unsupported active-context status.")
        current = self.conn.execute(
            "SELECT content, status FROM active_context WHERE id=?", (context_id,),
        ).fetchone()
        if not current:
            return False
        now = self.now()
        try:
            self.conn.execute("BEGIN IMMEDIATE")
            self.conn.execute(
                "UPDATE active_context SET status=?, updated_at=?, last_confirmed_at=? WHERE id=?",
                (status, now, now, context_id),
            )
            self._record_active_context_event(
                context_id, status.upper(), previous_status=current[1], proposed_status=status,
                created_at=now,
            )
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise
        return True

    def delete_active_context(self, context_id: str) -> bool:
        cursor = self.conn.execute("DELETE FROM active_context WHERE id=?", (context_id,))
        self.conn.commit()
        return cursor.rowcount > 0

    def _delete_orphaned_active_context(self, context_ids: set[str]) -> None:
        for context_id in context_ids:
            has_source = self.conn.execute(
                "SELECT 1 FROM active_context_sources WHERE context_id=? LIMIT 1", (context_id,),
            ).fetchone()
            if not has_source:
                self.conn.execute("DELETE FROM active_context WHERE id=?", (context_id,))

