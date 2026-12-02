"""Schema creation and migrations for Database (append-only).

Kept in its own module so agents changing schema only read the migration
history, not the whole storage/database.py file.
"""


class MigrationsMixin:
    """Schema creation and versioned migrations."""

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
              needs_clarification INTEGER NOT NULL, updated_at TEXT NOT NULL,
              exploration_state TEXT
            );
            CREATE TABLE IF NOT EXISTS session_exploration_state (
              session_id TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
              state TEXT NOT NULL,
              updated_at TEXT NOT NULL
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
            for legacy, canonical in self.LEGACY_MEMORY_CATEGORY_MAP.items():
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
        if version < 9:
            self.conn.executescript("""
                CREATE TABLE IF NOT EXISTS session_exploration_state (
                  session_id TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
                  state TEXT NOT NULL,
                  updated_at TEXT NOT NULL
                );
            """)
            columns = {row[1] for row in self.conn.execute("PRAGMA table_info(session_methodology_state)")}
            if "exploration_state" not in columns:
                self.conn.execute("ALTER TABLE session_methodology_state ADD COLUMN exploration_state TEXT")
            self.conn.execute("UPDATE schema_version SET version=9 WHERE version<9")
        if version < 10:
            self.conn.executescript("""
                CREATE TABLE IF NOT EXISTS verification_audits (
                  id TEXT PRIMARY KEY,
                  job_id TEXT NOT NULL REFERENCES extraction_jobs(id) ON DELETE CASCADE,
                  chunk_index INTEGER NOT NULL,
                  candidate_index INTEGER NOT NULL,
                  candidate_version TEXT NOT NULL,
                  source_type TEXT NOT NULL,
                  source_id TEXT NOT NULL,
                  source_span TEXT NOT NULL,
                  memory_id TEXT REFERENCES memories(id) ON DELETE CASCADE,
                  verdict TEXT NOT NULL CHECK(verdict IN (
                    'supported','partially_supported','unsupported','indeterminate','provider_failure')),
                  reasons TEXT NOT NULL DEFAULT '[]',
                  verifier_model TEXT NOT NULL DEFAULT '',
                  prompt_version TEXT NOT NULL,
                  attempt INTEGER NOT NULL DEFAULT 1,
                  retryable INTEGER NOT NULL DEFAULT 0 CHECK(retryable IN (0,1)),
                  lifecycle TEXT NOT NULL DEFAULT 'current'
                    CHECK(lifecycle IN ('current','invalidated')),
                  partial_reviewed INTEGER NOT NULL DEFAULT 0 CHECK(partial_reviewed IN (0,1)),
                  created_at TEXT NOT NULL,
                  invalidated_at TEXT
                );
                CREATE INDEX IF NOT EXISTS verification_audits_memory_idx
                  ON verification_audits(memory_id, lifecycle, verdict);
                CREATE INDEX IF NOT EXISTS verification_audits_source_idx
                  ON verification_audits(source_type, source_id, lifecycle);
            """)
            self.conn.execute("UPDATE schema_version SET version=10 WHERE version<10")
        if version < 11:
            audit_columns = {row[1] for row in self.conn.execute("PRAGMA table_info(verification_audits)")}
            if "partial_reviewed_at" not in audit_columns:
                self.conn.execute("ALTER TABLE verification_audits ADD COLUMN partial_reviewed_at TEXT")
            self.conn.execute("UPDATE schema_version SET version=11 WHERE version<11")
        if version < 12:
            # FTS is a retrieval index, not a holding area for review-only text.
            self.conn.execute(
                "DELETE FROM memories_fts WHERE memory_id IN "
                "(SELECT id FROM memories WHERE status<>'approved')"
            )
            self.conn.execute(
                "DELETE FROM memory_embeddings WHERE memory_id IN "
                "(SELECT id FROM memories WHERE status<>'approved')"
            )
            self.conn.execute("UPDATE schema_version SET version=12 WHERE version<12")
        if version < 13:
            self.conn.executescript("""
                CREATE TABLE IF NOT EXISTS longitudinal_items (
                  id TEXT PRIMARY KEY,
                  session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                  category TEXT NOT NULL CHECK(category IN (
                    'disclosure','unresolved_concern','unresolved_question','answered_question','boundary','exercise','hypothesis')),
                  content TEXT NOT NULL,
                  epistemic_status TEXT NOT NULL CHECK(epistemic_status IN (
                    'user_reported','user_confirmed','model_hypothesis','model_derived')),
                  lifecycle_status TEXT NOT NULL CHECK(lifecycle_status IN (
                    'active','closed','reopened','deferred','abandoned','rejected','removed','expired',
                    'superseded','invalidated')),
                  topic TEXT,
                  uncertainty REAL,
                  created_at TEXT NOT NULL,
                  updated_at TEXT NOT NULL,
                  last_confirmed_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS longitudinal_items_status_idx
                  ON longitudinal_items(lifecycle_status, category, updated_at);
                CREATE TABLE IF NOT EXISTS longitudinal_item_sources (
                  item_id TEXT NOT NULL REFERENCES longitudinal_items(id) ON DELETE CASCADE,
                  message_id TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
                  source_role TEXT NOT NULL CHECK(source_role='user'),
                  created_at TEXT NOT NULL,
                  PRIMARY KEY(item_id, message_id)
                );
                CREATE INDEX IF NOT EXISTS longitudinal_sources_message_idx
                  ON longitudinal_item_sources(message_id);
                CREATE TABLE IF NOT EXISTS longitudinal_item_embeddings (
                  item_id TEXT PRIMARY KEY REFERENCES longitudinal_items(id) ON DELETE CASCADE,
                  provider TEXT NOT NULL,
                  model TEXT NOT NULL,
                  vector TEXT NOT NULL,
                  updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS longitudinal_item_events (
                  id TEXT PRIMARY KEY,
                  item_id TEXT NOT NULL REFERENCES longitudinal_items(id) ON DELETE CASCADE,
                  operation TEXT NOT NULL,
                  previous_status TEXT,
                  proposed_status TEXT,
                  source_message_id TEXT REFERENCES messages(id) ON DELETE SET NULL,
                  created_at TEXT NOT NULL
                );
            """)
            self.conn.execute("UPDATE schema_version SET version=13 WHERE version<13")
        if version < 14:
            columns = {row[1] for row in self.conn.execute("PRAGMA table_info(longitudinal_items)")}
            if "answer" not in columns:
                self.conn.execute("ALTER TABLE longitudinal_items ADD COLUMN answer TEXT")
            if "answer_source_message_id" not in columns:
                self.conn.execute(
                    "ALTER TABLE longitudinal_items ADD COLUMN answer_source_message_id TEXT "
                    "REFERENCES messages(id) ON DELETE SET NULL"
                )
            # Preserve existing rows while changing source-role granularity. The old
            # single-role table cannot represent claim/question/answer/correction/
            # transition provenance, so recreate it with a composite primary key.
            self.conn.executescript("""
                CREATE TABLE IF NOT EXISTS longitudinal_item_sources_v14 (
                  item_id TEXT NOT NULL REFERENCES longitudinal_items(id) ON DELETE CASCADE,
                  message_id TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
                  source_role TEXT NOT NULL CHECK(source_role IN (
                    'user','claim_evidence','question_context','answer_evidence',
                    'correction_evidence','lifecycle_transition')),
                  created_at TEXT NOT NULL,
                  PRIMARY KEY(item_id, message_id, source_role)
                );
                INSERT OR IGNORE INTO longitudinal_item_sources_v14
                  (item_id, message_id, source_role, created_at)
                SELECT item_id, message_id, source_role, created_at
                FROM longitudinal_item_sources;
                DROP TABLE longitudinal_item_sources;
                ALTER TABLE longitudinal_item_sources_v14 RENAME TO longitudinal_item_sources;
                CREATE INDEX IF NOT EXISTS longitudinal_sources_message_idx
                  ON longitudinal_item_sources(message_id);
            """)
            embedding_columns = {row[1] for row in self.conn.execute("PRAGMA table_info(longitudinal_item_embeddings)")}
            if "content_hash" not in embedding_columns:
                self.conn.execute("ALTER TABLE longitudinal_item_embeddings ADD COLUMN content_hash TEXT")
            self.conn.execute("UPDATE schema_version SET version=14 WHERE version<14")
        if version < 15:
            # Rebuild the parent table with the complete API lifecycle vocabulary.
            # Keep child provenance/events intact: dropping the parent with foreign
            # keys enabled would cascade-delete those rows. This runs as one atomic
            # transaction, with FK enforcement restored before returning.
            self.conn.commit()
            self.conn.execute("PRAGMA foreign_keys=OFF")
            try:
                self.conn.execute("BEGIN IMMEDIATE")
                self.conn.execute("""
                    CREATE TABLE active_context_v15 (
                      id TEXT PRIMARY KEY, category TEXT NOT NULL, content TEXT NOT NULL,
                      status TEXT NOT NULL DEFAULT 'active'
                        CHECK(status IN ('active','completed','dismissed','resolved',
                                         'reopened','expired','rejected')),
                      created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                      last_confirmed_at TEXT NOT NULL
                    )
                """)
                self.conn.execute(
                    "INSERT INTO active_context_v15 "
                    "(id, category, content, status, created_at, updated_at, last_confirmed_at) "
                    "SELECT id, category, content, status, created_at, updated_at, last_confirmed_at "
                    "FROM active_context"
                )
                self.conn.execute("DROP TABLE active_context")
                self.conn.execute("ALTER TABLE active_context_v15 RENAME TO active_context")
                self.conn.execute(
                    "CREATE INDEX active_context_status_idx ON active_context(status, updated_at)"
                )
                self.conn.execute("UPDATE schema_version SET version=15 WHERE version<15")
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise
            finally:
                self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.commit()
