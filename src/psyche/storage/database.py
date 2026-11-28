from pathlib import Path
from datetime import datetime, timezone
import json
import math
import struct
import uuid

from .encryption import load_or_create_key, sqlcipher_module
from ..memory.retriever import rank_memories
from .active_context import ActiveContextMixin
from .session_summaries import SessionSummaryMixin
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


class Database(ActiveContextMixin, SessionSummaryMixin):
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
        except Exception:
            # In particular, release the SQLCipher handle when authentication
            # fails. A partially initialized Database is never returned.
            try:
                self.conn.close()
            except Exception:
                pass
            raise

    def _migrate(self):
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS schema_version(version INTEGER NOT NULL);
            INSERT INTO schema_version SELECT 1 WHERE NOT EXISTS (SELECT 1 FROM schema_version);
            CREATE TABLE IF NOT EXISTS sessions (
              id TEXT PRIMARY KEY, methodology TEXT NOT NULL, modality TEXT NOT NULL,
              started_at TEXT NOT NULL, ended_at TEXT, status TEXT NOT NULL, summary TEXT
            );
            CREATE TABLE IF NOT EXISTS session_methodology_state (
              session_id TEXT PRIMARY KEY REFERENCES sessions(id),
              objective TEXT NOT NULL, selected TEXT NOT NULL,
              rationale TEXT NOT NULL, confidence REAL NOT NULL,
              needs_clarification INTEGER NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS messages (
              id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id),
              role TEXT NOT NULL CHECK(role IN ('user','assistant','system')),
              content TEXT NOT NULL, created_at TEXT NOT NULL,
              delivery_status TEXT NOT NULL DEFAULT 'delivered'
            );
            CREATE INDEX IF NOT EXISTS messages_session_idx ON messages(session_id, created_at);
            CREATE TABLE IF NOT EXISTS session_summary_sources (
              session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
              message_id TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
              ordinal INTEGER NOT NULL, start_char INTEGER NOT NULL, end_char INTEGER NOT NULL,
              PRIMARY KEY(session_id, message_id), UNIQUE(session_id, ordinal),
              CHECK(ordinal >= 0), CHECK(start_char >= 0), CHECK(end_char >= start_char)
            );
            CREATE TABLE IF NOT EXISTS active_context (
              id TEXT PRIMARY KEY, category TEXT NOT NULL, content TEXT NOT NULL,
              status TEXT NOT NULL DEFAULT 'active'
                CHECK(status IN ('active','completed','dismissed')),
              created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
              last_confirmed_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS active_context_status_idx
              ON active_context(status, updated_at);
            CREATE TABLE IF NOT EXISTS active_context_sources (
              context_id TEXT NOT NULL REFERENCES active_context(id) ON DELETE CASCADE,
              source_type TEXT NOT NULL, source_id TEXT NOT NULL, source_span TEXT NOT NULL DEFAULT '',
              message_id TEXT REFERENCES messages(id) ON DELETE CASCADE,
              created_at TEXT NOT NULL,
              PRIMARY KEY(context_id, source_type, source_id, source_span)
            );
            CREATE INDEX IF NOT EXISTS active_context_source_message_idx
              ON active_context_sources(message_id);
            CREATE TABLE IF NOT EXISTS active_context_events (
              id TEXT PRIMARY KEY, context_id TEXT NOT NULL REFERENCES active_context(id) ON DELETE CASCADE,
              operation TEXT NOT NULL, previous_content TEXT, proposed_content TEXT,
              previous_status TEXT, proposed_status TEXT,
              source_type TEXT NOT NULL, source_id TEXT NOT NULL,
              message_id TEXT REFERENCES messages(id) ON DELETE CASCADE,
              created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS documents (
              id TEXT PRIMARY KEY, filename TEXT NOT NULL, content_hash TEXT NOT NULL UNIQUE,
              imported_at TEXT NOT NULL, content TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS document_segments (
              document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
              ordinal INTEGER NOT NULL, start_seconds REAL NOT NULL, end_seconds REAL NOT NULL,
              text TEXT NOT NULL, PRIMARY KEY(document_id, ordinal),
              CHECK(start_seconds >= 0 AND end_seconds >= start_seconds)
            );
            CREATE TABLE IF NOT EXISTS memories (
              id TEXT PRIMARY KEY, category TEXT NOT NULL, statement TEXT NOT NULL,
              epistemic_status TEXT NOT NULL, importance INTEGER NOT NULL,
              confidence REAL NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
              source_id TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
              source_type TEXT NOT NULL DEFAULT 'document', source_span TEXT,
              subcategory TEXT, domain_tags TEXT NOT NULL DEFAULT '[]',
              claimant TEXT NOT NULL DEFAULT 'user', uncertainty INTEGER NOT NULL DEFAULT 0,
              source_stance TEXT NOT NULL DEFAULT 'unknown',
              extraction_certainty TEXT NOT NULL DEFAULT 'clear',
              recurrence TEXT NOT NULL DEFAULT 'unknown',
              temporal_context TEXT, event_time TEXT
            );
            CREATE TABLE IF NOT EXISTS memory_events (
              id TEXT PRIMARY KEY, memory_id TEXT NOT NULL, operation TEXT NOT NULL,
              previous_state TEXT, proposed_state TEXT, review_status TEXT NOT NULL,
              created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS memory_sources (
              memory_id TEXT NOT NULL REFERENCES memories(id), source_id TEXT NOT NULL,
              source_type TEXT NOT NULL, source_span TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
              source_stance TEXT NOT NULL DEFAULT 'unknown',
              extraction_certainty TEXT NOT NULL DEFAULT 'clear',
              PRIMARY KEY(memory_id, source_id, source_span)
            );
            CREATE TABLE IF NOT EXISTS memory_relations (
              id TEXT PRIMARY KEY,
              memory_id TEXT NOT NULL REFERENCES memories(id),
              related_memory_id TEXT NOT NULL REFERENCES memories(id),
              relation_type TEXT NOT NULL CHECK(relation_type IN (
                'possible_contradiction','related','RELATED_TO','SUPPORTS','CONTRADICTS',
                'EVOLVED_FROM','POSSIBLY_CONTRIBUTES_TO')),
              directionality TEXT NOT NULL DEFAULT 'directed'
                CHECK(directionality IN ('symmetric','directed')),
              origin TEXT NOT NULL DEFAULT 'user',
              claimant TEXT NOT NULL DEFAULT 'user',
              uncertainty INTEGER NOT NULL DEFAULT 0,
              source_stance TEXT NOT NULL DEFAULT 'unknown',
              extraction_certainty TEXT NOT NULL DEFAULT 'clear',
              epistemic_status TEXT NOT NULL DEFAULT 'user_reported',
              review_status TEXT NOT NULL DEFAULT 'pending'
                CHECK(review_status IN ('pending','accepted','dismissed','invalidated')),
              rationale TEXT,
              evidence_refs TEXT NOT NULL DEFAULT '[]',
              created_at TEXT NOT NULL, updated_at TEXT NOT NULL, reviewed_at TEXT,
              UNIQUE(memory_id, related_memory_id, relation_type),
              CHECK(memory_id <> related_memory_id)
            );
            CREATE TABLE IF NOT EXISTS extraction_jobs (
              id TEXT PRIMARY KEY,
              source_type TEXT NOT NULL,
              source_id TEXT NOT NULL,
              input_fingerprint TEXT NOT NULL,
              status TEXT NOT NULL DEFAULT 'pending'
                CHECK(status IN ('pending','running','completed','failed','permanent_failed','cancelled','superseded')),
              attempt_count INTEGER NOT NULL DEFAULT 0,
              max_attempts INTEGER NOT NULL DEFAULT 3,
              total_chunks INTEGER NOT NULL DEFAULT 0,
              completed_chunks INTEGER NOT NULL DEFAULT 0,
              last_error TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              started_at TEXT,
              completed_at TEXT
            );
            CREATE INDEX IF NOT EXISTS extraction_jobs_source_idx
              ON extraction_jobs(source_type, source_id, updated_at);
            CREATE TABLE IF NOT EXISTS extraction_job_chunks (
              job_id TEXT NOT NULL REFERENCES extraction_jobs(id) ON DELETE CASCADE,
              chunk_index INTEGER NOT NULL,
              chunk_id TEXT NOT NULL,
              start_offset INTEGER NOT NULL,
              end_offset INTEGER NOT NULL,
              status TEXT NOT NULL DEFAULT 'pending'
                CHECK(status IN ('pending','running','completed','failed','permanent_failed','cancelled')),
              attempt_count INTEGER NOT NULL DEFAULT 0,
              last_error TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              completed_at TEXT,
              PRIMARY KEY(job_id, chunk_index),
              UNIQUE(job_id, chunk_id),
              CHECK(start_offset >= 0 AND end_offset >= start_offset)
            );
            CREATE INDEX IF NOT EXISTS extraction_job_chunks_status_idx
              ON extraction_job_chunks(job_id, status);

            CREATE TABLE IF NOT EXISTS extraction_jobs (
              id TEXT PRIMARY KEY,
              source_type TEXT NOT NULL,
              source_id TEXT NOT NULL,
              input_fingerprint TEXT NOT NULL,
              status TEXT NOT NULL DEFAULT 'pending'
                CHECK(status IN ('pending','running','completed','failed','permanent_failed','cancelled','superseded')),
              attempt_count INTEGER NOT NULL DEFAULT 0,
              max_attempts INTEGER NOT NULL DEFAULT 3,
              total_chunks INTEGER NOT NULL DEFAULT 0,
              completed_chunks INTEGER NOT NULL DEFAULT 0,
              last_error TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              started_at TEXT,
              completed_at TEXT
            );
            CREATE INDEX IF NOT EXISTS extraction_jobs_source_idx
              ON extraction_jobs(source_type, source_id, updated_at);
            CREATE TABLE IF NOT EXISTS extraction_job_chunks (
              job_id TEXT NOT NULL REFERENCES extraction_jobs(id) ON DELETE CASCADE,
              chunk_index INTEGER NOT NULL,
              chunk_id TEXT NOT NULL,
              start_offset INTEGER NOT NULL,
              end_offset INTEGER NOT NULL,
              status TEXT NOT NULL DEFAULT 'pending'
                CHECK(status IN ('pending','running','completed','failed','permanent_failed','cancelled')),
              attempt_count INTEGER NOT NULL DEFAULT 0,
              last_error TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              completed_at TEXT,
              PRIMARY KEY(job_id, chunk_index),
              UNIQUE(job_id, chunk_id),
              CHECK(start_offset >= 0 AND end_offset >= start_offset)
            );
            CREATE INDEX IF NOT EXISTS extraction_job_chunks_status_idx
              ON extraction_job_chunks(job_id, status);

            CREATE TABLE IF NOT EXISTS extraction_jobs (
              id TEXT PRIMARY KEY,
              source_type TEXT NOT NULL,
              source_id TEXT NOT NULL,
              input_fingerprint TEXT NOT NULL,
              status TEXT NOT NULL DEFAULT 'pending'
                CHECK(status IN ('pending','running','completed','failed','permanent_failed','cancelled','superseded')),
              attempt_count INTEGER NOT NULL DEFAULT 0,
              max_attempts INTEGER NOT NULL DEFAULT 3,
              total_chunks INTEGER NOT NULL DEFAULT 0,
              completed_chunks INTEGER NOT NULL DEFAULT 0,
              last_error TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              started_at TEXT,
              completed_at TEXT
            );
            CREATE INDEX IF NOT EXISTS extraction_jobs_source_idx
              ON extraction_jobs(source_type, source_id, updated_at);
            CREATE TABLE IF NOT EXISTS extraction_job_chunks (
              job_id TEXT NOT NULL REFERENCES extraction_jobs(id) ON DELETE CASCADE,
              chunk_index INTEGER NOT NULL,
              chunk_id TEXT NOT NULL,
              start_offset INTEGER NOT NULL,
              end_offset INTEGER NOT NULL,
              status TEXT NOT NULL DEFAULT 'pending'
                CHECK(status IN ('pending','running','completed','failed','permanent_failed','cancelled')),
              attempt_count INTEGER NOT NULL DEFAULT 0,
              last_error TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              completed_at TEXT,
              PRIMARY KEY(job_id, chunk_index),
              UNIQUE(job_id, chunk_id),
              CHECK(start_offset >= 0 AND end_offset >= start_offset)
            );
            CREATE INDEX IF NOT EXISTS extraction_job_chunks_status_idx
              ON extraction_job_chunks(job_id, status);

            CREATE TABLE IF NOT EXISTS consolidation_proposals (
              id TEXT PRIMARY KEY,
              candidate_memory_id TEXT NOT NULL REFERENCES memories(id),
              existing_memory_id TEXT NOT NULL REFERENCES memories(id),
              classification TEXT NOT NULL CHECK(classification IN (
                'DUPLICATE','REFINEMENT','RELATED','CONTRADICTION','EVOLUTION','DISTINCT','UNCERTAIN')),
              rationale TEXT NOT NULL,
              evidence_refs TEXT NOT NULL DEFAULT '[]',
              classifier_uncertainty INTEGER NOT NULL DEFAULT 0,
              proposed_relation_type TEXT,
              status TEXT NOT NULL DEFAULT 'pending'
                CHECK(status IN ('pending','accepted','rejected','applied','invalidated')),
              input_fingerprint TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              reviewed_at TEXT,
              applied_at TEXT,
              UNIQUE(candidate_memory_id, existing_memory_id, classification)
            );
            CREATE INDEX IF NOT EXISTS consolidation_proposals_status_idx
              ON consolidation_proposals(status, updated_at);
            CREATE INDEX IF NOT EXISTS consolidation_proposals_candidate_idx
              ON consolidation_proposals(candidate_memory_id, existing_memory_id);

            CREATE TABLE IF NOT EXISTS memory_profiles (
              version INTEGER PRIMARY KEY, content TEXT NOT NULL,
              memory_ids TEXT NOT NULL, created_at TEXT NOT NULL,
              is_current INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS memory_embeddings (
              memory_id TEXT PRIMARY KEY REFERENCES memories(id) ON DELETE CASCADE,
              provider TEXT NOT NULL, model TEXT NOT NULL, dimension INTEGER NOT NULL,
              vector BLOB NOT NULL, created_at TEXT NOT NULL,
              CHECK(dimension > 0)
            );
            CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(memory_id UNINDEXED, statement, category);
        """)
        version = self.conn.execute("SELECT version FROM schema_version").fetchone()[0]
        if version < 2:
            columns = {row[1] for row in self.conn.execute("PRAGMA table_info(memories)")}
            if "source_type" not in columns:
                self.conn.execute("ALTER TABLE memories ADD COLUMN source_type TEXT NOT NULL DEFAULT 'document'")
            if "source_span" not in columns:
                self.conn.execute("ALTER TABLE memories ADD COLUMN source_span TEXT")
            self.conn.execute("""INSERT OR IGNORE INTO memory_sources
                              (memory_id, source_id, source_type, source_span, created_at)
                              SELECT id, source_id, source_type, COALESCE(source_span, ''), created_at FROM memories""")
            self.conn.execute("UPDATE schema_version SET version=2 WHERE version<2")
        if version < 3:
            # Active-context tables are created by the idempotent schema above.
            self.conn.execute("UPDATE schema_version SET version=3 WHERE version<3")
        if version < 4:
            # Session-summary source links are created by the idempotent schema above.
            self.conn.execute("UPDATE schema_version SET version=4 WHERE version<4")
        if version < 5:
            self.conn.executescript("""
                CREATE TABLE IF NOT EXISTS extraction_jobs (
                  id TEXT PRIMARY KEY,
                  source_type TEXT NOT NULL,
                  source_id TEXT NOT NULL,
                  input_fingerprint TEXT NOT NULL,
                  status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(status IN ('pending','running','completed','failed','permanent_failed','cancelled','superseded')),
                  attempt_count INTEGER NOT NULL DEFAULT 0,
                  max_attempts INTEGER NOT NULL DEFAULT 3,
                  total_chunks INTEGER NOT NULL DEFAULT 0,
                  completed_chunks INTEGER NOT NULL DEFAULT 0,
                  last_error TEXT,
                  created_at TEXT NOT NULL,
                  updated_at TEXT NOT NULL,
                  started_at TEXT,
                  completed_at TEXT
                );
                CREATE INDEX IF NOT EXISTS extraction_jobs_source_idx
                  ON extraction_jobs(source_type, source_id, updated_at);
                CREATE TABLE IF NOT EXISTS extraction_job_chunks (
                  job_id TEXT NOT NULL REFERENCES extraction_jobs(id) ON DELETE CASCADE,
                  chunk_index INTEGER NOT NULL,
                  chunk_id TEXT NOT NULL,
                  start_offset INTEGER NOT NULL,
                  end_offset INTEGER NOT NULL,
                  status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(status IN ('pending','running','completed','failed','permanent_failed','cancelled')),
                  attempt_count INTEGER NOT NULL DEFAULT 0,
                  last_error TEXT,
                  created_at TEXT NOT NULL,
                  updated_at TEXT NOT NULL,
                  completed_at TEXT,
                  PRIMARY KEY(job_id, chunk_index),
                  UNIQUE(job_id, chunk_id),
                  CHECK(start_offset >= 0 AND end_offset >= start_offset)
                );
                CREATE INDEX IF NOT EXISTS extraction_job_chunks_status_idx
                  ON extraction_job_chunks(job_id, status);
            """)
            self.conn.execute("UPDATE schema_version SET version=5 WHERE version<5")
        if version < 6:
            columns = {row[1] for row in self.conn.execute("PRAGMA table_info(memories)")}
            for column, definition in (
                ("subcategory", "TEXT"),
                ("domain_tags", "TEXT NOT NULL DEFAULT '[]'"),
                ("claimant", "TEXT NOT NULL DEFAULT 'user'"),
                ("uncertainty", "INTEGER NOT NULL DEFAULT 0"),
                ("temporal_context", "TEXT"),
                ("event_time", "TEXT"),
            ):
                if column not in columns:
                    self.conn.execute(f"ALTER TABLE memories ADD COLUMN {column} {definition}")
            self.conn.execute("UPDATE memories SET domain_tags='[]' WHERE domain_tags IS NULL")
            self.conn.execute("UPDATE memories SET claimant='user' WHERE claimant IS NULL")
            self.conn.execute("UPDATE memories SET uncertainty=0 WHERE uncertainty IS NULL")

            relation_columns = {row[1] for row in self.conn.execute("PRAGMA table_info(memory_relations)")}
            if "updated_at" not in relation_columns:
                self.conn.executescript("""
                    CREATE TABLE memory_relations_v6 (
                      id TEXT PRIMARY KEY,
                      memory_id TEXT NOT NULL REFERENCES memories(id),
                      related_memory_id TEXT NOT NULL REFERENCES memories(id),
                      relation_type TEXT NOT NULL CHECK(relation_type IN (
                        'possible_contradiction','related','RELATED_TO','SUPPORTS','CONTRADICTS',
                        'EVOLVED_FROM','POSSIBLY_CONTRIBUTES_TO')),
                      directionality TEXT NOT NULL DEFAULT 'directed'
                        CHECK(directionality IN ('symmetric','directed')),
                      origin TEXT NOT NULL DEFAULT 'user',
                      claimant TEXT NOT NULL DEFAULT 'user',
                      uncertainty INTEGER NOT NULL DEFAULT 0,
                      epistemic_status TEXT NOT NULL DEFAULT 'user_reported',
                      review_status TEXT NOT NULL DEFAULT 'pending'
                        CHECK(review_status IN ('pending','accepted','dismissed','invalidated')),
                      rationale TEXT,
                      evidence_refs TEXT NOT NULL DEFAULT '[]',
                      created_at TEXT NOT NULL, updated_at TEXT NOT NULL, reviewed_at TEXT,
                      UNIQUE(memory_id, related_memory_id, relation_type),
                      CHECK(memory_id <> related_memory_id)
                    );
                    INSERT INTO memory_relations_v6 (
                      id, memory_id, related_memory_id, relation_type, directionality, origin,
                      claimant, uncertainty, epistemic_status, review_status, rationale,
                      evidence_refs, created_at, updated_at, reviewed_at
                    )
                    SELECT id, memory_id, related_memory_id, relation_type,
                      CASE relation_type
                        WHEN 'related' THEN 'symmetric'
                        WHEN 'possible_contradiction' THEN 'symmetric'
                        WHEN 'RELATED_TO' THEN 'symmetric'
                        WHEN 'CONTRADICTS' THEN 'symmetric'
                        ELSE 'directed'
                      END,
                      'user', 'user', 0, 'user_reported', review_status, NULL, '[]',
                      created_at, COALESCE(reviewed_at, created_at), reviewed_at
                    FROM memory_relations;
                    DROP TABLE memory_relations;
                    ALTER TABLE memory_relations_v6 RENAME TO memory_relations;
                """)
            self.conn.execute("UPDATE schema_version SET version=6 WHERE version<6")
        if version < 7:
            self.conn.executescript("""
                CREATE TABLE IF NOT EXISTS consolidation_proposals (
                  id TEXT PRIMARY KEY,
                  candidate_memory_id TEXT NOT NULL REFERENCES memories(id),
                  existing_memory_id TEXT NOT NULL REFERENCES memories(id),
                  classification TEXT NOT NULL CHECK(classification IN (
                    'DUPLICATE','REFINEMENT','RELATED','CONTRADICTION','EVOLUTION','DISTINCT','UNCERTAIN')),
                  rationale TEXT NOT NULL,
                  evidence_refs TEXT NOT NULL DEFAULT '[]',
                  classifier_uncertainty INTEGER NOT NULL DEFAULT 0,
                  classifier_certainty TEXT NOT NULL DEFAULT 'clear',
                  proposed_relation_type TEXT,
                  status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(status IN ('pending','accepted','rejected','applied','invalidated')),
                  input_fingerprint TEXT,
                  created_at TEXT NOT NULL,
                  updated_at TEXT NOT NULL,
                  reviewed_at TEXT,
                  applied_at TEXT,
                  UNIQUE(candidate_memory_id, existing_memory_id, classification)
                );
                CREATE INDEX IF NOT EXISTS consolidation_proposals_status_idx
                  ON consolidation_proposals(status, updated_at);
            """)
            self.conn.execute("UPDATE schema_version SET version=7 WHERE version<7")
        if version < 8:
            memory_columns = {row[1] for row in self.conn.execute("PRAGMA table_info(memories)")}
            for column, definition in (
                ("source_stance", "TEXT NOT NULL DEFAULT 'unknown'"),
                ("extraction_certainty", "TEXT NOT NULL DEFAULT 'clear'"),
                ("recurrence", "TEXT NOT NULL DEFAULT 'unknown'"),
            ):
                if column not in memory_columns:
                    self.conn.execute(f"ALTER TABLE memories ADD COLUMN {column} {definition}")
            self.conn.execute("UPDATE memories SET source_stance='unknown' WHERE source_stance IS NULL")
            self.conn.execute("UPDATE memories SET extraction_certainty='clear' WHERE extraction_certainty IS NULL")
            self.conn.execute("UPDATE memories SET recurrence='unknown' WHERE recurrence IS NULL")
            # Canonicalize legacy categories while preserving source distinctions elsewhere.
            for legacy, canonical in LEGACY_MEMORY_CATEGORY_MAP.items():
                self.conn.execute("UPDATE memories SET category=? WHERE category=?", (canonical, legacy))

            relation_columns = {row[1] for row in self.conn.execute("PRAGMA table_info(memory_relations)")}
            for column, definition in (
                ("source_stance", "TEXT NOT NULL DEFAULT 'unknown'"),
                ("extraction_certainty", "TEXT NOT NULL DEFAULT 'clear'"),
            ):
                if column not in relation_columns:
                    self.conn.execute(f"ALTER TABLE memory_relations ADD COLUMN {column} {definition}")
            self.conn.execute("UPDATE memory_relations SET source_stance='unknown' WHERE source_stance IS NULL")
            self.conn.execute("UPDATE memory_relations SET extraction_certainty='clear' WHERE extraction_certainty IS NULL")

            source_columns = {row[1] for row in self.conn.execute("PRAGMA table_info(memory_sources)")}
            for column, definition in (
                ("source_stance", "TEXT NOT NULL DEFAULT 'unknown'"),
                ("extraction_certainty", "TEXT NOT NULL DEFAULT 'clear'"),
            ):
                if column not in source_columns:
                    self.conn.execute(f"ALTER TABLE memory_sources ADD COLUMN {column} {definition}")
            self.conn.execute("UPDATE memory_sources SET source_stance='unknown' WHERE source_stance IS NULL")
            self.conn.execute("UPDATE memory_sources SET extraction_certainty='clear' WHERE extraction_certainty IS NULL")

            proposal_columns = {row[1] for row in self.conn.execute("PRAGMA table_info(consolidation_proposals)")}
            if "classifier_certainty" not in proposal_columns:
                self.conn.execute("ALTER TABLE consolidation_proposals ADD COLUMN classifier_certainty TEXT NOT NULL DEFAULT 'clear'")
            self.conn.execute(
                "UPDATE consolidation_proposals SET classifier_certainty='ambiguous' "
                "WHERE classifier_certainty IS NULL OR classifier_certainty='' AND classifier_uncertainty=1"
            )
            self.conn.execute(
                "UPDATE consolidation_proposals SET classifier_certainty='clear' "
                "WHERE classifier_certainty IS NULL OR classifier_certainty=''"
            )
            self.conn.execute("UPDATE schema_version SET version=8 WHERE version<8")
        self.conn.commit()

    @staticmethod
    def now():
        return datetime.now(timezone.utc).isoformat()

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

    def import_document(self, filename: str, content: str, content_hash: str) -> str | None:
        if self.conn.execute("SELECT 1 FROM documents WHERE content_hash=?", (content_hash,)).fetchone():
            return None
        document_id = str(uuid.uuid4())
        self.conn.execute("INSERT INTO documents VALUES (?, ?, ?, ?, ?)",
                          (document_id, filename, content_hash, self.now(), content))
        self.conn.commit()
        return document_id

    def has_document_hash(self, content_hash: str) -> bool:
        return self.conn.execute("SELECT 1 FROM documents WHERE content_hash=?", (content_hash,)).fetchone() is not None

    def documents(self):
        return self.conn.execute("SELECT id, filename, content FROM documents ORDER BY imported_at").fetchall()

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
                                   suggest_contradictions: bool = True) -> tuple[str, bool, bool]:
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
        existing = next((row for row in self.conn.execute(
            "SELECT id, statement, status FROM memories WHERE category=? AND status IN ('pending','approved')",
            (category,),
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
                self.conn.commit()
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
        self.conn.execute("INSERT INTO memories_fts VALUES (?, ?, ?)",
                          (memory_id, statement, category))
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
            self.conn.commit()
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
        self.conn.commit()
        return True

    def get_memory_sources(self, memory_id: str) -> list[tuple]:
        return self.conn.execute("""SELECT source_id, source_type, source_span, created_at,
                                 source_stance, extraction_certainty
                                 FROM memory_sources WHERE memory_id=? ORDER BY created_at""",
                                  (memory_id,)).fetchall()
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
        now = self.now()
        try:
            self.conn.execute("BEGIN IMMEDIATE")
            self.conn.execute(
                "UPDATE memories SET status='approved', updated_at=? WHERE id=?",
                (now, new_memory_id),
            )
            self.conn.execute(
                "UPDATE memories SET status='superseded', updated_at=? WHERE id=?",
                (now, old_memory_id),
            )
            self.delete_memory_embedding(old_memory_id)
            self.conn.execute("UPDATE memories_fts SET statement=? WHERE memory_id=?", (new[2], new_memory_id))
            self.conn.execute("UPDATE memories_fts SET statement=? WHERE memory_id=?", (old[2], old_memory_id))
            self.conn.execute(
                "UPDATE memory_events SET review_status='superseded' WHERE memory_id=? AND review_status='pending'",
                (new_memory_id,),
            )
            self.conn.execute("INSERT INTO memory_events VALUES (?, ?, 'EVOLUTION_APPROVED', ?, ?, 'approved', ?)",
                              (str(uuid.uuid4()), new_memory_id, old[2], new[2], now))
            self.conn.execute("INSERT INTO memory_events VALUES (?, ?, 'SUPERSEDED', ?, ?, 'approved', ?)",
                              (str(uuid.uuid4()), old_memory_id, old[2], new[2], now))
            self._invalidate_profiles()
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise
        return True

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
        self.conn.commit()

    def get_document_segments(self, document_id: str) -> list[tuple]:
        return self.conn.execute(
            "SELECT ordinal, start_seconds, end_seconds, text FROM document_segments "
            "WHERE document_id=? ORDER BY ordinal", (document_id,),
        ).fetchall()

    def delete_document(self, document_id: str) -> bool:
        return self.delete_source(document_id, {"document", "imported_document"})

    def delete_source(self, source_id: str, source_types: set[str] | None = None) -> bool:
        """Delete an imported document or transcript message and its dependent evidence links."""
        source_types = source_types or {"document", "imported_document", "session_message"}
        if not source_types:
            return False
        links = self.conn.execute(
            "SELECT memory_id FROM memory_sources WHERE source_id=? AND source_type IN ("
            + ",".join("?" for _ in source_types) + ")",
            (source_id, *sorted(source_types)),
        ).fetchall() if source_types else []
        document = self.conn.execute("SELECT 1 FROM documents WHERE id=?", (source_id,)).fetchone()
        message = self.conn.execute("SELECT 1 FROM messages WHERE id=?", (source_id,)).fetchone()
        if document and source_types.intersection({"document", "imported_document"}):
            self.conn.execute("DELETE FROM documents WHERE id=?", (source_id,))
        elif message and "session_message" in source_types:
            dependent_context_ids = {
                row[0] for row in self.conn.execute(
                    "SELECT context_id FROM active_context_sources WHERE message_id=?", (source_id,),
                ).fetchall()
            }
            summary_sessions = [row[0] for row in self.conn.execute(
                "SELECT session_id FROM session_summary_sources WHERE message_id=?", (source_id,),
            ).fetchall()]
            for summary_session in summary_sessions:
                self.conn.execute("UPDATE sessions SET summary=NULL WHERE id=?", (summary_session,))
                self.conn.execute(
                    "DELETE FROM session_summary_sources WHERE session_id=?", (summary_session,),
                )
            self.conn.execute("DELETE FROM messages WHERE id=?", (source_id,))
            self._delete_orphaned_active_context(dependent_context_ids)
        elif not (document or message):
            return False
        self.conn.execute(
            "DELETE FROM memory_sources WHERE source_id=? AND source_type IN ("
            + ",".join("?" for _ in source_types) + ")",
            (source_id, *sorted(source_types)),
        )
        affected = {row[0] for row in links}
        self.cancel_extraction_jobs_for_source(source_id, source_types)
        self.conn.commit()
        for memory_id in affected:
            remaining = self.conn.execute(
                "SELECT source_id, source_type, source_span FROM memory_sources "
                "WHERE memory_id=? ORDER BY created_at LIMIT 1", (memory_id,)
            ).fetchone()
            current = self.conn.execute("SELECT status FROM memories WHERE id=?", (memory_id,)).fetchone()
            if remaining:
                self.conn.execute(
                    "UPDATE memories SET source_id=?, source_type=?, source_span=?, updated_at=? WHERE id=?",
                    (*remaining, self.now(), memory_id),
                )
                self.conn.commit()
            else:
                self.conn.execute(
                    "UPDATE memories SET source_id='', source_type='deleted', source_span=NULL, updated_at=? WHERE id=?",
                    (self.now(), memory_id),
                )
                self.conn.commit()
            if not remaining and current and current[0] != "deleted":
                self.set_memory_status(memory_id, "deleted")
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
        if not re.search(r"\b(?:I|I'm|I’ve|I've|I’d|I'd|my|me|we|our)\b", statement, re.I):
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
                        semantic=None, hybrid=None, generate_missing_embeddings=True, **kwargs):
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
            return rank_memories(lexical_rows, query, methodology, weights)[:limit]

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
            return rank_memories(lexical_rows, query, methodology, weights)[:limit]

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
            return rank_memories(lexical_rows, query, methodology, weights)[:limit]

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
        return rank_memories(
            rows, query, methodology, weights,
            semantic_scores=semantic_scores,
            lexical_weight=lexical_weight,
            semantic_weight=semantic_weight,
        )[:limit]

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
        if status in {"deleted", "rejected", "superseded"}:
            self.invalidate_memory_relations(memory_id)
            self.invalidate_consolidation_proposals_for_memory(memory_id)
        row = self.conn.execute("SELECT statement FROM memories WHERE id=?", (memory_id,)).fetchone()
        if not row:
            return False
        self.conn.execute("UPDATE memories SET status=?, updated_at=? WHERE id=?", (status, self.now(), memory_id))
        self.conn.execute("UPDATE memories_fts SET statement=? WHERE memory_id=?", (row[0] if status != 'deleted' else '', memory_id))
        self.conn.execute("UPDATE memory_events SET review_status='superseded' WHERE memory_id=? AND review_status='pending'", (memory_id,))
        if status in {"deleted", "rejected", "superseded"}:
            self.delete_memory_embedding(memory_id)
        self.conn.execute("INSERT INTO memory_events VALUES (?, ?, ?, ?, ?, 'approved', ?)",
                          (str(uuid.uuid4()), memory_id, status.upper(), row[0], row[0], self.now()))
        if status == "deleted":
            self._purge_profiles_for_memory(memory_id)
        self._invalidate_profiles()
        self.conn.commit()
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
        try:
            self.conn.execute("BEGIN IMMEDIATE")
            self.conn.execute(
                "UPDATE memories SET status='superseded', updated_at=? WHERE id=?", (now, memory_id),
            )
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
            self.conn.execute("INSERT INTO memories_fts VALUES (?, ?, ?)",
                              (new_memory_id, statement, row[0]))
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
            self.conn.commit()
        except Exception:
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
        if row is None or row[0] not in {"pending", "approved"}:
            return False
        encoded = struct.pack(f"<{len(values)}f", *values)
        self.conn.execute(
            "INSERT INTO memory_embeddings (memory_id, provider, model, dimension, vector, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(memory_id) DO UPDATE SET "
            "provider=excluded.provider, model=excluded.model, dimension=excluded.dimension, "
            "vector=excluded.vector, created_at=excluded.created_at",
            (memory_id, provider, model, len(values), encoded, self.now()),
        )
        self.conn.commit()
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
            "SELECT id, category, statement, epistemic_status FROM memories "
            "WHERE status='approved' ORDER BY created_at, id"
        ).fetchall()
        by_id = {row[0]: row for row in memories}
        sections: list[tuple[str, list[tuple]]] = [
            ("CURRENT GOALS", [row for row in memories if row[1] == "goal"]),
            ("RECURRING SELF-REPORTED PATTERNS", [row for row in memories if row[1] in {
                "emotional_pattern", "behavioral_pattern", "coping_behavior",
                "relationship_pattern", "user_interpretation",
            }]),
            ("IMPORTANT PERSONAL HISTORY", [row for row in memories if row[1] in {
                "personal_history", "important_event", "belief",
            }]),
            ("CURRENT CONCERNS", []),
            ("PREFERRED CONVERSATIONAL APPROACH", [row for row in memories if row[1] == "preference"]),
            ("ACTIVE THERAPEUTIC EXERCISES", []),
        ]
        assigned = {row[0] for _, items in sections for row in items}
        other = [row for row in memories if row[0] not in assigned and row[3] != "disputed"]
        if other:
            sections.append(("OTHER APPROVED MEMORIES (categorized, not interpreted)", other))

        disputed = [row for row in memories if row[3] == "disputed" or row[1] in {
            "third_party_interpretation", "unresolved_question",
        }]
        flagged_ids: set[str] = set()
        for first, second in self.conn.execute(
            "SELECT memory_id, related_memory_id FROM memory_relations "
            "WHERE relation_type='possible_contradiction' AND review_status='accepted'"
        ):
            if first in by_id and second in by_id:
                flagged_ids.update((first, second))
        disputed_ids = {row[0] for row in disputed}
        disputed.extend(by_id[item_id] for item_id in sorted(flagged_ids - disputed_ids))
        sections.append(("UNRESOLVED OR DISPUTED INTERPRETATIONS", disputed))

        lines = ["# Derived memory profile", "",
                 "Built only from currently approved atomic memories. IDs refer to source memory records.", ""]
        included_ids: set[str] = set()
        omitted = 0
        used_chars = 0
        for title, items in sections:
            lines.extend((f"## {title}", ""))
            included = []
            for row in items:
                entry = f"- [{row[0]}] {row[2]}"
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
        self.conn.commit()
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
    def _job_row_to_dict(self, row):
        if row is None:
            return None
        keys = ["id", "source_type", "source_id", "input_fingerprint", "status",
                "attempt_count", "max_attempts", "total_chunks", "completed_chunks",
                "last_error", "created_at", "updated_at", "started_at", "completed_at"]
        return dict(zip(keys, row))

    def _chunk_row_to_dict(self, row):
        if row is None:
            return None
        keys = ["job_id", "chunk_index", "chunk_id", "start_offset", "end_offset",
                "status", "attempt_count", "last_error", "created_at", "updated_at",
                "completed_at"]
        return dict(zip(keys, row))

    def recover_abandoned_extraction_jobs(self) -> None:
        now = self.now()
        self.conn.execute(
            "UPDATE extraction_job_chunks SET status='pending', updated_at=? WHERE status='running'",
            (now,),
        )
        self.conn.execute(
            "UPDATE extraction_jobs SET status='pending', updated_at=? WHERE status='running'",
            (now,),
        )
        self.conn.commit()

    def find_extraction_job(self, source_type: str, source_id: str, fingerprint: str):
        row = self.conn.execute(
            "SELECT id, source_type, source_id, input_fingerprint, status, attempt_count, "
            "max_attempts, total_chunks, completed_chunks, last_error, created_at, updated_at, "
            "started_at, completed_at FROM extraction_jobs "
            "WHERE source_type=? AND source_id=? AND input_fingerprint=?",
            (source_type, source_id, fingerprint),
        ).fetchone()
        return self._job_row_to_dict(row)

    def create_extraction_job(self, source_type: str, source_id: str, fingerprint: str,
                             chunks: list, max_attempts: int = 3) -> str:
        job_id = str(uuid.uuid4())
        now = self.now()
        self.conn.execute(
            "INSERT INTO extraction_jobs (id, source_type, source_id, input_fingerprint, "
            "status, attempt_count, max_attempts, total_chunks, completed_chunks, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, 'pending', 0, ?, ?, 0, ?, ?)",
            (job_id, source_type, source_id, fingerprint, max_attempts, len(chunks), now, now),
        )
        for index, (start, end) in enumerate(chunks):
            self.conn.execute(
                "INSERT INTO extraction_job_chunks (job_id, chunk_index, chunk_id, start_offset, "
                "end_offset, status, attempt_count, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, 'pending', 0, ?, ?)",
                (job_id, index, f"{job_id}:{index}", int(start), int(end), now, now),
            )
        self.conn.commit()
        return job_id

    def get_extraction_job(self, job_id: str):
        row = self.conn.execute(
            "SELECT id, source_type, source_id, input_fingerprint, status, attempt_count, "
            "max_attempts, total_chunks, completed_chunks, last_error, created_at, updated_at, "
            "started_at, completed_at FROM extraction_jobs WHERE id=?",
            (job_id,),
        ).fetchone()
        return self._job_row_to_dict(row)

    def get_extraction_chunks(self, job_id: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT job_id, chunk_index, chunk_id, start_offset, end_offset, status, "
            "attempt_count, last_error, created_at, updated_at, completed_at "
            "FROM extraction_job_chunks WHERE job_id=? ORDER BY chunk_index",
            (job_id,),
        ).fetchall()
        return [self._chunk_row_to_dict(row) for row in rows]

    def mark_extraction_job_running(self, job_id: str) -> None:
        now = self.now()
        self.conn.execute(
            "UPDATE extraction_jobs SET status='running', attempt_count=attempt_count+1, "
            "started_at=COALESCE(started_at, ?), updated_at=? WHERE id=?",
            (now, now, job_id),
        )
        self.conn.commit()

    def mark_extraction_chunk_running(self, job_id: str, chunk_index: int) -> None:
        now = self.now()
        self.conn.execute(
            "UPDATE extraction_job_chunks SET status='running', attempt_count=attempt_count+1, "
            "updated_at=? WHERE job_id=? AND chunk_index=?",
            (now, job_id, chunk_index),
        )
        self.conn.commit()

    def mark_extraction_chunk_completed(self, job_id: str, chunk_index: int) -> None:
        now = self.now()
        self.conn.execute(
            "UPDATE extraction_job_chunks SET status='completed', completed_at=?, updated_at=? "
            "WHERE job_id=? AND chunk_index=?",
            (now, now, job_id, chunk_index),
        )
        self.conn.commit()

    def mark_extraction_chunk_failed(self, job_id: str, chunk_index: int, error: str,
                                    permanent: bool = False) -> None:
        now = self.now()
        status = "permanent_failed" if permanent else "failed"
        self.conn.execute(
            "UPDATE extraction_job_chunks SET status=?, last_error=?, updated_at=? "
            "WHERE job_id=? AND chunk_index=?",
            (status, (error or "")[:500], now, job_id, chunk_index),
        )
        self.conn.execute(
            "UPDATE extraction_jobs SET last_error=?, updated_at=? WHERE id=?",
            ((error or "")[:500], now, job_id),
        )
        self.conn.commit()

    def update_extraction_job_counts(self, job_id: str) -> None:
        now = self.now()
        completed = self.conn.execute(
            "SELECT COUNT(*) FROM extraction_job_chunks WHERE job_id=? AND status='completed'",
            (job_id,),
        ).fetchone()[0]
        self.conn.execute(
            "UPDATE extraction_jobs SET completed_chunks=?, updated_at=? WHERE id=?",
            (completed, now, job_id),
        )
        self.conn.commit()

    def mark_extraction_job_completed(self, job_id: str) -> None:
        now = self.now()
        self.conn.execute(
            "UPDATE extraction_jobs SET status='completed', completed_at=?, updated_at=? WHERE id=?",
            (now, now, job_id),
        )
        self.conn.commit()

    def mark_extraction_job_failed(self, job_id: str, error: str, permanent: bool = False) -> None:
        now = self.now()
        status = "permanent_failed" if permanent else "failed"
        self.conn.execute(
            "UPDATE extraction_jobs SET status=?, last_error=?, updated_at=? WHERE id=?",
            (status, (error or "")[:500], now, job_id),
        )
        self.conn.commit()

    def cancel_extraction_jobs_for_source(self, source_id: str, source_types: set | None = None) -> None:
        source_types = source_types or set()
        now = self.now()
        if source_types:
            placeholders = ",".join("?" for _ in source_types)
            job_ids = [r[0] for r in self.conn.execute(
                f"SELECT id FROM extraction_jobs WHERE source_id=? AND source_type IN ({placeholders})",
                (source_id, *sorted(source_types)),
            ).fetchall()]
        else:
            job_ids = [r[0] for r in self.conn.execute(
                "SELECT id FROM extraction_jobs WHERE source_id=?", (source_id,),
            ).fetchall()]
        for job_id in job_ids:
            self.conn.execute(
                "UPDATE extraction_jobs SET status='cancelled', updated_at=? WHERE id=?",
                (now, job_id),
            )
            self.conn.execute(
                "UPDATE extraction_job_chunks SET status='cancelled', updated_at=? "
                "WHERE job_id=? AND status IN ('pending','running','failed')",
                (now, job_id),
            )
        self.conn.commit()

    def list_extraction_jobs(self, status: str | None = None):
        sql = ("SELECT id, source_type, source_id, input_fingerprint, status, attempt_count, "
               "max_attempts, total_chunks, completed_chunks, last_error, created_at, updated_at, "
               "started_at, completed_at FROM extraction_jobs")
        args = ()
        if status is not None:
            sql += " WHERE status=?"
            args = (status,)
        rows = self.conn.execute(sql + " ORDER BY updated_at", args).fetchall()
        return [self._job_row_to_dict(row) for row in rows]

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
        evidence_refs = json.dumps(evidence_refs, ensure_ascii=False)
        rationale = None if rationale is None else str(rationale).strip() or None

        if relation_type in SYMMETRIC_RELATION_TYPES:
            memory_id, related_memory_id = sorted((memory_id, related_memory_id))

        rows = self.conn.execute(
            "SELECT id, status FROM memories WHERE id IN (?, ?)",
            (memory_id, related_memory_id),
        ).fetchall()
        if len(rows) != 2 or any(row[1] in {"deleted", "rejected", "superseded"} for row in rows):
            return None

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
                 evidence_refs, now, existing[0]),
            )
            self.conn.commit()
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
             evidence_refs, now, now),
        )
        for item_id, other_id in ((memory_id, related_memory_id), (related_memory_id, memory_id)):
            self.conn.execute(
                "INSERT INTO memory_events VALUES (?, ?, 'RELATION_PROPOSED', ?, ?, 'pending', ?)",
                (str(uuid.uuid4()), item_id, other_id, f"{relation_type}:{relation_id}", now),
            )
        self._invalidate_profiles()
        self.conn.commit()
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
        self.conn.commit()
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
        self.conn.commit()
        return cur.rowcount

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
        if candidate["status"] in {"deleted", "rejected", "superseded"} or existing["status"] in {"deleted", "rejected", "superseded"}:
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
        if source_ids and not set(evidence_refs).issubset(source_ids):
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
        self.conn.commit()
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
        self.conn.commit()
        return True

    accept_consolidation_proposal = review_consolidation_proposal
    reject_consolidation_proposal = lambda self, proposal_id: self.review_consolidation_proposal(proposal_id, False)

    def apply_consolidation_proposal(self, proposal_id: str) -> bool:
        proposal = self.get_consolidation_proposal(proposal_id)
        if proposal is None:
            return False
        if proposal["status"] == "applied":
            return True
        if proposal["status"] == "pending":
            if not self.review_consolidation_proposal(proposal_id, True):
                return False
            proposal = self.get_consolidation_proposal(proposal_id)
        if proposal["status"] != "accepted":
            return False
        candidate = self.get_memory(proposal["candidate_memory_id"])
        existing = self.get_memory(proposal["existing_memory_id"])
        if candidate is None or existing is None or candidate["status"] in {"deleted", "rejected", "superseded"} or existing["status"] in {"deleted", "rejected", "superseded"}:
            self.invalidate_consolidation_proposals_for_memory(proposal["candidate_memory_id"])
            self.invalidate_consolidation_proposals_for_memory(proposal["existing_memory_id"])
            return False
        classification = proposal["classification"]
        if classification == "DUPLICATE":
            for source in self.get_memory_sources(proposal["candidate_memory_id"]):
                self.add_memory_source(proposal["existing_memory_id"], source[0], source[1], source[2],
                                     source[4] if len(source) > 4 else None,
                                     source[5] if len(source) > 5 else None)
            self.set_memory_status(proposal["candidate_memory_id"], "superseded")
        elif classification == "REFINEMENT":
            for source in self.get_memory_sources(proposal["candidate_memory_id"]):
                self.add_memory_source(proposal["existing_memory_id"], source[0], source[1], source[2],
                                     source[4] if len(source) > 4 else None,
                                     source[5] if len(source) > 5 else None)
            for source in self.get_memory_sources(proposal["existing_memory_id"]):
                self.add_memory_source(proposal["candidate_memory_id"], source[0], source[1], source[2],
                                     source[4] if len(source) > 4 else None,
                                     source[5] if len(source) > 5 else None)
            self.set_memory_status(proposal["existing_memory_id"], "superseded")
            self.conn.execute("UPDATE memories SET status='approved', updated_at=? WHERE id=?", (self.now(), proposal["candidate_memory_id"]))
            self.conn.commit()
        elif classification in {"RELATED", "CONTRADICTION", "EVOLUTION"}:
            relation_type = proposal["proposed_relation_type"]
            if relation_type is None:
                relation_type = {"RELATED": "RELATED_TO", "CONTRADICTION": "CONTRADICTS", "EVOLUTION": "EVOLVED_FROM"}[classification]
            rid = self.propose_memory_relation(proposal["candidate_memory_id"], proposal["existing_memory_id"], relation_type, claimant="system", uncertainty=bool(proposal["classifier_uncertainty"]) or proposal.get("classifier_certainty", "clear") != "clear", rationale=proposal["rationale"], evidence_refs=json.loads(proposal["evidence_refs"]))
            if rid is not None:
                self.review_memory_relation(rid, True)
        # DISTINCT and UNCERTAIN require no mutation.
        now = self.now()
        self.conn.execute(
            "UPDATE consolidation_proposals SET status='applied', applied_at=?, updated_at=? WHERE id=?",
            (now, now, proposal_id),
        )
        self.conn.commit()
        return True

    def invalidate_consolidation_proposals_for_memory(self, memory_id: str) -> int:
        now = self.now()
        cur = self.conn.execute(
            "UPDATE consolidation_proposals SET status='invalidated', updated_at=? "
            "WHERE (candidate_memory_id=? OR existing_memory_id=?) AND status IN ('pending','accepted','applied')",
            (now, memory_id, memory_id),
        )
        self.conn.commit()
        return cur.rowcount

    def invalidate_consolidation_proposals_for_source(self, source_id: str) -> int:
        # Proposals are tied to memories; source deletion already invalidates affected memories.
        return 0

    def close(self):
        self.conn.close()