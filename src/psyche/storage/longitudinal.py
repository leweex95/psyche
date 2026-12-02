"""Encrypted longitudinal exploration item storage and semantic retrieval."""

from __future__ import annotations

import hashlib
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
    _QUESTION_CATEGORIES = {"unresolved_question", "answered_question"}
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
    _SOURCE_ROLES = {
        "user", "claim_evidence", "question_context", "answer_evidence",
        "correction_evidence", "lifecycle_transition",
    }
    _TRANSITION_STATUSES = {"closed", "reopened", "deferred", "abandoned", "expired", "superseded"}

    @staticmethod
    def _content_hash(content: str, answer: str | None = None) -> str:
        payload = (content or "") + "\x1f" + (answer or "")
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    @staticmethod
    def _valid_source_role(role: object) -> str | None:
        text = str(role).strip() if role is not None else ""
        return text if text in LongitudinalMixin._SOURCE_ROLES else None

    def _transaction(self, depth: int) -> tuple[int, bool]:
        if depth == 0:
            self.conn.execute("BEGIN IMMEDIATE")
        return depth + 1, True

    def _normalize_source_roles(self, sources: list[str], source_roles, default_role: str) -> dict[str, list[str]]:
        roles_by_source = {source: [default_role] for source in sources}
        if source_roles is None:
            return roles_by_source
        if isinstance(source_roles, str):
            role = self._valid_source_role(source_roles)
            if role is not None:
                for source in sources:
                    roles_by_source[source] = [role]
            return roles_by_source
        if isinstance(source_roles, dict):
            for key, value in source_roles.items():
                source = str(key)
                if source not in roles_by_source:
                    continue
                if isinstance(value, (list, tuple, set)):
                    roles = [self._valid_source_role(item) for item in value]
                    roles = [role for role in roles if role is not None]
                else:
                    role = self._valid_source_role(value)
                    roles = [role] if role is not None else []
                if roles:
                    roles_by_source[source] = roles
            return roles_by_source
        if isinstance(source_roles, (list, tuple)):
            if len(source_roles) == len(sources) and all(isinstance(item, str) for item in source_roles):
                for source, role_text in zip(sources, source_roles):
                    role = self._valid_source_role(role_text)
                    if role is not None:
                        roles_by_source[source] = [role]
                return roles_by_source
            if all(isinstance(item, dict) for item in source_roles):
                for item in source_roles:
                    source = item.get("message_id") or item.get("source_message_id") or item.get("source_id") or item.get("id")
                    source = str(source) if source is not None else None
                    if source not in roles_by_source:
                        continue
                    role_value = item.get("role") or item.get("source_role")
                    if isinstance(role_value, (list, tuple, set)):
                        roles = [self._valid_source_role(value) for value in role_value]
                        roles = [role for role in roles if role is not None]
                    else:
                        role = self._valid_source_role(role_value)
                        roles = [role] if role is not None else []
                    if roles:
                        roles_by_source[source] = roles
                return roles_by_source
            if all(isinstance(item, str) for item in source_roles):
                roles = [self._valid_source_role(item) for item in source_roles]
                roles = [role for role in roles if role is not None]
                if roles:
                    for source in sources:
                        roles_by_source[source] = list(roles)
            return roles_by_source
        return roles_by_source

    def upsert_longitudinal_item(self, *, item_id: str, session_id: str, category: str,
                                  content: str, epistemic_status: str, source_message_ids: list[str],
                                  topic: str | None = None, uncertainty: float | None = None,
                                  lifecycle_status: str = "active",
                                  answer=None, answer_text=None, answer_content=None,
                                  answer_message_id=None, answer_source_message_id=None,
                                  answer_source=None, answer_source_id=None,
                                  answer_source_message_ids=None, answer_message_ids=None,
                                  answer_sources=None, answer_evidence=None,
                                  answer_evidence_ids=None, question_source_message_id=None,
                                  source_roles=None, source_role=None, provenance=None) -> bool:
        """Persist only source-linked structured state; never promote it to approved memory."""
        if category not in self.LONGITUDINAL_CATEGORIES:
            raise ValueError("Unsupported longitudinal category.")
        if epistemic_status not in {"user_reported", "user_confirmed", "model_hypothesis", "model_derived"}:
            raise ValueError("Unsupported longitudinal epistemic status.")
        if lifecycle_status not in self.LONGITUDINAL_STATUSES:
            raise ValueError("Unsupported longitudinal lifecycle status.")
        content = str(content).strip() if content is not None else ""
        answer_value = answer if answer is not None else (answer_text if answer_text is not None else answer_content)
        answer_value = None if answer_value is None else str(answer_value).strip()
        if answer_value == "":
            answer_value = None
        if answer_value is not None and len(answer_value) > 2000:
            return False
        if not content or len(content) > 2000:
            return False
        if uncertainty is not None and not 0 <= float(uncertainty) <= 1:
            raise ValueError("Uncertainty must be between 0 and 1.")

        sources = list(dict.fromkeys(str(value) for value in source_message_ids if value is not None and str(value).strip()))
        answer_sources = []
        for value in (answer_source_message_ids, answer_message_ids,
                      answer_evidence, answer_evidence_ids):
            if value is None:
                continue
            if isinstance(value, str):
                value = [value]
            if isinstance(value, (list, tuple, set)):
                answer_sources.extend(str(item) for item in value if item is not None and str(item).strip())
        for value in (answer_source_message_id, answer_message_id, answer_source,
                      answer_source_id):
            if value is not None and str(value).strip():
                answer_sources.append(str(value).strip())
        answer_sources = list(dict.fromkeys(answer_sources))
        # Require actual answer content and valid answer evidence together.
        if answer_value is not None and not answer_sources:
            answer_value = None
        if answer_value is None:
            answer_sources = []
        if question_source_message_id is not None and str(question_source_message_id).strip():
            question_source = str(question_source_message_id).strip()
            if question_source not in sources:
                sources.insert(0, question_source)

        if provenance is not None:
            source_roles = provenance
        if not sources and answer_sources:
            sources = list(answer_sources)
        if not sources:
            return False

        all_sources = list(dict.fromkeys(sources + answer_sources))
        for source_id in all_sources:
            source = self.conn.execute("SELECT role FROM messages WHERE id=?", (source_id,)).fetchone()
            if source is None or source[0] != "user":
                return False

        default_role = "question_context" if category in {"unresolved_question", "answered_question"} else "claim_evidence"
        if source_role is not None:
            role = self._valid_source_role(source_role)
            if role is not None:
                default_role = role
        roles_by_source = self._normalize_source_roles(sources, source_roles, default_role)
        for source in answer_sources:
            roles_by_source.setdefault(source, [])
            if "answer_evidence" not in roles_by_source[source]:
                roles_by_source[source].append("answer_evidence")

        primary_answer_source = answer_sources[0] if answer_sources else (
            str(answer_source_message_id).strip() if answer_source_message_id is not None and str(answer_source_message_id).strip()
            else (str(answer_message_id).strip() if answer_message_id is not None and str(answer_message_id).strip() else None)
        )
        if primary_answer_source is not None and primary_answer_source not in answer_sources:
            answer_sources.insert(0, primary_answer_source)
            all_sources = list(dict.fromkeys(all_sources + [primary_answer_source]))
            if primary_answer_source not in roles_by_source:
                roles_by_source[primary_answer_source] = ["answer_evidence"]
            elif "answer_evidence" not in roles_by_source[primary_answer_source]:
                roles_by_source[primary_answer_source].append("answer_evidence")

        depth = getattr(self, "_transaction_depth", 0)
        try:
            if depth == 0:
                self.conn.execute("BEGIN IMMEDIATE")
            self._transaction_depth = depth + 1
            existing = self.conn.execute(
                "SELECT lifecycle_status, content, answer, category "
                "FROM longitudinal_items WHERE id=?", (item_id,),
            ).fetchone()
            if existing and (
                existing[3] != category
                and {existing[3], category} != self._QUESTION_CATEGORIES
            ):
                if depth == 0:
                    self.conn.rollback()
                return False
            if existing and existing[0] not in self._RETRIEVABLE_LONGITUDINAL_STATUSES:
                if depth == 0:
                    self.conn.rollback()
                return False
            previous_sources = set()
            if existing:
                if answer_sources:
                    self.conn.execute(
                        "DELETE FROM longitudinal_item_sources WHERE item_id=? AND source_role='answer_evidence'",
                        (item_id,),
                    )
                previous_sources = {
                    row[0] for row in self.conn.execute(
                        "SELECT message_id FROM longitudinal_item_sources WHERE item_id=?", (item_id,),
                    ).fetchall()
                }
                newly_linked_evidence = bool(set(all_sources) - previous_sources)
                # Invalidate cached embeddings when content or answer changes.
                if existing[1] != content or (answer_value is not None and existing[2] != answer_value):
                    self.conn.execute("DELETE FROM longitudinal_item_embeddings WHERE item_id=?", (item_id,))
                self.conn.execute(
                    "UPDATE longitudinal_items SET content=?, epistemic_status=?, topic=?, uncertainty=?, "
                    "answer=COALESCE(?, answer), answer_source_message_id=COALESCE(?, answer_source_message_id), "
                    "updated_at=?, "
                    "last_confirmed_at=CASE WHEN ? THEN ? ELSE last_confirmed_at END WHERE id=?",
                    (content, epistemic_status, topic, uncertainty, answer_value,
                     primary_answer_source, self.now(), int(newly_linked_evidence), self.now(), item_id),
                )
            else:
                self.conn.execute(
                    "INSERT INTO longitudinal_items VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (item_id, session_id, category, content, epistemic_status, lifecycle_status,
                     topic, uncertainty, self.now(), self.now(), self.now(), answer_value,
                     primary_answer_source),
                )
                self.conn.execute(
                    "INSERT INTO longitudinal_item_events VALUES (?, ?, ?, NULL, ?, ?, ?)",
                    (str(uuid.uuid4()), item_id, lifecycle_status.upper(), lifecycle_status, sources[0], self.now()),
                )
            for source_id in all_sources:
                roles = roles_by_source.get(source_id, [default_role])
                for role in roles:
                    role = self._valid_source_role(role)
                    if role is None:
                        role = default_role
                    self.conn.execute(
                        "INSERT OR IGNORE INTO longitudinal_item_sources "
                        "(item_id, message_id, source_role, created_at) VALUES (?, ?, ?, ?)",
                        (item_id, source_id, role, self.now()),
                    )
            self.conn.commit() if depth == 0 else None
        except Exception:
            if depth == 0:
                self.conn.rollback()
            raise
        finally:
            self._transaction_depth = depth
        return True

    def list_longitudinal_items(self, *, include_inactive: bool = False,
                                lifecycle_statuses=None) -> list[dict]:
        query = "SELECT id, session_id, category, content, epistemic_status, lifecycle_status, topic, uncertainty, created_at, updated_at, last_confirmed_at, answer, answer_source_message_id FROM longitudinal_items"
        args: tuple = ()
        if lifecycle_statuses is not None:
            requested = lifecycle_statuses
            if isinstance(requested, str):
                requested = [requested]
            allowed = [str(s) for s in requested if str(s) in self.LONGITUDINAL_STATUSES]
            if not allowed:
                return []
            placeholders = ",".join("?" for _ in allowed)
            query += f" WHERE lifecycle_status IN ({placeholders})"
            args = tuple(allowed)
        elif not include_inactive:
            query += " WHERE lifecycle_status IN ('active','reopened')"
        rows = self.conn.execute(query + " ORDER BY updated_at DESC, id", args).fetchall()
        result = []
        for row in rows:
            source_rows = self.conn.execute(
                "SELECT message_id, source_role FROM longitudinal_item_sources WHERE item_id=? ORDER BY message_id, source_role",
                (row[0],),
            ).fetchall()
            source_ids = list(dict.fromkeys(item[0] for item in source_rows))
            roles_by_source: dict[str, list[str]] = {}
            for message_id, role in source_rows:
                roles_by_source.setdefault(message_id, [])
                if role not in roles_by_source[message_id]:
                    roles_by_source[message_id].append(role)
            answer_sources = [item[0] for item in source_rows if item[1] == "answer_evidence"]
            answer_sources = list(dict.fromkeys(answer_sources))
            result.append({
                "id": row[0], "session_id": row[1], "category": row[2], "content": row[3],
                "epistemic_status": row[4], "lifecycle_status": row[5], "topic": row[6],
                "uncertainty": row[7], "created_at": row[8], "updated_at": row[9],
                "last_confirmed_at": row[10], "source_message_ids": source_ids,
                "answer": row[11], "answer_source_message_id": row[12],
                "answer_source_message_ids": answer_sources or ([row[12]] if row[12] else []),
                "source_roles": roles_by_source,
                "sources": [{"message_id": message_id, "role": role} for message_id, role in source_rows],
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
            "SELECT category, lifecycle_status FROM longitudinal_items WHERE id=?", (item_id,),
        ).fetchone()
        if not current:
            return False
        if current[0] in self._QUESTION_CATEGORIES:
            raise ValueError("Question items require a question lifecycle transition.")
        if current[1] == status:
            # Still record the transition source as lifecycle evidence.
            depth = getattr(self, "_transaction_depth", 0)
            try:
                if depth == 0:
                    self.conn.execute("BEGIN IMMEDIATE")
                self._transaction_depth = depth + 1
                now = self.now()
                self.conn.execute(
                    "INSERT OR IGNORE INTO longitudinal_item_sources "
                    "(item_id, message_id, source_role, created_at) VALUES (?, ?, 'lifecycle_transition', ?)",
                    (item_id, source_message_id, now),
                )
                if depth == 0:
                    self.conn.commit()
            except Exception:
                if depth == 0:
                    self.conn.rollback()
                raise
            finally:
                self._transaction_depth = depth
            return True
        if status not in self._LONGITUDINAL_TRANSITIONS.get(current[1], set()):
            return False
        depth = getattr(self, "_transaction_depth", 0)
        try:
            if depth == 0:
                self.conn.execute("BEGIN IMMEDIATE")
            self._transaction_depth = depth + 1
            now = self.now()
            self.conn.execute(
                "UPDATE longitudinal_items SET lifecycle_status=?, updated_at=?, last_confirmed_at=? WHERE id=?",
                (status, now, now, item_id),
            )
            self.conn.execute(
                "INSERT OR IGNORE INTO longitudinal_item_sources "
                "(item_id, message_id, source_role, created_at) VALUES (?, ?, 'lifecycle_transition', ?)",
                (item_id, source_message_id, now),
            )
            self.conn.execute(
                "INSERT INTO longitudinal_item_events VALUES (?, ?, ?, ?, ?, ?, ?)",
                (str(uuid.uuid4()), item_id, status.upper(), current[1], status, source_message_id, now),
            )
            if depth == 0:
                self.conn.commit()
        except Exception:
            if depth == 0:
                self.conn.rollback()
            raise
        finally:
            self._transaction_depth = depth
        return True

    def set_longitudinal_question_status(self, item_id: str, status: str,
                                          source_message_id: str, *,
                                          answer=None, answer_text=None, answer_content=None,
                                          answer_message_id=None, answer_source_message_id=None,
                                          answer_source=None, answer_source_id=None,
                                          answer_source_message_ids=None, answer_message_ids=None,
                                          answer_sources=None, answer_evidence=None,
                                          answer_evidence_ids=None) -> bool:
        if status not in {"answered", "deferred", "abandoned"}:
            raise ValueError("Unsupported question lifecycle transition.")
        source = self.conn.execute(
            "SELECT role FROM messages WHERE id=?", (source_message_id,),
        ).fetchone()
        if source is None or source[0] != "user":
            raise ValueError("Question resolution requires a user-message evidence source.")
        row = self.conn.execute(
            "SELECT category, lifecycle_status, answer, answer_source_message_id FROM longitudinal_items WHERE id=?", (item_id,),
        ).fetchone()
        if not row or row[0] not in {"unresolved_question", "answered_question"}:
            return False
        if row[1] not in self._RETRIEVABLE_LONGITUDINAL_STATUSES:
            return False
        existing_answer = row[2]
        existing_answer_source = row[3]
        answer_value = answer if answer is not None else (answer_text if answer_text is not None else answer_content)
        answer_value = None if answer_value is None else str(answer_value).strip()
        if answer_value == "":
            answer_value = None
        answer_sources = []
        for value in (answer_source_message_ids, answer_message_ids,
                      answer_evidence, answer_evidence_ids):
            if value is None:
                continue
            if isinstance(value, str):
                value = [value]
            if isinstance(value, (list, tuple, set)):
                answer_sources.extend(str(item) for item in value if item is not None and str(item).strip())
        for value in (answer_source_message_id, answer_message_id, answer_source,
                      answer_source_id):
            if value is not None and str(value).strip():
                answer_sources.append(str(value).strip())
        answer_sources = list(dict.fromkeys(answer_sources))
        for source_id in answer_sources:
            source_row = self.conn.execute("SELECT role FROM messages WHERE id=?", (source_id,)).fetchone()
            if source_row is None or source_row[0] != "user":
                return False
        primary_answer_source = answer_sources[0] if answer_sources else None
        if status == "answered":
            # A replacement answer requires both content and evidence; it may
            # not inherit the previous answer's provenance.
            if answer_value is not None and not answer_sources:
                return False
            if answer_value is None and not existing_answer:
                return False
            if not answer_sources and not existing_answer_source:
                return False

        depth = getattr(self, "_transaction_depth", 0)
        try:
            if depth == 0:
                self.conn.execute("BEGIN IMMEDIATE")
            self._transaction_depth = depth + 1
            now = self.now()
            if status == "answered":
                self.conn.execute(
                    "UPDATE longitudinal_items SET category='answered_question', lifecycle_status='active', "
                    "answer=COALESCE(?, answer), answer_source_message_id=COALESCE(?, answer_source_message_id), "
                    "updated_at=?, last_confirmed_at=? WHERE id=?",
                    (answer_value, primary_answer_source, now, now, item_id),
                )
            else:
                self.conn.execute(
                    "UPDATE longitudinal_items SET lifecycle_status=?, updated_at=?, last_confirmed_at=? WHERE id=?",
                    (status, now, now, item_id),
                )
            self.conn.execute(
                "INSERT OR IGNORE INTO longitudinal_item_sources "
                "(item_id, message_id, source_role, created_at) VALUES (?, ?, 'lifecycle_transition', ?)",
                (item_id, source_message_id, now),
            )
            if answer_sources:
                self.conn.execute(
                    "DELETE FROM longitudinal_item_sources WHERE item_id=? AND source_role='answer_evidence'",
                    (item_id,),
                )
            for source_id in answer_sources:
                self.conn.execute(
                    "INSERT OR IGNORE INTO longitudinal_item_sources "
                    "(item_id, message_id, source_role, created_at) VALUES (?, ?, 'answer_evidence', ?)",
                    (item_id, source_id, now),
                )
            self.conn.execute(
                "INSERT INTO longitudinal_item_events VALUES (?, ?, ?, ?, ?, ?, ?)",
                (str(uuid.uuid4()), item_id, status.upper(), row[1],
                 "active" if status == "answered" else status, source_message_id, now),
            )
            if depth == 0:
                self.conn.commit()
        except Exception:
            if depth == 0:
                self.conn.rollback()
            raise
        finally:
            self._transaction_depth = depth
        return True

    def delete_longitudinal_item(self, item_id: str) -> bool:
        depth = getattr(self, "_transaction_depth", 0)
        try:
            if depth == 0:
                self.conn.execute("BEGIN IMMEDIATE")
            self._transaction_depth = depth + 1
            cursor = self.conn.execute("DELETE FROM longitudinal_items WHERE id=?", (item_id,))
            if depth == 0:
                self.conn.commit()
        except Exception:
            if depth == 0:
                self.conn.rollback()
            raise
        finally:
            self._transaction_depth = depth
        return cursor.rowcount > 0

    def delete_orphaned_longitudinal_items(self) -> None:
        depth = getattr(self, "_transaction_depth", 0)
        try:
            if depth == 0:
                self.conn.execute("BEGIN IMMEDIATE")
            self._transaction_depth = depth + 1
            self.conn.execute(
                "DELETE FROM longitudinal_items WHERE NOT EXISTS ("
                "SELECT 1 FROM longitudinal_item_sources WHERE item_id=longitudinal_items.id)"
            )
            if depth == 0:
                self.conn.commit()
        except Exception:
            if depth == 0:
                self.conn.rollback()
            raise
        finally:
            self._transaction_depth = depth

    def invalidate_longitudinal_dependencies(self, source_id: str) -> None:
        """Invalidate answer, transition, and provenance dependencies for a deleted source.

        Role-aware: lifecycle-transition evidence alone cannot support a psychological
        claim. Items that lose all claim-supporting sources are removed even if
        lifecycle-transition rows remain. Ambiguous transition histories are handled
        conservatively: at most one revert per item and only when the recorded
        transition exactly matches the current state.
        """
        _CLAIM_SUPPORTING_ROLES = {"claim_evidence", "question_context", "user", "answer_evidence"}
        depth = getattr(self, "_transaction_depth", 0)
        try:
            if depth == 0:
                self.conn.execute("BEGIN IMMEDIATE")
            self._transaction_depth = depth + 1
            now = self.now()
            answer_items = [row[0] for row in self.conn.execute(
                "SELECT DISTINCT item_id FROM longitudinal_item_sources "
                "WHERE message_id=? AND source_role='answer_evidence'",
                (source_id,),
            ).fetchall()]
            for item_id in answer_items:
                self.conn.execute(
                    "DELETE FROM longitudinal_item_sources WHERE item_id=? AND message_id=? "
                    "AND source_role='answer_evidence'",
                    (item_id, source_id),
                )
                remaining_answer = [row[0] for row in self.conn.execute(
                    "SELECT message_id FROM longitudinal_item_sources "
                    "WHERE item_id=? AND source_role='answer_evidence'",
                    (item_id,),
                ).fetchall()]
                row = self.conn.execute(
                    "SELECT category FROM longitudinal_items WHERE id=?", (item_id,),
                ).fetchone()
                if row is None:
                    continue
                if not remaining_answer:
                    if row[0] == "answered_question":
                        self.conn.execute(
                            "UPDATE longitudinal_items SET category='unresolved_question', lifecycle_status='active', "
                            "answer=NULL, answer_source_message_id=NULL, updated_at=? WHERE id=?",
                            (now, item_id),
                        )
                    else:
                        self.conn.execute(
                            "UPDATE longitudinal_items SET answer=NULL, answer_source_message_id=NULL, "
                            "updated_at=? WHERE id=?",
                            (now, item_id),
                        )
                    self.conn.execute(
                        "INSERT INTO longitudinal_item_events VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (str(uuid.uuid4()), item_id, "ANSWER_INVALIDATED", row[0],
                         "unresolved_question" if row[0] == "answered_question" else row[0],
                         source_id, now),
                    )
                else:
                    self.conn.execute(
                        "UPDATE longitudinal_items SET answer_source_message_id=?, updated_at=? WHERE id=?",
                        (remaining_answer[0], now, item_id),
                    )

            transition_events = self.conn.execute(
                "SELECT id, item_id, previous_status, proposed_status "
                "FROM longitudinal_item_events WHERE source_message_id=? ORDER BY rowid",
                (source_id,),
            ).fetchall()
            reverted_items = set()
            for event_id, item_id, previous_status, proposed_status in transition_events:
                if item_id in reverted_items:
                    continue
                if proposed_status not in self._TRANSITION_STATUSES:
                    continue
                current = self.conn.execute(
                    "SELECT lifecycle_status FROM longitudinal_items WHERE id=?", (item_id,),
                ).fetchone()
                if current is None or current[0] != proposed_status:
                    continue
                if previous_status not in self.LONGITUDINAL_STATUSES:
                    continue
                count = self.conn.execute(
                    "SELECT COUNT(*) FROM longitudinal_item_events "
                    "WHERE source_message_id=? AND item_id=? AND proposed_status IN ("
                    + ",".join("?" for _ in self._TRANSITION_STATUSES) + ")",
                    (source_id, item_id, *sorted(self._TRANSITION_STATUSES)),
                ).fetchone()[0]
                if count > 1:
                    continue
                self.conn.execute(
                    "UPDATE longitudinal_items SET lifecycle_status=?, updated_at=?, last_confirmed_at=? WHERE id=?",
                    (previous_status, now, now, item_id),
                )
                self.conn.execute(
                    "INSERT INTO longitudinal_item_events VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (str(uuid.uuid4()), item_id, "TRANSITION_INVALIDATED", proposed_status,
                     previous_status, source_id, now),
                )
                reverted_items.add(item_id)

            self.conn.execute("DELETE FROM longitudinal_item_sources WHERE message_id=?", (source_id,))
            orphan_items = [row[0] for row in self.conn.execute(
                "SELECT id FROM longitudinal_items WHERE NOT EXISTS ("
                "SELECT 1 FROM longitudinal_item_sources WHERE item_id=longitudinal_items.id "
                "AND ("
                "(longitudinal_items.category IN ('unresolved_question','answered_question') "
                "AND source_role='question_context') OR "
                "(longitudinal_items.category NOT IN ('unresolved_question','answered_question') "
                "AND source_role='claim_evidence')"
                "))"
            ).fetchall()]
            for orphan_id in orphan_items:
                self.conn.execute("DELETE FROM longitudinal_items WHERE id=?", (orphan_id,))
            self.conn.execute(
                "DELETE FROM longitudinal_items WHERE NOT EXISTS ("
                "SELECT 1 FROM longitudinal_item_sources WHERE item_id=longitudinal_items.id)"
            )
            if depth == 0:
                self.conn.commit()
        except Exception:
            if depth == 0:
                self.conn.rollback()
            raise
        finally:
            self._transaction_depth = depth

    def store_longitudinal_embedding(self, item_id: str, *, provider: str, model: str,
                                      vector: list[float], content_hash: str | None = None) -> None:
        if content_hash is None:
            row = self.conn.execute(
                "SELECT content, answer FROM longitudinal_items WHERE id=?", (item_id,),
            ).fetchone()
            content_hash = self._content_hash(row[0] if row else "", row[1] if row else None)
        depth = getattr(self, "_transaction_depth", 0)
        try:
            if depth == 0:
                self.conn.execute("BEGIN IMMEDIATE")
            self._transaction_depth = depth + 1
            self.conn.execute(
                "INSERT INTO longitudinal_item_embeddings "
                "(item_id, provider, model, vector, content_hash, updated_at) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(item_id) DO UPDATE SET provider=excluded.provider, model=excluded.model, "
                "vector=excluded.vector, content_hash=excluded.content_hash, updated_at=excluded.updated_at",
                (item_id, provider, model, json.dumps(vector, separators=(",", ":")), content_hash, self.now()),
            )
            if depth == 0:
                self.conn.commit()
        except Exception:
            if depth == 0:
                self.conn.rollback()
            raise
        finally:
            self._transaction_depth = depth

    def longitudinal_embedding_cache_coverage(self, embedding_provider=None) -> dict:
        items = self.list_longitudinal_items(include_inactive=True)
        total = len(items)
        item_ids = [item["id"] for item in items]
        cache_by_item = {}
        if item_ids:
            placeholders = ",".join("?" for _ in item_ids)
            for row in self.conn.execute(
                f"SELECT item_id, provider, model, content_hash FROM longitudinal_item_embeddings WHERE item_id IN ({placeholders})",
                tuple(item_ids),
            ).fetchall():
                cache_by_item[row[0]] = row
        cached = 0
        stale = 0
        for item in items:
            saved = cache_by_item.get(item["id"])
            current_hash = self._content_hash(item.get("content") or "", item.get("answer"))
            if saved is not None and (embedding_provider is None or (saved[1] == embedding_provider.provider_id and saved[2] == embedding_provider.model_id)) and saved[3] == current_hash:
                cached += 1
            elif saved is not None:
                stale += 1
        return {
            "total": total,
            "cached": cached,
            "missing": max(0, total - cached - stale),
            "stale": stale,
            "coverage": round(cached / max(1, total), 4),
        }

    def populate_longitudinal_embeddings(self, embedding_provider, *, limit=None,
                                         lifecycle_statuses=None, only_missing=True) -> int:
        if embedding_provider is None:
            return 0
        if lifecycle_statuses is not None:
            items = self.list_longitudinal_items(lifecycle_statuses=lifecycle_statuses)
        else:
            items = self.list_longitudinal_items(include_inactive=True)
        count = 0
        for item in items:
            if limit is not None and count >= limit:
                break
            current_hash = self._content_hash(item.get("content") or "", item.get("answer"))
            saved = self.conn.execute(
                "SELECT provider, model, content_hash FROM longitudinal_item_embeddings WHERE item_id=?",
                (item["id"],),
            ).fetchone()
            needs = True
            if saved is not None and saved[0] == embedding_provider.provider_id and saved[1] == embedding_provider.model_id and saved[2] == current_hash:
                needs = False
            if only_missing and not needs:
                continue
            try:
                from psyche.memory.embeddings import normalize
                embed_text = item.get("content") or ""
                if item.get("answer"):
                    embed_text = embed_text + "\n" + str(item["answer"])
                vector = normalize(embedding_provider.embed(embed_text))
            except Exception:
                continue
            self.store_longitudinal_embedding(
                item["id"], provider=embedding_provider.provider_id,
                model=embedding_provider.model_id, vector=vector,
                content_hash=current_hash,
            )
            count += 1
        return count

    def ensure_longitudinal_embeddings(self, embedding_provider, **kwargs) -> int:
        return self.populate_longitudinal_embeddings(embedding_provider, **kwargs)

    def embedding_cache_coverage(self, embedding_provider=None) -> dict:
        return self.longitudinal_embedding_cache_coverage(embedding_provider)

    def search_longitudinal_items(self, query: str, *, embedding_provider=None,
                                   limit: int = 8, min_similarity: float = 0.35,
                                   include_inactive: bool = False,
                                   statuses=None, lifecycle_statuses=None,
                                   max_regenerations=None) -> list[dict]:
        """Rank active items by local vector similarity only; no keyword fallback."""
        if embedding_provider is None or not query.strip() or limit < 1:
            return []
        if statuses is not None or lifecycle_statuses is not None:
            requested = statuses if statuses is not None else lifecycle_statuses
            if isinstance(requested, str):
                requested = {requested}
            else:
                requested = set(requested or [])
            allowed = requested & self.LONGITUDINAL_STATUSES
            # Conservative eligibility: expired/superseded/rejected/removed/
            # invalidated items are never retrievable, even if requested.
            allowed -= {"removed", "invalidated", "rejected", "expired", "superseded"}
            if not allowed:
                return []
        elif include_inactive:
            allowed = self.LONGITUDINAL_STATUSES - {"removed", "invalidated", "rejected", "expired", "superseded"}
        else:
            allowed = self._RETRIEVABLE_LONGITUDINAL_STATUSES
        try:
            from psyche.memory.embeddings import cosine_similarity, normalize

            query_vector = normalize(embedding_provider.embed(query))
        except Exception:
            return []
        ranked = []
        items = self.list_longitudinal_items(lifecycle_statuses=sorted(allowed))
        item_ids = [item["id"] for item in items]
        cache_by_item = {}
        if item_ids:
            placeholders = ",".join("?" for _ in item_ids)
            for row in self.conn.execute(
                f"SELECT item_id, provider, model, vector, content_hash "
                f"FROM longitudinal_item_embeddings WHERE item_id IN ({placeholders})",
                tuple(item_ids),
            ).fetchall():
                cache_by_item[row[0]] = row
        regen_count = 0
        if max_regenerations is None:
            max_regenerations = len(items)
        for item in items:
            current_hash = self._content_hash(item.get("content") or "", item.get("answer"))
            saved = cache_by_item.get(item["id"])
            vector = None
            if saved is not None and saved[1] == embedding_provider.provider_id and saved[2] == embedding_provider.model_id:
                if saved[4] == current_hash:
                    try:
                        vector = json.loads(saved[3])
                    except (TypeError, ValueError):
                        vector = None
            if vector is None:
                if regen_count >= max_regenerations:
                    continue
                regen_count += 1
                try:
                    embed_text = item["content"]
                    if item.get("answer"):
                        embed_text = embed_text + "\n" + str(item["answer"])
                    vector = normalize(embedding_provider.embed(embed_text))
                except Exception:
                    continue
                self.store_longitudinal_embedding(
                    item["id"], provider=embedding_provider.provider_id,
                    model=embedding_provider.model_id, vector=vector,
                    content_hash=current_hash,
                )
            try:
                similarity = cosine_similarity(query_vector, vector)
            except (TypeError, ValueError):
                continue
            if similarity >= min_similarity:
                ranked.append((similarity, item))
        ranked.sort(key=lambda pair: pair[0], reverse=True)
        return [{**item, "semantic_similarity": score} for score, item in ranked[:limit]]
