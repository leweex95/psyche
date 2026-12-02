from types import SimpleNamespace
import sys
import threading
import traceback

import pytest
from pydantic import BaseModel

from psyche.llm.cloud import OpenAICompatibleProvider, ProviderError, provider_for
from psyche.llm.textgenhub import TextgenhubChatGPTProvider
from psyche.llm.base import (
    LLMMessage, ProviderCapabilities, ProviderContextLimitError, assess_request_limits,
)


class Result(BaseModel):
    value: int


def test_deepseek_provider_uses_deepseek_endpoint_and_api_key(monkeypatch):
    captured = {}

    class FakeAsyncOpenAI:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(AsyncOpenAI=FakeAsyncOpenAI))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "local-test-secret")
    config = SimpleNamespace(
        provider="deepseek", model="deepseek-chat", request_timeout_seconds=17,
        llm=SimpleNamespace(max_context_tokens=777),
    )

    provider = provider_for(config)

    assert isinstance(provider, OpenAICompatibleProvider)
    assert provider.model == "deepseek-chat"
    assert captured["api_key"] == "local-test-secret"
    assert captured["base_url"] == "https://api.deepseek.com"
    assert captured["timeout"] == 17
    assert provider.capabilities.streaming == "incremental"
    assert provider.capabilities.structured_output == "native_json"
    assert provider.capabilities.context_window_tokens is None
    assert provider.context_limit_tokens == 777


def test_deepseek_provider_requires_its_configured_credential(monkeypatch):
    monkeypatch.delenv("PSYCHE_LLM_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    config = SimpleNamespace(provider="deepseek", model="deepseek-chat", request_timeout_seconds=10)

    with pytest.raises(ProviderError, match="DEEPSEEK_API_KEY"):
        provider_for(config)


def test_provider_initialization_does_not_chain_sdk_error(monkeypatch):
    secret = "credential-visible-only-to-fake-sdk"

    class FailingAsyncOpenAI:
        def __init__(self, **_kwargs):
            raise RuntimeError(f"failed to initialize using {secret}")

    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(AsyncOpenAI=FailingAsyncOpenAI))
    monkeypatch.setenv("DEEPSEEK_API_KEY", secret)
    config = SimpleNamespace(provider="deepseek", model="deepseek-chat", request_timeout_seconds=10)

    with pytest.raises(ProviderError) as caught:
        provider_for(config)

    rendered = "".join(traceback.format_exception(caught.value))
    assert secret not in str(caught.value)
    assert secret not in rendered
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None


def test_provider_capabilities_and_context_limit_contract_are_provider_independent():
    capabilities = ProviderCapabilities(
        streaming="buffered", structured_output="prompted_json",
        context_window_tokens=None,
    )
    messages = [LLMMessage(role="user", content="A synthetic context payload.")]
    unknown = assess_request_limits(messages, 32, None, capabilities)
    assert unknown.status == "unknown"
    assert unknown.estimator == "utf8_bytes_div_3_approx"
    assert unknown.total_estimated_tokens > 32

    measured = assess_request_limits(messages, 32, 100, capabilities)
    assert measured.status == "within_limit"
    with pytest.raises(ProviderContextLimitError, match="no provider request was sent"):
        assess_request_limits(messages, 32, 20, capabilities)

    constrained_provider = ProviderCapabilities(
        streaming="incremental", structured_output="native_json",
        max_output_tokens=16,
    )
    with pytest.raises(ProviderContextLimitError, match="output limit"):
        assess_request_limits(messages, 32, None, constrained_provider)

    textgenhub = TextgenhubChatGPTProvider(ask=lambda *_args, **_kwargs: "synthetic")
    assert textgenhub.capabilities.streaming == "buffered"
    assert textgenhub.capabilities.structured_output == "prompted_json"


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["generate", "stream", "structured"])
async def test_declared_provider_context_limit_blocks_all_openai_generation_paths(operation):
    calls = []

    async def create(**_kwargs):
        calls.append(True)
        return None

    provider = object.__new__(OpenAICompatibleProvider)
    provider.model = "synthetic-model"
    provider.context_limit_tokens = None
    provider.capabilities = ProviderCapabilities(
        streaming="incremental", structured_output="native_json",
        context_window_tokens=10,
    )
    provider.client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))
    )
    messages = [LLMMessage(role="user", content="synthetic " * 20)]

    with pytest.raises(ProviderContextLimitError, match="no provider request was sent"):
        if operation == "generate":
            await provider.generate(messages, 0.0, 10)
        elif operation == "stream":
            _ = [part async for part in provider.stream(messages, 0.0, 10)]
        else:
            await provider.generate_structured(messages, Result)
    assert calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["generate", "stream", "structured"])
async def test_provider_failures_do_not_expose_sdk_exception_text_or_chain(operation):
    secret = "Bearer-SUPER-SECRET-credential"

    async def fail_request(**_kwargs):
        raise RuntimeError(f"request failed with Authorization: {secret}")

    provider = object.__new__(OpenAICompatibleProvider)
    provider.model = "deepseek-chat"
    provider.client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=fail_request))
    )
    messages = []

    with pytest.raises(ProviderError) as caught:
        if operation == "generate":
            await provider.generate(messages, 0.5, 100)
        elif operation == "stream":
            _ = [delta async for delta in provider.stream(messages, 0.5, 100)]
        else:
            class Result(BaseModel):
                value: str

            await provider.generate_structured(messages, Result)

    rendered = "".join(traceback.format_exception(caught.value))
    assert secret not in str(caught.value)
    assert secret not in rendered
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None


@pytest.mark.asyncio
async def test_invalid_structured_response_does_not_chain_provider_content():
    secret = "PRIVATE-RESPONSE-CONTENT"

    class Result(BaseModel):
        value: int

    async def return_invalid(**_kwargs):
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=f'{{"value":"{secret}"}}'))])

    provider = object.__new__(OpenAICompatibleProvider)
    provider.model = "deepseek-chat"
    provider.client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=return_invalid))
    )

    with pytest.raises(ProviderError) as caught:
        await provider.generate_structured([], Result)

    rendered = "".join(traceback.format_exception(caught.value))
    assert secret not in str(caught.value)
    assert secret not in rendered
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None


def test_vio_provider_uses_configured_endpoint_agent_and_retry_policy(monkeypatch):
    captured = {}

    class FakeAsyncOpenAI:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(AsyncOpenAI=FakeAsyncOpenAI))
    monkeypatch.setenv("VIO_BASE_URL", "configured-vio-base-url")
    monkeypatch.setenv("VIO_API_KEY", "vio-local-test-secret")
    monkeypatch.setenv("VIO_AGENT", "vio-agent-from-environment")
    config = SimpleNamespace(provider="vio", model="must-not-be-used", request_timeout_seconds=9)

    provider = provider_for(config, timeout=4)

    assert isinstance(provider, OpenAICompatibleProvider)
    assert provider.model == "vio-agent-from-environment"
    assert captured == {
        "api_key": "vio-local-test-secret",
        "base_url": "configured-vio-base-url",
        "timeout": 30.0,
        "max_retries": 2,
    }


@pytest.mark.parametrize("missing", ["VIO_BASE_URL", "VIO_API_KEY", "VIO_AGENT"])
def test_vio_provider_fails_closed_when_configuration_is_missing(monkeypatch, missing):
    for name, value in {
        "VIO_BASE_URL": "configured-vio-base-url",
        "VIO_API_KEY": "vio-local-test-secret",
        "VIO_AGENT": "vio-agent-from-environment",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv(missing)
    config = SimpleNamespace(provider="vio", model="deepseek-chat", request_timeout_seconds=12)

    with pytest.raises(ProviderError, match="VIO is not configured"):
        provider_for(config)


@pytest.mark.asyncio
async def test_vio_mocked_chat_stream_and_json_request_shapes():
    calls = []

    async def create(**kwargs):
        calls.append(kwargs)
        if kwargs.get("stream"):
            async def events():
                yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="hello"))])
            return events()
        if kwargs.get("response_format"):
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"value":"ok"}'))])
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="hello"))])

    provider = object.__new__(OpenAICompatibleProvider)
    provider.model = "agent-for-test"
    provider.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    messages = [
        LLMMessage(role="system", content="safe system prompt"),
        LLMMessage(role="user", content="synthetic test input"),
    ]

    assert await provider.generate(messages, 0.5, 100) == "hello"
    assert [part async for part in provider.stream(messages, 0.5, 100)] == ["hello"]

    class Result(BaseModel):
        value: str

    assert (await provider.generate_structured(messages, Result)).value == "ok"
    assert all(call["model"] == "agent-for-test" for call in calls)
    assert all(call["messages"] == [message.model_dump() for message in messages] for call in calls)
    assert calls[1]["stream"] is True
    assert calls[2]["response_format"] == {"type": "json_object"}


def _fake_textgenhub(monkeypatch, ask):
    module = SimpleNamespace(chatgpt=SimpleNamespace(ask=ask))
    monkeypatch.setitem(sys.modules, "textgenhub", module)
    return module


def test_textgenhub_provider_uses_configured_settings(monkeypatch):
    def fake_ask(prompt, **kwargs):
        return "ok"

    _fake_textgenhub(monkeypatch, fake_ask)
    settings = SimpleNamespace(session=2, timeout_seconds=240, typing_speed=0.05, max_trials=4)
    config = SimpleNamespace(
        provider="textgenhub.chatgpt", model="ignored", request_timeout_seconds=5,
        textgenhub=settings,
    )

    provider = provider_for(config)

    assert isinstance(provider, TextgenhubChatGPTProvider)
    assert provider.model == "chatgpt"
    assert provider.session == 2
    assert provider.timeout == 240
    assert provider.typing_speed == 0.05
    assert provider.max_trials == 4


def test_textgenhub_provider_fails_closed_without_dependency(monkeypatch):
    monkeypatch.setitem(sys.modules, "textgenhub", None)
    config = SimpleNamespace(provider="textgenhub.chatgpt", model="ignored", request_timeout_seconds=10)

    with pytest.raises(ProviderError, match="textgenhub is not installed") as caught:
        provider_for(config)

    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None


def test_textgenhub_provider_accepts_underscore_and_hyphen_aliases(monkeypatch):
    _fake_textgenhub(monkeypatch, lambda prompt, **kwargs: "ok")
    for provider_name in ("textgenhub_chatgpt", "textgenhub-chatgpt"):
        config = SimpleNamespace(provider=provider_name, model="ignored", request_timeout_seconds=5)
        provider = provider_for(config)
        assert isinstance(provider, TextgenhubChatGPTProvider)


@pytest.mark.asyncio
async def test_textgenhub_generate_flattens_roles_and_runs_off_thread():
    captured = {}

    def fake_ask(prompt, **kwargs):
        captured["prompt"] = prompt
        captured["kwargs"] = kwargs
        captured["thread"] = threading.current_thread()
        return "hello"

    provider = TextgenhubChatGPTProvider(ask=fake_ask, timeout=99, session=1)
    messages = [
        LLMMessage(role="system", content="policy"),
        LLMMessage(role="user", content="evidence"),
        LLMMessage(role="assistant", content="prior"),
        LLMMessage(role="user", content="current"),
    ]

    assert await provider.generate(messages, 0.5, 100) == "hello"
    assert captured["prompt"] == "[SYSTEM]\npolicy\n\n[USER]\nevidence\n\n[ASSISTANT]\nprior\n\n[USER]\ncurrent"
    assert captured["kwargs"] == {"timeout": 99, "session": 1, "typing_speed": None, "max_trials": 10}
    assert captured["thread"] is not threading.main_thread()
    assert provider.last_usage is None


@pytest.mark.asyncio
async def test_textgenhub_stream_emits_complete_reply_once():
    provider = TextgenhubChatGPTProvider(ask=lambda *_args, **_kwargs: "complete reply")

    assert [part async for part in provider.stream(
        [LLMMessage(role="user", content="hi")], 0, 50
    )] == ["complete reply"]


@pytest.mark.asyncio
async def test_textgenhub_structured_extracts_fenced_json():
    prompts = []

    def fake_ask(prompt, **_kwargs):
        prompts.append(prompt)
        return "Here you go:\n```json\n{\"value\": 7}\n```\n"

    provider = TextgenhubChatGPTProvider(ask=fake_ask)
    result = await provider.generate_structured(
        [LLMMessage(role="user", content="synthetic")], Result,
    )

    assert result.value == 7
    assert "[RESPONSE FORMAT]" in prompts[0]


@pytest.mark.asyncio
async def test_textgenhub_structured_parses_top_level_json():
    provider = TextgenhubChatGPTProvider(ask=lambda *_args, **_kwargs: '{"value": 3}')
    result = await provider.generate_structured([], Result)
    assert result.value == 3


@pytest.mark.asyncio
async def test_textgenhub_invalid_structured_does_not_leak_response_content():
    secret = "PRIVATE-RESPONSE-CONTENT"
    provider = TextgenhubChatGPTProvider(
        ask=lambda *_args, **_kwargs: f'{{"value": "{secret}"}}',
    )

    with pytest.raises(ProviderError) as caught:
        await provider.generate_structured([], Result)

    rendered = "".join(traceback.format_exception(caught.value))
    assert secret not in str(caught.value)
    assert secret not in rendered
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None


@pytest.mark.asyncio
async def test_textgenhub_runtime_failure_does_not_expose_ask_error():
    secret = "browser-log-secret"

    def failing_ask(*_args, **_kwargs):
        raise RuntimeError(f"failed with {secret}")

    provider = TextgenhubChatGPTProvider(ask=failing_ask)
    with pytest.raises(ProviderError) as caught:
        await provider.generate([], 0, 10)

    rendered = "".join(traceback.format_exception(caught.value))
    assert secret not in str(caught.value)
    assert secret not in rendered
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None


@pytest.mark.asyncio
async def test_textgenhub_empty_response_raises_provider_error():
    provider = TextgenhubChatGPTProvider(ask=lambda *_args, **_kwargs: "   ")
    with pytest.raises(ProviderError, match="empty response"):
        await provider.generate([], 0, 10)


@pytest.mark.asyncio
async def test_textgenhub_dependency_error_does_not_chain(monkeypatch):
    monkeypatch.setitem(sys.modules, "textgenhub", None)
    config = SimpleNamespace(provider="textgenhub.chatgpt", model="ignored", request_timeout_seconds=10)

    with pytest.raises(ProviderError) as caught:
        provider_for(config)

    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None
