import json
import sqlite3

from typer.testing import CliRunner

from psyche import cli
from psyche.storage import database as database_module
from psyche.storage.database import Database


def _open_synthetic_database(tmp_path, monkeypatch):
    # Exercise schema and lifecycle behavior with synthetic text only. This SQLite
    # stand-in is not evidence for SQLCipher encryption or Windows DPAPI behavior.
    monkeypatch.setattr(database_module, "sqlcipher_module", lambda: sqlite3)
    monkeypatch.setattr(database_module, "load_or_create_key", lambda _path: b"k" * 32)
    return Database(tmp_path)


def test_session_recap_is_extractively_linked_and_survives_restart(tmp_path, monkeypatch):
    db = _open_synthetic_database(tmp_path, monkeypatch)
    session_id = db.create_session()
    messages = [
        ("user", "I felt nervous before the synthetic team meeting."),
        ("assistant", "A speculative assistant interpretation that must not enter the recap."),
        ("user", "I noticed that I had a choice to ask for clarification."),
        ("user", "I decided to ask for clarification next time."),
        ("user", "A long synthetic note. " * 20),
        ("user", "I want to revisit how the next meeting goes."),
    ]
    message_ids = [db.add_message(session_id, role, content) for role, content in messages]

    db.end_session(session_id)
    recap = db.get_session_summary(session_id)
    assert recap is not None
    assert "derived verbatim user excerpts; not interpretation" in recap["content"]
    assert "speculative assistant interpretation" not in recap["content"]
    assert len(recap["sources"]) == Database.SESSION_SUMMARY_MAX_EXCERPTS

    records = {row["id"]: row for row in db.get_message_records(session_id)}
    for source in recap["sources"]:
        message = records[source["message_id"]]
        assert message["role"] == "user"
        assert source["start_char"] >= 0
        assert source["end_char"] <= len(message["content"])
        assert source["end_char"] > source["start_char"]
        excerpt = message["content"][source["start_char"] : source["end_char"]]
        assert json.dumps(excerpt, ensure_ascii=False) in recap["content"]

    long_source = next(item for item in recap["sources"] if item["message_id"] == message_ids[4])
    assert long_source["end_char"] - long_source["start_char"] == Database.SESSION_SUMMARY_EXCERPT_CHARS
    assert "[excerpt truncated]" in recap["content"]
    assert "I want to revisit how the next meeting goes." in recap["content"]

    db.close()
    db = Database(tmp_path)
    persisted = db.get_session_summary(session_id)
    assert persisted == recap
    assert next(row[4] for row in db.list_sessions() if row[0] == session_id) == "completed"
    assert db.conn.execute("SELECT version FROM schema_version").fetchone()[0] == 14
    db.close()


def test_deleting_a_supporting_message_invalidates_the_whole_recap(tmp_path, monkeypatch):
    db = _open_synthetic_database(tmp_path, monkeypatch)
    session_id = db.create_session()
    source_id = db.add_message(session_id, "user", "A synthetic user-reported concern for recap testing.")
    db.add_message(session_id, "assistant", "A synthetic response.")
    remaining_source = db.add_message(session_id, "user", "A second synthetic user-reported observation.")
    db.end_session(session_id)
    assert db.get_session_summary(session_id) is not None

    assert db.delete_source(source_id, {"session_message"})
    assert db.get_session_summary(session_id) is None
    assert [row["role"] for row in db.get_message_records(session_id)] == ["assistant", "user"]
    assert db.conn.execute(
        "SELECT COUNT(*) FROM session_summary_sources WHERE session_id=?", (session_id,),
    ).fetchone()[0] == 0
    db.close()

    db = Database(tmp_path)
    assert db.get_session_summary(session_id) is None
    db.end_session(session_id)
    rebuilt = db.get_session_summary(session_id)
    assert rebuilt is not None
    assert [source["message_id"] for source in rebuilt["sources"]] == [remaining_source]
    assert source_id not in rebuilt["content"]
    db.close()


def test_completed_session_without_user_evidence_has_no_recap(tmp_path, monkeypatch):
    db = _open_synthetic_database(tmp_path, monkeypatch)
    session_id = db.create_session()
    db.add_message(session_id, "assistant", "A synthetic assistant-only message.")
    db.end_session(session_id)
    assert db.get_session_summary(session_id) is None
    db.close()


def test_existing_version_two_store_gains_summary_dependencies(tmp_path, monkeypatch):
    db = _open_synthetic_database(tmp_path, monkeypatch)
    db.conn.execute("DROP TABLE session_summary_sources")
    db.conn.execute("UPDATE schema_version SET version=2")
    db.conn.commit()
    db.close()

    db = Database(tmp_path)
    assert db.conn.execute("SELECT version FROM schema_version").fetchone()[0] == 14
    assert db.conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='session_summary_sources'",
    ).fetchone() == ("session_summary_sources",)
    db.close()


def test_session_show_displays_derived_recap_separately_from_transcript(monkeypatch):
    class FakeDatabase:
        def session_exists(self, session_id):
            return session_id == "synthetic-session"

        def get_session_summary(self, _session_id):
            return {
                "content": "Extractive session recap (derived; not interpretation):\n- synthetic excerpt",
                "sources": [],
            }

        def get_message_records(self, _session_id):
            return [{"role": "user", "content": "A synthetic transcript.",
                     "delivery_status": "delivered"}]

        def close(self):
            pass

    monkeypatch.setattr(cli, "services", lambda: (None, FakeDatabase()))
    result = CliRunner().invoke(cli.app, ["sessions", "show", "synthetic-session"])

    assert result.exit_code == 0, result.output
    assert "Evidence-linked extractive recap" in result.output
    assert result.output.index("not interpretation") < result.output.index("user:")
    assert "A synthetic transcript." in result.output
