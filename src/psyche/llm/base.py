from dataclasses import dataclass
from math import ceil
from typing import AsyncIterator, Literal, Protocol
from pydantic import BaseModel


class LLMMessage(BaseModel):
    role: str
    content: str


@dataclass(frozen=True)
class ProviderCapabilities:
    """Provider-neutral capability metadata; unknown limits stay explicitly unknown."""

    streaming: Literal["incremental", "buffered", "unsupported"]
    structured_output: Literal["native_json", "prompted_json", "unsupported"]
    context_window_tokens: int | None = None
    max_output_tokens: int | None = None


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
