from dataclasses import dataclass, field, replace
from math import ceil
import asyncio
import inspect
import json
import time
from typing import Any, AsyncIterator, Literal, Protocol
from contextvars import ContextVar
from contextlib import asynccontextmanager
from uuid import uuid4
from pydantic import BaseModel, ValidationError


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
    evaluation_run_id: str | None = None
    evaluation_case_id: str | None = None
    output_budget_policy: Literal["required", "advisory"] = "required"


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
    cached_input_tokens: int | None = None
    uncached_input_tokens: int | None = None
    reasoning_output_tokens: int | None = None


@dataclass(frozen=True)
class LLMStreamEvent:
    request_id: str
    sequence: int
    delta: str = ""
    finish_reason: str | None = None
    served_model: str | None = None
    done: bool = False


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


class ProviderCapabilityContractError(ValueError):
    """The selected provider cannot perform a normalized request operation."""

    failure_class = "capability"


class ProviderTimeoutError(TimeoutError):
    """Normalized timeout classification without provider response content."""

    failure_class = "timeout"


class StructuredResponseError(ValueError):
    """Safe, content-free validation failure for normalized structured output."""

    def __init__(self, safe_reason: str = "response:invalid_structure", *,
                 failure_class: str = "contract"):
        self.safe_reason = safe_reason
        self.failure_class = failure_class
        super().__init__("The provider returned an invalid structured response.")


class RequestLocalProviderState:
    """Legacy last-response fields isolated per async task for safe telemetry reads."""

    _request_state: ContextVar[dict]

    def _init_request_state(self) -> None:
        self._request_state = ContextVar(f"provider_state_{id(self)}", default={})

    def _get_request_value(self, key: str):
        state = getattr(self, "_request_state", None)
        if state is not None:
            try:
                in_request_task = asyncio.current_task() is not None
            except RuntimeError:
                in_request_task = False
            if in_request_task:
                return state.get().get(key)
            if key in state.get():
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


def usage_count(value, *path) -> int | None:
    for key in path:
        value = value.get(key) if isinstance(value, dict) else getattr(value, key, None)
    return value if type(value) is int and value >= 0 else None


def usage_details(usage, input_tokens, output_tokens) -> tuple[int | None, int | None, int | None]:
    """Reported token subsets only; unknown fields stay unknown.

    Cached/uncached tokens are subsets of input, reasoning is a subset of
    output. Conflicting formats and impossible counts are not trusted, and
    missing subsets are not calculated by subtracting other reported values.
    """
    def consistent(*values):
        observed = {value for value in values if value is not None}
        return next(iter(observed)) if len(observed) == 1 else None

    cache = consistent(usage_count(usage, "prompt_cache_hit_tokens"),
                       usage_count(usage, "prompt_tokens_details", "cached_tokens"),
                       usage_count(usage, "input_tokens_details", "cached_tokens"))
    uncached = usage_count(usage, "prompt_cache_miss_tokens")
    reasoning = consistent(usage_count(usage, "completion_tokens_details", "reasoning_tokens"),
                           usage_count(usage, "output_tokens_details", "reasoning_tokens"))
    return validate_usage_subsets(input_tokens, output_tokens, cache, uncached, reasoning)


def validate_usage_subsets(input_tokens, output_tokens, cached, uncached, reasoning):
    def subset(value, total):
        return value if type(value) is int and type(total) is int and 0 <= value <= total else None
    cached, uncached = subset(cached, input_tokens), subset(uncached, input_tokens)
    if cached is not None and uncached is not None and cached + uncached != input_tokens:
        cached = uncached = None
    return cached, uncached, subset(reasoning, output_tokens)


def provider_usage(provider):
    local_value = getattr(provider, "request_local_value", None)
    return local_value("last_usage") if callable(local_value) else getattr(provider, "last_usage", None)


def _usage_counts(provider) -> tuple[int | None, int | None]:
    usage = provider_usage(provider)
    def first(*keys):
        return next((value for key in keys if (value := usage_count(usage, key)) is not None), None)
    return first("prompt_tokens", "input_tokens"), first("completion_tokens", "output_tokens")


async def request_via_legacy(provider, request: LLMRequest) -> LLMResponse:
    """Adapt the maintained legacy entry points to the normalized response shape."""
    started = time.perf_counter()
    try:
        if request.response_model is not None:
            method = provider.generate_structured
            parameters = inspect.signature(method).parameters
            optional_kwargs = {}
            if "max_output_tokens" in parameters:
                optional_kwargs["max_output_tokens"] = request.max_output_tokens
            if "temperature" in parameters:
                optional_kwargs["temperature"] = request.temperature
            call = method(request.messages, request.response_model, **optional_kwargs)
            structured = await asyncio.wait_for(call, request.timeout_seconds) if request.timeout_seconds else await call
            try:
                if isinstance(structured, str):
                    structured = request.response_model.model_validate_json(structured)
                else:
                    structured = request.response_model.model_validate(structured)
            except json.JSONDecodeError:
                raise StructuredResponseError(
                    "response:invalid_json", failure_class="malformed_response",
                ) from None
            except ValidationError as exc:
                invalid_json = any(item.get("type") == "json_invalid" for item in exc.errors())
                reason = (
                    "response:invalid_json"
                    if invalid_json
                    else "response:invalid_structure"
                )
                raise StructuredResponseError(
                    reason,
                    failure_class="malformed_response" if invalid_json else "schema_validation",
                ) from None
            except Exception:
                raise StructuredResponseError(
                    "response:invalid_structure", failure_class="malformed_response",
                ) from None
            text = None
        else:
            call = provider.generate(request.messages, request.temperature, request.max_output_tokens)
            text = await asyncio.wait_for(call, request.timeout_seconds) if request.timeout_seconds else await call
            structured = None
    except asyncio.TimeoutError:
        raise ProviderTimeoutError("The provider request timed out.") from None
    input_tokens, output_tokens = _usage_counts(provider)
    cached, uncached, reasoning = usage_details(provider_usage(provider), input_tokens, output_tokens)
    estimated_input = assess_request_limits(request.messages, 1, None).estimated_input_tokens
    if text is not None:
        output_text = text
    elif hasattr(structured, "model_dump_json"):
        output_text = structured.model_dump_json()
    elif structured is not None:
        output_text = json.dumps(structured, ensure_ascii=False, default=str)
    else:
        output_text = None
    estimated_output = ceil(len(output_text.encode("utf-8")) / 3) if output_text is not None else None
    local_value = getattr(provider, "request_local_value", None)
    metadata = lambda name: local_value(name) if callable(local_value) else getattr(provider, name, None)
    usage_source = (
        "reported" if input_tokens is not None and output_tokens is not None
        else "partial_reported" if input_tokens is not None or output_tokens is not None
        else "estimated" if estimated_output is not None
        else "unknown"
    )
    return LLMResponse(
        text=text, structured=structured, request_id=request.request_id,
        correlation_id=request.correlation_id, workflow_id=request.workflow_id,
        provider=getattr(provider, "provider_name", type(provider).__name__),
        requested_model=getattr(provider, "model", None),
        served_model=metadata("last_served_model"),
        input_tokens=input_tokens, output_tokens=output_tokens,
        estimated_input_tokens=estimated_input,
        estimated_output_tokens=estimated_output,
        usage_source=usage_source,
        latency_ms=round((time.perf_counter() - started) * 1000, 1),
        retry_count=metadata("last_retry_count"),
        finish_reason=metadata("last_finish_reason"),
        cached_input_tokens=cached, uncached_input_tokens=uncached,
        reasoning_output_tokens=reasoning,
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
            finish_reason=getattr(provider, "last_finish_reason", None), done=True,
            served_model=getattr(provider, "last_served_model", None),
        )
    except asyncio.TimeoutError:
        raise ProviderTimeoutError("The provider stream timed out.") from None


class _no_timeout:
    async def __aenter__(self):
        return None

    async def __aexit__(self, *_args):
        return False


_REQUEST_DEADLINES: ContextVar[tuple] = ContextVar("psyche_request_deadlines", default=())


@asynccontextmanager
async def _request_deadline(seconds):
    """Expose the actual active asyncio deadline to nested trace boundaries."""
    if not seconds:
        yield
        return
    scope = asyncio.timeout(seconds)
    token = _REQUEST_DEADLINES.set((*_REQUEST_DEADLINES.get(), (asyncio.current_task(), scope)))
    try:
        async with scope:
            yield
    finally:
        _REQUEST_DEADLINES.reset(token)


def request_deadline_expired() -> bool:
    task = asyncio.current_task()
    return any(owner is task and scope.expired() for owner, scope in _REQUEST_DEADLINES.get())


async def request_provider(provider, request: LLMRequest) -> LLMResponse:
    """Invoke the normalized contract, adapting only providers that lack it."""
    preflight_provider_request(provider, request)
    method = getattr(provider, "request", None)
    try:
        async with _request_deadline(request.timeout_seconds):
            response = (
                await method(request) if callable(method)
                else await request_via_legacy(provider, request)
            )
    except ProviderTimeoutError:
        raise
    except TimeoutError:
        raise ProviderTimeoutError("The provider request timed out.") from None
    if not isinstance(response, LLMResponse):
        raise StructuredResponseError("response:invalid_contract")
    if response.request_id != request.request_id:
        raise StructuredResponseError("response:request_id_mismatch")
    if request.response_model is not None:
        try:
            if isinstance(response.structured, str):
                structured = request.response_model.model_validate_json(response.structured)
            else:
                structured = request.response_model.model_validate(response.structured)
        except json.JSONDecodeError:
            raise StructuredResponseError(
                "response:invalid_json", failure_class="malformed_response",
            ) from None
        except ValidationError as exc:
            invalid_json = any(item.get("type") == "json_invalid" for item in exc.errors())
            reason = (
                "response:invalid_json"
                if invalid_json
                else "response:invalid_structure"
            )
            raise StructuredResponseError(
                reason,
                failure_class="malformed_response" if invalid_json else "schema_validation",
            ) from None
        except Exception:
            raise StructuredResponseError(
                "response:invalid_structure", failure_class="malformed_response",
            ) from None
        response = replace(response, structured=structured)
    elif not isinstance(response.text, str):
        raise StructuredResponseError(
            "response:missing_text", failure_class="malformed_response",
        )
    elif not response.text.strip():
        raise StructuredResponseError(
            "response:empty_text", failure_class="malformed_response",
        )
    response = replace(
        response,
        correlation_id=response.correlation_id or request.correlation_id,
        workflow_id=response.workflow_id or request.workflow_id,
    )
    return response


def stream_provider(provider, request: LLMRequest) -> AsyncIterator[LLMStreamEvent]:
    """Stream normalized events; legacy providers are adapted at this boundary."""
    preflight_provider_request(provider, request, streaming=True)
    method = getattr(provider, "stream_request", None)
    events = method(request) if callable(method) else stream_via_legacy(provider, request)

    async def normalized_events():
        expected_sequence = 0
        completed = False
        try:
            async with _request_deadline(request.timeout_seconds):
                async for event in events:
                    if completed:
                        raise StructuredResponseError("stream:event_after_completion")
                    if not isinstance(event, LLMStreamEvent) or event.sequence != expected_sequence:
                        raise StructuredResponseError("stream:invalid_event_sequence")
                    if event.request_id != request.request_id:
                        raise StructuredResponseError("stream:request_id_mismatch")
                    expected_sequence += 1
                    completed = event.done
                    yield event
            if not completed:
                raise StructuredResponseError("stream:missing_completion_event")
        except ProviderTimeoutError:
            raise
        except TimeoutError:
            raise ProviderTimeoutError("The provider stream timed out.") from None

    return normalized_events()


def preflight_provider_request(provider, request: LLMRequest, *, streaming: bool = False) -> None:
    """Enforce declared capabilities and hard limits before any provider invocation."""
    if request.output_budget_policy not in {"required", "advisory"}:
        raise ProviderCapabilityContractError("The output-budget policy is invalid.")
    capabilities = getattr(provider, "capabilities", None)
    if streaming and capabilities is not None and capabilities.streaming == "unsupported":
        raise ProviderCapabilityContractError("The provider does not support streaming.")
    if (request.response_model is not None and capabilities is not None
            and capabilities.structured_output == "unsupported"):
        raise ProviderCapabilityContractError("The provider does not support structured output.")
    if (capabilities is not None and request.output_budget_policy == "required"
            and capabilities.output_control != "enforced"):
        raise ProviderCapabilityContractError(
            "The provider cannot enforce the required output-token budget."
        )
    assess_request_limits(
        request.messages, request.max_output_tokens,
        getattr(provider, "context_limit_tokens", None), capabilities,
    )


def build_request(provider, messages: list[LLMMessage], *, response_model=None,
                  temperature: float | None = None, max_output_tokens: int | None = None,
                  timeout_seconds: float | None = None, prompt_version: str | None = None,
                  evaluation_run_id: str | None = None,
                  evaluation_case_id: str | None = None) -> LLMRequest:
    """Build a request using the operation's validated configuration defaults."""
    defaults = getattr(provider, "request_defaults", {}) or {}
    operation = getattr(provider, "operation", "conversation")
    return LLMRequest(
        messages=messages,
        operation=operation,
        temperature=(temperature if temperature is not None else defaults.get("temperature", 0.0)),
        max_output_tokens=(
            max_output_tokens if max_output_tokens is not None
            else defaults.get("max_output_tokens", 512)
        ),
        output_budget_policy=defaults.get("output_budget_policy") or "required",
        response_model=response_model,
        prompt_version=prompt_version,
        timeout_seconds=(
            timeout_seconds if timeout_seconds is not None
            else defaults.get("request_timeout_seconds")
        ),
        evaluation_run_id=evaluation_run_id,
        evaluation_case_id=evaluation_case_id,
    )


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
