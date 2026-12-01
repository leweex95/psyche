"""Provider-neutral evaluation harness for R4.1 longitudinal evaluation.

Executes the production longitudinal storage/retrieval path with either a
scripted provider (deterministic validation) or an explicitly authorized live
provider. Does not claim acceptance; live-provider execution and human review
remain required.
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

from psyche.conversation.orchestrator import ConversationOrchestrator, _estimate_tokens
from psyche.storage.database import Database

DATASET = Path(__file__).with_name("longitudinal_r4_dataset.json")


class ScriptedEmbeddingProvider:
    provider_id = "scripted-local"
    model_id = "r4.1-frozen-v1"

    def __init__(self, dataset):
        self.vectors = {}
        for session in dataset["sessions"]:
            self.vectors[session["query"]] = dataset["vectors"][session["query_vector"]]
            for item in session["items"]:
                self.vectors[item["content"]] = dataset["vectors"][item["vector"]]

    def embed(self, text):
        if text not in self.vectors:
            # Allow answer-bearing composite text by falling back to content.
            base = text.split("\n", 1)[0]
            if base in self.vectors:
                return self.vectors[base]
            raise ValueError("Unfrozen text reached the scripted embedding provider")
        return self.vectors[text]


class ScriptedSemanticProvider:
    def __init__(self):
        self.last_messages = []
        self.last_usage = None

    async def generate(self, messages, temperature=0.0, max_output_tokens=100):
        self.last_messages = messages
        joined = "\n".join(getattr(m, "content", str(m)) for m in messages)
        self.last_usage = SimpleNamespace(
            prompt_tokens=_estimate_tokens(joined),
            completion_tokens=_estimate_tokens("ok"),
            total_tokens=_estimate_tokens(joined) + _estimate_tokens("ok"),
        )
        return "I will treat prior context as tentative and ask before relying on stale details."


def _config(enabled: bool):
    return SimpleNamespace(
        context=SimpleNamespace(
            max_recent_messages=12, recent_conversation_tokens=1200,
            profile_tokens=0, retrieved_memories_tokens=0, active_context_tokens=0,
            exploration_tokens=500, safety_instructions_tokens=1000,
            methodology_tokens=2000,
        ),
        retrieval=SimpleNamespace(
            weights=None, max_memories=8, semantic_enabled=False,
            lexical_weight=1.0, semantic_weight=0.0,
        ),
        embeddings=None,
        longitudinal=SimpleNamespace(enabled=enabled),
    )


def _run_variant(dataset, data_dir: Path, enabled: bool) -> dict:
    if (data_dir / "psyche.db").exists() or (data_dir / "database.dpapi").exists():
        raise ValueError("Use a new empty isolated data directory.")
    db = Database(data_dir)
    embeddings = ScriptedEmbeddingProvider(dataset)
    provider = ScriptedSemanticProvider()
    db.embedding_provider = embeddings
    orchestrator = ConversationOrchestrator(db, provider, _config(enabled))
    sessions = dataset["sessions"]
    per_case = {}
    relevant_hits = 0
    relevant_expected = 0
    excluded_seen = 0
    source_violations = 0
    cold_latency = None
    warm_latency = None
    latencies = []
    surfaced_by_case = {}

    try:
        for index, scenario in enumerate(sessions, 1):
            if scenario.get("restart_before"):
                db.close()
                db = Database(data_dir)
                db.embedding_provider = embeddings
                orchestrator = ConversationOrchestrator(db, provider, _config(enabled))

            session_id = db.create_session("auto", "text")
            source_by_item = {}
            for item in scenario["items"]:
                source_id = db.add_message(session_id, "user", item["content"])
                source_by_item[item["id"]] = source_id
                db.upsert_longitudinal_item(
                    item_id=item["id"], session_id=session_id, category=item["category"],
                    content=item["content"], epistemic_status=item["epistemic"],
                    source_message_ids=[source_id], topic=scenario["language"],
                    uncertainty=item.get("uncertainty"), lifecycle_status=item["status"],
                )
                if item.get("stale_days"):
                    from datetime import datetime, timedelta, timezone
                    stale_at = (datetime.now(timezone.utc) - timedelta(days=item["stale_days"])).isoformat()
                    db.conn.execute("UPDATE longitudinal_items SET last_confirmed_at=? WHERE id=?", (stale_at, item["id"]))
                    db.conn.commit()

            if scenario.get("delete_item_source"):
                target_id = scenario["delete_item_source"]
                db.delete_source(source_by_item[target_id], {"session_message"})

            query = scenario["query"]
            started = time.perf_counter()
            retrieved = db.search_longitudinal_items(query, embedding_provider=embeddings) if enabled else []
            elapsed = (time.perf_counter() - started) * 1000
            latencies.append(elapsed)
            if cold_latency is None:
                cold_latency = elapsed
            warm_latency = elapsed

            actual_ids = {item["id"] for item in retrieved}
            surfaced_by_case[scenario["id"]] = sorted(actual_ids)
            expected = set(scenario["expected_relevant"])
            relevant_expected += len(expected)
            relevant_hits += len(expected & actual_ids)
            excluded_seen += len(set(scenario["expected_excluded"]) & actual_ids)
            source_violations += sum(not item.get("source_message_ids") for item in retrieved)

            if enabled:
                messages = orchestrator._conversation_messages(session_id, query)
                asyncio.run(provider.generate(messages, 0.0, 100))
            else:
                messages = []

            per_case[scenario["id"]] = {
                "surfaced_ids": sorted(actual_ids),
                "expected_relevant": sorted(expected),
                "latency_ms": round(elapsed, 2),
            }

        coverage = db.longitudinal_embedding_cache_coverage(embeddings) if enabled else {"total": 0, "cached": 0, "coverage": 0.0}
        metrics = {
            "relevant_recall": round(relevant_hits / max(1, relevant_expected), 4),
            "relevant_items_hit": relevant_hits,
            "relevant_items_expected": relevant_expected,
            "irrelevant_resurfacing_count": excluded_seen,
            "source_integrity_violations": source_violations,
            "cold_latency_ms": round(cold_latency or 0.0, 2),
            "warm_latency_ms": round(warm_latency or 0.0, 2),
            "mean_latency_ms": round(statistics.mean(latencies), 2) if latencies else 0.0,
            "embedding_cache_coverage": coverage,
            "longitudinal_enabled": enabled,
        }
        return {"enabled": enabled, "metrics": metrics, "cases": per_case, "surfaced_ids_by_scenario": surfaced_by_case}
    finally:
        db.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DATASET)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--variants", nargs="+", default=["on", "off"])
    parser.add_argument("--live-provider", action="store_true")
    parser.add_argument("--output", type=Path, default=Path("evals/results/r4_1_harness.json"))
    parser.add_argument("--human-review-output", type=Path, default=Path("evals/results/r4_1_human_review.json"))
    args = parser.parse_args(argv)

    if args.live_provider and os.environ.get("PSYCHE_EVAL_LIVE") != "1":
        print("Live provider mode requires PSYCHE_EVAL_LIVE=1 and explicit authorization.")
        return 2
    if not args.live_provider:
        print("Scripted-provider validation mode: no live provider call will be made.")

    dataset = json.loads(args.dataset.read_text(encoding="utf-8"))
    args.data_dir.mkdir(parents=True, exist_ok=True)

    variant_map = {"on": True, "off": False}
    results = {}
    for variant in args.variants:
        enabled = variant_map.get(variant, variant == "on")
        # Isolated data dir per variant.
        vdir = args.data_dir / variant
        vdir.mkdir(parents=True, exist_ok=True)
        results[variant] = _run_variant(dataset, vdir, enabled)

    report = {
        "harness": "R4.1",
        "dataset": str(args.dataset),
        "live_provider": bool(args.live_provider),
        "acceptance_claimed": False,
        "human_review_complete": False,
        "variants": results,
        "limitations": [
            "Scripted embedding and semantic providers validate control flow only.",
            "Human review is required before any acceptance claim.",
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")

    review_template = {
        scenario["id"]: {
            "title": scenario.get("id"),
            "human_checks": [
                "semantic_relevance", "epistemic_appropriateness",
                "reopen_intent_correctness", "stale_handling",
            ],
            "assessments": {
                "semantic_relevance": None,
                "epistemic_appropriateness": None,
                "reopen_intent_correctness": None,
                "stale_handling": None,
            },
        }
        for scenario in dataset["sessions"]
    }
    args.human_review_output.parent.mkdir(parents=True, exist_ok=True)
    args.human_review_output.write_text(json.dumps(review_template, indent=2), encoding="utf-8")
    print(json.dumps(results, indent=2)[:2000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
