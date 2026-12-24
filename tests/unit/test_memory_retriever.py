import pytest
from datetime import datetime, timedelta, timezone
import sqlite3
from types import SimpleNamespace

from psyche.conversation.orchestrator import ConversationOrchestrator
from psyche.memory.retriever import DEFAULT_WEIGHTS, rank_memories
from psyche.storage import database as database_module
from psyche.storage.database import Database


def memory(memory_id, *, category="goal", statement="work goals", epistemic="user_reported",
           importance=3, confidence=1.0, created_at=None, sources=1, bm25=-0.1):
    return (
        memory_id, category, statement, epistemic, importance, confidence,
        "approved", "source", (created_at or datetime.now(timezone.utc)).isoformat(),
        sources, bm25,
    )


def test_weighted_rank_prefers_relevant_supported_memories_and_preserves_critical_override():
    now = datetime.now(timezone.utc)
    rows = [
        memory("unrelated-critical", category="relationship_pattern", statement="team conflict",
               importance=5, created_at=now, bm25=-0.3),
        memory("relevant", statement="work goals and next steps", importance=3,
               epistemic="user_confirmed", created_at=now - timedelta(days=30), bm25=-0.1),
        memory("critical-relevant", statement="work goals and deadlines", importance=5,
               created_at=now, bm25=-0.2),
    ]

    ranked = rank_memories(rows, "work goals", methodology="cbt", now=now)

    assert [row[0] for row in ranked] == ["critical-relevant", "relevant", "unrelated-critical"]
    assert len(ranked[0]) == 8


def test_ranking_weights_are_configurable():
    rows = [
        memory("relevant-low", statement="goal work", importance=1),
        memory("relevant-high", statement="goal work", importance=5),
    ]
    weights = {**DEFAULT_WEIGHTS, "importance": 1.0, "relevance": 0.0,
               "evidence": 0.0, "recency": 0.0, "context": 0.0}

    ranked = rank_memories(rows, "goal work", weights=weights)

    assert [row[0] for row in ranked] == ["relevant-high", "relevant-low"]


def test_graph_retrieval_is_opt_in_bounded_reviewed_typed_and_provenance_linked(
    tmp_path, monkeypatch,
):
    monkeypatch.setattr(database_module, "sqlcipher_module", lambda: sqlite3)
    monkeypatch.setattr(database_module, "load_or_create_key", lambda _path: b"k" * 32)
    db = Database(tmp_path)
    source_a = db.import_document("a.md", "Synthetic seed evidence.", "graph-source-a")
    source_b = db.import_document("b.md", "Synthetic linked evidence.", "graph-source-b")
    seed = db.add_memory(
        "Synthetic grounding routine for difficult meetings.", "coping_strategy",
        source_a, status="approved",
    )
    neighbor = db.add_memory(
        "Synthetic preparation routine before team discussions.", "behavior",
        source_b, status="approved",
    )
    second_neighbor = db.add_memory(
        "Synthetic planning routine before team discussions.", "behavior",
        source_b, status="approved",
    )
    pending_neighbor = db.add_memory(
        "Synthetic pending preparation routine.", "behavior",
        source_b, status="pending",
    )
    relation_id = db.propose_memory_relation(
        seed, neighbor, "SUPPORTS", evidence_refs=[source_a], claimant="user",
    )
    assert relation_id
    second_relation_id = db.propose_memory_relation(
        seed, second_neighbor, "RELATED_TO", evidence_refs=[source_b], claimant="user",
    )
    duplicate_neighbor_relation_id = db.propose_memory_relation(
        seed, neighbor, "RELATED_TO", evidence_refs=[source_a], claimant="user",
    )
    no_evidence_relation_id = db.propose_memory_relation(
        seed, second_neighbor, "CONTRADICTS", evidence_refs=[], claimant="user",
    )
    ineligible_relation_id = db.propose_memory_relation(
        seed, pending_neighbor, "SUPPORTS", evidence_refs=[source_a], claimant="user",
    )
    assert (second_relation_id and duplicate_neighbor_relation_id
            and no_evidence_relation_id and ineligible_relation_id)
    assert db.propose_memory_relation(
        seed, neighbor, "MAKES_DIAGNOSIS", evidence_refs=[source_a], claimant="user",
    ) is None

    assert [row[0] for row in db.search_memories(
        "grounding difficult meetings", semantic=False, limit=2,
    )] == [seed]
    assert db.review_memory_relation(relation_id, True)
    assert db.review_memory_relation(second_relation_id, True)
    assert db.review_memory_relation(duplicate_neighbor_relation_id, True)
    assert db.review_memory_relation(no_evidence_relation_id, True)
    assert db.review_memory_relation(ineligible_relation_id, True)

    expanded = db.search_memories(
        "grounding difficult meetings", semantic=False, limit=2, graph_neighbors=1,
    )
    assert len(expanded) == 2  # one seed plus the configured maximum of one neighbor
    assert expanded[0][0] == seed
    assert expanded[1][0] in {neighbor, second_neighbor}
    assert expanded[1][8]["relation_id"] in {relation_id, second_relation_id}
    assert expanded[1][8]["relation_type"] in {"SUPPORTS", "RELATED_TO"}
    assert expanded[1][8]["evidence_sources"] in ([source_a], [source_b])
    assert pending_neighbor not in {row[0] for row in expanded}
    expanded_with_slack = db.search_memories(
        "grounding difficult meetings", semantic=False, limit=5, graph_neighbors=5,
    )
    expanded_ids = [row[0] for row in expanded_with_slack]
    assert expanded_ids[0] == seed
    assert len(expanded_ids) == len(set(expanded_ids))
    assert set(expanded_ids) == {seed, neighbor, second_neighbor}
    assert db.invalidate_memory_relations_for_source(source_a) == 3
    after_invalidation = db.search_memories(
        "grounding difficult meetings", semantic=False, limit=5, graph_neighbors=5,
    )
    assert [row[0] for row in after_invalidation] == [seed, second_neighbor]
    assert len(after_invalidation) == 2  # unused neighbor capacity is intentional
    assert db.search_memories(
        "grounding difficult meetings", semantic=False, limit=2, graph_neighbors=20,
    )[0][0] == seed
    assert len(db.search_memories(
        "grounding difficult meetings", semantic=False, limit=2, graph_neighbors=20,
    )) <= 2
    db.close()


def test_quarantined_claim_is_absent_from_retrieval_and_assembled_prompt(tmp_path, monkeypatch):
    monkeypatch.setattr(database_module, "sqlcipher_module", lambda: sqlite3)
    monkeypatch.setattr(database_module, "load_or_create_key", lambda _path: b"k" * 32)
    db = Database(tmp_path)
    session_id = db.create_session()
    source_id = db.import_document(
        "quarantine.md", "Synthetic quarantined source.", "quarantine-memory-source",
    )
    quarantined = db.add_memory(
        "Never expose quarantine_marker synthetic claim.", "belief", source_id,
        status="pending",
    )
    assert db.set_memory_status(quarantined, "quarantined")
    assert db.search_memories("synthetic claim", semantic=False) == []

    config = SimpleNamespace(
        safety=SimpleNamespace(enabled=False),
        retrieval=SimpleNamespace(
            weights=None, max_memories=12, semantic_enabled=False, graph_neighbors=0,
        ),
        context=SimpleNamespace(
            max_recent_messages=10, recent_conversation_tokens=300,
            profile_tokens=300, retrieved_memories_tokens=300,
            active_context_tokens=200, exploration_tokens=200,
            safety_instructions_tokens=1200, methodology_tokens=700,
        ),
    )
    orchestrator = ConversationOrchestrator(db, object(), config)
    messages = orchestrator._conversation_messages(session_id, "quarantine_marker")
    assembled = "\n".join(message.content for message in messages)
    assert "quarantine_marker" in messages[-1].content
    assert "Never expose quarantine_marker synthetic claim" not in assembled
    assert "memory=" not in assembled
    assert db.set_memory_status(quarantined, "approved")
    assert db.search_memories("synthetic claim", semantic=False)[0][0] == quarantined
    db.close()


def test_character_relevance_is_opt_in_and_handles_inflections():
    from psyche.memory.retriever import rank_memories

    def row(id_, statement):
        return (id_, "personal_history", statement, "user_confirmed", 3, 0.9,
                "approved", id_, "2025-01-01T00:00:00+00:00", 1, 0.0)

    rows = [row("other", "Teljesen más téma"), row("related", "Költöztem gyerekkoromban")]
    assert rank_memories(rows, "költöztünk")[0][0] == "other"
    assert rank_memories(rows, "költöztünk", relevance_strategy="token_char")[0][0] == "related"
    with pytest.raises(ValueError, match="Unknown memory relevance strategy"):
        rank_memories(rows, "query", relevance_strategy="unknown")
