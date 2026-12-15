"""Session and message storage mixin for Database.

Kept in its own module so agents can navigate and edit it without reading the
whole storage/database.py file.
"""

import json
import uuid


class SessionMixin:
    """Sessions, messages, and methodology state."""

    def create_session(self, methodology="auto", modality="text") -> str:
        sid = str(uuid.uuid4())
        self.conn.execute("INSERT INTO sessions VALUES (?, ?, ?, ?, NULL, 'active', NULL)",
                          (sid, methodology, modality, self.now()))
        self.conn.commit()
        return sid

    def add_message(self, session_id: str, role: str, content: str, delivery_status="delivered") -> str:
        mid = str(uuid.uuid4())
        self.conn.execute("INSERT INTO messages VALUES (?, ?, ?, ?, ?, ?)",
                          (mid, session_id, role, content, self.now(), delivery_status))
        self.conn.commit()
        return mid

    def get_messages(self, session_id: str) -> list[dict]:
        rows = self.conn.execute("SELECT role, content FROM messages WHERE session_id=? ORDER BY created_at, rowid", (session_id,)).fetchall()
        return [{"role": role, "content": content} for role, content in rows]

    def get_message_records(self, session_id: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT id, role, content, created_at, delivery_status FROM messages "
            "WHERE session_id=? ORDER BY created_at, rowid", (session_id,),
        ).fetchall()
        return [{"id": row[0], "role": row[1], "content": row[2],
                 "created_at": row[3], "delivery_status": row[4]} for row in rows]

    def get_source_message(self, message_id: str) -> dict | None:
        """Return one exact source record; callers must enforce provenance scope."""
        row = self.conn.execute(
            "SELECT id, session_id, role, content, created_at, delivery_status FROM messages WHERE id=?",
            (message_id,),
        ).fetchone()
        if row is None:
            return None
        return dict(zip(("id", "session_id", "role", "content", "created_at", "delivery_status"), row))

    def list_sessions(self) -> list[tuple]:
        return self.conn.execute("SELECT id, methodology, modality, started_at, status FROM sessions ORDER BY started_at DESC").fetchall()

    def get_methodology_state(self, session_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT objective, selected, rationale, confidence, needs_clarification "
            "FROM session_methodology_state WHERE session_id=?", (session_id,),
        ).fetchone()
        if not row:
            return None
        state = {"objective": row[0], "selected": row[1], "rationale": row[2],
                "confidence": row[3], "needs_clarification": bool(row[4])}
        exploration = self.get_exploration_state(session_id)
        if exploration is not None:
            state["exploration"] = exploration
        return state

    def set_methodology_state(self, session_id: str, objective: str, recommendation) -> None:
        self.conn.execute(
            "INSERT INTO session_methodology_state "
            "(session_id, objective, selected, rationale, confidence, needs_clarification, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(session_id) DO UPDATE SET "
            "objective=excluded.objective, selected=excluded.selected, rationale=excluded.rationale, "
            "confidence=excluded.confidence, needs_clarification=excluded.needs_clarification, "
            "updated_at=excluded.updated_at",
            (session_id, objective, recommendation.selected, recommendation.rationale,
             recommendation.confidence, int(recommendation.needs_clarification), self.now()),
        )
        exploration = getattr(recommendation, "exploration", None)
        if exploration is None:
            exploration = getattr(recommendation, "exploration_state", None)
        if exploration is None:
            exploration = getattr(recommendation, "exploration_record", None)
        if exploration is not None:
            self.set_exploration_state(session_id, exploration)
        self.conn.commit()

    def get_exploration_state(self, session_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT state FROM session_exploration_state WHERE session_id=?", (session_id,),
        ).fetchone()
        if not row:
            return None
        try:
            data = json.loads(row[0])
        except (TypeError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        try:
            from psyche.conversation.methodology import normalize_exploration_state

            normalized = normalize_exploration_state(data)
            if normalized is not None:
                return normalized
        except Exception:
            pass
        return data

    def set_exploration_state(self, session_id: str, exploration) -> None:
        try:
            from psyche.conversation.methodology import normalize_exploration_state

            data = normalize_exploration_state(exploration)
        except Exception:
            data = None
        if data is None:
            if hasattr(exploration, "model_dump"):
                try:
                    data = exploration.model_dump()
                except Exception:
                    data = None
            elif isinstance(exploration, dict):
                data = exploration
            else:
                data = {"value": str(exploration)}
        if data is None:
            data = {}
        # Ensure session exists? FK; allow.
        self.conn.execute(
            "INSERT INTO session_exploration_state (session_id, state, updated_at) "
            "VALUES (?, ?, ?) ON CONFLICT(session_id) DO UPDATE SET "
            "state=excluded.state, updated_at=excluded.updated_at",
            (session_id, json.dumps(data, ensure_ascii=False, default=str), self.now()),
        )
        self.conn.commit()

    def delete_exploration_state(self, session_id: str) -> bool:
        cursor = self.conn.execute(
            "DELETE FROM session_exploration_state WHERE session_id=?", (session_id,),
        )
        self.conn.commit()
        return cursor.rowcount > 0

    def invalidate_exploration_state_for_source(self, source_id: str, *, source_session_id: str | None = None) -> None:
        """Invalidate linked and unproven derived state for a deleted message."""
        from psyche.conversation.exploration_transitions import remove_source_references

        def has_reference(value):
            if isinstance(value, dict):
                return any(has_reference(item) for item in value.values())
            if isinstance(value, list):
                return any(has_reference(item) for item in value)
            return isinstance(value, str) and value == source_id

        rows = self.conn.execute(
            "SELECT session_id, state FROM session_exploration_state",
        ).fetchall()
        for session_id, raw in rows:
            same_session = session_id == source_session_id
            try:
                parsed = json.loads(raw)
                if not isinstance(parsed, dict):
                    raise ValueError("Invalid exploration state")
                if not same_session and not has_reference(parsed):
                    continue
                updated = remove_source_references(parsed, source_id, clear_unlinked=True)
            except Exception:
                # A malformed state in the source session cannot establish
                # that its free-form content is independent of the source.
                if same_session or source_id in str(raw):
                    self.conn.execute(
                        "DELETE FROM session_exploration_state WHERE session_id=?", (session_id,),
                    )
                continue
            self.conn.execute(
                "UPDATE session_exploration_state SET state=?, updated_at=? WHERE session_id=?",
                (json.dumps(updated, ensure_ascii=False, default=str), self.now(), session_id),
            )
        self._commit()

    # Aliases for compatibility with alternate naming.
    get_session_exploration_state = get_exploration_state
    set_session_exploration_state = set_exploration_state
    update_exploration_state = set_exploration_state

    def session_exists(self, session_id: str) -> bool:
        return self.conn.execute("SELECT 1 FROM sessions WHERE id=?", (session_id,)).fetchone() is not None
