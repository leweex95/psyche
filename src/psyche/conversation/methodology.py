"""Typed methodology metadata for LLM-driven Auto selection.

Auto selection is decided inside the ordinary conversational LLM request. The
model emits one machine-readable block before its visible reply; this module
validates that block, removes it from user-visible text, and exposes a streaming
filter so voice synthesis never receives metadata.
"""

from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from .exploration_state import (
    ExplorationState,
    _normalize_move,
    normalize_exploration_state,  # noqa: F401 - re-exported for storage callers
)

# Re-export for callers that import exploration symbols from methodology.
from .exploration_state import (  # noqa: F401
    ExplorationState as ExplorationRecord,
)


SUPPORTED_METHODOLOGIES = ("cbt", "schema", "supportive")
DEFAULT_METHOD = "supportive"
METADATA_OPEN = "<methodology>"
METADATA_CLOSE = "</methodology>"
MESSAGE_ID_OPEN = "[message_id="
MESSAGE_ID_CLOSE = "]"

_METHOD_ALIASES = {
    "cbt": "cbt",
    "cbt-informed": "cbt",
    "cbt informed": "cbt",
    "schema": "schema",
    "schema-informed": "schema",
    "schema informed": "schema",
    "supportive": "supportive",
    "supportive exploration": "supportive",
}


class MethodRecommendation(BaseModel):
    selected: Literal["cbt", "schema", "supportive"]
    rationale: str = Field(min_length=1, max_length=300)
    confidence: float = Field(ge=0, le=1)
    needs_clarification: bool
    objective: str | None = Field(default=None, max_length=300)
    conversational_move: str | None = Field(default=None, max_length=100)
    exploration: ExplorationState | None = None
    # Backward/alternate names accepted as aliases for the exploration record.
    exploration_state: ExplorationState | None = None
    exploration_record: ExplorationState | None = None

    def model_post_init(self, __context: Any) -> None:
        move = _normalize_move(self.conversational_move)
        self.conversational_move = move
        if self.exploration is None:
            self.exploration = self.exploration_state or self.exploration_record
        if self.exploration is not None and move is not None:
            self.exploration.conversational_move = move
        if self.exploration_state is None:
            self.exploration_state = self.exploration
        if self.exploration_record is None:
            self.exploration_record = self.exploration


def default_recommendation(objective: str | None = None) -> MethodRecommendation:
    """Safe fallback when Auto metadata is missing or invalid."""
    return MethodRecommendation(
        selected=DEFAULT_METHOD,
        rationale="No valid methodology metadata was returned; supportive is the safe fallback.",
        confidence=0.0,
        needs_clarification=True,
        objective=objective,
    )


def _extract_exploration_from_payload(value: dict) -> ExplorationState | None:
    for key in ("exploration", "exploration_state", "exploration_record"):
        if key in value and value.get(key) is not None:
            exploration = ExplorationState.from_value(value.get(key))
            if exploration is None:
                raise ValueError(f"invalid {key}")
            return exploration
    # Allow exploration fields to be supplied at the top level of the metadata.
    exploration_keys = {
        "topic", "current_topic", "disclosures", "established_disclosures",
        "unresolved_concerns", "concerns", "exercises", "boundary_items",
        "question_items", "question_updates", "item_updates", "rejected_hypotheses",
        "topic_relation_source_message_id", "disclosure_removal_evidence",
        "hypothesis_removal_evidence",
        "answered_questions", "questions_answered", "unresolved_questions",
        "questions_unresolved", "open_questions", "hypotheses", "tentative_hypotheses",
        "previous_move", "previous_conversational_move", "last_move",
        "conversational_move", "current_move", "selected_move", "move",
        "action", "next_move", "current_conversational_move",
        "boundaries", "user_boundaries", "explicit_boundaries",
        "topic_changed", "topic_change", "topic_relation", "topic_change_type",
        "changed_topic", "new_topic",
        "disclosure_removals", "removed_disclosures", "remove_disclosures",
        "disclosure_corrections", "corrected_disclosures", "correct_disclosures",
        "hypothesis_removals", "removed_hypotheses", "remove_hypotheses",
    }
    if exploration_keys.intersection(value):
        data = dict(value)
        # Preserve the methodology objective as the exploration objective when no
        # explicit exploration objective was supplied.
        if "objective" not in data and value.get("objective") is not None:
            data["objective"] = value.get("objective")
        exploration = ExplorationState.from_value(data)
        if exploration is None:
            raise ValueError("invalid exploration fields")
        return exploration
    return None


def validate_recommendation(value: object) -> MethodRecommendation | None:
    if not isinstance(value, dict):
        return None
    normalized = dict(value)
    selected = normalized.get("selected")
    if isinstance(selected, str):
        normalized["selected"] = _METHOD_ALIASES.get(selected.strip().casefold(), selected)
    move_aliases = ("conversational_move", "current_move", "selected_move", "move",
                    "action", "next_move", "current_conversational_move")
    rec_move = None
    for key in move_aliases:
        if normalized.get(key) is not None:
            rec_move = normalized.get(key)
            break
    rec_move = _normalize_move(rec_move)
    try:
        exploration = _extract_exploration_from_payload(normalized)
    except ValueError:
        return None
    if exploration is None and rec_move is not None:
        exploration = ExplorationState(conversational_move=rec_move,
                                     objective=normalized.get("objective"))
    if exploration is not None:
        if rec_move is not None:
            exploration.conversational_move = rec_move
        # Topic invalidation is applied with persisted previous state in the
        # orchestrator; keep the explicit signal until that merge occurs.
        normalized["exploration"] = exploration
        normalized["exploration_state"] = exploration
        normalized["exploration_record"] = exploration
        normalized["conversational_move"] = rec_move or getattr(exploration, "conversational_move", None)
    try:
        return MethodRecommendation.model_validate(normalized)
    except (ValidationError, TypeError, ValueError):
        return None


def recommendation_from_state(state: dict | None) -> MethodRecommendation | None:
    """Validate a persisted state row so corrupted values fall back safely."""
    if not state:
        return None
    objective = state.get("objective")
    if isinstance(objective, str):
        objective = objective[:300]
    payload = {
        "selected": state.get("selected"),
        "rationale": state.get("rationale") or "Previous methodology.",
        "confidence": state.get("confidence", 0.0),
        "needs_clarification": bool(state.get("needs_clarification")),
        "objective": objective,
    }
    # Restore exploration from a nested or sibling persisted state when present.
    exploration = None
    for key in ("exploration", "exploration_state", "exploration_record"):
        if state.get(key) is not None:
            exploration = ExplorationState.from_value(state.get(key))
            break
    if exploration is None and any(k in state for k in ("topic", "disclosures", "hypotheses",
                                                         "boundaries", "unresolved_questions")):
        exploration = ExplorationState.from_value(state)
    if exploration is not None:
        payload["exploration"] = exploration
    return validate_recommendation(payload)


def parse_metadata_payload(payload: str) -> MethodRecommendation | None:
    try:
        data = json.loads(payload)
    except (TypeError, ValueError):
        return None
    return validate_recommendation(data)


def strip_message_id_markers(text: str) -> str:
    """Remove internal provenance markers; drop an unclosed marker and its tail."""
    visible_parts: list[str] = []
    cursor = 0
    while True:
        start = text.find(MESSAGE_ID_OPEN, cursor)
        if start < 0:
            visible_parts.append(text[cursor:])
            break
        visible_parts.append(text[cursor:start])
        end = text.find(MESSAGE_ID_CLOSE, start + len(MESSAGE_ID_OPEN))
        if end < 0:
            break
        cursor = end + len(MESSAGE_ID_CLOSE)
        if text[cursor:cursor + 2] == "\r\n":
            cursor += 2
        elif text[cursor:cursor + 1] in {" ", "\t", "\r", "\n"}:
            cursor += 1
    return "".join(visible_parts)


def split_metadata(text: str) -> tuple[MethodRecommendation | None, str]:
    """Remove methodology metadata blocks and return validated metadata plus visible text.

    Malformed or invalid blocks are still removed so they cannot leak into the
    visible reply or voice output. In that case the metadata result is ``None``.
    An unclosed block removes the remainder of the text rather than exposing it.
    """
    recommendation: MethodRecommendation | None = None
    visible_parts: list[str] = []
    cursor = 0
    found = False
    while True:
        start = text.find(METADATA_OPEN, cursor)
        if start < 0:
            visible_parts.append(text[cursor:])
            break
        found = True
        visible_parts.append(text[cursor:start])
        end = text.find(METADATA_CLOSE, start + len(METADATA_OPEN))
        if end < 0:
            break
        if recommendation is None:
            recommendation = parse_metadata_payload(
                text[start + len(METADATA_OPEN):end]
            )
        cursor = end + len(METADATA_CLOSE)
    if not found:
        return None, strip_message_id_markers(text)
    return recommendation, strip_message_id_markers("".join(visible_parts)).lstrip("\r\n")


def _partial_opening_tag_suffix(text: str) -> int:
    for size in range(min(len(text), len(METADATA_OPEN) - 1), 0, -1):
        if METADATA_OPEN.startswith(text[-size:]):
            return size
    return 0


def _partial_message_id_suffix(text: str) -> int:
    for size in range(min(len(text), len(MESSAGE_ID_OPEN) - 1), 0, -1):
        if MESSAGE_ID_OPEN.startswith(text[-size:]):
            return size
    return 0


class MethodologyStreamFilter:
    """Strip methodology metadata and internal message-ID markers from a stream.

    Ordinary text passes through with the original chunk boundaries. Partial
    tags/markers at chunk boundaries are held until classified. Malformed or
    unclosed internal blocks are dropped rather than synthesized.
    """

    def __init__(self) -> None:
        self._buffer = ""
        self._at_start = True
        self._strip_leading_breaks = False
        self._finished = False
        self.selection: MethodRecommendation | None = None

    def feed(self, delta: str) -> str:
        if not delta or self._finished:
            return ""
        if self._strip_leading_breaks:
            delta = delta.lstrip("\r\n ")
            if not delta:
                return ""
            self._strip_leading_breaks = False
        self._buffer += delta
        output: list[str] = []
        while True:
            metadata_start = self._buffer.find(METADATA_OPEN)
            metadata_partial = _partial_opening_tag_suffix(self._buffer)
            if metadata_start < 0 and metadata_partial:
                metadata_start = len(self._buffer) - metadata_partial
            marker_start = self._buffer.find(MESSAGE_ID_OPEN)
            marker_partial = _partial_message_id_suffix(self._buffer)
            if marker_start < 0 and marker_partial:
                marker_start = len(self._buffer) - marker_partial
            if metadata_start < 0 and marker_start < 0:
                output.append(self._buffer)
                self._buffer = ""
                break
            marker_first = marker_start >= 0 and (metadata_start < 0 or marker_start < metadata_start)
            start = marker_start if marker_first else metadata_start
            prefix = self._buffer[:start]
            if self._at_start and not prefix.strip():
                prefix = ""
            elif prefix:
                self._at_start = False
            output.append(prefix)
            self._buffer = self._buffer[start:]
            if marker_first:
                if not self._buffer.startswith(MESSAGE_ID_OPEN):
                    break
                end = self._buffer.find(MESSAGE_ID_CLOSE, len(MESSAGE_ID_OPEN))
                if end < 0:
                    break
                self._buffer = self._buffer[end + len(MESSAGE_ID_CLOSE):]
                if self._at_start:
                    self._buffer = self._buffer.lstrip("\r\n ")
                    self._strip_leading_breaks = not self._buffer
                continue
            if not self._buffer.startswith(METADATA_OPEN):
                break
            end = self._buffer.find(METADATA_CLOSE, len(METADATA_OPEN))
            if end < 0:
                break
            if self.selection is None:
                self.selection = parse_metadata_payload(
                    self._buffer[len(METADATA_OPEN):end]
                )
            self._buffer = self._buffer[end + len(METADATA_CLOSE):]
            if self._at_start:
                self._buffer = self._buffer.lstrip("\r\n")
                self._strip_leading_breaks = not self._buffer
        visible = "".join(output)
        if visible.strip():
            self._at_start = False
        return visible

    def finish(self) -> str:
        if self._finished:
            return ""
        self._finished = True
        if (METADATA_OPEN in self._buffer or _partial_opening_tag_suffix(self._buffer)
                or MESSAGE_ID_OPEN in self._buffer or _partial_message_id_suffix(self._buffer)):
            # Drop an incomplete metadata block, marker, or partial opening tag.
            self._buffer = ""
            return ""
        visible = self._buffer
        if self._strip_leading_breaks:
            visible = visible.lstrip("\r\n")
        self._buffer = ""
        if visible.strip():
            self._at_start = False
        return visible
