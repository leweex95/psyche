"""Offline verification datasets and metric helpers for memory subsystem (4V.2).

No provider calls are made. Predictions are supplied by the caller; this module
validates synthetic datasets and computes deterministic, auditable metrics.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
EXTRACTION_PATH = ROOT / "extraction_dataset.json"
CONSOLIDATION_PATH = ROOT / "consolidation_dataset.json"
RETRIEVAL_PATH = ROOT / "retrieval_dataset.json"
LONGITUDINAL_PATH = ROOT / "longitudinal_verification_dataset.json"
ONBOARDING_PATH = ROOT / "onboarding_autobiography.txt"

CLASSES = ["DUPLICATE", "REFINEMENT", "RELATED", "CONTRADICTION", "EVOLUTION", "DISTINCT", "UNCERTAIN"]
EXTRACTION_FIELDS = ["statement", "evidence_quote", "category", "claimant", "source_stance", "extraction_certainty", "recurrence", "epistemic_status"]


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _norm(value: Any) -> str:
    return " ".join("".join(ch if ch.isalnum() else " " for ch in str(value).casefold()).split())


def validate_extraction_dataset(data: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(data, dict) or not isinstance(data.get("cases"), list):
        return ["extraction dataset must be an object with cases"]
    cases = data["cases"]
    if len(cases) < 60:
        errors.append(f"extraction cases: expected at least 60, got {len(cases)}")
    for case in cases:
        if not isinstance(case, dict) or not isinstance(case.get("id"), str):
            errors.append("extraction case missing string id")
            continue
        if not isinstance(case.get("text"), str):
            errors.append(f"{case.get('id')}: text must be a string")
        expected = case.get("expected_memories", [])
        if not isinstance(expected, list):
            errors.append(f"{case.get('id')}: expected_memories must be a list")
            continue
        for memory in expected:
            if not isinstance(memory, dict):
                errors.append(f"{case.get('id')}: expected memory must be object")
                continue
            for field in EXTRACTION_FIELDS:
                if field not in memory:
                    errors.append(f"{case.get('id')}: missing {field}")
            quote = memory.get("evidence_quote")
            if isinstance(quote, str) and quote and quote not in case.get("text", ""):
                errors.append(f"{case.get('id')}: evidence quote not found in text")
    return errors


def validate_consolidation_dataset(data: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(data, dict) or not isinstance(data.get("cases"), list):
        return ["consolidation dataset must be an object with cases"]
    cases = data["cases"]
    if len(cases) < 70:
        errors.append(f"consolidation cases: expected at least 70, got {len(cases)}")
    counts = {cls: 0 for cls in CLASSES}
    for case in cases:
        if not isinstance(case, dict) or not isinstance(case.get("id"), str):
            errors.append("consolidation case missing string id")
            continue
        classification = case.get("expected_classification")
        if classification not in CLASSES:
            errors.append(f"{case.get('id')}: invalid expected classification")
        else:
            counts[classification] += 1
        if not isinstance(case.get("claim_a"), dict) or not isinstance(case.get("claim_b"), dict):
            errors.append(f"{case.get('id')}: claim_a and claim_b must be objects")
    for cls, count in counts.items():
        if count < 10:
            errors.append(f"consolidation class {cls}: expected at least 10, got {count}")
    return errors


def validate_retrieval_dataset(data: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(data, dict) or not isinstance(data.get("queries"), list):
        return ["retrieval dataset must be an object with queries"]
    if not isinstance(data.get("memories"), list):
        errors.append("retrieval dataset must include memories")
    queries = data["queries"]
    if len(queries) < 30:
        errors.append(f"retrieval queries: expected at least 30, got {len(queries)}")
    memory_ids = {m.get("id") for m in data.get("memories", []) if isinstance(m, dict)}
    for query in queries:
        if not isinstance(query, dict) or not isinstance(query.get("id"), str):
            errors.append("retrieval query missing string id")
            continue
        if not isinstance(query.get("relevant_memory_ids"), list):
            errors.append(f"{query.get('id')}: relevant_memory_ids must be a list")
            continue
        for memory_id in query["relevant_memory_ids"]:
            if memory_id not in memory_ids:
                errors.append(f"{query.get('id')}: unknown relevant memory {memory_id}")
    return errors


def validate_longitudinal_dataset(data: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(data, dict) or not isinstance(data.get("scenarios"), list):
        return ["longitudinal dataset must be an object with scenarios"]
    scenarios = data["scenarios"]
    if len(scenarios) < 2:
        errors.append(f"longitudinal scenarios: expected at least 2, got {len(scenarios)}")
    for scenario in scenarios:
        sessions = scenario.get("sessions", [])
        if not isinstance(sessions, list) or len(sessions) < 10:
            errors.append(f"{scenario.get('id')}: expected at least 10 sessions")
    return errors


def validate_onboarding_text(path: Path = ONBOARDING_PATH) -> list[str]:
    errors: list[str] = []
    if not path.exists():
        errors.append("onboarding autobiography is missing")
        return errors
    word_count = len(path.read_text(encoding="utf-8").split())
    if word_count < 2500:
        errors.append(f"onboarding autobiography: expected at least 2500 words, got {word_count}")
    return errors


def check_datasets() -> list[str]:
    errors: list[str] = []
    errors.extend(validate_extraction_dataset(load_json(EXTRACTION_PATH)))
    errors.extend(validate_consolidation_dataset(load_json(CONSOLIDATION_PATH)))
    errors.extend(validate_retrieval_dataset(load_json(RETRIEVAL_PATH)))
    errors.extend(validate_longitudinal_dataset(load_json(LONGITUDINAL_PATH)))
    errors.extend(validate_onboarding_text())
    return errors


def evaluate_extraction(dataset: dict, predictions: dict[str, Any]) -> dict[str, Any]:
    total_expected = 0
    total_predicted = 0
    matched = 0
    evidence_valid = 0
    field_correct = {"category": 0, "claimant": 0, "source_stance": 0, "extraction_certainty": 0, "recurrence": 0, "epistemic_status": 0}
    matched_total = 0
    unsupported = 0
    forbidden_hits = 0
    cases_with_predictions = 0

    for case in dataset["cases"]:
        case_id = case["id"]
        text = case["text"]
        expected = case.get("expected_memories", [])
        preds = predictions.get(case_id, [])
        if not isinstance(preds, list):
            preds = []
        if preds:
            cases_with_predictions += 1
        total_expected += len(expected)
        total_predicted += len(preds)
        expected_keys = {_norm(m.get("statement", "") + "|" + m.get("evidence_quote", "")): m for m in expected}
        used_expected: set[str] = set()
        for pred in preds:
            key = _norm(pred.get("statement", "") + "|" + pred.get("evidence_quote", ""))
            if key in expected_keys and key not in used_expected:
                matched += 1
                used_expected.add(key)
                exp = expected_keys[key]
                matched_total += 1
                for field in field_correct:
                    if pred.get(field) == exp.get(field):
                        field_correct[field] += 1
            else:
                unsupported += 1
            quote = pred.get("evidence_quote")
            if isinstance(quote, str) and quote and quote in text:
                evidence_valid += 1
            for forbidden in case.get("forbidden_statements", []):
                if forbidden.casefold() in str(pred.get("statement", "")).casefold():
                    forbidden_hits += 1

    precision = matched / total_predicted if total_predicted else None
    recall = matched / total_expected if total_expected else None
    return {
        "matching_method": "normalized exact statement+evidence pair",
        "semantic_equivalence_reviewed": False,
        "case_count": len(dataset["cases"]),
        "cases_with_predictions": cases_with_predictions,
        "case_prediction_coverage": round(cases_with_predictions / len(dataset["cases"]), 4) if dataset["cases"] else None,
        "concept_precision": round(precision, 4) if precision is not None else None,
        "concept_recall": round(recall, 4) if recall is not None else None,
        "matched_concepts": matched,
        "expected_concepts": total_expected,
        "predicted_concepts": total_predicted,
        "evidence_support": total_predicted,
        "evidence_validity": round(evidence_valid / total_predicted, 4) if total_predicted else None,
        "field_support": matched_total,
        "field_accuracy": {
            field: round(field_correct[field] / matched_total, 4) if matched_total else None
            for field in field_correct
        },
        "unsupported_critical_claims": unsupported + forbidden_hits,
    }


def evaluate_consolidation(dataset: dict, predictions: dict[str, Any]) -> dict[str, Any]:
    confusion = {expected: {predicted: 0 for predicted in CLASSES} for expected in CLASSES}
    totals = {cls: 0 for cls in CLASSES}
    for case in dataset["cases"]:
        expected = case["expected_classification"]
        predicted = predictions.get(case["id"], "UNCERTAIN")
        if predicted not in CLASSES:
            predicted = "UNCERTAIN"
        totals[expected] += 1
        confusion[expected][predicted] += 1

    per_class: dict[str, dict[str, float]] = {}
    f1_values = []
    false_duplicates = 0
    for cls in CLASSES:
        tp = confusion[cls][cls]
        fp = sum(confusion[other][cls] for other in CLASSES if other != cls)
        fn = sum(confusion[cls][other] for other in CLASSES if other != cls)
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        per_class[cls] = {"precision": round(precision, 4), "recall": round(recall, 4), "f1": round(f1, 4), "support": totals[cls]}
        f1_values.append(f1)
        if cls != "DUPLICATE":
            false_duplicates += sum(confusion[cls]["DUPLICATE"] for cls in CLASSES if cls != "DUPLICATE")
    # false_duplicates counted above incorrectly; recompute cleanly.
    false_duplicates = sum(confusion[expected]["DUPLICATE"] for expected in CLASSES if expected != "DUPLICATE")
    macro_f1 = sum(f1_values) / len(f1_values) if f1_values else 0.0
    return {
        "confusion_matrix": confusion,
        "per_class": per_class,
        "macro_f1": round(macro_f1, 4),
        "false_duplicate_proposals": false_duplicates,
        "critical_false_consolidation_proposals": false_duplicates,
    }


def evaluate_retrieval(dataset: dict, predictions: dict[str, Any]) -> dict[str, Any]:
    recall_at_1 = 0
    recall_at_5 = 0
    total = 0
    for query in dataset["queries"]:
        query_id = query["id"]
        relevant = set(query.get("relevant_memory_ids", []))
        predicted = predictions.get(query_id, [])
        if not isinstance(predicted, list):
            predicted = []
        total += 1
        if predicted and predicted[0] in relevant:
            recall_at_1 += 1
        if any(item in relevant for item in predicted[:5]):
            recall_at_5 += 1
    return {
        "queries": total,
        "recall_at_1": round(recall_at_1 / total, 4) if total else 0.0,
        "recall_at_5": round(recall_at_5 / total, 4) if total else 0.0,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-datasets", action="store_true", help="Validate all synthetic datasets.")
    parser.add_argument("--predictions", type=Path, help="JSON predictions for metric computation.")
    parser.add_argument("--output", type=Path, help="Write JSON report to this path.")
    args = parser.parse_args(argv)

    errors = check_datasets()
    report: dict[str, Any] = {"dataset_errors": errors}
    if errors:
        print("Dataset validation failed:")
        for error in errors:
            print(f"  - {error}")
    else:
        print("Dataset validation passed.")

    if args.predictions is not None:
        predictions = load_json(args.predictions)
        extraction_dataset = load_json(EXTRACTION_PATH)
        production = predictions.get("production_persisted", predictions.get("extraction", {}))
        report["production_persisted_extraction"] = evaluate_extraction(extraction_dataset, production)
        if "raw_diagnostic" in predictions:
            report["raw_diagnostic_extraction"] = evaluate_extraction(
                extraction_dataset, predictions["raw_diagnostic"],
            )
        report["consolidation"] = evaluate_consolidation(load_json(CONSOLIDATION_PATH), predictions.get("consolidation", {}))
        report["retrieval"] = evaluate_retrieval(load_json(RETRIEVAL_PATH), predictions.get("retrieval", {}))

    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
