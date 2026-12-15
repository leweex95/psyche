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


@pytest.mark.skipif(sys.platform != "win32", reason="Encrypted storage requires Windows DPAPI")
def test_real_encrypted_text_and_timed_audio_import_restart_and_deletion(tmp_path, monkeypatch, caplog, capsys):
    """Actual local import, DPAPI/SQLCipher and shared evidence lifecycle.

    STT is controlled, not physical speech or model-quality evidence. The
    original user files are outside app storage and remain untouched.
    """
    from typer.testing import CliRunner
    from psyche import cli
    from psyche.commands import imports as commands

    data_dir = tmp_path / "encrypted-data"
    source_dir = tmp_path / "originals"
    source_dir.mkdir()
    text_file = source_dir / "synthetic.txt"
    audio_file = source_dir / "synthetic.wav"
    statement = "I value the quiet synthetic willow lantern workspace after difficult workdays."
    raw_audio = b"SYNTHETIC_RAW_AUDIO_PRIVACY_MARKER_6D18"
    text_file.write_text(statement, encoding="utf-8")
    audio_file.write_bytes(raw_audio)
    config = SimpleNamespace(data_dir=data_dir, voice=SimpleNamespace(stt_model="synthetic-local"),
                             privacy=SimpleNamespace(cloud_processing_allowed=False))
    monkeypatch.setattr(commands, "services", lambda: (config, Database(data_dir)))
    transcriptions = []

    class LocalTranscriber:
        def __init__(self, _model, _model_dir):
            pass

        async def transcribe_file_segments(self, file_path):
            assert file_path == audio_file
            transcriptions.append(file_path)
            return [{"start": 1.25, "end": 4.5, "text": statement}]

    monkeypatch.setattr(commands, "LocalWhisperTranscriber", LocalTranscriber)
    runner = CliRunner()
    commands.import_file(text_file)
    assert statement not in capsys.readouterr().out
    refusal = runner.invoke(cli.app, ["import-audio", str(audio_file)], input="n\n")
    assert refusal.exit_code == 0 and not transcriptions
    accepted = runner.invoke(cli.app, ["import-audio", str(audio_file)], input="y\n")
    assert accepted.exit_code == 0, accepted.output
    assert statement not in accepted.output
    assert len(transcriptions) == 1
    duplicate = runner.invoke(cli.app, ["import-audio", str(audio_file)], input="y\n")
    assert duplicate.exit_code == 0 and len(transcriptions) == 1

    def assert_no_plaintext():
        for path in data_dir.rglob("*"):
            if path.is_file():
                value = path.read_bytes()
                assert statement.encode("utf-8") not in value, path.name
                assert statement.encode("utf-16-le") not in value, path.name
                assert raw_audio not in value, path.name

    db = Database(data_dir)
    try:
        db.conn.execute("PRAGMA journal_mode=WAL")
        db.conn.execute("PRAGMA wal_autocheckpoint=0")
        documents = {row[1]: row[0] for row in db.documents()}
        assert len(documents) == 2
        text_id = documents[text_file.name]
        audio_id = documents[audio_file.name + " (transcript)"]
        assert db.get_document(text_id)[2] == db.get_document(audio_id)[2] == statement
        assert db.get_document_segments(audio_id) == [(0, 1.25, 4.5, statement)]
        pending = db.list_memories("pending")
        assert len(pending) == 1
        memory_id = pending[0][0]
        links = {row[0]: row[2] for row in db.get_memory_sources(memory_id)}
        assert links == {text_id: f"char:0-{len(statement)}",
                         audio_id: f"char:0-{len(statement)};time:1.25-4.50"}
        assert db.search_memories("willow lantern workspace") == []
        assert db.set_memory_status(memory_id, "approved")
        assert db.search_memories("willow lantern workspace")[0][0] == memory_id
        assert db.conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert_no_plaintext()
    finally:
        db.close()

    db = Database(data_dir)
    try:
        assert db.search_memories("willow lantern workspace")[0][0] == memory_id
        assert db.delete_document(audio_id)
        assert db.get_document(audio_id) is None
        assert db.get_document_segments(audio_id) == []
        assert {row[0] for row in db.get_memory_sources(memory_id)} == {text_id}
        assert db.search_memories("willow lantern workspace")[0][0] == memory_id
        assert db.delete_document(text_id)
        assert db.get_document(text_id) is None
        assert db.get_memory_sources(memory_id) == []
        assert db.get_memory(memory_id)["status"] == "deleted"
        assert db.search_memories("willow lantern workspace") == []
        assert db.conn.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        db.close()
    db = Database(data_dir)
    try:
        assert db.documents() == []
        assert db.search_memories("willow lantern workspace") == []
    finally:
        db.close()
    assert_no_plaintext()
    assert statement not in caplog.text
    assert text_file.read_text(encoding="utf-8") == statement
    assert audio_file.read_bytes() == raw_audio
