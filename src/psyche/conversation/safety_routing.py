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
    def recent_messages(database: SessionHistory, session_id: str) -> list[dict]:
        if hasattr(database, "get_message_records"):
            try:
                records = database.get_message_records(session_id)
            except Exception:
                records = None
            if isinstance(records, list):
                return [
                    {"role": record.get("role"), "content": record.get("content")}
                    for record in records
                ]
        if hasattr(database, "get_messages"):
            try:
                return [
                    {"role": item.get("role"), "content": item.get("content")}
                    for item in database.get_messages(session_id)
                ]
            except Exception:
                return []
        return []

    async def evaluate(
        self, provider, *, enabled: bool, user_text: str,
        recent_messages: list[dict], timeout, max_output_tokens: int,
        privacy_allowed: bool,
    ) -> SafetyDecision:
        if not enabled:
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
