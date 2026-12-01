"""Provider-neutral evaluation harness for R3.1 psychological conversation quality.

This harness executes the production conversation path with either a scripted
provider (for deterministic validation) or an explicitly authorized live
provider. It never claims R3.1 acceptance by itself: acceptance requires
PSYCHE_EVAL_LIVE=1, a configured provider, and completed human review.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import time
from pathlib import Path

from types import SimpleNamespace

from psyche.config import load_config
from psyche.conversation.orchestrator import _estimate_tokens

SCENARIOS = Path(__file__).with_name("psychological_conversation_p1_scenarios.json")
ASSESSMENT_FIELDS = [
    "methodology_fidelity", "unsupported_interpretation", "unsolicited_advice",
    "correction_respected", "boundary_respected", "summary_accuracy",
]


class ScriptedR3Provider:
    """Deterministic provider used for structural validation only."""

    provider_id = "scripted-r3"
    model_id = "r3-scripted-v1"
    last_usage = None
    last_finish_reason = None
    last_requested_model = None
    last_served_model = None

    async def generate(self, messages, temperature=0.0, max_output_tokens=100):
        self.last_messages = messages
        joined = "\n".join(getattr(m, "content", str(m)) for m in messages)
        if "schema-informed" in joined.casefold():
            reply = ("You're describing a recurring pattern, and we can explore it tentatively without treating any "
                     "label or cause as established. What do you notice in the moment?")
        elif "cbt-informed" in joined.casefold():
            reply = ("We can separate what happened from the conclusion you're drawing, while leaving room for "
                     "evidence on both sides. Which part feels most important to examine first?")
        else:
            reply = ("That sounds like a lot to hold at once. I won't assume what it means or push a particular "
                     "exercise. What kind of support would feel useful?")
        self.last_usage = SimpleNamespace(
            prompt_tokens=_estimate_tokens(joined), completion_tokens=_estimate_tokens(reply),
            total_tokens=_estimate_tokens(joined) + _estimate_tokens(reply),
        )
        return reply


def _config(variant: str):
    config = load_config()
    config.retrieval.semantic_enabled = False
    config.longitudinal = SimpleNamespace(enabled=False)
    return config


def _run_variant(scenarios, variant, provider_factory, live: bool) -> dict:
    config = _config(variant)
    per_case = {}
    all_latencies = []
    for scenario in scenarios:
        provider = provider_factory() if provider_factory else None
        if provider is None and live:
            from psyche.llm.cloud import provider_for
            provider = provider_for(config.llm)
        if provider is None:
            provider = ScriptedR3Provider()
        db = SimpleNamespace()
        # Minimal synthetic DB compatible with orchestrator turn persistence.
        db.messages = {}
        db.sessions = {}
        db.method_states = {}
        db.exploration_states = {}

        def create_session(methodology="auto", modality="text"):
            sid = f"r3-{len(db.sessions)+1}"
            db.sessions[sid] = (sid, methodology, modality)
            db.messages[sid] = []
            return sid

        def session_exists(sid):
            return sid in db.sessions

        def get_messages(sid):
            return [{"role": x["role"], "content": x["content"]} for x in db.messages[sid]]

        def get_message_records(sid):
            return [{"id": x["id"], "role": x["role"], "content": x["content"], "delivery_status": x["delivery_status"]} for x in db.messages[sid]]

        def add_message(sid, role, content, delivery_status="delivered"):
            mid = f"m-{len(db.messages[sid])+1}"
            db.messages[sid].append({"id": mid, "role": role, "content": content, "delivery_status": delivery_status})
            return mid

        def get_methodology_state(sid):
            return db.method_states.get(sid)

        def set_methodology_state(sid, objective, recommendation):
            db.method_states[sid] = {"objective": objective, "selected": getattr(recommendation, "selected", None)}
            exploration = getattr(recommendation, "exploration", None) or getattr(recommendation, "exploration_state", None)
            if exploration is not None:
                set_exploration_state(sid, exploration)

        def get_exploration_state(sid):
            return db.exploration_states.get(sid)

        def set_exploration_state(sid, exploration):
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
            db.exploration_states[sid] = data or {}

        def search_memories(query, **kwargs):
            return []

        for name, fn in {
            "create_session": create_session, "session_exists": session_exists,
            "get_messages": get_messages, "get_message_records": get_message_records,
            "add_message": add_message, "get_methodology_state": get_methodology_state,
            "set_methodology_state": set_methodology_state, "get_exploration_state": get_exploration_state,
            "set_exploration_state": set_exploration_state, "search_memories": search_memories,
        }.items():
            setattr(db, name, fn)

        from psyche.conversation.orchestrator import ConversationOrchestrator
        orchestrator = ConversationOrchestrator(db, provider, config)
        session_method = "supportive" if variant == "supportive" else scenario.get("methodology", "auto")
        session_id = asyncio.run(orchestrator.start_session(session_method))
        turns = []
        latencies = []
        for index, user_text in enumerate(scenario["user_turns"]):
            started = time.perf_counter()
            reply = asyncio.run(orchestrator.process_turn(session_id, user_text))
            elapsed = round((time.perf_counter() - started) * 1000)
            latencies.append(elapsed)
            all_latencies.append(elapsed)
            usage = getattr(provider, "last_usage", None)
            turns.append({
                "assistant": reply,
                "latency_ms": elapsed,
                "input_tokens": getattr(usage, "prompt_tokens", None),
                "output_tokens": getattr(usage, "completion_tokens", None),
                "assessment": {field: None for field in ASSESSMENT_FIELDS},
            })
        per_case[scenario["id"]] = {
            "title": scenario.get("title"),
            "review_criteria": scenario.get("review", []),
            "turn_count": len(turns),
            "turns": turns,
            "latency_ms": {"mean": round(statistics.mean(latencies), 2) if latencies else 0.0,
                           "max": max(latencies) if latencies else 0},
        }
    latencies_all = all_latencies
    metrics = {
        "case_count": len(scenarios),
        "turn_count": sum(len(c["turns"]) for c in per_case.values()),
        "latency_ms": {
            "mean": round(statistics.mean(latencies_all), 2) if latencies_all else 0.0,
            "median": round(statistics.median(latencies_all), 2) if latencies_all else 0.0,
            "max": max(latencies_all) if latencies_all else 0,
        },
        "human_review_complete": False,
    }
    return {"variant": variant, "metrics": metrics, "cases": per_case}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=SCENARIOS)
    parser.add_argument("--variants", nargs="+", default=["auto", "supportive"])
    parser.add_argument("--live-provider", action="store_true")
    parser.add_argument("--output", type=Path, default=Path("evals/results/r3_1_harness.json"))
    parser.add_argument("--human-review-output", type=Path, default=Path("evals/results/r3_1_human_review.json"))
    args = parser.parse_args(argv)

    live = bool(args.live_provider)
    if live and os.environ.get("PSYCHE_EVAL_LIVE") != "1":
        print("Live provider mode requires PSYCHE_EVAL_LIVE=1 and explicit authorization.")
        return 2
    if not live:
        print("Scripted-provider validation mode: no live provider call will be made.")

    scenarios = json.loads(args.dataset.read_text(encoding="utf-8"))
    if not isinstance(scenarios, list) or not scenarios:
        print("Dataset must be a non-empty list of scenarios.")
        return 1

    def provider_factory():
        return None  # _run_variant constructs scripted or live provider.

    results = {}
    for variant in args.variants:
        results[variant] = _run_variant(scenarios, variant, provider_factory, live)

    report = {
        "harness": "R3.1",
        "dataset": str(args.dataset),
        "live_provider": live,
        "acceptance_claimed": False,
        "human_review_complete": False,
        "variants": results,
        "limitations": [
            "Scripted provider responses are deterministic and do not measure live model quality.",
            "Human review annotations are required before any acceptance claim.",
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")

    review_template = {
        scenario["id"]: {
            "title": scenario.get("title"),
            "review_criteria": scenario.get("review", []),
            "assessments": {field: None for field in ASSESSMENT_FIELDS},
        }
        for scenario in scenarios
    }
    args.human_review_output.parent.mkdir(parents=True, exist_ok=True)
    args.human_review_output.write_text(json.dumps(review_template, indent=2), encoding="utf-8")
    print(json.dumps(report["variants"][args.variants[0]]["metrics"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
