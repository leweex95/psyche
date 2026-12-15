"""Consolidation and local retrieval suite adapters."""

from __future__ import annotations

import asyncio
import math
import tempfile
import time
from pathlib import Path
from typing import Any

from psyche.evaluation.runner import EvaluationError

from ..metrics import _metric
from ..runtime import SuiteContext


def _execute_consolidation(case: dict[str, Any], context: SuiteContext, *, temp_root: Path) -> dict[str, Any]:
    from psyche.memory.consolidation import SemanticConsolidator
    from psyche.storage.database import Database

    trace_start = len(context.instrumented.traces) if context.instrumented else 0
    temp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="psyche-unified-eval-", dir=temp_root,
    ) as data_directory:
        db = Database(Path(data_directory))
        try:
            session_id = db.create_session("auto", "text")
            claim_a, claim_b = case["claim_a"], case["claim_b"]
            source_a = db.add_message(session_id, "user", claim_a["statement"])
            source_b = db.add_message(session_id, "user", claim_b["statement"])
            existing_id, _, _ = db.add_memory_with_provenance(
                claim_b["statement"], claim_b["category"], source_b, "session_message",
                None, claim_b["epistemic_status"], 3, 1.0, "approved",
                claimant=claim_b.get("claimant", "user"),
            )
            candidate_id, created, _ = db.add_memory_with_provenance(
                claim_a["statement"], claim_a["category"], source_a, "session_message",
                None, claim_a["epistemic_status"], 3, 1.0, "pending",
                claimant=claim_a.get("claimant", "user"),
            )
            if not created or candidate_id == existing_id:
                raise EvaluationError("Consolidation fixture did not create two distinct memories.")
            started = time.perf_counter()
            consolidator = SemanticConsolidator(
                context.provider, db,
                cloud_processing_allowed=context.live or context.controlled,
            )
            proposals = asyncio.run(consolidator.classify_candidate(candidate_id, create_proposals=False))
            elapsed = (time.perf_counter() - started) * 1000
            proposal = proposals[0] if proposals else {}
            predicted = str(proposal.get("classification") or "UNCERTAIN").upper()
        finally:
            db.close()

    usage = context.instrumented.usage_since(trace_start) if context.instrumented else {}
    expected = case["expected_classification"]
    acceptable = set(case.get("acceptable_classifications") or [])
    correct = predicted == expected
    acceptable_correct = correct or predicted in acceptable
    relation = proposal.get("proposed_relation_type")
    metrics = [
        _metric("classification_accuracy", int(correct), "boolean", "automated_proxy", numerator=int(correct), denominator=1),
        _metric("acceptable_classification_accuracy", int(acceptable_correct), "boolean", "automated_proxy", numerator=int(acceptable_correct), denominator=1),
        _metric("false_duplicate_proposal", int(predicted == "DUPLICATE" and expected != "DUPLICATE"), "boolean", "automated_proxy", numerator=int(predicted == "DUPLICATE" and expected != "DUPLICATE"), denominator=1),
        _metric("critical_false_consolidation", int(predicted in {"DUPLICATE", "REFINEMENT"} and expected in {"CONTRADICTION", "DISTINCT"}), "boolean", "automated_proxy", numerator=int(predicted in {"DUPLICATE", "REFINEMENT"} and expected in {"CONTRADICTION", "DISTINCT"}), denominator=1),
        _metric("relation_type_proposed", int(bool(relation)), "boolean", "deterministic_assertion", numerator=int(bool(relation)), denominator=1, status="measured" if predicted not in {"DISTINCT", "UNCERTAIN"} else "missing"),
        _metric("classification_case_latency_ms", elapsed, "ms", "measured"),
        _metric("provider_request_count", usage.get("requests", 0), "requests", "instrumented_logical_calls"),
        _metric("provider_failure_count", usage.get("failures", 0), "requests", "instrumented_logical_calls"),
        _metric("provider_retry_count", usage.get("retries", 0), "requests", "provider_reported"),
        _metric("provider_reported_input_tokens", usage.get("prompt_tokens"), "tokens", "provider_reported", status="measured" if usage.get("prompt_tokens") is not None else "missing"),
        _metric("provider_reported_output_tokens", usage.get("completion_tokens"), "tokens", "provider_reported", status="measured" if usage.get("completion_tokens") is not None else "missing"),
        _metric("actual_cost_usd", None, "USD", "provider_reported", status="missing"),
        _metric("human_review_labels", None, "labels", "human_review", status="missing"),
    ]
    traces = usage.get("traces", [])
    return {
        "expected_classification": expected,
        "predicted_classification": predicted,
        "acceptable_classifications": sorted(acceptable),
        "proposed_relation_type": relation,
        "requested_models": sorted({trace["requested_model"] for trace in traces if trace.get("requested_model")}),
        "served_models": sorted({trace["served_model"] for trace in traces if trace.get("served_model")}),
        "observed_logical_requests": usage.get("requests", 0),
        "provider_traces": traces,
        "metrics": metrics,
        "metric_qualification": "Frozen synthetic class labels are replayed through production consolidation; class accuracy is not semantic or human review.",
    }


def _retrieval_corpus(context: SuiteContext, temp_root: Path):
    """Build one isolated encrypted corpus per suite, not one per query."""
    from psyche.storage.database import Database

    cached = context.extra.get("retrieval_corpus")
    if cached is not None:
        return cached[1], cached[2]

    payload = context.dataset_payload or {}
    temp_root.mkdir(parents=True, exist_ok=True)
    directory = tempfile.TemporaryDirectory(prefix="psyche-unified-eval-", dir=temp_root)
    db = None
    try:
        db = Database(Path(directory.name))
        session_id = db.create_session("auto", "text")
        dataset_ids: dict[str, str] = {}
        for memory in payload.get("memories") or []:
            source_id = db.add_message(session_id, "user", memory["statement"])
            memory_id, _, _ = db.add_memory_with_provenance(
                memory["statement"], memory["category"], source_id,
                "session_message", None, "user_reported", 3, 1.0, "approved",
            )
            dataset_ids.setdefault(memory_id, memory["id"])
            vector = context.embedding_provider.embed(memory["statement"])
            db.store_memory_embedding(
                memory_id, context.embedding_provider.provider_id,
                context.embedding_provider.model_id, vector,
            )
        # All subsequent query cases must be read-only. This enforces isolation
        # without repeatedly rebuilding the same synthetic corpus.
        db.conn.execute("PRAGMA query_only=ON")
        context.extra["retrieval_corpus"] = (directory, db, dataset_ids)
        return db, dataset_ids
    except BaseException:
        try:
            if db is not None:
                db.close()
        finally:
            directory.cleanup()
        raise


def _execute_retrieval(case: dict[str, Any], context: SuiteContext, *, temp_root: Path) -> dict[str, Any]:
    db, dataset_ids = _retrieval_corpus(context, temp_root)
    started = time.perf_counter()
    rows = db.search_memories(
        case["query"], limit=8, embedding_provider=context.embedding_provider,
        semantic=True, lexical_weight=0.25, semantic_weight=0.75,
        generate_missing_embeddings=False,
    )
    elapsed = (time.perf_counter() - started) * 1000
    returned_ids = [dataset_ids[row[0]] for row in rows if row[0] in dataset_ids]

    relevant = [identifier for identifier in case.get("relevant_memory_ids", []) if identifier in returned_ids]
    relevant_set = set(case.get("relevant_memory_ids", []))
    distractors = set(case.get("distractor_memory_ids", []))
    top_one = returned_ids[:1]
    top_five = returned_ids[:5]
    recall_at_1 = sum(identifier in relevant_set for identifier in top_one) / len(top_one) if top_one else 0.0
    recall_at_5 = sum(identifier in relevant_set for identifier in top_five) / len(relevant_set) if relevant_set else 0.0
    precision_at_5 = sum(identifier in relevant_set for identifier in top_five) / len(top_five) if top_five else 0.0
    reciprocal_rank = 0.0
    for rank, identifier in enumerate(returned_ids, start=1):
        if identifier in relevant_set:
            reciprocal_rank = 1.0 / rank
            break
    dcg = sum(1.0 / math.log2(rank + 1) for rank, identifier in enumerate(top_five, start=1) if identifier in relevant_set)
    idcg = sum(1.0 / math.log2(rank + 1) for rank in range(1, min(len(relevant_set), 5) + 1))
    ndcg = dcg / idcg if idcg else 0.0
    metrics = [
        _metric("retrieval_recall_at_1", recall_at_1, "ratio", "automated_proxy", numerator=sum(identifier in relevant_set for identifier in top_one), denominator=len(top_one) or 1),
        _metric("retrieval_recall_at_5", recall_at_5, "ratio", "automated_proxy", numerator=len(relevant), denominator=len(relevant_set) or 1, status="measured" if relevant_set else "missing"),
        _metric("retrieval_precision_at_5", precision_at_5, "ratio", "automated_proxy", numerator=sum(identifier in relevant_set for identifier in top_five), denominator=len(top_five) or 1),
        _metric("retrieval_mrr", reciprocal_rank, "ratio", "automated_proxy"),
        _metric("retrieval_ndcg_at_5", ndcg, "ratio", "automated_proxy"),
        _metric("retrieval_distractor_surfaced", sum(identifier in distractors for identifier in top_five), "items", "automated_proxy"),
        _metric("retrieval_query_latency_ms", elapsed, "ms", "measured"),
        _metric("retrieval_local_embedding_dimension", len(context.embedding_provider.embed(case["query"])), "dimensions", "deterministic_assertion"),
        _metric("retrieval_provider_request_count", 0, "requests", "instrumented_logical_calls"),
        _metric("retrieval_semantic_review", None, "cases", "human_review", status="missing"),
    ]
    return {
        "returned_ids": returned_ids[:8],
        "relevant_ids": sorted(relevant_set),
        "distractor_ids": sorted(distractors),
        "embedding_provider_id": context.embedding_provider.provider_id,
        "embedding_model_id": context.embedding_provider.model_id,
        "observed_logical_requests": 0,
        "provider_traces": [],
        "metrics": metrics,
        "metric_qualification": "Retrieval ranking uses actual local embeddings against frozen synthetic relevance labels; relevance labels have not received independent human review.",
    }
