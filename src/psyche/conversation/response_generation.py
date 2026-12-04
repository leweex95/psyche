"""Generate and validate visible conversational responses.

Provider requests, retries, token-exhaustion checks, and methodology metadata
parsing live here; turn persistence and delivery remain with the coordinator.
"""

from dataclasses import dataclass
import re

from .methodology import METADATA_CLOSE, METADATA_OPEN, MethodRecommendation, split_metadata
from .methodology import MethodologyStreamFilter
from ..llm.base import LLMMessage, build_request, request_provider
from ..llm.base import stream_provider

_VISIBLE_REPLY_FALLBACK = (
    "I want to make sure I respond helpfully. Could you say a little more about "
    "what you're experiencing?"
)
_RETRY_VISIBLE_TOKEN_BUDGET = 128


@dataclass(frozen=True)
class GenerationResult:
    response: str
    selection: MethodRecommendation | None
    visible: str
    succeeded: bool


class ResponseGeneration:
    def __init__(self, provider, operation_value, preflight_request):
        self.provider = provider
        self.operation_value = operation_value
        self.preflight_request = preflight_request

    @staticmethod
    def inspect_last_request_payload(
        messages, report, *, include_content: bool, current_session_id,
        current_user_message_id, active_message_exists, clear_process_local_turn,
    ) -> dict:
        """Return a content-free request view unless content is explicitly opted in."""
        if (
            current_session_id and current_user_message_id
            and not active_message_exists(current_session_id, current_user_message_id)
        ):
            clear_process_local_turn(current_session_id)
        inspected = []
        for message in messages:
            content = None
            if include_content:
                content = re.sub(
                    r"(?i)\b(api[_-]?key|authorization|bearer)\b\s*[:=]\s*"
                    r"(?:bearer\s+)?[A-Za-z0-9._~+/-]{8,}",
                    r"\1=[REDACTED]", message.content,
                )
                content = re.sub(r"\bsk-[A-Za-z0-9_-]{16,}\b", "[REDACTED]", content)
            inspected.append({
                "role": message.role,
                "content": content,
                "estimated_tokens": (len(message.content.encode("utf-8")) + 2) // 3 + 4,
            })
        return {
            "messages": inspected,
            "limit_status": report.status if report else "unknown",
            "estimated_input_tokens": report.estimated_input_tokens if report else None,
            "requested_output_tokens": report.requested_output_tokens if report else None,
            "estimator": report.estimator if report else "utf8_bytes_div_3_approx",
            "persisted": False,
        }

    async def stream_response(
        self, messages, temperature, max_output_tokens, user_text, *,
        source_is_active,
    ):
        """Yield visible deltas and one final result without owning turn state."""
        stream_filter = MethodologyStreamFilter()
        full_response = ""
        yielded_visible = False
        request = build_request(
            self.provider, messages,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
            timeout_seconds=self.operation_value("conversation", "request_timeout_seconds"),
            prompt_version="conversation-methodology-current",
        )
        async for event in stream_provider(self.provider, request):
            if not source_is_active():
                raise ValueError("The active user message was deleted during response generation.")
            delta = event.delta
            if not delta:
                continue
            full_response += delta
            visible_delta = stream_filter.feed(delta)
            if visible_delta:
                yielded_visible = True
                yield visible_delta
        tail = stream_filter.finish()
        if tail:
            yielded_visible = True
            yield tail
        full_response += tail
        selection = stream_filter.selection
        visible = split_metadata(full_response)[1].strip()
        response_failed = self._visible_response_failed(
            full_response, visible, self.provider, max_output_tokens,
        )
        succeeded = not response_failed
        if response_failed and not yielded_visible:
            retry_response, retry_selection, retry_visible, succeeded = (
                await self._retry_visible_response(
                    messages, temperature, max_output_tokens, user_text,
                )
            )
            if retry_visible:
                yield retry_visible
                selection = retry_selection if retry_visible != _VISIBLE_REPLY_FALLBACK else None
                visible = retry_visible
                full_response = retry_response if retry_response is not None else full_response
        if not source_is_active():
            raise ValueError("The active user message was deleted during response generation.")
        yield GenerationResult(full_response, selection, visible, succeeded)

    def _provider_output_exhausted(self, provider, max_output_tokens: int) -> bool:
        usage = getattr(provider, "last_usage", None)
        if usage is not None:
            completion_tokens = None
            for attr in ("completion_tokens", "output_tokens", "completionTokens"):
                value = getattr(usage, attr, None)
                if value is not None:
                    completion_tokens = value
                    break
            if isinstance(usage, dict):
                for key in ("completion_tokens", "output_tokens", "completionTokens"):
                    if key in usage and usage.get(key) is not None:
                        completion_tokens = usage.get(key)
                        break
            try:
                if completion_tokens is not None and int(completion_tokens) >= int(max_output_tokens):
                    return True
            except (TypeError, ValueError):
                pass
        finish_reason = getattr(provider, "last_finish_reason", None)
        if isinstance(finish_reason, str) and finish_reason.lower() in {"length", "max_tokens", "max_output_tokens"}:
            return True
        return False

    def _visible_response_failed(self, response: str, visible: str, provider, max_output_tokens: int) -> bool:
        if not (visible or "").strip():
            return True
        if METADATA_OPEN in (response or "") and METADATA_CLOSE not in (response or ""):
            return True
        if self._provider_output_exhausted(provider, max_output_tokens):
            return True
        return False

    def _retry_messages(self, messages, user_text: str):
        return list(messages) + [
            LLMMessage(
                role="system",
                content=(
                    "Your previous reply did not produce a usable visible response. "
                    "Reply now with 1-3 concise sentences in the user's language. "
                    "Do not include <methodology> metadata or any other machine-readable block."
                ),
            )
        ]

    async def _retry_visible_response(self, messages, temperature, max_output_tokens, user_text) -> tuple[str | None, MethodRecommendation | None, str, bool]:
        retry_tokens = min(max_output_tokens or _RETRY_VISIBLE_TOKEN_BUDGET, _RETRY_VISIBLE_TOKEN_BUDGET)
        if retry_tokens < 1:
            retry_tokens = _RETRY_VISIBLE_TOKEN_BUDGET
        retry_messages = self._retry_messages(messages, user_text)
        self.preflight_request(retry_messages, retry_tokens)
        try:
            request = build_request(
                self.provider, retry_messages, temperature=temperature,
                max_output_tokens=retry_tokens,
                timeout_seconds=self.operation_value("conversation", "request_timeout_seconds"),
                prompt_version="conversation-methodology-current",
            )
            retry_result = await request_provider(self.provider, request)
            retry_response = retry_result.text or ""
        except Exception:
            return None, None, _VISIBLE_REPLY_FALLBACK, False
        retry_selection, retry_visible = split_metadata(retry_response)
        if (retry_visible or "").strip():
            succeeded = not self._visible_response_failed(
                retry_response, retry_visible, self.provider, retry_tokens,
            )
            return retry_response, retry_selection, retry_visible.strip(), succeeded
        return retry_response, None, _VISIBLE_REPLY_FALLBACK, False

    async def _generate_visible_response(self, messages, temperature, max_output_tokens, user_text) -> tuple[str, MethodRecommendation | None, str, bool]:
        self.preflight_request(messages, max_output_tokens)
        request = build_request(
            self.provider, messages, temperature=temperature,
            max_output_tokens=max_output_tokens,
            timeout_seconds=self.operation_value("conversation", "request_timeout_seconds"),
            prompt_version="conversation-methodology-current",
        )
        result = await request_provider(self.provider, request)
        response = result.text or ""
        selection, visible = split_metadata(response)
        visible = (visible or "").strip()
        if not self._visible_response_failed(response, visible, self.provider, max_output_tokens):
            return response, selection, visible, True
        retry_response, retry_selection, retry_visible, succeeded = await self._retry_visible_response(
            messages, temperature, max_output_tokens, user_text,
        )
        if retry_visible and retry_visible != _VISIBLE_REPLY_FALLBACK:
            return retry_response, retry_selection, retry_visible, succeeded
        return response, None, _VISIBLE_REPLY_FALLBACK, False
