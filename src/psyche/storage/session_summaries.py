"""Extractive session-summary storage mixin for Database.

Kept in its own module so agents can navigate and edit it without reading the
whole storage/database.py file.
"""
import json


class SessionSummaryMixin:
    SESSION_SUMMARY_MAX_EXCERPTS = 4
    SESSION_SUMMARY_EXCERPT_CHARS = 240

    @classmethod
    def _build_extractive_session_summary(cls, messages: list[dict]) -> tuple[str | None, list[tuple]]:
        """Create a bounded recap from verbatim user excerpts, never model inference."""
        user_messages = []
        for message in messages:
            if message["role"] != "user" or not message["content"].strip():
                continue
            content = message["content"]
            start = len(content) - len(content.lstrip())
            end = len(content.rstrip())
            user_messages.append({
                "id": message["id"], "content": content,
                "start": start, "end": max(start, end),
            })
        if not user_messages:
            return None, []

        # Preserve chronology anchors, then fill remaining slots with the longest
        # user messages. This is only a deterministic excerpt selector, not a
        # relevance or psychological-importance classifier.
        selected = {0, len(user_messages) - 1}
        remaining = cls.SESSION_SUMMARY_MAX_EXCERPTS - len(selected)
        if remaining > 0:
            candidates = sorted(
                (index for index in range(len(user_messages)) if index not in selected),
                key=lambda index: (-(user_messages[index]["end"] - user_messages[index]["start"]), index),
            )
            selected.update(candidates[:remaining])

        lines = ["Extractive session recap (derived verbatim user excerpts; not interpretation):"]
        sources = []
        for ordinal, index in enumerate(sorted(selected)):
            message = user_messages[index]
            start = message["start"]
            excerpt_end = min(message["end"], start + cls.SESSION_SUMMARY_EXCERPT_CHARS)
            excerpt = message["content"][start:excerpt_end]
            truncated = excerpt_end < message["end"]
            lines.append(
                f"- User message {message['id']} [char:{start}-{excerpt_end}]: "
                f"{json.dumps(excerpt, ensure_ascii=False)}"
                + (" [excerpt truncated]" if truncated else "")
            )
            sources.append((message["id"], ordinal, start, excerpt_end))
        return "\n".join(lines), sources

    def end_session(self, session_id: str):
        """Complete a session and atomically persist its linked extractive recap."""
        try:
            self.conn.execute("BEGIN IMMEDIATE")
            messages = self.get_message_records(session_id)
            summary, sources = self._build_extractive_session_summary(messages)
            cursor = self.conn.execute(
                "UPDATE sessions SET status='completed', ended_at=?, summary=? WHERE id=?",
                (self.now(), summary, session_id),
            )
            if not cursor.rowcount:
                self.conn.rollback()
                return
            self.conn.execute("DELETE FROM session_summary_sources WHERE session_id=?", (session_id,))
            self.conn.executemany(
                "INSERT INTO session_summary_sources "
                "(session_id, message_id, ordinal, start_char, end_char) VALUES (?, ?, ?, ?, ?)",
                [(session_id, message_id, ordinal, start, end)
                 for message_id, ordinal, start, end in sources],
            )
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    def get_session_summary(self, session_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT summary FROM sessions WHERE id=?", (session_id,),
        ).fetchone()
        if not row or row[0] is None:
            return None
        sources = self.conn.execute(
            "SELECT message_id, start_char, end_char FROM session_summary_sources "
            "WHERE session_id=? ORDER BY ordinal", (session_id,),
        ).fetchall()
        return {
            "content": row[0],
            "sources": [
                {"message_id": message_id, "start_char": start, "end_char": end}
                for message_id, start, end in sources
            ],
        }

