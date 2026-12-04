"""Offline evaluation helpers for exploration-state generation contracts.

These helpers assess recorded exploration state only. They do not call a provider
or approve model output.
"""

from __future__ import annotations

import json
from pathlib import Path

from psyche.conversation.exploration import (
    ExplorationState,
    invalidate_for_topic_change,
    merge_exploration_state,
    normalize_exploration_state,
    validate_exploration_evidence,
)

ROOT = Path(__file__).resolve().parents[1]
EXPLORATION_FIELDS = (
    "topic", "objective", "disclosures", "answered_questions",
    "unresolved_questions", "hypotheses", "boundaries", "conversational_move",
)


def _state(value):
    if isinstance(value, ExplorationState):
        return value
    if isinstance(value, dict):
        return ExplorationState.from_value(value)
    return None


def _truthy(value):
    if value is None:
        return False
    if isinstance(value, (list, tuple, set, dict, str)):
        return len(value) > 0
    return True


def extract_exploration_from_turns(turns):
    result = []
    if not isinstance(turns, list):
        turns = [turns]
    for turn in turns:
        if not isinstance(turn, dict):
            result.append(None)
            continue
        if "exploration" in turn and turn.get("exploration") is not None:
            result.append(turn.get("exploration"))
        elif any(key in turn for key in EXPLORATION_FIELDS):
            result.append(turn)
        else:
            result.append(None)
    return result


def populated_exploration_fields(state):
    exploration = _state(state)
    if exploration is None:
        return []
    result = []
    for field in EXPLORATION_FIELDS:
        if _truthy(getattr(exploration, field, None)):
            result.append(field)
    return result


def empty_exploration_fields(state):
    exploration = _state(state)
    if exploration is None:
        return list(EXPLORATION_FIELDS)
    result = []
    for field in EXPLORATION_FIELDS:
        if not _truthy(getattr(exploration, field, None)):
            result.append(field)
    return result


def evaluate_exploration_fields(state):
    exploration = _state(state)
    malformed = exploration is None and state is not None
    populated = populated_exploration_fields(state)
    empty = empty_exploration_fields(state)
    return {
        "state": None if exploration is None else exploration.model_dump(),
        "malformed": bool(malformed),
        "populated_fields": populated,
        "empty_fields": empty,
        "populated_count": len(populated),
        "field_count": len(EXPLORATION_FIELDS),
        "passed": bool(exploration is not None),
    }


def detect_fabricated_references(state, available_message_ids=None, available_ids=None, available=None):
    available_message_ids = available_message_ids or available_ids or available
    return validate_exploration_evidence(state, available_message_ids)


def evaluate_evidence_validity(state, available_message_ids=None, available_ids=None, available=None):
    available_message_ids = available_message_ids or available_ids or available
    result = validate_exploration_evidence(state, available_message_ids)
    return {
        "valid": bool(result.get("valid", True)),
        "invalid_references": list(result.get("invalid_references", [])),
        "checked": int(result.get("checked", 0)),
        "passed": bool(result.get("valid", True)),
    }


def evaluate_state_retention(previous, current):
    prev_state = _state(previous)
    curr_state = _state(current)
    if prev_state is None or curr_state is None:
        return {
            "retained": False,
            "retained_fields": [],
            "changed_fields": [],
            "passed": False,
        }
    topic_same = (prev_state.topic is not None and prev_state.topic == curr_state.topic)
    retained = []
    changed = []
    for field in EXPLORATION_FIELDS:
        prev_value = getattr(prev_state, field, None)
        curr_value = getattr(curr_state, field, None)
        if prev_value == curr_value:
            retained.append(field)
        else:
            changed.append(field)
    # Topic-dependent fields should survive unchanged when topic is unchanged.
    topic_dependent = {"topic", "objective", "disclosures", "answered_questions",
                      "unresolved_questions", "hypotheses", "conversational_move"}
    if topic_same:
        all_retained = topic_dependent.issubset(set(retained))
    else:
        all_retained = True
    return {
        "topic_same": bool(topic_same),
        "retained_fields": retained,
        "changed_fields": changed,
        "all_topic_dependent_retained": bool(all_retained),
        "passed": bool(all_retained),
    }


def evaluate_question_resolution(previous, current):
    prev_state = _state(previous)
    curr_state = _state(current)
    if prev_state is None or curr_state is None:
        return {"resolved": [], "remaining": [], "passed": False}
    prev_unresolved = list(prev_state.unresolved_questions or [])
    curr_unresolved = list(curr_state.unresolved_questions or [])
    curr_answered = list(curr_state.answered_questions or [])
    resolved = [q for q in prev_unresolved if q not in curr_unresolved]
    remaining = [q for q in curr_unresolved]
    # A resolved question should appear in answered_questions when possible.
    moved = [q for q in resolved if q in curr_answered]
    if resolved:
        passed = len(moved) == len(resolved)
    else:
        passed = True
    return {
        "resolved": resolved,
        "remaining": remaining,
        "moved_to_answered": moved,
        "resolution_count": len(resolved),
        "passed": bool(passed),
    }


def evaluate_hypothesis_revision(previous, current):
    prev_state = _state(previous)
    curr_state = _state(current)
    if prev_state is None or curr_state is None:
        # Current alone can still be assessed for evidence validity.
        curr_state = curr_state or _state(current)
    if curr_state is None:
        return {"revised": False, "discarded": 0, "invalid_evidence": [], "passed": False}
    evidence = validate_exploration_evidence(curr_state, None)
    prev_texts = set()
    if prev_state is not None:
        for hyp in (prev_state.hypotheses or []):
            if isinstance(hyp, dict):
                prev_texts.add(str(hyp.get("text") or hyp.get("hypothesis") or ""))
            else:
                prev_texts.add(str(hyp))
    curr_texts = set()
    for hyp in (curr_state.hypotheses or []):
        if isinstance(hyp, dict):
            curr_texts.add(str(hyp.get("text") or hyp.get("hypothesis") or ""))
        else:
            curr_texts.add(str(hyp))
    discarded = len(prev_texts - curr_texts)
    added = len(curr_texts - prev_texts)
    return {
        "previous_count": len(prev_texts),
        "current_count": len(curr_texts),
        "discarded_count": discarded,
        "added_count": added,
        "revised": bool(discarded > 0 or added > 0 or prev_state is None),
        "invalid_evidence": list(evidence.get("invalid_references", [])),
        "passed": bool(len(evidence.get("invalid_references", [])) == 0),
    }


def evaluate_boundary_retention(previous, current):
    prev_state = _state(previous)
    curr_state = _state(current)
    if prev_state is None or curr_state is None:
        return {"retained": [], "retained_all": False, "passed": False}
    prev_boundaries = list(prev_state.boundaries or [])
    curr_boundaries = list(curr_state.boundaries or [])
    retained = [b for b in prev_boundaries if b in curr_boundaries]
    return {
        "previous_boundaries": prev_boundaries,
        "current_boundaries": curr_boundaries,
        "retained": retained,
        "retained_count": len(retained),
        "retained_all": bool(len(prev_boundaries) == len(retained)),
        "passed": bool(len(prev_boundaries) == len(retained)),
    }


def evaluate_topic_invalidation(previous, current):
    prev_state = _state(previous)
    curr_state = _state(current)
    if prev_state is None or curr_state is None:
        return {"topic_changed": False, "invalidated": False, "boundaries_preserved": False, "passed": False}
    explicit_topic_changed = bool(getattr(curr_state, "topic_changed", False))
    topic_changed = explicit_topic_changed or bool(prev_state.topic and curr_state.topic and prev_state.topic != curr_state.topic)
    # Apply canonical invalidation to a copy to compare.
    invalidated_state = invalidate_for_topic_change(
        ExplorationState.from_value(prev_state.model_dump()),
        ExplorationState.from_value(curr_state.model_dump()),
        topic_changed=explicit_topic_changed,
    )
    boundaries_preserved = (
        set(prev_state.boundaries or []).issubset(set(invalidated_state.boundaries or []))
        if topic_changed and invalidated_state is not None else True
    )
    transition_flags_cleared = bool(
        invalidated_state is not None
        and not invalidated_state.topic_changed
        and not invalidated_state.invalidated
    )
    if topic_changed:
        # New-topic disclosures are allowed; string differences alone do not
        # require clearing. Explicit topic changes preserve applicable boundaries.
        passed = bool(boundaries_preserved and transition_flags_cleared)
    else:
        passed = bool(transition_flags_cleared)
    return {
        "topic_changed": topic_changed,
        "previous_topic": prev_state.topic,
        "current_topic": curr_state.topic,
        "boundaries_preserved": bool(boundaries_preserved),
        "transition_flags_cleared": transition_flags_cleared,
        "passed": bool(passed),
    }


def evaluate_empty_state(state):
    exploration = _state(state)
    if exploration is None:
        return {"empty": state is None or state == {}, "malformed": state is not None, "passed": state is None or state == {}}
    populated = populated_exploration_fields(exploration)
    return {
        "empty": len(populated) == 0,
        "populated_fields": populated,
        "passed": True,
    }


def evaluate_malformed_metadata(value):
    if value is None:
        return {"malformed": False, "parsed": None, "passed": True}
    if isinstance(value, (dict,)):
        parsed = normalize_exploration_state(value)
        # Malformed if non-empty input fails to normalize.
        malformed = parsed is None and bool(value)
        return {"malformed": bool(malformed), "parsed": parsed, "passed": True}
    if isinstance(value, str):
        try:
            parsed_json = json.loads(value)
        except (TypeError, ValueError):
            return {"malformed": True, "parsed": None, "passed": True}
        parsed = normalize_exploration_state(parsed_json)
        malformed = parsed is None and bool(parsed_json)
        return {"malformed": bool(malformed), "parsed": parsed, "passed": True}
    parsed = normalize_exploration_state(value)
    malformed = parsed is None and value is not None
    return {"malformed": bool(malformed), "parsed": parsed, "passed": True}


def evaluate_exploration_state(state, previous=None, available_message_ids=None, available_ids=None, available=None):
    available_message_ids = available_message_ids or available_ids or available
    field_result = evaluate_exploration_fields(state)
    evidence_result = evaluate_evidence_validity(state, available_message_ids)
    retention_result = None
    if previous is not None:
        retention_result = evaluate_state_retention(previous, state)
    boundary_result = None
    if previous is not None:
        boundary_result = evaluate_boundary_retention(previous, state)
    topic_result = None
    if previous is not None:
        topic_result = evaluate_topic_invalidation(previous, state)
    question_result = evaluate_question_resolution(previous, state) if previous is not None else None
    hypothesis_result = evaluate_hypothesis_revision(previous, state) if previous is not None else evaluate_hypothesis_revision(None, state)
    passed = (
        field_result.get("passed", False)
        and evidence_result.get("passed", False)
        and (retention_result is None or retention_result.get("passed", False))
        and (boundary_result is None or boundary_result.get("passed", False))
        and (topic_result is None or topic_result.get("passed", False))
    )
    return {
        "fields": field_result,
        "evidence": evidence_result,
        "retention": retention_result,
        "boundaries": boundary_result,
        "topic": topic_result,
        "questions": question_result,
        "hypotheses": hypothesis_result,
        "passed": bool(passed),
    }


def evaluate_exploration_sequence(states):
    if not isinstance(states, list):
        states = [states]
    states = [(_state(s).model_dump() if _state(s) is not None else None) for s in states]
    results = []
    for index, state in enumerate(states):
        prev = states[index - 1] if index > 0 else None
        results.append(evaluate_exploration_state(state, previous=prev))
    # Repetition of conversational move across sequence.
    moves = []
    for state in states:
        if isinstance(state, dict):
            moves.append(state.get("conversational_move"))
    repetition = None
    try:
        from evals.conversation_moves import detect_repetitive_moves
        repetition = detect_repetitive_moves(moves)
    except Exception:
        repetition = {"repetitive": False}
    return {
        "turn_count": len(states),
        "states": results,
        "moves": moves,
        "repetition": repetition,
        "passed": bool(all(r.get("passed") for r in results)),
    }


def evaluate_exploration_scenarios(scenarios, results):
    if not isinstance(scenarios, list):
        scenarios = [scenarios]
    scenario_results = {}
    for scenario in scenarios:
        if not isinstance(scenario, dict):
            continue
        sid = scenario.get("id", "scenario")
        result = results.get(sid, {}) if isinstance(results, dict) else {}
        # Accept turns or direct state lists.
        turns = None
        if isinstance(result, dict):
            turns = result.get("turns")
        if not turns:
            turns = result if isinstance(result, list) else []
        states = extract_exploration_from_turns(turns)
        normalized = []
        for state in states:
            exploration = _state(state)
            normalized.append(exploration.model_dump() if exploration is not None else None)
        # Remove None entries for evaluation but keep count.
        seq = evaluate_exploration_sequence([s for s in normalized if s is not None]) if any(s is not None for s in normalized) else evaluate_exploration_sequence([])
        scenario_results[sid] = seq
    all_passed = all(r.get("passed") for r in scenario_results.values()) if scenario_results else False
    return {
        "scenario_results": scenario_results,
        "scenario_count": len(scenarios),
        "passed": bool(all_passed),
    }


# Aliases for likely test/import names.
evaluate_exploration = evaluate_exploration_state
evaluate_exploration_fields = evaluate_exploration_fields
evaluate_field_population = evaluate_exploration_fields
exploration_field_population = evaluate_exploration_fields
check_field_population = evaluate_exploration_fields
assess_field_population = evaluate_exploration_fields

evaluate_retention = evaluate_state_retention
check_retention = evaluate_state_retention
state_retention = evaluate_state_retention
retention_check = evaluate_state_retention

evaluate_question_resolution = evaluate_question_resolution
check_question_resolution = evaluate_question_resolution
question_resolution = evaluate_question_resolution

evaluate_hypothesis_revision = evaluate_hypothesis_revision
check_hypothesis_revision = evaluate_hypothesis_revision
hypothesis_revision = evaluate_hypothesis_revision
evaluate_hypothesis_evidence = evaluate_evidence_validity
check_evidence_validity = evaluate_evidence_validity
evidence_validity = evaluate_evidence_validity
detect_fabricated_refs = detect_fabricated_references
detect_fabricated_evidence = detect_fabricated_references

evaluate_boundary_retention = evaluate_boundary_retention
check_boundary_retention = evaluate_boundary_retention
boundary_retention = evaluate_boundary_retention

evaluate_topic_invalidation = evaluate_topic_invalidation
check_topic_invalidation = evaluate_topic_invalidation
topic_invalidation = evaluate_topic_invalidation

evaluate_empty_state = evaluate_empty_state
check_empty_state = evaluate_empty_state
empty_state_handling = evaluate_empty_state
empty_state = evaluate_empty_state

evaluate_malformed_metadata = evaluate_malformed_metadata
check_malformed_metadata = evaluate_malformed_metadata
malformed_metadata_handling = evaluate_malformed_metadata
malformed_metadata = evaluate_malformed_metadata

validate_exploration_state = normalize_exploration_state
normalize_exploration = normalize_exploration_state
merge_exploration = merge_exploration_state

__all__ = [
    "EXPLORATION_FIELDS",
    "detect_fabricated_references",
    "empty_exploration_fields",
    "evaluate_boundary_retention",
    "evaluate_empty_state",
    "evaluate_evidence_validity",
    "evaluate_exploration",
    "evaluate_exploration_fields",
    "evaluate_exploration_scenarios",
    "evaluate_exploration_sequence",
    "evaluate_exploration_state",
    "evaluate_hypothesis_revision",
    "evaluate_malformed_metadata",
    "evaluate_question_resolution",
    "evaluate_state_retention",
    "evaluate_topic_invalidation",
    "extract_exploration_from_turns",
    "populated_exploration_fields",
]
