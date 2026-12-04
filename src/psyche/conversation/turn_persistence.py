"""Persist assistant turns at text and voice-delivery boundaries.

Delayed voice state is keyed by session because playback can finish after a
later turn has run; extraction eligibility remains delivery-sensitive.
"""

from collections.abc import Callable
from typing import Protocol

from ..storage.contracts import MessageWriter
from .exploration_state import ExplorationState
from .methodology import strip_message_id_markers


class PersistExploration(Protocol):
    def __call__(
        self, session_id: str, exploration: ExplorationState, *, source_message_id: str | None,
    ) -> None: ...


class TurnPersistence:
    def __init__(
        self, database: MessageWriter, *,
        ensure_pending_source_active: Callable[[str], None],
        persist_exploration: PersistExploration,
        complete_delivered_turn: Callable[[str], None],
        discard_pending_extraction: Callable[[str], None],
    ):
        self.db = database
        self._ensure_pending_source_active = ensure_pending_source_active
        self._persist_exploration = persist_exploration
        self._complete_delivered_turn = complete_delivered_turn
        self._discard_pending_extraction = discard_pending_extraction
        self._pending_voice_states: dict[str, tuple[ExplorationState | None, str | None]] = {}

    def remember_voice_state(
        self, session_id: str, exploration: ExplorationState | None, source_message_id: str | None,
    ) -> None:
        self._pending_voice_states[session_id] = (exploration, source_message_id)

    def discard_voice_state(self, session_id: str) -> None:
        self._pending_voice_states.pop(session_id, None)

    def persist_text_response(self, session_id: str, response: str) -> None:
        self.db.add_message(session_id, "assistant", response)
        if response.strip():
            self._complete_delivered_turn(session_id)
        else:
            self._discard_pending_extraction(session_id)

    def _voice_state(self, session_id, fallback_exploration, fallback_source_message_id):
        pending = self._pending_voice_states.pop(session_id, None)
        if pending is not None:
            return pending
        return fallback_exploration, fallback_source_message_id

    def persist_voice_response(
        self, session_id: str, response: str, *, fallback_exploration,
        fallback_source_message_id,
    ) -> None:
        self._ensure_pending_source_active(session_id)
        exploration, source_message_id = self._voice_state(
            session_id, fallback_exploration, fallback_source_message_id,
        )
        response = strip_message_id_markers(response).strip()
        self.db.add_message(session_id, "assistant", response, delivery_status="delivered")
        if exploration is not None:
            self._persist_exploration(
                session_id, exploration, source_message_id=source_message_id,
            )
        if response:
            self._complete_delivered_turn(session_id)
        else:
            self._discard_pending_extraction(session_id)

    def persist_interrupted_voice_response(
        self, session_id: str, response_prefix: str, *, fallback_exploration=None,
        fallback_source_message_id=None,
    ) -> None:
        """Persist only complete response sentences confirmed as played before barge-in."""
        self.persist_partial_voice_response(
            session_id, response_prefix, "interrupted",
            fallback_exploration=fallback_exploration,
            fallback_source_message_id=fallback_source_message_id,
        )

    def persist_partial_voice_response(
        self, session_id: str, response_prefix: str, delivery_status: str = "incomplete",
        *, fallback_exploration=None, fallback_source_message_id=None,
    ) -> None:
        if delivery_status not in {"interrupted", "incomplete"}:
            raise ValueError("Partial voice delivery status must be interrupted or incomplete")
        self._ensure_pending_source_active(session_id)
        exploration, source_message_id = self._voice_state(
            session_id, fallback_exploration, fallback_source_message_id,
        )
        response_prefix = strip_message_id_markers(response_prefix).strip()
        if response_prefix:
            self.db.add_message(
                session_id, "assistant", response_prefix, delivery_status=delivery_status,
            )
            if exploration is not None:
                self._persist_exploration(
                    session_id, exploration, source_message_id=source_message_id,
                )
        self._discard_pending_extraction(session_id)
