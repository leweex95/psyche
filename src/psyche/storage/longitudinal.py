"""Encrypted longitudinal exploration item storage and semantic retrieval."""

from __future__ import annotations

import json
import uuid


class LongitudinalMixin:
    LONGITUDINAL_CATEGORIES = {
        "disclosure", "unresolved_concern", "unresolved_question", "answered_question", "boundary", "exercise", "hypothesis",
    }
    LONGITUDINAL_STATUSES = {
        "active", "closed", "reopened", "deferred", "abandoned", "rejected", "removed", "expired",
        "superseded", "invalidated",
    }
    _RETRIEVABLE_LONGITUDINAL_STATUSES = {"active", "reopened"}
    _LONGITUDINAL_TRANSITIONS = {
        "active": {"closed", "reopened", "deferred", "abandoned", "rejected", "removed", "expired", "superseded", "invalidated"},
        "reopened": {"closed", "deferred", "abandoned", "rejected", "removed", "expired", "superseded", "invalidated"},
        "closed": {"reopened", "removed", "expired", "superseded", "invalidated"},
        "deferred": {"reopened", "abandoned", "removed", "expired", "superseded", "invalidated"},
        "abandoned": {"reopened", "removed", "expired", "superseded", "invalidated"},
        "expired": {"reopened", "removed", "superseded", "invalidated"},
        "rejected": {"removed", "invalidated"},
        "superseded": {"removed", "invalidated"},
        "removed": set(),
        "invalidated": set(),
    }

    def upsert_longitudinal_item(self, *, item_id: str, session_id: str, category: str,
                                 content: str, epistemic_status: str, source_message_ids: list[str],
                                 topic: str | None = None, uncertainty: float | None = None,
                                 lifecycle_status: str = "active") -> bool:
        """Persist only source-linked structured state; never promote it to approved memory."""
        if category not in self.LONGITUDINAL_CATEGORIES:
            raise ValueError("Unsupported longitudinal category.")
        if epistemic_status not in {"user_reported", "user_confirmed", "model_hypothesis", "model_derived"}:
            raise ValueError("Unsupported longitudinal epistemic status.")
        if lifecycle_status not in self.LONGITUDINAL_STATUSES:
            raise ValueError("Unsupported longitudinal lifecycle status.")
        content = str(content).strip()
        sources = list(dict.fromkeys(str(value) for value in source_message_ids if value))
        if not content or len(content) > 2000 or not sources:
            return False
        if uncertainty is not None and not 0 <= float(uncertainty) <= 1:
            raise ValueError("Uncertainty must be between 0 and 1.")
        for source_id in sources:
            source = self.conn.execute("SELECT role FROM messages WHERE id=?", (source_id,)).fetchone()
            if source is None or source[0] != "user":
                return False
        now = self.now()
        try:
            self.conn.execute("BEGIN IMMEDIATE")
            existing = self.conn.execute(
                "SELECT lifecycle_status FROM longitudinal_items WHERE id=?", (item_id,),
            ).fetchone()
            if existing and existing[0] not in self._RETRIEVABLE_LONGITUDINAL_STATUSES:
                self.conn.rollback()
                return False
            if existing:
                previous_sources = {
                    row[0] for row in self.conn.execute(
                        "SELECT message_id FROM longitudinal_item_sources WHERE item_id=?", (item_id,),
                    ).fetchall()
                }
                newly_linked_evidence = bool(set(sources) - previous_sources)
                self.conn.execute(
                    "UPDATE longitudinal_items SET content=?, epistemic_status=?, topic=?, uncertainty=?, "
                    "updated_at=?, last_confirmed_at=CASE WHEN ? THEN ? ELSE last_confirmed_at END WHERE id=?",
                    (content, epistemic_status, topic, uncertainty, now, int(newly_linked_evidence), now, item_id),
                )
            else:
                self.conn.execute(
                    "INSERT INTO longitudinal_items VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (item_id, session_id, category, content, epistemic_status, lifecycle_status,
                     topic, uncertainty, now, now, now),
                )
                self.conn.execute(
                    "INSERT INTO longitudinal_item_events VALUES (?, ?, ?, NULL, ?, ?, ?)",
                    (str(uuid.uuid4()), item_id, lifecycle_status.upper(), lifecycle_status, sources[0], now),
                )
            for source_id in sources:
                self.conn.execute(
                    "INSERT OR IGNORE INTO longitudinal_item_sources "
                    "(item_id, message_id, source_role, created_at) VALUES (?, ?, 'user', ?)",
                    (item_id, source_id, now),
                )
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise
        return True

    def list_longitudinal_items(self, *, include_inactive: bool = False) -> list[dict]:
        query = "SELECT id, session_id, category, content, epistemic_status, lifecycle_status, topic, uncertainty, created_at, updated_at, last_confirmed_at FROM longitudinal_items"
        args: tuple = ()
        if not include_inactive:
            query += " WHERE lifecycle_status IN ('active','reopened')"
        rows = self.conn.execute(query + " ORDER BY updated_at DESC, id", args).fetchall()
        result = []
        for row in rows:
            sources = [item[0] for item in self.conn.execute(
                "SELECT message_id FROM longitudinal_item_sources WHERE item_id=? ORDER BY message_id",
                (row[0],),
            ).fetchall()]
            result.append({
                "id": row[0], "session_id": row[1], "category": row[2], "content": row[3],
                "epistemic_status": row[4], "lifecycle_status": row[5], "topic": row[6],
                "uncertainty": row[7], "created_at": row[8], "updated_at": row[9],
                "last_confirmed_at": row[10], "source_message_ids": sources,
            })
        return result

    def set_longitudinal_item_status(self, item_id: str, status: str,
                                     source_message_id: str) -> bool:
        if status not in self.LONGITUDINAL_STATUSES - {"active"}:
            raise ValueError("Unsupported longitudinal lifecycle transition.")
        source = self.conn.execute(
            "SELECT role FROM messages WHERE id=?", (source_message_id,),
        ).fetchone()
        if source is None or source[0] != "user":
            raise ValueError("Lifecycle transitions require an existing user-message source.")
        current = self.conn.execute(
            "SELECT lifecycle_status FROM longitudinal_items WHERE id=?", (item_id,),
        ).fetchone()
        if not current:
            return False
        if current[0] == status:
            return True
        if status not in self._LONGITUDINAL_TRANSITIONS.get(current[0], set()):
            return False
        now = self.now()
        self.conn.execute(
            "UPDATE longitudinal_items SET lifecycle_status=?, updated_at=?, last_confirmed_at=? WHERE id=?",
            (status, now, now, item_id),
        )
        self.conn.execute(
            "INSERT INTO longitudinal_item_sources "
            "(item_id, message_id, source_role, created_at) VALUES (?, ?, 'user', ?) "
            "ON CONFLICT(item_id,message_id) DO NOTHING",
            (item_id, source_message_id, now),
        )
        self.conn.execute(
            "INSERT INTO longitudinal_item_events VALUES (?, ?, ?, ?, ?, ?, ?)",
            (str(uuid.uuid4()), item_id, status.upper(), current[0], status, source_message_id, now),
        )
        self.conn.commit()
        return True

    def set_longitudinal_question_status(self, item_id: str, status: str,
                                         source_message_id: str) -> bool:
        if status not in {"answered", "deferred", "abandoned"}:
            raise ValueError("Unsupported question lifecycle transition.")
        source = self.conn.execute(
            "SELECT role FROM messages WHERE id=?", (source_message_id,),
        ).fetchone()
        if source is None or source[0] != "user":
            raise ValueError("Question resolution requires a user-message evidence source.")
        row = self.conn.execute(
            "SELECT category, lifecycle_status FROM longitudinal_items WHERE id=?", (item_id,),
        ).fetchone()
        if not row or row[0] not in {"unresolved_question", "answered_question"}:
            return False
        if row[1] not in self._RETRIEVABLE_LONGITUDINAL_STATUSES:
            return False
        now = self.now()
        if status == "answered":
            self.conn.execute(
                "UPDATE longitudinal_items SET category='answered_question', lifecycle_status='active', "
                "updated_at=?, last_confirmed_at=? WHERE id=?", (now, now, item_id),
            )
        else:
            self.conn.execute(
                "UPDATE longitudinal_items SET lifecycle_status=?, updated_at=?, last_confirmed_at=? WHERE id=?",
                (status, now, now, item_id),
            )
        self.conn.execute(
            "INSERT INTO longitudinal_item_sources "
            "(item_id, message_id, source_role, created_at) VALUES (?, ?, 'user', ?) "
            "ON CONFLICT(item_id,message_id) DO NOTHING", (item_id, source_message_id, now),
        )
        self.conn.execute(
            "INSERT INTO longitudinal_item_events VALUES (?, ?, ?, ?, ?, ?, ?)",
            (str(uuid.uuid4()), item_id, status.upper(), row[1],
             "active" if status == "answered" else status, source_message_id, now),
        )
        self.conn.commit()
        return True

    def delete_longitudinal_item(self, item_id: str) -> bool:
        cursor = self.conn.execute("DELETE FROM longitudinal_items WHERE id=?", (item_id,))
        self.conn.commit()
        return cursor.rowcount > 0

    def delete_orphaned_longitudinal_items(self) -> None:
        self.conn.execute(
            "DELETE FROM longitudinal_items WHERE NOT EXISTS ("
            "SELECT 1 FROM longitudinal_item_sources WHERE item_id=longitudinal_items.id)"
        )
        self.conn.commit()

    def store_longitudinal_embedding(self, item_id: str, *, provider: str, model: str,
                                     vector: list[float]) -> None:
        self.conn.execute(
            "INSERT INTO longitudinal_item_embeddings VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(item_id) DO UPDATE SET provider=excluded.provider, model=excluded.model, "
            "vector=excluded.vector, updated_at=excluded.updated_at",
            (item_id, provider, model, json.dumps(vector, separators=(",", ":")), self.now()),
        )
        self.conn.commit()

    def search_longitudinal_items(self, query: str, *, embedding_provider=None,
                                  limit: int = 8, min_similarity: float = 0.35) -> list[dict]:
        """Rank active items by local vector similarity only; no keyword fallback."""
        if embedding_provider is None or not query.strip() or limit < 1:
            return []
        try:
            from psyche.memory.embeddings import cosine_similarity, normalize

            query_vector = normalize(embedding_provider.embed(query))
        except Exception:
            return []
        ranked = []
        for item in self.list_longitudinal_items():
            saved = self.conn.execute(
                "SELECT provider, model, vector FROM longitudinal_item_embeddings WHERE item_id=?",
                (item["id"],),
            ).fetchone()
            if saved is not None and (saved[0] != embedding_provider.provider_id
                                      or saved[1] != embedding_provider.model_id):
                continue
            if saved is None:
                try:
                    vector = normalize(embedding_provider.embed(item["content"]))
                except Exception:
                    continue
                self.store_longitudinal_embedding(
                    item["id"], provider=embedding_provider.provider_id,
                    model=embedding_provider.model_id, vector=vector,
                )
            else:
                try:
                    vector = json.loads(saved[2])
                except (TypeError, ValueError):
                    continue
            try:
                similarity = cosine_similarity(query_vector, vector)
            except (TypeError, ValueError):
                continue
            if similarity >= min_similarity:
                ranked.append((similarity, item))
        ranked.sort(key=lambda pair: pair[0], reverse=True)
        return [{**item, "semantic_similarity": score} for score, item in ranked[:limit]]
