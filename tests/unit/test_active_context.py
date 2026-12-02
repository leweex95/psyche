import sqlite3
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from psyche import cli
from psyche.conversation.orchestrator import ConversationOrchestrator, _estimate_tokens
from psyche.storage import database as database_module
from psyche.storage.database import Database


def _open_synthetic_database(tmp_path, monkeypatch):
    # Synthetic SQLite lifecycle tests do not establish SQLCipher/DPAPI behavior.
    monkeypatch.setattr(database_module, "sqlcipher_module", lambda: sqlite3)
    monkeypatch.setattr(database_module, "load_or_create_key", lambda _path: b"k" * 32)
    return Database(tmp_path)


def test_explicit_active_context_is_source_linked_auditable_and_restart_safe(tmp_path, monkeypatch):
    db = _open_synthetic_database(tmp_path, monkeypatch)
    session_id = db.create_session()
    message_id = db.add_message(session_id, "user", "I want to practice a synthetic pause exercise.")
    item_id = db.create_active_context("exercise", "Practice a pause before replying.", message_id)

    item = db.list_active_context()[0]
    assert item["id"] == item_id
    assert item["status"] == "active"
    assert item["sources"] == [{
        "source_type": "session_message", "source_id": message_id, "source_span": "message",
    }]
    assert db.update_active_context(item_id, "Practice a brief pause before replying.")
    assert db.list_active_context()[0]["content"] == "Practice a brief pause before replying."
    assert db.list_active_context()[0]["last_confirmed_at"] >= item["last_confirmed_at"]
    assert db.conn.execute(
        "SELECT operation, previous_content, proposed_content FROM active_context_events "
        "WHERE context_id=? ORDER BY rowid", (item_id,),
    ).fetchall() == [
        ("ADD", None, "Practice a pause before replying."),
        ("UPDATE", "Practice a pause before replying.", "Practice a brief pause before replying."),
    ]
    assert db.set_active_context_status(item_id, "completed")
    assert db.list_active_context() == []
    assert db.list_active_context(include_inactive=True)[0]["status"] == "completed"
    db.close()

    db = Database(tmp_path)
    assert db.list_active_context(include_inactive=True)[0]["content"] == "Practice a brief pause before replying."
    assert db.conn.execute("SELECT version FROM schema_version").fetchone()[0] == 15
    db.close()


def test_deleting_only_supporting_message_purges_context_and_its_derivatives(tmp_path, monkeypatch):
    db = _open_synthetic_database(tmp_path, monkeypatch)
    session_id = db.create_session()
    message_id = db.add_message(session_id, "user", "A synthetic ongoing concern.")
    context_id = db.create_active_context("ongoing_concern", "Revisit the synthetic concern.", message_id)
    assert db.delete_source(message_id, {"session_message"})
    assert db.list_active_context(include_inactive=True) == []
    assert db.conn.execute(
        "SELECT COUNT(*) FROM active_context_events WHERE context_id=?", (context_id,),
    ).fetchone()[0] == 0
    db.close()

    db = Database(tmp_path)
    assert db.list_active_context(include_inactive=True) == []
    db.close()


def test_correction_replaces_current_source_and_deleted_correction_cannot_reappear(tmp_path, monkeypatch):
    db = _open_synthetic_database(tmp_path, monkeypatch)
    session_id = db.create_session()
    original = db.add_message(session_id, "user", "Original synthetic goal.")
    corrected = db.add_message(session_id, "user", "Corrected synthetic goal.")
    context_id = db.create_active_context("goal", "Original synthetic goal.", original)
    assert db.update_active_context(context_id, "Corrected synthetic goal.", corrected)
    assert [source["source_id"] for source in db.list_active_context()[0]["sources"]] == [corrected]

    assert db.delete_source(corrected, {"session_message"})
    assert db.list_active_context(include_inactive=True) == []
    assert db.conn.execute(
        "SELECT COUNT(*) FROM active_context_events WHERE context_id=?", (context_id,),
    ).fetchone()[0] == 0
    db.close()


def test_schema_three_store_gains_active_context_tables(tmp_path, monkeypatch):
    db = _open_synthetic_database(tmp_path, monkeypatch)
    db.conn.execute("DROP TABLE active_context_events")
    db.conn.execute("DROP TABLE active_context_sources")
    db.conn.execute("DROP TABLE active_context")
    db.conn.execute("UPDATE schema_version SET version=3")
    db.conn.commit()
    db.close()

    db = Database(tmp_path)
    assert db.conn.execute("SELECT version FROM schema_version").fetchone()[0] == 15
    assert {row[0] for row in db.conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'active_context%'"
    )} == {"active_context", "active_context_sources", "active_context_events"}
    db.close()


def test_active_context_status_migration_preserves_existing_sources_and_events(tmp_path, monkeypatch):
    db = _open_synthetic_database(tmp_path, monkeypatch)
    session_id = db.create_session()
    source_id = db.add_message(session_id, "user", "Synthetic migration source.")
    context_id = db.create_active_context("goal", "Preserve synthetic context.", source_id)
    source_rows = db.conn.execute(
        "SELECT context_id, source_type, source_id, source_span, message_id "
        "FROM active_context_sources WHERE context_id=?", (context_id,),
    ).fetchall()
    event_rows = db.conn.execute(
        "SELECT operation, previous_content, proposed_content, source_type, source_id, message_id "
        "FROM active_context_events WHERE context_id=? ORDER BY rowid", (context_id,),
    ).fetchall()
    # Recreate the v14 constraint so this exercises the actual forward migration,
    # not only a same-schema restart with a lower version marker.
    db.conn.execute("PRAGMA foreign_keys=OFF")
    db.conn.execute("BEGIN IMMEDIATE")
    db.conn.execute("""
        CREATE TABLE active_context_v14 (
          id TEXT PRIMARY KEY, category TEXT NOT NULL, content TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'active'
            CHECK(status IN ('active','completed','dismissed')),
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
          last_confirmed_at TEXT NOT NULL
        )
    """)
    db.conn.execute(
        "INSERT INTO active_context_v14 SELECT id, category, content, status, "
        "created_at, updated_at, last_confirmed_at FROM active_context"
    )
    db.conn.execute("DROP TABLE active_context")
    db.conn.execute("ALTER TABLE active_context_v14 RENAME TO active_context")
    db.conn.execute(
        "CREATE INDEX active_context_status_idx ON active_context(status, updated_at)"
    )
    db.conn.execute("UPDATE schema_version SET version=14")
    db.conn.commit()
    db.conn.execute("PRAGMA foreign_keys=ON")
    db.close()

    db = Database(tmp_path)
    assert db.conn.execute("SELECT version FROM schema_version").fetchone()[0] == 15
    assert db.conn.execute(
        "SELECT id, category, content, status FROM active_context WHERE id=?", (context_id,),
    ).fetchone() == (context_id, "goal", "Preserve synthetic context.", "active")
    assert db.conn.execute(
        "SELECT context_id, source_type, source_id, source_span, message_id "
        "FROM active_context_sources WHERE context_id=?", (context_id,),
    ).fetchall() == source_rows
    assert db.conn.execute(
        "SELECT operation, previous_content, proposed_content, source_type, source_id, message_id "
        "FROM active_context_events WHERE context_id=? ORDER BY rowid", (context_id,),
    ).fetchall() == event_rows
    assert db.conn.execute("PRAGMA foreign_key_check").fetchall() == []
    db.close()


def test_every_supported_active_context_status_round_trips(tmp_path, monkeypatch):
    db = _open_synthetic_database(tmp_path, monkeypatch)
    supported = sorted(db.ACTIVE_CONTEXT_STATUSES)
    context_ids = {
        status: db.create_active_context("goal", f"Synthetic {status} status.")
        for status in supported
    }
    for status, context_id in context_ids.items():
        assert db.set_active_context_status(context_id, status)
    db.close()

    db = Database(tmp_path)
    persisted = {
        item["id"]: item["status"] for item in db.list_active_context(include_inactive=True)
    }
    assert {persisted[item_id] for item_id in context_ids.values()} == set(supported)
    db.close()


def test_active_context_is_available_to_a_different_session_after_restart(tmp_path, monkeypatch):
    db = _open_synthetic_database(tmp_path, monkeypatch)
    first_session = db.create_session()
    source_message = db.add_message(first_session, "user", "A synthetic cross-session goal.")
    context_id = db.create_active_context("goal", "Continue the synthetic cross-session goal.", source_message)
    db.close()

    db = Database(tmp_path)
    second_session = db.create_session()
    config = SimpleNamespace(
        safety=SimpleNamespace(enabled=True),
        llm=SimpleNamespace(temperature=.5, max_output_tokens=100),
        retrieval=SimpleNamespace(weights=None, max_memories=12),
        context=SimpleNamespace(
            active_context_tokens=300, profile_tokens=0, retrieved_memories_tokens=0,
            recent_conversation_tokens=100, max_recent_messages=20,
            safety_instructions_tokens=1200, methodology_tokens=700,
        ),
    )
    messages = ConversationOrchestrator(db, object(), config)._conversation_messages(
        second_session, "A synthetic continuity question.",
    )
    content = "\n".join(message.content for message in messages)
    assert context_id in content
    assert "Continue the synthetic cross-session goal." in content
    assert f"source=session_message:{source_message}" in content
    db.close()


def test_active_context_only_appears_when_active_and_fits_its_own_budget():
    class ContextDB:
        def get_messages(self, _session_id):
            return []

        def list_sessions(self):
            return [("session", "supportive")]

        def list_active_context(self):
            return [{
                "id": "context-1", "category": "goal", "content": "Revisit the synthetic goal.",
                "last_confirmed_at": "2026-11-28T00:00:00+00:00",
                "sources": [{"source_type": "user_direct", "source_id": "source-1"}],
            }]

    config = SimpleNamespace(
        safety=SimpleNamespace(enabled=True),
        llm=SimpleNamespace(temperature=.5, max_output_tokens=100),
        retrieval=SimpleNamespace(weights=None, max_memories=12),
        context=SimpleNamespace(
            max_recent_messages=20, recent_conversation_tokens=100,
            profile_tokens=0, retrieved_memories_tokens=0, active_context_tokens=120,
            safety_instructions_tokens=1200, methodology_tokens=700,
        ),
    )
    messages = ConversationOrchestrator(ContextDB(), object(), config)._conversation_messages(
        "session", "synthetic current turn",
    )
    evidence = messages[1].content
    assert "User-curated active context" in evidence
    assert "context-1" in evidence
    assert "last-confirmed=2026-11-28" in evidence
    assert "source=user_direct:source-1" in evidence
    assert "Revisit the synthetic goal." in evidence
    active_section = "User-curated active context" + evidence.split(
        "User-curated active context", 1
    )[1]
    assert _estimate_tokens(active_section) <= 120


def test_active_context_budget_zero_excludes_context():
    class ContextDB:
        def get_messages(self, _session_id):
            return []

        def list_sessions(self):
            return [("session", "auto")]

        def list_active_context(self):
            return [{"id": "budget-zero-context-123", "category": "goal",
                     "content": "SYNTHETIC-ACTIVE-CONTEXT-MUST-NOT-APPEAR",
                     "last_confirmed_at": "now", "sources": []}]

    config = SimpleNamespace(
        safety=SimpleNamespace(enabled=True),
        llm=SimpleNamespace(temperature=.5, max_output_tokens=100),
        retrieval=SimpleNamespace(weights=None, max_memories=12),
        context=SimpleNamespace(active_context_tokens=0, profile_tokens=0, retrieved_memories_tokens=0,
                                recent_conversation_tokens=100, max_recent_messages=20,
                                 safety_instructions_tokens=1200, methodology_tokens=700),
    )
    messages = ConversationOrchestrator(ContextDB(), object(), config)._conversation_messages("session", "turn")
    assert "SYNTHETIC-ACTIVE-CONTEXT-MUST-NOT-APPEAR" not in "\n".join(
        message.content for message in messages
    )


def test_active_context_rejects_invalid_categories_and_non_user_evidence(tmp_path, monkeypatch):
    db = _open_synthetic_database(tmp_path, monkeypatch)
    session_id = db.create_session()
    assistant_message = db.add_message(session_id, "assistant", "Synthetic assistant content.")
    with pytest.raises(ValueError, match="category"):
        db.create_active_context("diagnosis", "A synthetic entry.")
    with pytest.raises(ValueError, match="user message"):
        db.create_active_context("goal", "A synthetic goal.", assistant_message)
    with pytest.raises(ValueError, match="1–2000"):
        db.create_active_context("goal", "   ")
    db.close()


def test_context_cli_add_and_list_are_explicit_user_actions(monkeypatch):
    class FakeDatabase:
        def __init__(self):
            self.items = []

        def create_active_context(self, category, content, source_message_id=None):
            self.items.append({"id": "synthetic-id", "category": category, "content": content,
                               "status": "active", "last_confirmed_at": "now",
                               "sources": [{"source_type": "user_direct", "source_id": "synthetic-id"}]})
            return "synthetic-id"

        def list_active_context(self, include_inactive=False):
            return list(self.items)

        def close(self):
            pass

    db = FakeDatabase()
    monkeypatch.setattr(cli, "services", lambda: (None, db))
    runner = CliRunner()
    added = runner.invoke(cli.app, ["memory", "context", "add", "goal", "Review a synthetic goal."])
    listed = runner.invoke(cli.app, ["memory", "context", "list"])
    assert added.exit_code == 0, added.output
    assert listed.exit_code == 0, listed.output
    assert "synthetic-id" in listed.output
    assert "Review a synthetic goal." in listed.output
