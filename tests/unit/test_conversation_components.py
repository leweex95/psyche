from types import SimpleNamespace

import pytest

from psyche.conversation.extraction_coordinator import ExtractionCoordinator
from psyche.conversation.response_generation import ResponseGeneration
from psyche.conversation.safety_routing import SafetyRouting
from psyche.conversation.turn_persistence import TurnPersistence
from psyche.safety import DEGRADED_RESPONSE, SafetyAssessment


@pytest.mark.asyncio
async def test_response_generation_component_can_generate_without_orchestrator():
    class Provider:
        async def generate(self, *_args):
            return "A concise synthetic response."

    component = ResponseGeneration(
        Provider(), lambda: 3.0,
        lambda *_args: None,
    )

    result = await component.generate_visible_response([], 0.2, 64, "synthetic input")

    assert result == ("A concise synthetic response.", None, "A concise synthetic response.", True)


@pytest.mark.asyncio
async def test_response_generation_component_streams_deltas_and_final_result():
    class Provider:
        async def stream(self, *_args):
            yield "A streamed "
            yield "synthetic response."

    component = ResponseGeneration(
        Provider(), lambda: 3.0,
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


@pytest.mark.asyncio
async def test_safety_routing_fails_closed_when_provider_lacks_assessment_capability():
    class UnsupportedProvider:
        async def generate(self, *_args):
            return "This must never be used for an unassessed turn."

    decision = await SafetyRouting().evaluate(
        UnsupportedProvider(), enabled=True, user_text="synthetic input",
        recent_messages=[], timeout=1.0, max_output_tokens=32, privacy_allowed=True,
    )

    assert decision.response == DEGRADED_RESPONSE
    assert decision.methodology_override is None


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


def test_context_assembler_returns_evidence_without_an_exploration_lifecycle():
    from psyche.conversation.context_assembly import ContextAssembler

    active = {
        "id": "active", "category": "disclosure", "content": "Synthetic remembered detail",
        "epistemic_status": "user_reported", "lifecycle_status": "active",
        "last_confirmed_at": "2026-01-01T00:00:00+00:00",
    }
    inactive = {"id": "closed", "lifecycle_status": "closed"}

    class ContextStore:
        embedding_provider = object()

        def get_messages(self, _session_id):
            return []

        def search_longitudinal_items(self, _query, **options):
            return [inactive] if "lifecycle_statuses" in options else [active]

    assembler = ContextAssembler(ContextStore(), SimpleNamespace(longitudinal=SimpleNamespace(enabled=True)))

    context = assembler.assemble("session", "Revisit the earlier concern", current_message_id="message-1")
    next_context = assembler.assemble("session", "A synthetic new topic")

    assert context.messages[-1].content == "[message_id=message-1] Revisit the earlier concern"
    assert context.longitudinal_items == [active]
    assert context.inactive_longitudinal_items == [inactive]
    assert next_context.inactive_longitudinal_items == []


def test_conversation_components_respect_storage_and_orchestrator_boundaries():
    import ast
    from importlib.util import resolve_name
    from pathlib import Path

    package = Path(__file__).resolve().parents[2] / "src" / "psyche"
    paths = [
        "conversation/context_assembly.py", "conversation/exploration_lifecycle.py",
        "conversation/extraction_coordinator.py", "conversation/response_generation.py",
        "conversation/safety_routing.py", "conversation/turn_persistence.py",
        "memory/durable_extraction.py", "memory/extraction_worker.py",
        "memory/extractor.py", "memory/embeddings.py", "memory/consolidation.py",
        "storage/contracts.py",
    ]
    forbidden = {"psyche.storage.database", "psyche.conversation.orchestrator"}
    for path in paths:
        forbidden_imports = forbidden
        if path == "conversation/context_assembly.py":
            forbidden_imports = forbidden | {"psyche.conversation.exploration_lifecycle"}
        owner = f"psyche.{Path(path).parent.name}"
        tree = ast.parse((package / path).read_bytes(), filename=path)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                assert not forbidden_imports.intersection(alias.name for alias in node.names), path
            elif isinstance(node, ast.ImportFrom):
                module = resolve_name("." * node.level + (node.module or ""), owner)
                imported = {module, *(f"{module}.{alias.name}" for alias in node.names)}
                assert not forbidden_imports.intersection(imported), path
            elif isinstance(node, ast.Attribute):
                assert node.attr not in {"conn", "_transaction_depth"}, path

    orchestrator = ast.parse((package / "conversation/orchestrator.py").read_bytes())
    components = {"_context", "_exploration_lifecycle", "_extraction", "_response_generation", "_turn_persistence"}
    assert not [
        node.attr for node in ast.walk(orchestrator)
        if isinstance(node, ast.Attribute) and node.attr.startswith("_")
        and isinstance(node.value, ast.Attribute) and node.value.attr in components
    ]


@pytest.mark.asyncio
async def test_disabled_safety_is_a_hard_stop_not_an_assessment_bypass():
    class ForbiddenProvider:
        async def generate_structured(self, *_args):
            pytest.fail("Disabled assessment must not call a provider")

    decision = await SafetyRouting().evaluate(
        ForbiddenProvider(), enabled=False, user_text="synthetic input", recent_messages=[],
        timeout=1.0, max_output_tokens=32, privacy_allowed=True,
    )
    assert decision.response == DEGRADED_RESPONSE
    assert decision.methodology_override is None and decision.safety_note is None
