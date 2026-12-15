from types import SimpleNamespace

import pytest

from psyche.conversation.orchestrator import ConversationOrchestrator, _VISIBLE_REPLY_FALLBACK


class VisibleDB:
    def __init__(self):
        self.messages = []

    def session_exists(self, _):
        return True

    def add_message(self, sid, role, content, delivery_status="delivered"):
        self.messages.append({"role": role, "content": content, "delivery_status": delivery_status})

    def get_messages(self, _):
        return list(self.messages)

    def list_sessions(self):
        return [("session", "auto")]


class VisibleProvider:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.last_usage = None
        self.last_finish_reason = None

    async def generate(self, messages, temperature, max_output_tokens):
        self.calls.append((messages, max_output_tokens))
        result = self.responses.pop(0)
        if isinstance(result, Exception):
            raise result
        self.last_usage = None
        self.last_finish_reason = None
        return result

    async def generate_structured(self, messages, response_model):
        return None

    async def stream(self, messages, temperature, max_output_tokens):
        self.calls.append((messages, max_output_tokens))
        result = self.responses.pop(0)
        for character in result:
            yield character


def _config():
    return SimpleNamespace(
        safety=SimpleNamespace(enabled=False),
        llm=SimpleNamespace(temperature=0.5, max_output_tokens=200),
        retrieval=SimpleNamespace(weights=None, max_memories=12),
        context=SimpleNamespace(
            max_recent_messages=20,
            recent_conversation_tokens=3000,
            profile_tokens=1500,
            retrieved_memories_tokens=1500,
            active_context_tokens=500,
            safety_instructions_tokens=1200,
            methodology_tokens=2000,
        ),
    )


@pytest.mark.asyncio
async def test_empty_visible_response_retries_once():
    db = VisibleDB()
    provider = VisibleProvider([
        '<methodology>{"selected":"cbt","rationale":"x","confidence":0.5,"needs_clarification":false}</methodology>',
        '<methodology>{"selected":"schema","rationale":"y","confidence":0.7,"needs_clarification":false}</methodology>\nRetry reply.',
    ])
    orchestrator = ConversationOrchestrator(db, provider, _config())

    answer = await orchestrator.process_turn("session", "I had a rough day.")

    assert answer == "Retry reply."
    assert len(provider.calls) == 2
    assert db.messages[-1]["content"] == "Retry reply."


@pytest.mark.asyncio
async def test_unclosed_metadata_response_retries_once():
    db = VisibleDB()
    provider = VisibleProvider([
        '<methodology>{"selected":"cbt"',
        "Retry after unclosed metadata.",
    ])
    orchestrator = ConversationOrchestrator(db, provider, _config())

    answer = await orchestrator.process_turn("session", "I had a rough day.")

    assert answer == "Retry after unclosed metadata."
    assert len(provider.calls) == 2


@pytest.mark.asyncio
async def test_retry_exhaustion_returns_nonempty_fallback():
    db = VisibleDB()
    provider = VisibleProvider([
        '<methodology>{"selected":"cbt","rationale":"x","confidence":0.5,"needs_clarification":false}</methodology>',
        '<methodology>{"selected":"cbt","rationale":"x","confidence":0.5,"needs_clarification":false}</methodology>',
    ])
    orchestrator = ConversationOrchestrator(db, provider, _config())

    answer = await orchestrator.process_turn("session", "I had a rough day.")

    assert answer == _VISIBLE_REPLY_FALLBACK
    assert len(provider.calls) == 2
    assert db.messages[-1]["content"] == _VISIBLE_REPLY_FALLBACK


@pytest.mark.asyncio
async def test_token_exhaustion_retries():
    db = VisibleDB()

    class ExhaustedProvider(VisibleProvider):
        async def generate(self, messages, temperature, max_output_tokens):
            self.calls.append((messages, max_output_tokens))
            result = self.responses.pop(0)
            self.last_usage = SimpleNamespace(completion_tokens=max_output_tokens)
            self.last_finish_reason = "length"
            return result

    provider = ExhaustedProvider([
        "A visible but truncated reply.",
        "Full retry reply.",
    ])
    orchestrator = ConversationOrchestrator(db, provider, _config())

    answer = await orchestrator.process_turn("session", "I had a rough day.")

    assert answer == "Full retry reply."
    assert len(provider.calls) == 2


@pytest.mark.asyncio
async def test_normal_concise_response_does_not_retry():
    db = VisibleDB()
    provider = VisibleProvider([
        '<methodology>{"selected":"cbt","rationale":"x","confidence":0.5,"needs_clarification":false}</methodology>\nShort reply.',
    ])
    orchestrator = ConversationOrchestrator(db, provider, _config())

    answer = await orchestrator.process_turn("session", "I had a rough day.")

    assert answer == "Short reply."
    assert len(provider.calls) == 1


@pytest.mark.asyncio
async def test_streaming_empty_visible_response_retries_once():
    db = VisibleDB()
    provider = VisibleProvider([
        '<methodology>{"selected":"cbt","rationale":"x","confidence":0.5,"needs_clarification":false}</methodology>',
        "Stream retry reply.",
    ])
    orchestrator = ConversationOrchestrator(db, provider, _config())

    deltas = [delta async for delta in orchestrator.stream_response_turn("session", "I had a rough day.")]

    assert "".join(deltas) == "Stream retry reply."
    assert len(provider.calls) == 2


@pytest.mark.asyncio
async def test_provider_error_is_not_swallowed():
    db = VisibleDB()
    provider = VisibleProvider([RuntimeError("boom")])
    orchestrator = ConversationOrchestrator(db, provider, _config())

    with pytest.raises(RuntimeError):
        await orchestrator.process_turn("session", "I had a rough day.")


@pytest.fixture(autouse=True)
def _isolate_legacy_disabled_safety_fixture(monkeypatch):
    # These pre-existing tests isolate downstream, non-safety behavior.
    from tests.safety_fixture import isolate_disabled_safety_for_non_safety_test
    isolate_disabled_safety_for_non_safety_test(monkeypatch)
