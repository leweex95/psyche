from types import SimpleNamespace

import pytest

from psyche.conversation.extraction_coordinator import ExtractionCoordinator
from psyche.conversation.response_generation import ResponseGeneration
from psyche.conversation.safety_routing import SafetyRouting
from psyche.conversation.turn_persistence import TurnPersistence
from psyche.safety import SafetyAssessment


@pytest.mark.asyncio
async def test_response_generation_component_can_generate_without_orchestrator():
    class Provider:
        async def generate(self, *_args):
            return "A concise synthetic response."

    component = ResponseGeneration(
        Provider(), lambda _operation, key: {"temperature": 0.2, "request_timeout_seconds": 3.0}[key],
        lambda *_args: None,
    )

    result = await component._generate_visible_response([], 0.2, 64, "synthetic input")

    assert result == ("A concise synthetic response.", None, "A concise synthetic response.", True)


@pytest.mark.asyncio
async def test_response_generation_component_streams_deltas_and_final_result():
    class Provider:
        async def stream(self, *_args):
            yield "A streamed "
            yield "synthetic response."

    component = ResponseGeneration(
        Provider(), lambda _operation, key: {"request_timeout_seconds": 3.0}[key],
        lambda *_args: None,
    )

    events = [
        event async for event in component.stream_response(
            [], 0.2, 64, "synthetic input", source_is_active=lambda: True,
        )
    ]

    assert events[:-1] == ["A streamed ", "synthetic response."]
    assert events[-1].visible == "A streamed synthetic response."
    assert events[-1].succeeded is True


@pytest.mark.asyncio
async def test_safety_routing_component_returns_supportive_override():
    class Provider:
        async def generate_structured(self, *_args):
            return SafetyAssessment(
                classification="elevated_concern", evidence=["synthetic"], uncertainty=0.1,
            )

    decision = await SafetyRouting().evaluate(
        Provider(), enabled=True, user_text="synthetic concern", recent_messages=[],
        timeout=1.0, max_output_tokens=32, privacy_allowed=True,
    )

    assert decision.response is None
    assert decision.methodology_override == "supportive"
    assert decision.safety_note


def test_extraction_coordinator_can_complete_a_delivery_gated_candidate():
    class Database:
        def __init__(self):
            self.extracted = []

        def extract_explicit_user_candidate(self, message_id, text):
            self.extracted.append((message_id, text))

    database = Database()
    component = ExtractionCoordinator(
        database, SimpleNamespace(), lambda _operation: object(),
    )
    component.begin_turn("session", "message-1", "synthetic text")
    component.mark_response_ready("session")

    component.complete_delivered_turn("session")

    assert database.extracted == [("message-1", "synthetic text")]
    assert component.pending_turn("session") is None


def test_turn_persistence_component_preserves_partial_delivery_and_skips_extraction():
    class Database:
        def __init__(self):
            self.messages = []

        def add_message(self, session_id, role, content, delivery_status="delivered"):
            self.messages.append((session_id, role, content, delivery_status))

    calls = []
    database = Database()
    component = TurnPersistence(
        database,
        ensure_pending_source_active=lambda _session: None,
        persist_exploration=lambda *_args, **_kwargs: None,
        complete_delivered_turn=lambda _session: calls.append("complete"),
        discard_pending_extraction=lambda _session: calls.append("discard"),
    )

    component.persist_partial_voice_response("session", "played sentence", "interrupted")

    assert database.messages == [
        ("session", "assistant", "played sentence", "interrupted"),
    ]
    assert calls == ["discard"]
