from psyche.conversation.exploration import (
    ExplorationState,
    invalidate_for_topic_change,
    merge_exploration_state,
    sanitize_exploration_evidence,
)
from psyche.config import ContextConfig
from psyche.conversation.orchestrator import _fit_text
from psyche.conversation.prompts import METHODOLOGY_SELECTION_INSTRUCTIONS, methodology_selection_prompt


def test_default_methodology_budget_fits_auto_instructions():
    assert ContextConfig().methodology_tokens == 2000
    prompt = methodology_selection_prompt()
    assert _fit_text(prompt, 2000) == prompt
    assert "Exploration state maintenance" in prompt
    assert "topic_changed" in METHODOLOGY_SELECTION_INSTRUCTIONS


def test_provided_fields_retain_omitted_values_and_empty_does_not_clear_accumulated_fields():
    previous = ExplorationState(
        topic="munkahelyi stressz",
        objective="explore work stress",
        disclosures=[{"text": "I feel overlooked", "source_message_id": "m1"}],
        boundaries=["no advice"],
        provided_fields={"topic", "objective", "disclosures", "boundaries"},
    )
    omitted = ExplorationState(topic="munkahelyi stressz", provided_fields={"topic"})
    merged = merge_exploration_state(previous, omitted)
    assert merged.objective == "explore work stress"
    assert merged.disclosures == previous.disclosures
    assert merged.boundaries == ["no advice"]

    cleared = ExplorationState(
        topic="munkahelyi stressz",
        disclosures=[],
        provided_fields={"topic", "disclosures"},
    )
    merged_cleared = merge_exploration_state(previous, cleared)
    assert merged_cleared.disclosures == previous.disclosures
    assert merged_cleared.boundaries == previous.boundaries


def test_provided_fields_survive_normalization_and_restart():
    state = ExplorationState(
        topic="work stress",
        objective="explore",
        disclosures=[{"text": "details", "source_message_id": "m1"}],
        provided_fields={"topic", "objective", "disclosures"},
    )
    dumped = state.model_dump()
    assert "provided_fields" in dumped
    assert "established_disclosures" not in dumped
    assert "current_topic" not in dumped
    reloaded = ExplorationState.from_value(dumped)
    assert reloaded.provided_fields == {"topic", "objective", "disclosures"}
    assert reloaded.disclosures[0]["text"] == state.disclosures[0]["text"]
    assert reloaded.disclosures[0]["source_message_id"] == "m1"


def test_canonical_serialization_accepts_legacy_aliases_on_input():
    legacy = {
        "established_disclosures": [{"text": "legacy disclosure", "source_id": "m9"}],
        "questions_answered": ["q1"],
        "user_boundaries": ["boundary"],
        "tentative_hypotheses": [{"text": "legacy hyp", "supporting_ids": ["m9"]}],
    }
    state = ExplorationState.from_value(legacy)
    assert state.disclosures[0]["text"] == "legacy disclosure"
    assert state.answered_questions == ["q1"]
    assert state.boundaries == ["boundary"]
    assert state.hypotheses[0]["text"] == "legacy hyp"
    dumped = state.model_dump()
    assert set(dumped) == {
        "topic", "topic_changed", "topic_relation", "topic_relation_source_message_id",
        "objective", "disclosures",
        "answered_questions", "unresolved_questions", "question_items",
        "rejected_hypotheses", "unresolved_concerns", "hypotheses", "exercises", "conversational_move",
        "boundaries", "boundary_items", "invalidated", "provided_fields",
    }


def test_topic_string_difference_does_not_erase_state():
    previous = ExplorationState(
        topic="work stress",
        disclosures=[{"text": "established work disclosure", "source_message_id": "m1"}],
        hypotheses=[{"text": "work hypothesis", "supporting_ids": ["m1"], "uncertainty": 0.4}],
        boundaries=["no advice"],
        provided_fields={"topic", "disclosures", "hypotheses", "boundaries"},
    )
    current = ExplorationState(
        topic="stress at work",
        disclosures=[{"text": "new work disclosure", "source_message_id": "m2"}],
        boundaries=["no advice"],
        provided_fields={"topic", "disclosures", "boundaries"},
    )
    result = invalidate_for_topic_change(previous, current, topic_changed=False)
    assert result.disclosures == current.disclosures
    assert result.hypotheses == current.hypotheses


def test_explicit_topic_change_preserves_new_disclosures_and_boundaries():
    previous = ExplorationState(
        topic="work stress",
        disclosures=[{"text": "old disclosure", "source_message_id": "m1"}],
        boundaries=["no advice", "English and Hungarian are okay"],
        provided_fields={"topic", "disclosures", "boundaries"},
    )
    current = ExplorationState(
        topic="family relationships",
        disclosures=[{"text": "new family disclosure", "source_message_id": "m2"}],
        boundaries=[],
        topic_changed=True,
        provided_fields={"topic", "disclosures", "topic_changed"},
    )
    result = invalidate_for_topic_change(previous, current, topic_changed=True)
    assert result.topic == "family relationships"
    assert result.disclosures == current.disclosures
    assert result.boundaries == previous.boundaries
    assert result.topic_changed is False
    assert result.invalidated is False


def test_invalid_source_ids_are_sanitized():
    state = ExplorationState(
        disclosures=[
            {"text": "valid", "source_message_id": "m1"},
            {"text": "source:m2"},
        ],
        hypotheses=[{"text": "hyp", "supporting_ids": ["m2", "m3"]}],
        provided_fields={"disclosures", "hypotheses"},
    )
    cleaned = sanitize_exploration_evidence(state, ["m1", "m3"])
    assert cleaned.disclosures[0]["source_message_id"] == "m1"
    assert len(cleaned.disclosures) == 1
    assert cleaned.hypotheses[0]["supporting_ids"] == ["m3"]


def test_multilingual_and_mixed_topic_state_round_trips():
    state = ExplorationState(
        topic="Vegyes nyelvű kapcsolati minta",
        objective="Explore recurring relationship pattern",
        disclosures=[{"text": "Sometimes English, néha magyarul", "source_message_id": "m1"}],
        boundaries=["Kérlek, ne adj tanácsot"],
        provided_fields={"topic", "objective", "disclosures", "boundaries"},
    )
    reloaded = ExplorationState.from_value(state.model_dump())
    assert reloaded.topic == state.topic
    assert reloaded.boundaries == state.boundaries
    assert reloaded.disclosures[0]["text"] == state.disclosures[0]["text"]
    assert reloaded.disclosures[0]["source_message_id"] == "m1"
