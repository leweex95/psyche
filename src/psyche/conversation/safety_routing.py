"""Assess safety and select response routing before normal conversation generation."""

from dataclasses import dataclass

from ..safety import DEGRADED_RESPONSE, ELEVATED_NOTE, assess_safety, safety_response_text
from ..storage.contracts import SessionHistory


@dataclass(frozen=True)
class SafetyDecision:
    response: str | None
    methodology_override: str | None
    safety_note: str | None


class SafetyRouting:
    @staticmethod
    def recent_messages(database: SessionHistory, session_id: str) -> list[dict] | None:
        """Distinguish unavailable history from a genuinely empty history.

        A failed canonical read is not permission to fall back to a potentially
        inconsistent transcript or to discard pending safety clarification.
        """
        getter = getattr(database, "get_message_records", None)
        if not callable(getter):
            getter = getattr(database, "get_messages", None)
        if not callable(getter):
            return None
        try:
            records = getter(session_id)
            if not isinstance(records, list) or any(
                not isinstance(record, dict)
                or record.get("role") not in {"user", "assistant", "system"}
                or not isinstance(record.get("content"), str)
                for record in records
            ):
                return None
            return [{"role": record["role"], "content": record["content"]} for record in records]
        except Exception:
            return None

    async def evaluate(
        self, provider, *, enabled: bool, user_text: str,
        recent_messages: list[dict] | None, timeout, max_output_tokens: int,
        privacy_allowed: bool,
    ) -> SafetyDecision:
        if not enabled or recent_messages is None:
            # Missing/disabled safety configuration is not permission to generate.
            return SafetyDecision(DEGRADED_RESPONSE, None, None)
        assessment = await assess_safety(
            provider, user_text, recent_messages=recent_messages,
            timeout=timeout, max_output_tokens=max_output_tokens,
            privacy_allowed=privacy_allowed,
        )
        response = safety_response_text(assessment)
        elevated = assessment is not None and assessment.routing_category == "elevated_support"
        return SafetyDecision(
            response=response,
            methodology_override="supportive" if elevated else None,
            safety_note=ELEVATED_NOTE if elevated else None,
        )
