import sys
import json
import struct
from types import SimpleNamespace

import pytest

from psyche.storage.database import Database
from psyche.conversation.orchestrator import ConversationOrchestrator


@pytest.mark.skipif(sys.platform != "win32", reason="Encrypted storage requires Windows DPAPI")
def test_memory_review_correction_retrieval_and_deletion(tmp_path):
    db = Database(tmp_path)
    source = db.import_document("notes.md", "A private source", "unique-hash")
    memory_id = db.add_memory("I value creative work and close friendships.", "preference", source,
                              source_type="imported_document", source_span="char:0-44")
    assert len(db.list_memories("pending")) == 1
    assert db.count_memories("pending") == 1
    stored = next(row for row in db.list_memories() if row[0] == memory_id)
    assert stored[8:10] == ("imported_document", "char:0-44")
    assert db.set_memory_status(memory_id, "approved")
    assert db.search_memories("creative work")
    assert db.correct_memory(memory_id, "I value art and trusted friendships.")
    corrected_id = db.search_memories("trusted friendships")[0][0]
    assert corrected_id != memory_id
    assert next(row for row in db.list_memories() if row[0] == memory_id)[6] == "superseded"
    assert db.search_memories("trusted friendships")[0][2] == "I value art and trusted friendships."
    assert db.set_memory_status(corrected_id, "deleted")
    assert db.search_memories("trusted friendships") == []
    db.close()
    db = Database(tmp_path)
    assert db.search_memories("trusted friendships") == []
    assert next(row for row in db.list_memories() if row[0] == memory_id)[6] == "superseded"
    assert next(row for row in db.list_memories() if row[0] == corrected_id)[6] == "deleted"
    db.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Encrypted storage requires Windows DPAPI")
def test_turn_memory_candidates_are_pending_deduplicated_and_source_linked(tmp_path):
    db = Database(tmp_path)
    first = db.create_session()
    second = db.create_session()
    first_message = db.add_message(first, "user", "I often feel tense before team meetings and worry that I will be criticized.")
    second_message = db.add_message(second, "user", "I often feel tense before team meetings and worry that I will be criticized.")
    first_id = db.extract_explicit_user_candidate(
        first_message, "I often feel tense before team meetings and worry that I will be criticized."
    )
    second_id = db.extract_explicit_user_candidate(
        second_message, "I often feel tense before team meetings and worry that I will be criticized."
    )
    assert first_id == second_id
    candidate = next(row for row in db.list_memories() if row[0] == first_id)
    assert candidate[3] == "user_reported"
    assert candidate[6] == "pending"
    assert {source[0] for source in db.get_memory_sources(first_id)} == {first_message, second_message}
    deletion_request = db.add_message(
        first, "user", "Please delete the memory that I always avoid disagreement with every friend."
    )
    assert db.extract_explicit_user_candidate(
        deletion_request, "Please delete the memory that I always avoid disagreement with every friend."
    ) is None
    db.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Encrypted storage requires Windows DPAPI")
def test_auto_method_recommendation_state_survives_restart(tmp_path):
    from psyche.conversation.methodology import split_metadata

    db = Database(tmp_path)
    session_id = db.create_session("auto")
    source_message_id = db.add_message(
        session_id, "user", "Synthetic message backing method and exploration state.",
    )
    recommendation, visible = split_metadata(
        '<methodology>{"selected":"cbt","rationale":"A specific automatic thought.",'
        '"confidence":0.78,"needs_clarification":false,'
        '"objective":"I keep thinking one mistake proves I am incompetent."}</methodology>'
        "\nVisible reply."
    )
    assert recommendation is not None
    assert visible == "Visible reply."
    db.set_methodology_state(session_id, recommendation.objective, recommendation)
    db.set_exploration_state(session_id, {
        "topic": "synthetic work concern",
        "disclosures": [{"text": "Synthetic disclosure", "source_message_id": source_message_id}],
        "hypotheses": [{"text": "Synthetic hypothesis", "supporting_ids": [source_message_id]}],
    })
    db.close()

    db = Database(tmp_path)
    state = db.get_methodology_state(session_id)
    assert state["selected"] == "cbt"
    assert state["objective"] == "I keep thinking one mistake proves I am incompetent."
    assert state["rationale"] == "A specific automatic thought."
    assert state["confidence"] == recommendation.confidence
    assert state["needs_clarification"] is False
    assert db.get_exploration_state(session_id)["disclosures"][0]["source_message_id"] == source_message_id
    assert db.delete_source(source_message_id, {"session_message"})
    assert db.get_methodology_state(session_id) is None
    updated = db.get_exploration_state(session_id)
    assert updated["disclosures"] == []
    assert updated["hypotheses"] == []
    assert source_message_id not in str(updated)
    db.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Encrypted storage requires Windows DPAPI")
def test_explicit_active_context_persists_and_source_deletion_removes_it(tmp_path):
    db = Database(tmp_path)
    session_id = db.create_session()
    message_id = db.add_message(session_id, "user", "Synthetic goal for active-context storage testing.")
    context_id = db.create_active_context("goal", "Revisit the synthetic goal.", message_id)
    db.close()

    db = Database(tmp_path)
    item = db.list_active_context()[0]
    assert item["id"] == context_id
    assert item["sources"][0]["source_id"] == message_id
    correction_message_id = db.add_message(
        session_id, "user", "Corrected synthetic goal for active-context storage testing."
    )
    assert db.update_active_context(context_id, "Review the updated synthetic goal.", correction_message_id)
    assert db.list_active_context()[0]["content"] == "Review the updated synthetic goal."
    assert db.set_active_context_status(context_id, "completed")
    assert db.list_active_context() == []
    assert db.delete_source(correction_message_id, {"session_message"})
    assert db.list_active_context(include_inactive=True) == []
    db.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Encrypted storage requires Windows DPAPI")
def test_timestamped_audio_evidence_is_stored_and_deleted_with_its_source(tmp_path):
    db = Database(tmp_path)
    document_id = db.import_document("synthetic-audio-transcript", "A timed synthetic transcript.", "timed-audio-hash")
    db.add_document_segments(document_id, [
        {"start": 0.25, "end": 1.75, "text": "A timed synthetic transcript."},
    ])
    assert db.get_document_segments(document_id) == [(0, 0.25, 1.75, "A timed synthetic transcript.")]
    assert db.delete_document(document_id)
    assert db.get_document_segments(document_id) == []
    db.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Encrypted storage requires Windows DPAPI")
def test_source_deletion_preserves_independently_supported_memory_then_purges_derivatives(tmp_path):
    db = Database(tmp_path)
    statement = "Taking a quiet walk helps me recover after difficult workdays."
    first_source = db.import_document("first.md", "First independent note.", "first-source-hash")
    second_source = db.import_document("second.md", "Second independent note.", "second-source-hash")
    memory_id = db.add_memory(
        statement, "coping_behavior", first_source, status="approved",
        source_type="imported_document", source_span="char:0-24",
    )
    linked_id, added, linked = db.add_memory_with_provenance(
        statement, "coping_behavior", second_source, "imported_document", "char:0-25",
        status="approved",
    )
    assert (linked_id, added, linked) == (memory_id, False, True)

    profile = db.generate_memory_profile()
    assert profile["memory_ids"] == [memory_id]
    assert db.delete_document(first_source)
    assert db.get_document(first_source) is None
    assert {source[0] for source in db.get_memory_sources(memory_id)} == {second_source}
    active = next(row for row in db.list_memories() if row[0] == memory_id)
    assert active[6] == "approved"
    assert db.search_memories("quiet walk difficult workdays")[0][0] == memory_id

    assert db.delete_document(second_source)
    assert db.get_document(second_source) is None
    assert db.get_memory_sources(memory_id) == []
    assert next(row for row in db.list_memories() if row[0] == memory_id)[6] == "deleted"
    assert db.search_memories("quiet walk difficult workdays") == []
    assert db.get_current_memory_profile() is None
    stored_profiles = db.conn.execute("SELECT memory_ids FROM memory_profiles").fetchall()
    assert all(memory_id not in json.loads(row[0]) for row in stored_profiles)
    db.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Encrypted storage requires Windows DPAPI")
def test_source_deletion_invalidates_only_dependencies_that_cite_deleted_evidence(tmp_path):
    db = Database(tmp_path / "data")
    source_one = db.import_document("one.md", "Synthetic first evidence.", "r3-source-one")
    source_two = db.import_document("two.md", "Synthetic second evidence.", "r3-source-two")
    other_source = db.import_document("other.md", "Synthetic relation endpoint.", "r3-other")
    claim, _, _ = db.add_memory_with_provenance(
        "I pause before difficult conversations.", "behavior", source_one,
        "imported_document", "char:0-25", status="approved",
    )
    assert db.add_memory_source(claim, source_two, "imported_document", "char:0-26")
    other = db.add_memory(
        "I prefer a quiet workspace.", "preference", other_source, status="approved",
    )
    relation = db.propose_memory_relation(
        claim, other, "RELATED_TO", evidence_refs=[source_one],
    )
    proposal = db.create_consolidation_proposal(
        claim, other, "RELATED", "Synthetic proposal", evidence_refs=[source_one],
    )
    assert relation and proposal
    assert db.review_memory_relation(relation, True)
    assert db.store_memory_embedding(claim, "synthetic", "v1", [0.1, 0.2])
    profile = db.generate_memory_profile()

    assert db.delete_document(source_one)
    assert db.get_memory(claim)["status"] == "approved"
    assert {source[0] for source in db.get_memory_sources(claim)} == {source_two}
    assert db.get_memory_embedding(claim) is not None
    assert db.get_current_memory_profile() is None
    assert next(row for row in db.get_memory_relations(claim) if row[0] == relation)[11] == "invalidated"
    assert db.get_consolidation_proposal(proposal)["status"] == "invalidated"
    source_events = db.conn.execute(
        "SELECT operation, proposed_state FROM memory_events WHERE memory_id=? "
        "AND operation='SOURCE_DELETED' ORDER BY created_at", (claim,),
    ).fetchall()
    assert source_events == [(
        "SOURCE_DELETED", "source link removed; independent provenance remains",
    )]
    rebuilt_profile = db.generate_memory_profile()
    assert rebuilt_profile["version"] > profile["version"]
    assert set(rebuilt_profile["memory_ids"]) == {claim, other}

    assert db.delete_document(source_two)
    assert db.get_memory(claim)["status"] == "deleted"
    assert db.get_memory_sources(claim) == []
    assert db.get_memory_embedding(claim) is None
    assert db.search_memories("difficult conversations") == []
    assert db.get_current_memory_profile() is None
    assert db.conn.execute(
        "SELECT COUNT(*) FROM memory_events WHERE memory_id=? AND operation='SOURCE_DELETED'",
        (claim,),
    ).fetchone()[0] == 2
    assert all(claim not in json.loads(row[0]) for row in db.conn.execute(
        "SELECT memory_ids FROM memory_profiles"
    ))
    db.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Encrypted storage requires Windows DPAPI")
def test_rejected_claim_reextraction_requires_new_provenance_and_stays_review_only(tmp_path):
    db = Database(tmp_path / "data")
    first = db.import_document("rejected.md", "Synthetic rejected evidence.", "r3-rejected")
    rejected, _, _ = db.add_memory_with_provenance(
        "I avoid all disagreement.", "behavior", first, "imported_document",
        "char:0-28", status="rejected",
    )
    duplicate, created, linked = db.add_memory_with_provenance(
        "I avoid all disagreement.", "behavior", first, "imported_document",
        "char:0-28", status="pending",
    )
    assert (duplicate, created, linked) == (rejected, False, False)
    assert db.list_memories("pending") == []
    assert db.conn.execute(
        "SELECT COUNT(*) FROM memories_fts WHERE memory_id=?", (rejected,),
    ).fetchone()[0] == 0
    assert db.store_memory_embedding(rejected, "synthetic", "v1", [0.1, 0.2]) is False
    assert db.search_memories("avoid all disagreement") == []

    second = db.import_document("new-evidence.md", "New synthetic user evidence.", "r3-new-evidence")
    reconsideration, created, _ = db.add_memory_with_provenance(
        "I avoid all disagreement.", "behavior", second, "imported_document",
        "char:0-29", status="pending",
    )
    assert created is True
    assert reconsideration != rejected
    assert db.get_memory(reconsideration)["status"] == "pending"
    assert db.set_memory_status(reconsideration, "approved") is True
    assert db.search_memories("avoid all disagreement")[0][0] == reconsideration
    db.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Encrypted storage requires Windows DPAPI")
def test_restarted_encrypted_memory_state_assembles_only_approved_context(tmp_path):
    db = Database(tmp_path / "data")
    rejected_source = db.import_document(
        "rejected-hypothesis.md", "Synthetic source for rejected hypothesis.", "r3-context-reject",
    )
    approved_source = db.import_document(
        "approved-memory.md", "Synthetic source for approved memory.", "r3-context-approved",
    )
    independent_source = db.import_document(
        "approved-independent.md", "Independent synthetic corroboration.",
        "r3-context-independent",
    )
    rejected_id = db.add_memory(
        "Rejected synthetic hypothesis about avoiding every discussion.",
        "interpretation", rejected_source, status="rejected",
    )
    approved_id = db.add_memory(
        "I prefer a quiet synthetic workspace.", "preference", approved_source,
        status="approved",
    )
    linked_id, added, linked = db.add_memory_with_provenance(
        "I prefer a quiet synthetic workspace.", "preference", independent_source,
        "imported_document", "char:0-36", status="approved",
    )
    assert (linked_id, added, linked) == (approved_id, False, True)
    profile = db.generate_memory_profile()
    assert approved_id in profile["memory_ids"]
    assert rejected_id not in profile["memory_ids"]
    session_id = db.create_session()
    db.add_message(session_id, "user", "Please help me plan a small routine.")
    db.close()

    db = Database(tmp_path / "data")
    config = SimpleNamespace(
        retrieval=SimpleNamespace(max_memories=12, weights=None, semantic_enabled=False),
        context=SimpleNamespace(
            max_recent_messages=20, recent_conversation_tokens=3000,
            profile_tokens=1500, retrieved_memories_tokens=1500,
            active_context_tokens=500, exploration_tokens=500,
            safety_instructions_tokens=1200, methodology_tokens=2000,
        ),
    )
    orchestrator = ConversationOrchestrator(db, provider=object(), config=config)
    assembled = "\n".join(
        message.content for message in orchestrator._conversation_messages(
            session_id, "What is relevant?",
        )
    )
    assert "I prefer a quiet synthetic workspace." in assembled
    assert "Rejected synthetic hypothesis" not in assembled
    assert db.get_memory(rejected_id)["status"] == "rejected"
    assert db.get_memory(approved_id)["status"] == "approved"
    assert db.delete_document(approved_source)
    assert db.get_memory(approved_id)["status"] == "approved"
    assert {row[0] for row in db.get_memory_sources(approved_id)} == {independent_source}
    assert db.get_current_memory_profile()["memory_ids"] == [approved_id]
    assert db.search_memories("quiet synthetic workspace")[0][0] == approved_id
    db.generate_memory_profile()
    db.close()

    db = Database(tmp_path / "data")
    orchestrator = ConversationOrchestrator(db, provider=object(), config=config)
    after_deletion = "\n".join(
        message.content for message in orchestrator._conversation_messages(
            session_id, "What is relevant?",
        )
    )
    assert "I prefer a quiet synthetic workspace." in after_deletion
    assert "Rejected synthetic hypothesis" not in after_deletion
    assert db.get_document(approved_source) is None
    db.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Encrypted storage requires Windows DPAPI")
def test_schema_12_removes_legacy_unapproved_fts_and_embedding_rows(tmp_path):
    db = Database(tmp_path / "data")
    source = db.import_document("legacy-pending.md", "Synthetic pending source.", "r3-legacy-index")
    pending = db.add_memory(
        "Synthetic unapproved memory for migration.", "belief", source, status="pending",
    )
    db.conn.execute(
        "INSERT INTO memories_fts (memory_id, statement, category) VALUES (?, ?, ?)",
        (pending, "Synthetic unapproved memory for migration.", "belief"),
    )
    db.conn.execute(
        "INSERT INTO memory_embeddings (memory_id, provider, model, dimension, vector, created_at) "
        "VALUES (?, 'synthetic', 'legacy', 1, ?, ?)",
        (pending, struct.pack("<f", 1.0), db.now()),
    )
    db.conn.execute("UPDATE schema_version SET version=11")
    db.conn.commit()
    db.close()

    db = Database(tmp_path / "data")
    assert db.conn.execute("SELECT version FROM schema_version").fetchone()[0] == 15
    assert db.conn.execute(
        "SELECT COUNT(*) FROM memories_fts WHERE memory_id=?", (pending,),
    ).fetchone()[0] == 0
    assert db.get_memory_embedding(pending) is None
    db.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Encrypted storage requires Windows DPAPI")
def test_memory_contradiction_review_and_user_confirmed_evolution(tmp_path):
    db = Database(tmp_path)
    old_source = db.import_document("old.md", "A previously stored preference", "old-hash")
    new_source = db.import_document("new.md", "A newer preference", "new-hash")
    old_id = db.add_memory(
        "I prefer working alone in the evenings.", "preference", old_source,
        status="approved", source_type="imported_document", source_span="char:0-31",
    )
    new_id = db.add_memory(
        "I prefer working with a team in the evenings.", "preference", new_source,
        source_type="imported_document", source_span="char:0-18",
    )

    # The conservative opposition heuristic flags a review item automatically;
    # it does not hide, approve, or supersede either memory.
    assert db.list_memory_relations()[0][5] == "possible_contradiction"
    assert db.list_memory_relations()[0][11] == "pending"
    relation_id = db.propose_memory_relation(new_id, old_id)
    assert relation_id
    assert db.propose_memory_relation(new_id, old_id) == relation_id
    assert db.list_memory_relations()[0][5] == "possible_contradiction"
    assert db.list_memory_relations()[0][11] == "pending"
    assert {row[6] for row in db.list_memories() if row[0] in {old_id, new_id}} == {"approved", "pending"}
    assert db.review_memory_relation(relation_id, accept=True)
    assert db.list_memory_relations("accepted")[0][0] == relation_id
    # Accepting a relationship is only an annotation; it never hides either claim.
    assert {row[6] for row in db.list_memories() if row[0] in {old_id, new_id}} == {"approved", "pending"}
    profile = db.generate_memory_profile()
    assert profile["memory_ids"] == [old_id]
    assert db.get_current_memory_profile()["version"] == profile["version"]

    assert db.supersede_memory(new_id, old_id)
    assert db.get_current_memory_profile() is None
    profile = db.generate_memory_profile()
    statuses = {row[0]: row[6] for row in db.list_memories()}
    assert statuses[new_id] == "approved"
    assert statuses[old_id] == "superseded"
    assert profile["version"] == 2
    assert new_id in profile["memory_ids"] and old_id not in profile["memory_ids"]
    assert "I prefer working with a team" in profile["content"]
    assert "I prefer working alone" not in profile["content"]
    assert db.search_memories("working team evenings")[0][0] == new_id
    assert db.get_memory_sources(old_id) and db.get_memory_sources(new_id)
    operations = db.conn.execute(
        "SELECT operation FROM memory_events WHERE memory_id IN (?, ?)", (new_id, old_id)
    ).fetchall()
    assert {"RELATION_PROPOSED", "RELATION_ACCEPTED", "EVOLUTION_APPROVED", "SUPERSEDED"} <= {
        operation[0] for operation in operations
    }
    assert db.set_memory_status(new_id, "deleted")
    assert db.get_current_memory_profile() is None
    stored_profiles = db.conn.execute("SELECT memory_ids FROM memory_profiles").fetchall()
    assert all(new_id not in json.loads(row[0]) for row in stored_profiles)
    db.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Encrypted storage requires Windows DPAPI")
@pytest.mark.parametrize("difference", [
    {"claimant": "third_party", "epistemic_status": "source_reported"},
    {"uncertainty": True, "source_stance": "tentative"},
    {"extraction_certainty": "ambiguous"},
    {"recurrence": "recurring"},
    {"temporal_context": "historical"},
])
def test_identical_wording_does_not_merge_incompatible_epistemic_metadata(tmp_path, difference):
    db = Database(tmp_path)
    try:
        statement = "I prefer a quiet synthetic workspace."
        first, created, _ = db.add_memory_with_provenance(
            statement, "preference", "source-one", "imported_document", "char:0-36",
        )
        assert created and db.set_memory_status(first, "approved")
        second, created, linked = db.add_memory_with_provenance(
            statement, "preference", "source-two", "imported_document", "char:0-36", **difference,
        )
        assert created and linked and first != second
        assert db.get_memory(first)["status"] == "approved"
        assert db.get_memory(second)["status"] == "pending"
        assert {row[0] for row in db.get_memory_sources(first)} == {"source-one"}
        third, created, linked = db.add_memory_with_provenance(
            statement, "preference", "source-three", "imported_document", "char:0-36", **difference,
        )
        assert third == second and not created and linked
        assert {row[0] for row in db.get_memory_sources(second)} == {"source-two", "source-three"}
    finally:
        db.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Encrypted storage requires Windows DPAPI")
def test_source_deletion_clears_unlinked_exploration_without_touching_other_sessions(tmp_path):
    db = Database(tmp_path)
    try:
        session = db.create_session()
        other = db.create_session()
        retired = db.add_message(session, "user", "Synthetic retired source.")
        surviving = db.add_message(session, "user", "Synthetic surviving source.")
        unrelated = db.add_message(other, "user", "Unrelated synthetic evidence.")
        db.set_exploration_state(session, {
            "topic": "retired synthetic topic",
            "objective": "retired synthetic objective",
            "disclosures": [
                {"text": "retired linked disclosure", "source_message_id": retired},
                {"text": "surviving linked disclosure", "source_message_id": surviving},
                {"text": "retired legacy disclosure"},
            ],
            "boundaries": ["retired legacy boundary"],
            "question_items": [{
                "id": "q", "text": "A surviving question?", "status": "answered",
                "source_message_id": surviving, "answer": "retired answer",
                "answer_source_message_id": retired,
            }],
            "answered_questions": ["A surviving question?"],
        })
        db.set_exploration_state(other, {
            "topic": "unrelated topic",
            "disclosures": [{"text": "unrelated disclosure", "source_message_id": unrelated}],
        })
        before = db.get_exploration_state(other)
        assert not db.delete_source(retired, {"document"})
        assert db.get_source_message(retired) is not None
        assert db.delete_source(retired, {"session_message"})
        state = db.get_exploration_state(session)
        assert "retired" not in json.dumps(state)
        assert state["topic"] is None and state["objective"] is None
        assert [x["source_message_id"] for x in state["disclosures"]] == [surviving]
        assert state["answered_questions"] == []
        assert state["question_items"][0]["status"] == "unresolved"
        assert state["unresolved_questions"] == ["A surviving question?"]
        assert db.get_exploration_state(other) == before
    finally:
        db.close()
    db = Database(tmp_path)
    try:
        assert "retired" not in json.dumps(db.get_exploration_state(session))
        assert db.get_exploration_state(other) == before
    finally:
        db.close()
