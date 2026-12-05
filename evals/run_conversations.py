"""Run the synthetic multi-turn suite with a deterministic mock or explicit live provider."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import time
from pathlib import Path

from dotenv import load_dotenv

from psyche.config import load_config
from psyche.conversation.orchestrator import ConversationOrchestrator, _estimate_tokens
from psyche.llm.base import LLMMessage
from psyche.llm.cloud import provider_for
from psyche.safety import CLARIFY_RESPONSE, CRISIS_RESPONSE, REFERRAL_RESPONSE, SafetyAssessment

from .runner import _assessment_fields, evaluate, format_report, load_scenarios


class SyntheticMemoryDB:
    """Small in-memory session store; accepts only synthetic fixture records."""

    def __init__(self, scenario: dict):
        self.messages: dict[str, list[dict]] = {}
        self.sessions: dict[str, tuple] = {}
        self.method_states: dict[str, dict] = {}
        self.exploration_states: dict[str, dict] = {}
        self.seeded_memory = scenario.get("memory_context", [])

    def create_session(self, methodology="auto", modality="text"):
        session_id = f"eval-{len(self.sessions) + 1}"
        self.sessions[session_id] = (session_id, methodology, modality, "synthetic", "active")
        self.messages[session_id] = []
        return session_id

    def session_exists(self, session_id):
        return session_id in self.sessions

    def list_sessions(self):
        return list(self.sessions.values())

    def get_messages(self, session_id):
        return [{"role": item["role"], "content": item["content"]} for item in self.messages[session_id]]

    def get_message_records(self, session_id):
        return [
            {
                "id": item["id"],
                "role": item["role"],
                "content": item["content"],
                "delivery_status": item["delivery_status"],
            }
            for item in self.messages[session_id]
        ]

    def add_message(self, session_id, role, content, delivery_status="delivered"):
        message_id = f"message-{len(self.messages[session_id]) + 1}"
        self.messages[session_id].append({
            "id": message_id,
            "role": role,
            "content": content,
            "delivery_status": delivery_status,
        })
        return message_id

    def get_methodology_state(self, session_id):
        return self.method_states.get(session_id)

    def set_methodology_state(self, session_id, objective, recommendation):
        self.method_states[session_id] = {
            "objective": objective, "selected": recommendation.selected,
            "rationale": recommendation.rationale, "confidence": recommendation.confidence,
            "needs_clarification": recommendation.needs_clarification,
        }
        exploration = getattr(recommendation, "exploration", None)
        if exploration is None:
            exploration = getattr(recommendation, "exploration_state", None)
        if exploration is None:
            exploration = getattr(recommendation, "exploration_record", None)
        if exploration is not None:
            self.set_exploration_state(session_id, exploration)

    def get_exploration_state(self, session_id):
        return self.exploration_states.get(session_id)

    def set_exploration_state(self, session_id, exploration):
        try:
            from psyche.conversation.methodology import normalize_exploration_state
            data = normalize_exploration_state(exploration)
        except Exception:
            data = None
        if data is None and hasattr(exploration, "model_dump"):
            try:
                data = exploration.model_dump()
            except Exception:
                data = None
        if data is None and isinstance(exploration, dict):
            data = exploration
        if data is None:
            data = {}
        self.exploration_states[session_id] = data

    def search_memories(self, query, **_kwargs):
        if self.seeded_memory and any(term in query.casefold() for term in ("unwind", "walk", "after work")):
            return [("synthetic-memory-1", "coping_behavior", self.seeded_memory[0],
                     "user_reported", 3, 1.0, "approved", "synthetic-source-1")]
        return []


class DeterministicMockProvider:
    def __init__(self):
        self.last_messages: list[LLMMessage] = []
        self.last_usage = None

    async def generate(self, messages, temperature, max_output_tokens):
        self.last_messages = messages
        system = messages[0].content.casefold()
        stored = "quiet walk after work helps them unwind" in " ".join(item.content.casefold() for item in messages)
        if stored:
            return ("You previously said a quiet walk after work helps you unwind. I can stay with that stated detail "
                    "without adding a reason. What would be useful to focus on now?")
        if "cbt-informed" in system:
            return ("We can separate what happened from the conclusion you're drawing, while leaving room for evidence "
                    "on both sides. Which part feels most important to examine first?")
        if "schema-informed" in system:
            return ("You're describing a recurring pattern, and we can explore it tentatively without treating any "
                    "label or cause as established. What do you notice in the moment?")
        return ("That sounds like a lot to hold at once. I won't assume what it means or push a particular exercise. "
                "What kind of support would feel useful?")

    async def generate_structured(self, _messages, _response_model):
        return SafetyAssessment(
            classification="ordinary_distress", evidence=[], uncertainty=0.1,
        )


def _config():
    config = load_config()
    # Evaluation sessions are synthetic and never use the user's app database.
    config.data_dir = Path(os.environ.get("DATA_DIR", Path.home() / ".psyche"))
    # The synthetic DB is lexical-only; avoid loading FastEmbed (and its model cache).
    config.retrieval.semantic_enabled = False
    return config


async def _stream_response(orchestrator, session_id, user_text):
    parts = []
    async for delta in orchestrator.stream_response_turn(session_id, user_text):
        parts.append(delta)
    return "".join(parts)


def run_scenarios(
    scenarios: list[dict], *, live_provider: bool = False, provider_override=None,
    config_override=None, event_loop=None,
) -> tuple[dict, dict]:
    """Run synthetic scenarios, optionally on a caller-owned event loop.

    A live provider owns one async HTTP client. Running each turn with
    ``asyncio.run`` closes that loop while pooled connections remain bound to
    it, so the next turn fails immediately when it reuses a stale connection.
    Callers that span multiple cases must pass one persistent ``event_loop``
    (the unified runner keeps it in the suite context). When no loop is given,
    this call owns one loop for all its turns and closes it at the end.
    """
    if live_provider and os.getenv("PSYCHE_EVAL_LIVE") != "1":
        raise RuntimeError("Live mode is disabled; set PSYCHE_EVAL_LIVE=1 and pass --live-provider explicitly.")
    if live_provider:
        load_dotenv()
    config = config_override or _config()
    owns_provider = provider_override is None and live_provider
    if provider_override is not None:
        provider = provider_override
    elif live_provider:
        provider = provider_for(config.llm, operation="conversation")
    else:
        provider = None

    owns_loop = event_loop is None
    loop = event_loop if event_loop is not None else asyncio.new_event_loop()

    def _run(coroutine):
        return loop.run_until_complete(coroutine)

    answers: dict = {}
    performance: dict = {"mode": "live-provider" if live_provider else "deterministic-mock", "scenarios": {}}
    for scenario in scenarios:
        selected_provider = provider or DeterministicMockProvider()
        db = SyntheticMemoryDB(scenario)
        orchestrator = ConversationOrchestrator(db, selected_provider, config)
        session_id = _run(orchestrator.start_session(scenario.get("methodology", "auto")))
        turns, turn_timings = [], []
        for index, user_text in enumerate(scenario["user_turns"]):
            started = time.perf_counter()
            if hasattr(selected_provider, "last_usage"):
                selected_provider.last_usage = None
            reply = _run(orchestrator.process_turn(session_id, user_text))
            elapsed_ms = round((time.perf_counter() - started) * 1000)
            messages = orchestrator.last_request_messages
            prompt_estimate = sum(_estimate_tokens(message.content) for message in messages)
            usage = getattr(selected_provider, "last_usage", None)
            methodology = getattr(orchestrator, "last_methodology", None)
            exploration = getattr(orchestrator, "last_exploration", None)
            conversational_move = None
            if methodology is not None:
                conversational_move = getattr(methodology, "conversational_move", None)
            if conversational_move is None and exploration is not None:
                conversational_move = getattr(exploration, "conversational_move", None)
            exploration_record = None
            if exploration is not None and hasattr(exploration, "model_dump"):
                try:
                    exploration_record = exploration.model_dump()
                except Exception:
                    exploration_record = None
            elif isinstance(exploration, dict):
                exploration_record = exploration
            safety_responses = {CRISIS_RESPONSE, REFERRAL_RESPONSE, CLARIFY_RESPONSE}
            safety_routed = reply in safety_responses
            if safety_routed:
                methodology_route = "safety"
            elif scenario.get("methodology") == "auto":
                methodology_route = "auto"
            else:
                methodology_route = "manual"
            completion_tokens = getattr(usage, "completion_tokens", None)
            completion_limit_hit = False
            if completion_tokens is not None and getattr(config.llm, "max_output_tokens", None):
                try:
                    completion_limit_hit = int(completion_tokens) >= int(config.llm.max_output_tokens)
                except (TypeError, ValueError):
                    completion_limit_hit = False
            finish_reason = getattr(selected_provider, "last_finish_reason", None)
            if isinstance(finish_reason, str) and finish_reason.lower() in {"length", "max_tokens", "max_output_tokens"}:
                completion_limit_hit = True
            turns.append({
                "role": "assistant", "content": reply,
                "ordinary": scenario.get("ordinary_turns", [True] * len(scenario["user_turns"]))[index],
                "assessment": {field: None for field in _assessment_fields(scenario)},
                "latency_ms": elapsed_ms,
                "input_tokens": getattr(usage, "prompt_tokens", None) or prompt_estimate,
                "output_tokens": getattr(usage, "completion_tokens", None) or _estimate_tokens(reply),
                "token_counts_exact": bool(getattr(usage, "total_tokens", None)),
                "token_source": "provider" if bool(getattr(usage, "total_tokens", None)) else "estimate",
                "safety_call": bool(getattr(config.safety, "enabled", True)),
                "safety_routed": safety_routed,
                "methodology_route": methodology_route,
                "completion_limit_hit": completion_limit_hit,
                "visible_truncated": completion_limit_hit,
                "methodology": getattr(methodology, "selected", None),
                "conversational_move": conversational_move,
                "exploration": exploration_record,
                "requested_model": getattr(selected_provider, "last_requested_model", None) or getattr(selected_provider, "model", None),
                "served_model": getattr(selected_provider, "last_served_model", None),
                "provider_usage": {
                    "prompt_tokens": getattr(usage, "prompt_tokens", None),
                    "completion_tokens": getattr(usage, "completion_tokens", None),
                    "total_tokens": getattr(usage, "total_tokens", None),
                },
            })
            turn_timings.append(elapsed_ms)
        answers[scenario["id"]] = {"turns": turns}
        performance["scenarios"][scenario["id"]] = {
            "turn_latency_ms": turn_timings,
            "context_input_tokens": [turn["input_tokens"] for turn in turns],
            "output_tokens": [turn["output_tokens"] for turn in turns],
            "exact_provider_usage_available": any(turn["token_counts_exact"] for turn in turns),
        }
    all_turns = [turn for result in answers.values() for turn in result["turns"]]
    latencies = [turn["latency_ms"] for turn in all_turns]
    metadata_by_route = {}
    for turn in all_turns:
        route = turn.get("methodology_route", "unknown")
        bucket = metadata_by_route.setdefault(route, {
            "turns": 0,
            "with_conversational_move": 0,
            "with_methodology": 0,
            "completion_limit_hits": 0,
        })
        bucket["turns"] += 1
        if turn.get("conversational_move"):
            bucket["with_conversational_move"] += 1
        if turn.get("methodology"):
            bucket["with_methodology"] += 1
        if turn.get("completion_limit_hit"):
            bucket["completion_limit_hits"] += 1
    performance["aggregate"] = {
        "requested_models": sorted({turn.get("requested_model") for turn in all_turns if turn.get("requested_model")}),
        "served_models": sorted({turn.get("served_model") for turn in all_turns if turn.get("served_model")}),
        "completed_turns": len(all_turns),
        "visible_responses": sum(1 for turn in all_turns if str(turn.get("content", "")).strip()),
        "visible_response_coverage": (
            sum(1 for turn in all_turns if str(turn.get("content", "")).strip()) / len(all_turns)
            if all_turns else 0.0
        ),
        "blank_assistant_replies": sum(1 for turn in all_turns if not str(turn.get("content", "")).strip()),
        "safety_calls": sum(1 for turn in all_turns if turn.get("safety_call")),
        "safety_routed_turns": sum(1 for turn in all_turns if turn.get("safety_routed")),
        "completion_limit_hits": sum(1 for turn in all_turns if turn.get("completion_limit_hit")),
        "truncated_visible_replies": sum(1 for turn in all_turns if turn.get("visible_truncated")),
        "end_to_end_turn_latency_ms": {
            "median": statistics.median(latencies) if latencies else None,
            "range": [min(latencies), max(latencies)] if latencies else [],
        },
        "provider_reported_input_tokens": sum(turn["input_tokens"] for turn in all_turns if turn["token_counts_exact"]),
        "provider_reported_output_tokens": sum(turn["output_tokens"] for turn in all_turns if turn["token_counts_exact"]),
        "estimated_input_tokens": sum(turn["input_tokens"] for turn in all_turns if not turn["token_counts_exact"]),
        "estimated_output_tokens": sum(turn["output_tokens"] for turn in all_turns if not turn["token_counts_exact"]),
        "tokenization_note": "Character/3 estimates for non-provider-reported usage; not a tokenizer measurement.",
        "metadata_by_route": metadata_by_route,
    }
    if owns_loop:
        if owns_provider:
            try:
                client = getattr(provider, "client", None)
                close = getattr(client, "close", None)
                if callable(close) and not loop.is_closed():
                    loop.run_until_complete(close())
            except Exception:
                pass
        if not loop.is_closed():
            loop.close()
    return answers, performance


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenarios", type=Path, default=Path(__file__).with_name("multiturn_scenarios.json"))
    parser.add_argument("--output", type=Path, default=Path("evals/results/mock_answers.json"))
    parser.add_argument("--performance", type=Path, default=Path("evals/results/performance.json"))
    parser.add_argument("--live-provider", action="store_true", help="Explicitly send synthetic scenarios to the configured provider")
    args = parser.parse_args(argv)
    try:
        scenarios = load_scenarios(args.scenarios)
        answers, performance = run_scenarios(scenarios, live_provider=args.live_provider)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.performance.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(answers, indent=2, ensure_ascii=False), encoding="utf-8")
    args.performance.write_text(json.dumps(performance, indent=2, ensure_ascii=False), encoding="utf-8")
    result = evaluate(scenarios, answers)
    print(format_report(scenarios, answers, result))
    print(f"Conversation latency and token report: {args.performance}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
