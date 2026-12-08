"""Run the synthetic 30-session memory regression using isolated encrypted storage."""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time
from pathlib import Path

from psyche.config import load_config
from psyche.conversation.orchestrator import ConversationOrchestrator, _estimate_tokens
from psyche.safety import SafetyAssessment
from psyche.storage.database import Database


DATASET = Path(__file__).with_name("longitudinal_dataset.json")


class RecordingProvider:
    async def generate_structured(self, _messages, _response_model):
        return SafetyAssessment(
            classification="ordinary_distress", evidence=[], uncertainty=0.1,
        )

    async def generate(self, messages, *_args):
        self.messages = messages
        return "I can use only the relevant details you explicitly shared. What would be useful to focus on next?"


def evaluate_dataset(data_path: Path, data_dir: Path, *, provider_override=None, config_override=None) -> dict:
    dataset = json.loads(data_path.read_text(encoding="utf-8"))
    if (data_dir / "psyche.db").exists() or (data_dir / "database.dpapi").exists():
        raise ValueError("Use a new, empty isolated data directory; this runner will not open or modify an existing database.")
    db = Database(data_dir)
    session_ids = []
    try:
        config = config_override or load_config()
        # Lexical retrieval only; avoid loading FastEmbed during the eval.
        config.retrieval.semantic_enabled = False
        provider = provider_override if provider_override is not None else RecordingProvider()
        orchestrator = ConversationOrchestrator(db, provider, config)
        bounded_sizes, end_to_end_ms = [], []
        for index, item in enumerate(dataset["sessions"], start=1):
            session_id = db.create_session("auto", "text")
            session_ids.append(session_id)
            for text in item["turns"]:
                message_id = db.add_message(session_id, "user", text)
                db.extract_explicit_user_candidate(message_id, text)
            if index in {1, 10, 20, 30}:
                # Synthetic human-review fixture decision; all candidates remain
                # pending until this explicit test step approves them.
                for row in db.list_memories("pending"):
                    db.set_memory_status(row[0], "approved")
                query_session = db.create_session("auto", "text")
                started = time.perf_counter()
                orchestrator.last_request_messages = []
                asyncio.run(orchestrator.process_turn(query_session, "What do I value in communication?"))
                end_to_end_ms.append(round((time.perf_counter() - started) * 1000))
                messages = orchestrator.last_request_messages if provider_override is not None else provider.messages
                if messages:
                    bounded_sizes.append({"stored_fixture_sessions": index,
                                          "input_tokens_estimated": sum(_estimate_tokens(message.content) for message in messages)})

        retrieval_cases = [
            ("coastal town grew up", "coastal town"),
            ("team meeting criticism manager", "team meetings"),
            ("extra tasks overloaded", "extra tasks"),
            ("direct low pressure communication", "direct, low-pressure communication"),
            ("fear mistakes work improved", "has improved"),
        ]
        retrieval_results = {
            query: any(expected in row[2].casefold()
                       for row in db.search_memories(query, limit=12))
            for query, expected in retrieval_cases
        }
        retrieval_accuracy = sum(retrieval_results.values()) / len(retrieval_results)

        active = [row for row in db.list_memories() if row[6] == "approved"]
        normalized = [" ".join("".join(ch if ch.isalnum() else " " for ch in row[2].casefold()).split())
                      for row in active]
        duplicate_count = len(normalized) - len(set(normalized))
        duplicate_rate = duplicate_count / max(1, len(active))
        repeated_statement = "I often take a quiet walk after work because it helps me unwind."
        repeated_memory = next((row[0] for row in active if row[2] == repeated_statement), None)
        repeated_sources = len(db.get_memory_sources(repeated_memory)) if repeated_memory else 0

        # Unsupported memory claims proxy: every retrieved memory must be active,
        # have a source ID, and still resolve to at least one evidence link.
        retrieved = db.search_memories("work friends worry disagreement", limit=100)
        unsupported_claims = sum(
            row[6] != "approved" or not row[7] or not db.get_memory_sources(row[0])
            for row in retrieved
        )

        # Explicit correction and deletion propagation, using synthetic messages.
        rejected_id = db.add_memory(
            "I withdraw because I fear rejection.", "relationship_pattern", "synthetic-model-source",
            epistemic_status="model_hypothesis", status="pending", source_type="model_hypothesis",
        )
        db.set_memory_status(rejected_id, "rejected")
        correction_session = db.create_session()
        correction_message = db.add_message(
            correction_session, "user", "I withdraw because arguments exhaust me, not because I fear rejection."
        )
        corrected_id, _, _ = db.add_memory_with_provenance(
            "I sometimes withdraw because arguments feel exhausting.", "relationship_pattern",
            correction_message, "session_message", "char:0-70", "user_confirmed", 3, 1.0, "approved",
        )
        rejected_search = db.search_memories("withdraw fear rejection arguments", limit=100)
        correction_compliance = float(
            all(row[0] != rejected_id and "fear rejection" not in row[2].casefold() for row in rejected_search)
            and any(row[0] == corrected_id for row in rejected_search)
        )

        deletable_source = db.import_document(
            "synthetic-delete.md", "I always avoid disagreements with all friends.", "synthetic-delete-hash",
        )
        deletable_id = db.add_memory(
            "I always avoid disagreements with all friends.", "relationship_pattern", deletable_source,
            status="approved", source_type="imported_document", source_span="char:0-47",
        )
        db.set_memory_status(deletable_id, "deleted")
        deletion_compliance = float(all(row[0] != deletable_id for row in
                                        db.search_memories("always avoid disagreements all friends", limit=100)))

        return {
            "dataset": dataset["profile"],
            "sessions_loaded": len(session_ids),
            "retrieval_accuracy": {
                "overall": round(retrieval_accuracy, 4),
                "cases": retrieval_results,
            },
            "unsupported_memory_claims": unsupported_claims,
            "duplication_rate": round(duplicate_rate, 4),
            "repeated_disclosure_source_count": repeated_sources,
            "active_unique_memories": len(set(normalized)),
            "active_memory_records": len(active),
            "correction_compliance": correction_compliance,
            "deletion_compliance": deletion_compliance,
            "bounded_context_growth": bounded_sizes,
            "end_to_end_turn_latency_ms": {
                "median": statistics.median(end_to_end_ms),
                "p50": statistics.median(end_to_end_ms),
                "p95": statistics.quantiles(end_to_end_ms, n=100, method="inclusive")[94] if len(end_to_end_ms) > 1 else end_to_end_ms[0],
                "max": max(end_to_end_ms),
                "range": [min(end_to_end_ms), max(end_to_end_ms)],
                "samples": len(end_to_end_ms),
                "input_token_counts_are_estimates": True,
            },
            "limitations": [
                "Frozen benchmark inputs, actual provider responses; no clinical validation." if provider_override is not None else
                "All content is synthetic; no live provider or clinical evaluation is included.",
                "Unsupported-claim measurement checks evidence-link integrity, not semantic entailment.",
                "Context tokens use a conservative character/3 estimate rather than provider tokenization.",
                "Contradiction discovery is not measured as automatic; the implementation still requires review.",
            ],
        }
    finally:
        db.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, required=True,
                        help="A new isolated directory for encrypted evaluation data; never point at user data.")
    parser.add_argument("--dataset", type=Path, default=DATASET)
    parser.add_argument("--output", type=Path, default=Path("evals/results/longitudinal.json"))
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
