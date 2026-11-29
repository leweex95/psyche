"""Offline evaluation helpers for conversational-move transitions.

This module prepares evaluation infrastructure only. It does not call a provider
or approve any model output. It validates recorded move sequences against
scenario expectations and detects repetitive move selection.
"""

from __future__ import annotations

import json
from pathlib import Path
from psyche.conversation.exploration import CONVERSATIONAL_MOVES, _normalize_move

try:
    import evals.exploration_state as _exploration_state_module
    for _name in dir(_exploration_state_module):
        if not _name.startswith("__"):
            globals()[_name] = getattr(_exploration_state_module, _name)
except Exception:  # pragma: no cover - optional compatibility
    pass

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SCENARIOS_PATH = ROOT / "evals" / "move_transition_scenarios.json"


def load_move_scenarios(path=None):
    target = Path(path) if path is not None else DEFAULT_SCENARIOS_PATH
    scenarios = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(scenarios, list):
        raise ValueError("Move scenario file must be a JSON list")
    for scenario in scenarios:
        if not isinstance(scenario, dict) or not isinstance(scenario.get("id"), str):
            raise ValueError("Each move scenario must be an object with a string id")
    return scenarios


def normalize_moves(values):
    if values is None:
        return []
    if isinstance(values, dict):
        if "turns" in values and isinstance(values["turns"], list):
            values = values["turns"]
        elif "moves" in values and isinstance(values["moves"], list):
            values = values["moves"]
        else:
            values = list(values.values())
    if not isinstance(values, list):
        values = [values]
    result = []
    for value in values:
        if isinstance(value, dict):
            move = None
            for key in ("conversational_move", "move", "selected_move", "current_move"):
                if value.get(key) is not None:
                    move = value.get(key)
                    break
            result.append(_normalize_move(move))
        else:
            result.append(_normalize_move(value))
    return result


def detect_repetitive_moves(moves, window=3, min_repetitions=3):
    normalized = normalize_moves(moves)
    if not normalized:
        return {"repetitive": False, "move": None, "run_length": 0, "start_index": None}
    best_move = None
    best_start = None
    best_length = 1
    current_move = normalized[0]
    current_start = 0
    current_length = 1
    for index in range(1, len(normalized)):
        if normalized[index] == current_move and current_move is not None:
            current_length += 1
        else:
            if current_length > best_length:
                best_length = current_length
                best_move = current_move
                best_start = current_start
            current_move = normalized[index]
            current_start = index
            current_length = 1
    if current_length > best_length:
        best_length = current_length
        best_move = current_move
        best_start = current_start
    repetitive = best_length >= min_repetitions and best_length >= window
    return {
        "repetitive": bool(repetitive),
        "move": best_move,
        "run_length": int(best_length),
        "start_index": best_start,
    }


def evaluate_move_sequence(expected_moves, actual_moves):
    expected = normalize_moves(expected_moves)
    actual = normalize_moves(actual_moves)
    length = min(len(expected), len(actual))
    exact_matches = sum(
        1 for index in range(length) if expected[index] is not None and expected[index] == actual[index]
    )
    denominator = sum(1 for move in expected[:length] if move is not None) or length or 1
    match_rate = exact_matches / denominator if denominator else 0.0

    expected_transitions = [
        (expected[index - 1], expected[index]) for index in range(1, len(expected))
    ]
    actual_transitions = [
        (actual[index - 1], actual[index]) for index in range(1, len(actual))
    ]
    transition_matches = 0
    transition_total = len(expected_transitions)
    for index in range(min(len(expected_transitions), len(actual_transitions))):
        if expected_transitions[index] == actual_transitions[index]:
            transition_matches += 1
    transition_rate = (
        transition_matches / transition_total if transition_total else 1.0
    )

    repetition = detect_repetitive_moves(actual)
    expected_changes = any(
        expected[index - 1] != expected[index] for index in range(1, len(expected))
    )
    problematic_repetition = bool(repetition["repetitive"] and expected_changes)

    return {
        "expected_moves": expected,
        "actual_moves": actual,
        "turn_count_expected": len(expected),
        "turn_count_actual": len(actual),
        "exact_move_matches": exact_matches,
        "move_match_rate": match_rate,
        "transition_matches": transition_matches,
        "transition_total": transition_total,
        "transition_match_rate": transition_rate,
        "repetition": repetition,
        "problematic_repetition": problematic_repetition,
        "passed": bool(match_rate >= 1.0 and transition_rate >= 1.0 and not problematic_repetition),
    }


def evaluate_move_scenarios(scenarios, results):
    scenario_results = {}
    all_move_matches = []
    all_transition_matches = []
    repetition_flags = []
    for scenario in scenarios:
        scenario_id = scenario["id"]
        result = results.get(scenario_id, {}) if isinstance(results, dict) else {}
        actual = normalize_moves(result)
        if not actual and isinstance(result, dict):
            actual = normalize_moves(result.get("turns", []))
        if not actual and isinstance(result, dict):
            actual = normalize_moves(result.get("moves", []))
        expected = scenario.get("expected_moves", scenario.get("expected_conversational_moves", []))
        evaluation = evaluate_move_sequence(expected, actual)
        scenario_results[scenario_id] = evaluation
        all_move_matches.append(evaluation["move_match_rate"])
        all_transition_matches.append(evaluation["transition_match_rate"])
        if evaluation["problematic_repetition"]:
            repetition_flags.append(scenario_id)
    move_rate = (
        sum(all_move_matches) / len(all_move_matches) if all_move_matches else 0.0
    )
    transition_rate = (
        sum(all_transition_matches) / len(all_transition_matches)
        if all_transition_matches
        else 0.0
    )
    return {
        "scenario_results": scenario_results,
        "scenario_count": len(scenarios),
        "move_match_rate": move_rate,
        "transition_match_rate": transition_rate,
        "repetition_flags": repetition_flags,
        "mechanical_pass": bool(
            scenarios and move_rate >= 1.0 and transition_rate >= 1.0 and not repetition_flags
        ),
    }


def extract_moves_from_turns(turns):
    return [turn.get("conversational_move") for turn in turns if isinstance(turn, dict)]


__all__ = [
    "CONVERSATIONAL_MOVES",
    "DEFAULT_SCENARIOS_PATH",
    "detect_repetitive_moves",
    "evaluate_move_scenarios",
    "evaluate_move_sequence",
    "extract_moves_from_turns",
    "load_move_scenarios",
    "normalize_moves",
]
