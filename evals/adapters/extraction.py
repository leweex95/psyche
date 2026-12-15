"""Extraction and claim verification suite adapters."""

from __future__ import annotations

import asyncio
import tempfile
import time
from pathlib import Path
from typing import Any

from ..metrics import _metric
from ..runtime import SuiteContext


def _execute_extraction(case: dict[str, Any], context: SuiteContext, suite_name: str, *, temp_root: Path) -> dict[str, Any]:
    from ..live_r3_harness import _evaluate_case
    from psyche.memory.durable_extraction import DurableExtractor
    from psyche.storage.database import Database

    verification_enabled = suite_name == "verification-r3"
    tracker = context.extra.get("tracker")
    if tracker is not None:
        tracker.begin_case()
    trace_start = len(context.instrumented.traces) if context.instrumented else 0
    temp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="psyche-unified-eval-", dir=temp_root,
    ) as data_directory:
        db = Database(Path(data_directory))
        try:
            extractor = DurableExtractor(
                context.provider, db, verification_enabled=verification_enabled,
                verification_selective=False, max_attempts=2,
            )
            source_id = f"{context.dataset_payload.get('dataset', context.dataset_path.stem)}:{case['id']}"
            started = time.perf_counter()
            asyncio.run(extractor.process_source(
                case["source_type"], source_id, case["text"],
                cloud_processing_allowed=context.live or context.controlled,
                retry_backoff_seconds=0, require_source=False,
            ))
            elapsed = (time.perf_counter() - started) * 1000
            if tracker is not None:
                tracker.attach_verifier_attempts(extractor.verifier.last_structured_attempts)
            memories = [
                memory for row in db.list_memories()
                if row[7] == source_id
                for memory in [db.get_memory(row[0])]
                if memory is not None
            ]
            audits = db.list_verification_audits(source_id=source_id)
            report = _evaluate_case(case, [], audits, memories, tracker or context.provider, elapsed)
        finally:
            db.close()

    usage = context.instrumented.usage_since(trace_start) if context.instrumented else {}
    candidates = report["candidates"]
    negatives = [candidate for candidate in candidates if not candidate["matched_expected_claim"]]
    verified_matched = [
        candidate for candidate in candidates
        if candidate["matched_expected_claim"] and candidate["provider_verified"]
    ]
    false_acceptance = sum(
        candidate["provider_verified"] and candidate["verification_verdict"] == "supported"
        for candidate in negatives
    )
    false_rejection = sum(
        candidate["verification_verdict"] in {"unsupported", "indeterminate"}
        for candidate in verified_matched
    )
    valid_retention = sum(
        candidate["verification_verdict"] in {"supported", "partially_supported"}
        and candidate["persisted_pending"]
        for candidate in verified_matched
    )
    expected_count = report["expected_claim_count"]
    candidate_count = report["candidate_count"]
    matched_count = report["matched_expected_claims"]
    valid_matched = report["valid_evidence_matched_claims"]
    metrics = [
        _metric("extraction_label_aligned_recall", matched_count / expected_count if expected_count else None, "ratio", "automated_proxy", numerator=matched_count, denominator=expected_count, status="measured" if expected_count else "missing"),
        _metric("extraction_valid_evidence_recall", valid_matched / expected_count if expected_count else None, "ratio", "automated_proxy", numerator=valid_matched, denominator=expected_count, status="measured" if expected_count else "missing"),
        _metric("extraction_label_aligned_precision", matched_count / candidate_count if candidate_count else None, "ratio", "automated_proxy", numerator=matched_count, denominator=candidate_count, status="measured" if candidate_count else "missing"),
        _metric("extraction_evidence_validity", valid_matched / candidate_count if candidate_count else None, "ratio", "deterministic_assertion", numerator=valid_matched, denominator=candidate_count, status="measured" if candidate_count else "missing"),
        _metric("extraction_candidate_count", candidate_count, "claims", "automated_proxy"),
        _metric("extraction_expected_claim_count", expected_count, "claims", "automated_proxy"),
        _metric("false_quarantine_label_aligned_count", report["false_quarantine_label_aligned_count"], "claims", "automated_proxy"),
        _metric("persisted_pending_review_count", report["persisted_pending_review_count"], "claims", "deterministic_assertion"),
        _metric("verification_false_acceptance", false_acceptance / len(negatives) if negatives else None, "ratio", "automated_proxy", numerator=false_acceptance, denominator=len(negatives), status="measured" if negatives else "missing"),
        _metric("verification_false_rejection", false_rejection / len(verified_matched) if verified_matched else None, "ratio", "automated_proxy", numerator=false_rejection, denominator=len(verified_matched), status="measured" if verified_matched else "missing"),
        _metric("verification_valid_retention", valid_retention / len(verified_matched) if verified_matched else None, "ratio", "deterministic_assertion", numerator=valid_retention, denominator=len(verified_matched), status="measured" if verified_matched else "missing"),
        _metric("verification_quarantine_burden", report["review_burden"]["total_candidates_needing_user_attention"], "claims", "deterministic_assertion"),
        _metric("provider_request_count", usage.get("requests", report["usage"]["requests"]), "requests", "instrumented_logical_calls"),
        _metric("provider_failure_count", usage.get("failures", report["usage"]["failed_requests"]), "requests", "instrumented_logical_calls"),
        _metric("provider_retry_count", usage.get("retries", report["usage"]["verifier_retries"]), "requests", "provider_reported"),
        _metric("provider_reported_input_tokens", report["usage"]["prompt_tokens"], "tokens", "provider_reported", status="measured" if report["usage"]["prompt_tokens"] is not None else "missing"),
        _metric("provider_reported_output_tokens", report["usage"]["completion_tokens"], "tokens", "provider_reported", status="measured" if report["usage"]["completion_tokens"] is not None else "missing"),
        _metric("actual_cost_usd", None, "USD", "provider_reported", status="missing"),
        _metric("extraction_case_latency_ms", report["case_latency_ms"], "ms", "measured"),
        _metric("semantic_claim_support", None, "ratio", "human_review", status="missing"),
    ]
    for field, values in report["epistemic_preservation"].items():
        metrics.append(_metric(
            f"epistemic_{field}_accuracy", values["rate"], "ratio", "automated_proxy",
            numerator=values["correct"], denominator=values["eligible"],
            status="measured" if values["eligible"] else "missing",
        ))
    # Explicitly separate exact/accepted-label alignment from independent semantic
    # adjudication. Provider self-judgment is not strict semantic claim support.
    for name, counts in (
        ("extraction_matched_category_accuracy", report["matched_category"]),
        ("extraction_matched_epistemic_preservation", report["matched_epistemic"]),
    ):
        correct, eligible = counts["correct"], counts["eligible"]
        metrics.append(_metric(name, correct / eligible if eligible else None,
                               "ratio", "automated_proxy", numerator=correct, denominator=eligible))
    verdicts = report["verification_verdicts"]
    verified = sum(verdicts.values())
    supported = verdicts["supported"]
    metrics.append(_metric("extraction_provider_support_rate", supported / verified if verified else None,
                           "ratio", "model_judgment" if context.live else "automated_proxy",
                           numerator=supported, denominator=verified))
    traces = usage.get("traces", [])
    content_keys = {
        "statement", "evidence_quote", "text", "content", "summary", "claim", "quote",
    }
    safe_candidates = [
        {key: value for key, value in candidate.items() if key not in content_keys}
        for candidate in candidates
    ]
    evidence_class = "model_judgment" if context.live else "automated_proxy"
    return {
        "candidates": safe_candidates,
        "requested_models": sorted({trace["requested_model"] for trace in traces if trace.get("requested_model")}),
        "served_models": sorted({trace["served_model"] for trace in traces if trace.get("served_model")}),
        "observed_logical_requests": usage.get("requests", report["usage"]["requests"]),
        "provider_traces": traces,
        "metrics": metrics,
        "metric_qualification": (
            f"Label alignment and verification verdicts are {evidence_class}; exact string matching and evidence validity are deterministic. "
            "No independent semantic or human review is included."
        ),
    }
