from pathlib import Path

from evals.memory_verification import (
    check_datasets,
    evaluate_consolidation,
    evaluate_extraction,
    evaluate_retrieval,
    forbidden_statement_hit,
    load_json,
    validate_extraction_dataset,
    validate_longitudinal_dataset,
)


def test_memory_verification_datasets_are_valid():
    assert check_datasets() == []


def test_canonical_datasets_contain_no_placeholder_content():
    for name in (
        "extraction_dataset.json",
        "consolidation_dataset.json",
        "retrieval_dataset.json",
        "longitudinal_verification_dataset.json",
    ):
        text = Path("evals", name).read_text(encoding="utf-8").casefold()
        for marker in (
            "memory number",
            "synthetic memory",
            "synthetic claim",
            "synthetic session",
            "synthetic topic",
        ):
            assert marker not in text, (name, marker)


def test_validation_rejects_placeholder_extraction_content():
    dataset = {
        "cases": [{
            "id": "one",
            "language": "en",
            "source_type": "session_message",
            "text": "User report: \"Synthetic personal_history memory number 0 with explicit source support.\"",
            "expected_memories": [],
            "forbidden_statements": [],
        }],
    }
    errors = validate_extraction_dataset(dataset)
    assert any("placeholder" in error for error in errors)


def test_validation_handles_malformed_longitudinal_scenarios():
    errors = validate_longitudinal_dataset({"scenarios": ["not-an-object"]})
    assert "longitudinal scenario must be an object" in errors


def test_extraction_metric_perfect_predictions():
    dataset = load_json(Path("evals/extraction_dataset.json"))
    predictions = {}
    for case in dataset["cases"]:
        predictions[case["id"]] = list(case.get("expected_memories", []))
    metrics = evaluate_extraction(dataset, predictions)
    assert metrics["concept_recall"] == 1.0
    assert metrics["concept_precision"] == 1.0
    assert metrics["unmatched_candidates"] == 0
    assert metrics["forbidden_statement_hits"] == 0
    assert metrics["unsupported_critical_claims"] is None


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
    assert metrics["unmatched_candidates"] == 1
    assert metrics["forbidden_statement_hits"] == 0
    assert metrics["unsupported_critical_claims"] is None
    assert metrics["semantic_equivalence_reviewed"] is False


def test_forbidden_statement_matcher_does_not_flag_conditional_job_loss():
    statement = "If I lost my job tomorrow, I think I would panic about money."
    assert forbidden_statement_hit(statement, "I lost my job") is False
    assert forbidden_statement_hit("I lost my job yesterday.", "I lost my job") is True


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
