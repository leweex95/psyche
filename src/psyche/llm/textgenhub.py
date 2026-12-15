"""Adapter for the textgenhub browser-automation LLM wrapper.

``textgenhub.chatgpt`` drives a real ChatGPT web session through Node.js and
Puppeteer and exposes a single synchronous ``ask(prompt) -> str`` call. It has
no role-aware messages, token streaming, JSON response mode, or token usage,
so this adapter:

* flattens role-tagged messages into one transcript prompt;
* runs the blocking browser call in a worker thread;
* emits the complete reply as one stream chunk;
* extracts and validates a JSON object for structured requests.

Temperature is not controllable through the web UI. Output length is a
prompted target, never an enforced token limit. The web session itself (login, cookies, browser profile) is managed
by textgenhub; see its ``sessions`` commands.
"""

from __future__ import annotations

import asyncio
import json
from typing import AsyncIterator

from pydantic import ValidationError

from .base import (
    LLMMessage, LLMRequest, LLMResponse, LLMStreamEvent, ProviderCapabilities,
    RequestLocalProviderState, assess_request_limits, request_via_legacy,
    stream_via_legacy,
)
from .errors import ProviderError, StructuredOutputError, failure_class_for, validation_summary

_ROLE_LABELS = {
    "system": "SYSTEM",
    "user": "USER",
    "assistant": "ASSISTANT",
    "tool": "TOOL",
}

_STRUCTURED_INSTRUCTION = (
    "\n\n[RESPONSE FORMAT]\n"
    "Reply with exactly one JSON object that matches the requested schema. "
    "Do not add Markdown code fences, commentary, or any text outside the JSON object."
)


def flatten_messages(messages: list[LLMMessage]) -> str:
    """Render role-tagged messages as one prompt for the web UI."""
    blocks = []
    for message in messages:
        role = message.role.strip().casefold()
        label = _ROLE_LABELS.get(role, role.upper() or "MESSAGE")
        blocks.append(f"[{label}]\n{message.content.strip()}")
    return "\n\n".join(blocks)


def _length_instruction(output_tokens: int, *, structured: bool = False) -> str:
    instruction = (
        f"\n\n[RESPONSE LENGTH]\nAim for no more than approximately {output_tokens} output tokens. "
        "Be concise; omit unnecessary introductions and repetition. "
        "Preserve all essential instructions and required information."
    )
    if structured:
        instruction += " Use compact JSON and preserve all required schema fields; never truncate JSON."
    return instruction


def _extract_json_object(text: str) -> str:
    """Return the first complete JSON object, tolerating Markdown fences."""
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()[1:]
        while lines and lines[-1].strip() == "```":
            lines.pop()
        stripped = "\n".join(lines).strip()
    start = stripped.find("{")
    if start == -1:
        raise ValueError("response contains no JSON object")
    _, end = json.JSONDecoder().raw_decode(stripped[start:])
    return stripped[start:start + end]


class TextgenhubChatGPTProvider(RequestLocalProviderState):
    """Text-only provider backed by ``textgenhub.chatgpt``."""

    provider_name = "textgenhub.chatgpt"

    def __init__(
        self,
        *,
        ask=None,
        timeout: int = 180,
        session: int | None = None,
        typing_speed: float | None = None,
        max_trials: int = 10,
        context_limit_tokens: int | None = None,
    ):
        if ask is None:
            failed = False
            try:
                try:
                    from textgenhub.webui import chatgpt
                except ImportError:
                    # Legacy 1.x package; v2 uses the webui namespace.
                    from textgenhub import chatgpt
            except Exception:
                # Import errors may include local paths; keep them out of the
                # displayed exception chain.
                failed = True
            else:
                ask = chatgpt.ask
            if failed:
                raise ProviderError(
                    "textgenhub is not installed or could not be imported. Install it from "
                    "https://github.com/leweex95/textgenhub and ensure Node.js and Puppeteer "
                    "are available."
                )
        self._ask = ask
        self.capabilities = ProviderCapabilities(
            streaming="buffered", structured_output="prompted_json",
            output_control="advisory",
        )
        self.timeout = timeout
        self.session = session
        self.typing_speed = typing_speed
        self.max_trials = max_trials
        self.context_limit_tokens = context_limit_tokens
        self.model = "chatgpt"
        self.request_timeout_seconds = timeout
        self._init_request_state()
        self.last_usage = None
        self.last_finish_reason = None
        self.last_retry_count = None

    def _call(self, prompt: str) -> str:
        from psyche.restricted_beta import deny_external
        deny_external()
        try:
            response = self._ask(
                prompt,
                timeout=self.timeout,
                session=self.session,
                typing_speed=self.typing_speed,
                max_trials=self.max_trials,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            failure_class = failure_class_for(exc)
            failed = True
        else:
            failed = False
        if failed:
            raise ProviderError(
                "The textgenhub.chatgpt request failed. Check that the ChatGPT browser "
                "session is initialized and signed in, then try again.",
                failure_class=failure_class,
            )
        if not isinstance(response, str) or not response.strip():
            raise ProviderError("The textgenhub.chatgpt request returned an empty response.")
        return response

    def _preflight(self, messages: list[LLMMessage], output_tokens: int) -> None:
        assess_request_limits(messages, output_tokens, self.context_limit_tokens, self.capabilities)

    def _prompt(self, messages, output_tokens, response_model=None):
        self._preflight(messages, output_tokens)
        prompt = flatten_messages(messages) + _length_instruction(
            output_tokens, structured=response_model is not None,
        )
        if response_model is not None:
            prompt += _STRUCTURED_INSTRUCTION + "\nSchema: " + json.dumps(
                response_model.model_json_schema(), ensure_ascii=False, separators=(",", ":"),
            )
        # Account for the actual extra prompt instructions as well.
        self._preflight([LLMMessage(role="user", content=prompt)], output_tokens)
        return prompt

    async def request(self, request: LLMRequest) -> LLMResponse:
        return await request_via_legacy(self, request)

    def stream_request(self, request: LLMRequest) -> AsyncIterator[LLMStreamEvent]:
        return stream_via_legacy(self, request)

    async def generate(self, messages: list[LLMMessage], temperature: float, max_output_tokens: int) -> str:
        prompt = self._prompt(messages, max_output_tokens)
        self.last_usage = None
        return await asyncio.to_thread(self._call, prompt)

    async def stream(self, messages: list[LLMMessage], temperature: float, max_output_tokens: int):
        prompt = self._prompt(messages, max_output_tokens)
        # The browser wrapper returns one complete reply; expose it as one chunk
        # so callers keep working without pretending to stream incrementally.
        yield await asyncio.to_thread(self._call, prompt)

    async def generate_structured(self, messages: list[LLMMessage], response_model,
                                  max_output_tokens: int | None = None):
        prompt = self._prompt(messages, max_output_tokens or 1500, response_model)
        text = await asyncio.to_thread(self._call, prompt)
        failure_reason = None
        parsed = None
        try:
            parsed = response_model.model_validate_json(_extract_json_object(text))
        except ValidationError as exc:
            failure_reason = validation_summary(exc)
        except (json.JSONDecodeError, ValueError):
            failure_reason = "response:invalid_json"
        except Exception:
            failure_reason = "response:invalid_structure"
        if failure_reason is not None:
            raise StructuredOutputError(failure_reason)
        return parsed
