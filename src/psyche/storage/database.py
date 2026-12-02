from pathlib import Path
from datetime import datetime, timezone
import json
import math
import struct
import uuid

from .encryption import load_or_create_key, sqlcipher_module
from ..memory.retriever import rank_memories
from .active_context import ActiveContextMixin
from .longitudinal import LongitudinalMixin
from .sessions import SessionMixin
from .session_summaries import SessionSummaryMixin
from .extraction_jobs_mixin import ExtractionJobsMixin
from .documents import DocumentsMixin
from .migrations import MigrationsMixin
from ..memory.embeddings import cosine_similarity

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
CONTROLLED_RELATION_TYPES = {
    "possible_contradiction", "related", "RELATED_TO", "SUPPORTS",
    "CONTRADICTS", "EVOLVED_FROM", "POSSIBLY_CONTRIBUTES_TO",
}
SYMMETRIC_RELATION_TYPES = {
    "possible_contradiction", "related", "RELATED_TO", "CONTRADICTS",
}
CONTROLLED_CLAIMANTS = {"user", "third_party", "therapist", "system", "unknown"}
CONTROLLED_SOURCE_STANCES = {"asserted", "tentative", "disputed", "unknown", "not_applicable"}
CONTROLLED_EXTRACTION_CERTAINTIES = {"clear", "ambiguous", "insufficient"}
CONTROLLED_CLASSIFIER_CERTAINTIES = {"clear", "ambiguous", "insufficient"}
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


class Database(SessionMixin, ActiveContextMixin, LongitudinalMixin, SessionSummaryMixin, ExtractionJobsMixin, DocumentsMixin, MigrationsMixin):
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
            existing = next((row for row in self.conn.execute(
                f"SELECT id, statement, status FROM memories WHERE category=? AND status IN ({placeholders})",
                (category, *existing_statuses),
            ) if normalized(row[1]) == candidate_key), None)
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
    def search_memories(self, query: str, limit=12, methodology="auto", weights=None,
                        embedding_provider=None, lexical_weight=None, semantic_weight=None,
                        semantic=None, hybrid=None, generate_missing_embeddings=True,
                        graph_neighbors=0, **kwargs):
        if embedding_provider is None:
            embedding_provider = (
                kwargs.get("provider", kwargs.get("embedder", kwargs.get("embedding_service")))
                or getattr(self, "embedding_provider", None)
            )
        if lexical_weight is None:
            lexical_weight = kwargs.get("lexical", kwargs.get("lexical_weight"))
            if lexical_weight is None:
                lexical_weight = getattr(self, "lexical_weight", None)
        if lexical_weight is None:
            hybrid_weights = kwargs.get("hybrid_weights", getattr(self, "hybrid_weights", None))
            if hybrid_weights is not None:
                lexical_weight = getattr(hybrid_weights, "lexical", None)
                if lexical_weight is None and isinstance(hybrid_weights, dict):
                    lexical_weight = hybrid_weights.get("lexical", hybrid_weights.get("lexical_weight"))
        if lexical_weight is None:
            lexical_weight = 0.5
        if semantic_weight is None:
            semantic_weight = kwargs.get("semantic_weight", kwargs.get("semantic"))
            if semantic_weight is None:
                semantic_weight = getattr(self, "semantic_weight", None)
        if semantic_weight is None:
            hybrid_weights = kwargs.get("hybrid_weights", getattr(self, "hybrid_weights", None))
            if hybrid_weights is not None:
                semantic_weight = getattr(hybrid_weights, "semantic", None)
                if semantic_weight is None and isinstance(hybrid_weights, dict):
                    semantic_weight = hybrid_weights.get("semantic", hybrid_weights.get("semantic_weight"))
        if semantic_weight is None:
            semantic_weight = 0.5
        if hybrid is not None:
            semantic_enabled = bool(hybrid)
        elif semantic is not None:
            semantic_enabled = bool(semantic)
        else:
            semantic_enabled = kwargs.get("semantic_enabled", getattr(self, "semantic_enabled", True))
        try:
            lexical_weight = float(lexical_weight)
            semantic_weight = float(semantic_weight)
        except (TypeError, ValueError):
            lexical_weight = 0.5
            semantic_weight = 0.5

        lexical_rows = self._lexical_memory_rows(query)
        if embedding_provider is None or not semantic_enabled:
            if not lexical_rows:
                return []
            ranked = rank_memories(lexical_rows, query, methodology, weights)
            return self._expand_accepted_memory_relations(ranked, limit, graph_neighbors)

        if generate_missing_embeddings:
            try:
                from ..memory.embeddings import MemoryEmbeddingService
                service = MemoryEmbeddingService(self, embedding_provider)
                for record in self.list_memories("approved"):
                    try:
                        service.embed_memory(record[0])
                    except Exception:
                        continue
            except Exception:
                pass

        try:
            query_vector = embedding_provider.embed(query)
        except Exception:
            if not lexical_rows:
                return []
            ranked = rank_memories(lexical_rows, query, methodology, weights)
            return self._expand_accepted_memory_relations(ranked, limit, graph_neighbors)

        semantic_scores = {}
        try:
            for record in self.list_memories("approved"):
                memory_id = record[0]
                embedding = self.get_memory_embedding(memory_id)
                if embedding is None:
                    continue
                if embedding.get("provider") != getattr(embedding_provider, "provider_id", None):
                    continue
                if embedding.get("model") != getattr(embedding_provider, "model_id", None):
                    continue
                semantic_scores[memory_id] = cosine_similarity(query_vector, embedding["vector"])
        except Exception:
            if not lexical_rows:
                return []
            ranked = rank_memories(lexical_rows, query, methodology, weights)
            return self._expand_accepted_memory_relations(ranked, limit, graph_neighbors)

        semantic_ids = []
        if semantic_scores:
            ranked_semantic = sorted(semantic_scores.items(), key=lambda item: item[1], reverse=True)
            pool_size = max(limit * 4, limit, 1)
            semantic_ids = [memory_id for memory_id, score in ranked_semantic[:pool_size] if score is not None and float(score) > 0.0]

        candidate_ids = list(dict.fromkeys([row[0] for row in lexical_rows] + semantic_ids))
        if not candidate_ids:
            return []
        rows_by_id = {row[0]: row for row in lexical_rows}
        for memory_id in semantic_ids:
            if memory_id in rows_by_id:
                continue
            row = self.conn.execute(
                """SELECT m.id,m.category,m.statement,m.epistemic_status,
                          m.importance,m.confidence,m.status,m.source_id,m.created_at,
                          (SELECT COUNT(*) FROM memory_sources ms WHERE ms.memory_id=m.id)
                   FROM memories m WHERE m.id=? AND m.status='approved'""",
                (memory_id,),
            ).fetchone()
            if row is not None:
                rows_by_id[memory_id] = row + (0.0,)

        rows = [rows_by_id[memory_id] for memory_id in candidate_ids if memory_id in rows_by_id]
        if not rows:
            return []
        ranked = rank_memories(
            rows, query, methodology, weights,
            semantic_scores=semantic_scores,
            lexical_weight=lexical_weight,
            semantic_weight=semantic_weight,
        )
        return self._expand_accepted_memory_relations(ranked, limit, graph_neighbors)

    def _expand_accepted_memory_relations(self, ranked, limit: int, graph_neighbors: int):
        """Append bounded, provenance-checked neighbors over reviewed relation edges.

        This never creates relationships. An edge must be explicitly accepted,
        use a controlled type, connect approved memories, and retain its evidence
        provenance. Expansion is one-hop and disabled when ``graph_neighbors`` is
        zero.
        """
        try:
            neighbor_limit = max(0, min(int(graph_neighbors), int(limit), 20))
            result_limit = max(0, int(limit))
        except (TypeError, ValueError):
            return ranked[:limit]
        if neighbor_limit == 0 or result_limit < 2 or not ranked:
            return ranked[:result_limit]

        seed_count = min(len(ranked), max(1, result_limit - neighbor_limit))
        seeds = ranked[:seed_count]
        selected = list(seeds)
        selected_ids = {row[0] for row in selected}
        expanded = 0
        for seed in seeds:
            relations = self.conn.execute(
                "SELECT id, memory_id, related_memory_id, relation_type, directionality, evidence_refs "
                "FROM memory_relations WHERE review_status='accepted' "
                "AND (memory_id=? OR related_memory_id=?) ORDER BY reviewed_at, id",
                (seed[0], seed[0]),
            ).fetchall()
            for relation_id, left_id, right_id, relation_type, directionality, evidence_json in relations:
                if relation_type not in CONTROLLED_RELATION_TYPES:
                    continue
                if seed[0] == left_id:
                    neighbor_id = right_id
                elif directionality == "symmetric":
                    neighbor_id = left_id
                else:
                    continue
                if neighbor_id in selected_ids:
                    continue
                try:
                    evidence_sources = json.loads(evidence_json or "[]")
                except (TypeError, json.JSONDecodeError):
                    continue
                if not isinstance(evidence_sources, list) or not evidence_sources:
                    continue
                left_sources = {row[0] for row in self.get_memory_sources(left_id)}
                right_sources = {row[0] for row in self.get_memory_sources(right_id)}
                if not set(evidence_sources).issubset(left_sources | right_sources):
                    continue
                neighbor = self.conn.execute(
                    "SELECT m.id,m.category,m.statement,m.epistemic_status,m.importance,m.confidence,"
                    "m.status,m.source_id,m.created_at,"
                    "(SELECT COUNT(*) FROM memory_sources ms WHERE ms.memory_id=m.id),0.0 "
                    "FROM memories m WHERE m.id=? AND m.status='approved'",
                    (neighbor_id,),
                ).fetchone()
                if neighbor is None:
                    continue
                relation_provenance = {
                    "relation_id": relation_id,
                    "relation_type": relation_type,
                    "evidence_sources": sorted(set(evidence_sources)),
                }
                selected.append(tuple(neighbor[:8]) + (relation_provenance,))
                selected_ids.add(neighbor_id)
                expanded += 1
                if expanded >= neighbor_limit or len(selected) >= result_limit:
                    break
            if expanded >= neighbor_limit or len(selected) >= result_limit:
                break

        if len(selected) < result_limit:
            selected.extend(row for row in ranked[seed_count:]
                            if row[0] not in selected_ids)
        return selected[:result_limit]

    def _lexical_memory_rows(self, query: str):
        terms = [term for term in query.split() if term.isalnum()]
        if not terms:
            return []
        expression = " OR ".join('"' + term.replace('"', '') + '"' for term in terms[:12])
        try:
            return self.conn.execute("""SELECT m.id,m.category,m.statement,m.epistemic_status,
                     m.importance,m.confidence,m.status,m.source_id,m.created_at,
                     (SELECT COUNT(*) FROM memory_sources ms WHERE ms.memory_id=m.id),
                     bm25(memories_fts)
              FROM memories_fts f JOIN memories m ON m.id=f.memory_id
              WHERE memories_fts MATCH ? AND m.status='approved'""",
              (expression,)).fetchall()
        except Exception:
            return []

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

    def _proposal_row_to_dict(self, row):
        if row is None:
            return None
        keys = ["id", "candidate_memory_id", "existing_memory_id", "classification",
                "rationale", "evidence_refs", "classifier_uncertainty", "classifier_certainty",
                "proposed_relation_type", "status", "input_fingerprint",
                "created_at", "updated_at", "reviewed_at", "applied_at"]
        return dict(zip(keys, row))

    def create_consolidation_proposal(self, candidate_memory_id: str, existing_memory_id: str,
                                     classification: str, rationale: str,
                                     evidence_refs=None, classifier_uncertainty=False,
                                     classifier_certainty=None, proposed_relation_type=None,
                                     input_fingerprint=None) -> str | None:
        classification = (classification or "").upper()
        if classification not in {"DUPLICATE", "REFINEMENT", "RELATED", "CONTRADICTION", "EVOLUTION", "DISTINCT", "UNCERTAIN"}:
            return None
        if proposed_relation_type is not None and proposed_relation_type not in CONTROLLED_RELATION_TYPES:
            return None
        if candidate_memory_id == existing_memory_id:
            return None
        candidate = self.get_memory(candidate_memory_id)
        existing = self.get_memory(existing_memory_id)
        if candidate is None or existing is None:
            return None
        if candidate["status"] not in {"pending", "approved"} or existing["status"] not in {"pending", "approved"}:
            return None
        if evidence_refs is None:
            evidence_refs = []
        if classifier_certainty is None:
            classifier_certainty = "ambiguous" if bool(classifier_uncertainty) else "clear"
        if classifier_certainty not in CONTROLLED_CLASSIFIER_CERTAINTIES:
            raise ValueError(f"Unknown classifier certainty: {classifier_certainty}")
        classifier_uncertainty = bool(classifier_uncertainty) or classifier_certainty != "clear"
        if isinstance(evidence_refs, str):
            try:
                evidence_refs = json.loads(evidence_refs)
            except json.JSONDecodeError:
                evidence_refs = [evidence_refs]
        source_ids = {s[0] for s in self.get_memory_sources(candidate_memory_id)} | {s[0] for s in self.get_memory_sources(existing_memory_id)}
        if (not isinstance(evidence_refs, (list, tuple))
                or any(not isinstance(source_id, str) for source_id in evidence_refs)
                or not set(evidence_refs).issubset(source_ids)):
            return None
        evidence_refs = json.dumps(evidence_refs, ensure_ascii=False)
        now = self.now()
        existing_row = self.conn.execute(
            "SELECT id, status FROM consolidation_proposals WHERE candidate_memory_id=? AND existing_memory_id=? AND classification=?",
            (candidate_memory_id, existing_memory_id, classification),
        ).fetchone()
        if existing_row is not None:
            if existing_row[1] in {"rejected", "invalidated"}:
                return None
            return existing_row[0]
        if input_fingerprint is not None:
            prior = self.conn.execute(
                "SELECT id, status FROM consolidation_proposals WHERE input_fingerprint=? AND status IN ('rejected','invalidated')",
                (input_fingerprint,),
            ).fetchone()
            if prior is not None:
                return None
        proposal_id = str(uuid.uuid4())
        self.conn.execute(
            """INSERT INTO consolidation_proposals (
               id, candidate_memory_id, existing_memory_id, classification, rationale,
               evidence_refs, classifier_uncertainty, classifier_certainty, proposed_relation_type, status,
               input_fingerprint, created_at, updated_at, reviewed_at, applied_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, NULL, NULL)""",
            (proposal_id, candidate_memory_id, existing_memory_id, classification,
             rationale or "", evidence_refs, int(bool(classifier_uncertainty)), classifier_certainty,
             proposed_relation_type, input_fingerprint, now, now),
        )
        self._commit()
        return proposal_id

    find_consolidation_proposal = create_consolidation_proposal

    def get_consolidation_proposal(self, proposal_id: str):
        row = self.conn.execute(
            "SELECT id, candidate_memory_id, existing_memory_id, classification, rationale, "
            "evidence_refs, classifier_uncertainty, classifier_certainty, proposed_relation_type, status, "
            "input_fingerprint, created_at, updated_at, reviewed_at, applied_at "
            "FROM consolidation_proposals WHERE id=?", (proposal_id,),
        ).fetchone()
        return self._proposal_row_to_dict(row)

    def list_consolidation_proposals(self, status: str | None = None,
                                     candidate_memory_id: str | None = None,
                                     existing_memory_id: str | None = None):
        sql = ("SELECT id, candidate_memory_id, existing_memory_id, classification, rationale, "
               "evidence_refs, classifier_uncertainty, classifier_certainty, proposed_relation_type, status, "
               "input_fingerprint, created_at, updated_at, reviewed_at, applied_at "
               "FROM consolidation_proposals")
        clauses = []
        args = []
        if status is not None:
            clauses.append("status=?")
            args.append(status)
        if candidate_memory_id is not None:
            clauses.append("candidate_memory_id=?")
            args.append(candidate_memory_id)
        if existing_memory_id is not None:
            clauses.append("existing_memory_id=?")
            args.append(existing_memory_id)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY updated_at"
        return [self._proposal_row_to_dict(r) for r in self.conn.execute(sql, tuple(args)).fetchall()]

    def review_consolidation_proposal(self, proposal_id: str, accept: bool) -> bool:
        row = self.conn.execute("SELECT status FROM consolidation_proposals WHERE id=?", (proposal_id,)).fetchone()
        if row is None or row[0] not in {"pending"}:
            return False
        status = "accepted" if accept else "rejected"
        now = self.now()
        self.conn.execute(
            "UPDATE consolidation_proposals SET status=?, reviewed_at=?, updated_at=? WHERE id=?",
            (status, now, now, proposal_id),
        )
        self._commit()
        return True

    accept_consolidation_proposal = review_consolidation_proposal
    reject_consolidation_proposal = lambda self, proposal_id: self.review_consolidation_proposal(proposal_id, False)

    def _memory_timestamp_value(self, memory):
        if not memory:
            return None
        for key in ("event_time", "temporal_context"):
            value = memory.get(key)
            if value not in (None, ""):
                return ("semantic", str(value))
        value = memory.get("created_at")
        if value not in (None, ""):
            return ("created", str(value))
        return None

    def _evolution_endpoints(self, candidate, existing):
        # Returns (newer_memory_id, older_memory_id). Candidate is assumed newer
        # when chronology is unknown or equal, preserving both records.
        newer_id = candidate["id"]
        older_id = existing["id"]
        candidate_time = self._memory_timestamp_value(candidate)
        existing_time = self._memory_timestamp_value(existing)
        if (candidate_time is not None and existing_time is not None
                and candidate_time[0] == existing_time[0]
                and existing_time[1] > candidate_time[1]):
            newer_id, older_id = existing["id"], candidate["id"]
        return newer_id, older_id

    def apply_consolidation_proposal(self, proposal_id: str) -> bool:
        proposal = self.get_consolidation_proposal(proposal_id)
        if proposal is None:
            return False
        if proposal["status"] == "applied":
            return True
        # Explicit acceptance is required; pending proposals are not auto-accepted.
        if proposal["status"] != "accepted":
            return False
        candidate = self.get_memory(proposal["candidate_memory_id"])
        existing = self.get_memory(proposal["existing_memory_id"])
        if (candidate is None or existing is None
                or candidate["status"] not in {"pending", "approved"}
                or existing["status"] not in {"pending", "approved"}):
            self.invalidate_consolidation_proposals_for_memory(proposal["candidate_memory_id"])
            self.invalidate_consolidation_proposals_for_memory(proposal["existing_memory_id"])
            return False
        classification = proposal["classification"]
        candidate_id = proposal["candidate_memory_id"]
        existing_id = proposal["existing_memory_id"]
        evidence_refs = proposal.get("evidence_refs")
        try:
            evidence_refs = json.loads(evidence_refs) if isinstance(evidence_refs, str) else (evidence_refs or [])
        except (TypeError, json.JSONDecodeError):
            evidence_refs = []

        self._applying_proposal_id = proposal_id
        self._transaction_depth = getattr(self, "_transaction_depth", 0) + 1
        depth = self._transaction_depth
        committed = False
        try:
            if depth == 1:
                self.conn.execute("BEGIN IMMEDIATE")
            now0 = self.now()
            cur = self.conn.execute(
                "UPDATE consolidation_proposals SET status='applied', applied_at=?, updated_at=? "
                "WHERE id=? AND status='accepted'",
                (now0, now0, proposal_id),
            )
            if cur.rowcount != 1:
                raise RuntimeError("failed to mark proposal applied")
            if classification == "DUPLICATE":
                for source in self.get_memory_sources(candidate_id):
                    # Preserve source identity, type, span, stance, and certainty.
                    self.add_memory_source(existing_id, source[0], source[1], source[2],
                                         source[4] if len(source) > 4 else None,
                                         source[5] if len(source) > 5 else None)
                if not self.set_memory_status(candidate_id, "superseded"):
                    raise RuntimeError("failed to supersede duplicate candidate")
            elif classification == "REFINEMENT":
                for source in self.get_memory_sources(candidate_id):
                    self.add_memory_source(existing_id, source[0], source[1], source[2],
                                         source[4] if len(source) > 4 else None,
                                         source[5] if len(source) > 5 else None)
                for source in self.get_memory_sources(existing_id):
                    self.add_memory_source(candidate_id, source[0], source[1], source[2],
                                         source[4] if len(source) > 4 else None,
                                         source[5] if len(source) > 5 else None)
                if not self.set_memory_status(existing_id, "superseded"):
                    raise RuntimeError("failed to supersede refined predecessor")
                if not self.set_memory_status(candidate_id, "approved"):
                    raise RuntimeError("failed to approve refined candidate")
            elif classification in {"RELATED", "CONTRADICTION", "EVOLUTION"}:
                relation_type = proposal["proposed_relation_type"]
                if relation_type is None:
                    relation_type = {"RELATED": "RELATED_TO", "CONTRADICTION": "CONTRADICTS", "EVOLUTION": "EVOLVED_FROM"}[classification]
                if classification == "EVOLUTION" and relation_type == "EVOLVED_FROM":
                    memory_id, related_memory_id = self._evolution_endpoints(candidate, existing)
                else:
                    memory_id, related_memory_id = candidate_id, existing_id
                rid = self.propose_memory_relation(
                    memory_id, related_memory_id, relation_type,
                    claimant="system",
                    uncertainty=bool(proposal["classifier_uncertainty"]) or proposal.get("classifier_certainty", "clear") != "clear",
                    rationale=proposal["rationale"],
                    evidence_refs=evidence_refs,
                )
                if rid is not None and not self.review_memory_relation(rid, True):
                    raise RuntimeError("failed to accept proposed relation")
            # DISTINCT and UNCERTAIN require no mutation.

            self._invalidate_profiles()
            if depth == 1:
                self.conn.commit()
                committed = True
            return True
        except Exception:
            if depth == 1 and not committed:
                self.conn.rollback()
            raise
        finally:
            self._applying_proposal_id = None
            self._transaction_depth = depth - 1

    def invalidate_consolidation_proposals_for_memory(self, memory_id: str) -> int:
        now = self.now()
        applying = getattr(self, "_applying_proposal_id", None)
        if applying is None:
            cur = self.conn.execute(
                "UPDATE consolidation_proposals SET status='invalidated', updated_at=? "
                "WHERE (candidate_memory_id=? OR existing_memory_id=?) AND status IN ('pending','accepted','applied')",
                (now, memory_id, memory_id),
            )
        else:
            cur = self.conn.execute(
                "UPDATE consolidation_proposals SET status='invalidated', updated_at=? "
                "WHERE (candidate_memory_id=? OR existing_memory_id=?) AND status IN ('pending','accepted','applied') "
                "AND id<>?",
                (now, memory_id, memory_id, applying),
            )
        self._commit()
        return cur.rowcount

    def invalidate_consolidation_proposals_for_source(self, source_id: str) -> int:
        """Invalidate proposals whose explicit evidence list cites a deleted source."""
        rows = self.conn.execute(
            "SELECT id, evidence_refs FROM consolidation_proposals "
            "WHERE status IN ('pending','accepted','applied')",
        ).fetchall()
        affected = []
        for proposal_id, encoded in rows:
            try:
                refs = json.loads(encoded or "[]")
            except (TypeError, json.JSONDecodeError):
                refs = []
            if isinstance(refs, list) and source_id in refs:
                affected.append(proposal_id)
        if not affected:
            return 0
        now = self.now()
        placeholders = ",".join("?" for _ in affected)
        cursor = self.conn.execute(
            f"UPDATE consolidation_proposals SET status='invalidated', updated_at=? "
            f"WHERE id IN ({placeholders}) AND status IN ('pending','accepted','applied')",
            (now, *affected),
        )
        self._commit()
        return cursor.rowcount

    def close(self):
        self.conn.close()
