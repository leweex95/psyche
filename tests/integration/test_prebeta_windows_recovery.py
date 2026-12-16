"""Actual DPAPI/SQLCipher and process interruption; no owner data or providers."""
from pathlib import Path
import shutil
import subprocess
import sys
import time

import pytest

from psyche.storage.database import Database
from psyche.remote_crypto import ReplayGuard, BridgeError
from scripts.prebeta_recovery import synthetic_backup_roundtrip, validate_closed_store

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Real Windows DPAPI/SQLCipher required")


def test_encrypted_backup_recovery_wrong_key_and_corruption(tmp_path):
    assert synthetic_backup_roundtrip(tmp_path)["restored_messages"] == 2
    from scripts.prebeta_leak_scan import scan
    assert scan(tmp_path, ["synthetic-backup-recovery-marker-4d3bf"])["passed"]
    wrong = tmp_path / "wrong"
    db = Database(wrong)
    db.close()
    shutil.copyfile(tmp_path / "backup/psyche.db", wrong / "psyche.db")
    with pytest.raises(Exception):
        validate_closed_store(wrong)
    broken = tmp_path / "broken"
    shutil.copytree(tmp_path / "backup", broken)
    with (broken / "psyche.db").open("r+b") as f:
        f.write(b"\x00" * 4096)
    with pytest.raises(Exception):
        validate_closed_store(broken)


def test_process_death_during_storage_transaction_and_committed_delivery(tmp_path):
    db = Database(tmp_path)
    sid = db.create_session()
    db.add_message(sid, "user", "Synthetic completed input")
    db.close()
    program = (
        "import os,sys; from pathlib import Path; from psyche.storage.database import Database; "
        "db=Database(Path(sys.argv[1])); "
        "db.add_message(sys.argv[2],'assistant','Synthetic committed reply'); "
        "db.conn.execute('BEGIN IMMEDIATE'); "
        "db.conn.execute('UPDATE messages SET content=? WHERE session_id=?',('uncommitted',sys.argv[2])); "
        "os._exit(17)"
    )
    child = subprocess.run([sys.executable, "-c", program, str(tmp_path), sid], timeout=25)
    assert child.returncode == 17
    db = Database(tmp_path)
    try:
        assert [x["content"] for x in db.get_message_records(sid)] == ["Synthetic completed input", "Synthetic committed reply"]
        assert db.conn.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        db.close()


def test_process_death_during_atomic_extraction_write(tmp_path):
    db = Database(tmp_path)
    sid = db.create_session()
    mid = db.add_message(sid, "user", "Synthetic source")
    job = db.create_extraction_job("session_message", mid, "synthetic-fingerprint", [(0, 16)])
    db.mark_extraction_job_running(job)
    db.mark_extraction_chunk_running(job, 0)
    db.close()
    program = (
        "import os,sys; from pathlib import Path; from psyche.storage.database import Database; "
        "db=Database(Path(sys.argv[1])); db.conn.execute('BEGIN IMMEDIATE'); "
        "db.conn.execute(\"UPDATE extraction_job_chunks SET status='completed' WHERE job_id=?\",(sys.argv[2],)); "
        "os._exit(17)"
    )
    child = subprocess.run([sys.executable, "-c", program, str(tmp_path), job], timeout=25)
    assert child.returncode == 17
    db = Database(tmp_path)
    try:
        assert db.get_extraction_chunks(job)[0]["status"] == "running"
        assert db.get_extraction_job(job)["completed_chunks"] == 0
        db.recover_abandoned_extraction_jobs()
        assert db.get_extraction_chunks(job)[0]["status"] == "permanent_failed"
        assert db.get_extraction_job(job)["status"] == "permanent_failed"
        assert db.get_extraction_job(job)["completed_chunks"] == 0
    finally:
        db.close()
    # Local rollback and terminal quarantine are NOT proof an external model call never occurred.


def test_process_death_after_durable_remote_claim_cannot_replay(tmp_path):
    path = tmp_path / "replay.dpapi"
    ident = "a" * 43
    expires = int(time.time() * 1000) + 60_000
    program = ("import os,sys; from pathlib import Path; from psyche.remote_crypto import ReplayGuard; "
               "ReplayGuard(Path(sys.argv[1])).claim(sys.argv[2],int(sys.argv[3])); os._exit(17)")
    child = subprocess.run([sys.executable, "-c", program, str(path), ident, str(expires)], timeout=25)
    assert child.returncode == 17
    with pytest.raises(BridgeError):
        ReplayGuard(path).claim(ident, expires)


def test_future_schema_rejected_without_downgrade(tmp_path):
    db = Database(tmp_path)
    db.conn.execute("UPDATE schema_version SET version=999")
    db.conn.commit()
    db.close()
    with pytest.raises(ValueError, match="Unsupported database schema"):
        Database(tmp_path)
    from psyche.storage.encryption import load_or_create_key, sqlcipher_module
    key = load_or_create_key(Path(tmp_path) / "database.dpapi")
    conn = sqlcipher_module().connect(str(Path(tmp_path) / "psyche.db"))
    try:
        conn.execute(f"PRAGMA key = \"x'{key.hex()}'\"")
        assert conn.execute("SELECT version FROM schema_version").fetchall() == [(999,)]
    finally:
        conn.close()



def test_encrypted_repeated_sessions_and_restart_profile(tmp_path):
    from scripts.prebeta_recovery import synthetic_session_stability

    result = synthetic_session_stability(tmp_path, cycles=3)
    assert result["passed"] and result["completed_turns"] == result["deleted_sources"] == 6
    assert result["reopens"] == 3 and result["provider_calls"] == 0
    assert result["fixture_calls"] == {"safety": 6, "generation": 6}
    assert result["latency"]["paired_turns"]["samples"] == 3
    assert not result["owner_acceptance_verified"]
