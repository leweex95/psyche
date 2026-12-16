from typing import AsyncIterator
import os
import asyncio
import json
import time
import inspect

from pydantic import ValidationError

from .base import (
    LLMMessage, LLMRequest, LLMResponse, LLMStreamEvent, ProviderCapabilities,
    RequestLocalProviderState, RequestLimitReport, assess_request_limits,
    request_via_legacy, stream_via_legacy, usage_details,
)
from .errors import (
    ProviderCapabilityError,
    ProviderError,
    StructuredOutputError,
    failure_class_for,
    validation_summary,
)


def _usage_value(usage, *names: str) -> int | None:
    for name in names:
        value = usage.get(name) if isinstance(usage, dict) else getattr(usage, name, None)
        if isinstance(value, int):
            return value
    return None


def _exception_type_chain(exc: BaseException, limit: int = 6) -> list[str]:
    """Return cause/context type names only; messages may contain sensitive data."""
    names: list[str] = []
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen and len(names) < limit:
        seen.add(id(current))
        names.append(type(current).__name__)
        current = current.__cause__ or current.__context__
    return names


class OpenAICompatibleProvider(RequestLocalProviderState):
    def __init__(self, model: str, timeout: float = 30, *, base_url: str | None = None,
                 key_env: str = "OPENAI_API_KEY", provider_name: str = "OpenAI",
                 max_retries: int = 2, context_limit_tokens: int | None = None,
                 context_window_tokens: int | None = None,
                 max_output_tokens: int | None = None, http_client=None,
                 cost_per_1k_input_tokens: float | None = None,
                 cost_per_1k_output_tokens: float | None = None,
                 structured_output_tokens: int | None = None,
                 deepseek_thinking: bool | None = None, pilot_budget_path=None):
        key = os.getenv(key_env)
        if not key:
            raise ProviderError(f"No {provider_name} API key configured. Set {key_env} in .env.")
        try:
            from openai import AsyncOpenAI
            client_args = {
                "api_key": key, "base_url": base_url, "timeout": timeout,
                "max_retries": max_retries,
            }
            if http_client is not None:
                client_args["http_client"] = http_client
            self.client = AsyncOpenAI(**client_args)
        except Exception:
            # SDK exceptions may embed request headers or other sensitive data.
            # Do not retain them as a displayed or inspectable exception chain.
            failed = True
        else:
            failed = False
        if failed:
            raise ProviderError("Could not initialize the LLM provider.")
        self.model = model
        self.pilot_budget_path = pilot_budget_path
        self.deepseek_thinking = deepseek_thinking
        self.capabilities = ProviderCapabilities(
            streaming="incremental", structured_output="native_json",
            context_window_tokens=context_window_tokens,
            max_output_tokens=max_output_tokens,
        )
        self.context_limit_tokens = context_limit_tokens
        self.provider_name = provider_name.casefold()
        self.request_timeout_seconds = timeout
        self.max_retries = max_retries
        self._init_request_state()
        self.structured_output_tokens = structured_output_tokens
        self.cost_per_1k_tokens = {
            "input": cost_per_1k_input_tokens,
            "output": cost_per_1k_output_tokens,
        }
        self.last_usage = None
        self.last_finish_reason = None
        self.last_served_model = None
        self.last_requested_model = model
        # Sanitized telemetry for the most recent structured call. Cost stays None
        # because no provider pricing table is configured; it is never estimated.
        self.last_structured_call: dict | None = None
        self.last_retry_count = None  # SDK retries are not exposed consistently.

    def _provider_request_args(self) -> dict:
        thinking = getattr(self, "deepseek_thinking", None)
        if thinking is None:
            return {}
        return {"extra_body": {"thinking": {"type": "enabled" if thinking else "disabled"}}}

    def _preflight_request(self, messages: list[LLMMessage], output_tokens: int) -> RequestLimitReport:
        capabilities = getattr(self, "capabilities", None)
        if capabilities and capabilities.output_control == "unsupported":
            raise ProviderCapabilityError(
                "The selected endpoint cannot enforce the requested output-token budget."
            )
        return assess_request_limits(
            messages, output_tokens, getattr(self, "context_limit_tokens", None),
            capabilities,
        )

    def _reserve_pilot(self, messages, max_tokens):
        from psyche.restricted_beta import deny_external
        deny_external()
        path = getattr(self, "pilot_budget_path", None)
        if path is not None:
            from .pilot_budget import PilotBudget
            from .shared_admission import AdmissionDenied, reserve_pilot_transport
            try:
                reserve_pilot_transport(self.provider_name, self.model, max_tokens)
            except AdmissionDenied:
                raise ProviderError("Shared paid admission denied; no provider dispatch.") from None
            # Retain the stricter legacy local limit as a secondary constraint;
            # it is never an independent authorization or extra allowance.
            PilotBudget(path).reserve(self.provider_name, self.model, messages, max_tokens)

    async def request(self, request: LLMRequest) -> LLMResponse:
        return await request_via_legacy(self, request)

    def stream_request(self, request: LLMRequest) -> AsyncIterator[LLMStreamEvent]:
        return stream_via_legacy(self, request)

    async def generate(self, messages: list[LLMMessage], temperature: float, max_output_tokens: int) -> str:
        if getattr(getattr(self, "capabilities", None), "streaming", None) == "unsupported":
            raise ProviderCapabilityError("The selected provider does not support text generation.")
        self._preflight_request(messages, max_output_tokens)
        self.last_usage = None
        self.last_finish_reason = None
        self._reserve_pilot([m.model_dump() for m in messages], max_output_tokens)
        try:
            result = await self.client.chat.completions.create(
                model=self.model, messages=[m.model_dump() for m in messages],
                temperature=temperature, max_tokens=max_output_tokens,
                **self._provider_request_args(),
            )
            if not result.choices or result.choices[0].message.content is None:
                raise ValueError("Provider response had no message content")
            response = result.choices[0].message.content
            if not response.strip():
                raise ValueError("Provider response had empty message content")
            self.last_usage = getattr(result, "usage", None)
            self.last_served_model = getattr(result, "model", None)
            self.last_finish_reason = getattr(result.choices[0], "finish_reason", None)
            self.last_requested_model = self.model
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            failure_class = failure_class_for(exc)
            failed = True
        else:
            failed = False
        if failed:
            raise ProviderError(
                "The LLM request failed or timed out. Your session was preserved; try again.",
                failure_class=failure_class,
            )
        return response

    def _stream_request_args(self) -> dict:
        args = self._provider_request_args()
        # Request the final usage chunk only on documented official endpoints.
        # Compatible third-party adapters may reject stream_options.
        host = getattr(getattr(self.client, "base_url", None), "host", None)
        provider = getattr(self, "provider_name", None)
        if (provider, host) in {("openai", "api.openai.com"), ("deepseek", "api.deepseek.com")}:
            args["stream_options"] = {"include_usage": True}
        return args

    async def stream(self, messages: list[LLMMessage], temperature: float, max_output_tokens: int) -> AsyncIterator[str]:
        if getattr(getattr(self, "capabilities", None), "streaming", None) == "unsupported":
            raise ProviderCapabilityError("The selected provider does not support streaming.")
        self._preflight_request(messages, max_output_tokens)
        self.last_usage = None
        self.last_finish_reason = None
        self.last_served_model = None
        self.last_requested_model = self.model
        self._reserve_pilot([m.model_dump() for m in messages], max_output_tokens)
        try:
            stream = await self.client.chat.completions.create(
                model=self.model, messages=[m.model_dump() for m in messages],
                temperature=temperature, max_tokens=max_output_tokens, stream=True,
                **self._stream_request_args(),
            )
            async for event in stream:
                usage = getattr(event, "usage", None)
                if usage is not None:
                    self.last_usage = usage
                served = getattr(event, "model", None)
                if served is not None:
                    self.last_served_model = served
                if not getattr(event, "choices", None):
                    continue  # Provider-reported usage-only chunk, not an empty response.
                reason = getattr(event.choices[0], "finish_reason", None)
                if reason is not None:
                    self.last_finish_reason = reason
                delta = event.choices[0].delta.content
                if delta:
                    yield delta
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            failure_class = failure_class_for(exc)
            failed = True
        else:
            failed = False
        if failed:
            raise ProviderError(
                "The LLM stream failed. Your session was preserved; try again.",
                failure_class=failure_class,
            )

    async def generate_structured(self, messages: list[LLMMessage], response_model,
                                  max_output_tokens: int | None = None,
                                  temperature: float = 0.0):
        capabilities = getattr(self, "capabilities", None)
        if capabilities and capabilities.structured_output == "unsupported":
            raise ProviderCapabilityError("The selected provider does not support structured output.")
        output_limit = max_output_tokens or getattr(self, "structured_output_tokens", None) or 1500
        self._preflight_request(messages, output_limit)
        started = time.perf_counter()
        self.last_usage = None
        self.last_finish_reason = None
        self.last_served_model = None
        self.last_requested_model = self.model
        telemetry: dict = {
            "requested_model": self.model,
            "served_model": None,
            "finish_reason": None,
            "prompt_tokens": None,
            "completion_tokens": None,
            "total_tokens": None,
            "latency_ms": None,
            # attempts counts adapter submissions; actual SDK retries are not exposed.
            "attempts": 1,
            "retry_limit": getattr(self, "max_retries", None),
            "retry_count": None,
            "validation_failures": [],
            "validation_ok": None,
            "cost_usd": None,
        }
        self.last_structured_call = telemetry
        failed = False
        try:
            request_messages = [message.model_dump() for message in messages]
            request_args = {
                "model": self.model,
                "messages": request_messages,
                "temperature": temperature,
                "max_tokens": output_limit,
                **self._provider_request_args(),
            }
            if capabilities is None or capabilities.structured_output == "native_json":
                request_args["response_format"] = {"type": "json_object"}
            else:
                schema_instruction = (
                    "Return exactly one JSON value conforming to this schema; do not include markdown: "
                    + json.dumps(response_model.model_json_schema(), ensure_ascii=False)
                )
                if request_messages and request_messages[0]["role"] == "system":
                    request_messages[0]["content"] += "\n\n" + schema_instruction
                else:
                    request_messages.insert(0, {"role": "system", "content": schema_instruction})
            self._reserve_pilot(request_args["messages"], output_limit)
            result = await self.client.chat.completions.create(
                **request_args,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            telemetry["error_class"] = failure_class_for(exc)
            telemetry["error_chain"] = _exception_type_chain(exc)
            failed = True
        if failed:
            telemetry["latency_ms"] = round((time.perf_counter() - started) * 1000, 1)
            raise ProviderError(
                "The structured LLM request failed or timed out.",
                failure_class=telemetry.get("error_class"),
            )
        telemetry["latency_ms"] = round((time.perf_counter() - started) * 1000, 1)
        self.last_served_model = getattr(result, "model", None)
        self.last_usage = getattr(result, "usage", None)
        telemetry["served_model"] = self.last_served_model
        usage = self.last_usage
        if usage is not None:
            telemetry["prompt_tokens"] = _usage_value(usage, "prompt_tokens", "input_tokens")
            telemetry["completion_tokens"] = _usage_value(
                usage, "completion_tokens", "output_tokens",
            )
            telemetry["total_tokens"] = _usage_value(usage, "total_tokens")
            cached, uncached, reasoning = usage_details(usage, telemetry["prompt_tokens"], telemetry["completion_tokens"])
            telemetry.update(cached_input_tokens=cached, uncached_input_tokens=uncached, reasoning_output_tokens=reasoning)
        choices = getattr(result, "choices", None) or []
        if choices:
            self.last_finish_reason = getattr(choices[0], "finish_reason", None)
        telemetry["finish_reason"] = self.last_finish_reason
        failure_reason = None
        failure_class = None
        parsed = None
        try:
            if not choices or not choices[0].message.content:
                failure_reason = "response:missing_content"
            else:
                text = choices[0].message.content
                try:
                    parsed = response_model.model_validate_json(text)
                except ValidationError as exc:
                    failure_reason = validation_summary(exc)
                    failure_class = (
                        "malformed_response"
                        if any(item.get("type") == "json_invalid" for item in exc.errors())
                        else "schema_validation"
                    )
                except (json.JSONDecodeError, ValueError):
                    failure_reason = "response:invalid_json"
                    failure_class = "malformed_response"
        except Exception:
            failure_reason = "response:invalid_structure"
            failure_class = "malformed_response"
        if failure_reason is not None:
            telemetry["validation_ok"] = False
            telemetry["validation_failures"].append(failure_reason)
            raise StructuredOutputError(
                failure_reason, failure_class=failure_class or "malformed_response",
            )
        telemetry["validation_ok"] = True
        return parsed

def _operation_config(config, operation: str | None):
    operations = getattr(config, "operations", None) or {}
    override = operations.get(operation) if operation else None
    result = {}
    for key in (
        "provider", "model", "temperature", "max_output_tokens",
        "max_context_tokens", "request_timeout_seconds", "max_retries",
        "output_budget_policy", "deepseek_thinking",
        "cost_per_1k_input_tokens", "cost_per_1k_output_tokens",
    ):
        value = getattr(override, key, None) if override is not None else None
        nested = getattr(config, "llm", None)
        fallback = getattr(config, key, getattr(nested, key, None))
        result[key] = value if value is not None else fallback
    return result


def provider_for(config, timeout: float | None = None, *, operation: str | None = None,
                 http_client=None):
    """Build one configured text provider; operation overrides inherit defaults."""
    selected = _operation_config(config, operation)
    provider = (selected["provider"] or "deepseek").casefold()
    model = selected["model"] or "deepseek-flash"
    request_timeout = timeout if timeout is not None else (selected["request_timeout_seconds"] or 30)
    configured_retries = selected["max_retries"] if selected["max_retries"] is not None else 2
    context_limit_tokens = selected["max_context_tokens"]
    pilot_path = getattr(config, "_pilot_budget_path", None)
    if pilot_path is not None and provider != "textgenhub.chatgpt":
        from .pilot_budget import RATES
        if (provider, model) not in RATES:
            raise ProviderCapabilityError("Provider/model not priced for the private pilot.")
        configured_retries = 0
    adapters = getattr(config, "http_adapters", None) or {}
    if pilot_path is not None and provider in adapters:
        raise ProviderCapabilityError("Private pilot cannot use a custom adapter for a built-in provider.")
    operation_override = (getattr(config, "operations", None) or {}).get(operation) if operation else None
    structured_output_tokens = selected["max_output_tokens"]

    if provider in adapters:
        adapter = adapters[provider]
        configured_provider = OpenAICompatibleProvider(
            model, request_timeout, base_url=adapter.base_url,
            key_env=adapter.key_env, provider_name=adapter.provider_name or provider,
            max_retries=(getattr(operation_override, "max_retries", None)
                         if getattr(operation_override, "max_retries", None) is not None
                         else adapter.max_retries), context_limit_tokens=context_limit_tokens,
            context_window_tokens=adapter.context_window_tokens,
            max_output_tokens=adapter.max_output_tokens, http_client=http_client,
            structured_output_tokens=structured_output_tokens,
            cost_per_1k_input_tokens=(selected["cost_per_1k_input_tokens"]
                                      if selected["cost_per_1k_input_tokens"] is not None
                                      else adapter.cost_per_1k_input_tokens),
            cost_per_1k_output_tokens=(selected["cost_per_1k_output_tokens"]
                                       if selected["cost_per_1k_output_tokens"] is not None
                                       else adapter.cost_per_1k_output_tokens),
        )
        configured_provider.capabilities = ProviderCapabilities(
            streaming=adapter.streaming,
            structured_output=adapter.structured_output,
            context_window_tokens=adapter.context_window_tokens,
            max_output_tokens=adapter.max_output_tokens,
            output_control=adapter.output_control,
        )
        return configured_provider
    if provider == "deepseek":
        return OpenAICompatibleProvider(
            model, request_timeout, base_url="https://api.deepseek.com",
            key_env="DEEPSEEK_API_KEY", provider_name="DeepSeek",
            deepseek_thinking=bool(selected["deepseek_thinking"]),
            pilot_budget_path=pilot_path,
            context_window_tokens=1048576 if model in {"deepseek-flash", "deepseek-v4-pro"} else None,
            max_output_tokens=393216 if model in {"deepseek-flash", "deepseek-v4-pro"} else None,
            max_retries=configured_retries,
            context_limit_tokens=context_limit_tokens, http_client=http_client,
            cost_per_1k_input_tokens=selected["cost_per_1k_input_tokens"],
            cost_per_1k_output_tokens=selected["cost_per_1k_output_tokens"],
            structured_output_tokens=structured_output_tokens,
        )
    if provider == "openai":
        return OpenAICompatibleProvider(
            model, request_timeout, context_limit_tokens=context_limit_tokens,
            max_retries=configured_retries,
            http_client=http_client,
            cost_per_1k_input_tokens=selected["cost_per_1k_input_tokens"],
            cost_per_1k_output_tokens=selected["cost_per_1k_output_tokens"],
            structured_output_tokens=structured_output_tokens,
        )
    if provider == "vio":
        base_url = os.getenv("VIO_BASE_URL")
        api_key = os.getenv("VIO_API_KEY")
        agent_id = os.getenv("VIO_AGENT")
        if not base_url or not api_key or not agent_id:
            raise ProviderError(
                "VIO is not configured. Set VIO_BASE_URL, VIO_API_KEY, and "
                "VIO_AGENT (the VIO agent ID)."
            )
        return OpenAICompatibleProvider(
            getattr((getattr(config, "operations", {}) or {}).get(operation), "model", None)
            or agent_id,
            request_timeout, base_url=base_url,
            key_env="VIO_API_KEY", provider_name="VIO", max_retries=configured_retries,
            context_limit_tokens=context_limit_tokens, http_client=http_client,
            cost_per_1k_input_tokens=selected["cost_per_1k_input_tokens"],
            cost_per_1k_output_tokens=selected["cost_per_1k_output_tokens"],
            structured_output_tokens=structured_output_tokens,
        )
    if provider in {"textgenhub.chatgpt", "textgenhub_chatgpt", "textgenhub-chatgpt"}:
        from .textgenhub import TextgenhubChatGPTProvider

        if operation_override is not None and operation_override.model is not None:
            raise ProviderCapabilityError(
                "textgenhub.chatgpt does not expose a configurable model selector."
            )
        settings = getattr(config, "textgenhub", None)
        textgenhub_timeout = getattr(settings, "timeout_seconds", 180)
        if operation_override is not None and operation_override.request_timeout_seconds is not None:
            textgenhub_timeout = operation_override.request_timeout_seconds
        textgenhub_max_trials = getattr(settings, "max_trials", 10)
        if operation_override is not None and operation_override.max_retries is not None:
            textgenhub_max_trials = operation_override.max_retries + 1
        return TextgenhubChatGPTProvider(
            timeout=textgenhub_timeout,
            session=getattr(settings, "session", None),
            typing_speed=getattr(settings, "typing_speed", None),
            max_trials=textgenhub_max_trials,
            context_limit_tokens=context_limit_tokens,
        )
    raise ProviderError(f"Unsupported text LLM provider: {config.provider!r}.")


class ProviderBundle:
    """Lazy per-operation providers with conversation-compatible delegation."""

    def __init__(self, config, *, http_client=None):
        self.config = config
        self.http_client = http_client
        self._providers = {}
        self._base_provider = None
        from .observability import PersistentTraceStore, TraceCollector
        telemetry = getattr(config, "evaluation_telemetry", None)
        persistent_store = None
        if telemetry is not None and getattr(telemetry, "enabled", False):
            persistent_store = PersistentTraceStore(
                telemetry.path, max_records=telemetry.max_records,
            )
        self.trace_collector = TraceCollector(persistent_store=persistent_store)

    def for_operation(self, operation: str):
        if operation not in self._providers:
            from .observability import OperationProvider
            overrides = getattr(self.config, "operations", None) or {}
            override = overrides.get(operation)
            if hasattr(override, "model_dump"):
                has_override = bool(override.model_dump(exclude_none=True))
            else:
                has_override = bool({
                    key: value for key, value in (getattr(override, "__dict__", {}) or {}).items()
                    if value is not None
                })
            if not has_override:
                if self._base_provider is None:
                    self._base_provider = provider_for(
                        self.config, http_client=self.http_client,
                    )
                provider = self._base_provider
            else:
                provider = provider_for(
                    self.config, operation=operation, http_client=self.http_client,
                )
            self._providers[operation] = OperationProvider(
                provider, operation, self.trace_collector,
                request_defaults=_operation_config(self.config, operation),
            )
        return self._providers[operation]

    def export_traces(self) -> dict:
        """Export bounded provider metadata only; request content is not retained."""
        return self.trace_collector.export()

    def export_persistent_traces(self) -> dict:
        """Read opt-in persistent evaluation metadata, or return an empty snapshot."""
        store = self.trace_collector.persistent_store
        return store.export() if store is not None else {"schema_version": 1, "records": []}

    async def aclose(self) -> None:
        """Close distinct async SDK clients owned by this registry."""
        providers = {
            id(wrapper._provider): wrapper._provider
            for wrapper in self._providers.values()
        }
        if self._base_provider is not None:
            providers[id(self._base_provider)] = self._base_provider
        for provider in providers.values():
            close = getattr(getattr(provider, "client", None), "close", None)
            if close is None:
                continue
            result = close()
            if inspect.isawaitable(result):
                await result

    @property
    def capabilities(self):
        return self.for_operation("conversation").capabilities

    @property
    def model(self):
        return self.for_operation("conversation").model

    @property
    def last_usage(self):
        return getattr(self.for_operation("conversation"), "last_usage", None)

    @property
    def last_finish_reason(self):
        return getattr(self.for_operation("conversation"), "last_finish_reason", None)

    @property
    def last_structured_call(self):
        return getattr(self.for_operation("conversation"), "last_structured_call", None)

    async def generate(self, *args, **kwargs):
        return await self.for_operation("conversation").generate(*args, **kwargs)

    def stream(self, *args, **kwargs):
        return self.for_operation("conversation").stream(*args, **kwargs)

    async def generate_structured(self, *args, **kwargs):
        return await self.for_operation("conversation").generate_structured(*args, **kwargs)


def providers_for(config, *, http_client=None) -> ProviderBundle:
    """Create the provider registry used at application composition boundaries."""
    return ProviderBundle(config, http_client=http_client)
