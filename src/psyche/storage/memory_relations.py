"""Storage and review of typed relationships between memories."""

import json
import uuid

CONTROLLED_RELATION_TYPES = {
    "possible_contradiction", "related", "RELATED_TO", "SUPPORTS",
    "CONTRADICTS", "EVOLVED_FROM", "POSSIBLY_CONTRIBUTES_TO",
}
SYMMETRIC_RELATION_TYPES = {
    "possible_contradiction", "related", "RELATED_TO", "CONTRADICTS",
}
CONTROLLED_CLAIMANTS = {"user", "third_party", "therapist", "system", "unknown"}


class MemoryRelationsMixin:
    """Maintain relation evidence and invalidate dependent memory profiles."""

    # ---- Typed relationship helpers (Iteration 4A) ----
    def _normalize_relation_type(self, relation_type: str) -> str:
        return relation_type or "related"

    def propose_memory_relation(self, memory_id: str, related_memory_id: str,
                                 relation_type: str = "possible_contradiction",
                                 *, claimant=None, origin=None, uncertainty=False,
                                 rationale=None, evidence_refs=None,
                                 epistemic_status=None, directionality=None,
                                 **kwargs) -> str | None:
        relation_type = self._normalize_relation_type(relation_type)
        if relation_type not in CONTROLLED_RELATION_TYPES:
            return None
        if memory_id == related_memory_id:
            return None
        if claimant is None:
            claimant = origin if origin is not None else kwargs.get("origin", "user")
        if origin is None:
            origin = claimant
        if claimant not in CONTROLLED_CLAIMANTS:
            return None
        if directionality is None:
            directionality = "symmetric" if relation_type in SYMMETRIC_RELATION_TYPES else "directed"
        directionality = "symmetric" if directionality in {"symmetric", "bidirectional", "mutual"} else "directed"
        if epistemic_status is None:
            epistemic_status = "ai_hypothesis" if claimant == "system" else "user_reported"
        if isinstance(evidence_refs, str):
            try:
                evidence_refs = json.loads(evidence_refs)
            except json.JSONDecodeError:
                evidence_refs = [evidence_refs]
        if evidence_refs is None:
            evidence_refs = []
        rationale = None if rationale is None else str(rationale).strip() or None

        if relation_type in SYMMETRIC_RELATION_TYPES:
            memory_id, related_memory_id = sorted((memory_id, related_memory_id))

        rows = self.conn.execute(
            "SELECT id, status FROM memories WHERE id IN (?, ?)",
            (memory_id, related_memory_id),
        ).fetchall()
        if len(rows) != 2 or any(row[1] not in {"pending", "approved"} for row in rows):
            return None
        if not isinstance(evidence_refs, (list, tuple)) or any(
            not isinstance(source_id, str) for source_id in evidence_refs
        ):
            return None
        available_sources = {
            source[0] for endpoint in (memory_id, related_memory_id)
            for source in self.get_memory_sources(endpoint)
        }
        if not set(evidence_refs).issubset(available_sources):
            return None
        encoded_evidence_refs = json.dumps(evidence_refs, ensure_ascii=False)

        existing = self.conn.execute(
            "SELECT id, review_status FROM memory_relations WHERE memory_id=? AND related_memory_id=? AND relation_type=?",
            (memory_id, related_memory_id, relation_type),
        ).fetchone()
        if existing:
            if existing[1] in {"dismissed", "invalidated"}:
                return None
            now = self.now()
            self.conn.execute(
                "UPDATE memory_relations SET claimant=?, origin=?, uncertainty=?, epistemic_status=?, "
                "rationale=COALESCE(?, rationale), evidence_refs=?, updated_at=? "
                "WHERE id=? AND review_status='pending'",
                (claimant, origin, int(bool(uncertainty)), epistemic_status, rationale,
                  encoded_evidence_refs, now, existing[0]),
            )
            self._commit()
            return existing[0]

        relation_id, now = str(uuid.uuid4()), self.now()
        self.conn.execute(
            """INSERT INTO memory_relations (
               id, memory_id, related_memory_id, relation_type, directionality, origin,
               claimant, uncertainty, epistemic_status, review_status, rationale,
               evidence_refs, created_at, updated_at, reviewed_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, NULL)""",
            (relation_id, memory_id, related_memory_id, relation_type, directionality,
             origin, claimant, int(bool(uncertainty)), epistemic_status, rationale,
              encoded_evidence_refs, now, now),
        )
        for item_id, other_id in ((memory_id, related_memory_id), (related_memory_id, memory_id)):
            self.conn.execute(
                "INSERT INTO memory_events VALUES (?, ?, 'RELATION_PROPOSED', ?, ?, 'pending', ?)",
                (str(uuid.uuid4()), item_id, other_id, f"{relation_type}:{relation_id}", now),
            )
        self._invalidate_profiles()
        self._commit()
        return relation_id

    create_memory_relation = propose_memory_relation
    relate_memories = propose_memory_relation
    add_memory_relation = propose_memory_relation

    def list_memory_relations(self, review_status: str | None = "pending"):
        sql = """SELECT r.id, r.memory_id, a.statement, r.related_memory_id, b.statement,
                          r.relation_type, r.directionality, r.origin, r.claimant,
                          r.uncertainty, r.epistemic_status, r.review_status,
                          r.rationale, r.evidence_refs, r.created_at, r.updated_at, r.reviewed_at
                   FROM memory_relations r JOIN memories a ON a.id=r.memory_id
                   JOIN memories b ON b.id=r.related_memory_id"""
        args = ()
        if review_status is not None:
            sql += " WHERE r.review_status=?"
            args = (review_status,)
        return self.conn.execute(sql + " ORDER BY r.created_at", args).fetchall()

    def get_memory_relations(self, memory_id: str, review_status: str | None = None):
        sql = """SELECT r.id, r.memory_id, a.statement, r.related_memory_id, b.statement,
                          r.relation_type, r.directionality, r.origin, r.claimant,
                          r.uncertainty, r.epistemic_status, r.review_status,
                          r.rationale, r.evidence_refs, r.created_at, r.updated_at, r.reviewed_at
                   FROM memory_relations r JOIN memories a ON a.id=r.memory_id
                   JOIN memories b ON b.id=r.related_memory_id
                   WHERE r.memory_id=? OR r.related_memory_id=?"""
        args = (memory_id, memory_id)
        if review_status is not None:
            sql += " AND r.review_status=?"
            args = (memory_id, memory_id, review_status)
        return self.conn.execute(sql + " ORDER BY r.created_at", args).fetchall()

    list_relations_for_memory = get_memory_relations
    relations_for_memory = get_memory_relations

    def review_memory_relation(self, relation_id: str, accept: bool) -> bool:
        row = self.conn.execute(
            "SELECT memory_id, related_memory_id, relation_type, review_status FROM memory_relations WHERE id=?",
            (relation_id,),
        ).fetchone()
        if not row or row[3] != "pending":
            return False
        status, now = ("accepted" if accept else "dismissed"), self.now()
        self.conn.execute(
            "UPDATE memory_relations SET review_status=?, reviewed_at=?, updated_at=? "
            "WHERE id=? AND review_status='pending'",
            (status, now, now, relation_id),
        )
        operation = "RELATION_ACCEPTED" if accept else "RELATION_DISMISSED"
        for memory_id, other_id in ((row[0], row[1]), (row[1], row[0])):
            self.conn.execute(
                "INSERT INTO memory_events VALUES (?, ?, ?, ?, ?, 'approved', ?)",
                (str(uuid.uuid4()), memory_id, operation, other_id,
                 f"{row[2]}:{relation_id}", now),
            )
        self._invalidate_profiles()
        self._commit()
        return True

    def reject_memory_relation(self, relation_id: str) -> bool:
        return self.review_memory_relation(relation_id, False)

    def accept_memory_relation(self, relation_id: str) -> bool:
        return self.review_memory_relation(relation_id, True)

    def invalidate_memory_relations(self, memory_id: str) -> int:
        now = self.now()
        cur = self.conn.execute(
            "UPDATE memory_relations SET review_status='invalidated', reviewed_at=?, updated_at=? "
            "WHERE (memory_id=? OR related_memory_id=?) AND review_status IN ('pending','accepted')",
            (now, now, memory_id, memory_id),
        )
        self._commit()
        return cur.rowcount

    def invalidate_memory_relations_for_source(self, source_id: str) -> int:
        """Invalidate only edges whose recorded evidence explicitly cites a source."""
        rows = self.conn.execute(
            "SELECT id, evidence_refs, review_status FROM memory_relations "
            "WHERE review_status IN ('pending','accepted')",
        ).fetchall()
        affected = []
        accepted_affected = False
        for relation_id, encoded, review_status in rows:
            try:
                refs = json.loads(encoded or "[]")
            except (TypeError, json.JSONDecodeError):
                refs = []
            if isinstance(refs, list) and source_id in refs:
                affected.append(relation_id)
                accepted_affected = accepted_affected or review_status == "accepted"
        if not affected:
            return 0
        now = self.now()
        placeholders = ",".join("?" for _ in affected)
        cursor = self.conn.execute(
            f"UPDATE memory_relations SET review_status='invalidated', reviewed_at=?, updated_at=? "
            f"WHERE id IN ({placeholders}) AND review_status IN ('pending','accepted')",
            (now, now, *affected),
        )
        if accepted_affected:
            self._invalidate_profiles()
        self._commit()
        return cursor.rowcount
