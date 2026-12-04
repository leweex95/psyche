import sqlite3

from psyche.storage import database as database_module
from psyche.storage.database import Database


def _make_v13_db(path):
    conn = sqlite3.connect(str(path))
    # Minimal v13 schema: longitudinal_items without answer columns, old source table single role.
    conn.executescript("""
        CREATE TABLE schema_version(version INTEGER NOT NULL);
        INSERT INTO schema_version VALUES (13);
        CREATE TABLE sessions (id TEXT PRIMARY KEY, methodology TEXT NOT NULL, modality TEXT NOT NULL, started_at TEXT NOT NULL, ended_at TEXT, status TEXT NOT NULL, summary TEXT);
        CREATE TABLE messages (id TEXT PRIMARY KEY, session_id TEXT NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL, created_at TEXT NOT NULL, delivery_status TEXT NOT NULL DEFAULT 'delivered');
        CREATE TABLE longitudinal_items (
          id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
          category TEXT NOT NULL, content TEXT NOT NULL, epistemic_status TEXT NOT NULL,
          lifecycle_status TEXT NOT NULL, topic TEXT, uncertainty REAL, created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL, last_confirmed_at TEXT NOT NULL
        );
        CREATE TABLE longitudinal_item_sources (
          item_id TEXT NOT NULL, message_id TEXT NOT NULL, source_role TEXT NOT NULL,
          created_at TEXT NOT NULL, PRIMARY KEY(item_id, message_id)
        );
        CREATE TABLE longitudinal_item_embeddings (
          item_id TEXT PRIMARY KEY, provider TEXT NOT NULL, model TEXT NOT NULL,
          vector TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE longitudinal_item_events (
          id TEXT PRIMARY KEY, item_id TEXT NOT NULL, operation TEXT NOT NULL,
          previous_status TEXT, proposed_status TEXT, source_message_id TEXT, created_at TEXT NOT NULL
        );
    """)
    sid = "s1"
    conn.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?,?)", (sid, "exploratory", "text", "2026-01-01", None, "active", None))
    mid = "m1"
    conn.execute("INSERT INTO messages VALUES (?,?,?,?,?,?)", (mid, sid, "user", "hi", "2026-01-01", "delivered"))
    iid = "item1"
    conn.execute("INSERT INTO longitudinal_items VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                 (iid, sid, "disclosure", "content", "user_reported", "active", None, None, "2026-01-01", "2026-01-01", "2026-01-01"))
    conn.execute("INSERT INTO longitudinal_item_sources VALUES (?,?,?,?)", (iid, mid, "user", "2026-01-01"))
    conn.commit()
    conn.close()


def test_migration_from_v13_to_current(tmp_path, monkeypatch):
    monkeypatch.setattr(database_module, "sqlcipher_module", lambda: sqlite3)
    monkeypatch.setattr(database_module, "load_or_create_key", lambda _path: b"L" * 32)
    db_path = tmp_path / "psyche.db"
    _make_v13_db(db_path)
    db = Database(tmp_path)
    # answer columns should exist
    cols = {row[1] for row in db.conn.execute("PRAGMA table_info(longitudinal_items)")}
    assert "answer" in cols
    assert "answer_source_message_id" in cols
    # source table should support composite role PK
    src_cols = {row[1] for row in db.conn.execute("PRAGMA table_info(longitudinal_item_sources)")}
    assert "source_role" in src_cols
    # embedding content_hash column
    emb_cols = {row[1] for row in db.conn.execute("PRAGMA table_info(longitudinal_item_embeddings)")}
    assert "content_hash" in emb_cols
    # data preserved
    items = db.list_longitudinal_items()
    assert len(items) == 1
    assert items[0]["id"] == "item1"
    db.close()
