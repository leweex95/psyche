from pathlib import Path

from evals.memory_verification import (
    check_datasets,
    evaluate_consolidation,
    evaluate_extraction,
    evaluate_retrieval,
    load_json,
)


def test_memory_verification_datasets_are_valid():
    assert check_datasets() == []


def test_extraction_metric_perfect_predictions():
    dataset = load_json(Path("evals/extraction_dataset.json"))
    predictions = {}
    for case in dataset["cases"]:
        predictions[case["id"]] = list(case.get("expected_memories", []))
    metrics = evaluate_extraction(dataset, predictions)
    assert metrics["concept_recall"] == 1.0
    assert metrics["concept_precision"] == 1.0
    assert metrics["unsupported_critical_claims"] == 0


def test_zero_production_predictions_are_undefined_not_vacuous_pass():
    dataset = {
        "cases": [{
            "id": "one",
            "text": "Synthetic disclosure with supporting evidence.",
            "expected_memories": [{
                "statement": "Synthetic disclosure with supporting evidence.",
                "evidence_quote": "Synthetic disclosure with supporting evidence.",
                "category": "belief",
                "claimant": "user",
                "source_stance": "asserted",
                "extraction_certainty": "clear",
                "recurrence": "single",
                "epistemic_status": "user_reported",
            }],
        }],
    }
    metrics = evaluate_extraction(dataset, {"one": []})
    assert metrics["concept_precision"] is None
    assert metrics["concept_recall"] == 0.0
    assert metrics["evidence_validity"] is None
    assert metrics["field_accuracy"]["claimant"] is None
    assert metrics["field_support"] == 0
    assert metrics["evidence_support"] == 0
    assert metrics["case_prediction_coverage"] == 0.0


def test_evidence_quote_overlap_alone_does_not_count_as_concept_match():
    dataset = {
        "cases": [{
            "id": "one",
            "text": "Synthetic disclosure with supporting evidence.",
            "expected_memories": [{
                "statement": "Synthetic disclosure with supporting evidence.",
                "evidence_quote": "Synthetic disclosure with supporting evidence.",
            }],
        }],
    }
    prediction = {
        "one": [{
            "statement": "Unsupported interpretation despite a copied quote.",
            "evidence_quote": "Synthetic disclosure with supporting evidence.",
        }],
    }
    metrics = evaluate_extraction(dataset, prediction)
    assert metrics["matched_concepts"] == 0
    assert metrics["unsupported_critical_claims"] == 1
    assert metrics["semantic_equivalence_reviewed"] is False


def test_consolidation_metric_perfect_predictions():
    dataset = load_json(Path("evals/consolidation_dataset.json"))
    predictions = {case["id"]: case["expected_classification"] for case in dataset["cases"]}
    metrics = evaluate_consolidation(dataset, predictions)
    assert metrics["macro_f1"] == 1.0
    assert metrics["false_duplicate_proposals"] == 0


def test_retrieval_metric_perfect_predictions():
    dataset = load_json(Path("evals/retrieval_dataset.json"))
    predictions = {query["id"]: list(query["relevant_memory_ids"]) for query in dataset["queries"]}
    metrics = evaluate_retrieval(dataset, predictions)
    assert metrics["recall_at_1"] == 1.0
    assert metrics["recall_at_5"] == 1.0
