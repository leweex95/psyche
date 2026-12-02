"""Content-free, in-memory provider request tracing."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import hashlib
import inspect
import json
from math import ceil
import time
from uuid import UUID, uuid4

from .base import (
    LLMMessage, LLMRequest, LLMResponse, assess_request_limits,
    request_via_legacy, stream_via_legacy,
)

_TRACE_CONTEXT: ContextVar[dict] = ContextVar("psyche_llm_trace_context", default={})
_OPERATION_PROMPT_VERSIONS = {
    "conversation": "conversation-methodology-current",
    "safety": "safety-assessment-current",
    "verification": "semantic-verification-v2",
    "consolidation": "consolidation-current",
}


def current_trace_context() -> dict:
    return dict(_TRACE_CONTEXT.get())


@contextmanager
def trace_prompt_version(prompt_version: str | None):
    context = current_trace_context()
    if prompt_version:
        context["prompt_version"] = prompt_version
    token = _TRACE_CONTEXT.set(context)
    try:
        yield
    finally:
        _TRACE_CONTEXT.reset(token)


def _estimated_tokens(messages: list[LLMMessage]) -> int:
    return assess_request_limits(messages, 1, None).estimated_input_tokens


def _estimated_text_tokens(text: str) -> int:
    return ceil(len(text.encode("utf-8")) / 3) if text else 0


def _usage_value(usage, names: tuple[str, ...]) -> int | None:
    for name in names:
        value = usage.get(name) if isinstance(usage, dict) else getattr(usage, name, None)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    return None


class TraceCollector:
    """Bounded ephemeral trace store. Export contains metadata, never prompt text."""

    def __init__(self, max_records: int = 1000):
        self.max_records = max(1, int(max_records))
        self._records: list[dict] = []

    def add(self, record: dict) -> None:
        allowed = {
            "request_id", "correlation_id", "workflow_id", "operation", "provider",
            "requested_model", "served_model", "prompt_version", "input_tokens_estimated",
            "input_tokens_reported", "output_tokens_estimated", "output_tokens_reported",
            "usage_source", "estimated_cost_usd", "latency_ms", "retry_count",
            "retry_limit", "request_timeout_seconds", "timeout", "finish_reason",
            "contract_failure", "error_class", "status",
        }
        safe = {key: value for key, value in record.items() if key in allowed}
        for key in ("request_id", "correlation_id", "workflow_id"):
            value = safe.get(key)
            if value is not None:
                try:
                    safe[key] = str(UUID(str(value)))
                except (ValueError, TypeError, AttributeError):
                    safe[key] = hashlib.sha256(str(value).encode("utf-8")).hexdigest()
        if len(self._records) >= self.max_records:
            del self._records[0]
        self._records.append(safe)

    def export(self) -> dict:
        """Return a JSON-safe metadata snapshot; no content or credentials are kept."""
        return {"schema_version": 1, "records": [dict(item) for item in self._records]}

    def export_json(self) -> str:
        return json.dumps(self.export(), sort_keys=True)


class OperationProvider:
    """Bind operation metadata and collect one sanitized event per provider call."""

    def __init__(self, provider, operation: str, collector: TraceCollector):
        self._provider = provider
        self.operation = operation
        self.trace_collector = collector

    def __getattr__(self, name):
        if name in {
            "last_usage", "last_finish_reason", "last_served_model",
            "last_requested_model", "last_structured_call", "last_retry_count",
        }:
            local_has = getattr(self._provider, "request_local_has", None)
            local_value = getattr(self._provider, "request_local_value", None)
            key = name
            if callable(local_has) and local_has(key):
                return local_value(key)
        return getattr(self._provider, name)

    async def request(self, request: LLMRequest) -> LLMResponse:
        context = current_trace_context()
        context.update({
            "operation": self.operation,
            "request_id": request.request_id,
            "correlation_id": request.correlation_id or context.get("correlation_id") or str(uuid4()),
            "workflow_id": request.workflow_id or context.get("workflow_id") or str(uuid4()),
            "prompt_version": request.prompt_version or _OPERATION_PROMPT_VERSIONS.get(self.operation),
            "request_timeout_seconds": request.timeout_seconds,
        })
        token = _TRACE_CONTEXT.set(context)
        try:
            return await request_via_legacy(self, request)
        finally:
            _TRACE_CONTEXT.reset(token)

    def stream_request(self, request: LLMRequest):
        async def events():
            context = current_trace_context()
            context.update({
                "operation": self.operation,
                "request_id": request.request_id,
                "correlation_id": request.correlation_id or context.get("correlation_id") or str(uuid4()),
                "workflow_id": request.workflow_id or context.get("workflow_id") or str(uuid4()),
                "prompt_version": request.prompt_version or _OPERATION_PROMPT_VERSIONS.get(self.operation),
                "request_timeout_seconds": request.timeout_seconds,
            })
            token = _TRACE_CONTEXT.set(context)
            try:
                async for event in stream_via_legacy(self, request):
                    yield event
            finally:
                _TRACE_CONTEXT.reset(token)
        return events()

    def _begin(self, messages):
        context = current_trace_context()
        context.update({
            "operation": self.operation,
            "workflow_id": context.get("workflow_id") or str(uuid4()),
            "correlation_id": context.get("correlation_id") or str(uuid4()),
            "prompt_version": context.get("prompt_version")
            or _OPERATION_PROMPT_VERSIONS.get(self.operation),
        })
        token = _TRACE_CONTEXT.set(context)
        return token, context, time.perf_counter(), _estimated_tokens(messages)

    def _finish(self, started, context, input_estimate, messages, *, status,
                error=None, prompt_version=None, output_estimate=0):
        local_value = getattr(self._provider, "request_local_value", None)
        usage = (local_value("last_usage") if callable(local_value)
                 else getattr(self._provider, "last_usage", None))
        input_reported = _usage_value(usage, ("prompt_tokens", "input_tokens"))
        output_reported = _usage_value(usage, ("completion_tokens", "output_tokens"))
        # Completion content is intentionally not accepted by this method.
        latency_ms = round((time.perf_counter() - started) * 1000, 1)
        request_timeout = context.get("request_timeout_seconds")
        timeout = bool(error) and (
            isinstance(error, (TimeoutError, asyncio.TimeoutError))
            or "timeout" in type(error).__name__.casefold()
            or (
                isinstance(error, asyncio.CancelledError)
                and request_timeout is not None
                and latency_ms >= float(request_timeout) * 900
            )
        )
        failure = getattr(error, "failure_class", None) if error else None
        if timeout:
            failure = "timeout"
        elif isinstance(error, asyncio.CancelledError):
            failure = "cancelled"
        if failure is None and error is not None:
            failure = "contract" if "structured" in type(error).__name__.casefold() else "provider"
        rates = getattr(self._provider, "cost_per_1k_tokens", None) or {}
        in_cost = rates.get("input")
        out_cost = rates.get("output")
        effective_in = input_reported if input_reported is not None else input_estimate
        effective_out = output_reported if output_reported is not None else output_estimate
        estimated_cost = None
        if in_cost is not None or out_cost is not None:
            estimated_cost = round(
                (effective_in * float(in_cost or 0) + effective_out * float(out_cost or 0)) / 1000,
                8,
            )
        collector_record = {
            "request_id": context.get("request_id") or str(uuid4()),
            "correlation_id": context["correlation_id"],
            "workflow_id": context["workflow_id"],
            "operation": self.operation,
            "provider": getattr(self._provider, "provider_name", type(self._provider).__name__),
            "requested_model": getattr(self._provider, "model", None),
            "served_model": (
                local_value("last_served_model") if callable(local_value)
                else getattr(self._provider, "last_served_model", None)
            ),
            "prompt_version": prompt_version or context.get("prompt_version"),
            "input_tokens_estimated": input_estimate,
            "input_tokens_reported": input_reported,
            "output_tokens_estimated": output_estimate,
            "output_tokens_reported": output_reported,
            "usage_source": (
                "reported" if input_reported is not None and output_reported is not None
                else "partial_reported" if input_reported is not None or output_reported is not None
                else "estimated"
            ),
            "estimated_cost_usd": estimated_cost,
            "latency_ms": latency_ms,
            "retry_count": (
                local_value("last_retry_count") if callable(local_value)
                else getattr(self._provider, "last_retry_count", None)
            ),
            "retry_limit": getattr(self._provider, "max_retries", None),
            "request_timeout_seconds": request_timeout or getattr(
                self._provider, "request_timeout_seconds", None,
            ),
            "timeout": bool(timeout),
            "finish_reason": (
                local_value("last_finish_reason") if callable(local_value)
                else getattr(self._provider, "last_finish_reason", None)
            ),
            "contract_failure": str(getattr(error, "safe_reason", ""))[:160] if failure == "contract" else None,
            "error_class": failure,
            "status": status,
        }
        self.trace_collector.add(collector_record)

    async def generate(self, messages, temperature, max_output_tokens):
        token, context, started, estimate = self._begin(messages)
        error = None
        try:
            result = await self._provider.generate(messages, temperature, max_output_tokens)
            return result
        except BaseException as exc:
            error = exc
            raise
        finally:
            self._finish(started, context, estimate, messages,
                         status="error" if error else "success", error=error,
                         output_estimate=_estimated_text_tokens(result) if error is None else 0)
            _TRACE_CONTEXT.reset(token)

    async def generate_structured(self, messages, response_model, max_output_tokens=None):
        token, context, started, estimate = self._begin(messages)
        error = None
        try:
            method = self._provider.generate_structured
            if max_output_tokens is not None and "max_output_tokens" in inspect.signature(method).parameters:
                result = await method(
                    messages, response_model, max_output_tokens=max_output_tokens,
                )
            else:
                result = await method(messages, response_model)
            return result
        except BaseException as exc:
            error = exc
            raise
        finally:
            local_value = getattr(self._provider, "request_local_value", None)
            call = (local_value("last_structured_call") if callable(local_value)
                    else getattr(self._provider, "last_structured_call", None))
            self._finish(
                started, context, estimate, messages,
                status="error" if error else "success", error=error,
                prompt_version=(call or {}).get("prompt_version") if isinstance(call, dict) else None,
                output_estimate=(
                    _estimated_text_tokens(result.model_dump_json())
                    if error is None and hasattr(result, "model_dump_json") else 0
                ),
            )
            _TRACE_CONTEXT.reset(token)

    def stream(self, messages, temperature, max_output_tokens):
        async def traced_stream():
            token, context, started, estimate = self._begin(messages)
            error = None
            output_chars = 0
            try:
                async for part in self._provider.stream(messages, temperature, max_output_tokens):
                    output_chars += len(part.encode("utf-8"))
                    yield part
            except BaseException as exc:
                error = exc
                raise
            finally:
                self._finish(started, context, estimate, messages,
                             status="error" if error else "success", error=error,
                             output_estimate=ceil(output_chars / 3))
                _TRACE_CONTEXT.reset(token)
        return traced_stream()


def workflow_trace(function):
    """Give nested provider calls a shared ephemeral workflow/correlation ID."""
    @wraps(function)
    async def async_wrapper(*args, **kwargs):
        current = current_trace_context()
        if current.get("workflow_id"):
            return await function(*args, **kwargs)
        token = _TRACE_CONTEXT.set({"workflow_id": str(uuid4()), "correlation_id": str(uuid4())})
        try:
            return await function(*args, **kwargs)
        finally:
            _TRACE_CONTEXT.reset(token)

    @wraps(function)
    async def generator_wrapper(*args, **kwargs):
        current = current_trace_context()
        token = None
        if not current.get("workflow_id"):
            token = _TRACE_CONTEXT.set({"workflow_id": str(uuid4()), "correlation_id": str(uuid4())})
        try:
            async for item in function(*args, **kwargs):
                yield item
        finally:
            if token is not None:
                _TRACE_CONTEXT.reset(token)

    import inspect
    return generator_wrapper if inspect.isasyncgenfunction(function) else async_wrapper
