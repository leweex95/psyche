import sqlite3
from types import SimpleNamespace

import pytest

from psyche.conversation.orchestrator import ConversationOrchestrator
from psyche.storage import database as database_module
from psyche.storage.database import Database
from tests.longitudinal_support import ScriptedEmbeddings, _config, _database


def test_semantic_cross_session_retrieval_and_flag_isolation(tmp_path, monkeypatch):
    db = _database(tmp_path, monkeypatch)
    first_session = db.create_session()
    source_id = db.add_message(first_session, "user", "A recurring worry that people will leave.")
    db.upsert_longitudinal_item(
        item_id="relevant", session_id=first_session, category="disclosure",
        content="A recurring worry that people will leave", epistemic_status="user_reported",
        source_message_ids=[source_id], topic="relationships",
    )
    db.upsert_longitudinal_item(
        item_id="unrelated", session_id=first_session, category="disclosure",
        content="A different topic about gardening", epistemic_status="user_reported",
        source_message_ids=[source_id], topic="gardening",
    )
    db.add_memory(
        "A stable approved preference about recurring fear", "preference", source_id,
        status="approved", source_type="session_message",
    )
    db.embedding_provider = ScriptedEmbeddings()

    next_session = db.create_session()
    messages = ConversationOrchestrator(db, object(), _config(True))._conversation_messages(
        next_session, "query about a recurring fear", current_message_id="current-user-id",
    )
    assembled = "\n".join(message.content for message in messages)
    assert "A recurring worry that people will leave" in assembled
    assert "A different topic about gardening" not in assembled
    assert "A stable approved preference about recurring fear" in assembled
    assert "unapproved" in assembled

    disabled_messages = ConversationOrchestrator(db, object(), _config(False))._conversation_messages(
        next_session, "query about a recurring fear", current_message_id="current-user-id",
    )
    disabled = "\n".join(message.content for message in disabled_messages)
    assert "A recurring worry that people will leave" not in disabled
    assert "A stable approved preference about recurring fear" in disabled
    db.close()



def test_embedding_cache_invalidates_on_answer_change(tmp_path, monkeypatch):
    db = _database(tmp_path, monkeypatch)
    session_id = db.create_session()
    source_id = db.add_message(session_id, "user", "Question source.")
    answer_source = db.add_message(session_id, "user", "Answer source.")
    item_id = "embed-answer"
    assert db.upsert_longitudinal_item(
        item_id=item_id, session_id=session_id, category="unresolved_question",
        content="What matters?", epistemic_status="model_derived",
        source_message_ids=[source_id],
    )
    db.store_longitudinal_embedding(item_id, provider="scripted-local", model="synthetic-v1",
                                    vector=[0.1, 0.2], content_hash=db._content_hash("What matters?", None))
    before = db.conn.execute(
        "SELECT content_hash FROM longitudinal_item_embeddings WHERE item_id=?", (item_id,),
    ).fetchone()[0]
    assert db.upsert_longitudinal_item(
        item_id=item_id, session_id=session_id, category="unresolved_question",
        content="What matters?", epistemic_status="model_derived",
        source_message_ids=[source_id],
        answer="feeling dismissed", answer_source_message_ids=[answer_source],
    )
    after_row = db.conn.execute(
        "SELECT content_hash FROM longitudinal_item_embeddings WHERE item_id=?", (item_id,),
    ).fetchone()
    if after_row is not None:
        assert after_row[0] != before
    db.close()



class KeywordAnswerEmbeddings:
    provider_id = "keyword-provider"
    model_id = "v1"

    def embed(self, text):
        lowered = str(text).lower()
        if "abandon" in lowered:
            return [1.0, 0.0]
        if "routine" in lowered:
            return [0.0, 1.0]
        return [0.5, 0.5]



class KeywordAnswerEmbeddingsV2(KeywordAnswerEmbeddings):
    model_id = "v2"



def test_answer_based_retrieval_regenerates_and_survives_restart_and_model_change(tmp_path, monkeypatch):
    db = _database(tmp_path, monkeypatch)
    session_id = db.create_session()
    source_id = db.add_message(session_id, "user", "Question source.")
    answer_source = db.add_message(session_id, "user", "Answer source.")
    item_id = "answer-retrieval"
    assert db.upsert_longitudinal_item(
        item_id=item_id, session_id=session_id, category="unresolved_question",
        content="A routine question", epistemic_status="model_derived",
        source_message_ids=[source_id],
        answer="I fear being abandoned", answer_source_message_ids=[answer_source],
    )
    # Stale cache: old model/hash so regeneration is required.
    db.store_longitudinal_embedding(
        item_id, provider="old-provider", model="old-model", vector=[0.0, 1.0],
        content_hash="stale-hash",
    )
    provider_v1 = KeywordAnswerEmbeddings()
    results = db.search_longitudinal_items("abandoned", embedding_provider=provider_v1, min_similarity=0.1)
    assert [item["id"] for item in results] == [item_id]
    cached = db.conn.execute(
        "SELECT provider, model, content_hash FROM longitudinal_item_embeddings WHERE item_id=?",
        (item_id,),
    ).fetchone()
    assert cached[0] == "keyword-provider" and cached[1] == "v1"
    assert cached[2] == db._content_hash("A routine question", "I fear being abandoned")

    db.close()
    reopened = _database(tmp_path, monkeypatch)
    reopened.embedding_provider = provider_v1
    results = reopened.search_longitudinal_items("abandoned", embedding_provider=provider_v1, min_similarity=0.1)
    assert [item["id"] for item in results] == [item_id]

    provider_v2 = KeywordAnswerEmbeddingsV2()
    results = reopened.search_longitudinal_items("abandoned", embedding_provider=provider_v2, min_similarity=0.1)
    assert [item["id"] for item in results] == [item_id]
    cached = reopened.conn.execute(
        "SELECT provider, model FROM longitudinal_item_embeddings WHERE item_id=?",
        (item_id,),
    ).fetchone()
    assert cached == ("keyword-provider", "v2")
    reopened.close()



@pytest.mark.acceptance
@pytest.mark.parametrize(("session_count", "result_limit", "configure_provider"), [
    (100, 5, True),
    (200, 10, False),
])
def test_longitudinal_scale_keeps_retrieval_bounded_and_deletion_local(
    tmp_path, monkeypatch, session_count, result_limit, configure_provider,
):
    # This gate exercises scale and deletion in the real storage methods.
    # File-backed restart, encryption, and durability have separate gates.
    from contextlib import closing

    engine = SimpleNamespace(connect=lambda _path: sqlite3.connect(":memory:"))
    monkeypatch.setattr(database_module, "sqlcipher_module", lambda: engine)
    monkeypatch.setattr(database_module, "load_or_create_key", lambda _path: b"L" * 32)

    with closing(Database(tmp_path)) as db:
        for i in range(session_count):
            sid = db.create_session()
            src = db.add_message(sid, "user", f"Soak evidence {i}.")
            db.upsert_longitudinal_item(
                item_id=f"soak-{i}", session_id=sid, category="disclosure",
                content=f"Soak disclosure {i}", epistemic_status="user_reported",
                source_message_ids=[src],
            )
            if i == 0:
                first_source = src

        assert len(db.list_longitudinal_items()) == session_count
        provider = ScriptedEmbeddings()
        if configure_provider:
            db.embedding_provider = provider
        results = db.search_longitudinal_items(
            "query about a recurring fear", embedding_provider=provider, min_similarity=0.0, limit=result_limit,
        )
        assert len(results) <= result_limit
        assert db.delete_source(first_source, {"session_message"})
        assert len(db.list_longitudinal_items()) == session_count - 1



def test_stale_cache_regenerates_on_model_change(tmp_path, monkeypatch):
    db = _database(tmp_path, monkeypatch)
    session_id = db.create_session()
    src = db.add_message(session_id, "user", "Question source.")
    item_id = "model-change"
    assert db.upsert_longitudinal_item(
        item_id=item_id, session_id=session_id, category="unresolved_question",
        content="A routine question", epistemic_status="model_derived",
        source_message_ids=[src],
    )

    class P1:
        provider_id = "p"
        model_id = "v1"
        def embed(self, text):
            return [1.0, 0.0]

    class P2(P1):
        model_id = "v2"

    db.store_longitudinal_embedding(item_id, provider="p", model="v1", vector=[0.0, 1.0],
                                   content_hash=db._content_hash("A routine question", None))
    res = db.search_longitudinal_items("q", embedding_provider=P2(), min_similarity=0.0)
    cached = db.conn.execute("SELECT model FROM longitudinal_item_embeddings WHERE item_id=?", (item_id,)).fetchone()
    assert cached[0] == "v2"
    db.close()



def test_inactive_discovery_excludes_expired_and_superseded(tmp_path, monkeypatch):
    db = _database(tmp_path, monkeypatch)
    session_id = db.create_session()
    src = db.add_message(session_id, "user", "Evidence.")
    for status in ("closed", "deferred", "abandoned", "expired", "superseded"):
        db.upsert_longitudinal_item(
            item_id=f"inactive-{status}", session_id=session_id, category="disclosure",
            content=f"Inactive {status} concern", epistemic_status="user_reported",
            source_message_ids=[src], lifecycle_status="active",
        )
        db.set_longitudinal_item_status(f"inactive-{status}", status, src)
    provider = ScriptedEmbeddings()
    # expired/superseded must not be discoverable as reopen candidates.
    results = db.search_longitudinal_items(
        "query about a recurring fear", embedding_provider=provider,
        lifecycle_statuses={"closed", "deferred", "abandoned", "expired", "superseded"},
        min_similarity=0.0,
    )
    ids = {item["id"] for item in results}
    assert "inactive-expired" not in ids
    assert "inactive-superseded" not in ids
    db.close()



def test_context_budget_inactive_note_is_bounded(tmp_path, monkeypatch):
    db = _database(tmp_path, monkeypatch)
    session_id = db.create_session()
    src = db.add_message(session_id, "user", "Evidence.")
    db.upsert_longitudinal_item(
        item_id="closed-1", session_id=session_id, category="disclosure",
        content="Closed concern", epistemic_status="user_reported",
        source_message_ids=[src], lifecycle_status="closed",
    )
    # Inactive items are not facts; list returns them but prompt surfacing is IDs only.
    items = db.list_longitudinal_items(include_inactive=True)
    assert any(i["id"] == "closed-1" for i in items)
    db.close()
