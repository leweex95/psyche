"""R3.2 regression tests for atomic context-record budgeting.

R4.1 showed retrieved longitudinal records being cut mid-text by shared-budget
``_fit_text`` truncation. These tests pin the replacement behaviour: whole
records only, user boundaries first, and an explicit omission log.
"""

import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest

from psyche.conversation.exploration import ExplorationState
from psyche.conversation.orchestrator import ConversationOrchestrator, _fit_blocks
from psyche.storage import database as database_module
from psyche.storage.database import Database

BOUNDARY_TEXT = (
    "Do not suggest breathing exercises during panic; the user finds body-focus "
    "instructions overwhelming and asked for grounding by naming objects instead."
)
DETAIL_TEXTS = [
    "A synthetic detail record about a work deadline that recurs every quarter and feels heavy.",
    "A synthetic detail record about a weekly family call that often ends in tension.",
    "A synthetic detail record about sleep timing that shifts on weekends.",
    "A synthetic detail record about a hobby the user returns to when energy allows.",
]


@pytest.fixture
def db(tmp_path, monkeypatch):
    # These cases exercise prompt assembly with real SQL and synthetic evidence.
    # Durable storage and restart have their own integration gates.
    engine = SimpleNamespace(connect=lambda _path: sqlite3.connect(":memory:"))
    monkeypatch.setattr(database_module, "sqlcipher_module", lambda: engine)
    monkeypatch.setattr(database_module, "load_or_create_key", lambda _path: b"L" * 32)
    with closing(Database(tmp_path)) as database:
        yield database


class _ScriptedEmbeddings:
    provider_id = "scripted-local"
    model_id = "synthetic-v1"

    def embed(self, text):
        return [1.0, 0.0]


def _config(*, exploration_tokens=1000, active_tokens=400, recent_tokens=500,
            safety_tokens=1200):
    return SimpleNamespace(
        context=SimpleNamespace(
            max_recent_messages=10, recent_conversation_tokens=recent_tokens,
            profile_tokens=0, retrieved_memories_tokens=200,
            active_context_tokens=active_tokens, exploration_tokens=exploration_tokens,
            safety_instructions_tokens=safety_tokens, methodology_tokens=2000,
        ),
        retrieval=SimpleNamespace(
            weights=None, max_memories=8, semantic_enabled=False,
            lexical_weight=1.0, semantic_weight=0.0,
        ),
        embeddings=None,
        longitudinal=SimpleNamespace(enabled=True),
    )


def test_fit_blocks_keeps_records_whole_and_prioritises_boundaries():
    blocks = [
        {"id": "detail-1", "priority": 3, "text": DETAIL_TEXTS[0]},
        {"id": "boundary-1", "priority": 0, "text": BOUNDARY_TEXT},
        {"id": "detail-2", "priority": 3, "text": DETAIL_TEXTS[1]},
    ]
    content, omissions = _fit_blocks("Header:", blocks, 70, section="exploration")

    assert BOUNDARY_TEXT in content
    assert DETAIL_TEXTS[0] not in content
    assert DETAIL_TEXTS[1] not in content
    # No record is ever cut mid-render.
    assert not any(text[:40] in content and text not in content for text in DETAIL_TEXTS)
    assert "[content truncated" not in content
    assert {item["record_id"] for item in omissions} == {"detail-1", "detail-2"}
    assert all(item["section"] == "exploration" for item in omissions)
    assert all(item["reason"] for item in omissions)


def test_fit_blocks_records_disabled_section_reason():
    content, omissions = _fit_blocks(
        "Header:", [{"id": "x", "priority": 1, "text": "text"}], 0, section="memories",
    )
    assert content == ""
    assert omissions == [{
        "section": "memories", "record_id": "x",
        "reason": "section budget disabled", "priority": 1,
    }]


def test_exploration_prompt_blocks_order_boundaries_and_answers_first():
    state = ExplorationState(
        topic="Work stress",
        disclosures=[{"text": "The user dreads Sunday evenings.", "source_message_id": "m1"}],
        boundaries=["No breathing exercises."],
        boundary_items=[{"text": "Ask before suggesting body scans.", "source_message_id": "m2"}],
        answered_questions=["Does the user want advice? No."],
        unresolved_questions=["What changed at work?"],
        conversational_move="explore",
    )
    blocks = state.to_prompt_blocks()
    # Boundaries are strictly first; working state and previous answers share the
    # next tier so the topic is not dropped before them.
    assert [priority for priority, _key, _text in blocks] == [0, 0, 1, 1, 1, 2, 3]
    keys = [key for _priority, key, _text in blocks]
    assert keys[:2] == ["boundaries", "boundary_items"]
    assert {"topic", "disclosures", "answered_questions"} <= set(keys[:5])
    # Legacy prompt text keeps its historical ordering and full content.
    legacy = state.to_prompt_text()
    assert legacy.startswith("Current topic: Work stress")
    assert "User boundaries: No breathing exercises." in legacy
    assert "Answered questions: Does the user want advice? No." in legacy


def test_orchestrator_omits_longitudinal_records_atomically_with_reasons(db):
    session_id = db.create_session()
    source_id = db.add_message(session_id, "user", "Synthetic evidence for budgeting.")
    db.upsert_longitudinal_item(
        item_id="boundary-1", session_id=session_id, category="boundary",
        content=BOUNDARY_TEXT, epistemic_status="user_reported",
        source_message_ids=[source_id], topic="panic",
    )
    for index, text in enumerate(DETAIL_TEXTS):
        db.upsert_longitudinal_item(
            item_id=f"detail-{index}", session_id=session_id, category="disclosure",
            content=text, epistemic_status="user_reported",
            source_message_ids=[source_id], topic="misc",
        )
    db.embedding_provider = _ScriptedEmbeddings()

    orchestrator = ConversationOrchestrator(db, object(), _config(exploration_tokens=170))
    messages = orchestrator._conversation_messages(
        session_id, "synthetic budget query", current_message_id="current-user-id",
    )
    assembled = "\n".join(message.content for message in messages)
    evidence = next(
        message.content for message in messages
        if "Stored context for reference only" in message.content
    )

    assert BOUNDARY_TEXT in evidence
    omitted_ids = {
        item["record_id"] for item in orchestrator.last_context_omissions
        if item["section"] == "exploration"
    }
    assert omitted_ids
    for index, text in enumerate(DETAIL_TEXTS):
        if text in evidence:
            continue
        assert text[:40] not in evidence  # no partial record
        assert f"longitudinal:detail-{index}" in omitted_ids
    assert "[content truncated" not in evidence


def test_active_context_boundary_is_included_before_other_records(db):
    session_id = db.create_session()
    db.create_active_context("ongoing_concern", DETAIL_TEXTS[0])
    db.create_active_context("goal", DETAIL_TEXTS[1])
    boundary_id = db.create_active_context("boundary", BOUNDARY_TEXT)

    orchestrator = ConversationOrchestrator(db, object(), _config(active_tokens=160))
    messages = orchestrator._conversation_messages(session_id, "synthetic query")
    assembled = "\n".join(message.content for message in messages)

    assert BOUNDARY_TEXT in assembled
    omissions = [
        item for item in orchestrator.last_context_omissions
        if item["section"] == "active_context"
    ]
    assert any(item["record_id"] != boundary_id for item in omissions)
    assert all(item["reason"] for item in omissions)


def test_current_turn_truncation_is_recorded(db):
    session_id = db.create_session()
    long_turn = "synthetic " * 600

    orchestrator = ConversationOrchestrator(db, object(), _config(recent_tokens=40))
    orchestrator._conversation_messages(session_id, long_turn, current_message_id="current-id")

    assert any(
        item["section"] == "recent_conversation"
        and item["record_id"] == "current-id"
        and "truncated" in item["reason"]
        for item in orchestrator.last_context_omissions
    )


def test_system_policy_is_complete_in_assembled_payload_and_impossible_budget_rejected(db):
    session_id = db.create_session()

    from psyche.conversation.prompts import SYSTEM_PROMPT
    from psyche.conversation.orchestrator import _estimate_tokens

    config = _config(
        safety_tokens=_estimate_tokens(SYSTEM_PROMPT),
        active_tokens=0, exploration_tokens=0, recent_tokens=100,
    )
    orchestrator = ConversationOrchestrator(db, object(), config)
    messages = orchestrator._conversation_messages(session_id, "synthetic query")
    assert SYSTEM_PROMPT in messages[0].content
    assert "Do not treat silence or disconnection as evidence that the person is safe." in messages[0].content
    assert not any(item["record_id"] == "safety_policy" for item in orchestrator.last_context_omissions)

    impossible = ConversationOrchestrator(db, object(), _config(safety_tokens=10))
    with pytest.raises(ValueError, match="mandatory system safety policy"):
        impossible._conversation_messages(session_id, "synthetic query")
