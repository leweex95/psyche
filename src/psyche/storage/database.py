from pathlib import Path
from datetime import datetime, timezone
import json
import math
import struct
from typing import TYPE_CHECKING
import uuid

from .encryption import load_or_create_key, sqlcipher_module
from .active_context import ActiveContextMixin
from .longitudinal import LongitudinalMixin
from .sessions import SessionMixin
from .session_summaries import SessionSummaryMixin
from .extraction_jobs_mixin import ExtractionJobsMixin
from .documents import DocumentsMixin
from .migrations import MigrationsMixin
from .consolidation_proposals import (
    CONTROLLED_CLASSIFIER_CERTAINTIES as CONTROLLED_CLASSIFIER_CERTAINTIES,
    ConsolidationProposalsMixin,
)
from .memory_relations import (
    CONTROLLED_CLAIMANTS,
    CONTROLLED_RELATION_TYPES as CONTROLLED_RELATION_TYPES,
    SYMMETRIC_RELATION_TYPES as SYMMETRIC_RELATION_TYPES,
    MemoryRelationsMixin,
)
from .memory_retrieval import MemoryRetrievalMixin

if TYPE_CHECKING:
    from ..memory.embeddings import EmbeddingProvider

CONTROLLED_MEMORY_CATEGORIES = {
    "personal_history", "event", "belief", "emotion", "behavior",
    "relationship_pattern", "trigger", "need", "coping_strategy", "goal",
    "preference", "interpretation", "unresolved_question",
}
LEGACY_MEMORY_CATEGORY_MAP = {
    "emotional_pattern": "emotion",
    "behavioral_pattern": "behavior",
    "coping_mechanism": "coping_strategy",
    "coping_behavior": "coping_strategy",
    "important_event": "event",
    "therapeutic_insight": "interpretation",
    "user_interpretation": "interpretation",
    "third_party_interpretation": "interpretation",
}
LEGACY_CATEGORY_MAP = LEGACY_MEMORY_CATEGORY_MAP
CATEGORY_LEGACY_MAP = LEGACY_MEMORY_CATEGORY_MAP
CONTROLLED_SOURCE_STANCES = {"asserted", "tentative", "disputed", "unknown", "not_applicable"}
CONTROLLED_EXTRACTION_CERTAINTIES = {"clear", "ambiguous", "insufficient"}
CONTROLLED_RECURRENCES = {"single", "recurring", "unknown", "not_applicable"}
CONTROLLED_RECURRENCE_VALUES = CONTROLLED_RECURRENCES


def canonical_memory_category(category):
    if category in CONTROLLED_MEMORY_CATEGORIES:
        return category
    if category in LEGACY_MEMORY_CATEGORY_MAP:
        return LEGACY_MEMORY_CATEGORY_MAP[category]
    return category


def canonicalize_memory_category(category):
    return canonical_memory_category(category)

canonical_category = canonical_memory_category
normalize_memory_category = canonical_memory_category
canonicalize_category = canonical_memory_category


class Database(
    SessionMixin,
    ActiveContextMixin,
    LongitudinalMixin,
    SessionSummaryMixin,
    ExtractionJobsMixin,
    DocumentsMixin,
    MigrationsMixin,
    MemoryRetrievalMixin,
    MemoryRelationsMixin,
    ConsolidationProposalsMixin,
):
    embedding_provider: "EmbeddingProvider | None"

    LEGACY_MEMORY_CATEGORY_MAP = LEGACY_MEMORY_CATEGORY_MAP
    PROFILE_TEXT_BUDGET = 6000  # Approx. 1,500 tokens for English prose; conservative character bound.

    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.path = data_dir / "psyche.db"
        self._db = sqlcipher_module()
        key = load_or_create_key(data_dir / "database.dpapi")
        self.conn = self._db.connect(str(self.path))
        try:
            self.conn.execute(f"PRAGMA key = \"x'{key.hex()}'\"")
            self.conn.execute("PRAGMA foreign_keys = ON")
            self.conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
            self._migrate()
            self._transaction_depth = 0
        except Exception:
            # In particular, release the SQLCipher handle when authentication
            # fails. A partially initialized Database is never returned.
            try:
                self.conn.close()
            except Exception:
                pass
            raise

    @staticmethod
    def now():
        return datetime.now(timezone.utc).isoformat()

    def _commit(self):
        if getattr(self, "_transaction_depth", 0) <= 0:
            self.conn.commit()

    def context_privacy_revision(self) -> tuple[int, int]:
        """Content-free snapshot invalidation token for local prompt diagnostics.

        SQLite data_version detects commits through other connections. Explicit
        local context mutations advance the second component. Unrelated external
        writes can conservatively invalidate a snapshot; this is not a lock or
        an authorization mechanism for provider dispatch.
        """
        version = self.conn.execute("PRAGMA data_version").fetchone()[0]
        return int(version), getattr(self, "_context_privacy_revision", 0)

    def _invalidate_context_snapshot(self) -> None:
        self._context_privacy_revision = getattr(self, "_context_privacy_revision", 0) + 1

    def _in_transaction(self):
        return getattr(self, "_transaction_depth", 0) > 0

    def _invalidate_profiles(self) -> None:
        self.conn.execute("UPDATE memory_profiles SET is_current=0 WHERE is_current=1")

    def _purge_profiles_for_memory(self, memory_id: str) -> None:
        """Remove derived snapshots containing a memory that was explicitly deleted."""
        profiles = self.conn.execute("SELECT version, memory_ids FROM memory_profiles").fetchall()
        for version, encoded_ids in profiles:
            try:
                contains_memory = memory_id in json.loads(encoded_ids)
            except (TypeError, json.JSONDecodeError):
                contains_memory = True
            if contains_memory:
                self.conn.execute("DELETE FROM memory_profiles WHERE version=?", (version,))

    def _sync_memory_fts(self, memory_id: str, statement: str, category: str,
                         status: str) -> None:
        """Keep the lexical index limited to approved memories."""
        self.conn.execute("DELETE FROM memories_fts WHERE memory_id=?", (memory_id,))
        if status == "approved":
            self.conn.execute(
                "INSERT INTO memories_fts (memory_id, statement, category) VALUES (?, ?, ?)",
                (memory_id, statement, category),
            )

    def add_memory(self, statement: str, category: str, source_id: str,
                   epistemic_status="user_reported", importance=3, confidence=1.0,
                   status="pending", source_type="document", source_span: str | None = None,
                   subcategory=None, domain_tags=None, claimant="user", uncertainty=False,
                   source_stance=None, extraction_certainty=None, recurrence=None,
                   temporal_context=None, event_time=None) -> str:
        memory_id, _, _ = self.add_memory_with_provenance(
            statement, category, source_id, source_type, source_span,
            epistemic_status, importance, confidence, status,
            subcategory=subcategory, domain_tags=domain_tags, claimant=claimant,
            uncertainty=uncertainty, source_stance=source_stance,
            extraction_certainty=extraction_certainty, recurrence=recurrence,
            temporal_context=temporal_context, event_time=event_time,
        )
        return memory_id

    def add_memory_with_provenance(self, statement: str, category: str, source_id: str,
                                   source_type: str, source_span: str | None,
                                   epistemic_status="user_reported", importance=3,
                                   confidence=1.0, status="pending",
                                   subcategory=None, domain_tags=None, claimant="user",
                                   uncertainty=False, source_stance=None,
                                   extraction_certainty=None, recurrence=None,
                                    temporal_context=None, event_time=None,
                                    commit: bool = True,
                                    suggest_contradictions: bool = True,
                                    existing_statuses: tuple[str, ...] = ("pending", "approved")) -> tuple[str, bool, bool]:
        def normalized(value: str) -> str:
            return " ".join("".join(ch if ch.isalnum() else " " for ch in value.casefold()).split())

        category = canonical_memory_category(category)
        if category not in CONTROLLED_MEMORY_CATEGORIES:
            raise ValueError(f"Unknown memory category: {category}")
        if claimant not in CONTROLLED_CLAIMANTS:
            raise ValueError(f"Unknown memory claimant: {claimant}")
        if source_stance is None:
            source_stance = "unknown"
        if source_stance not in CONTROLLED_SOURCE_STANCES:
            raise ValueError(f"Unknown memory source stance: {source_stance}")
        if extraction_certainty is None:
            extraction_certainty = "clear"
        if extraction_certainty not in CONTROLLED_EXTRACTION_CERTAINTIES:
            raise ValueError(f"Unknown memory extraction certainty: {extraction_certainty}")
        if recurrence is None:
            recurrence = "unknown"
        if recurrence not in CONTROLLED_RECURRENCES:
            raise ValueError(f"Unknown memory recurrence: {recurrence}")
        if domain_tags is None:
            domain_tags = []
        if isinstance(domain_tags, str):
            try:
                domain_tags = json.loads(domain_tags)
            except json.JSONDecodeError:
                domain_tags = [domain_tags]
        domain_tags = json.dumps(domain_tags, ensure_ascii=False)
        candidate_key = normalized(statement)
        rejected = self.conn.execute(
            "SELECT m.id, m.statement FROM memories m JOIN memory_sources s ON s.memory_id=m.id "
            "WHERE m.category=? AND m.status='rejected' AND s.source_id=? "
            "AND s.source_type=? AND s.source_span=?",
            (category, source_id, source_type, source_span or ""),
        ).fetchall()
        rejected_match = next((row for row in rejected if normalized(row[1]) == candidate_key), None)
        if rejected_match is not None:
            # The same rejected claim from the same exact evidence is not silently
            # recreated. A new source or span remains eligible for review.
            return rejected_match[0], False, False
        existing_statuses = tuple(status for status in existing_statuses if status in {"pending", "approved"})
        if not existing_statuses:
            existing_statuses = ()
        existing = None
        if existing_statuses:
            placeholders = ",".join("?" for _ in existing_statuses)
            # Wording alone is not identity. In particular, do not attach
            # uncertain or third-party evidence to an approved first-person
            # claim, or flatten temporal changes into an older memory.
            identity = (claimant, epistemic_status, int(bool(uncertainty)),
                        source_stance, extraction_certainty, recurrence,
                        temporal_context, event_time)
            existing = next((row for row in self.conn.execute(
                f"SELECT id, statement, status, claimant, epistemic_status, uncertainty, "
                f"source_stance, extraction_certainty, recurrence, temporal_context, event_time "
                f"FROM memories WHERE category=? AND status IN ({placeholders})",
                (category, *existing_statuses),
            ) if normalized(row[1]) == candidate_key and tuple(row[3:]) == identity), None)
        if existing:
            memory_id = existing[0]
            span = source_span or ""
            linked_already = self.conn.execute(
                "SELECT 1 FROM memory_sources WHERE memory_id=? AND source_id=? AND source_span=?",
                (memory_id, source_id, span),
            ).fetchone()
            linked = linked_already is None
            if linked:
                now = self.now()
                self.conn.execute("""INSERT INTO memory_sources
                                  (memory_id, source_id, source_type, source_span, created_at,
                                   source_stance, extraction_certainty)
                                  VALUES (?, ?, ?, ?, ?, ?, ?)""",
                                  (memory_id, source_id, source_type, span, now,
                                   source_stance, extraction_certainty))
                self.conn.execute("INSERT INTO memory_events VALUES (?, ?, 'LINK', ?, ?, ?, ?)",
                                  (str(uuid.uuid4()), memory_id, existing[2],
                                   f"{source_type}:{source_id}:{span}", existing[2], now))
            if commit:
                self._commit()
            return memory_id, False, linked
        memory_id, now = str(uuid.uuid4()), self.now()
        self.conn.execute("""INSERT INTO memories (
                          id, category, statement, epistemic_status, importance,
                          confidence, status, source_id, created_at, updated_at,
                          source_type, source_span, subcategory, domain_tags,
                          claimant, uncertainty, source_stance, extraction_certainty,
                          recurrence, temporal_context, event_time
                          ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                          (memory_id, category, statement, epistemic_status, importance,
                            confidence, status, source_id, now, now, source_type, source_span,
                            subcategory, domain_tags, claimant, int(bool(uncertainty)),
                            source_stance, extraction_certainty, recurrence,
                            temporal_context, event_time))
        self._sync_memory_fts(memory_id, statement, category, status)
        self.conn.execute("""INSERT INTO memory_sources
                          (memory_id, source_id, source_type, source_span, created_at,
                           source_stance, extraction_certainty)
                          VALUES (?, ?, ?, ?, ?, ?, ?)""",
                          (memory_id, source_id, source_type, source_span or "", now,
                           source_stance, extraction_certainty))
        self.conn.execute("INSERT INTO memory_events VALUES (?, ?, 'ADD', NULL, ?, ?, ?)",
                          (str(uuid.uuid4()), memory_id, statement,
                           "pending" if status == "pending" else "approved", now))
        self._invalidate_profiles()
        if commit:
            self._commit()
        if commit and suggest_contradictions:
            self.suggest_possible_contradictions(memory_id)
        return memory_id, True, True

    def suggest_possible_contradictions(self, memory_id: str) -> list[str]:
        """Queue conservative lexical contradiction candidates for human review.

        This is a low-recall heuristic (not semantic understanding). It never
        changes memory status or retrieval and is deliberately limited to explicit
        polarity/opposition markers plus substantial shared content.
        """
        row = self.conn.execute(
            "SELECT category, statement, status FROM memories WHERE id=?", (memory_id,),
        ).fetchone()
        if not row or row[2] not in {"pending", "approved"}:
            return []
        import re

        stop = {"that", "this", "with", "from", "have", "been", "being", "used", "were",
                "will", "would", "could", "should", "very", "often", "usually", "sometimes",
                "always", "never", "prefer", "like", "feel", "felt", "i", "me", "my", "the",
                "and", "but", "for", "not", "now", "then", "used", "longer"}
        def words(value):
            return {word for word in re.findall(r"[a-z]+", value.casefold()) if len(word) > 2 and word not in stop}

        opposite_pairs = ({"alone", "team"}, {"alone", "together"}, {"avoid", "approach"},
                          {"accept", "refuse"}, {"increase", "decrease"}, {"improve", "worsen"},
                          {"safe", "unsafe"}, {"trust", "distrust"}, {"want", "unwanted"})
        current_words = words(row[1])
        proposals = []
        candidates = self.conn.execute(
            "SELECT id, statement FROM memories WHERE category=? AND status IN ('pending','approved') "
            "AND id<>?", (row[0], memory_id),
        ).fetchall()
        for other_id, other_statement in candidates:
            other_words = words(other_statement)
            shared_ratio = len(current_words & other_words) / max(1, min(len(current_words), len(other_words)))
            current_negated = bool(re.search(r"\b(?:not|no longer|used to|stopped)\b", row[1], re.I))
            other_negated = bool(re.search(r"\b(?:not|no longer|used to|stopped)\b", other_statement, re.I))
            opposing_terms = any(pair <= (current_words | other_words)
                                 and bool(pair & current_words) and bool(pair & other_words)
                                 for pair in opposite_pairs)
            temporal_shift = current_negated != other_negated and shared_ratio >= 0.65
            if shared_ratio >= 0.55 and (opposing_terms or temporal_shift):
                relation_id = self.propose_memory_relation(memory_id, other_id, "possible_contradiction")
                if relation_id:
                    proposals.append(relation_id)
        return proposals
    def add_memory_source(self, memory_id: str, source_id: str, source_type: str,
                          source_span: str = "", source_stance: str | None = None,
                          extraction_certainty: str | None = None) -> bool:
        if source_stance is None:
            source_stance = "unknown"
        if extraction_certainty is None:
            extraction_certainty = "clear"
        now = self.now()
        existing = self.conn.execute(
            "SELECT 1 FROM memory_sources WHERE memory_id=? AND source_id=? AND source_span=?",
            (memory_id, source_id, source_span),
        ).fetchone()
        if existing:
            return False
        self.conn.execute(
            "INSERT INTO memory_sources (memory_id, source_id, source_type, source_span, created_at, "
            "source_stance, extraction_certainty) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (memory_id, source_id, source_type, source_span, now, source_stance, extraction_certainty),
        )
        self._commit()
        return True

    def get_memory_sources(self, memory_id: str) -> list[tuple]:
        return self.conn.execute("""SELECT source_id, source_type, source_span, created_at,
                                 source_stance, extraction_certainty
                                 FROM memory_sources WHERE memory_id=? ORDER BY created_at""",
                                  (memory_id,)).fetchall()

    def has_rejected_memory_for_source(self, *, category: str, statement: str,
                                       source_id: str, source_type: str,
                                       source_span: str) -> bool:
        def normalized(value: str) -> str:
            return " ".join("".join(ch if ch.isalnum() else " " for ch in value.casefold()).split())

        rows = self.conn.execute(
            "SELECT m.statement FROM memories m JOIN memory_sources s ON s.memory_id=m.id "
            "WHERE m.category=? AND m.status='rejected' AND s.source_id=? "
            "AND s.source_type=? AND s.source_span=?",
            (canonical_memory_category(category), source_id, source_type, source_span),
        ).fetchall()
        candidate = normalized(statement)
        return any(normalized(row[0]) == candidate for row in rows)

    def supersede_memory(self, new_memory_id: str, old_memory_id: str) -> bool:
        """User-confirmed evolution: approve the sourced replacement and retire the old fact."""
        if new_memory_id == old_memory_id:
            return False
        rows = self.conn.execute(
            "SELECT id, category, statement, status FROM memories WHERE id IN (?, ?)",
            (new_memory_id, old_memory_id),
        ).fetchall()
        by_id = {row[0]: row for row in rows}
        new, old = by_id.get(new_memory_id), by_id.get(old_memory_id)
        if (new is None or old is None or new[1] != old[1]
                or new[3] not in {"pending", "approved"} or old[3] != "approved"
                or not self.get_memory_sources(new_memory_id)
                or not self.get_memory_sources(old_memory_id)):
            return False
        unreviewed_partial = self.conn.execute(
            "SELECT 1 FROM verification_audits WHERE memory_id=? AND lifecycle='current' "
            "AND verdict='partially_supported' AND partial_reviewed=0 LIMIT 1",
            (new_memory_id,),
        ).fetchone()
        if unreviewed_partial:
            return False
        now = self.now()
        depth = getattr(self, "_transaction_depth", 0)
        try:
            if depth == 0:
                self.conn.execute("BEGIN IMMEDIATE")
            self._transaction_depth = depth + 1
            self.invalidate_verification_audits_for_memory(old_memory_id)
            self.invalidate_memory_relations(old_memory_id)
            self.invalidate_consolidation_proposals_for_memory(old_memory_id)
            self.conn.execute(
                "UPDATE memories SET status='approved', updated_at=? WHERE id=?",
                (now, new_memory_id),
            )
            self.conn.execute(
                "UPDATE memories SET status='superseded', updated_at=? WHERE id=?",
                (now, old_memory_id),
            )
            self.delete_memory_embedding(old_memory_id)
            self._sync_memory_fts(new_memory_id, new[2], new[1], "approved")
            self._sync_memory_fts(old_memory_id, old[2], old[1], "superseded")
            self.conn.execute(
                "UPDATE memory_events SET review_status='superseded' WHERE memory_id=? AND review_status='pending'",
                (new_memory_id,),
            )
            self.conn.execute("INSERT INTO memory_events VALUES (?, ?, 'EVOLUTION_APPROVED', ?, ?, 'approved', ?)",
                              (str(uuid.uuid4()), new_memory_id, old[2], new[2], now))
            self.conn.execute("INSERT INTO memory_events VALUES (?, ?, 'SUPERSEDED', ?, ?, 'approved', ?)",
                              (str(uuid.uuid4()), old_memory_id, old[2], new[2], now))
            self._invalidate_profiles()
            self._transaction_depth = depth
            if depth == 0:
                self.conn.commit()
        except Exception:
            self._transaction_depth = depth
            if depth == 0:
                self.conn.rollback()
            raise
        return True

    def get_user_messages(self, session_id: str) -> list[tuple]:
        return self.conn.execute("""SELECT id, content FROM messages
                                 WHERE session_id=? AND role='user' ORDER BY created_at, rowid""",
                                 (session_id,)).fetchall()

    def extract_explicit_user_candidate(self, message_id: str, text: str) -> str | None:
        """Create one review-only candidate from a sufficiently informative self-report.

        This deterministic fallback deliberately stores no model interpretation and
        never auto-approves. It lets completed turns enter review without sending a
        second cloud request. Short, third-person, or non-self-referential turns are
        left to the explicit semantic extraction command.
        """
        import re

        statement = " ".join(text.split())
        if len(statement) < 40 or len(statement) > 2000:
            return None
        if ("?" in statement or re.match(r"^(?:please|what|how|why|can you|could you)\b", statement, re.I)
                or re.search(r"\b(?:forget|delete|remove|don't remember|do not remember|correct this|that's wrong)\b", statement, re.I)):
            return None
        if not re.search(r"\b(?:I|I'm|Iâ€™ve|I've|Iâ€™d|I'd|my|me|we|our)\b", statement, re.I):
            return None
        category = "personal_history"
        if re.search(r"\b(?:I want|I hope|my goal|I plan)\b", statement, re.I):
            category = "goal"
        elif re.search(r"\b(?:I prefer|I like|I dislike|I value)\b", statement, re.I):
            category = "preference"
        elif re.search(r"\b(?:I feel|I often|I tend to|I usually)\b", statement, re.I):
            category = "emotional_pattern"
        memory_id, created, _linked = self.add_memory_with_provenance(
            statement, category, message_id, "session_message", f"char:0-{len(statement)}",
            epistemic_status="user_reported", importance=2, confidence=1.0, status="pending",
        )
        current = self.conn.execute("SELECT status FROM memories WHERE id=?", (memory_id,)).fetchone()
        return memory_id if created or (current and current[0] == "pending") else None
    def set_memory_status(self, memory_id: str, status: str):
        if status == "approved":
            unreviewed_partial = self.conn.execute(
                "SELECT 1 FROM verification_audits WHERE memory_id=? AND lifecycle='current' "
                "AND verdict='partially_supported' AND partial_reviewed=0 LIMIT 1",
                (memory_id,),
            ).fetchone()
            if unreviewed_partial:
                return False
        row = self.conn.execute(
            "SELECT statement, category, status FROM memories WHERE id=?", (memory_id,),
        ).fetchone()
        if not row:
            return False
        depth = getattr(self, "_transaction_depth", 0)
        try:
            if depth == 0:
                self.conn.execute("BEGIN IMMEDIATE")
            self._transaction_depth = depth + 1
            if status in {"deleted", "rejected", "quarantined", "superseded"}:
                self.invalidate_memory_relations(memory_id)
                self.invalidate_consolidation_proposals_for_memory(memory_id)
                self.invalidate_verification_audits_for_memory(memory_id)
            now = self.now()
            self.conn.execute(
                "UPDATE memories SET status=?, updated_at=? WHERE id=?", (status, now, memory_id),
            )
            self._sync_memory_fts(memory_id, row[0], row[1], status)
            self.conn.execute(
                "UPDATE memory_events SET review_status='superseded' "
                "WHERE memory_id=? AND review_status='pending'", (memory_id,),
            )
            if status != "approved":
                self.delete_memory_embedding(memory_id)
            self.conn.execute(
                "INSERT INTO memory_events VALUES (?, ?, ?, ?, ?, 'approved', ?)",
                (str(uuid.uuid4()), memory_id, status.upper(), row[0], row[0], now),
            )
            if status == "deleted":
                self._purge_profiles_for_memory(memory_id)
            self._invalidate_profiles()
            self._transaction_depth = depth
            if depth == 0:
                self.conn.commit()
        except Exception:
            self._transaction_depth = depth
            if depth == 0:
                self.conn.rollback()
            raise
        self._invalidate_context_snapshot()
        return True

    def correct_memory(self, memory_id: str, statement: str):
        row = self.conn.execute(
            "SELECT category, statement, importance, claimant, uncertainty, source_stance, "
            "extraction_certainty, recurrence, temporal_context, event_time FROM memories "
            "WHERE id=? AND status NOT IN ('deleted','rejected')",
            (memory_id,),
        ).fetchone()
        if not row:
            return False
        now = self.now()
        correction_id, new_memory_id = str(uuid.uuid4()), str(uuid.uuid4())
        depth = getattr(self, "_transaction_depth", 0)
        try:
            if depth == 0:
                self.conn.execute("BEGIN IMMEDIATE")
            self._transaction_depth = depth + 1
            self.conn.execute(
                "UPDATE memories SET status='superseded', updated_at=? WHERE id=?", (now, memory_id),
            )
            self.invalidate_verification_audits_for_memory(memory_id)
            self.invalidate_memory_relations(memory_id)
            self.invalidate_consolidation_proposals_for_memory(memory_id)
            self.delete_memory_embedding(memory_id)
            self.conn.execute(
                "INSERT INTO memories (id, category, statement, epistemic_status, importance, confidence, "
                "status, source_id, created_at, updated_at, source_type, source_span, claimant, "
                "uncertainty, source_stance, extraction_certainty, recurrence, temporal_context, event_time) "
                "VALUES (?, ?, ?, 'user_confirmed', ?, 1.0, 'approved', ?, ?, ?, 'user_correction', 'correction', "
                "?, ?, ?, ?, ?, ?, ?)",
                (new_memory_id, row[0], statement, row[2], correction_id, now, now,
                 row[3], int(bool(row[4])), row[5], row[6], row[7], row[8], row[9]),
            )
            self._sync_memory_fts(new_memory_id, statement, row[0], "approved")
            self._sync_memory_fts(memory_id, row[1], row[0], "superseded")
            self.conn.execute(
                "INSERT INTO memory_sources (memory_id, source_id, source_type, source_span, created_at) "
                "VALUES (?, ?, 'user_correction', 'correction', ?)",
                (new_memory_id, correction_id, now),
            )
            self.conn.execute(
                "INSERT INTO memory_events VALUES (?, ?, 'CORRECT', ?, ?, 'approved', ?)",
                (correction_id, memory_id, row[1], statement, now),
            )
            self.conn.execute(
                "INSERT INTO memory_events VALUES (?, ?, 'CORRECTION_VERSION', ?, ?, 'approved', ?)",
                (str(uuid.uuid4()), new_memory_id, memory_id, statement, now),
            )
            self._invalidate_profiles()
            self._transaction_depth = depth
            if depth == 0:
                self.conn.commit()
        except Exception:
            self._transaction_depth = depth
            if depth == 0:
                self.conn.rollback()
            raise
        self._invalidate_context_snapshot()
        return new_memory_id

    def store_memory_embedding(self, memory_id: str, provider: str, model: str,
                               vector) -> bool:
        """Store float32 vector bytes inside the encrypted SQLCipher database."""
        values = [float(value) for value in vector]
        if not values or any(not math.isfinite(value) for value in values):
            raise ValueError("Embedding must contain finite values and at least one dimension.")
        row = self.conn.execute(
            "SELECT status FROM memories WHERE id=?", (memory_id,),
        ).fetchone()
        if row is None or row[0] != "approved":
            return False
        encoded = struct.pack(f"<{len(values)}f", *values)
        self.conn.execute(
            "INSERT INTO memory_embeddings (memory_id, provider, model, dimension, vector, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(memory_id) DO UPDATE SET "
            "provider=excluded.provider, model=excluded.model, dimension=excluded.dimension, "
            "vector=excluded.vector, created_at=excluded.created_at",
            (memory_id, provider, model, len(values), encoded, self.now()),
        )
        self._commit()
        return True

    def get_memory_embedding(self, memory_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT provider, model, dimension, vector, created_at FROM memory_embeddings "
            "WHERE memory_id=?", (memory_id,),
        ).fetchone()
        if row is None:
            return None
        provider, model, dimension, encoded, created_at = row
        if len(encoded) != dimension * 4:
            raise ValueError("Stored memory embedding has an invalid byte length.")
        vector = struct.unpack(f"<{dimension}f", encoded)
        return {"provider": provider, "model": model, "vector": vector,
                "created_at": created_at}

    def delete_memory_embedding(self, memory_id: str) -> bool:
        cursor = self.conn.execute("DELETE FROM memory_embeddings WHERE memory_id=?", (memory_id,))
        return cursor.rowcount > 0

    def generate_memory_profile(self) -> dict:
        """Persist a transparent, deterministic profile derived only from approved memories."""
        memories = self.conn.execute(
            "SELECT id, category, statement, epistemic_status, claimant, uncertainty, "
            "source_stance, recurrence FROM memories "
            "WHERE status='approved' ORDER BY created_at, id"
        ).fetchall()
        by_id = {row[0]: row for row in memories}

        def _established(row):
            return row[6] != "disputed" and row[3] != "model_hypothesis"

        pattern_categories = {"emotion", "behavior", "coping_strategy",
                             "relationship_pattern", "interpretation"}
        sections: list[tuple[str, list[tuple]]] = [
            ("CURRENT GOALS", [row for row in memories if row[1] == "goal" and _established(row)]),
            ("RECURRING SELF-REPORTED PATTERNS", [row for row in memories if row[1] in pattern_categories
                                                  and _established(row)
                                                  and row[7] in {"recurring", "unknown"}]),
            ("IMPORTANT PERSONAL HISTORY", [row for row in memories if row[1] in {
                "personal_history", "event", "belief",
            } and _established(row)]),
            ("CURRENT CONCERNS", []),
            ("PREFERRED CONVERSATIONAL APPROACH", [row for row in memories if row[1] == "preference" and _established(row)]),
            ("ACTIVE THERAPEUTIC EXERCISES", []),
        ]
        assigned = {row[0] for _, items in sections for row in items}
        other = [row for row in memories if row[0] not in assigned and _established(row)]
        if other:
            sections.append(("OTHER APPROVED MEMORIES (categorized, not interpreted)", other))

        disputed = [row for row in memories if (not _established(row)) or row[1] == "unresolved_question"]
        flagged_ids: set[str] = set()
        for first, second in self.conn.execute(
            "SELECT memory_id, related_memory_id FROM memory_relations "
            "WHERE relation_type IN ('possible_contradiction', 'CONTRADICTS') "
            "AND review_status='accepted'"
        ):
            if first in by_id and second in by_id:
                flagged_ids.update((first, second))
        disputed_ids = {row[0] for row in disputed}
        disputed.extend(by_id[item_id] for item_id in sorted(flagged_ids - disputed_ids))
        sections.append(("UNRESOLVED OR DISPUTED INTERPRETATIONS (not established facts)", disputed))

        lines = ["# Derived memory profile", "",
                 "Built only from currently approved atomic memories. IDs refer to source memory records.", ""]
        included_ids: set[str] = set()
        omitted = 0
        used_chars = 0
        for title, items in sections:
            lines.extend((f"## {title}", ""))
            included = []
            for row in items:
                entry = (f"- [{row[0]}] {row[2]} "
                         f"(claimant={row[4]}, epistemic_status={row[3]}, "
                         f"source_stance={row[6]}, recurrence={row[7]})")
                if used_chars + len(entry) <= self.PROFILE_TEXT_BUDGET:
                    included.append(entry)
                    included_ids.add(row[0])
                    used_chars += len(entry)
                else:
                    omitted += 1
            lines.extend(included or (["- None recorded."] if not items else []))
            lines.append("")
        if omitted:
            lines.extend((f"_{omitted} approved memory item(s) omitted by the {self.PROFILE_TEXT_BUDGET}-character profile limit._", ""))
        used_ids = sorted(included_ids)
        version = self.conn.execute("SELECT COALESCE(MAX(version), 0) + 1 FROM memory_profiles").fetchone()[0]
        created_at = self.now()
        content = "\n".join(lines).rstrip()
        self.conn.execute("UPDATE memory_profiles SET is_current=0 WHERE is_current=1")
        self.conn.execute("INSERT INTO memory_profiles VALUES (?, ?, ?, ?, 1)",
                          (version, content, json.dumps(used_ids), created_at))
        self._commit()
        return {"version": version, "content": content, "memory_ids": used_ids, "created_at": created_at}

    def get_current_memory_profile(self) -> dict | None:
        row = self.conn.execute(
            "SELECT version, content, memory_ids, created_at FROM memory_profiles "
            "WHERE is_current=1 ORDER BY version DESC LIMIT 1"
        ).fetchone()
        if not row:
            return None
        return {"version": row[0], "content": row[1],
                "memory_ids": json.loads(row[2]), "created_at": row[3]}

    # ---- Memory metadata helpers ----
    def get_memory(self, memory_id: str):
        row = self.conn.execute(
            "SELECT id, category, statement, epistemic_status, importance, confidence, status, "
            "source_id, source_type, source_span, subcategory, domain_tags, claimant, uncertainty, "
            "source_stance, extraction_certainty, recurrence, temporal_context, event_time, "
            "created_at, updated_at FROM memories WHERE id=?",
            (memory_id,),
        ).fetchone()
        if row is None:
            return None
        keys = ["id", "category", "statement", "epistemic_status", "importance", "confidence",
                "status", "source_id", "source_type", "source_span", "subcategory", "domain_tags",
                "claimant", "uncertainty", "source_stance", "extraction_certainty", "recurrence",
                "temporal_context", "event_time", "created_at", "updated_at"]
        return dict(zip(keys, row))

    def list_memories(self, status=None):
        sql = ("SELECT id, category, statement, epistemic_status, importance, confidence, status, "
               "source_id, source_type, source_span, subcategory, domain_tags, claimant, uncertainty, "
               "source_stance, extraction_certainty, recurrence, temporal_context, event_time, "
               "created_at, updated_at FROM memories")
        args = ()
        if status:
            sql += " WHERE status=?"
            args = (status,)
        return self.conn.execute(sql + " ORDER BY created_at", args).fetchall()

    def count_memories(self, status=None) -> int:
        sql = "SELECT COUNT(*) FROM memories"
        args = ()
        if status:
            sql += " WHERE status=?"
            args = (status,)
        return int(self.conn.execute(sql, args).fetchone()[0])

    def close(self):
        self.conn.close()
