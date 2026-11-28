"""Session and message storage mixin for Database.

Kept in its own module so agents can navigate and edit it without reading the
whole storage/database.py file.
"""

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

    def list_sessions(self) -> list[tuple]:
        return self.conn.execute("SELECT id, methodology, modality, started_at, status FROM sessions ORDER BY started_at DESC").fetchall()

    def get_methodology_state(self, session_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT objective, selected, rationale, confidence, needs_clarification "
            "FROM session_methodology_state WHERE session_id=?", (session_id,),
        ).fetchone()
        if not row:
            return None
        return {"objective": row[0], "selected": row[1], "rationale": row[2],
                "confidence": row[3], "needs_clarification": bool(row[4])}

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
        self.conn.commit()

    def session_exists(self, session_id: str) -> bool:
        return self.conn.execute("SELECT 1 FROM sessions WHERE id=?", (session_id,)).fetchone() is not None
