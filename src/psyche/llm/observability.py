"""Content-free, in-memory provider request tracing."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace
from functools import wraps
import hashlib
import json
import logging
from math import ceil
from pathlib import Path
import sqlite3
import threading
import time
from uuid import UUID, uuid4

from .base import (
    LLMMessage, LLMRequest, LLMResponse, LLMStreamEvent,
    assess_request_limits, request_deadline_expired, request_provider, stream_provider,
    usage_details, validate_usage_subsets,
)
from .errors import failure_class_for

_TRACE_CONTEXT: ContextVar[dict] = ContextVar("psyche_llm_trace_context", default={})
_LOGGER = logging.getLogger(__name__)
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


@contextmanager
def trace_evaluation_case(run_id: str | None, case_id: str | None):
    """Attach opaque evaluation identifiers to nested provider requests."""
    context = current_trace_context()
    if run_id is not None:
        context["evaluation_run_id"] = str(run_id)
    if case_id is not None:
        context["evaluation_case_id"] = str(case_id)
    token = _TRACE_CONTEXT.set(context)
    try:
        yield
    finally:
        _TRACE_CONTEXT.reset(token)


def _estimated_tokens(messages: list[LLMMessage]) -> int:
    return assess_request_limits(messages, 1, None).estimated_input_tokens


def _usage_value(usage, names: tuple[str, ...]) -> int | None:
    for name in names:
        value = usage.get(name) if isinstance(usage, dict) else getattr(usage, name, None)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    return None


class TraceCollector:
    """Bounded ephemeral trace store. Export contains metadata, never prompt text."""

    def __init__(self, max_records: int = 1000, persistent_store=None):
        self.max_records = max(1, int(max_records))
        self._records: list[dict] = []
        self.persistent_store = persistent_store
        self.persistence_failures = 0

    def add(self, record: dict) -> None:
        allowed = {
            "request_id", "correlation_id", "workflow_id", "operation", "provider",
            "requested_model", "served_model", "prompt_version", "input_tokens_estimated",
            "input_tokens_reported", "output_tokens_estimated", "output_tokens_reported",
            "usage_source", "estimated_cost_usd", "latency_ms", "first_delta_ms", "retry_count",
            "cached_input_tokens_reported", "uncached_input_tokens_reported", "reasoning_output_tokens_reported",
            "retry_limit", "request_timeout_seconds", "timeout", "finish_reason",
            "contract_failure", "error_class", "status", "evaluation_run_id",
            "evaluation_case_id",
        }
        safe = {key: value for key, value in record.items() if key in allowed}
        for key in ("request_id", "correlation_id", "workflow_id"):
            value = safe.get(key)
            if value is not None:
                try:
                    safe[key] = str(UUID(str(value)))
                except (ValueError, TypeError, AttributeError):
                    safe[key] = hashlib.sha256(str(value).encode("utf-8")).hexdigest()
        for key in ("evaluation_run_id", "evaluation_case_id"):
            value = safe.get(key)
            if value is not None:
                safe[key] = hashlib.sha256(str(value).encode("utf-8")).hexdigest()
        if len(self._records) >= self.max_records:
            del self._records[0]
        self._records.append(safe)
        if self.persistent_store is not None:
            try:
                self.persistent_store.add(safe)
            except Exception as exc:
                self.persistence_failures += 1
                _LOGGER.warning(
                    "Persistent provider telemetry write failed "
                    "(failure_count=%d, error_type=%s).",
                    self.persistence_failures, type(exc).__name__,
                )

    def export(self) -> dict:
        """Return a JSON-safe metadata snapshot; no content or credentials are kept."""
        return {"schema_version": 1, "records": [dict(item) for item in self._records]}

    def export_json(self) -> str:
        return json.dumps(self.export(), sort_keys=True)


class PersistentTraceStore:
    """Opt-in bounded SQLite sink for already-sanitized evaluation metadata."""

    def __init__(self, path: str | Path, max_records: int = 10000):
        self.path = Path(path).expanduser()
        self.max_records = max(1, int(max_records))
        self._lock = threading.Lock()

    def add(self, record: dict) -> None:
        payload = json.dumps(record, sort_keys=True, separators=(",", ":"))
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(self.path, timeout=5) as connection:
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS provider_evaluation_traces "
                    "(id INTEGER PRIMARY KEY AUTOINCREMENT, record_json TEXT NOT NULL)"
                )
                connection.execute(
                    "INSERT INTO provider_evaluation_traces (record_json) VALUES (?)",
                    (payload,),
                )
                connection.execute(
                    "DELETE FROM provider_evaluation_traces WHERE id NOT IN "
                    "(SELECT id FROM provider_evaluation_traces ORDER BY id DESC LIMIT ?)",
                    (self.max_records,),
                )

    def export(self) -> dict:
        if not self.path.exists():
            return {"schema_version": 1, "records": []}
        with self._lock, sqlite3.connect(self.path, timeout=5) as connection:
            try:
                rows = connection.execute(
                    "SELECT record_json FROM provider_evaluation_traces ORDER BY id"
                ).fetchall()
            except sqlite3.OperationalError:
                rows = []
        return {"schema_version": 1, "records": [json.loads(row[0]) for row in rows]}


class OperationProvider:
    """Bind operation metadata and collect one sanitized event per provider call."""

    def __init__(self, provider, operation: str, collector: TraceCollector,
                 request_defaults: dict | None = None):
        self._provider = provider
        self.operation = operation
        self.trace_collector = collector
        self.request_defaults = dict(request_defaults or {})

    def __getattr__(self, name):
        if name in {
            "last_usage", "last_finish_reason", "last_served_model",
            "last_requested_model", "last_structured_call", "last_retry_count",
        }:
            local_has = getattr(self._provider, "request_local_has", None)
            local_value = getattr(self._provider, "request_local_value", None)
            key = name
            if callable(local_value):
                try:
                    in_request_task = asyncio.current_task() is not None
                except RuntimeError:
                    in_request_task = False
                if in_request_task:
                    return local_value(key)
            if callable(local_has) and local_has(key):
                return local_value(key)
        return getattr(self._provider, name)

    async def request(self, request: LLMRequest) -> LLMResponse:
        request = self._request_context(request)
        token, context, started, estimate = self._begin(request)
        error = None
        response = None
        try:
            response = await request_provider(self._provider, request)
            return response
        except BaseException as exc:
            error = exc
            raise
        finally:
            self._finish(
                started, context, estimate, request.messages,
                status="error" if error else "success", error=error,
                response=response,
            )
            _TRACE_CONTEXT.reset(token)

    def stream_request(self, request: LLMRequest):
        async def events():
            effective_request = self._request_context(request)
            token, context, started, estimate = self._begin(effective_request)
            error = None
            output_bytes = 0
            try:
                stream = stream_provider(self._provider, effective_request)
                expected_sequence = 0
                async for event in stream:
                    if (not isinstance(event, LLMStreamEvent)
                            or event.request_id != effective_request.request_id
                            or event.sequence != expected_sequence):
                        raise ValueError("Provider returned an invalid normalized stream event.")
                    expected_sequence += 1
                    if event.delta and "first_delta_ms" not in context:
                        # Adapter boundary, not browser-visible or acoustic latency.
                        context["first_delta_ms"] = round((time.perf_counter() - started) * 1000, 1)
                    output_bytes += len(event.delta.encode("utf-8"))
                    if event.done:
                        context["finish_reason"] = event.finish_reason
                    yield event
            except BaseException as exc:
                error = exc
                raise
            finally:
                self._finish(
                    started, context, estimate, effective_request.messages,
                    status="error" if error else "success", error=error,
                    output_estimate=(
                        ceil(output_bytes / 3) if error is None or output_bytes else None
                    ),
                )
                _TRACE_CONTEXT.reset(token)
        return events()

    def _begin(self, request: LLMRequest):
        context = current_trace_context()
        context.pop("first_delta_ms", None)
        context.update({
            "operation": self.operation,
            "request_id": request.request_id,
            "workflow_id": request.workflow_id,
            "correlation_id": request.correlation_id,
            "prompt_version": request.prompt_version or context.get("prompt_version")
            or _OPERATION_PROMPT_VERSIONS.get(self.operation),
            "request_timeout_seconds": request.timeout_seconds,
            "evaluation_run_id": request.evaluation_run_id or context.get("evaluation_run_id"),
            "evaluation_case_id": request.evaluation_case_id or context.get("evaluation_case_id"),
        })
        token = _TRACE_CONTEXT.set(context)
        return token, context, time.perf_counter(), _estimated_tokens(request.messages)

    def _request_context(self, request: LLMRequest) -> LLMRequest:
        context = current_trace_context()
        return replace(
            request,
            operation=self.operation,
            correlation_id=request.correlation_id or context.get("correlation_id") or str(uuid4()),
            workflow_id=request.workflow_id or context.get("workflow_id") or str(uuid4()),
            prompt_version=request.prompt_version or context.get("prompt_version")
            or _OPERATION_PROMPT_VERSIONS.get(self.operation),
            evaluation_run_id=request.evaluation_run_id or context.get("evaluation_run_id"),
            evaluation_case_id=request.evaluation_case_id or context.get("evaluation_case_id"),
        )

    def _finish(self, started, context, input_estimate, messages, *, status,
                error=None, prompt_version=None, output_estimate=None, response=None):
        local_value = getattr(self._provider, "request_local_value", None)
        usage = (local_value("last_usage") if callable(local_value)
                 else getattr(self._provider, "last_usage", None))
        input_reported = (
            response.input_tokens if response is not None
            else _usage_value(usage, ("prompt_tokens", "input_tokens"))
        )
        output_reported = (
            response.output_tokens if response is not None
            else _usage_value(usage, ("completion_tokens", "output_tokens"))
        )
        cached, uncached, reasoning = (
            validate_usage_subsets(input_reported, output_reported, response.cached_input_tokens,
                                   response.uncached_input_tokens, response.reasoning_output_tokens)
            if response is not None else usage_details(usage, input_reported, output_reported)
        )
        # Completion content is intentionally not accepted by this method.
        latency_ms = round((time.perf_counter() - started) * 1000, 1)
        request_timeout = context.get("request_timeout_seconds")
        timeout = bool(error) and (
            isinstance(error, (TimeoutError, asyncio.TimeoutError))
            or "timeout" in type(error).__name__.casefold()
            or (
                isinstance(error, asyncio.CancelledError)
                and request_deadline_expired()
            )
        )
        failure = failure_class_for(error) if error is not None else None
        if timeout:
            failure = "timeout"
        elif isinstance(error, asyncio.CancelledError):
            failure = "cancelled"
        rates = getattr(self._provider, "cost_per_1k_tokens", None) or {}
        in_cost = rates.get("input")
        out_cost = rates.get("output")
        effective_in = input_reported if input_reported is not None else input_estimate
        effective_out = output_reported if output_reported is not None else output_estimate
        estimated_cost = None
        if (in_cost is not None and effective_in is not None
                and out_cost is not None and effective_out is not None):
            estimated_cost = round(
                effective_in * float(in_cost) + effective_out * float(out_cost),
                8,
            ) / 1000
        collector_record = {
            "request_id": context.get("request_id") or str(uuid4()),
            "correlation_id": context["correlation_id"],
            "workflow_id": context["workflow_id"],
            "operation": self.operation,
            "provider": getattr(self._provider, "provider_name", type(self._provider).__name__),
            "requested_model": (
                response.requested_model if response is not None
                else getattr(self._provider, "model", None)
            ),
            "served_model": (
                response.served_model if response is not None
                else local_value("last_served_model") if callable(local_value)
                else getattr(self._provider, "last_served_model", None)
            ),
            "prompt_version": prompt_version or context.get("prompt_version"),
            "input_tokens_estimated": (
                response.estimated_input_tokens if response is not None
                else input_estimate
            ),
            "input_tokens_reported": input_reported,
            "output_tokens_estimated": (
                response.estimated_output_tokens if response is not None
                else output_estimate
            ),
            "output_tokens_reported": output_reported,
            "cached_input_tokens_reported": cached,
            "uncached_input_tokens_reported": uncached,
            "reasoning_output_tokens_reported": reasoning,
            "usage_source": (
                response.usage_source if response is not None else
                "reported" if input_reported is not None and output_reported is not None
                else "partial_reported" if input_reported is not None or output_reported is not None
                else "estimated" if output_estimate is not None
                else "unknown"
            ),
            "estimated_cost_usd": estimated_cost,
            "latency_ms": latency_ms,
            "first_delta_ms": context.get("first_delta_ms"),
            "retry_count": (
                response.retry_count if response is not None else
                local_value("last_retry_count") if callable(local_value)
                else getattr(self._provider, "last_retry_count", None)
            ),
            "retry_limit": getattr(self._provider, "max_retries", None),
            "request_timeout_seconds": request_timeout or getattr(
                self._provider, "request_timeout_seconds", None,
            ),
            "timeout": bool(timeout),
            "finish_reason": (
                response.finish_reason if response is not None else
                context.get("finish_reason") or (
                    local_value("last_finish_reason") if callable(local_value)
                    else getattr(self._provider, "last_finish_reason", None)
                )
            ),
            "contract_failure": str(getattr(error, "safe_reason", ""))[:160] if failure == "contract" else None,
            "error_class": failure,
            "status": status,
            "evaluation_run_id": context.get("evaluation_run_id"),
            "evaluation_case_id": context.get("evaluation_case_id"),
        }
        self.trace_collector.add(collector_record)

    async def generate(self, messages, temperature, max_output_tokens):
        response = await self.request(LLMRequest(
            messages=messages, operation=self.operation, temperature=temperature,
            max_output_tokens=max_output_tokens,
        ))
        if response.text is None:
            raise ValueError("Provider returned no text response.")
        return response.text

    async def generate_structured(self, messages, response_model, max_output_tokens=None):
        response = await self.request(LLMRequest(
            messages=messages, operation=self.operation,
            response_model=response_model,
            max_output_tokens=(512 if max_output_tokens is None else max_output_tokens),
        ))
        return response.structured

    def stream(self, messages, temperature, max_output_tokens):
        async def traced_stream():
            request = LLMRequest(
                messages=messages, operation=self.operation, temperature=temperature,
                max_output_tokens=max_output_tokens,
            )
            async for event in self.stream_request(request):
                if event.delta:
                    yield event.delta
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
