from types import SimpleNamespace
import asyncio
import json
import sys
import threading
import traceback

import pytest
import httpx
from pydantic import BaseModel, ValidationError

from psyche.config import Config
from psyche.llm.cloud import OpenAICompatibleProvider, ProviderError, provider_for, providers_for
from psyche.llm.textgenhub import TextgenhubChatGPTProvider
from psyche.llm.base import (
    LLMMessage, LLMRequest, LLMResponse, LLMStreamEvent,
    ProviderCapabilities, ProviderCapabilityContractError, ProviderContextLimitError,
    StructuredResponseError,
    RequestLocalProviderState,
    ProviderTimeoutError,
    assess_request_limits, build_request, request_provider,
)
from psyche.llm.observability import (
    OperationProvider, PersistentTraceStore, TraceCollector,
    trace_evaluation_case, workflow_trace,
)


@pytest.mark.asyncio
async def test_request_local_none_does_not_fall_back_to_another_requests_snapshot():
    class ProviderState(RequestLocalProviderState):
        def __init__(self):
            self._init_request_state()

    provider = ProviderState()
    provider.last_usage = {"prompt_tokens": 9}
    ready = asyncio.Event()
    read = asyncio.Event()

    async def request_without_usage():
        provider.last_usage = None
        ready.set()
        await read.wait()
        return provider.last_usage

    task = asyncio.create_task(request_without_usage())
    await ready.wait()
    provider.last_usage = {"prompt_tokens": 31}
    read.set()

    assert await task is None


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
    assert textgenhub.capabilities.output_control == "advisory"


@pytest.mark.asyncio
async def test_textgenhub_enforces_configured_context_budget_before_browser_call():
    calls = []
    provider = TextgenhubChatGPTProvider(
        ask=lambda *_args, **_kwargs: calls.append(True) or "unused",
        context_limit_tokens=8,
    )

    with pytest.raises(ProviderContextLimitError, match="no provider request was sent"):
        await provider.generate([LLMMessage(role="user", content="synthetic " * 20)], 0, 10)
    assert calls == []


@pytest.mark.asyncio
async def test_textgenhub_normalized_invocation_requires_or_accepts_explicit_advisory_budget():
    calls = []
    provider = TextgenhubChatGPTProvider(
        ask=lambda prompt, **_kwargs: calls.append(prompt) or "controlled reply",
    )
    request = LLMRequest(
        messages=[LLMMessage(role="user", content="synthetic normalized request")],
        operation="conversation",
    )

    with pytest.raises(ProviderCapabilityContractError, match="required output-token budget"):
        await request_provider(provider, request)
    assert calls == []

    operation = OperationProvider(
        provider, "conversation", TraceCollector(),
        request_defaults={"output_budget_policy": "advisory"},
    )
    advisory_request = build_request(operation, request.messages)
    response = await operation.request(advisory_request)
    assert advisory_request.output_budget_policy == "advisory"
    assert response.text == "controlled reply"
    assert len(calls) == 1
    assert "synthetic normalized request" in calls[0]

    stream_request = build_request(operation, request.messages)
    events = [event async for event in operation.stream_request(stream_request)]
    assert [event.delta for event in events if event.delta] == ["controlled reply"]
    assert events[-1].done is True
    assert len(calls) == 2

    unspecified_operation = OperationProvider(
        provider, "conversation", TraceCollector(),
        request_defaults={"output_budget_policy": None},
    )
    strict_request = build_request(unspecified_operation, request.messages)
    assert strict_request.output_budget_policy == "required"
    with pytest.raises(ProviderCapabilityContractError):
        await unspecified_operation.request(strict_request)
    assert len(calls) == 2

    invalid_request = LLMRequest(
        messages=request.messages, operation="conversation", output_budget_policy="ignore",
    )
    with pytest.raises(ProviderCapabilityContractError, match="policy is invalid"):
        await request_provider(provider, invalid_request)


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
@pytest.mark.parametrize(
    ("response_content", "expected_failure_class"),
    [
        ('{"value":"PRIVATE-RESPONSE-CONTENT"}', "schema_validation"),
        ("PRIVATE-RESPONSE-CONTENT", "malformed_response"),
    ],
)
async def test_invalid_structured_response_does_not_chain_provider_content(
    response_content, expected_failure_class,
):
    secret = "PRIVATE-RESPONSE-CONTENT"

    class Result(BaseModel):
        value: int

    async def return_invalid(**_kwargs):
        return SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(content=response_content),
        )])

    provider = object.__new__(OpenAICompatibleProvider)
    provider.model = "deepseek-chat"
    provider.client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=return_invalid))
    )

    with pytest.raises(ProviderError) as caught:
        await provider.generate_structured([], Result)

    assert caught.value.failure_class == expected_failure_class
    rendered = "".join(traceback.format_exception(caught.value))
    assert secret not in str(caught.value)
    assert secret not in rendered
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None


@pytest.mark.asyncio
async def test_structured_failure_telemetry_records_sanitized_type_chain():
    async def fail_request(**_kwargs):
        try:
            raise AttributeError("private inner detail")
        except AttributeError as inner:
            raise RuntimeError("private outer detail") from inner

    provider = object.__new__(OpenAICompatibleProvider)
    provider.model = "deepseek-chat"
    provider.client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=fail_request))
    )

    with pytest.raises(ProviderError):
        await provider.generate_structured([], Result)

    telemetry = provider.last_structured_call
    assert telemetry["error_chain"] == ["RuntimeError", "AttributeError"]
    rendered = json.dumps(telemetry)
    assert "private inner detail" not in rendered
    assert "private outer detail" not in rendered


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
        "timeout": 4,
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
    assert "stream_options" not in calls[1]
    assert calls[2]["response_format"] == {"type": "json_object"}


@pytest.mark.asyncio
async def test_openai_compatible_adapters_use_controlled_http_transport_and_emit_metadata(monkeypatch):
    requests = []
    retry_attempts = 0

    async def responder(request):
        nonlocal retry_attempts
        payload = json.loads(await request.aread())
        requests.append((request, payload))
        if payload["messages"][-1]["content"] == "retry controlled response":
            retry_attempts += 1
            if retry_attempts == 1:
                return httpx.Response(
                    503, json={"error": {"message": "synthetic retry"}},
                    headers={"retry-after": "0"},
                )
        if payload.get("stream"):
            stream = (
                'data: {"id":"stream-1","object":"chat.completion.chunk",'
                '"created":1,"model":"served-test-model","choices":[{"index":0,'
                '"delta":{"content":"streamed"},"finish_reason":null}]}\n\n'
                'data: {"id":"stream-1","object":"chat.completion.chunk",'
                '"created":1,"model":"served-test-model","choices":[{"index":0,'
                '"delta":{},"finish_reason":"stop"}]}\n\n'
                'data: [DONE]\n\n'
            )
            return httpx.Response(200, text=stream, headers={"content-type": "text/event-stream"})
        structured = payload.get("response_format") == {"type": "json_object"}
        content = '{"value":7}' if structured else "controlled HTTP response"
        return httpx.Response(200, json={
            "id": "response-1", "object": "chat.completion", "created": 1,
            "model": "served-test-model",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 3, "total_tokens": 14},
        })

    transport = httpx.MockTransport(responder)
    http_client = httpx.AsyncClient(transport=transport)
    monkeypatch.setenv("OPENAI_API_KEY", "controlled-local-secret")
    config = SimpleNamespace(
        provider="openai", model="test-requested-model", request_timeout_seconds=8,
        max_context_tokens=2000, max_retries=1,
        cost_per_1k_input_tokens=0.25, cost_per_1k_output_tokens=0.75,
        operations={}, http_adapters={},
    )
    registry = providers_for(config, http_client=http_client)
    provider = registry.for_operation("conversation")
    messages = [LLMMessage(role="user", content="synthetic HTTP fixture")]

    response = await provider.request(LLMRequest(
        messages=messages, operation="conversation", temperature=0,
        max_output_tokens=100, correlation_id="conversation-correlation",
        workflow_id="conversation-workflow",
    ))
    assert response.text == "controlled HTTP response"
    assert response.requested_model == "test-requested-model"
    assert response.served_model == "served-test-model"
    assert response.input_tokens == 11 and response.output_tokens == 3
    assert response.estimated_input_tokens > 0 and response.estimated_output_tokens > 0
    assert response.usage_source == "reported"

    stream_request = LLMRequest(messages=messages, operation="conversation", max_output_tokens=100)
    events = [event async for event in provider.stream_request(stream_request)]
    assert [event.delta for event in events[:-1]] == ["streamed"]
    assert events[-1].finish_reason == "stop"
    assert events[0].request_id == stream_request.request_id

    structured = await provider.request(LLMRequest(
        messages=messages, operation="conversation", max_output_tokens=100,
        response_model=Result,
    ))
    assert structured.structured.value == 7

    retried = await provider.request(LLMRequest(
        messages=[LLMMessage(role="user", content="retry controlled response")],
        operation="conversation", max_output_tokens=100,
    ))
    assert retried.text == "controlled HTTP response"
    assert retry_attempts == 2

    assert len(requests) == 5
    for request, payload in requests:
        assert request.url.path == "/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer controlled-local-secret"
        assert payload["model"] == "test-requested-model"
    for _, payload in requests[:3]:
        assert payload["messages"] == [message.model_dump() for message in messages]
    assert requests[3][1]["messages"] == [{
        "role": "user", "content": "retry controlled response",
    }]
    assert requests[1][1]["stream"] is True
    assert requests[2][1]["response_format"] == {"type": "json_object"}

    trace = registry.trace_collector.export()
    assert len(trace["records"]) == 4
    assert {record["operation"] for record in trace["records"]} == {"conversation"}
    assert [record["input_tokens_reported"] for record in trace["records"]] == [11, None, 11, 11]
    assert all(record["served_model"] == "served-test-model" for record in trace["records"])
    assert trace["records"][0]["estimated_cost_usd"] == 0.005
    assert "synthetic HTTP fixture" not in registry.trace_collector.export_json()
    assert all(record["workflow_id"] and record["correlation_id"] for record in trace["records"])
    assert all(request.headers["authorization"] not in registry.trace_collector.export_json()
               for request, _ in requests)
    await http_client.aclose()


@pytest.mark.asyncio
async def test_normalized_request_timeout_cancellation_and_content_free_trace():
    started = asyncio.Event()

    class SlowProvider:
        model = "controlled-model"
        provider_name = "controlled"
        capabilities = ProviderCapabilities(streaming="incremental", structured_output="native_json")
        last_usage = None
        last_finish_reason = None

        async def generate(self, *_args):
            started.set()
            await asyncio.sleep(0.1)
            return "synthetic private output"

        async def generate_structured(self, *_args):
            return Result(value=1)

        async def stream(self, *_args):
            yield "synthetic"

    collector = TraceCollector()
    provider = OperationProvider(SlowProvider(), "conversation", collector)
    message = [LLMMessage(role="user", content="synthetic private input")]

    with pytest.raises(ProviderTimeoutError):
        await provider.request(LLMRequest(
            messages=message, operation="conversation", timeout_seconds=0.005,
        ))
    assert collector.export()["records"][-1]["error_class"] == "timeout"
    assert collector.export()["records"][-1]["timeout"] is True

    started.clear()
    task = asyncio.create_task(provider.request(LLMRequest(
        messages=message, operation="conversation",
    )))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    trace_json = collector.export_json()
    assert collector.export()["records"][-1]["error_class"] == "cancelled"
    assert "synthetic private input" not in trace_json
    assert "synthetic private output" not in trace_json


@pytest.mark.asyncio
async def test_concurrent_requests_keep_usage_and_served_models_correlated(monkeypatch):
    async def responder(request):
        payload = json.loads(await request.aread())
        content = payload["messages"][-1]["content"]
        if content == "slow synthetic request":
            await asyncio.sleep(0.03)
        number = 13 if content.startswith("slow") else 29
        return httpx.Response(200, json={
            "id": content, "object": "chat.completion", "created": 1,
            "model": f"served-{number}",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": number, "completion_tokens": 2, "total_tokens": number + 2},
        })

    monkeypatch.setenv("OPENAI_API_KEY", "controlled-local-secret")
    config = SimpleNamespace(
        provider="openai", model="requested", request_timeout_seconds=8,
        max_context_tokens=2000, max_retries=0, operations={}, http_adapters={},
    )
    client = httpx.AsyncClient(transport=httpx.MockTransport(responder))
    registry = providers_for(config, http_client=client)
    provider = registry.for_operation("extraction")
    requests = [
        LLMRequest(
            messages=[LLMMessage(role="user", content=text)], operation="extraction",
            max_output_tokens=20,
        )
        for text in ("slow synthetic request", "fast synthetic request")
    ]

    responses = await asyncio.gather(*(provider.request(request) for request in requests))

    assert [response.served_model for response in responses] == ["served-13", "served-29"]
    events = {event["request_id"]: event for event in registry.trace_collector.export()["records"]}
    assert events[requests[0].request_id]["input_tokens_reported"] == 13
    assert events[requests[0].request_id]["served_model"] == "served-13"
    assert events[requests[1].request_id]["input_tokens_reported"] == 29
    assert events[requests[1].request_id]["served_model"] == "served-29"
    await client.aclose()


@pytest.mark.asyncio
async def test_nested_operations_share_workflow_and_correlation_ids():
    class ScriptedProvider:
        model = "controlled-model"
        provider_name = "controlled"
        capabilities = ProviderCapabilities(streaming="incremental", structured_output="native_json")
        last_usage = None
        last_finish_reason = None
        last_structured_call = None

        async def generate(self, *_args):
            return "synthetic reply"

        async def generate_structured(self, *_args):
            return Result(value=1)

        async def stream(self, *_args):
            yield "synthetic reply"

    collector = TraceCollector()
    conversation = OperationProvider(ScriptedProvider(), "conversation", collector)
    safety = OperationProvider(ScriptedProvider(), "safety", collector)
    messages = [LLMMessage(role="user", content="synthetic workflow input")]

    @workflow_trace
    async def workflow():
        await conversation.generate(messages, 0, 20)
        await safety.generate_structured(messages, Result)

    await workflow()

    records = collector.export()["records"]
    assert [record["operation"] for record in records] == ["conversation", "safety"]
    assert len({record["workflow_id"] for record in records}) == 1
    assert len({record["correlation_id"] for record in records}) == 1
    assert records[0]["prompt_version"] == "conversation-methodology-current"
    assert records[1]["prompt_version"] == "safety-assessment-current"


@pytest.mark.asyncio
async def test_normalized_structured_contract_validates_legacy_dict_and_estimates_tokens():
    class DictProvider:
        provider_name = "controlled"
        model = "controlled-model"
        captured = {}

        async def generate_structured(self, _messages, _response_model,
                                      max_output_tokens=None, temperature=0):
            self.captured.update(max_output_tokens=max_output_tokens, temperature=temperature)
            return {"value": 123}

    collector = TraceCollector()
    provider = OperationProvider(DictProvider(), "verification", collector)
    request = LLMRequest(
        messages=[LLMMessage(role="user", content="synthetic input")],
        operation="verification", response_model=Result,
        temperature=0.35, max_output_tokens=37,
    )

    response = await provider.request(request)

    assert isinstance(response.structured, Result)
    assert response.structured.value == 123
    assert response.estimated_output_tokens > 0
    assert response.usage_source == "estimated"
    assert provider._provider.captured == {"max_output_tokens": 37, "temperature": 0.35}
    trace = collector.export()["records"][0]
    assert trace["output_tokens_estimated"] == response.estimated_output_tokens
    assert trace["usage_source"] == "estimated"


@pytest.mark.asyncio
async def test_native_request_timeout_and_malformed_structured_response_are_classified():
    class NativeProvider:
        capabilities = ProviderCapabilities(streaming="unsupported", structured_output="native_json")
        structured = {"wrong": "shape"}

        async def request(self, request):
            if request.response_model is not None:
                return LLMResponse(
                    text=None, structured=self.structured, request_id=request.request_id,
                )
            await asyncio.sleep(0.1)
            return LLMResponse(text="late", request_id=request.request_id)

    collector = TraceCollector()
    provider = OperationProvider(NativeProvider(), "verification", collector)
    messages = [LLMMessage(role="user", content="synthetic")]

    with pytest.raises(ProviderTimeoutError):
        await provider.request(LLMRequest(
            messages=messages, operation="verification", timeout_seconds=0.005,
        ))
    with pytest.raises(StructuredResponseError) as caught:
        await provider.request(LLMRequest(
            messages=messages, operation="verification", response_model=Result,
        ))
    assert caught.value.safe_reason == "response:invalid_structure"
    provider._provider.structured = "not-json"
    with pytest.raises(StructuredResponseError) as malformed_json:
        await provider.request(LLMRequest(
            messages=messages, operation="verification", response_model=Result,
        ))
    assert malformed_json.value.safe_reason == "response:invalid_json"
    records = collector.export()["records"]
    assert records[0]["error_class"] == "timeout"
    assert records[0]["timeout"] is True
    assert records[1]["error_class"] == "schema_validation"
    assert records[2]["error_class"] == "malformed_response"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "expected_class"),
    [
        (StructuredResponseError("response:invalid_json", failure_class="malformed_response"),
         "malformed_response"),
        (StructuredResponseError("response:invalid_structure", failure_class="schema_validation"),
         "schema_validation"),
        (StructuredResponseError("response:invalid_contract"), "contract"),
        (ProviderError("Provider failure"), "provider"),
        (ProviderError("Capability unavailable", failure_class="capability"), "capability"),
        (type("RateLimitError", (RuntimeError,), {"status_code": 429})("private payload"),
         "rate_limit"),
        (type("ServerError", (RuntimeError,), {"status_code": 503})("private payload"),
         "server"),
        (type("RejectedRequestError", (RuntimeError,), {"status_code": 400})("private payload"),
         "request_rejected"),
        (ConnectionError("private payload"), "transport"),
        (RuntimeError("private payload"), "unknown"),
    ],
)
async def test_provider_failure_classes_are_propagated_to_content_free_traces(
    error, expected_class,
):
    class FailingProvider:
        capabilities = ProviderCapabilities(
            streaming="incremental", structured_output="native_json",
        )

        async def request(self, _request):
            raise error

    collector = TraceCollector()
    provider = OperationProvider(FailingProvider(), "verification", collector)
    with pytest.raises(type(error)):
        await provider.request(LLMRequest(
            messages=[LLMMessage(role="user", content="synthetic private input")],
            operation="verification", max_output_tokens=16,
        ))

    record = collector.export()["records"][0]
    assert record["error_class"] == expected_class
    assert "private payload" not in collector.export_json()
    assert "synthetic private input" not in collector.export_json()


@pytest.mark.asyncio
async def test_normalized_stream_partial_timeout_and_terminal_contract():
    class StreamingProvider:
        capabilities = ProviderCapabilities(streaming="incremental", structured_output="native_json")

        def __init__(self, *, timeout=False, missing_terminal=False, stall=False):
            self.timeout = timeout
            self.missing_terminal = missing_terminal
            self.stall = stall

        async def stream_request(self, request):
            yield LLMStreamEvent(request.request_id, 0, delta="partial")
            if self.timeout or self.stall:
                await asyncio.sleep(0.1)
            if not self.missing_terminal:
                yield LLMStreamEvent(request.request_id, 1, finish_reason="stop", done=True)

    messages = [LLMMessage(role="user", content="synthetic")]
    timed = OperationProvider(StreamingProvider(timeout=True), "conversation", TraceCollector())
    timed_events = []
    with pytest.raises(ProviderTimeoutError):
        async for event in timed.stream_request(LLMRequest(
            messages=messages, operation="conversation", timeout_seconds=0.005,
        )):
            timed_events.append(event)
    assert [event.delta for event in timed_events] == ["partial"]
    assert timed.trace_collector.export()["records"][0]["error_class"] == "timeout"
    assert timed.trace_collector.export()["records"][0]["output_tokens_estimated"] == 3
    partial_record = timed.trace_collector.export()["records"][0]
    assert 0 <= partial_record["first_delta_ms"] <= partial_record["latency_ms"]
    assert partial_record["output_tokens_reported"] is None

    incomplete = OperationProvider(
        StreamingProvider(missing_terminal=True), "conversation", TraceCollector(),
    )
    with pytest.raises(StructuredResponseError) as caught:
        async for _ in incomplete.stream_request(LLMRequest(
            messages=messages, operation="conversation",
        )):
            pass
    assert caught.value.safe_reason == "stream:missing_completion_event"

    cancelled = OperationProvider(StreamingProvider(stall=True), "conversation", TraceCollector())
    first_delta = asyncio.Event()
    delivered = []

    async def consume_until_cancelled():
        async for event in cancelled.stream_request(LLMRequest(
            messages=messages, operation="conversation",
        )):
            delivered.append(event.delta)
            first_delta.set()

    task = asyncio.create_task(consume_until_cancelled())
    await first_delta.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert delivered == ["partial"]
    assert cancelled.trace_collector.export()["records"][0]["error_class"] == "cancelled"


@pytest.mark.asyncio
async def test_normalized_production_boundary_rejects_unsupported_output_control():
    class UncontrollableProvider:
        capabilities = ProviderCapabilities(
            streaming="buffered", structured_output="prompted_json",
            output_control="unsupported",
        )

        async def generate(self, *_args):
            pytest.fail("unsupported output control must be rejected before invocation")

    provider = OperationProvider(UncontrollableProvider(), "conversation", TraceCollector())
    request = LLMRequest(
        messages=[LLMMessage(role="user", content="synthetic")],
        operation="conversation",
    )
    with pytest.raises(ProviderCapabilityContractError):
        await request_provider(UncontrollableProvider(), request)
    with pytest.raises(ProviderCapabilityContractError, match="cannot enforce the required output-token budget"):
        await provider.request(request)
    assert provider.trace_collector.export()["records"][0]["error_class"] == "capability"


@pytest.mark.asyncio
async def test_opt_in_persistent_evaluation_telemetry_is_bounded_content_free_and_identified(tmp_path):
    class NativeProvider:
        provider_name = "controlled"
        model = "synthetic-model"

        async def request(self, request):
            return LLMResponse(
                text="private synthetic reply", request_id=request.request_id,
                requested_model=self.model, estimated_input_tokens=5,
                estimated_output_tokens=3, usage_source="estimated",
            )

    store = PersistentTraceStore(tmp_path / "traces.sqlite", max_records=1)
    collector = TraceCollector(max_records=2, persistent_store=store)
    provider = OperationProvider(NativeProvider(), "conversation", collector)
    messages = [LLMMessage(role="user", content="private synthetic request")]
    with trace_evaluation_case("run-private-id", "case-private-id"):
        response = await provider.request(LLMRequest(
            messages=messages, operation="conversation",
            prompt_version="synthetic-prompt-v4",
            correlation_id="caller-correlation-77", workflow_id="caller-workflow-19",
        ))
    with trace_evaluation_case("run-next", "case-next"):
        await provider.request(LLMRequest(
            messages=messages, operation="conversation",
            prompt_version="synthetic-prompt-v5",
        ))
    assert response.text == "private synthetic reply"
    assert response.correlation_id == "caller-correlation-77"
    assert response.workflow_id == "caller-workflow-19"
    persisted = store.export()["records"]
    assert len(persisted) == 1
    record = persisted[0]
    assert record["operation"] == "conversation"
    assert record["provider"] == "controlled"
    assert record["requested_model"] == "synthetic-model"
    assert record["prompt_version"] == "synthetic-prompt-v5"
    assert record["evaluation_run_id"] != "run-next"
    assert record["evaluation_case_id"] != "case-next"
    exported = json.dumps(store.export())
    for private_value in ("private synthetic request", "private synthetic reply", "run-private-id", "case-private-id"):
        assert private_value not in exported


@pytest.mark.asyncio
async def test_persistent_telemetry_failure_is_logged_safely_and_does_not_break_request(caplog):
    class NativeProvider:
        provider_name = "controlled"
        model = "synthetic-model"

        async def request(self, request):
            return LLMResponse(text="safe synthetic reply", request_id=request.request_id)

    class FailingStore:
        def add(self, _record):
            raise OSError("private request contents must not appear in logs")

    collector = TraceCollector(persistent_store=FailingStore())
    operation = OperationProvider(NativeProvider(), "conversation", collector)
    response = await operation.request(LLMRequest(
        messages=[LLMMessage(role="user", content="private synthetic content")],
        operation="conversation",
    ))

    assert response.text == "safe synthetic reply"
    assert collector.persistence_failures == 1
    assert "Persistent provider telemetry write failed" in caplog.text
    assert "OSError" in caplog.text
    assert "private request contents" not in caplog.text
    assert "private synthetic content" not in caplog.text


def test_operation_overrides_select_independent_provider_and_model(monkeypatch):
    captured = []

    class FakeAsyncOpenAI:
        def __init__(self, **kwargs):
            captured.append(kwargs)

    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(AsyncOpenAI=FakeAsyncOpenAI))
    monkeypatch.setenv("OPENAI_API_KEY", "local-test-secret")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "local-test-deepseek-secret")
    config = SimpleNamespace(
        provider="openai", model="conversation-model", request_timeout_seconds=12,
        max_context_tokens=5000, max_retries=2,
        operations={"extraction": SimpleNamespace(provider="deepseek", model="extract-model",
                                                    temperature=0.25, max_output_tokens=123,
                                                    request_timeout_seconds=20, max_retries=1)},
        http_adapters={},
    )

    registry = providers_for(config)
    conversation = registry.for_operation("conversation")
    extraction = registry.for_operation("extraction")

    assert conversation.model == "conversation-model"
    assert extraction.model == "extract-model"
    assert captured[0]["timeout"] == 12
    assert captured[1]["timeout"] == 20
    assert captured[1]["max_retries"] == 1
    assert captured[1]["base_url"] == "https://api.deepseek.com"
    configured_request = build_request(
        extraction, [LLMMessage(role="user", content="synthetic")],
    )
    assert configured_request.operation == "extraction"
    assert configured_request.temperature == 0.25
    assert configured_request.max_output_tokens == 123
    assert configured_request.timeout_seconds == 20


def test_configurable_openai_compatible_http_adapter_contract(monkeypatch):
    captured = {}

    class FakeAsyncOpenAI:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(AsyncOpenAI=FakeAsyncOpenAI))
    monkeypatch.setenv("FUTURE_PROVIDER_KEY", "secret-from-env")
    config = Config.model_validate({
        "llm": {
            "provider": "future-test",
            "model": "future-model",
            "http_adapters": {
                "future-test": {
                    "base_url": "https://provider.invalid/v1",
                    "key_env": "FUTURE_PROVIDER_KEY",
                    "provider_name": "Future test",
                    "max_retries": 1,
                    "context_window_tokens": 24000,
                    "max_output_tokens": 2048,
                    "cost_per_1k_input_tokens": 0.25,
                    "cost_per_1k_output_tokens": 0.75,
                },
            },
            "operations": {
                "safety": {"provider": "future-test", "model": "safety-model"},
            },
        },
    })

    provider = provider_for(config.llm, operation="safety")

    assert provider.model == "safety-model"
    assert provider.provider_name == "future test"
    assert provider.capabilities.context_window_tokens == 24000
    assert provider.capabilities.max_output_tokens == 2048
    assert captured["api_key"] == "secret-from-env"
    assert captured["base_url"] == "https://provider.invalid/v1"
    assert captured["max_retries"] == 1


def test_provider_config_rejects_unknown_operation_provider_and_unconfigured_telemetry():
    assert Config().llm.evaluation_telemetry.enabled is False
    with pytest.raises(ValidationError, match="Unknown LLM operation"):
        Config.model_validate({"llm": {"operations": {"unknown": {"provider": "openai"}}}})
    with pytest.raises(ValidationError, match="Unsupported LLM provider"):
        Config.model_validate({"llm": {"operations": {"safety": {"provider": "unknown"}}}})
    with pytest.raises(ValidationError, match="evaluation_telemetry.path is required"):
        Config.model_validate({"llm": {"evaluation_telemetry": {"enabled": True}}})

    with pytest.raises(ValidationError):
        Config.model_validate({"llm": {"operations": {
            "conversation": {"output_budget_policy": "ignore"},
        }}})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("provider_name", "base_url", "key_env", "model"),
    [
        ("deepseek", "https://api.deepseek.com", "DEEPSEEK_API_KEY", "deepseek-chat"),
        ("openai", "https://api.openai.com/v1", "OPENAI_API_KEY", "openai-test-model"),
        ("vio", "https://vio.test/v1", "VIO_API_KEY", "vio-agent-test"),
        ("future-test", "https://future.test/v2", "FUTURE_PROVIDER_KEY", "future-model"),
    ],
)
async def test_existing_openai_compatible_provider_routes_use_http_transport(
    monkeypatch, provider_name, base_url, key_env, model,
):
    captured = []

    async def responder(request):
        payload = json.loads(await request.aread())
        captured.append((request, payload))
        return httpx.Response(200, json={
            "id": "controlled", "object": "chat.completion", "created": 1,
            "model": model,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"},
                         "finish_reason": "stop"}],
        })

    for name in ("OPENAI_API_KEY", "DEEPSEEK_API_KEY", "VIO_API_KEY", "FUTURE_PROVIDER_KEY"):
        monkeypatch.setenv(name, f"credential-{name}")
    if provider_name == "vio":
        monkeypatch.setenv("VIO_BASE_URL", base_url)
        monkeypatch.setenv("VIO_AGENT", model)
    if provider_name == "future-test":
        config = Config.model_validate({
            "llm": {
                "provider": provider_name,
                "model": model,
                "request_timeout_seconds": 6,
                "max_retries": 0,
                "http_adapters": {
                    provider_name: {"base_url": base_url, "key_env": key_env},
                },
            },
        }).llm
    else:
        config = SimpleNamespace(
            provider=provider_name, model=model, request_timeout_seconds=6,
            max_retries=0, operations={}, http_adapters={},
        )
    client = httpx.AsyncClient(transport=httpx.MockTransport(responder))
    provider = provider_for(config, http_client=client)

    assert await provider.generate([LLMMessage(role="user", content="synthetic")], 0, 20) == "ok"
    request, payload = captured[0]
    assert request.url.host == httpx.URL(base_url).host
    assert request.url.path.endswith("/chat/completions")
    assert request.headers["authorization"] == f"Bearer credential-{key_env}"
    assert payload["model"] == model
    if provider_name == "deepseek":
        assert payload["thinking"] == {"type": "disabled"}
    else:
        assert "thinking" not in payload
    await client.aclose()


def _fake_textgenhub(monkeypatch, ask):
    module = SimpleNamespace(chatgpt=SimpleNamespace(ask=ask))
    monkeypatch.setitem(sys.modules, "textgenhub", module)
    monkeypatch.setitem(sys.modules, "textgenhub.webui", None)  # exercise the legacy fallback even if v3 was imported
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
    monkeypatch.setitem(sys.modules, "textgenhub.webui", None)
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


def test_textgenhub_rejects_an_operation_model_override(monkeypatch):
    _fake_textgenhub(monkeypatch, lambda *_args, **_kwargs: "ok")
    config = SimpleNamespace(
        provider="textgenhub.chatgpt", model="ignored", request_timeout_seconds=10,
        operations={"extraction": SimpleNamespace(model="configured-but-uncontrollable")},
    )
    with pytest.raises(ProviderError, match="does not expose a configurable model"):
        provider_for(config, operation="extraction")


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
    assert captured["prompt"].startswith("[SYSTEM]\npolicy\n\n[USER]\nevidence\n\n[ASSISTANT]\nprior\n\n[USER]\ncurrent")
    assert "approximately 100 output tokens" in captured["prompt"]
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
    assert "approximately 1500 output tokens" in prompts[0]
    assert '"value"' in prompts[0]
    assert "never truncate JSON" in prompts[0]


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
    monkeypatch.setitem(sys.modules, "textgenhub.webui", None)
    config = SimpleNamespace(provider="textgenhub.chatgpt", model="ignored", request_timeout_seconds=10)

    with pytest.raises(ProviderError) as caught:
        provider_for(config)

    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None


@pytest.mark.parametrize("model", ["deepseek-flash", "deepseek-v4-pro"])
@pytest.mark.parametrize("thinking", [False, True])
@pytest.mark.asyncio
async def test_deepseek_thinking_payload_all_paths(monkeypatch, model, thinking):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "synthetic")
    payloads = []

    async def responder(request):
        payload = json.loads(await request.aread())
        payloads.append(payload)
        if payload.get("stream"):
            chunk = {"id": "test", "object": "chat.completion.chunk", "created": 1,
                     "model": model, "choices": [{"index": 0, "delta": {"content": "ok"},
                                                  "finish_reason": "stop"}]}
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  text=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n")
        return httpx.Response(200, json={
            "id": "test", "object": "chat.completion", "created": 1, "model": model,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": '{"ok": true}'},
                         "finish_reason": "stop"}],
        })

    from pydantic import BaseModel

    class Result(BaseModel):
        ok: bool

    config = Config.model_validate({"llm": {"model": model, "deepseek_thinking": thinking}}).llm
    async with httpx.AsyncClient(transport=httpx.MockTransport(responder)) as client:
        provider = provider_for(config, http_client=client)
        messages = [LLMMessage(role="user", content="synthetic")]
        await provider.generate(messages, 0, 20)
        assert [part async for part in provider.stream(messages, 0, 20)] == ["ok"]
        assert (await provider.generate_structured(messages, Result, 20)).ok
        assert provider.capabilities.context_window_tokens == 1048576
        assert provider.capabilities.max_output_tokens == 393216
    assert len(payloads) == 3
    for payload in payloads:
        assert payload["thinking"] == {"type": "enabled" if thinking else "disabled"}
        assert payload["model"] == model
        assert payload["max_tokens"] == 20


def test_reported_token_subsets_are_not_inferred_or_double_counted():
    from psyche.llm.base import usage_details

    assert usage_details({"prompt_cache_hit_tokens": 40, "prompt_cache_miss_tokens": 60,
                          "completion_tokens_details": {"reasoning_tokens": 8}}, 100, 20) == (40, 60, 8)
    assert usage_details({"prompt_tokens_details": {"cached_tokens": 40}}, 100, 20) == (40, None, None)
    assert usage_details({"prompt_cache_hit_tokens": 40, "prompt_tokens_details": {"cached_tokens": 30},
                          "completion_tokens_details": {"reasoning_tokens": 99}}, 100, 20) == (None, None, None)
    assert usage_details({"prompt_cache_hit_tokens": 40, "prompt_cache_miss_tokens": 70}, 100, 20) == (None, None, None)
    assert usage_details({"prompt_cache_hit_tokens": True, "completion_tokens_details": {"reasoning_tokens": -1}},
                         100, 20) == (None, None, None)
    assert usage_details({"prompt_cache_hit_tokens": 0}, None, 20) == (None, None, None)


@pytest.mark.asyncio
@pytest.mark.parametrize("provider_name,base_url,expected_option", [
    ("OpenAI", "https://api.openai.com/v1", True),
    ("DeepSeek", "https://api.deepseek.com", True),
    ("VIO", "https://fixture.invalid/v1", False),
    ("OpenAI", "https://fixture.invalid/v1", False),
])
async def test_usage_only_stream_chunk_and_reported_subsets(monkeypatch, provider_name, base_url, expected_option):
    usage = {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120,
             "prompt_tokens_details": {"cached_tokens": 40},
             "completion_tokens_details": {"reasoning_tokens": 8}}

    async def responder(request):
        payload = json.loads(await request.aread())
        if payload.get("stream"):
            if expected_option:
                assert payload.get("stream_options") == {"include_usage": True}
            else:
                assert "stream_options" not in payload
            chunks = [
                {"id": "test", "object": "chat.completion.chunk", "created": 1, "model": "test-model",
                 "choices": [{"index": 0, "delta": {"content": "OK"}, "finish_reason": None}]},
                {"id": "test", "object": "chat.completion.chunk", "created": 1, "model": "test-model",
                 "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
                {"id": "test", "object": "chat.completion.chunk", "created": 1, "model": "test-model",
                 "choices": [], "usage": usage},
            ]
            return httpx.Response(200, text="".join("data: "+json.dumps(c)+"\n\n" for c in chunks)+"data: [DONE]\n\n",
                                  headers={"content-type": "text/event-stream"})
        content = '{"value":7}' if payload.get("response_format") else "OK"
        return httpx.Response(200, json={"id": "test", "object": "chat.completion", "created": 1,
                                       "model": "test-model", "choices": [{"index": 0, "message":
                                       {"role": "assistant", "content": content}, "finish_reason": "stop"}],
                                       "usage": usage})

    monkeypatch.setenv("OPENAI_API_KEY", "ci-only-secret")
    async with httpx.AsyncClient(transport=httpx.MockTransport(responder)) as client:
        raw = OpenAICompatibleProvider("test-model", http_client=client, max_retries=0,
                                       provider_name=provider_name, base_url=base_url,
                                       cost_per_1k_input_tokens=1)
        collector = TraceCollector()
        provider = OperationProvider(raw, "conversation", collector)
        req = LLMRequest(messages=[LLMMessage(role="user", content="ci-only-input")], operation="conversation")
        response = await provider.request(req)
        assert response.cached_input_tokens == 40
        assert response.uncached_input_tokens is None
        assert response.reasoning_output_tokens == 8
        events = [event async for event in provider.stream_request(req)]
        assert "".join(event.delta for event in events) == "OK"
        assert events[-1].done
        from dataclasses import replace
        structured = await provider.request(replace(req, response_model=Result))
        assert structured.structured.value == 7
        records = collector.export()["records"]
        assert records[0]["first_delta_ms"] is None
        assert 0 <= records[1]["first_delta_ms"] <= records[1]["latency_ms"]
        assert records[2]["first_delta_ms"] is None
        for record in records:
            assert record["input_tokens_reported"] == 100
            assert record["output_tokens_reported"] == 20
            assert record["cached_input_tokens_reported"] == 40
            assert record["uncached_input_tokens_reported"] is None
            assert record["reasoning_output_tokens_reported"] == 8
            assert record["estimated_cost_usd"] is None  # missing output rate, not free output
        assert "ci-only-input" not in collector.export_json()
        assert "ci-only-secret" not in collector.export_json()
