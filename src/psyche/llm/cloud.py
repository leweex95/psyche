from typing import AsyncIterator
import os
import asyncio
import json
import time

from pydantic import ValidationError

from .base import LLMMessage, ProviderCapabilities, RequestLimitReport, assess_request_limits


class ProviderError(RuntimeError):
    """Safe-to-display provider failure; credentials and response bodies are omitted."""


class StructuredOutputError(ProviderError):
    """Recoverable structured response failure with value-free corrective context."""

    def __init__(self, safe_reason: str):
        self.safe_reason = safe_reason
        super().__init__("The provider returned an invalid structured response.")


def _validation_summary(error: ValidationError) -> str:
    details = []
    for item in error.errors():
        location = ".".join(str(part) for part in item.get("loc", ())) or "response"
        details.append(f"{location}:{item.get('type', 'invalid')}")
    return "; ".join(details[:8]) or "schema validation failed"


def _usage_value(usage, *names: str) -> int | None:
    for name in names:
        value = usage.get(name) if isinstance(usage, dict) else getattr(usage, name, None)
        if isinstance(value, int):
            return value
    return None


class OpenAICompatibleProvider:
    def __init__(self, model: str, timeout: float = 30, *, base_url: str | None = None,
                 key_env: str = "OPENAI_API_KEY", provider_name: str = "OpenAI",
                 max_retries: int = 2, context_limit_tokens: int | None = None):
        key = os.getenv(key_env)
        if not key:
            raise ProviderError(f"No {provider_name} API key configured. Set {key_env} in .env.")
        try:
            from openai import AsyncOpenAI
            self.client = AsyncOpenAI(
                api_key=key, base_url=base_url, timeout=timeout, max_retries=max_retries,
            )
        except Exception:
            # SDK exceptions may embed request headers or other sensitive data.
            # Do not retain them as a displayed or inspectable exception chain.
            failed = True
        else:
            failed = False
        if failed:
            raise ProviderError("Could not initialize the LLM provider.")
        self.model = model
        self.capabilities = ProviderCapabilities(
            streaming="incremental", structured_output="native_json",
        )
        self.context_limit_tokens = context_limit_tokens
        self.last_usage = None
        self.last_finish_reason = None
        self.last_served_model = None
        self.last_requested_model = model
        # Sanitized telemetry for the most recent structured call. Cost stays None
        # because no provider pricing table is configured; it is never estimated.
        self.last_structured_call: dict | None = None

    def _preflight_request(self, messages: list[LLMMessage], output_tokens: int) -> RequestLimitReport:
        return assess_request_limits(
            messages, output_tokens, getattr(self, "context_limit_tokens", None),
            getattr(self, "capabilities", None),
        )

    async def generate(self, messages: list[LLMMessage], temperature: float, max_output_tokens: int) -> str:
        self._preflight_request(messages, max_output_tokens)
        self.last_usage = None
        self.last_finish_reason = None
        try:
            result = await self.client.chat.completions.create(
                model=self.model, messages=[m.model_dump() for m in messages],
                temperature=temperature, max_tokens=max_output_tokens,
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
        except Exception:
            failed = True
        else:
            failed = False
        if failed:
            raise ProviderError("The LLM request failed or timed out. Your session was preserved; try again.")
        return response

    async def stream(self, messages: list[LLMMessage], temperature: float, max_output_tokens: int) -> AsyncIterator[str]:
        self._preflight_request(messages, max_output_tokens)
        self.last_usage = None
        self.last_finish_reason = None
        self.last_served_model = None
        self.last_requested_model = self.model
        try:
            stream = await self.client.chat.completions.create(
                model=self.model, messages=[m.model_dump() for m in messages],
                temperature=temperature, max_tokens=max_output_tokens, stream=True,
            )
            async for event in stream:
                served = getattr(event, "model", None)
                if served is not None:
                    self.last_served_model = served
                if getattr(event, "choices", None):
                    reason = getattr(event.choices[0], "finish_reason", None)
                    if reason is not None:
                        self.last_finish_reason = reason
                delta = event.choices[0].delta.content
                if delta:
                    yield delta
        except asyncio.CancelledError:
            raise
        except Exception:
            failed = True
        else:
            failed = False
        if failed:
            raise ProviderError("The LLM stream failed. Your session was preserved; try again.")

    async def generate_structured(self, messages: list[LLMMessage], response_model):
        self._preflight_request(messages, 1500)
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
            # One HTTP request per call; SDK-internal retries are not observable here.
            "attempts": 1,
            "validation_failures": [],
            "validation_ok": None,
            "cost_usd": None,
        }
        self.last_structured_call = telemetry
        failed = False
        try:
            result = await self.client.chat.completions.create(
                model=self.model,
                messages=[m.model_dump() for m in messages],
                temperature=0,
                max_tokens=1500,
                response_format={"type": "json_object"},
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            telemetry["error_type"] = type(exc).__name__
            failed = True
        if failed:
            telemetry["latency_ms"] = round((time.perf_counter() - started) * 1000, 1)
            raise ProviderError("The structured LLM request failed or timed out.")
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
        choices = getattr(result, "choices", None) or []
        if choices:
            self.last_finish_reason = getattr(choices[0], "finish_reason", None)
        telemetry["finish_reason"] = self.last_finish_reason
        failure_reason = None
        parsed = None
        try:
            if not choices or not choices[0].message.content:
                failure_reason = "response:missing_content"
            else:
                text = choices[0].message.content
                try:
                    parsed = response_model.model_validate_json(text)
                except ValidationError as exc:
                    failure_reason = _validation_summary(exc)
                except (json.JSONDecodeError, ValueError):
                    failure_reason = "response:invalid_json"
        except Exception:
            failure_reason = "response:invalid_structure"
        if failure_reason is not None:
            telemetry["validation_ok"] = False
            telemetry["validation_failures"].append(failure_reason)
            raise StructuredOutputError(failure_reason)
        telemetry["validation_ok"] = True
        return parsed

def provider_for(config, timeout: float | None = None):
    """Build the configured text-only conversation/extraction provider."""
    provider = config.provider.casefold()
    request_timeout = timeout if timeout is not None else config.request_timeout_seconds
    context_limit_tokens = getattr(
        getattr(config, "llm", None), "max_context_tokens", None,
    )
    if provider == "deepseek":
        return OpenAICompatibleProvider(
            config.model, request_timeout, base_url="https://api.deepseek.com",
            key_env="DEEPSEEK_API_KEY", provider_name="DeepSeek",
            context_limit_tokens=context_limit_tokens,
        )
    if provider == "openai":
        return OpenAICompatibleProvider(
            config.model, request_timeout, context_limit_tokens=context_limit_tokens,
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
            agent_id, 30.0, base_url=base_url,
            # Keep SDK retries bounded to two attempts for transient failures.
            key_env="VIO_API_KEY", provider_name="VIO", max_retries=2,
            context_limit_tokens=context_limit_tokens,
        )
    if provider in {"textgenhub.chatgpt", "textgenhub_chatgpt", "textgenhub-chatgpt"}:
        from .textgenhub import TextgenhubChatGPTProvider

        settings = getattr(config, "textgenhub", None)
        return TextgenhubChatGPTProvider(
            timeout=getattr(settings, "timeout_seconds", 180),
            session=getattr(settings, "session", None),
            typing_speed=getattr(settings, "typing_speed", None),
            max_trials=getattr(settings, "max_trials", 10),
        )
    raise ProviderError(f"Unsupported text LLM provider: {config.provider!r}.")
