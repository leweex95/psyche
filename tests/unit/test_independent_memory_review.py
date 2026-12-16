"""Offline review contract: fixture judgments are not semantic acceptance."""
import hashlib
from copy import deepcopy

import pytest

from evals.independent_memory_review import (
    assemble_model_review, calibrate, frozen_dataset, judge_requests, prepare_packet, score,
)


def sample():
    source = "I wonder if my colleague is annoyed."
    dataset = {"cases": [
        {"id": "a", "language": "en", "text": source, "expected_memories": [
            {"category": "interpretation", "statement": source, "evidence_quote": source},
        ]},
        {"id": "b", "language": "en", "text": "The weather is fine.", "expected_memories": []},
    ]}
    candidates = [
        {"statement": source, "category": "interpretation", "evidence_quote": source,
         "source_span": f"char:0-{len(source)}", "status": "pending"},
        {"statement": "My colleague is annoyed.", "category": "belief", "evidence_quote": source,
         "source_span": f"char:0-{len(source)}", "status": "pending"},
    ]
    predictions = {"a": candidates, "b": []}
    phase = {"phase": "original-revised", "prompt_version": "extraction-v8.2",
             "status": "completed", "case_count": 2, "predictions": predictions,
             "results": [
                 {"case_id": case["id"], "source_sha256": hashlib.sha256(case["text"].encode()).hexdigest(),
                  "prompt_version": "extraction-v8.2", "job_status": "completed",
                  "provider_usage": {"calls": 1, "failed_calls": 0, "structured_validation_failures": 0,
                                     "requested_models": ["deepseek-chat"], "served_models": ["deepseek-flash"]},
                  "audit": {"secret_leaks": 0, "system_prompt_leaks": 0, "approved_count": 0,
                            "candidate_count": len(predictions[case["id"]]),
                            "predictions": predictions[case["id"]]}}
                 for case in dataset["cases"]]}
    return dataset, phase


def review_for(packet, kind="human"):
    reviewer = {"kind": kind, "identity": "synthetic-test-reviewer"}
    if kind == "model":
        reviewer.update(served_model="synthetic-judge", prompt_sha256="a" * 64)
    return {"packet_sha256": packet["packet_sha256"], "reviewer": reviewer, "cases": [
        {"case_id": "a", "references_reviewed": kind == "human", "claims": [
            {"candidate_id": "a:0", "support": "strict", "epistemic_preserved": True,
             "reference_indices": [0], "severity": "none"},
            {"candidate_id": "a:1", "support": "unsupported", "epistemic_preserved": False,
             "reference_indices": [], "severity": "high"},
        ]},
        {"case_id": "b", "references_reviewed": kind == "human", "claims": []},
    ]}


def packet_for_sample():
    dataset, phase = sample()
    return prepare_packet(dataset, phase, "fixture-hash")


@pytest.mark.parametrize("phase,expected", [("original-revised", 60), ("heldout-revised", 30)])
def test_frozen_existing_datasets(phase, expected):
    dataset, sha = frozen_dataset(phase)
    assert len(dataset["cases"]) == expected
    assert len(sha) == 64


def test_exact_provenance_does_not_certify_semantic_support():
    packet = packet_for_sample()
    report = score(packet, review_for(packet))
    assert report["metrics"]["evidence_validity"]["value"] == 1
    assert report["metrics"]["strict_claim_support"]["value"] == .5
    assert report["metrics"]["epistemic_preservation"]["value"] == .5
    assert report["metrics"]["valid_only_recall"]["value"] == 1
    assert report["high_defects"] == 1
    assert not report["numerical_gate_pass"]
    assert not report["current_production_acceptance"]


def test_calibration_false_acceptance_and_review_provenance():
    packet = packet_for_sample()
    human = review_for(packet)
    model = review_for(packet, "model")
    model["cases"][0]["claims"][1]["support"] = "strict"
    model["cases"][0]["claims"][1]["epistemic_preserved"] = True
    result = calibrate(packet, human, model)
    assert result["support_agreement"]["value"] == .5
    assert result["epistemic_agreement"]["value"] == .5
    assert result["false_strict_acceptance"] == {"numerator": 1, "denominator": 1, "value": 1.0}
    assert result["high_risk_false_strict_acceptance"]["value"] == 1.0
    assert score(packet, model)["independent_review_required"]
    assert score(packet, model)["evidence_class"] == "model_judgment"


@pytest.mark.parametrize("change", ["missing-case", "missing-claim", "duplicate-claim", "bad-index",
                                    "same-model", "unknown-model", "packet-mismatch", "malformed-boolean"])
def test_review_integrity_fail_closed(change):
    packet = packet_for_sample()
    review = review_for(packet, "model")
    if change == "missing-case":
        review["cases"].pop()
    elif change == "missing-claim":
        review["cases"][0]["claims"].pop()
    elif change == "duplicate-claim":
        review["cases"][0]["claims"].append(deepcopy(review["cases"][0]["claims"][0]))
    elif change == "bad-index":
        review["cases"][0]["claims"][0]["reference_indices"] = [5]
    elif change == "same-model":
        review["reviewer"]["served_model"] = "deepseek-flash"
    elif change == "unknown-model":
        review["reviewer"]["served_model"] = "unknown"
    elif change == "packet-mismatch":
        review["packet_sha256"] = "bad"
    elif change == "malformed-boolean":
        review["cases"][0]["claims"][0]["epistemic_preserved"] = "true"
    with pytest.raises(ValueError):
        score(packet, review)


@pytest.mark.parametrize("change", ["source", "missing-case", "leak", "unknown-model", "prediction-count"])
def test_historical_packet_integrity_fail_closed(change):
    dataset, phase = sample()
    if change == "source":
        dataset["cases"][0]["text"] = "changed"
    elif change == "missing-case":
        phase["results"].pop()
    elif change == "leak":
        phase["results"][0]["audit"]["secret_leaks"] = 1
    elif change == "unknown-model":
        phase["results"][0]["provider_usage"]["served_models"] = []
    elif change == "prediction-count":
        phase["results"][0]["audit"]["candidate_count"] = 1
    with pytest.raises(ValueError):
        prepare_packet(dataset, phase, "fixture-hash")


def test_tamper_and_unreviewed_references_rejected():
    packet = packet_for_sample()
    human = review_for(packet)
    model = review_for(packet, "model")
    human["cases"][0]["references_reviewed"] = False
    with pytest.raises(ValueError, match="reference adjudication"):
        calibrate(packet, human, model)
    packet["cases"][0]["source"] = "changed"
    with pytest.raises(ValueError, match="packet integrity"):
        score(packet, model)


def test_reference_recall_cannot_double_count():
    packet = packet_for_sample()
    model = review_for(packet, "model")
    model["cases"][0]["claims"][1].update(
        support="strict", epistemic_preserved=True, reference_indices=[0], severity="none",
    )
    report = score(packet, model)
    assert report["metrics"]["valid_only_recall"]["numerator"] == 1
    assert report["metrics"]["category_accuracy"]["numerator"] == 1
    assert report["numerical_gate_pass"]
    assert report["independent_review_required"]
    assert not report["current_production_acceptance"]


def test_blind_batch_requests_and_out_of_order_response_assembly():
    packet = packet_for_sample()
    requests = judge_requests(packet, batch_size=1)
    assert len(requests["batches"]) == 2
    assert all("deepseek-flash" not in row["prompt"] for row in requests["batches"])
    assert all("original-revised" not in row["prompt"] for row in requests["batches"])
    assert all("evidence_valid" not in row["prompt"] for row in requests["batches"])
    model = review_for(packet, "model")
    responses = [{"batch_sha256": batch["batch_sha256"], "cases": [case]}
                 for batch, case in zip(requests["batches"], model["cases"])]
    result = assemble_model_review(packet, list(reversed(responses)), "fixture-reviewer",
                                   "separate-fixture-model", batch_size=1)
    assert result["reviewer"]["prompt_sha256"] == requests["prompt_sha256"]
    assert score(packet, result)["metrics"]["strict_claim_support"]["value"] == .5
    with pytest.raises(ValueError, match="missing or extra judge batches"):
        assemble_model_review(packet, responses[:1], "fixture-reviewer",
                              "separate-fixture-model", batch_size=1)
    responses[0]["cases"], responses[1]["cases"] = responses[1]["cases"], responses[0]["cases"]
    with pytest.raises(ValueError, match="case inventory"):
        assemble_model_review(packet, responses, "fixture-reviewer",
                              "separate-fixture-model", batch_size=1)


def test_self_attestation_never_verifies_independent_human_review():
    packet = packet_for_sample()
    report = score(packet, review_for(packet))
    assert report["references_reviewed"]
    assert report["independent_review_required"]
    assert not report["reviewer_independence_verified"]


def test_human_disagreements_are_complete_and_do_not_resolve_automatically():
    from evals.independent_memory_review import human_disagreements

    packet = packet_for_sample()
    first = review_for(packet)
    second = deepcopy(first)
    with pytest.raises(ValueError, match="distinct reviewer"):
        human_disagreements(packet, first, second)
    second["reviewer"]["identity"] = "another-fixture-reviewer"
    second["cases"][0]["claims"][1]["support"] = "strict"
    report = human_disagreements(packet, first, second)
    assert report["case_denominator"] == 2
    assert report["claim_denominator"] == 2
    assert report["agreement"]["value"] == .5
    assert report["disagreements"] == [{"case_id": "a", "candidate_id": "a:1", "fields": ["support"]}]
    assert not report["reviewer_independence_verified"]
    assert not report["current_production_acceptance"]
    second["cases"][1]["references_reviewed"] = False
    with pytest.raises(ValueError, match="reference adjudication"):
        human_disagreements(packet, first, second)


def test_scoring_validates_exact_inventory_once(monkeypatch):
    from evals import independent_memory_review as module

    packet = packet_for_sample()
    verdict = review_for(packet)
    original = module.validate_case_verdicts
    calls = []

    def tracked(*args):
        calls.append(1)
        return original(*args)

    monkeypatch.setattr(module, "validate_case_verdicts", tracked)
    report = module.score(packet, verdict)
    assert len(calls) == 1
    assert report["metrics"] == module.score_case_verdicts(packet["cases"], verdict["cases"])[0]


def test_development_fixture_wrong_category_and_epistemic_loss_are_not_valid_recall():
    dataset, phase = sample()
    candidates = phase["predictions"]["a"]
    candidates[0]["category"] = "belief"
    packet = prepare_packet(dataset, phase, "fixture-hash")
    verdict = review_for(packet)
    report = score(packet, verdict)
    assert report["metrics"]["category_accuracy"]["value"] == 0
    assert report["metrics"]["valid_only_recall"]["value"] == 1
    verdict["cases"][0]["claims"][0]["epistemic_preserved"] = False
    report = score(packet, verdict)
    assert report["metrics"]["valid_only_recall"]["value"] == 0
    assert not report["numerical_gate_pass"]



@pytest.mark.parametrize("failure,expected", [
    ("category", "category_mismatch"),
    ("epistemic", "epistemic_loss"),
    ("context", "no_strict_evidence"),
    ("unmatched", "no_equivalent_candidate"),
    ("accepted", "accepted"),
])
def test_development_failure_breakdown_reconciles_metrics_without_content(failure, expected):
    from evals.independent_memory_review import development_failure_breakdown

    dataset, phase = sample()
    if failure == "category":
        phase["predictions"]["a"][0]["category"] = "belief"
    packet = prepare_packet(dataset, phase, "fixture-hash")
    review = review_for(packet)
    first = review["cases"][0]["claims"][0]
    if failure == "epistemic":
        first["epistemic_preserved"] = False
    elif failure == "context":
        first["support"] = "context_dependent"
    elif failure == "unmatched":
        first["reference_indices"] = []
    result = development_failure_breakdown(packet, review)
    assert result["reference_outcomes"][expected] == 1
    assert sum(result["reference_outcomes"].values()) == result["reference_denominator"] == 1
    assert result["candidate_denominator"] == 2
    assert result["candidate_reason_counts"]["unsupported"] == 1
    assert result["candidate_reason_counts"]["epistemic_loss"] >= 1
    assert not result["causal_attribution_verified"]
    assert not result["current_production_acceptance"]
    assert not result["reviewer_independence_verified"]
    assert dataset["cases"][0]["text"] not in str(result)


def test_development_breakdown_rejects_heldout_and_unreviewed_references():
    from evals.independent_memory_review import development_failure_breakdown, digest

    packet = packet_for_sample()
    review = review_for(packet)
    review["cases"][0]["references_reviewed"] = False
    with pytest.raises(ValueError, match="complete reference adjudication"):
        development_failure_breakdown(packet, review)
    with pytest.raises(ValueError, match="human review required"):
        development_failure_breakdown(packet, review_for(packet, "model"))
    # Synthetic phase mutation only: never load or inspect the held-out inventory.
    packet["phase"] = "heldout-revised"
    packet["packet_sha256"] = digest({k: v for k, v in packet.items() if k != "packet_sha256"})
    with pytest.raises(ValueError, match="original-development"):
        development_failure_breakdown(packet, review)



def test_development_batch_plan_reduces_repeated_input_without_dropping_cases():
    from evals.independent_memory_review import development_batch_plan, digest

    packet = packet_for_sample()
    original = deepcopy(packet)
    report = development_batch_plan(packet, 100000, baseline_batch_size=1)
    assert packet == original
    assert report["selected"]["requests"] == 1
    assert report["input_bytes_saved"] > 0
    assert report["case_count"] == 2 and report["candidate_count"] == 2
    assert report["coverage_preserved"] and not report["actual_tokens_verified"]
    assert report["provider_calls"] == 0 and not report["paid_dispatch_allowed"]
    denied = development_batch_plan(packet, 1)
    assert denied["selected"] is None
    packet["phase"] = "heldout-revised"
    packet["packet_sha256"] = digest({k: v for k, v in packet.items() if k != "packet_sha256"})
    with pytest.raises(ValueError, match="original-development"):
        development_batch_plan(packet, 100000)
