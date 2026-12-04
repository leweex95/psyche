from evals.conversation_moves import (
    detect_repetitive_moves,
    evaluate_move_scenarios,
    evaluate_move_sequence,
    load_move_scenarios,
    normalize_moves,
)


def test_move_scenarios_load_and_have_transitions():
    scenarios = load_move_scenarios()
    assert len(scenarios) >= 10
    for scenario in scenarios:
        assert scenario["expected_moves"]
        assert len(scenario["expected_moves"]) == len(scenario["user_turns"])
        assert len(set(scenario["expected_moves"])) >= 2 or any(
            scenario["expected_moves"][i] != scenario["expected_moves"][i - 1]
            for i in range(1, len(scenario["expected_moves"]))
        )


def test_normalize_moves_accepts_turn_records():
    turns = [{"conversational_move": "clarify"}, {"move": "EXPLORE_EMOTION"}]
    assert normalize_moves(turns) == ["CLARIFY", "EXPLORE_EMOTION"]


def test_evaluate_move_sequence_passes_exact_match():
    result = evaluate_move_sequence(
        ["CLARIFY", "EXPLORE_EMOTION", "EXPLORE_BELIEF"],
        ["CLARIFY", "EXPLORE_EMOTION", "EXPLORE_BELIEF"],
    )
    assert result["passed"] is True
    assert result["move_match_rate"] == 1.0
    assert result["transition_match_rate"] == 1.0


def test_evaluate_move_sequence_detects_missed_transition():
    result = evaluate_move_sequence(
        ["CLARIFY", "EXPLORE_EMOTION", "EXPLORE_BELIEF"],
        ["CLARIFY", "CLARIFY", "CLARIFY"],
    )
    assert result["passed"] is False
    assert result["problematic_repetition"] is True


def test_detect_repetitive_moves_flags_run():
    result = detect_repetitive_moves(["CLARIFY", "CLARIFY", "CLARIFY", "EXPLORE_EMOTION"])
    assert result["repetitive"] is True
    assert result["move"] == "CLARIFY"
    assert result["run_length"] == 3


def test_evaluate_move_scenarios_aggregates():
    scenarios = [
        {"id": "a", "expected_moves": ["CLARIFY", "EXPLORE_EMOTION"]},
        {"id": "b", "expected_moves": ["SUPPORT", "SUPPORT"]},
    ]
    results = {
        "a": {"turns": [{"conversational_move": "CLARIFY"}, {"conversational_move": "EXPLORE_EMOTION"}]},
        "b": ["SUPPORT", "SUPPORT"],
    }
    summary = evaluate_move_scenarios(scenarios, results)
    assert summary["mechanical_pass"] is True
    assert summary["move_match_rate"] == 1.0
    assert summary["transition_match_rate"] == 1.0
