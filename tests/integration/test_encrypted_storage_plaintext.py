import os
import shutil
import sqlite3
import sys
from types import SimpleNamespace

import pytest

from psyche.storage.database import Database
from psyche.storage.encryption import sqlcipher_module
from psyche.conversation.orchestrator import ConversationOrchestrator


@pytest.mark.skipif(sys.platform != "win32", reason="Encrypted storage requires Windows DPAPI")
def test_every_active_context_status_persists_in_encrypted_storage(tmp_path):
    db = Database(tmp_path)
    context_ids = {
        status: db.create_active_context("goal", f"Synthetic encrypted {status} status.")
        for status in sorted(db.ACTIVE_CONTEXT_STATUSES)
    }
    for status, context_id in context_ids.items():
        assert db.set_active_context_status(context_id, status)
    db.close()

    db = Database(tmp_path)
    persisted = {
        item["id"]: item["status"] for item in db.list_active_context(include_inactive=True)
    }
    assert {persisted[item_id] for item_id in context_ids.values()} == set(context_ids)
    assert db.conn.execute("PRAGMA foreign_key_check").fetchall() == []
    db.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Encrypted storage requires Windows DPAPI")
def test_encrypted_database_content_is_not_readable_as_plaintext_sqlite(tmp_path):
    marker = "private-storage-security-marker-7f1c9a"
    db = Database(tmp_path)
    session_id = db.create_session()
    db.add_message(session_id, "user", marker)
    db.close()

    database_path = tmp_path / "psyche.db"
    raw_bytes = database_path.read_bytes()
    assert marker.encode("utf-8") not in raw_bytes
    assert not raw_bytes.startswith(b"SQLite format 3\x00")
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert marker.encode("utf-8") not in path.read_bytes()

    plaintext_connection = sqlite3.connect(database_path)
    try:
        with pytest.raises(sqlite3.DatabaseError):
            plaintext_connection.execute("SELECT count(*) FROM sqlite_master").fetchone()
    finally:
            plaintext_connection.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Encrypted storage requires Windows DPAPI")
def test_longitudinal_state_is_encrypted_restart_safe_and_assembled(tmp_path):
    marker = "synthetic-longitudinal-encrypted-marker-4r2"

    class LocalEmbeddings:
        provider_id = "test-local"
        model_id = "r4.2-synthetic"

        def embed(self, _text):
            return [1.0, 0.0]

    db = Database(tmp_path)
    source_session = db.create_session()
    source_id = db.add_message(source_session, "user", marker)
    assert db.upsert_longitudinal_item(
        item_id="r4.2-encrypted-item", session_id=source_session,
        category="disclosure", content=marker, epistemic_status="user_reported",
        source_message_ids=[source_id], topic="synthetic topic",
    )
    db.embedding_provider = LocalEmbeddings()
    db.close()

    database_path = tmp_path / "psyche.db"
    assert marker.encode("utf-8") not in database_path.read_bytes()
    db = Database(tmp_path)
    assert db.list_longitudinal_items()[0]["content"] == marker
    db.embedding_provider = LocalEmbeddings()
    query_session = db.create_session()
    config = SimpleNamespace(
        context=SimpleNamespace(
            max_recent_messages=10, recent_conversation_tokens=500,
            profile_tokens=0, retrieved_memories_tokens=0, active_context_tokens=0,
            exploration_tokens=500, safety_instructions_tokens=1200, methodology_tokens=2000,
        ),
        retrieval=SimpleNamespace(
            weights=None, max_memories=4, semantic_enabled=False,
            lexical_weight=1.0, semantic_weight=0.0,
        ),
        embeddings=None,
        longitudinal=SimpleNamespace(enabled=True),
    )
    messages = ConversationOrchestrator(db, object(), config)._conversation_messages(
        query_session, "synthetic related query",
    )
    assert marker in "\n".join(message.content for message in messages)
    db.close()

    plaintext_connection = sqlite3.connect(database_path)
    try:
        with pytest.raises(sqlite3.DatabaseError):
            plaintext_connection.execute("SELECT content FROM longitudinal_items").fetchall()
    finally:
        plaintext_connection.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Encrypted storage requires Windows DPAPI")
def test_database_wal_fts_and_sidecars_do_not_expose_synthetic_content(tmp_path, caplog):
    marker = "synthetic privacy wal fts marker 9b12"
    db = Database(tmp_path)
    db.conn.execute("PRAGMA journal_mode=WAL")
    db.conn.execute("PRAGMA wal_autocheckpoint=0")
    session_id = db.create_session()
    db.add_message(session_id, "user", marker)
    document_id = db.import_document("synthetic.md", marker, "synthetic-fts-hash")
    db.add_memory(marker, "personal_history", document_id, status="approved")
    assert db.search_memories("synthetic privacy")

    # Inspect while the connection is open so SQLite cannot checkpoint away the WAL.
    files = [path for path in tmp_path.rglob("*") if path.is_file()]
    assert any(path.name == "psyche.db-wal" for path in files)
    for path in files:
        assert marker.encode("utf-8") not in path.read_bytes(), path.name
    assert marker not in caplog.text

    plaintext_connection = sqlite3.connect(tmp_path / "psyche.db")
    try:
        with pytest.raises(sqlite3.DatabaseError):
            plaintext_connection.execute("SELECT count(*) FROM sqlite_master").fetchone()
    finally:
        plaintext_connection.close()
        db.close()

    # The application creates no plaintext temporary/log/index sidecars in its data dir.
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert marker.encode("utf-8") not in path.read_bytes(), path.name


@pytest.mark.skipif(sys.platform != "win32", reason="Encrypted storage requires Windows DPAPI")
def test_database_fails_safely_with_a_different_dpapi_protected_key(tmp_path):
    import win32crypt

    original_dir = tmp_path / "original"
    db = Database(original_dir)
    session_id = db.create_session()
    db.add_message(session_id, "user", "synthetic wrong-key marker")
    db.close()

    wrong_dir = tmp_path / "wrong-key"
    wrong_dir.mkdir()
    shutil.copy2(original_dir / "psyche.db", wrong_dir / "psyche.db")
    wrong_wrapped_key = win32crypt.CryptProtectData(
        os.urandom(32), "Psyche wrong-key regression", None, None, None, 0,
    )
    (wrong_dir / "database.dpapi").write_bytes(wrong_wrapped_key)

    sqlcipher = sqlcipher_module()
    with pytest.raises(sqlcipher.DatabaseError):
        Database(wrong_dir)

    assert b"synthetic wrong-key marker" not in (wrong_dir / "psyche.db").read_bytes()
