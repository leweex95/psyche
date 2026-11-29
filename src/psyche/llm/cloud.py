from typing import AsyncIterator
import os
import asyncio
import json

from pydantic import ValidationError

from .base import LLMMessage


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


class OpenAICompatibleProvider:
    def __init__(self, model: str, timeout: float = 30, *, base_url: str | None = None,
                 key_env: str = "OPENAI_API_KEY", provider_name: str = "OpenAI",
                 max_retries: int = 2):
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
        self.last_usage = None
        self.last_finish_reason = None
        self.last_served_model = None
        self.last_requested_model = model

    async def generate(self, messages: list[LLMMessage], temperature: float, max_output_tokens: int) -> str:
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
        self.last_usage = None
        self.last_served_model = None
        self.last_requested_model = self.model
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
        except Exception:
            failed = True
        else:
            failed = False
        if failed:
            raise ProviderError("The structured LLM request failed or timed out.")
        self.last_served_model = getattr(result, "model", None)
        failure_reason = None
        parsed = None
        try:
            if not result.choices or not result.choices[0].message.content:
                failure_reason = "response:missing_content"
            else:
                text = result.choices[0].message.content
                try:
                    parsed = response_model.model_validate_json(text)
                except ValidationError as exc:
                    failure_reason = _validation_summary(exc)
                except (json.JSONDecodeError, ValueError):
                    failure_reason = "response:invalid_json"
        except Exception:
            failure_reason = "response:invalid_structure"
        if failure_reason is not None:
            raise StructuredOutputError(failure_reason)
        return parsed

def provider_for(config, timeout: float | None = None):
    """Build the configured text-only conversation/extraction provider."""
    provider = config.provider.casefold()
    request_timeout = timeout if timeout is not None else config.request_timeout_seconds
    if provider == "deepseek":
        return OpenAICompatibleProvider(
            config.model, request_timeout, base_url="https://api.deepseek.com",
            key_env="DEEPSEEK_API_KEY", provider_name="DeepSeek",
        )
    if provider == "openai":
        return OpenAICompatibleProvider(config.model, request_timeout)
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
