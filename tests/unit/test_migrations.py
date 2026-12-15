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


def test_fresh_migration_is_atomic_on_failure(tmp_path, monkeypatch):
    import pytest
    from psyche.storage import migrations

    monkeypatch.setattr(database_module, "sqlcipher_module", lambda: sqlite3)
    monkeypatch.setattr(database_module, "load_or_create_key", lambda _path: b"L" * 32)
    original = migrations._execute_migration_script

    def fail_after_schema(connection, script):
        original(connection, script)
        raise RuntimeError("synthetic migration failure")

    monkeypatch.setattr(migrations, "_execute_migration_script", fail_after_schema)
    with pytest.raises(RuntimeError, match="synthetic migration failure"):
        Database(tmp_path)
    with sqlite3.connect(str(tmp_path / "psyche.db")) as conn:
        assert conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == []


def test_fresh_schema_keeps_current_version_and_foreign_keys(tmp_path, monkeypatch):
    import pytest

    monkeypatch.setattr(database_module, "sqlcipher_module", lambda: sqlite3)
    monkeypatch.setattr(database_module, "load_or_create_key", lambda _path: b"L" * 32)
    db = Database(tmp_path)
    try:
        assert db.conn.execute("SELECT version FROM schema_version").fetchall() == [(15,)]
        assert db.conn.execute("PRAGMA foreign_keys").fetchone() == (1,)
        assert db.conn.execute("PRAGMA foreign_key_check").fetchall() == []
        for status in ("active", "completed", "dismissed", "resolved", "reopened", "expired", "rejected"):
            db.conn.execute(
                "INSERT INTO active_context VALUES (?, ?, ?, ?, ?, ?, ?)",
                (status, "goal", "synthetic", status, "now", "now", "now"),
            )
        with pytest.raises(sqlite3.IntegrityError):
            db.conn.execute(
                "INSERT INTO active_context VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("bad", "goal", "synthetic", "invalid", "now", "now", "now"),
            )
        db.conn.commit()
    finally:
        db.close()

    reopened = Database(tmp_path)
    try:
        assert reopened.conn.execute("SELECT COUNT(*) FROM active_context").fetchone() == (7,)
        assert reopened.conn.execute("PRAGMA foreign_keys").fetchone() == (1,)
    finally:
        reopened.close()


def test_migration_script_preserves_literals_and_transaction():
    from psyche.storage.migrations import _execute_migration_script

    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("BEGIN")
        _execute_migration_script(conn, "CREATE TABLE example(value TEXT); INSERT INTO example VALUES ('a;b');")
        assert conn.execute("SELECT value FROM example").fetchone() == ("a;b",)
        assert conn.in_transaction
        conn.rollback()
        assert conn.execute("SELECT name FROM sqlite_master WHERE name='example'").fetchone() is None
    finally:
        conn.close()
