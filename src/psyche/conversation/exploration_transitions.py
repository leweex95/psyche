"""Topic transitions and source-evidence changes for exploration records."""

from __future__ import annotations

import json
import uuid
from typing import Any

from .exploration_state import (
    ExplorationState,
    _CANONICAL_EXPLORATION_FIELDS,
    _EXPLORATION_FIELD_ALIASES,
    _EXPLORATION_UPDATE_FIELDS,
    _TRANSIENT_EXPLORATION_FIELDS,
    _consume_transient_fields,
)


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


def remove_source_references(state: Any, source_id: str, *, clear_unlinked: bool = False) -> Any:
    exploration = ExplorationState.from_value(state)
    if exploration is None:
        if clear_unlinked:
            raise ValueError("Invalid exploration state")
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
    if clear_unlinked:
        # Legacy free-text summaries lack per-message dependencies. Discard
        # them only in affected sessions; retain explicitly linked evidence.
        exploration.topic = None
        exploration.current_topic = None
        exploration.objective = None
        exploration.conversational_move = None
        for field in ("disclosures", "unresolved_concerns", "exercises", "boundary_items", "question_items"):
            setattr(exploration, field, [
                item for item in getattr(exploration, field)
                if isinstance(item, dict) and (item.get("source_message_id") or item.get("source_id"))
            ])
        for field in ("hypotheses", "rejected_hypotheses"):
            setattr(exploration, field, [
                item for item in getattr(exploration, field)
                if isinstance(item, dict) and any(item.get(key) for key in (
                    "supporting_ids", "supporting_message_ids", "evidence_ids", "source_ids", "message_ids",
                ))
            ])
        exploration.answered_questions = [
            item["text"] for item in exploration.question_items
            if item.get("status") == "answered" and item.get("answer_source_message_id")
        ]
        exploration.unresolved_questions = [
            item["text"] for item in exploration.question_items if item.get("status") == "unresolved"
        ]
        exploration.boundaries = [
            item["text"] for item in exploration.boundary_items if item.get("text")
        ]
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


def prepare_exploration(exploration: Any, previous: Any) -> ExplorationState | None:
    """Apply the current response's topic signal to the prior exploration state."""
    if exploration is None:
        return None
    exploration = ExplorationState.from_value(exploration)
    if exploration is None:
        return None
    previous_state = None
    if isinstance(previous, ExplorationState):
        previous_state = previous
    elif isinstance(previous, dict):
        previous_state = ExplorationState.from_value(previous)
    relation = getattr(exploration, "topic_relation", None)
    # Relation comes from this turn's existing structured response. No text
    # similarity, containment, or additional provider request is used.
    topic_changed = relation == "transition"
    if topic_changed:
        # Preserve applicable boundaries from the prior topic when omitted.
        result = invalidate_for_topic_change(previous_state, exploration, True)
    else:
        # Retain fields omitted by the model's update.
        merged = merge_exploration_state(previous_state, exploration)
        result = merged if merged is not None else exploration
    return result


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
