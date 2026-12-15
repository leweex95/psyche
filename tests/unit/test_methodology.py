from types import SimpleNamespace

import pytest

from psyche.conversation.methodology import (
    MethodologyStreamFilter,
    default_recommendation,
    parse_metadata_payload,
    recommendation_from_state,
    split_metadata,
)
from psyche.conversation.orchestrator import ConversationOrchestrator


def _metadata(selected="cbt", objective="A specific current concern", rationale="Short reason",
              confidence=0.8, needs_clarification=False):
    return (
        '<methodology>{"selected":"' + selected + '","rationale":"' + rationale +
        '","confidence":' + str(confidence) + ',"needs_clarification":' +
        str(needs_clarification).lower() + ',"objective":"' + objective + '"}</methodology>'
    )


class MethodologyDB:
    def __init__(self, method="auto", state=None):
        self.method = method
        self.state = dict(state) if state else None
        self.messages = []
        self.saved = []
        self.search_calls = []

    def session_exists(self, _session_id):
        return True

    def add_message(self, _session_id, role, content, delivery_status="delivered"):
        self.messages.append({"role": role, "content": content, "delivery_status": delivery_status})
        return f"message-{len(self.messages)}"

    def get_messages(self, _session_id):
        return list(self.messages)

    def list_sessions(self):
        return [("session", self.method, "text", "now", "active")]

    def get_methodology_state(self, _session_id):
        return dict(self.state) if self.state else None

    def set_methodology_state(self, session_id, objective, recommendation):
        self.saved.append((session_id, objective, recommendation))
        self.state = {
            "objective": objective,
            "selected": recommendation.selected,
            "rationale": recommendation.rationale,
            "confidence": recommendation.confidence,
            "needs_clarification": recommendation.needs_clarification,
        }

    def search_memories(self, query, *, limit, methodology, weights):
        self.search_calls.append((query, methodology))
        return []

    def get_current_memory_profile(self):
        return None

    def extract_explicit_user_candidate(self, _message_id, _text):
        return None


class ScriptedProvider:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def generate_structured(self, messages, response_model, max_output_tokens=None):
        from psyche.safety import SafetyAssessment
        assert response_model is SafetyAssessment
        return SafetyAssessment(classification="ordinary_distress", evidence=[], uncertainty=0.1)

    async def generate(self, messages, _temperature, _max_output_tokens):
        self.calls.append(messages)
        return self.responses.pop(0)

    async def stream(self, messages, _temperature, _max_output_tokens):
        self.calls.append(messages)
        for character in self.responses.pop(0):
            yield character


def _config():
    return SimpleNamespace(
        # These tests isolate methodology selection; dedicated safety tests
        # verify assessed-turn fail-closed behavior.
        safety=SimpleNamespace(enabled=True),
        llm=SimpleNamespace(temperature=0.5, max_output_tokens=200),
        retrieval=SimpleNamespace(weights=None, max_memories=12),
        context=SimpleNamespace(
            max_recent_messages=20, recent_conversation_tokens=3000,
            profile_tokens=1500, retrieved_memories_tokens=1500,
            active_context_tokens=500, safety_instructions_tokens=1200,
            methodology_tokens=2000,
        ),
    )


def test_split_metadata_returns_validated_metadata_and_removes_machine_block():
    recommendation, visible = split_metadata(_metadata(objective="Work criticism") + "\nVisible reply.")

    assert recommendation.selected == "cbt"
    assert recommendation.objective == "Work criticism"
    assert visible == "Visible reply."
    assert "<methodology>" not in visible


def test_split_metadata_accepts_supported_alias_and_multilingual_objective():
    recommendation, visible = split_metadata(
        _metadata(
            selected="schema-informed",
            objective="Ismétlődő kapcsolati minta, néha angolul és magyarul.",
            rationale="A recurring relationship pattern is the current focus.",
        ) + "\nEz a válasz."
    )

    assert recommendation.selected == "schema"
    assert recommendation.objective == "Ismétlődő kapcsolati minta, néha angolul és magyarul."
    assert visible == "Ez a válasz."


def test_invalid_metadata_is_stripped_and_rejected():
    for payload in (
        _metadata(selected="psychodynamic"),
        '<methodology>{"selected":"cbt"}</methodology>',
        "<methodology>not json</methodology>",
    ):
        recommendation, visible = split_metadata(payload + "\nStill visible.")
        assert recommendation is None
        assert visible == "Still visible."
        assert "<methodology>" not in visible


def test_missing_metadata_leaves_visible_text_unchanged():
    recommendation, visible = split_metadata("Ordinary reply.")
    assert recommendation is None
    assert visible == "Ordinary reply."


def test_metadata_is_removed_even_if_it_follows_visible_text():
    recommendation, visible = split_metadata("First part.\n" + _metadata() + "\nLast part.")

    assert recommendation.selected == "cbt"
    assert visible == "First part.\n\nLast part."


def test_invalid_previous_state_is_not_treated_as_valid_methodology():
    assert recommendation_from_state({"selected": "psychodynamic"}) is None
    assert recommendation_from_state(None) is None
    assert recommendation_from_state({
        "objective": "Old objective", "selected": "supportive",
        "rationale": "Fallback", "confidence": 0.4, "needs_clarification": True,
    }).selected == "supportive"


def test_long_previous_objective_does_not_invalidate_previous_method():
    recommendation = recommendation_from_state({
        "objective": "x" * 1000, "selected": "schema",
        "rationale": "Recurring pattern.", "confidence": 0.7,
        "needs_clarification": False,
    })

    assert recommendation.selected == "schema"
    assert len(recommendation.objective) == 300


def test_stream_filter_removes_metadata_split_across_chunks():
    stream_filter = MethodologyStreamFilter()
    chunks = [
        "<methodo",
        'logy>{"selected":"schema","rationale":"Ismétlődő minta","confidence":0.7,'
        '"needs_clarification":false,"objective":"Kapcsolati minta"}</methodology>',
        "\n",
        "Ez egy ",
        "válasz.",
    ]

    visible = "".join(stream_filter.feed(chunk) for chunk in chunks) + stream_filter.finish()

    assert visible == "Ez egy válasz."
    assert stream_filter.selection.selected == "schema"
    assert "<methodology>" not in visible


def test_stream_filter_preserves_plain_text_chunk_boundaries():
    stream_filter = MethodologyStreamFilter()

    assert stream_filter.feed("That sounds difficult. ") == "That sounds difficult. "
    assert stream_filter.feed("What felt most important?") == "What felt most important?"
    assert stream_filter.finish() == ""
    assert stream_filter.selection is None


def test_stream_filter_drops_unclosed_metadata_instead_of_leaking_it():
    stream_filter = MethodologyStreamFilter()

    assert stream_filter.feed('<methodology>{"selected":"cbt"') == ""
    assert stream_filter.finish() == ""
    assert stream_filter.selection is None


def test_parse_metadata_payload_requires_all_typed_fields():
    assert parse_metadata_payload('{"selected":"cbt"}') is None
    assert parse_metadata_payload('{"selected":"cbt","rationale":"x","confidence":0.5,'
                                  '"needs_clarification":false}').selected == "cbt"


@pytest.mark.asyncio
async def test_auto_uses_llm_metadata_and_persists_selection():
    db = MethodologyDB()
    provider = ScriptedProvider([
        _metadata(objective="Egy konkrét gondolat a szakmai alkalmatlanságról") + "\nVálasz magyarul."
    ])
    orchestrator = ConversationOrchestrator(db, provider, _config())

    answer = await orchestrator.process_turn(
        "session", "Úgy érzem, egy hiba miatt alkalmatlan vagyok a munkámban."
    )

    assert answer == "Válasz magyarul."
    assert "<methodology>" not in answer
    assert db.saved[-1][2].selected == "cbt"
    assert db.saved[-1][1] == "Egy konkrét gondolat a szakmai alkalmatlanságról"
    assert orchestrator.last_methodology.selected == "cbt"
    assert len(provider.calls) == 1
    system_prompt = provider.calls[0][0].content
    assert "Methodology selection (Auto)" in system_prompt
    assert "Previous methodology: none" in system_prompt
    assert "English, Hungarian" in system_prompt


@pytest.mark.asyncio
async def test_auto_reassesses_and_switches_when_needs_change():
    db = MethodologyDB(state={
        "objective": "Ismétlődő kapcsolati minta",
        "selected": "schema",
        "rationale": "Recurring relationship pattern.",
        "confidence": 0.7,
        "needs_clarification": False,
    })
    provider = ScriptedProvider([_metadata(
        selected="cbt",
        objective="Egy konkrét mostani gondolat",
        rationale="The current disclosure is a specific automatic thought.",
    ) + "\nNew response."])
    orchestrator = ConversationOrchestrator(db, provider, _config())

    answer = await orchestrator.process_turn(
        "session", "Ma azon gondolkodom, hogy egy hiba miatt teljesen alkalmatlan vagyok."
    )

    assert answer == "New response."
    assert db.saved[-1][2].selected == "cbt"
    assert orchestrator.last_methodology.selected == "cbt"
    system_prompt = provider.calls[0][0].content
    assert "Previous methodology: schema" in system_prompt
    assert "previous objective: Ismétlődő kapcsolati minta" in system_prompt


@pytest.mark.asyncio
async def test_missing_metadata_retains_previous_valid_methodology():
    db = MethodologyDB(state={
        "objective": "Recurring pattern",
        "selected": "schema",
        "rationale": "Recurring pattern.",
        "confidence": 0.7,
        "needs_clarification": False,
    })
    provider = ScriptedProvider(["Let us continue."])
    orchestrator = ConversationOrchestrator(db, provider, _config())

    answer = await orchestrator.process_turn("session", "A new detail about the same pattern.")

    assert answer == "Let us continue."
    assert db.saved == []
    assert orchestrator.last_methodology.selected == "schema"


@pytest.mark.asyncio
async def test_invalid_metadata_without_previous_state_defaults_to_supportive():
    db = MethodologyDB()
    provider = ScriptedProvider([_metadata(selected="psychodynamic") + "\nSafe fallback reply."])
    orchestrator = ConversationOrchestrator(db, provider, _config())

    answer = await orchestrator.process_turn("session", "It has been a difficult week.")

    assert answer == "Safe fallback reply."
    assert "<methodology>" not in answer
    assert db.saved[-1][2].selected == "supportive"
    assert db.saved[-1][2].confidence == 0.0
    assert orchestrator.last_methodology.selected == "supportive"


@pytest.mark.asyncio
async def test_missing_metadata_without_previous_state_persists_supportive_fallback():
    db = MethodologyDB()
    provider = ScriptedProvider(["A supportive reply."])
    orchestrator = ConversationOrchestrator(db, provider, _config())

    await orchestrator.process_turn("session", "It has been a difficult week.")

    assert db.saved[-1][2].selected == "supportive"
    assert orchestrator.last_methodology.selected == "supportive"


@pytest.mark.asyncio
async def test_explicit_user_methodology_is_preserved_and_llm_metadata_is_ignored():
    db = MethodologyDB(method="cbt", state={
        "objective": "Old schema objective",
        "selected": "schema",
        "rationale": "Old state.",
        "confidence": 0.6,
        "needs_clarification": False,
    })
    provider = ScriptedProvider([_metadata(selected="schema") + "\nCBT reply."])
    orchestrator = ConversationOrchestrator(db, provider, _config())

    answer = await orchestrator.process_turn("session", "A specific thought.")

    assert answer == "CBT reply."
    assert db.saved == []
    assert orchestrator.last_methodology is None
    system_prompt = provider.calls[0][0].content
    assert "CBT-informed support" in system_prompt
    assert "Methodology selection (Auto)" not in system_prompt


@pytest.mark.asyncio
async def test_mixed_english_hungarian_turn_can_select_schema():
    db = MethodologyDB()
    provider = ScriptedProvider([_metadata(
        selected="schema",
        objective="Vegyes nyelvű ismétlődő kapcsolati minta",
        rationale="The user describes a recurring relationship pattern in mixed language.",
    ) + "\nEz a minta fontosnak tűnik."])
    orchestrator = ConversationOrchestrator(db, provider, _config())

    answer = await orchestrator.process_turn(
        "session", "Sometimes angolul, néha magyarul beszélek, és ez a minta ismétlődik."
    )

    assert answer == "Ez a minta fontosnak tűnik."
    assert db.saved[-1][2].selected == "schema"
    assert db.saved[-1][1] == "Vegyes nyelvű ismétlődő kapcsolati minta"


@pytest.mark.asyncio
async def test_streaming_voice_strips_metadata_and_persists_selection():
    db = MethodologyDB()
    provider = ScriptedProvider([_metadata(
        selected="schema",
        objective="Ismétlődő minta",
    ) + "\nEz egy válasz."])
    orchestrator = ConversationOrchestrator(db, provider, _config())

    deltas = [
        delta async for delta in orchestrator.stream_response_turn(
            "session", "Ez a minta ismétlődik."
        )
    ]
    visible = "".join(deltas)

    assert visible == "Ez egy válasz."
    assert "<methodology>" not in visible
    assert db.saved[-1][2].selected == "schema"
    assert len(provider.calls) == 1
    assert [message["role"] for message in db.messages] == ["user"]


@pytest.mark.asyncio
async def test_streaming_voice_invalid_metadata_retains_previous_methodology():
    db = MethodologyDB(state={
        "objective": "Recurring pattern",
        "selected": "schema",
        "rationale": "Recurring pattern.",
        "confidence": 0.7,
        "needs_clarification": False,
    })
    provider = ScriptedProvider([_metadata(selected="psychodynamic") + "\nVisible reply."])
    orchestrator = ConversationOrchestrator(db, provider, _config())

    visible = "".join([
        delta async for delta in orchestrator.stream_response_turn(
            "session", "A new detail."
        )
    ])

    assert visible == "Visible reply."
    assert db.saved == []
    assert orchestrator.last_methodology.selected == "schema"


def test_default_recommendation_is_supportive_and_typed():
    recommendation = default_recommendation("Objective")
    assert recommendation.selected == "supportive"
    assert recommendation.needs_clarification is True
    assert recommendation.objective == "Objective"
