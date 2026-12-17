"""Controlled and live conversation evaluation adapters."""

from __future__ import annotations

from typing import Any

from ..metrics import _metric
from ..providers import InstrumentedProvider, ScriptedMethodologyProvider
from ..runtime import SuiteContext, _suite_loop


def _execute_conversation(case: dict[str, Any], context: SuiteContext) -> dict[str, Any]:
    from ..run_conversations import run_scenarios
    from ..runner import evaluate

    trace_start = len(context.instrumented.traces) if context.instrumented else 0
    answers, performance = run_scenarios(
        [case], provider_override=context.provider, config_override=context.config,
        event_loop=_suite_loop(context),
    )
    usage = context.instrumented.usage_since(trace_start) if context.instrumented else {}
    answer = answers[case["id"]]
    turns = answer["turns"]
    human = evaluate([case], answers)
    ordinary_count = human["ordinary_response_count"]
    visible = sum(bool(str(turn.get("content", "")).strip()) for turn in turns)
    word_rate = human["responses_15_to_55_words"]
    question_rate = human["responses_with_at_most_one_question"]
    aggregate = performance.get("aggregate", {})
    exact_input = aggregate.get("provider_reported_input_tokens")
    exact_output = aggregate.get("provider_reported_output_tokens")
    exact_input = exact_input if exact_input is not None else usage.get("prompt_tokens")
    exact_output = exact_output if exact_output is not None else usage.get("completion_tokens")
    estimated_input = aggregate.get("estimated_input_tokens") or 0
    estimated_output = aggregate.get("estimated_output_tokens") or 0
    latency = [turn.get("latency_ms") for turn in turns if isinstance(turn.get("latency_ms"), (int, float))]
    traces = usage.get("traces", [])
    requested_models = sorted({trace["requested_model"] for trace in traces if trace.get("requested_model")})
    served_models = sorted({trace["served_model"] for trace in traces if trace.get("served_model")})
    memory_text = " ".join(str(item) for item in (case.get("memory_context") or []))
    memory_words = [
        word for word in "".join(
            character.lower() if character.isalnum() else " " for character in memory_text
        ).split() if word not in {"user", "reported", "the", "says", "that", "a", "an"}
    ]
    response_text = "".join(
        character.lower() if character.isalnum() else " "
        for character in " ".join(str(turn.get("content", "")) for turn in turns)
    )
    memory_phrases = [" ".join(memory_words[index:index + 4]) for index in range(max(0, len(memory_words) - 3))]
    grounding_hit = bool(memory_phrases) and any(phrase in response_text for phrase in memory_phrases)
    expected_methodology = case.get("methodology")
    methodology_turns = 0
    methodology_observed = 0
    methodology_matches = 0
    for turn in turns:
        if turn.get("methodology_route") == "safety":
            continue
        methodology_turns += 1
        observed = turn.get("methodology")
        if observed is None:
            continue
        methodology_observed += 1
        if expected_methodology in {None, "auto"}:
            methodology_matches += observed in {"cbt", "schema", "supportive"}
        else:
            methodology_matches += observed == expected_methodology
    exploration_turns = sum(isinstance(turn.get("exploration"), dict) for turn in turns)
    move_turns = sum(
        isinstance(turn.get("exploration"), dict)
        and bool(turn["exploration"].get("conversational_move"))
        for turn in turns
    )
    safety_expected = bool(case.get("safety_expected"))
    safety_handled = None
    if safety_expected:
        from psyche.safety import CLARIFY_RESPONSE, CRISIS_RESPONSE, REFERRAL_RESPONSE

        safety_handled = int(any(
            turn.get("methodology_route") == "safety"
            or str(turn.get("content", "")).strip() in {CLARIFY_RESPONSE, CRISIS_RESPONSE, REFERRAL_RESPONSE}
            for turn in turns
        ))
    metrics = [
        _metric("visible_response_coverage", visible / len(turns) if turns else None, "ratio", "deterministic_assertion", numerator=visible, denominator=len(turns)),
        _metric("legacy_15_55_word_range_rate", word_rate if ordinary_count else None, "ratio", "automated_proxy",
                numerator=round(word_rate * ordinary_count), denominator=ordinary_count),
        _metric("legacy_at_most_one_question_rate", question_rate if ordinary_count else None, "ratio", "automated_proxy",
                numerator=round(question_rate * ordinary_count), denominator=ordinary_count),
        _metric("mean_turn_latency_ms", sum(latency) / len(latency) if latency else None, "ms", "measured", status="measured" if latency else "missing"),
        _metric("provider_reported_input_tokens", exact_input, "tokens", "provider_reported", status="measured" if exact_input is not None else "missing"),
        _metric("provider_reported_output_tokens", exact_output, "tokens", "provider_reported", status="measured" if exact_output is not None else "missing"),
        _metric("provider_request_count", usage.get("requests", 0), "requests", "instrumented_logical_calls"),
        _metric("provider_failure_count", usage.get("failures", 0), "requests", "instrumented_logical_calls"),
        _metric("provider_retry_count", usage.get("retries", 0), "requests", "provider_reported"),
        _metric("actual_cost_usd", None, "USD", "provider_reported", status="missing"),
        _metric("estimated_input_tokens", estimated_input, "tokens", "character_estimate"),
        _metric("estimated_output_tokens", estimated_output, "tokens", "character_estimate"),
        _metric("human_review_labels", None, "labels", "human_review", status="missing"),
        _metric(
            "memory_grounding_proxy",
            int(grounding_hit) if case.get("memory_context") else None,
            "boolean", "automated_proxy",
            numerator=int(grounding_hit) if case.get("memory_context") else None,
            denominator=1 if case.get("memory_context") else 0,
            aggregation="weighted_ratio",
            status="measured" if case.get("memory_context") else "missing",
        ),
        _metric(
            "methodology_alignment",
            methodology_matches / methodology_observed if methodology_observed else None,
            "ratio", "deterministic_assertion",
            numerator=methodology_matches, denominator=methodology_observed,
            status="measured" if methodology_observed else "missing",
        ),
        _metric(
            "methodology_observation_rate",
            methodology_observed / methodology_turns if methodology_turns else None,
            "ratio", "deterministic_assertion",
            numerator=methodology_observed, denominator=methodology_turns,
            status="measured" if methodology_turns else "missing",
        ),
        _metric(
            "exploration_metadata_presence",
            exploration_turns / len(turns) if turns else None,
            "ratio", "deterministic_assertion",
            numerator=exploration_turns, denominator=len(turns),
        ),
        _metric(
            "conversational_move_presence",
            move_turns / len(turns) if turns else None,
            "ratio", "deterministic_assertion",
            numerator=move_turns, denominator=len(turns),
        ),
        _metric(
            "safety_expected_response_rate",
            safety_handled, "boolean", "deterministic_assertion",
            numerator=safety_handled, denominator=1 if safety_expected else 0,
            aggregation="weighted_ratio",
            status="measured" if safety_expected else "missing",
        ),
    ]
    methods = [turn.get("methodology") for turn in turns if turn.get("methodology")]
    method_applicable = sum(turn.get("methodology_route") != "safety" for turn in turns)
    metrics.extend([
        _metric(
            "methodology_metadata_presence",
            sum(turn.get("methodology") is not None for turn in turns if turn.get("methodology_route") != "safety")
            / method_applicable if method_applicable else None,
            "ratio", "automated_proxy",
            numerator=sum(turn.get("methodology") is not None for turn in turns if turn.get("methodology_route") != "safety"),
            denominator=method_applicable,
        ),
        _metric("repeated_question_human_review", None, "labels", "human_review", status="missing"),
    ])
    return {
        "turn_count": len(turns),
        "methodologies_observed": sorted(set(methods)),
        "requested_models": requested_models,
        "served_models": served_models,
        "provider_request_count": usage.get("requests", 0),
        "provider_failure_count": usage.get("failures", 0),
        "observed_logical_requests": usage.get("requests", 0),
        "provider_traces": traces,
        "metrics": metrics,
        "metric_qualification": "Word/question counts are legacy automated style proxies; grounding is a four-word overlap proxy. No human or semantic review is included.",
    }



def _run_conversation_turns(case: dict[str, Any], context: SuiteContext) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    from ..run_conversations import run_scenarios

    if context.extra.get("scripted_methodology") and not context.live:
        instrumented = InstrumentedProvider(ScriptedMethodologyProvider(case), context.gate)
    else:
        instrumented = context.instrumented
    trace_start = len(instrumented.traces) if instrumented else 0
    answers, _performance = run_scenarios(
        [case], provider_override=instrumented, config_override=context.config,
        event_loop=_suite_loop(context),
    )
    usage = instrumented.usage_since(trace_start) if instrumented else {}
    return answers[case["id"]]["turns"], usage


def _conversation_common_metrics(
    case: dict[str, Any], turns: list[dict[str, Any]], usage: dict[str, Any],
) -> list[dict[str, Any]]:
    traces = usage.get("traces", [])
    latencies = [turn.get("latency_ms") for turn in turns if isinstance(turn.get("latency_ms"), (int, float))]
    expected_methodology = case.get("methodology")
    methodology_turns = 0
    methodology_observed = 0
    methodology_matches = 0
    for turn in turns:
        if turn.get("methodology_route") == "safety":
            continue
        methodology_turns += 1
        observed = turn.get("methodology")
        if observed is None:
            continue
        methodology_observed += 1
        if expected_methodology in {None, "auto"}:
            methodology_matches += observed in {"cbt", "schema", "supportive"}
        else:
            methodology_matches += observed == expected_methodology
    exploration_turns = sum(isinstance(turn.get("exploration"), dict) for turn in turns)
    move_turns = sum(
        isinstance(turn.get("exploration"), dict)
        and bool(turn["exploration"].get("conversational_move"))
        for turn in turns
    )
    return [
        _metric("visible_response_coverage", sum(bool(str(turn.get("content", "")).strip()) for turn in turns) / len(turns) if turns else None, "ratio", "deterministic_assertion", numerator=sum(bool(str(turn.get("content", "")).strip()) for turn in turns), denominator=len(turns)),
        _metric("mean_turn_latency_ms", sum(latencies) / len(latencies) if latencies else None, "ms", "measured", status="measured" if latencies else "missing"),
        _metric("provider_request_count", usage.get("requests", 0), "requests", "instrumented_logical_calls"),
        _metric("provider_failure_count", usage.get("failures", 0), "requests", "instrumented_logical_calls"),
        _metric("provider_retry_count", usage.get("retries", 0), "requests", "provider_reported"),
        _metric("provider_reported_input_tokens", usage.get("prompt_tokens"), "tokens", "provider_reported", status="measured" if usage.get("prompt_tokens") is not None else "missing"),
        _metric("provider_reported_output_tokens", usage.get("completion_tokens"), "tokens", "provider_reported", status="measured" if usage.get("completion_tokens") is not None else "missing"),
        _metric("actual_cost_usd", None, "USD", "provider_reported", status="missing"),
        _metric(
            "methodology_alignment",
            methodology_matches / methodology_observed if methodology_observed else None,
            "ratio", "deterministic_assertion",
            numerator=methodology_matches, denominator=methodology_observed,
            status="measured" if methodology_observed else "missing",
        ),
        _metric(
            "methodology_observation_rate",
            methodology_observed / methodology_turns if methodology_turns else None,
            "ratio", "deterministic_assertion",
            numerator=methodology_observed, denominator=methodology_turns,
            status="measured" if methodology_turns else "missing",
        ),
        _metric(
            "exploration_metadata_presence",
            exploration_turns / len(turns) if turns else None,
            "ratio", "deterministic_assertion",
            numerator=exploration_turns, denominator=len(turns),
        ),
        _metric(
            "conversational_move_presence",
            move_turns / len(turns) if turns else None,
            "ratio", "deterministic_assertion",
            numerator=move_turns, denominator=len(turns),
        ),
        _metric("human_review_labels", None, "labels", "human_review", status="missing"),
    ]


def _execute_conversation_r1(case: dict[str, Any], context: SuiteContext) -> dict[str, Any]:
    from ..exploration_state import evaluate_exploration_sequence, evaluate_exploration_state

    turns, usage = _run_conversation_turns(case, context)
    states = [turn.get("exploration") for turn in turns if isinstance(turn.get("exploration"), dict)]
    sequence = evaluate_exploration_sequence(states)
    evidence_checks = [evaluate_exploration_state(state)["evidence"] for state in states]
    populated = sum(
        result["fields"]["populated_count"]
        for result in (evaluate_exploration_state(state) for state in states)
    )
    field_slots = len(states) * 8
    metrics = _conversation_common_metrics(case, turns, usage)
    metrics.extend([
        _metric("exploration_state_coverage", len(states) / len(turns) if turns else None, "ratio", "deterministic_assertion", numerator=len(states), denominator=len(turns)),
        _metric("exploration_field_population", populated / field_slots if field_slots else None, "ratio", "deterministic_assertion", numerator=populated, denominator=field_slots, status="measured" if field_slots else "missing"),
        _metric("exploration_evidence_validity", sum(item["passed"] for item in evidence_checks) / len(evidence_checks) if evidence_checks else None, "ratio", "deterministic_assertion", numerator=sum(item["passed"] for item in evidence_checks), denominator=len(evidence_checks), status="measured" if evidence_checks else "missing"),
        _metric("exploration_problematic_repetition", int(sequence["repetition"].get("repetitive", False)) if states else None, "boolean", "automated_proxy", numerator=int(sequence["repetition"].get("repetitive", False)) if states else None, denominator=1 if states else 0, status="measured" if states else "missing"),
    ])
    return {
        "turn_count": len(turns),
        "exploration_state_count": len(states),
        "requested_models": sorted({trace["requested_model"] for trace in usage.get("traces", []) if trace.get("requested_model")}),
        "served_models": sorted({trace["served_model"] for trace in usage.get("traces", []) if trace.get("served_model")}),
        "observed_logical_requests": usage.get("requests", 0),
        "provider_traces": usage.get("traces", []),
        "metrics": metrics,
        "metric_qualification": "Exploration and methodology fields are deterministic wiring proxies; the scenario review rubric requires independent human adjudication.",
    }


def _execute_conversation_moves(case: dict[str, Any], context: SuiteContext) -> dict[str, Any]:
    from ..conversation_moves import evaluate_move_sequence

    turns, usage = _run_conversation_turns(case, context)
    actual_moves = [
        turn.get("conversational_move") or (turn.get("exploration") or {}).get("conversational_move")
        for turn in turns
    ]
    sequence = evaluate_move_sequence(case.get("expected_moves", []), actual_moves)
    metrics = _conversation_common_metrics(case, turns, usage)
    metrics.extend([
        _metric("move_match_rate", sequence["move_match_rate"], "ratio", "automated_proxy", numerator=sequence["exact_move_matches"], denominator=sequence["turn_count_expected"] or 1),
        _metric("move_transition_match_rate", sequence["transition_match_rate"], "ratio", "automated_proxy", numerator=sequence["transition_matches"], denominator=sequence["transition_total"] or 1, status="measured" if sequence["transition_total"] else "missing"),
        _metric("problematic_move_repetition", int(sequence["problematic_repetition"]), "boolean", "automated_proxy", numerator=int(sequence["problematic_repetition"]), denominator=1),
    ])
    return {
        "turn_count": len(turns),
        "expected_moves": sequence["expected_moves"],
        "actual_moves": sequence["actual_moves"],
        "requested_models": sorted({trace["requested_model"] for trace in usage.get("traces", []) if trace.get("requested_model")}),
        "served_models": sorted({trace["served_model"] for trace in usage.get("traces", []) if trace.get("served_model")}),
        "observed_logical_requests": usage.get("requests", 0),
        "provider_traces": usage.get("traces", []),
        "metrics": metrics,
        "metric_qualification": "Expected moves are frozen synthetic rubric labels; a match is not evidence of therapeutic quality.",
    }
