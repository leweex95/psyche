import asyncio
import json
import re
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from psyche.conversation.orchestrator import ConversationOrchestrator
from psyche.conversation.exploration import ExplorationState
from psyche.storage.database import Database
from tests.longitudinal_support import ScriptedEmbeddings, _config, _database


def test_lifecycle_exclusion_staleness_and_source_deletion(tmp_path, monkeypatch):
    db = _database(tmp_path, monkeypatch)
    session_id = db.create_session()
    source_id = db.add_message(session_id, "user", "Synthetic user evidence.")
    for item_id, status, content in (
        ("closed", "closed", "Closed synthetic concern"),
        ("expired", "expired", "Expired synthetic concern"),
        ("rejected", "rejected", "Rejected synthetic hypothesis"),
    ):
        db.upsert_longitudinal_item(
            item_id=item_id, session_id=session_id, category="unresolved_concern",
            content=content, epistemic_status="user_reported", source_message_ids=[source_id],
            lifecycle_status=status,
        )
    db.upsert_longitudinal_item(
        item_id="stale", session_id=session_id, category="disclosure",
        content="A stale synthetic belief", epistemic_status="user_reported",
        source_message_ids=[source_id], topic="belief",
    )
    old = (datetime.now(timezone.utc) - timedelta(days=120)).isoformat()
    db.conn.execute("UPDATE longitudinal_items SET last_confirmed_at=? WHERE id='stale'", (old,))
    db.conn.commit()
    db.upsert_longitudinal_item(
        item_id="stale", session_id=session_id, category="disclosure",
        content="A stale synthetic belief", epistemic_status="user_reported",
        source_message_ids=[source_id], topic="belief",
    )
    assert db.conn.execute(
        "SELECT last_confirmed_at FROM longitudinal_items WHERE id='stale'",
    ).fetchone()[0] == old
    db.embedding_provider = ScriptedEmbeddings()
    assert {item["id"] for item in db.search_longitudinal_items(
        "query about a recurring fear", embedding_provider=ScriptedEmbeddings(), min_similarity=0.1,
    )} == {"stale"}

    messages = ConversationOrchestrator(db, object(), _config(True))._conversation_messages(
        session_id, "query about a recurring fear", current_message_id="current-user-id",
    )
    assembled = "\n".join(message.content for message in messages)
    assert "RECONFIRM BEFORE RELYING: stale" in assembled
    assert "Closed synthetic concern" not in assembled
    assert "Expired synthetic concern" not in assembled
    assert "Rejected synthetic hypothesis" not in assembled

    assert db.delete_source(source_id, {"session_message"})
    assert db.list_longitudinal_items(include_inactive=True) == []
    db.close()



def test_status_transition_requires_user_evidence_and_rejection_is_not_reactivated(tmp_path, monkeypatch):
    db = _database(tmp_path, monkeypatch)
    session_id = db.create_session()
    source_id = db.add_message(session_id, "user", "Synthetic evidence.")
    assistant_id = db.add_message(session_id, "assistant", "Synthetic reply.")
    assert db.upsert_longitudinal_item(
        item_id="hypothesis-id", session_id=session_id, category="hypothesis",
        content="Tentative synthetic interpretation", epistemic_status="model_hypothesis",
        source_message_ids=[source_id], uncertainty=0.6,
    )
    with pytest.raises(ValueError):
        db.set_longitudinal_item_status("hypothesis-id", "rejected", assistant_id)
    assert db.set_longitudinal_item_status("hypothesis-id", "rejected", source_id)
    assert not db.set_longitudinal_item_status("hypothesis-id", "reopened", source_id)
    assert not db.upsert_longitudinal_item(
        item_id="hypothesis-id", session_id=session_id, category="hypothesis",
        content="Tentative synthetic interpretation", epistemic_status="model_hypothesis",
        source_message_ids=[source_id], uncertainty=0.6,
    )
    assert db.search_longitudinal_items(
        "query about a recurring fear", embedding_provider=ScriptedEmbeddings(), min_similarity=0.1,
    ) == []
    db.close()



def test_longitudinal_item_ids_cannot_change_type_and_questions_use_typed_lifecycle(tmp_path, monkeypatch):
    db = _database(tmp_path, monkeypatch)
    session_id = db.create_session()
    source_id = db.add_message(session_id, "user", "Synthetic typed lifecycle evidence.")
    assert db.upsert_longitudinal_item(
        item_id="typed-item", session_id=session_id, category="disclosure",
        content="A synthetic disclosure", epistemic_status="user_reported",
        source_message_ids=[source_id],
    )
    assert not db.upsert_longitudinal_item(
        item_id="typed-item", session_id=session_id, category="hypothesis",
        content="A synthetic hypothesis", epistemic_status="model_hypothesis",
        source_message_ids=[source_id],
    )
    assert db.upsert_longitudinal_item(
        item_id="typed-question", session_id=session_id, category="unresolved_question",
        content="A synthetic question?", epistemic_status="model_derived",
        source_message_ids=[source_id],
    )
    with pytest.raises(ValueError, match="question lifecycle"):
        db.set_longitudinal_item_status("typed-question", "closed", source_id)
    assert db.set_longitudinal_question_status(
        "typed-question", "deferred", source_id,
    )
    assert next(item for item in db.list_longitudinal_items(include_inactive=True)
                if item["id"] == "typed-question")["lifecycle_status"] == "deferred"
    db.close()



def test_ambiguous_source_only_removal_does_not_transition_multiple_items(tmp_path, monkeypatch):
    db = _database(tmp_path, monkeypatch)
    earlier = db.create_session()
    original_source = db.add_message(earlier, "user", "Shared synthetic source.")
    for item_id, content in (("shared-a", "First synthetic disclosure"),
                             ("shared-b", "Second synthetic disclosure")):
        assert db.upsert_longitudinal_item(
            item_id=item_id, session_id=earlier, category="disclosure",
            content=content, epistemic_status="user_reported",
            source_message_ids=[original_source],
        )
    current_session = db.create_session()
    current_source = db.add_message(current_session, "user", "Remove the old source.")
    orchestrator = ConversationOrchestrator(db, object(), _config(True))
    orchestrator._exploration_lifecycle._current_user_message_id = current_source
    orchestrator.last_exploration_updates = {
        "disclosure_removals": [original_source],
    }
    orchestrator._exploration_lifecycle.persist_exploration(current_session, ExplorationState())
    assert {item["lifecycle_status"] for item in
            db.list_longitudinal_items(include_inactive=True)} == {"active"}
    db.close()



def test_production_multisession_longitudinal_answer_correction_and_deletion(
    tmp_path, monkeypatch,
):
    db = _database(tmp_path, monkeypatch)
    config = _config(True)
    config.safety = SimpleNamespace(enabled=True)
    # Synthetic local test provider; no external service is contacted.
    config.privacy = SimpleNamespace(cloud_processing_allowed=True)
    config.llm = SimpleNamespace(temperature=0.0, max_output_tokens=120)
    db.embedding_provider = ScriptedEmbeddings()

    class MultiSessionProvider:
        calls = 0
        first_source = None
        disclosure_source = None

        async def generate_structured(self, messages, response_model, max_output_tokens=None):
            from psyche.safety import SafetyAssessment
            assert response_model is SafetyAssessment
            return SafetyAssessment(classification="ordinary_distress", evidence=[], uncertainty=0.1)

        async def generate(self, messages, _temperature, _max_output_tokens):
            message_ids = [
                match.group(1)
                for message in messages
                if (match := re.search(r"\[message_id=([^\]]+)\]", message.content))
            ]
            current_id = message_ids[-1]
            if self.calls == 0:
                self.first_source = current_id
                exploration = {
                    "topic": "synthetic meeting preparation",
                    "unresolved_concerns": [{
                        "text": "I feel pressure before team meetings.",
                        "source_message_id": current_id,
                    }],
                    "question_items": [{
                        "id": "multi-session-question",
                        "text": "What meeting boundary might help?",
                        "status": "unresolved",
                        "source_message_id": current_id,
                    }],
                }
            elif self.calls == 1:
                self.disclosure_source = current_id
                exploration = {
                    "topic": "synthetic meeting preparation",
                    "disclosures": [{
                        "text": "I prefer clear meeting agendas.",
                        "source_message_id": current_id,
                    }],
                }
            else:
                items = db.list_longitudinal_items(include_inactive=True)
                concern = next(item for item in items if item["category"] == "unresolved_concern")
                exploration = {
                    "topic": "synthetic meeting preparation",
                    "item_updates": [{
                        "id": concern["id"], "status": "closed",
                        "source_message_id": current_id,
                    }],
                    "question_updates": [{
                        "id": "multi-session-question", "status": "answered",
                        "source_message_id": current_id,
                        "answer": "A written agenda helps me prepare.",
                        "answer_source_message_id": current_id,
                    }],
                    "disclosure_corrections": [{
                        "replaces_message_id": self.disclosure_source,
                        "source_message_id": current_id,
                        "text": "My preference has changed to written agendas.",
                    }],
                    "disclosures": [{
                        "text": "My preference has changed to written agendas.",
                        "source_message_id": current_id,
                    }],
                }
            self.calls += 1
            metadata = {
                "selected": "supportive",
                "rationale": "Follow the user's synthetic evidence.",
                "confidence": 0.8,
                "needs_clarification": False,
                "exploration": exploration,
            }
            return f"<methodology>{json.dumps(metadata)}</methodology>A brief supportive reply."

    provider = MultiSessionProvider()
    first_session = db.create_session()
    assert asyncio.run(ConversationOrchestrator(db, provider, config).process_turn(
        first_session, "I feel pressure before team meetings.",
    )) == "A brief supportive reply."
    first_items = db.list_longitudinal_items()
    assert {item["category"] for item in first_items} == {
        "unresolved_concern", "unresolved_question",
    }
    assert all(item["source_message_ids"] == [provider.first_source] for item in first_items)
    assert asyncio.run(ConversationOrchestrator(db, provider, config).process_turn(
        first_session, "I prefer clear meeting agendas.",
    )) == "A brief supportive reply."
    original_disclosure = next(
        item for item in db.list_longitudinal_items() if item["category"] == "disclosure"
    )
    assert original_disclosure["source_message_ids"] == [provider.disclosure_source]
    db.end_session(first_session)
    db.close()

    # A fresh database/orchestrator simulates the next application session.
    db = Database(tmp_path)
    db.embedding_provider = ScriptedEmbeddings()
    second_session = db.create_session()
    status_transitions = []
    set_status = db.set_longitudinal_item_status

    def capture_status_transition(*args, **kwargs):
        result = set_status(*args, **kwargs)
        status_transitions.append((args, result))
        return result

    monkeypatch.setattr(db, "set_longitudinal_item_status", capture_status_transition)
    second_turn = ConversationOrchestrator(db, provider, config)
    assert asyncio.run(second_turn.process_turn(
        second_session, "A written agenda helps me prepare.",
    )) == "A brief supportive reply."
    assert second_turn.last_exploration_updates["disclosure_corrections"]
    assert second_turn.last_exploration_updates["disclosure_corrections"][0][
        "replaces_message_id"
    ] == provider.disclosure_source, second_turn.last_exploration_updates
    assert status_transitions
    items = {item["id"]: item for item in db.list_longitudinal_items(include_inactive=True)}
    concern = next(item for item in items.values() if item["category"] == "unresolved_concern")
    question = items["multi-session-question"]
    assert concern["lifecycle_status"] == "closed"
    assert question["category"] == "answered_question"
    assert question["answer"] == "A written agenda helps me prepare."
    assert provider.first_source in question["source_message_ids"]
    assert question["answer_source_message_ids"] == [db.get_message_records(second_session)[0]["id"]]
    corrected = next(
        item for item in items.values()
        if item["content"] == "My preference has changed to written agendas."
    )
    assert corrected["source_message_ids"] == [db.get_message_records(second_session)[0]["id"]]
    assert items[original_disclosure["id"]]["lifecycle_status"] == "superseded", status_transitions

    second_source = db.get_message_records(second_session)[0]["id"]
    assert db.delete_source(second_source, {"session_message"})
    after_delete = {item["id"]: item for item in db.list_longitudinal_items(include_inactive=True)}
    assert after_delete[question["id"]]["category"] == "unresolved_question"
    assert after_delete[question["id"]]["answer"] is None
    assert after_delete[concern["id"]]["lifecycle_status"] == "active"
    assert all(
        item["content"] != "My preference has changed to written agendas."
        for item in after_delete.values()
    )
    db.close()

    db = Database(tmp_path)
    reopened = {item["id"]: item for item in db.list_longitudinal_items(include_inactive=True)}
    assert reopened[question["id"]]["category"] == "unresolved_question"
    assert reopened[concern["id"]]["lifecycle_status"] == "active"
    assert all(
        item["content"] != "My preference has changed to written agendas."
        for item in reopened.values()
    )
    db.close()



def test_closed_concern_can_be_reopened_with_new_user_evidence(tmp_path, monkeypatch):
    db = _database(tmp_path, monkeypatch)
    session_id = db.create_session()
    original_source = db.add_message(session_id, "user", "A synthetic concern is active.")
    closure_source = db.add_message(session_id, "user", "That concern feels resolved for now.")
    reopening_source = db.add_message(session_id, "user", "The concern returned and I want to revisit it.")
    assert db.upsert_longitudinal_item(
        item_id="reopenable-concern", session_id=session_id, category="unresolved_concern",
        content="Synthetic concern", epistemic_status="user_reported",
        source_message_ids=[original_source],
    )

    assert db.set_longitudinal_item_status("reopenable-concern", "closed", closure_source)
    assert db.set_longitudinal_item_status("reopenable-concern", "reopened", reopening_source)
    item = next(item for item in db.list_longitudinal_items() if item["id"] == "reopenable-concern")
    assert item["lifecycle_status"] == "reopened"
    assert set(item["source_message_ids"]) == {original_source, closure_source, reopening_source}
    events = db.conn.execute(
        "SELECT previous_status, proposed_status, source_message_id FROM longitudinal_item_events "
        "WHERE item_id='reopenable-concern' ORDER BY rowid",
    ).fetchall()
    assert [(row[0], row[1], row[2]) for row in events[-2:]] == [
        ("active", "closed", closure_source), ("closed", "reopened", reopening_source),
    ]
    db.close()



def test_source_linked_boundary_and_exercise_are_persisted(tmp_path, monkeypatch):
    db = _database(tmp_path, monkeypatch)
    session_id = db.create_session()
    source_id = db.add_message(session_id, "user", "I chose a short pause and set a boundary.")
    orchestrator = ConversationOrchestrator(db, object(), _config(True))
    orchestrator._exploration_lifecycle._current_session_id = session_id
    orchestrator._exploration_lifecycle._current_user_message_id = source_id
    orchestrator.last_exploration_updates = {}
    orchestrator._exploration_lifecycle.persist_exploration(session_id, ExplorationState(
        boundary_items=[{"text": "Do not suggest contacting family.", "source_message_id": source_id}],
        exercises=[{"text": "Pause for one breath before replying.", "source_message_id": source_id}],
    ))

    items = {item["category"]: item for item in db.list_longitudinal_items()}
    assert set(items) == {"boundary", "exercise"}
    assert all(item["source_message_ids"] == [source_id] for item in items.values())
    db.close()



def test_explicit_correction_supersedes_prior_item_without_erasing_history(tmp_path, monkeypatch):
    db = _database(tmp_path, monkeypatch)
    session_id = db.create_session()
    original_source = db.add_message(session_id, "user", "Original synthetic statement.")
    corrected_source = db.add_message(session_id, "user", "Correction: the earlier statement was wrong.")
    removal_source = db.add_message(session_id, "user", "Please remove the other synthetic note.")
    removed_evidence = db.add_message(session_id, "user", "Other synthetic note.")
    assert db.upsert_longitudinal_item(
        item_id="original", session_id=session_id, category="disclosure",
        content="Original synthetic statement", epistemic_status="user_reported",
        source_message_ids=[original_source],
    )
    assert db.upsert_longitudinal_item(
        item_id="removed-note", session_id=session_id, category="disclosure",
        content="Other synthetic note", epistemic_status="user_reported",
        source_message_ids=[removed_evidence],
    )
    orchestrator = ConversationOrchestrator(db, object(), _config(True))
    orchestrator._exploration_lifecycle._current_user_message_id = corrected_source
    orchestrator.last_exploration_updates = {
        "disclosure_corrections": [{
            "replaces_message_id": original_source,
            "text": "Corrected synthetic statement",
            "source_message_id": corrected_source,
        }],
    }
    orchestrator._exploration_lifecycle.persist_exploration(session_id, ExplorationState(
        disclosures=[{"text": "Corrected synthetic statement", "source_message_id": corrected_source}],
    ))
    items = {item["id"]: item for item in db.list_longitudinal_items(include_inactive=True)}
    assert items["original"]["lifecycle_status"] == "superseded"
    assert any(item["content"] == "Corrected synthetic statement" and item["lifecycle_status"] == "active"
               for item in items.values())
    orchestrator._exploration_lifecycle._current_user_message_id = removal_source
    orchestrator.last_exploration_updates = {"disclosure_removals": [removed_evidence]}
    orchestrator._exploration_lifecycle.persist_exploration(session_id, ExplorationState())
    items = {item["id"]: item for item in db.list_longitudinal_items(include_inactive=True)}
    assert items["removed-note"]["lifecycle_status"] == "removed"
    assert db.list_memories() == []
    db.close()



def test_source_deletion_keeps_item_with_independent_evidence_and_removes_last_source(tmp_path, monkeypatch):
    db = _database(tmp_path, monkeypatch)
    first_session = db.create_session()
    second_session = db.create_session()
    first_source = db.add_message(first_session, "user", "First synthetic evidence.")
    second_source = db.add_message(second_session, "user", "Independent synthetic evidence.")
    assert db.upsert_longitudinal_item(
        item_id="multi-source", session_id=first_session, category="disclosure",
        content="A corroborated synthetic disclosure", epistemic_status="user_reported",
        source_message_ids=[first_source, second_source],
    )
    assert db.delete_source(first_source, {"session_message"})
    retained = db.list_longitudinal_items()
    assert len(retained) == 1
    assert retained[0]["source_message_ids"] == [second_source]
    assert db.delete_source(second_source, {"session_message"})
    assert db.list_longitudinal_items(include_inactive=True) == []
    db.close()



def test_legacy_unlinked_exploration_is_not_promoted_and_explicit_items_persist(tmp_path, monkeypatch):
    db = _database(tmp_path, monkeypatch)
    session_id = db.create_session()
    source_id = db.add_message(session_id, "user", "I explicitly set a synthetic boundary.")
    orchestrator = ConversationOrchestrator(db, object(), _config(True))
    orchestrator._exploration_lifecycle._current_user_message_id = source_id
    orchestrator.last_exploration_updates = {}
    state = ExplorationState(
        topic="synthetic topic",
        disclosures=[{"text": "unlinked legacy disclosure", "source_message_id": None}],
        unresolved_concerns=[{"text": "unlinked legacy concern", "source_message_id": None}],
        hypotheses=[{"text": "unlinked hypothesis", "supporting_ids": [], "uncertainty": 0.6}],
        question_items=[{
            "id": "question-id", "text": "A source-linked question?", "status": "unresolved",
            "source_message_id": source_id,
        }],
        boundary_items=[{"text": "Do not repeat a synthetic detail.", "source_message_id": source_id}],
    )

    orchestrator._exploration_lifecycle.persist_exploration(session_id, state)

    items = db.list_longitudinal_items()
    assert {item["category"] for item in items} == {"unresolved_question", "boundary"}
    assert all(item["source_message_ids"] == [source_id] for item in items)
    assert not any(item["content"].startswith("unlinked") for item in items)
    db.close()



def test_evidence_linked_question_and_concern_lifecycle_updates(tmp_path, monkeypatch):
    db = _database(tmp_path, monkeypatch)
    earlier = db.create_session()
    earlier_source = db.add_message(earlier, "user", "A synthetic concern is active.")
    assert db.upsert_longitudinal_item(
        item_id="concern-id", session_id=earlier, category="unresolved_concern",
        content="Synthetic unresolved concern", epistemic_status="user_reported",
        source_message_ids=[earlier_source],
    )
    assert db.upsert_longitudinal_item(
        item_id="question-id", session_id=earlier, category="unresolved_question",
        content="What felt most important?", epistemic_status="model_derived",
        source_message_ids=[earlier_source],
    )
    current_session = db.create_session()
    current_source = db.add_message(current_session, "user", "The concern is resolved; the answer is no.")
    orchestrator = ConversationOrchestrator(db, object(), _config(True))
    orchestrator._exploration_lifecycle._current_user_message_id = current_source
    orchestrator._exploration_lifecycle._retrieved_longitudinal_items = db.list_longitudinal_items()
    orchestrator.last_topic_relation = "closure"
    orchestrator.last_exploration_updates = {
        "item_updates": [{
            "id": "concern-id", "status": "closed", "source_message_id": current_source,
        }],
        "question_updates": [{
            "id": "question-id", "status": "answered", "source_message_id": current_source,
            "answer": "no", "answer_source_message_id": current_source,
        }],
    }
    orchestrator._exploration_lifecycle.persist_exploration(current_session, ExplorationState())
    items = {item["id"]: item for item in db.list_longitudinal_items(include_inactive=True)}
    assert items["concern-id"]["lifecycle_status"] == "closed"
    assert items["question-id"]["category"] == "answered_question"
    assert set(items["question-id"]["source_message_ids"]) == {current_source, earlier_source}
    db.close()



def test_same_session_question_resolution_is_persisted_with_answer_evidence(tmp_path, monkeypatch):
    db = _database(tmp_path, monkeypatch)
    session_id = db.create_session()
    question_source = db.add_message(session_id, "user", "Please ask what felt most important.")
    answer_source = db.add_message(session_id, "user", "The most important part was feeling dismissed.")
    question_id = "stable-question-17"
    previous = ExplorationState(
        topic="synthetic concern",
        unresolved_questions=["What felt most important?"],
        question_items=[{
            "id": question_id, "text": "What felt most important?", "status": "unresolved",
            "source_message_id": question_source,
        }],
    )
    orchestrator = ConversationOrchestrator(db, object(), _config(True))
    orchestrator._exploration_lifecycle._current_session_id = session_id
    orchestrator._exploration_lifecycle._retrieved_longitudinal_items = []
    orchestrator._exploration_lifecycle._current_user_message_id = question_source
    orchestrator.last_exploration_updates = {}
    orchestrator._exploration_lifecycle.persist_exploration(session_id, previous)
    orchestrator._exploration_lifecycle._current_user_message_id = answer_source
    response = ExplorationState(
        question_updates=[{
            "id": question_id, "status": "answered", "source_message_id": answer_source,
            "answer": "feeling dismissed", "answer_source_message_id": answer_source,
        }],
        provided_fields={"question_updates"},
    )
    response = orchestrator._exploration_lifecycle._validate_exploration_updates(response, previous)
    assert response.question_updates[0]["id"] == question_id
    orchestrator._exploration_lifecycle._capture_exploration_updates(response)
    merged = orchestrator._exploration_lifecycle._prepare_exploration(response, previous)
    orchestrator._exploration_lifecycle.persist_exploration(session_id, merged)

    item = next(item for item in db.list_longitudinal_items() if item["id"] == question_id)
    assert item["category"] == "answered_question"
    assert set(item["source_message_ids"]) == {question_source, answer_source}
    assert item["answer"] == "feeling dismissed"
    assert item["answer_source_message_ids"] == [answer_source]
    assert "What felt most important?" in merged.answered_questions
    assert "What felt most important?" not in merged.unresolved_questions
    db.close()



def test_answer_requires_evidence_and_is_not_erased_on_update(tmp_path, monkeypatch):
    db = _database(tmp_path, monkeypatch)
    session_id = db.create_session()
    question_source = db.add_message(session_id, "user", "Question source.")
    answer_source = db.add_message(session_id, "user", "Answer source.")
    item_id = "answer-required"
    assert db.upsert_longitudinal_item(
        item_id=item_id, session_id=session_id, category="unresolved_question",
        content="What matters?", epistemic_status="model_derived",
        source_message_ids=[question_source],
        answer="ignored",
    )
    item = next(i for i in db.list_longitudinal_items(include_inactive=True) if i["id"] == item_id)
    assert item["answer"] is None
    assert db.upsert_longitudinal_item(
        item_id=item_id, session_id=session_id, category="unresolved_question",
        content="What matters?", epistemic_status="model_derived",
        source_message_ids=[question_source],
        answer="feeling dismissed", answer_source_message_ids=[answer_source],
    )
    item = next(i for i in db.list_longitudinal_items(include_inactive=True) if i["id"] == item_id)
    assert item["answer"] == "feeling dismissed"
    assert item["answer_source_message_ids"] == [answer_source]
    assert db.upsert_longitudinal_item(
        item_id=item_id, session_id=session_id, category="unresolved_question",
        content="What matters most?", epistemic_status="model_derived",
        source_message_ids=[question_source],
    )
    item = next(i for i in db.list_longitudinal_items(include_inactive=True) if i["id"] == item_id)
    assert item["answer"] == "feeling dismissed"
    db.close()



def test_question_resolution_requires_answer_evidence(tmp_path, monkeypatch):
    db = _database(tmp_path, monkeypatch)
    session_id = db.create_session()
    q_source = db.add_message(session_id, "user", "Question.")
    a_source = db.add_message(session_id, "user", "Answer.")
    item_id = "q-no-answer"
    assert db.upsert_longitudinal_item(
        item_id=item_id, session_id=session_id, category="unresolved_question",
        content="Unresolved?", epistemic_status="model_derived",
        source_message_ids=[q_source],
    )
    assert not db.set_longitudinal_question_status(item_id, "answered", a_source)
    assert db.set_longitudinal_question_status(
        item_id, "answered", a_source, answer="yes", answer_source_message_id=a_source,
    )
    item = next(i for i in db.list_longitudinal_items(include_inactive=True) if i["id"] == item_id)
    assert item["category"] == "answered_question"
    assert item["answer"] == "yes"
    db.close()



def test_lifecycle_evidence_alone_does_not_support_claim(tmp_path, monkeypatch):
    db = _database(tmp_path, monkeypatch)
    session_id = db.create_session()
    claim_source = db.add_message(session_id, "user", "Claim evidence.")
    lifecycle_source = db.add_message(session_id, "user", "Lifecycle evidence.")
    item_id = "claim-item"
    assert db.upsert_longitudinal_item(
        item_id=item_id, session_id=session_id, category="disclosure",
        content="A synthetic disclosure", epistemic_status="user_reported",
        source_message_ids=[claim_source],
    )
    assert db.set_longitudinal_item_status(item_id, "closed", lifecycle_source)
    assert db.delete_source(claim_source, {"session_message"})
    assert db.list_longitudinal_items(include_inactive=True) == []
    db.close()



def test_ambiguous_transition_history_is_not_auto_reverted(tmp_path, monkeypatch):
    db = _database(tmp_path, monkeypatch)
    session_id = db.create_session()
    src_a = db.add_message(session_id, "user", "Evidence A.")
    src_b = db.add_message(session_id, "user", "Independent surviving evidence.")
    item_id = "transition-item"
    assert db.upsert_longitudinal_item(
        item_id=item_id, session_id=session_id, category="unresolved_concern",
        content="Synthetic concern", epistemic_status="user_reported",
        source_message_ids=[src_a, src_b],
    )
    assert db.set_longitudinal_item_status(item_id, "closed", src_a)
    db.conn.execute(
        "INSERT INTO longitudinal_item_events VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("ambiguous-event", item_id, "CLOSED", "active", "closed", src_a, db.now()),
    )
    db.conn.commit()
    assert db.delete_source(src_a, {"session_message"})
    remaining = {item["id"]: item for item in db.list_longitudinal_items(include_inactive=True)}
    assert item_id in remaining
    assert remaining[item_id]["lifecycle_status"] == "closed"
    assert src_b in remaining[item_id]["source_message_ids"]
    db.close()



def test_replacement_answer_does_not_inherit_previous_provenance(tmp_path, monkeypatch):
    db = _database(tmp_path, monkeypatch)
    session_id = db.create_session()
    q = db.add_message(session_id, "user", "Question source.")
    a1 = db.add_message(session_id, "user", "First answer.")
    a2 = db.add_message(session_id, "user", "Second answer.")
    item_id = "q-replace"
    assert db.upsert_longitudinal_item(
        item_id=item_id, session_id=session_id, category="unresolved_question",
        content="A question", epistemic_status="model_derived",
        source_message_ids=[q], answer="first", answer_source_message_ids=[a1],
    )
    # Replacement with new answer+evidence should not keep old answer evidence.
    assert db.set_longitudinal_question_status(
        item_id, "answered", q, answer="second", answer_source_message_ids=[a2],
    )
    item = next(i for i in db.list_longitudinal_items(include_inactive=True) if i["id"] == item_id)
    assert item["answer"] == "second"
    assert a1 not in (item.get("answer_source_message_ids") or [])
    assert a2 in (item.get("answer_source_message_ids") or [])
    db.close()



def test_lifecycle_transition_evidence_alone_does_not_support_claim(tmp_path, monkeypatch):
    db = _database(tmp_path, monkeypatch)
    session_id = db.create_session()
    src = db.add_message(session_id, "user", "Transition only.")
    item_id = "transition-only"
    assert db.upsert_longitudinal_item(
        item_id=item_id, session_id=session_id, category="disclosure",
        content="Claim", epistemic_status="user_reported",
        source_message_ids=[src],
    )
    # Remove original claim source but leave a lifecycle transition source.
    db.conn.execute("INSERT INTO longitudinal_item_sources (item_id, message_id, source_role, created_at) VALUES (?,?,?,?)",
                    (item_id, src, "lifecycle_transition", db.now()))
    # Delete claim_evidence row only.
    db.conn.execute("DELETE FROM longitudinal_item_sources WHERE item_id=? AND source_role='claim_evidence'", (item_id,))
    db.conn.commit()
    db.invalidate_longitudinal_dependencies(src)
    assert item_id not in {i["id"] for i in db.list_longitudinal_items()}
    db.close()



def test_ambiguous_transition_not_auto_reverted(tmp_path, monkeypatch):
    db = _database(tmp_path, monkeypatch)
    session_id = db.create_session()
    src = db.add_message(session_id, "user", "Ambig.")
    item_id = "ambig"
    assert db.upsert_longitudinal_item(
        item_id=item_id, session_id=session_id, category="disclosure",
        content="Ambig claim", epistemic_status="user_reported",
        source_message_ids=[src],
    )
    db.set_longitudinal_item_status(item_id, "closed", src)
    # Add a second transition event from same source to make ambiguous.
    db.conn.execute("INSERT INTO longitudinal_item_events VALUES (?,?,?,?,?,?,?)",
                    ("e2", item_id, "CLOSED", "active", "closed", src, db.now()))
    db.conn.commit()
    db.invalidate_longitudinal_dependencies(src)
    # Item should be removed (no claim source) not reverted.
    assert item_id not in {i["id"] for i in db.list_longitudinal_items(include_inactive=True)}
    db.close()



def test_invalid_answer_evidence_rejected(tmp_path, monkeypatch):
    db = _database(tmp_path, monkeypatch)
    session_id = db.create_session()
    src = db.add_message(session_id, "user", "Question source.")
    assistant_msg = db.add_message(session_id, "assistant", "Assistant msg.")
    item_id = "invalid-evidence"
    # answer source is assistant message -> should be rejected (answer nulled or item rejected)
    result = db.upsert_longitudinal_item(
        item_id=item_id, session_id=session_id, category="unresolved_question",
        content="Question", epistemic_status="model_derived",
        source_message_ids=[src], answer="ans", answer_source_message_ids=[assistant_msg],
    )
    # upsert returns True but answer sources invalid -> answer nulled? Check.
    item = next((i for i in db.list_longitudinal_items(include_inactive=True) if i["id"] == item_id), None)
    if item is not None:
        assert item.get("answer") is None or assistant_msg not in (item.get("answer_source_message_ids") or [])
    db.close()
