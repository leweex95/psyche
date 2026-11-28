import os
import shutil
import sqlite3
import sys

import pytest

from psyche.storage.database import Database
from psyche.storage.encryption import sqlcipher_module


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
