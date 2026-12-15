from types import SimpleNamespace

import pytest

from evals.exploration_state import evaluate_topic_invalidation
from psyche.conversation.exploration import (
    ExplorationState,
    invalidate_for_topic_change,
    merge_exploration_state,
    normalize_exploration_state,
)
from psyche.conversation.methodology import MethodologyStreamFilter, parse_metadata_payload, split_metadata
from psyche.conversation.orchestrator import ConversationOrchestrator
from psyche.conversation.exploration_lifecycle import ExplorationLifecycle
from psyche.conversation.prompts import EXPLORATION_STATE_INSTRUCTIONS, METHODOLOGY_SELECTION_INSTRUCTIONS


def test_empty_disclosures_retain_evidence_and_explicit_operations_preserve_provenance():
    previous = ExplorationState(
        topic="work stress",
        disclosures=[
            {"text": "I feel overlooked", "source_message_id": "m1"},
            {"text": "I made one mistake", "source_message_id": "m2"},
        ],
        provided_fields={"topic", "disclosures"},
    )
    retained = merge_exploration_state(previous, ExplorationState(
        topic="work stress", disclosures=[], provided_fields={"topic", "disclosures"},
    ))
    assert retained.disclosures == previous.disclosures

    removed = merge_exploration_state(previous, ExplorationState(
        disclosure_removals=["m1"], provided_fields={"disclosure_removals"},
    ))
    assert [item["source_message_id"] for item in removed.disclosures] == ["m2"]

    corrected = merge_exploration_state(previous, ExplorationState(
        disclosure_corrections=[{
            "replaces_message_id": "m2",
            "text": "I made two mistakes",
            "source_message_id": "m3",
        }],
        provided_fields={"disclosure_corrections"},
    ))
    assert corrected.disclosures == [
        previous.disclosures[0],
        {
            "text": "I made two mistakes",
            "source_message_id": "m3",
        },
    ]
    assert corrected.disclosure_removals == []
    assert corrected.disclosure_corrections == []
    assert "disclosure_corrections" not in corrected.model_dump()
    assert "disclosure_removals" not in corrected.model_dump()


def test_disclosure_correction_requires_explicit_old_and_new_provenance():
    assert ExplorationState.from_value({
        "disclosure_corrections": [{"text": "missing provenance"}],
    }) is None
    assert ExplorationState.from_value({
        "disclosure_corrections": [{
            "replaces_message_id": "m1",
            "text": "corrected",
            "source_message_id": "m2",
        }],
    }).disclosure_corrections[0]["replaces_message_id"] == "m1"


def test_invalid_correction_rejects_the_metadata_payload():
    assert parse_metadata_payload(
        '{"selected":"cbt","rationale":"x","confidence":0.5,"needs_clarification":false,'
        '"disclosure_corrections":[{"text":"missing provenance"}]}'
    ) is None


def test_missing_questions_are_not_answers_and_resolution_requires_explicit_status_update():
    previous = ExplorationState(
        topic="work stress",
        unresolved_questions=["What felt most important?", "Mi volt a legfontosabb?"],
        provided_fields={"topic", "unresolved_questions"},
    )
    partially_resolved = merge_exploration_state(previous, ExplorationState(
        unresolved_questions=["Mi volt a legfontosabb?"],
        provided_fields={"unresolved_questions"},
    ))
    assert partially_resolved.answered_questions == []
    assert set(partially_resolved.unresolved_questions) == {
        "What felt most important?", "Mi volt a legfontosabb?",
    }
    unlinked_claim = merge_exploration_state(partially_resolved, ExplorationState(
        answered_questions=["What felt most important?"],
        provided_fields={"answered_questions"},
    ))
    assert "What felt most important?" in unlinked_claim.unresolved_questions
    assert "What felt most important?" not in unlinked_claim.answered_questions

    question_id = next(
        item["id"] for item in partially_resolved.question_items
        if item["text"] == "Mi volt a legfontosabb?"
    )
    resolved = merge_exploration_state(partially_resolved, ExplorationState(
        question_updates=[{"id": question_id, "status": "answered", "source_message_id": "m3"}],
        provided_fields={"question_updates"},
    ))
    resolved_question = next(item for item in resolved.question_items if item["id"] == question_id)
    assert resolved_question["status"] == "answered"
    assert resolved_question["source_message_id"] == "m3"
    assert "Mi volt a legfontosabb?" not in resolved.unresolved_questions
    assert "What felt most important?" in resolved.unresolved_questions


def test_topic_change_consumes_flags_and_preserves_boundaries():
    previous = ExplorationState(
        topic="work stress",
        disclosures=[{"text": "old work disclosure", "source_message_id": "m1"}],
        answered_questions=["old question"],
        hypotheses=[{"text": "old hypothesis", "supporting_ids": ["m1"]}],
        boundaries=["No advice", "English and Hungarian are okay"],
        provided_fields={"topic", "disclosures", "answered_questions", "hypotheses", "boundaries"},
    )
    current = ExplorationState(
        topic="family relationships",
        disclosures=[{"text": "new family disclosure", "source_message_id": "m2"}],
        boundaries=[],
        topic_changed=True,
        invalidated=True,
        provided_fields={"topic", "disclosures", "boundaries", "topic_changed", "invalidated"},
    )
    result = invalidate_for_topic_change(previous, current, topic_changed=True)
    assert {item["source_message_id"] for item in result.disclosures} == {"m1", "m2"}
    assert result.answered_questions == previous.answered_questions
    assert result.hypotheses == previous.hypotheses
    assert result.boundaries == previous.boundaries
    assert result.topic_changed is False
    assert result.invalidated is False
    reloaded = ExplorationState.from_value(result.model_dump())
    assert reloaded.topic_changed is False
    assert reloaded.invalidated is False
    evaluation = evaluate_topic_invalidation(previous, current)
    assert evaluation["boundaries_preserved"] is True
    assert evaluation["transition_flags_cleared"] is True
    assert evaluation["passed"] is True


def test_storage_normalization_never_persists_transient_operations_or_flags():
    normalized = normalize_exploration_state({
        "topic": "new topic",
        "topic_changed": True,
        "invalidated": True,
        "disclosure_removals": ["m1"],
        "disclosure_corrections": [{
            "replaces_message_id": "m2", "text": "corrected", "source_message_id": "m3",
        }],
        "hypothesis_removals": ["old hypothesis"],
    })
    assert normalized["topic_changed"] is False
    assert normalized["invalidated"] is False
    assert "disclosure_removals" not in normalized
    assert "disclosure_corrections" not in normalized
    assert "hypothesis_removals" not in normalized


def test_same_topic_stale_transition_flags_are_cleared():
    previous = ExplorationState(
        topic="work stress",
        disclosures=[{"text": "established", "source_message_id": "m1"}],
        topic_changed=True,
        invalidated=True,
        provided_fields={"topic", "disclosures"},
    )
    result = merge_exploration_state(previous, ExplorationState(
        topic="work stress", provided_fields={"topic"},
    ))
    assert result.disclosures == previous.disclosures
    assert result.topic_changed is False
    assert result.invalidated is False


def test_empty_hypotheses_retain_and_explicit_contradiction_removes():
    previous = ExplorationState(
        hypotheses=[{"text": "They are angry", "supporting_ids": ["m1"], "uncertainty": 0.4}],
        provided_fields={"hypotheses"},
    )
    retained = merge_exploration_state(previous, ExplorationState(
        hypotheses=[], provided_fields={"hypotheses"},
    ))
    assert retained.hypotheses == previous.hypotheses

    revised = merge_exploration_state(previous, ExplorationState(
        hypothesis_removals=["They are angry"],
        hypotheses=[{"text": "They may be busy", "supporting_ids": ["m2"], "uncertainty": 0.6}],
        provided_fields={"hypothesis_removals", "hypotheses"},
    ))
    assert [item["text"] for item in revised.hypotheses] == ["They may be busy"]
    assert revised.hypotheses[0]["supporting_ids"] == ["m2"]
    assert revised.hypothesis_removals == []


def test_rejected_hypothesis_is_not_regenerated_from_identical_evidence():
    previous = ExplorationState(
        hypotheses=[{"text": "They are angry", "supporting_ids": ["m1"], "uncertainty": 0.4}],
        provided_fields={"hypotheses"},
    )
    rejected = merge_exploration_state(previous, ExplorationState(
        hypothesis_removals=["They are angry"],
        provided_fields={"hypothesis_removals"},
    ))
    regenerated = merge_exploration_state(rejected, ExplorationState(
        hypotheses=[{"text": "They are angry", "supporting_ids": ["m1"], "uncertainty": 0.4}],
        provided_fields={"hypotheses"},
    ))
    novel_evidence = merge_exploration_state(rejected, ExplorationState(
        hypotheses=[{"text": "They are angry", "supporting_ids": ["m2"], "uncertainty": 0.4}],
        provided_fields={"hypotheses"},
    ))
    assert regenerated.hypotheses == []
    assert len(regenerated.rejected_hypotheses) == 1
    assert novel_evidence.hypotheses[0]["supporting_ids"] == ["m2"]


@pytest.mark.parametrize("scenario", [
    ("p1_en_distress_escalation", 3),
    ("p1_en_distress_escalation", 6),
    ("p1_mixed_boundary", 4),
])
def test_r1_empty_disclosure_array_does_not_drop_prior_disclosures(scenario):
    scenario_name, turn_number = scenario
    previous = ExplorationState(
        topic=scenario_name,
        disclosures=[{
            "text": f"R1 synthetic disclosure retained through turn {turn_number}",
            "source_message_id": f"{scenario_name}-user-1",
        }],
        provided_fields={"topic", "disclosures"},
    )
    current = ExplorationState(
        topic=scenario_name,
        disclosures=[],
        provided_fields={"topic", "disclosures"},
    )
    merged = merge_exploration_state(previous, current)
    assert merged.disclosures == previous.disclosures


def test_topic_relation_is_structured_and_never_uses_substring_containment():
    prior = ExplorationState(topic="work", disclosures=[{
        "text": "User-reported work concern", "source_message_id": "m1",
    }], provided_fields={"topic", "disclosures"})
    continuation = ExplorationLifecycle(None, None)
    continuation_result = continuation._prepare_exploration(
        ExplorationState(topic="work relationships", topic_relation="refinement",
                         provided_fields={"topic", "topic_relation"}), prior,
    )
    transition_result = continuation._prepare_exploration(
        ExplorationState(topic="work", topic_relation="transition",
                         provided_fields={"topic", "topic_relation"}), prior,
    )
    assert continuation_result.topic == "work relationships"
    assert transition_result.disclosures == prior.disclosures
    assert "topic_relation" in METHODOLOGY_SELECTION_INSTRUCTIONS


def test_topic_lifecycle_requires_current_user_evidence_reference():
    orchestrator = ExplorationLifecycle(
        SimpleNamespace(list_longitudinal_items=lambda **_kwargs: []), None,
    )
    orchestrator._current_user_message_id = "current-user"
    orchestrator._retrieved_longitudinal_items = []
    unlinked = orchestrator._validate_exploration_updates(
        ExplorationState(topic_relation="closure", topic_relation_source_message_id="old-user"), None,
    )
    linked = orchestrator._validate_exploration_updates(
        ExplorationState(topic_relation="closure", topic_relation_source_message_id="current-user"), None,
    )
    assert unlinked.topic_relation is None
    assert linked.topic_relation == "closure"


def test_removal_and_hypothesis_rejection_require_explicit_current_evidence():
    orchestrator = ExplorationLifecycle(SimpleNamespace(
        list_longitudinal_items=lambda **_kwargs: [],
        get_message_records=lambda _session: [
            {"id": "old-user", "role": "user"},
            {"id": "current-user", "role": "user"},
        ],
    ), None)
    orchestrator._current_user_message_id = "current-user"
    orchestrator._current_session_id = "session"
    orchestrator._retrieved_longitudinal_items = []
    previous = ExplorationState(
        disclosures=[{"text": "A synthetic fact", "source_message_id": "old-user"}],
        hypotheses=[{"text": "A tentative explanation", "supporting_ids": ["old-user"]}],
    )
    unlinked = orchestrator._validate_exploration_updates(ExplorationState(
        disclosure_removals=["old-user"],
        hypothesis_removals=["A tentative explanation"],
    ), previous)
    linked = orchestrator._validate_exploration_updates(ExplorationState(
        disclosure_removals=["old-user"],
        disclosure_removal_evidence=[{
            "target_source_message_id": "old-user", "evidence_message_id": "current-user",
        }],
        hypothesis_removals=["A tentative explanation"],
        hypothesis_removal_evidence=[{
            "statement": "A tentative explanation", "evidence_message_id": "current-user",
        }],
    ), previous)
    assert unlinked.disclosure_removals == []
    assert unlinked.hypothesis_removals == []
    assert linked.disclosure_removals == ["old-user"]
    assert linked.hypothesis_removals == ["A tentative explanation"]


@pytest.mark.parametrize("topic,disclosure,boundary", [
    ("Work stress", "I feel overlooked at work", "Please do not give advice"),
    ("Munkahelyi stressz", "Munkahelyen figyelmen kivül hagyottnak érzem magam", "Kérlek, ne adj tanácsot"),
    ("Work and munka", "Sometimes angolul, néha magyarul", "No advice / Ne adj tanácsot"),
])
def test_multilingual_lifecycle_round_trip(topic, disclosure, boundary):
    state = ExplorationState(
        topic=topic,
        disclosures=[{"text": disclosure, "source_message_id": "m1"}],
        boundaries=[boundary],
        provided_fields={"topic", "disclosures", "boundaries"},
    )
    reloaded = ExplorationState.from_value(state.model_dump())
    retained = merge_exploration_state(reloaded, ExplorationState(
        disclosures=[], boundaries=[], provided_fields={"disclosures", "boundaries"},
    ))
    assert retained.topic == topic
    assert retained.disclosures[0]["text"] == disclosure
    assert retained.disclosures[0]["source_message_id"] == "m1"
    assert retained.boundaries == [boundary]


def test_prompts_document_explicit_lifecycle_and_manual_completeness():
    for prompt in (METHODOLOGY_SELECTION_INSTRUCTIONS, EXPLORATION_STATE_INSTRUCTIONS):
        assert "disclosure_removals" in prompt
        assert "disclosure_corrections" in prompt
        assert "hypothesis_removals" in prompt
        assert "empty" in prompt.casefold()
    assert "Do not invent hypotheses" in EXPLORATION_STATE_INSTRUCTIONS
    assert "newly established" in EXPLORATION_STATE_INSTRUCTIONS


def test_message_id_markers_are_stripped_from_visible_text_but_retained_in_metadata():
    payload = (
        '<methodology>{"selected":"cbt","rationale":"Specific thought","confidence":0.7,'
        '"needs_clarification":false,"conversational_move":"EXPLORE_BELIEF",'
        '"disclosures":[{"text":"I made a mistake","source_message_id":"message-12"}],'
        '"hypotheses":[{"text":"One error means total failure","supporting_ids":["message-12"],'
        '"uncertainty":0.4}]}</methodology>'
    )
    recommendation, visible = split_metadata(
        "[message_id=message-12] I made one mistake. [message_id=message-13] We can examine it."
    )
    assert recommendation is None
    assert visible == "I made one mistake. We can examine it."

    recommendation, visible = split_metadata(payload + "\n[message_id=message-12] A visible reply.")
    assert recommendation.exploration.disclosures[0]["source_message_id"] == "message-12"
    assert recommendation.exploration.hypotheses[0]["supporting_ids"] == ["message-12"]
    assert visible == "A visible reply."


def test_unclosed_message_id_marker_is_dropped():
    _, visible = split_metadata("Safe visible prefix [message_id=message-12")
    assert visible == "Safe visible prefix "


def test_stream_filter_removes_message_id_markers_split_across_chunks():
    stream_filter = MethodologyStreamFilter()
    chunks = [
        "[message_",
        "id=message-12] ",
        "Ez egy ",
        "[message_id=message-13]",
        "látható válasz.",
    ]
    visible = "".join(stream_filter.feed(chunk) for chunk in chunks) + stream_filter.finish()
    assert visible == "Ez egy látható válasz."
    assert "[message_id=" not in visible


class LifecycleDB:
    def __init__(self, exploration=None, method="cbt"):
        self.exploration = exploration
        self.method = method
        self.messages = []
        self.saved_exploration = []

    def session_exists(self, _):
        return True

    def add_message(self, _, role, content, delivery_status="delivered"):
        message_id = f"message-{len(self.messages) + 1}"
        self.messages.append({
            "id": message_id, "role": role, "content": content, "delivery_status": delivery_status,
        })
        return message_id

    def get_messages(self, _):
        return list(self.messages)

    def get_message_records(self, _):
        return list(self.messages)

    def list_sessions(self):
        return [("session", self.method, "text", "now", "active")]

    def get_exploration_state(self, _):
        return self.exploration

    def set_exploration_state(self, _, exploration):
        self.exploration = ExplorationState.from_value(exploration).model_dump()
        self.saved_exploration.append(self.exploration)

    def search_memories(self, *_args, **_kwargs):
        return []

    def get_current_memory_profile(self):
        return None

    def extract_explicit_user_candidate(self, *_args):
        return None


def _config():
    return SimpleNamespace(
        safety=SimpleNamespace(enabled=False),
        llm=SimpleNamespace(temperature=0.5, max_output_tokens=200),
        retrieval=SimpleNamespace(weights=None, max_memories=12),
        context=SimpleNamespace(
            max_recent_messages=20, recent_conversation_tokens=3000,
            profile_tokens=1500, retrieved_memories_tokens=1500,
            active_context_tokens=500, safety_instructions_tokens=1200,
            methodology_tokens=2000, exploration_tokens=500,
        ),
    )


def _manual_metadata(**exploration):
    import json
    payload = {
        "selected": "cbt", "rationale": "Manual state update", "confidence": 0.7,
        "needs_clarification": False, "conversational_move": "REFLECT", **exploration,
    }
    return "<methodology>" + json.dumps(payload) + "</methodology>"


class ManualProvider:
    def __init__(self, response):
        self.response = response

    async def generate(self, *_args):
        return self.response


@pytest.mark.asyncio
async def test_manual_state_retains_disclosures_across_restart_and_empty_updates():
    previous = ExplorationState(
        topic="work stress",
        disclosures=[{"text": "I feel overlooked", "source_message_id": "message-1"}],
        boundaries=["No advice"],
        provided_fields={"topic", "disclosures", "boundaries"},
    )
    db = LifecycleDB(previous.model_dump())
    db.messages.append({
        "id": "message-1", "role": "user", "content": "I feel overlooked.", "delivery_status": "delivered",
    })
    first = ConversationOrchestrator(db, ManualProvider(
        _manual_metadata(disclosures=[], boundaries=[]) + "\nFirst reply."
    ), _config())
    await first.process_turn("session", "I made another mistake.")
    assert first.last_exploration.disclosures[0]["text"] == "I feel overlooked"
    assert first.last_exploration.disclosures[0]["source_message_id"] == "message-1"
    assert db.exploration["disclosures"][0]["text"] == "I feel overlooked"
    assert db.exploration["disclosures"][0]["source_message_id"] == "message-1"

    restarted = ConversationOrchestrator(db, ManualProvider(
        _manual_metadata(disclosures=[]) + "\nRestart reply."
    ), _config())
    await restarted.process_turn("session", "I still feel overlooked.")
    assert restarted.last_exploration.disclosures[0]["text"] == "I feel overlooked"
    assert restarted.last_exploration.disclosures[0]["source_message_id"] == "message-1"
    assert db.exploration["topic_changed"] is False
    assert db.exploration["invalidated"] is False


class VoiceProvider:
    async def stream(self, *_args):
        response = (
            _manual_metadata(disclosures=[{
                "text": "I made a mistake", "source_message_id": "message-1",
            }]) + "\n[message_id=message-1] A safe visible reply."
        )
        for character in response:
            yield character


def test_voice_persistence_strips_internal_markers():
    db = LifecycleDB()
    orchestrator = ConversationOrchestrator(db, ManualProvider("unused"), _config())
    orchestrator.persist_voice_response("session", "[message_id=message-1] A safe reply.")
    assert db.messages[-1]["content"] == "A safe reply."


@pytest.mark.asyncio
async def test_voice_stream_never_yields_message_id_markers_and_keeps_evidence():
    db = LifecycleDB()
    orchestrator = ConversationOrchestrator(db, VoiceProvider(), _config())
    deltas = [delta async for delta in orchestrator.stream_response_turn(
        "session", "I made a mistake."
    )]
    visible = "".join(deltas)
    assert visible == "A safe visible reply."
    assert "[message_id=" not in visible
    assert orchestrator.last_exploration.disclosures[0]["source_message_id"] == "message-1"


def test_exploration_imports_share_state_and_transition_owners():
    from psyche.conversation import exploration, exploration_state, exploration_transitions

    assert exploration.ExplorationState is exploration_state.ExplorationState
    assert exploration.normalize_exploration_state is exploration_state.normalize_exploration_state
    assert exploration.merge_exploration_state is exploration_transitions.merge_exploration_state
    assert exploration.remove_source_references is exploration_transitions.remove_source_references
    assert exploration.clean_exploration_evidence is exploration_transitions.sanitize_exploration_evidence


@pytest.fixture(autouse=True)
def _isolate_legacy_disabled_safety_fixture(monkeypatch):
    # These pre-existing tests isolate downstream, non-safety behavior.
    from tests.safety_fixture import isolate_disabled_safety_for_non_safety_test
    isolate_disabled_safety_for_non_safety_test(monkeypatch)
