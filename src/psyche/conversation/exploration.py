"""Typed within-session exploration state.

This module is the canonical home for the exploration record. ``methodology.py``
re-exports these symbols so existing imports keep working.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from pydantic import BaseModel, Field, ValidationError, field_validator

CONVERSATIONAL_MOVES = (
    "CLARIFY", "EXPLORE_EMOTION", "EXPLORE_BELIEF", "EXPLORE_BEHAVIOR",
    "EXPLORE_HISTORY", "EXPLORE_RELATIONSHIP", "VERIFY_HYPOTHESIS",
    "SOCRATIC_CHALLENGE", "REFLECT", "SUMMARIZE", "SUPPORT",
    "OFFER_INTERVENTION",
)
_MOVE_ALIASES = {
    "CLARIFY": "CLARIFY",
    "EXPLORE_EMOTION": "EXPLORE_EMOTION",
    "EXPLORE_EMOTIONS": "EXPLORE_EMOTION",
    "EXPLORE_BELIEF": "EXPLORE_BELIEF",
    "EXPLORE_BELIEFS": "EXPLORE_BELIEF",
    "EXPLORE_BEHAVIOR": "EXPLORE_BEHAVIOR",
    "EXPLORE_BEHAVIORS": "EXPLORE_BEHAVIOR",
    "EXPLORE_HISTORY": "EXPLORE_HISTORY",
    "EXPLORE_RELATIONSHIP": "EXPLORE_RELATIONSHIP",
    "EXPLORE_RELATIONSHIPS": "EXPLORE_RELATIONSHIP",
    "VERIFY_HYPOTHESIS": "VERIFY_HYPOTHESIS",
    "SOCRATIC_CHALLENGE": "SOCRATIC_CHALLENGE",
    "REFLECT": "REFLECT",
    "SUMMARIZE": "SUMMARIZE",
    "SUPPORT": "SUPPORT",
    "OFFER_INTERVENTION": "OFFER_INTERVENTION",
}


def _normalize_move(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        value = str(value)
    value = value.strip()
    if not value:
        return None
    key = value.upper().replace("-", "_").replace(" ", "_")
    if key in _MOVE_ALIASES:
        return _MOVE_ALIASES[key]
    # Accept compact forms such as "exploreemotion".
    compact = key.replace("_", "")
    for candidate in CONVERSATIONAL_MOVES:
        if candidate.replace("_", "") == compact:
            return candidate
    # Preserve an unknown non-empty move label rather than dropping state.
    return value[:100]


_EXPLORATION_TEXT_KEYS = ("text", "content", "statement", "summary", "disclosure",
                          "hypothesis", "question", "boundary", "value")
_EXPLORATION_FIELD_ALIASES = {
    "current_topic": "topic",
    "established_disclosures": "disclosures",
    "concerns": "unresolved_concerns",
    "questions_answered": "answered_questions",
    "questions_unresolved": "unresolved_questions",
    "open_questions": "unresolved_questions",
    "tentative_hypotheses": "hypotheses",
    "current_move": "conversational_move",
    "selected_move": "conversational_move",
    "move": "conversational_move",
    "action": "conversational_move",
    "next_move": "conversational_move",
    "current_conversational_move": "conversational_move",
    "previous_move": "conversational_move",
    "previous_conversational_move": "conversational_move",
    "last_move": "conversational_move",
    "user_boundaries": "boundaries",
    "explicit_boundaries": "boundaries",
    "topic_changed": "topic_changed",
    "topic_change_type": "topic_relation",
    "topic_status": "topic_relation",
    "topic_change": "topic_changed",
    "changed_topic": "topic_changed",
    "new_topic": "topic_changed",
    "removed_disclosures": "disclosure_removals",
    "remove_disclosures": "disclosure_removals",
    "corrected_disclosures": "disclosure_corrections",
    "correct_disclosures": "disclosure_corrections",
    "removed_hypotheses": "hypothesis_removals",
    "remove_hypotheses": "hypothesis_removals",
}
_CANONICAL_EXPLORATION_FIELDS = (
    "topic", "topic_relation", "objective", "disclosures", "answered_questions",
    "unresolved_questions", "question_items", "rejected_hypotheses", "hypotheses",
    "unresolved_concerns", "exercises", "conversational_move", "boundaries", "boundary_items",
)
_EXPLORATION_UPDATE_FIELDS = (
    "disclosure_removals", "disclosure_corrections", "hypothesis_removals",
    "question_updates", "item_updates", "disclosure_removal_evidence",
    "hypothesis_removal_evidence",
)
_TRANSIENT_EXPLORATION_FIELDS = {
    "topic_relation", "topic_relation_source_message_id", "topic_changed", "invalidated",
    *_EXPLORATION_UPDATE_FIELDS,
}
_EXPLORATION_SOURCE_KEYS = ("source_message_id", "source_id", "message_id", "msg_id",
                            "id", "source")


def _clean_text(value: Any, limit: int = 300) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        value = str(value)
    value = value.strip()
    if not value:
        return None
    return value[:limit]


def _string_list(value: Any, limit: int = 20, item_limit: int = 300) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        value = [value]
    result: list[str] = []
    seen: set[str] = set()
    for item in value:
        if isinstance(item, dict):
            text = None
            for key in _EXPLORATION_TEXT_KEYS:
                if key in item:
                    text = _clean_text(item.get(key), item_limit)
                    if text:
                        break
            if text is None:
                text = _clean_text(item, item_limit)
        else:
            text = _clean_text(item, item_limit)
        if text and text not in seen:
            seen.add(text)
            result.append(text)
            if len(result) >= limit:
                break
    return result


def _normalize_question_items(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    result = []
    for item in value[:25]:
        if not isinstance(item, dict):
            continue
        text = _clean_text(item.get("text") or item.get("question"))
        item_id = _clean_text(item.get("id"), 200)
        status = str(item.get("status", "unresolved")).strip().casefold()
        if not text or status not in {"unresolved", "answered", "deferred", "abandoned"}:
            continue
        answer = _clean_text(
            item.get("answer") or item.get("answer_text") or item.get("answer_content")
            or item.get("resolved_answer"), 500,
        )
        answer_source = None
        for key in ("answer_source_message_id", "answer_message_id", "answer_source_id",
                    "answer_source", "answer_msg_id"):
            if item.get(key) is not None:
                answer_source = _clean_text(item.get(key), 200)
                break
        if answer_source is None:
            raw_answer_sources = item.get("answer_source_message_ids") or item.get("answer_message_ids")
            if isinstance(raw_answer_sources, (list, tuple, set)):
                for candidate in raw_answer_sources:
                    if candidate is not None:
                        answer_source = _clean_text(candidate, 200)
                        break
        entry = {
            "id": item_id,
            "text": text,
            "status": status,
            "source_message_id": _source_id(item),
        }
        if answer is not None:
            entry["answer"] = answer
        if answer_source is not None:
            entry["answer_source_message_id"] = answer_source
            entry["answer_message_id"] = answer_source
        result.append(entry)
    return result


def _normalize_question_updates(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    result = []
    for item in value[:25]:
        if not isinstance(item, dict):
            continue
        item_id = _clean_text(item.get("id") or item.get("question_id"), 200)
        status = str(item.get("status", "")).strip().casefold()
        source_id = _source_id(item)
        if not item_id or not source_id or status not in {"answered", "deferred", "abandoned"}:
            continue
        entry = {"id": item_id, "status": status, "source_message_id": source_id}
        answer = _clean_text(
            item.get("answer") or item.get("answer_text") or item.get("answer_content")
            or item.get("resolved_answer"), 500,
        )
        if answer is not None:
            entry["answer"] = answer
        answer_source = None
        for key in ("answer_source_message_id", "answer_message_id", "answer_source_id",
                    "answer_source", "answer_msg_id"):
            if item.get(key) is not None:
                answer_source = _clean_text(item.get(key), 200)
                break
        if answer_source is None:
            raw_answer_sources = item.get("answer_source_message_ids") or item.get("answer_message_ids")
            if isinstance(raw_answer_sources, (list, tuple, set)):
                for candidate in raw_answer_sources:
                    if candidate is not None:
                        answer_source = _clean_text(candidate, 200)
                        break
        if answer_source is not None:
            entry["answer_source_message_id"] = answer_source
        result.append(entry)
    return result


def _normalize_item_updates(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    allowed = {"closed", "reopened", "rejected", "expired", "superseded", "invalidated"}
    result = []
    for item in value[:25]:
        if not isinstance(item, dict):
            continue
        item_id = _clean_text(item.get("id") or item.get("item_id"), 200)
        status = str(item.get("status", "")).strip().casefold()
        source_id = _source_id(item)
        if item_id and source_id and status in allowed:
            result.append({"id": item_id, "status": status, "source_message_id": source_id})
    return result


def _normalize_removal_evidence(value: Any, *, text_required: bool = False) -> list[dict[str, str]]:
    if not isinstance(value, list):
        return []
    result = []
    for item in value[:25]:
        if not isinstance(item, dict):
            continue
        evidence = _clean_text(
            item.get("evidence_message_id") or item.get("source_message_id"), 200,
        )
        target = _clean_text(
            item.get("statement") if text_required else
            (item.get("target_source_message_id") or item.get("removed_source_message_id")),
            300 if text_required else 200,
        )
        if evidence and target:
            result.append({
                "evidence_message_id": evidence,
                "statement" if text_required else "target_source_message_id": target,
            })
    return result


def _normalize_rejected_hypotheses(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    result = []
    for item in value[:25]:
        normalized = _normalize_hypothesis(item)
        if normalized:
            result.append(normalized)
    return result


def _normalize_linked_items(value: Any) -> list[dict[str, Any]]:
    if value is None:
        return []
    values = value if isinstance(value, list) else [value]
    result = []
    for item in values[:25]:
        if isinstance(item, dict):
            text = next((_clean_text(item.get(key)) for key in _EXPLORATION_TEXT_KEYS
                         if _clean_text(item.get(key))), None)
            source = next((item.get(key) for key in (
                "source_message_id", "source_id", "message_id", "msg_id", "source",
            ) if item.get(key) is not None), None)
            if text:
                result.append({"text": text, "source_message_id": _clean_text(source, 200)})
        else:
            text = _clean_text(item)
            if text:
                result.append({"text": text, "source_message_id": None})
    return result


def _source_id(value: Any) -> str | None:
    if isinstance(value, dict):
        for key in _EXPLORATION_SOURCE_KEYS:
            if key in value and value.get(key) is not None:
                return _clean_text(value.get(key), 200)
    if isinstance(value, str):
        return _clean_text(value, 200)
    return None


def _normalize_disclosure(value: Any) -> dict[str, Any] | None:
    if isinstance(value, str):
        text = _clean_text(value)
        source = None
    elif isinstance(value, dict):
        text = None
        for key in _EXPLORATION_TEXT_KEYS:
            if key in value:
                text = _clean_text(value.get(key))
                if text:
                    break
        source = _source_id(value)
        if text is None and source is not None:
            # A bare source id is still a valid provenance-only disclosure marker.
            text = None
    elif value is None:
        return None
    else:
        text = _clean_text(value)
        source = None
    if text is None and source is None:
        return None
    result: dict[str, Any] = {}
    if text is not None:
        for key in ("text", "content", "statement", "summary", "disclosure"):
            result[key] = text
    source_value = source
    if source_value is not None:
        for key in ("source_message_id", "source_id", "message_id", "msg_id", "id"):
            result[key] = source_value
    if text is None:
        # Preserve source-only disclosures as a provenance marker.
        for key in ("text", "content", "statement", "summary", "disclosure"):
            result[key] = f"source:{source_value}"
    return result


def _normalize_disclosures(value: Any) -> list[dict[str, Any]]:
    if value is None:
        return []
    if isinstance(value, dict):
        value = [value]
    if not isinstance(value, list):
        value = [value]
    result = []
    seen: set[str] = set()
    for item in value:
        normalized = _normalize_disclosure(item)
        if not normalized:
            continue
        key = json.dumps(normalized, sort_keys=True, ensure_ascii=False)
        if key in seen:
            continue
        seen.add(key)
        result.append(normalized)
        if len(result) >= 25:
            break
    return result


def _normalize_removal_ids(value: Any, *, limit: int = 25) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        value = [value]
    result: list[str] = []
    seen: set[str] = set()
    for item in value:
        text = _clean_text(item, 200)
        if text and text not in seen:
            seen.add(text)
            result.append(text)
            if len(result) >= limit:
                break
    return result


def _normalize_disclosure_corrections(value: Any) -> list[dict[str, str]]:
    if value is None:
        return []
    if isinstance(value, dict):
        value = [value]
    if not isinstance(value, list):
        raise ValueError("disclosure_corrections must be a list")
    result: list[dict[str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("each disclosure correction must be an object")
        replaces = None
        for key in ("replaces_message_id", "replaces_source_id", "replace_source_id"):
            if item.get(key) is not None:
                replaces = _clean_text(item.get(key), 200)
                break
        text = None
        for key in _EXPLORATION_TEXT_KEYS:
            if item.get(key) is not None:
                text = _clean_text(item.get(key), 300)
                if text:
                    break
        source = None
        for key in ("source_message_id", "source_id", "message_id", "msg_id", "id"):
            if item.get(key) is not None:
                source = _clean_text(item.get(key), 200)
                break
        if not replaces or not text or not source:
            raise ValueError("disclosure corrections require old provenance, text, and new provenance")
        key = (replaces, text, source)
        if key in seen:
            continue
        seen.add(key)
        result.append({
            "replaces_message_id": replaces,
            "text": text,
            "source_message_id": source,
        })
        if len(result) >= 25:
            break
    return result


def _normalize_hypothesis(value: Any) -> dict[str, Any] | None:
    if isinstance(value, str):
        text = _clean_text(value)
        supporting: list[str] = []
        uncertainty = 0.5
    elif isinstance(value, dict):
        text = None
        for key in _EXPLORATION_TEXT_KEYS:
            if key in value:
                text = _clean_text(value.get(key))
                if text:
                    break
        supporting_raw = None
        for key in ("supporting_ids", "supporting_message_ids", "supporting_sources",
                    "evidence_ids", "evidence", "sources", "source_ids", "message_ids",
                    "supporting", "ids"):
            if key in value:
                supporting_raw = value.get(key)
                break
        supporting = _string_list(supporting_raw, limit=25, item_limit=200)
        uncertainty_raw = None
        for key in ("uncertainty", "confidence", "certainty"):
            if key in value:
                uncertainty_raw = value.get(key)
                break
        uncertainty = _normalize_uncertainty(uncertainty_raw)
        if text is None:
            # Fall back to a stringified representation only if nothing else exists.
            text = _clean_text(value)
    elif value is None:
        return None
    else:
        text = _clean_text(value)
        supporting = []
        uncertainty = 0.5
    if text is None:
        return None
    result: dict[str, Any] = {}
    for key in ("text", "hypothesis", "statement", "summary", "claim"):
        result[key] = text
    for key in ("supporting_ids", "supporting_message_ids", "evidence_ids", "source_ids",
                "message_ids", "sources", "supporting", "ids", "evidence"):
        result[key] = list(supporting)
    for key in ("uncertainty", "confidence", "certainty"):
        result[key] = uncertainty
    return result


def _normalize_uncertainty(value: Any) -> float:
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        number = float(value)
        if number > 1:
            number = number / 100.0 if number <= 100 else 1.0
        return max(0.0, min(1.0, number))
    if isinstance(value, str):
        lowered = value.strip().lower()
        mapping = {"high": 0.8, "medium": 0.5, "low": 0.2,
                   "certain": 1.0, "uncertain": 0.5, "tentative": 0.3}
        if lowered in mapping:
            return mapping[lowered]
        try:
            return _normalize_uncertainty(float(lowered))
        except ValueError:
            return 0.5
    return 0.5


def _normalize_hypotheses(value: Any) -> list[dict[str, Any]]:
    if value is None:
        return []
    if isinstance(value, dict):
        value = [value]
    if not isinstance(value, list):
        value = [value]
    result = []
    seen: set[str] = set()
    for item in value:
        normalized = _normalize_hypothesis(item)
        if not normalized:
            continue
        key = json.dumps(normalized, sort_keys=True, ensure_ascii=False)
        if key in seen:
            continue
        seen.add(key)
        result.append(normalized)
        if len(result) >= 15:
            break
    return result


class ExplorationState(BaseModel):
    topic: str | None = Field(default=None, max_length=300)
    current_topic: str | None = Field(default=None, max_length=300)
    topic_changed: bool = False
    topic_relation: str | None = None
    topic_relation_source_message_id: str | None = None
    objective: str | None = Field(default=None, max_length=300)
    disclosures: list[Any] = Field(default_factory=list)
    answered_questions: list[Any] = Field(default_factory=list)
    unresolved_questions: list[Any] = Field(default_factory=list)
    question_items: list[dict[str, Any]] = Field(default_factory=list)
    question_updates: list[dict[str, Any]] = Field(default_factory=list)
    rejected_hypotheses: list[dict[str, Any]] = Field(default_factory=list)
    unresolved_concerns: list[Any] = Field(default_factory=list)
    boundary_items: list[dict[str, Any]] = Field(default_factory=list)
    exercises: list[Any] = Field(default_factory=list)
    questions_answered: list[Any] = Field(default_factory=list)
    questions_unresolved: list[Any] = Field(default_factory=list)
    item_updates: list[dict[str, Any]] = Field(default_factory=list)
    disclosure_removal_evidence: list[dict[str, str]] = Field(default_factory=list)
    hypothesis_removal_evidence: list[dict[str, str]] = Field(default_factory=list)
    hypotheses: list[Any] = Field(default_factory=list)
    tentative_hypotheses: list[Any] = Field(default_factory=list)
    # Explicit, transient update operations. They are applied during merge and
    # are never serialized as persistent exploration facts.
    disclosure_removals: list[str] = Field(default_factory=list)
    disclosure_corrections: list[dict[str, str]] = Field(default_factory=list)
    hypothesis_removals: list[str] = Field(default_factory=list)
    conversational_move: str | None = Field(default=None, max_length=100)
    boundaries: list[Any] = Field(default_factory=list)
    user_boundaries: list[Any] = Field(default_factory=list)
    explicit_boundaries: list[Any] = Field(default_factory=list)
    invalidated: bool = False
    # Internal provenance of which fields were explicitly supplied. Excluded from
    # serialized state so persisted records remain canonical metadata.
    provided_fields: set[str] = Field(default_factory=set, exclude=True)

    @field_validator("conversational_move", mode="before")
    @classmethod
    def _normalize_move_field(cls, value: Any) -> Any:
        return _normalize_move(value)

    @field_validator("disclosure_removals", "hypothesis_removals", mode="before")
    @classmethod
    def _normalize_removal_fields(cls, value: Any) -> list[str]:
        return _normalize_removal_ids(value)

    @field_validator("disclosure_corrections", mode="before")
    @classmethod
    def _normalize_correction_field(cls, value: Any) -> list[dict[str, str]]:
        return _normalize_disclosure_corrections(value)

    @field_validator("topic_relation", mode="before")
    @classmethod
    def _normalize_topic_relation(cls, value: Any) -> str | None:
        if value is None:
            return None
        relation = str(value).strip().casefold().replace("-", "_").replace(" ", "_")
        return relation if relation in {
            "continuation", "refinement", "transition", "closure", "reopening",
        } else None

    def model_post_init(self, __context: Any) -> None:
        if self.current_topic is None and self.topic is not None:
            self.current_topic = self.topic
        if self.topic is None and self.current_topic is not None:
            self.topic = self.current_topic
        if not self.answered_questions and self.questions_answered:
            self.answered_questions = list(self.questions_answered)
        if not self.questions_answered and self.answered_questions:
            self.questions_answered = list(self.answered_questions)
        if not self.unresolved_questions and self.questions_unresolved:
            self.unresolved_questions = list(self.questions_unresolved)
        if not self.questions_unresolved and self.unresolved_questions:
            self.questions_unresolved = list(self.unresolved_questions)
        if not self.hypotheses and self.tentative_hypotheses:
            self.hypotheses = list(self.tentative_hypotheses)
        if not self.tentative_hypotheses and self.hypotheses:
            self.tentative_hypotheses = list(self.hypotheses)
        if not self.boundaries and (self.user_boundaries or self.explicit_boundaries):
            self.boundaries = list(self.user_boundaries or self.explicit_boundaries)
        if not self.user_boundaries and self.boundaries:
            self.user_boundaries = list(self.boundaries)
        if not self.explicit_boundaries and self.boundaries:
            self.explicit_boundaries = list(self.boundaries)

    def __getitem__(self, key: str) -> Any:
        if key in {"provided_fields"}:
            return getattr(self, key, set())
        return getattr(self, key, None)

    def get(self, key: str, default: Any = None) -> Any:
        try:
            value = self[key]
        except Exception:
            return default
        return default if value is None else value

    @classmethod
    def from_value(cls, value: Any) -> "ExplorationState | None":
        if value is None:
            return None
        if isinstance(value, cls):
            return value
        if isinstance(value, dict):
            data = dict(value)
            if "provided_fields" in data:
                provided = set(data.get("provided_fields") or [])
            else:
                provided = set(data.keys())
        elif hasattr(value, "model_dump"):
            data = value.model_dump()
            provided = set(getattr(value, "provided_fields", ()) or ())
            if not provided and isinstance(data, dict) and "provided_fields" in data:
                provided = set(data.get("provided_fields") or [])
            if not provided and isinstance(data, dict):
                provided = set(data.keys())
        else:
            data = {"topic": _clean_text(value)}
            provided = {"topic"} if data.get("topic") is not None else set()
        # Normalize alias keys to canonical field names for merge provenance.
        provided = {
            _EXPLORATION_FIELD_ALIASES.get(str(key), str(key)) for key in provided
        }
        provided = {
            key for key in provided
            if key in _CANONICAL_EXPLORATION_FIELDS or key in _EXPLORATION_UPDATE_FIELDS
            or key == "provided_fields"
        }
        data["provided_fields"] = sorted(provided)
        # Normalize fields.
        data["topic"] = _clean_text(data.get("topic", data.get("current_topic")))
        data["current_topic"] = data.get("current_topic", data.get("topic"))
        data["current_topic"] = _clean_text(data["current_topic"])
        raw_topic_changed = data.get("topic_changed", data.get("topic_change",
                                 data.get("changed_topic", data.get("new_topic"))))
        data["topic_changed"] = bool(raw_topic_changed) if raw_topic_changed is not None else False
        data["topic_relation"] = data.get("topic_relation", data.get("topic_change_type"))
        data["topic_relation_source_message_id"] = _clean_text(
            data.get("topic_relation_source_message_id"), 200,
        )
        data["objective"] = _clean_text(data.get("objective"))
        data["disclosures"] = _normalize_disclosures(
            data.get("disclosures", data.get("established_disclosures"))
        )
        aq = data.get("answered_questions", data.get("questions_answered"))
        data["answered_questions"] = _string_list(aq, limit=25)
        data["questions_answered"] = list(data["answered_questions"])
        uq = data.get("unresolved_questions", data.get("questions_unresolved",
                      data.get("open_questions")))
        data["unresolved_questions"] = _string_list(uq, limit=25)
        data["questions_unresolved"] = list(data["unresolved_questions"])
        data["question_items"] = _normalize_question_items(data.get("question_items"))
        for question in data["question_items"]:
            if not question.get("id"):
                question["id"] = str(uuid.uuid5(
                    uuid.NAMESPACE_URL,
                    f"psyche-question:{data['topic'] or ''}:{question['text']}",
                ))
        data["question_updates"] = _normalize_question_updates(data.get("question_updates"))
        data["rejected_hypotheses"] = _normalize_rejected_hypotheses(data.get("rejected_hypotheses"))
        data["unresolved_concerns"] = _normalize_linked_items(
            data.get("unresolved_concerns", data.get("concerns"))
        )
        data["exercises"] = _normalize_linked_items(data.get("exercises"))
        data["item_updates"] = _normalize_item_updates(data.get("item_updates"))
        data["disclosure_removal_evidence"] = _normalize_removal_evidence(
            data.get("disclosure_removal_evidence"),
        )
        data["hypothesis_removal_evidence"] = _normalize_removal_evidence(
            data.get("hypothesis_removal_evidence"), text_required=True,
        )
        hyp = data.get("hypotheses", data.get("tentative_hypotheses"))
        data["hypotheses"] = _normalize_hypotheses(hyp)
        data["tentative_hypotheses"] = list(data["hypotheses"])
        move_aliases = ("conversational_move", "current_move", "selected_move", "move",
                        "action", "next_move", "current_conversational_move")
        prev_aliases = ("previous_move", "previous_conversational_move", "last_move")
        move = None
        for key in move_aliases:
            if data.get(key) is not None:
                move = data.get(key)
                break
        # Legacy previous-move aliases are accepted only as a fallback when no
        # canonical current move was supplied.
        if move is None:
            for key in prev_aliases:
                if data.get(key) is not None:
                    move = data.get(key)
                    break
        data["conversational_move"] = move
        b = data.get("boundaries", data.get("user_boundaries",
               data.get("explicit_boundaries")))
        data["boundaries"] = _string_list(b, limit=25)
        data["boundary_items"] = _normalize_linked_items(data.get("boundary_items", b))
        data["user_boundaries"] = list(data["boundaries"])
        data["explicit_boundaries"] = list(data["boundaries"])
        data["disclosure_removals"] = data.get(
            "disclosure_removals", data.get("removed_disclosures", data.get("remove_disclosures"))
        )
        data["disclosure_corrections"] = data.get(
            "disclosure_corrections", data.get("corrected_disclosures", data.get("correct_disclosures"))
        )
        data["hypothesis_removals"] = data.get(
            "hypothesis_removals", data.get("removed_hypotheses", data.get("remove_hypotheses"))
        )
        data["question_updates"] = data.get("question_updates")
        try:
            state = cls.model_validate(data)
        except (ValidationError, TypeError, ValueError):
            return None
        return state

    def _prompt_blocks(self) -> list[tuple[int, int, str, str]]:
        """Return ``(legacy_order, priority, key, text)`` prompt blocks.

        Priority 0 covers applicable user boundaries, priority 1 covers corrected
        disclosures and previous answers, priority 2 covers working state, and
        priority 3 covers supporting context. The orchestrator budgets complete
        blocks so a record is never truncated mid-render.
        """
        blocks: list[tuple[int, int, str, str]] = []

        def add(order: int, priority: int, key: str, text: str) -> None:
            blocks.append((order, priority, key, text))

        if self.topic:
            add(0, 1, "topic", f"Current topic: {self.topic}")
        if self.objective:
            add(1, 1, "objective", f"Objective: {self.objective}")
        if self.disclosures:
            rendered = []
            for disclosure in self.disclosures:
                if isinstance(disclosure, dict):
                    text = disclosure.get("text") or disclosure.get("content")
                    source = (disclosure.get("source_message_id")
                              or disclosure.get("source_id")
                              or disclosure.get("message_id"))
                else:
                    text = str(disclosure)
                    source = None
                if source:
                    rendered.append(f"{text} (source={source})")
                else:
                    rendered.append(str(text))
            add(2, 1, "disclosures", "Established disclosures: " + "; ".join(rendered))
        if self.answered_questions:
            add(3, 1, "answered_questions",
                "Answered questions: " + "; ".join(self.answered_questions))
        if self.unresolved_questions:
            add(4, 2, "unresolved_questions",
                "Unresolved questions: " + "; ".join(self.unresolved_questions))
        if self.hypotheses:
            rendered = []
            for hypothesis in self.hypotheses:
                if isinstance(hypothesis, dict):
                    text = (hypothesis.get("text") or hypothesis.get("hypothesis")
                            or hypothesis.get("statement"))
                    ids = (hypothesis.get("supporting_ids")
                           or hypothesis.get("supporting_message_ids")
                           or hypothesis.get("evidence_ids")
                           or hypothesis.get("source_ids")
                           or [])
                    uncertainty = hypothesis.get("uncertainty", hypothesis.get("confidence"))
                else:
                    text = str(hypothesis)
                    ids = []
                    uncertainty = None
                part = str(text)
                if ids:
                    part += f" (supporting={','.join(str(i) for i in ids)})"
                if uncertainty is not None:
                    part += f" (uncertainty={uncertainty})"
                rendered.append(part)
            add(5, 2, "hypotheses",
                "Tentative hypotheses (not approved memories): " + "; ".join(rendered))
        if self.conversational_move:
            add(6, 3, "move", f"Previous conversational move: {self.conversational_move}")
        if self.boundaries:
            add(7, 0, "boundaries",
                "User boundaries: " + "; ".join(str(x) for x in self.boundaries))
        if self.boundary_items:
            add(8, 0, "boundary_items", "Source-linked boundaries: " + "; ".join(
                f"{item.get('text')} (source={item.get('source_message_id')})"
                for item in self.boundary_items if item.get("source_message_id")
            ))
        if self.question_items:
            add(9, 1, "question_items",
                "Question lifecycle (preserve status; only explicit evidence-linked updates change it): "
                + "; ".join(
                    f"{item['id']} [{item['status']}]: {item['text']}"
                    + (f" (answer={item.get('answer')}; answer_source={item.get('answer_source_message_id')})"
                       if item.get("answer") or item.get("answer_source_message_id") else "")
                    for item in self.question_items
                ))
        if self.exercises:
            add(10, 3, "exercises", "Exercises / agreed practices: " + "; ".join(
                str(item.get("text") if isinstance(item, dict) else item)
                for item in self.exercises
            ))
        if self.unresolved_concerns:
            add(11, 3, "unresolved_concerns", "Unresolved concerns: " + "; ".join(
                str(item.get("text") if isinstance(item, dict) else item)
                for item in self.unresolved_concerns
            ))
        return blocks

    def to_prompt_blocks(self) -> list[tuple[int, str, str]]:
        """Return ``(priority, key, text)`` blocks for atomic budget allocation."""
        return [
            (priority, key, text)
            for _, priority, key, text in sorted(
                self._prompt_blocks(), key=lambda block: (block[1], block[0]),
            )
        ]

    def to_prompt_text(self) -> str:
        return "\n".join(
            text for _, _, _, text in sorted(self._prompt_blocks(), key=lambda block: block[0])
        )

    def model_dump(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        # Persist canonical fields only. Legacy aliases are accepted on input
        # by from_value, so old records remain readable without migration.
        return {
            "topic": self.topic,
            "topic_changed": bool(self.topic_changed),
            "topic_relation": self.topic_relation,
            "topic_relation_source_message_id": self.topic_relation_source_message_id,
            "objective": self.objective,
            "disclosures": self.disclosures,
            "answered_questions": self.answered_questions,
            "unresolved_questions": self.unresolved_questions,
            "question_items": self.question_items,
            "rejected_hypotheses": self.rejected_hypotheses,
            "unresolved_concerns": self.unresolved_concerns,
            "boundary_items": self.boundary_items,
            "hypotheses": self.hypotheses,
            "exercises": self.exercises,
            "conversational_move": self.conversational_move,
            "boundaries": self.boundaries,
            "invalidated": bool(self.invalidated),
            "provided_fields": sorted(self.provided_fields - _TRANSIENT_EXPLORATION_FIELDS),
        }


def normalize_exploration_state(value: Any) -> dict[str, Any] | None:
    state = ExplorationState.from_value(value)
    if state is None:
        return None
    # Storage normalization is a persistence boundary: transition events and
    # update operations must already be consumed before a state is written.
    return _consume_transient_fields(state.model_copy(deep=True)).model_dump()


def _dedupe_items(items: list[Any], *, key_fn, limit: int) -> list[Any]:
    result: list[Any] = []
    positions: dict[str, int] = {}
    for item in items:
        key = key_fn(item)
        if key in positions:
            result[positions[key]] = item
            continue
        positions[key] = len(result)
        result.append(item)
        if len(result) >= limit:
            break
    return result


def _disclosure_source(item: Any) -> str | None:
    if not isinstance(item, dict):
        return None
    source = (item.get("source_message_id") or item.get("source_id")
              or item.get("message_id") or item.get("msg_id") or item.get("id"))
    return str(source) if source is not None else None


def _hypothesis_text(item: Any) -> str:
    if isinstance(item, dict):
        return str(item.get("text") or item.get("hypothesis") or item.get("statement") or "")
    return str(item)


def _hypothesis_identity(item: Any) -> str:
    text = _hypothesis_text(item)
    if isinstance(item, dict):
        ids = (item.get("supporting_ids") or item.get("supporting_message_ids")
               or item.get("evidence_ids") or item.get("source_ids") or [])
    else:
        ids = []
    return json.dumps({"text": text, "supporting_ids": sorted(str(value) for value in ids)},
                      sort_keys=True, ensure_ascii=False)


def _rejected_hypothesis_record(item: Any) -> dict[str, Any]:
    if isinstance(item, dict):
        result = dict(item)
        result["text"] = _hypothesis_text(item)
        result["supporting_ids"] = list(item.get("supporting_ids")
                                         or item.get("supporting_message_ids")
                                         or item.get("evidence_ids") or item.get("source_ids") or [])
        return result
    return {"text": str(item), "supporting_ids": []}


def _consume_transient_fields(state: ExplorationState) -> ExplorationState:
    state.topic_changed = False
    state.topic_relation = None
    state.topic_relation_source_message_id = None
    state.invalidated = False
    state.disclosure_removals = []
    state.disclosure_corrections = []
    state.hypothesis_removals = []
    state.question_updates = []
    state.item_updates = []
    state.disclosure_removal_evidence = []
    state.hypothesis_removal_evidence = []
    state.questions_answered = list(state.answered_questions)
    state.questions_unresolved = list(state.unresolved_questions)
    state.tentative_hypotheses = list(state.hypotheses)
    state.user_boundaries = list(state.boundaries)
    state.explicit_boundaries = list(state.boundaries)
    return state


def invalidate_for_topic_change(previous: ExplorationState | None,
                               current: ExplorationState | None,
                               topic_changed: bool | None = None) -> ExplorationState | None:
    current = current if isinstance(current, ExplorationState) else ExplorationState.from_value(current)
    previous = previous if isinstance(previous, ExplorationState) else ExplorationState.from_value(previous)
    if current is None:
        return current
    topic_changed_flag = topic_changed
    if topic_changed_flag is None:
        topic_changed_flag = bool(getattr(current, "topic_changed", False))
    if not topic_changed_flag:
        return _consume_transient_fields(current)
    # A topic transition is not evidence that prior disclosures are false or
    # deleted. Merge state and require explicit, source-linked lifecycle updates.
    merged = merge_exploration_state(previous, current)
    return _consume_transient_fields(merged or current)


def remove_source_references(state: Any, source_id: str) -> Any:
    exploration = ExplorationState.from_value(state)
    if exploration is None:
        return state
    new_disclosures = []
    for disclosure in exploration.disclosures:
        if isinstance(disclosure, dict):
            source = (disclosure.get("source_message_id") or disclosure.get("source_id")
                      or disclosure.get("message_id") or disclosure.get("id"))
            if source == source_id:
                continue
        new_disclosures.append(disclosure)
    exploration.disclosures = new_disclosures
    for field in ("unresolved_concerns", "exercises", "boundary_items"):
        retained = []
        for item in getattr(exploration, field, []) or []:
            if isinstance(item, dict):
                reference = item.get("source_message_id") or item.get("source_id")
                if reference is not None and str(reference) == source_id:
                    continue
            retained.append(item)
        setattr(exploration, field, retained)
    removed_questions = {
        item.get("text") for item in exploration.question_items
        if item.get("source_message_id") and str(item["source_message_id"]) == source_id
    }
    retained_questions = []
    for item in exploration.question_items:
        if item.get("source_message_id") and str(item["source_message_id"]) == source_id:
            continue
        if isinstance(item, dict) and item.get("answer_source_message_id") and str(item["answer_source_message_id"]) == source_id:
            item = dict(item)
            item.pop("answer", None)
            item.pop("answer_text", None)
            item.pop("answer_content", None)
            item.pop("answer_source_message_id", None)
            item.pop("answer_message_id", None)
            if item.get("status") == "answered":
                item["status"] = "unresolved"
        retained_questions.append(item)
    exploration.question_items = retained_questions
    exploration.unresolved_questions = [
        text for text in exploration.unresolved_questions if text not in removed_questions
    ]
    exploration.answered_questions = [
        text for text in exploration.answered_questions if text not in removed_questions
    ]
    def remove_hypothesis_source(items):
        retained = []
        for hypothesis in items or []:
            if isinstance(hypothesis, dict):
                ids = (hypothesis.get("supporting_ids") or hypothesis.get("supporting_message_ids")
                       or hypothesis.get("evidence_ids") or hypothesis.get("source_ids")
                       or hypothesis.get("message_ids") or [])
                if source_id in [str(x) for x in ids]:
                    filtered = [x for x in ids if str(x) != source_id]
                    if not filtered:
                        continue
                    hypothesis = dict(hypothesis)
                    for key in ("supporting_ids", "supporting_message_ids", "evidence_ids",
                                "source_ids", "message_ids", "sources", "supporting", "ids",
                                "evidence"):
                        if key in hypothesis and isinstance(hypothesis[key], list):
                            hypothesis[key] = [x for x in hypothesis[key] if str(x) != source_id]
            retained.append(hypothesis)
        return retained

    exploration.hypotheses = remove_hypothesis_source(exploration.hypotheses)
    exploration.rejected_hypotheses = remove_hypothesis_source(exploration.rejected_hypotheses)
    return _consume_transient_fields(exploration).model_dump()


def merge_exploration_state(previous: Any, current: Any) -> ExplorationState | None:
    """Merge an incremental update without erasing accumulated evidence.

    Omitted fields retain prior values. Empty accumulated arrays mean "no new
    items", not clearing. Disclosures require explicit source-ID removal or a
    provenance-bearing correction; hypotheses require explicit text removal.
    Missing questions never count as answers. Question status changes require an
    explicit question_updates record with a user-message evidence reference.
    """
    prev_state = previous if isinstance(previous, ExplorationState) else ExplorationState.from_value(previous)
    curr_state = current if isinstance(current, ExplorationState) else ExplorationState.from_value(current)
    if curr_state is None:
        return prev_state
    if prev_state is None:
        return _consume_transient_fields(curr_state)
    provided = {
        _EXPLORATION_FIELD_ALIASES.get(str(key), str(key))
        for key in (getattr(curr_state, "provided_fields", ()) or ())
    }
    provided &= set(_CANONICAL_EXPLORATION_FIELDS) | set(_EXPLORATION_UPDATE_FIELDS)
    new_disclosures = list(curr_state.disclosures or [])
    # Free-form answered_questions strings are not evidence of resolution. Only
    # question_updates below can add a new answered status.
    new_answered: list[str] = []
    new_unresolved = list(curr_state.unresolved_questions or [])
    new_hypotheses = list(curr_state.hypotheses or [])
    new_boundaries = list(curr_state.boundaries or [])
    new_question_items = list(curr_state.question_items or [])
    new_rejected = list(curr_state.rejected_hypotheses or [])
    new_exercises = list(curr_state.exercises or [])
    new_concerns = list(curr_state.unresolved_concerns or [])
    new_boundary_items = list(curr_state.boundary_items or [])
    fields = _CANONICAL_EXPLORATION_FIELDS
    # No provided fields means the update omitted everything: retain prior state
    # rather than replacing it with defaults/empty values.
    for field in fields:
        if field not in provided:
            setattr(curr_state, field, getattr(prev_state, field))
    disclosures = list(getattr(prev_state, "disclosures", None) or [])
    for correction in curr_state.disclosure_corrections:
        old_source = correction["replaces_message_id"]
        disclosures = [item for item in disclosures if _disclosure_source(item) != old_source]
        disclosures.append({
            "text": correction["text"],
            "source_message_id": correction["source_message_id"],
        })
    removals = set(curr_state.disclosure_removals)
    disclosures = [item for item in disclosures if _disclosure_source(item) not in removals]
    disclosures.extend(new_disclosures)
    curr_state.disclosures = _dedupe_items(
        disclosures,
        key_fn=lambda item: json.dumps(item, sort_keys=True, ensure_ascii=False),
        limit=25,
    )

    curr_state.boundaries = _dedupe_items(
        list(getattr(prev_state, "boundaries", None) or []) + new_boundaries,
        key_fn=str, limit=25,
    )

    curr_state.unresolved_questions = _dedupe_items(
        list(getattr(prev_state, "unresolved_questions", None) or []) + new_unresolved,
        key_fn=str, limit=25,
    )
    curr_state.answered_questions = list(getattr(prev_state, "answered_questions", None) or [])
    questions = {item["id"]: dict(item) for item in getattr(prev_state, "question_items", []) or []}
    for text in curr_state.unresolved_questions:
        if any(item.get("text") == text for item in questions.values()):
            continue
        item_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"psyche-question:{curr_state.topic or prev_state.topic or ''}:{text}"))
        questions.setdefault(item_id, {"id": item_id, "text": text, "status": "unresolved",
                                       "source_message_id": None})
    for update in curr_state.question_updates:
        item_id = update["id"]
        if item_id in questions and update.get("source_message_id"):
            update_payload = {"status": update["status"],
                              "source_message_id": update["source_message_id"]}
            if update.get("answer") is not None:
                update_payload["answer"] = update["answer"]
            if update.get("answer_source_message_id") is not None:
                update_payload["answer_source_message_id"] = update["answer_source_message_id"]
                update_payload["answer_message_id"] = update["answer_source_message_id"]
            questions[item_id].update(update_payload)
            if update["status"] == "answered":
                curr_state.answered_questions = _dedupe_items(
                    list(curr_state.answered_questions or []) + [questions[item_id]["text"]],
                    key_fn=str, limit=25,
                )
    prior_question_ids = set(questions)
    for item in new_question_items:
        item = dict(item)
        item_id = item.get("id")
        if not item_id or item_id not in prior_question_ids:
            item_id = str(uuid.uuid5(
                uuid.NAMESPACE_URL,
                f"psyche-question:{curr_state.topic or prev_state.topic or ''}:{item['text']}",
            ))
        item["id"] = item_id
        questions[item_id] = item
    curr_state.question_items = list(questions.values())[-25:]
    unresolved_texts = {q["text"] for q in curr_state.question_items if q["status"] == "unresolved"}
    curr_state.unresolved_questions = [q for q in curr_state.unresolved_questions if q in unresolved_texts]
    curr_state.answered_questions = _dedupe_items(
        list(getattr(prev_state, "answered_questions", None) or [])
        + new_answered + list(curr_state.answered_questions or []),
        key_fn=str, limit=25,
    )

    hypothesis_removals = set(curr_state.hypothesis_removals)
    prior_hypotheses = list(getattr(prev_state, "hypotheses", None) or [])
    rejected = list(getattr(prev_state, "rejected_hypotheses", None) or []) + new_rejected
    for item in prior_hypotheses:
        if _hypothesis_text(item) in hypothesis_removals:
            rejected.append(_rejected_hypothesis_record(item))
    rejected_keys = {_hypothesis_identity(item) for item in rejected}
    hypotheses = [item for item in prior_hypotheses if _hypothesis_text(item) not in hypothesis_removals]
    hypotheses.extend(item for item in new_hypotheses if _hypothesis_identity(item) not in rejected_keys)
    curr_state.hypotheses = _dedupe_items(hypotheses, key_fn=_hypothesis_text, limit=15)
    curr_state.rejected_hypotheses = _dedupe_items(
        rejected, key_fn=_hypothesis_identity, limit=25,
    )
    curr_state.exercises = _dedupe_items(
        list(getattr(prev_state, "exercises", None) or []) + new_exercises,
        key_fn=lambda item: json.dumps(item, sort_keys=True, ensure_ascii=False), limit=25,
    )
    curr_state.unresolved_concerns = _dedupe_items(
        list(getattr(prev_state, "unresolved_concerns", None) or []) + new_concerns,
        key_fn=lambda item: json.dumps(item, sort_keys=True, ensure_ascii=False), limit=25,
    )
    curr_state.boundary_items = _dedupe_items(
        list(getattr(prev_state, "boundary_items", None) or []) + new_boundary_items,
        key_fn=lambda item: json.dumps(item, sort_keys=True, ensure_ascii=False), limit=25,
    )
    curr_state.topic_relation = None
    curr_state.topic_relation_source_message_id = None
    curr_state.question_updates = []
    curr_state.item_updates = []
    curr_state.disclosure_removal_evidence = []
    curr_state.hypothesis_removal_evidence = []

    curr_state = _consume_transient_fields(curr_state)
    curr_state.provided_fields = provided - _TRANSIENT_EXPLORATION_FIELDS
    return curr_state


def merge_exploration_state_dict(previous: Any, current: Any) -> dict[str, Any] | None:
    state = merge_exploration_state(previous, current)
    if state is None:
        return None
    return state.model_dump()


def validate_exploration_evidence(state: Any, available_message_ids: Any = None) -> dict[str, Any]:
    exploration = state if isinstance(state, ExplorationState) else ExplorationState.from_value(state)
    if exploration is None:
        return {"valid": True, "invalid_references": [], "checked": 0}
    available = None
    if available_message_ids is not None:
        available = {str(item) for item in available_message_ids}
    invalid: list[str] = []
    checked = 0
    for disclosure in exploration.disclosures or []:
        if isinstance(disclosure, dict):
            source = (disclosure.get("source_message_id") or disclosure.get("source_id")
                      or disclosure.get("message_id") or disclosure.get("id"))
        else:
            source = None
        if source is None:
            continue
        checked += 1
        if available is not None and str(source) not in available:
            invalid.append(str(source))
    for hypothesis in exploration.hypotheses or []:
        if isinstance(hypothesis, dict):
            ids = (hypothesis.get("supporting_ids") or hypothesis.get("supporting_message_ids")
                   or hypothesis.get("evidence_ids") or hypothesis.get("source_ids")
                   or hypothesis.get("message_ids") or [])
        else:
            ids = []
        for item in ids:
            checked += 1
            if available is not None and str(item) not in available:
                invalid.append(str(item))
    for hypothesis in exploration.rejected_hypotheses or []:
        ids = hypothesis.get("supporting_ids", []) if isinstance(hypothesis, dict) else []
        for item in ids:
            checked += 1
            if available is not None and str(item) not in available:
                invalid.append(str(item))
    for group in (exploration.question_items, exploration.unresolved_concerns,
                  exploration.exercises, exploration.boundary_items):
        for item in group or []:
            source = (item.get("source_message_id") or item.get("source_id")
                      if isinstance(item, dict) else None)
            if source is not None:
                checked += 1
                if available is not None and str(source) not in available:
                    invalid.append(str(source))
    return {
        "valid": not invalid,
        "invalid_references": invalid,
        "checked": checked,
        "available_count": len(available) if available is not None else None,
    }


def sanitize_exploration_evidence(state: Any, available_message_ids: Any = None) -> Any:
    """Remove invalid source references from an exploration state."""
    exploration = state if isinstance(state, ExplorationState) else ExplorationState.from_value(state)
    if exploration is None:
        return state
    if available_message_ids is None:
        return state
    available = {str(item) for item in available_message_ids}
    new_disclosures = []
    for disclosure in exploration.disclosures or []:
        if isinstance(disclosure, dict):
            source = (disclosure.get("source_message_id") or disclosure.get("source_id")
                      or disclosure.get("message_id") or disclosure.get("id"))
            text = disclosure.get("text") or disclosure.get("content")
            # Drop provenance-only disclosures whose embedded source id is invalid.
            if text and str(text).startswith("source:"):
                embedded = str(text).split(":", 1)[1].strip()
                if embedded and embedded not in available:
                    continue
            if source is not None and str(source) not in available:
                if text and str(text).startswith("source:"):
                    continue
                if text and not str(text).startswith("source:"):
                    cleaned = dict(disclosure)
                    for key in ("source_message_id", "source_id", "message_id", "msg_id", "id"):
                        if key in cleaned:
                            cleaned[key] = None
                    new_disclosures.append(cleaned)
                continue
        new_disclosures.append(disclosure)
    exploration.disclosures = new_disclosures
    for field in ("unresolved_concerns", "exercises", "boundary_items"):
        retained = []
        for item in getattr(exploration, field, []) or []:
            source = (item.get("source_message_id") or item.get("source_id")
                      if isinstance(item, dict) else None)
            if source is not None and str(source) not in available:
                continue
            retained.append(item)
        setattr(exploration, field, retained)
    removed_questions = {
        item.get("text") for item in exploration.question_items
        if item.get("source_message_id") and str(item["source_message_id"]) not in available
    }
    exploration.question_items = [
        item for item in exploration.question_items
        if not (item.get("source_message_id") and str(item["source_message_id"]) not in available)
    ]
    exploration.unresolved_questions = [
        text for text in exploration.unresolved_questions if text not in removed_questions
    ]
    exploration.answered_questions = [
        text for text in exploration.answered_questions if text not in removed_questions
    ]
    new_hypotheses = []
    for hypothesis in exploration.hypotheses or []:
        if isinstance(hypothesis, dict):
            ids = (hypothesis.get("supporting_ids") or hypothesis.get("supporting_message_ids")
                   or hypothesis.get("evidence_ids") or hypothesis.get("source_ids")
                   or hypothesis.get("message_ids") or [])
            if ids:
                valid_ids = [item for item in ids if str(item) in available]
                if not valid_ids:
                    continue
                cleaned = dict(hypothesis)
                for key in ("supporting_ids", "supporting_message_ids", "evidence_ids",
                            "source_ids", "message_ids", "sources", "supporting", "ids",
                            "evidence"):
                    if key in cleaned and isinstance(cleaned[key], list):
                        cleaned[key] = [item for item in cleaned[key] if str(item) in available]
                new_hypotheses.append(cleaned)
                continue
        new_hypotheses.append(hypothesis)
    exploration.hypotheses = new_hypotheses
    exploration.tentative_hypotheses = list(new_hypotheses)
    exploration.rejected_hypotheses = [
        hypothesis for hypothesis in exploration.rejected_hypotheses
        if not isinstance(hypothesis, dict)
        or any(str(source) in available for source in hypothesis.get("supporting_ids", []))
    ]
    try:
        exploration.model_post_init(None)
    except Exception:
        pass
    if isinstance(state, ExplorationState):
        return exploration
    if isinstance(state, dict):
        return exploration.model_dump()
    return exploration

clean_exploration_evidence = sanitize_exploration_evidence
strip_invalid_source_references = sanitize_exploration_evidence
remove_invalid_source_references = sanitize_exploration_evidence
