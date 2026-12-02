from dataclasses import dataclass, field
from math import ceil
import asyncio
import inspect
import json
import time
from typing import Any, AsyncIterator, Literal, Protocol
from contextvars import ContextVar
from uuid import uuid4
from pydantic import BaseModel


class LLMMessage(BaseModel):
    role: str
    content: str


@dataclass(frozen=True)
class LLMRequest:
    """Provider-neutral request envelope used by adapters and future callers."""

    messages: list[LLMMessage]
    operation: str
    temperature: float = 0.0
    max_output_tokens: int = 512
    response_model: type[BaseModel] | None = None
    prompt_version: str | None = None
    timeout_seconds: float | None = None
    request_id: str = field(default_factory=lambda: str(uuid4()))
    correlation_id: str | None = None
    workflow_id: str | None = None
    idempotency_key: str | None = None


@dataclass(frozen=True)
class LLMResponse:
    """Normalized response metadata; content is not included in trace exports."""

    text: str | None
    structured: Any = None
    request_id: str = ""
    correlation_id: str | None = None
    workflow_id: str | None = None
    provider: str | None = None
    requested_model: str | None = None
    served_model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    estimated_input_tokens: int | None = None
    estimated_output_tokens: int | None = None
    usage_source: Literal["reported", "partial_reported", "estimated", "unknown"] = "unknown"
    latency_ms: float | None = None
    retry_count: int | None = None
    finish_reason: str | None = None


@dataclass(frozen=True)
class LLMStreamEvent:
    request_id: str
    sequence: int
    delta: str = ""
    finish_reason: str | None = None
    served_model: str | None = None


@dataclass(frozen=True)
class ProviderCapabilities:
    """Provider-neutral capability metadata; unknown limits stay explicitly unknown."""

    streaming: Literal["incremental", "buffered", "unsupported"]
    structured_output: Literal["native_json", "prompted_json", "unsupported"]
    context_window_tokens: int | None = None
    max_output_tokens: int | None = None
    output_control: Literal["enforced", "advisory", "unsupported"] = "enforced"


@dataclass(frozen=True)
class RequestLimitReport:
    estimated_input_tokens: int
    requested_output_tokens: int
    configured_context_limit: int | None
    estimator: str = "utf8_bytes_div_3_approx"

    @property
    def total_estimated_tokens(self) -> int:
        return self.estimated_input_tokens + self.requested_output_tokens

    @property
    def effective_context_limit(self) -> int | None:
        return self.configured_context_limit

    @property
    def status(self) -> str:
        if self.effective_context_limit is None:
            return "unknown"
        return "within_limit" if self.total_estimated_tokens <= self.effective_context_limit else "over_limit"


class ProviderContextLimitError(ValueError):
    """Safe preflight failure; includes counts only, never request content."""

    failure_class = "capability"


class ProviderTimeoutError(TimeoutError):
    """Normalized timeout classification without provider response content."""

    failure_class = "timeout"


class RequestLocalProviderState:
    """Legacy last-response fields isolated per async task for safe telemetry reads."""

    _request_state: ContextVar[dict]

    def _init_request_state(self) -> None:
        self._request_state = ContextVar(f"provider_state_{id(self)}", default={})

    def _get_request_value(self, key: str):
        state = getattr(self, "_request_state", None)
        if state is not None and key in state.get():
            return state.get()[key]
        return getattr(self, f"_last_{key}_snapshot", None)

    def request_local_value(self, key: str):
        state = getattr(self, "_request_state", None)
        return state.get().get(key) if state is not None else None

    def request_local_has(self, key: str) -> bool:
        state = getattr(self, "_request_state", None)
        return state is not None and key in state.get()

    def _set_request_value(self, key: str, value) -> None:
        if not hasattr(self, "_request_state"):
            self._init_request_state()
        state = dict(self._request_state.get())
        if value is None:
            try:
                in_request_task = asyncio.current_task() is not None
            except RuntimeError:
                in_request_task = False
            if in_request_task:
                state[key] = None
            else:
                state.pop(key, None)
        else:
            state[key] = value
        self._request_state.set(state)
        setattr(self, f"_last_{key}_snapshot", value)

    last_usage = property(lambda self: self._get_request_value("last_usage"),
                          lambda self, value: self._set_request_value("last_usage", value))
    last_finish_reason = property(lambda self: self._get_request_value("last_finish_reason"),
                                  lambda self, value: self._set_request_value("last_finish_reason", value))
    last_served_model = property(lambda self: self._get_request_value("last_served_model"),
                                 lambda self, value: self._set_request_value("last_served_model", value))
    last_requested_model = property(lambda self: self._get_request_value("last_requested_model"),
                                    lambda self, value: self._set_request_value("last_requested_model", value))
    last_structured_call = property(lambda self: self._get_request_value("last_structured_call"),
                                    lambda self, value: self._set_request_value("last_structured_call", value))
    last_retry_count = property(lambda self: self._get_request_value("last_retry_count"),
                                lambda self, value: self._set_request_value("last_retry_count", value))


def _usage_counts(provider) -> tuple[int | None, int | None]:
    local_value = getattr(provider, "request_local_value", None)
    usage = local_value("last_usage") if callable(local_value) else getattr(provider, "last_usage", None)
    values = []
    for names in (("prompt_tokens", "input_tokens"), ("completion_tokens", "output_tokens")):
        value = None
        for name in names:
            value = usage.get(name) if isinstance(usage, dict) else getattr(usage, name, None)
            if isinstance(value, int):
                break
            value = None
        values.append(value)
    return values[0], values[1]


async def request_via_legacy(provider, request: LLMRequest) -> LLMResponse:
    """Adapt the maintained legacy entry points to the normalized response shape."""
    started = time.perf_counter()
    try:
        if request.response_model is not None:
            method = provider.generate_structured
            if "max_output_tokens" in inspect.signature(method).parameters:
                call = method(
                    request.messages, request.response_model,
                    max_output_tokens=request.max_output_tokens,
                )
            else:
                call = method(request.messages, request.response_model)
            structured = await asyncio.wait_for(call, request.timeout_seconds) if request.timeout_seconds else await call
            text = None
        else:
            call = provider.generate(request.messages, request.temperature, request.max_output_tokens)
            text = await asyncio.wait_for(call, request.timeout_seconds) if request.timeout_seconds else await call
            structured = None
    except asyncio.TimeoutError:
        raise ProviderTimeoutError("The provider request timed out.") from None
    input_tokens, output_tokens = _usage_counts(provider)
    estimated_input = assess_request_limits(request.messages, 1, None).estimated_input_tokens
    if text is not None:
        output_text = text
    elif hasattr(structured, "model_dump_json"):
        output_text = structured.model_dump_json()
    elif structured is not None:
        output_text = json.dumps(structured, ensure_ascii=False, default=str)
    else:
        output_text = ""
    estimated_output = ceil(len(output_text.encode("utf-8")) / 3) if output_text else 0
    usage_source = (
        "reported" if input_tokens is not None and output_tokens is not None
        else "partial_reported" if input_tokens is not None or output_tokens is not None
        else "estimated"
    )
    return LLMResponse(
        text=text, structured=structured, request_id=request.request_id,
        correlation_id=request.correlation_id, workflow_id=request.workflow_id,
        provider=getattr(provider, "provider_name", type(provider).__name__),
        requested_model=getattr(provider, "model", None),
        served_model=getattr(provider, "last_served_model", None),
        input_tokens=input_tokens, output_tokens=output_tokens,
        estimated_input_tokens=estimated_input,
        estimated_output_tokens=estimated_output,
        usage_source=usage_source,
        latency_ms=round((time.perf_counter() - started) * 1000, 1),
        retry_count=getattr(provider, "last_retry_count", None),
        finish_reason=getattr(provider, "last_finish_reason", None),
    )


async def stream_via_legacy(provider, request: LLMRequest) -> AsyncIterator[LLMStreamEvent]:
    sequence = 0
    try:
        async with (asyncio.timeout(request.timeout_seconds)
                    if request.timeout_seconds else _no_timeout()):
            async for delta in provider.stream(
                request.messages, request.temperature, request.max_output_tokens,
            ):
                yield LLMStreamEvent(
                    request_id=request.request_id, sequence=sequence, delta=delta,
                    served_model=getattr(provider, "last_served_model", None),
                )
                sequence += 1
        yield LLMStreamEvent(
            request_id=request.request_id, sequence=sequence,
            finish_reason=getattr(provider, "last_finish_reason", None),
            served_model=getattr(provider, "last_served_model", None),
        )
    except asyncio.TimeoutError:
        raise ProviderTimeoutError("The provider stream timed out.") from None


class _no_timeout:
    async def __aenter__(self):
        return None

    async def __aexit__(self, *_args):
        return False


def assess_request_limits(messages: list[LLMMessage], requested_output_tokens: int,
                          context_limit_tokens: int | None,
                          capabilities: ProviderCapabilities | None = None) -> RequestLimitReport:
    """Estimate request size and enforce only an explicitly declared hard limit.

    Providers do not expose a common tokenizer. UTF-8 byte length / 3 is a labelled
    approximation, not provider token usage or a model-quality measure. If neither
    the app config nor provider declares a context window, the limit status is
    ``unknown`` and callers must not claim context-window acceptance.
    """
    provider_limit = capabilities.context_window_tokens if capabilities else None
    limits = [value for value in (context_limit_tokens, provider_limit) if value is not None]
    effective_limit = min(limits) if limits else None
    if requested_output_tokens < 1:
        raise ValueError("Requested output token limit must be positive.")
    if capabilities and capabilities.max_output_tokens is not None:
        if requested_output_tokens > capabilities.max_output_tokens:
            raise ProviderContextLimitError("Requested output exceeds the provider's declared output limit.")
    input_bytes = sum(len(message.content.encode("utf-8")) for message in messages)
    estimated_input = ceil(input_bytes / 3) + 4 * len(messages)
    report = RequestLimitReport(
        estimated_input_tokens=estimated_input,
        requested_output_tokens=requested_output_tokens,
        configured_context_limit=effective_limit,
    )
    if report.status == "over_limit":
        raise ProviderContextLimitError(
            f"Estimated request ({report.total_estimated_tokens} tokens) exceeds the "
            f"configured context limit ({effective_limit}); no provider request was sent."
        )
    return report


class LLMProvider(Protocol):
    capabilities: ProviderCapabilities

    async def generate(self, messages: list[LLMMessage], temperature: float, max_output_tokens: int) -> str: ...
    def stream(self, messages: list[LLMMessage], temperature: float, max_output_tokens: int) -> AsyncIterator[str]: ...
    async def generate_structured(self, messages: list[LLMMessage], response_model: type[BaseModel]) -> BaseModel: ...
    async def request(self, request: LLMRequest) -> LLMResponse: ...
    def stream_request(self, request: LLMRequest) -> AsyncIterator[LLMStreamEvent]: ...
