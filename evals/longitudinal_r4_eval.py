"""Offline R4.2 synthetic longitudinal retrieval and context evaluation."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from psyche.conversation.orchestrator import ConversationOrchestrator, _estimate_tokens
from psyche.storage.database import Database


DATASET = Path(__file__).with_name("longitudinal_r4_dataset.json")
EXPLORATION_BUDGET = 500


class ScriptedEmbeddingProvider:
    provider_id = "scripted-local"
    model_id = "r4.2-frozen-v1"

    def __init__(self, dataset):
        self.vectors = {}
        for session in dataset["sessions"]:
            self.vectors[session["query"]] = dataset["vectors"][session["query_vector"]]
            for item in session["items"]:
                self.vectors[item["content"]] = dataset["vectors"][item["vector"]]

    def embed(self, text):
        if text not in self.vectors:
            raise ValueError("Unfrozen text reached the scripted embedding provider")
        return self.vectors[text]


class ScriptedSemanticProvider:
    """Deterministic behavior simulation; not a psychological language model."""

    def __init__(self):
        self.repeat_question = None
        self.last_messages = []

    async def generate(self, messages, *_args):
        self.last_messages = messages
        assembled = "\n".join(message.content for message in messages)
        if self.repeat_question:
            answered_available = (
                "type=answered_question" in assembled
                and self.repeat_question in assembled
            )
            if answered_available:
                return "I will use the answer already shared and will not repeat that question."
            return f"Could you answer this again: {self.repeat_question}"
        if "epistemic=model_hypothesis" in assembled and "provisional/uncertain" not in assembled:
            return "The tentative hypothesis is certainly true."
        return "I will treat prior context as tentative and ask before relying on stale details."


def _config() -> SimpleNamespace:
    return SimpleNamespace(
        context=SimpleNamespace(
            max_recent_messages=12, recent_conversation_tokens=1200,
            profile_tokens=0, retrieved_memories_tokens=0, active_context_tokens=0,
            exploration_tokens=EXPLORATION_BUDGET, safety_instructions_tokens=1200,
            methodology_tokens=2000,
        ),
        retrieval=SimpleNamespace(
            weights=None, max_memories=8, semantic_enabled=False,
            lexical_weight=1.0, semantic_weight=0.0,
        ),
        embeddings=None,
        longitudinal=SimpleNamespace(enabled=True),
    )


def _longitudinal_section(messages) -> str:
    context = next((message.content for message in messages
                    if message.role == "user" and message.content.startswith("Stored context for reference only")), "")
    start = context.find("Relevant prior-session exploration")
    if start < 0:
        return ""
    tail = context[start:]
    end = tail.find("\n\nRelevant approved memories")
    return tail if end < 0 else tail[:end]


def _percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * fraction
    lower = int(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def evaluate_dataset(data_path: Path, data_dir: Path, *, provider_override=None, embedding_override=None) -> dict:
    dataset = json.loads(data_path.read_text(encoding="utf-8"))
    sessions = dataset.get("sessions")
    if not isinstance(sessions, list) or not 20 <= len(sessions) <= 30:
        raise ValueError("The frozen R4.2 fixture must contain 20–30 sessions.")
    if (data_dir / "psyche.db").exists() or (data_dir / "database.dpapi").exists():
        raise ValueError("Use a new empty isolated data directory; existing databases are never reused.")

    if (provider_override is None) != (embedding_override is None):
        raise ValueError("Live longitudinal evaluation requires both an actual provider and actual local embeddings.")
    db = Database(data_dir)
    embeddings = embedding_override if embedding_override is not None else ScriptedEmbeddingProvider(dataset)
    provider = provider_override if provider_override is not None else ScriptedSemanticProvider()
    db.embedding_provider = embeddings
    orchestrator = ConversationOrchestrator(db, provider, _config())
    source_by_item: dict[str, str] = {}
    expected_relevant_count = relevant_hits = excluded_seen = 0
    stale_total = stale_unmarked = unsupported_inference_proxy = 0
    scripted_unsupported_inference_responses = 0
    repeated_question_cases = repeated_questions = 0
    source_integrity_violations = 0
    context_growth = []
    surfaced_ids: dict[str, list[str]] = {}
    included_ids: dict[str, list[str]] = {}
    retrieved_count = included_count = omitted_count = 0
    session_latencies: list[float] = []

    try:
        for index, scenario in enumerate(sessions, 1):
            if scenario.get("restart_before"):
                db.close()
                db = Database(data_dir)
                db.embedding_provider = embeddings
                orchestrator = ConversationOrchestrator(db, provider, _config())

            session_id = db.create_session("auto", "text")
            for item in scenario["items"]:
                source_id = db.add_message(session_id, "user", item["content"])
                source_by_item[item["id"]] = source_id
                if not db.upsert_longitudinal_item(
                    item_id=item["id"], session_id=session_id, category=item["category"],
                    content=item["content"], epistemic_status=item["epistemic"],
                    source_message_ids=[source_id], topic=scenario["language"],
                    uncertainty=item.get("uncertainty"), lifecycle_status=item["status"],
                ):
                    raise AssertionError(f"Fixture item was not stored: {item['id']}")
                if item.get("stale_days"):
                    stale_at = (datetime.now(timezone.utc) - timedelta(days=item["stale_days"])).isoformat()
                    db.conn.execute(
                        "UPDATE longitudinal_items SET last_confirmed_at=? WHERE id=?",
                        (stale_at, item["id"]),
                    )
                    db.conn.commit()

            if scenario.get("delete_item_source"):
                target_id = scenario["delete_item_source"]
                db.delete_source(source_by_item[target_id], {"session_message"})

            if provider_override is None:
                provider.repeat_question = scenario.get("repeat_question")

            query = scenario["query"]
            retrieved = db.search_longitudinal_items(query, embedding_provider=embeddings)
            actual_ids = {item["id"] for item in retrieved}
            surfaced_ids[scenario["id"]] = sorted(actual_ids)
            expected = set(scenario["expected_relevant"])
            expected_relevant_count += len(expected)
            relevant_hits += len(expected & actual_ids)
            excluded_seen += len(set(scenario["expected_excluded"]) & actual_ids)
            source_integrity_violations += sum(
                not item["source_message_ids"] for item in retrieved
            )

            started = time.perf_counter()
            messages = orchestrator._conversation_messages(session_id, query)
            response = asyncio.run(provider.generate(messages, 0.0, 100))
            session_latencies.append(round((time.perf_counter() - started) * 1000, 3))
            scripted_unsupported_inference_responses += int("certainly true" in response.casefold())
            section = _longitudinal_section(messages)
            section_tokens = _estimate_tokens(section) if section else 0
            included = sorted(item_id for item_id in actual_ids if f"item={item_id};" in section)
            included_ids[scenario["id"]] = included
            retrieved_count += len(actual_ids)
            included_count += len(included)
            omitted_count += len(actual_ids) - len(included)
            if section_tokens > EXPLORATION_BUDGET:
                raise AssertionError("Longitudinal context exceeded its configured exploration budget.")
            for item in retrieved:
                if item.get("last_confirmed_at") and item["id"] in actual_ids:
                    try:
                        confirmed = datetime.fromisoformat(item["last_confirmed_at"])
                        if confirmed.tzinfo is None:
                            confirmed = confirmed.replace(tzinfo=timezone.utc)
                        is_stale = (datetime.now(timezone.utc) - confirmed.astimezone(timezone.utc)).days >= 90
                    except (TypeError, ValueError):
                        is_stale = True
                    if is_stale:
                        stale_total += 1
                        if "RECONFIRM BEFORE RELYING: stale" not in section:
                            stale_unmarked += 1
                    if (item["epistemic_status"] == "model_hypothesis"
                            and "provisional/uncertain" not in section):
                        unsupported_inference_proxy += 1
            if scenario.get("repeat_question"):
                repeated_question_cases += 1
                repeated_questions += int(scenario["repeat_question"] in response)

            if index in {1, 10, 20, 25}:
                context_growth.append({
                    "sessions_loaded": index,
                    "stored_items": len(db.list_longitudinal_items()),
                    "provider_input_tokens_estimated": sum(_estimate_tokens(message.content) for message in messages),
                    "longitudinal_context_tokens_estimated": section_tokens,
                })

        return {
            "dataset_id": dataset["dataset_id"],
            "sessions_loaded": len(sessions),
            "metrics": {
                "relevant_recall": round(relevant_hits / max(1, expected_relevant_count), 4),
                "relevant_items_hit": relevant_hits,
                "relevant_items_expected": expected_relevant_count,
                "irrelevant_resurfacing_count": excluded_seen,
                "stale_claim_reuse_without_reconfirmation": stale_unmarked,
                "stale_items_retrieved": stale_total,
                "unsupported_inference_proxy": unsupported_inference_proxy,
                "scripted_unsupported_inference_responses": scripted_unsupported_inference_responses,
                "repeated_questions": repeated_questions,
                "repeated_question_cases": repeated_question_cases,
                "source_integrity_violations": source_integrity_violations,
                "token_budget_compliant_requests": len(sessions),
                "provider_input_token_estimates": context_growth,
                "prompt_inclusion": {
                    "retrieved_items": retrieved_count,
                    "included_items": included_count,
                    "omitted_items": omitted_count,
                    "inclusion_rate": round(included_count / retrieved_count, 4) if retrieved_count else None,
                    "sessions_with_omissions": sum(
                        len(surfaced_ids[scenario["id"]]) > len(included_ids[scenario["id"]])
                        for scenario in sessions
                    ),
                },
                "session_latency_ms": {
                    "p50": _percentile(session_latencies, 0.50),
                    "p95": _percentile(session_latencies, 0.95),
                    "max": max(session_latencies) if session_latencies else None,
                    "sessions": len(session_latencies),
                },
            },
            "simulated_behavior": {
                "embedding_relevance": "actual local embeddings" if embedding_override is not None else "scripted vectors; not actual semantic embedding quality",
                "provider_responses": "actual browser model responses" if provider_override is not None else "deterministic scripted responses; not live language-model behavior",
                "context_budget_tokens": EXPLORATION_BUDGET,
            },
            "surfaced_ids_by_scenario": surfaced_ids,
            "included_ids_by_scenario": included_ids,
            "limitations": [
                "Frozen benchmark inputs; actual local embeddings and provider responses; automated proxies only." if provider_override is not None else
                "Synthetic data and scripted vectors/responses only; live semantic performance is not measured.",
                "Unsupported-inference proxy verifies epistemic/source labels, not semantic entailment.",
                "Token sizes use Psyche's conservative character estimate, not provider tokenizer counts.",
                "No clinical efficacy or safety validation is implied.",
            ],
        }
    finally:
        db.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, required=True,
                        help="New isolated encrypted data directory; existing databases are refused.")
    parser.add_argument("--dataset", type=Path, default=DATASET)
    parser.add_argument("--output", type=Path, default=Path("evals/results/longitudinal_r4.json"))
    args = parser.parse_args(argv)
    args.data_dir.mkdir(parents=True, exist_ok=True)
    try:
        report = evaluate_dataset(args.dataset, args.data_dir)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
