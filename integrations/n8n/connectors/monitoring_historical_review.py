"""Native, local-only intake for the explicitly reviewed historical synthetic packet.

The only accepted input is the frozen 4V.R original-revised packet verified
against the owner's supplied synthetic export. No arbitrary artifact selector,
essay, production database, DeepSeek call, or raw text in monitoring history.
The browser's actual served model is unavailable: judgments are provisional.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from evals import independent_memory_review as review
from evals.metrics import _metric

SUITE = "memory-review-4vr"
PHASE = "original-revised"
BATCH_SIZE = 5
BATCH_COUNT = 12
PACKET_SHA256 = "a97ff5a7a26658e5a8dc9db8b19ee5ce443f3f76856c3d8d5da50849ade6930f"
RESULT_SHA256 = "f1016d45ab70b9da553144c97c2c0bdcdcaa6a83a7c967ec52a5c3cb937e286d"
DATASET_SHA256 = "39d4f69c9ba997bcfb2091adbb845810a3e941418512d175e20e8f8f8d3fd2d9"
VERSION = "historical-independent-review-v1"
METRIC_NAMES = {
    "historical_judge_strict_claim_support", "historical_judge_epistemic_preservation",
    "historical_judge_category_accuracy", "historical_judge_valid_only_recall",
    "historical_exact_evidence_validity", "historical_judge_high_defects",
    "historical_judge_critical_defects",
}


def frozen():
    dataset, sha = review.frozen_dataset(PHASE)
    review.require(sha == DATASET_SHA256 and len(dataset["cases"]) == 60, "historical dataset mismatch")
    entry = {"dataset": review.ROOT / "evals/extraction_dataset.json", "evaluator_version": VERSION}
    # Include the exact input packet and scoring implementation in workload identity.
    prompt_hash = review.digest({"rubric": review.JUDGE_RUBRIC, "packet_sha256": PACKET_SHA256,
                                 "scorer": hashlib.sha256(Path(review.__file__).read_bytes()).hexdigest(),
                                 "adapter": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()})
    return entry, list(range(BATCH_COUNT)), sha, prompt_hash


def provenance():
    return {"packet_sha256": PACKET_SHA256, "result_sha256": RESULT_SHA256,
            "extraction_prompt_version": "extraction-v8.2", "extraction_reported_model": "deepseek-flash",
            "judge_served_model": None, "reference_review_status": "unreviewed",
            "synthetic_cases": 60, "historical_candidates": 95, "reference_concepts": 79,
            "current_production_acceptance": False}


def local_result_path():
    value = os.environ.get("LOCALAPPDATA")
    review.require(bool(value) and Path(value).is_absolute(), "historical Windows account unavailable")
    path = Path(value) / "PsycheEval/4vr/runs/20261128T231700Z/original_revised_result.json"
    review.require(path.is_file() and not path.is_symlink() and path.stat().st_size <= 16_000_000,
                   "historical encrypted synthetic artifact unavailable")
    return path


def load_local_packet():
    from evals.essay_annotation import read_encrypted_json

    dataset, dataset_hash = review.frozen_dataset(PHASE)
    phase_result = read_encrypted_json(local_result_path())
    review.require(phase_result.get("phase") == PHASE, "historical phase mismatch")
    packet = review.prepare_packet(dataset, phase_result, dataset_hash)
    review.require(packet["packet_sha256"] == PACKET_SHA256
                   and packet["result_sha256"] == RESULT_SHA256
                   and packet["dataset_sha256"] == DATASET_SHA256,
                   "historical input not the reviewed frozen synthetic packet")
    return packet


def _unique_json(pairs):
    result = {}
    for key, value in pairs:
        review.require(key not in result, "duplicate response field")
        result[key] = value
    return result


def validated_batch(packet, index, reply):
    requests = review.judge_requests(packet, BATCH_SIZE)
    review.require(type(index) is int and 0 <= index < len(requests["batches"]), "invalid batch index")
    request = requests["batches"][index]
    value = reply.strip()
    if value.startswith("```json\n") and value.endswith("\n```"):
        value = value[8:-4].strip()
    response = json.loads(value, object_pairs_hook=_unique_json)
    review.require(isinstance(response, dict) and set(response) == {"batch_sha256", "cases"}
                   and response["batch_sha256"] == request["batch_sha256"], "judge batch mismatch")
    cases = packet["cases"][index * BATCH_SIZE:(index + 1) * BATCH_SIZE]
    review.validate_case_verdicts(cases, response["cases"])
    review.require(all(row["references_reviewed"] is False for row in response["cases"]),
                   "model cannot attest human review")
    metrics, high, critical = review.score_case_verdicts(cases, response["cases"])
    names = {
        "strict_claim_support": "historical_judge_strict_claim_support",
        "epistemic_preservation": "historical_judge_epistemic_preservation",
        "category_accuracy": "historical_judge_category_accuracy",
        "valid_only_recall": "historical_judge_valid_only_recall",
        "evidence_validity": "historical_exact_evidence_validity",
    }
    projected = [_metric(names[key], m["value"], "ratio",
                         "deterministic_assertion" if key == "evidence_validity" else "model_judgment",
                         numerator=m["numerator"], denominator=m["denominator"])
                 for key, m in metrics.items()]
    projected.extend([
        _metric("historical_judge_high_defects", high, "claims", "model_judgment"),
        _metric("historical_judge_critical_defects", critical, "claims", "model_judgment"),
        _metric("semantic_claim_support", None, "ratio", "human_review", status="missing"),
    ])
    return response, projected


def persist_verdict(path, index, response):
    from evals.essay_annotation import write_encrypted_json

    directory = path / "judgments"
    target = directory / f"{index:04}.json"
    temporary = target.with_suffix(".json.tmp")
    review.require(directory.is_dir() and not directory.is_symlink()
                   and directory.resolve().parent == path.resolve()
                   and not target.exists() and not target.is_symlink()
                   and not temporary.exists() and not temporary.is_symlink(),
                   "historical verdict destination unavailable")
    write_encrypted_json(target, {"historical_review": provenance(), "response": response},
                         "Psyche historical synthetic judge verdict")


def evaluate_batch(path, index, config, counted_ask):
    packet = load_local_packet()
    request = review.judge_requests(packet, BATCH_SIZE)["batches"][index]
    settings = config.llm.textgenhub
    reply = counted_ask(request["prompt"], timeout=100, session=settings.session,
                        typing_speed=settings.typing_speed, max_trials=1)
    response, metrics = validated_batch(packet, index, reply)
    persist_verdict(path, index, response)
    return metrics
