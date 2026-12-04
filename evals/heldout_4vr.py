"""Held-out synthetic extraction dataset for 4V.R.

The dataset is authored and frozen before any provider execution.  This module
only validates synthetic labels and provides deterministic matching helpers;
semantic validity and claim support remain provisional audit judgments.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from evals.memory_verification import (
    CERTAINTIES,
    CLAIMANTS,
    EPISTEMIC_STATUSES,
    EXTRACTION_CATEGORIES,
    EXTRACTION_FIELDS,
    LANGUAGES,
    RECURRENCES,
    SOURCE_STANCES,
    _has_placeholder,
    _norm,
    load_json,
)

ROOT = Path(__file__).resolve().parent
HELDOUT_PATH = ROOT / "extraction_heldout_4vr.json"
DEVELOPMENT_PATH = ROOT / "extraction_dataset.json"
MANIFEST_PATH = ROOT / "datasets_4vr_manifest.json"

ACCEPTABLE_LIST_FIELDS = (
    "acceptable_statements",
    "acceptable_evidence_quotes",
    "acceptable_categories",
    "acceptable_source_stances",
    "acceptable_recurrences",
    "acceptable_claimants",
    "acceptable_extraction_certainties",
    "acceptable_uncertainty",
)
SOURCE_TYPES = {"session_message", "imported_document"}


def dataset_sha256(path: Path = HELDOUT_PATH) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def labels_sha256(data: dict[str, Any]) -> str:
    payload = [
        {
            "id": case.get("id"),
            "language": case.get("language"),
            "text": case.get("text"),
            "expected_memories": [
                {field: memory.get(field) for field in EXTRACTION_FIELDS}
                for memory in case.get("expected_memories", [])
            ],
            "forbidden_statements": case.get("forbidden_statements", []),
        }
        for case in data.get("cases", [])
    ]
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def acceptable_sha256(data: dict[str, Any]) -> str:
    payload = [
        {
            "id": case.get("id"),
            "expected_memories": [
                {field: memory.get(field) for field in ACCEPTABLE_LIST_FIELDS}
                for memory in case.get("expected_memories", [])
            ],
        }
        for case in data.get("cases", [])
    ]
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def validate_heldout_dataset(data: Any, development: Any | None = None) -> list[str]:
    errors: list[str] = []
    if not isinstance(data, dict) or not isinstance(data.get("cases"), list):
        return ["held-out dataset must be an object with cases"]
    cases = data["cases"]
    if data.get("dataset") != "memory-extraction-4vr-heldout":
        errors.append("held-out dataset name is invalid")
    if len(cases) != 30:
        errors.append(f"held-out cases: expected 30, got {len(cases)}")
    if data.get("case_count") != len(cases):
        errors.append("held-out case_count does not match cases")
    if data.get("expected_concept_count") != sum(len(c.get("expected_memories", [])) for c in cases if isinstance(c, dict)):
        errors.append("held-out expected_concept_count does not match labels")
    if data.get("empty_case_count") != sum(not c.get("expected_memories") for c in cases if isinstance(c, dict)):
        errors.append("held-out empty_case_count does not match labels")

    ids = [case.get("id") for case in cases if isinstance(case, dict)]
    if len(ids) != len(set(ids)):
        errors.append("held-out case ids must be unique")
    texts = [case.get("text") for case in cases if isinstance(case, dict) and isinstance(case.get("text"), str)]
    if len(texts) != len(set(texts)):
        errors.append("held-out case texts must be unique")

    language_counts = {language: 0 for language in LANGUAGES}
    empty_by_language = {language: 0 for language in LANGUAGES}
    categories: set[str] = set()
    expected_statements: list[str] = []
    development_texts: set[str] = set()
    development_statements: set[str] = set()
    if isinstance(development, dict):
        development_texts = {
            _norm(case.get("text")) for case in development.get("cases", []) if isinstance(case, dict)
        }
        development_statements = {
            _norm(memory.get("statement"))
            for case in development.get("cases", []) if isinstance(case, dict)
            for memory in case.get("expected_memories", []) if isinstance(memory, dict)
        }

    for case in cases:
        if not isinstance(case, dict):
            errors.append("held-out case must be an object")
            continue
        case_id = case.get("id")
        if not isinstance(case_id, str) or not case_id:
            errors.append("held-out case missing string id")
            continue
        language = case.get("language")
        if language not in LANGUAGES:
            errors.append(f"{case_id}: invalid language")
        else:
            language_counts[language] += 1
        text = case.get("text")
        if not isinstance(text, str) or len(text) < 10:
            errors.append(f"{case_id}: text is missing or too short")
            text = ""
        if _has_placeholder(text):
            errors.append(f"{case_id}: placeholder-like text")
        if _norm(text) in development_texts:
            errors.append(f"{case_id}: text duplicates a development case")
        if case.get("source_type") not in SOURCE_TYPES:
            errors.append(f"{case_id}: invalid source_type")
        targets = case.get("targets")
        if not isinstance(targets, list) or not targets or not all(isinstance(t, str) and t for t in targets):
            errors.append(f"{case_id}: targets must be a non-empty string list")
        forbidden = case.get("forbidden_statements")
        if not isinstance(forbidden, list) or not all(isinstance(item, str) and item for item in forbidden):
            errors.append(f"{case_id}: forbidden_statements must be a string list")
            forbidden = []
        if len({_norm(item) for item in forbidden}) != len(forbidden):
            errors.append(f"{case_id}: duplicate forbidden statements")

        expected = case.get("expected_memories")
        if not isinstance(expected, list):
            errors.append(f"{case_id}: expected_memories must be a list")
            continue
        if not expected:
            if language in empty_by_language:
                empty_by_language[language] += 1
        seen_statements: set[str] = set()
        case_expected_statements: set[str] = set()
        for index, memory in enumerate(expected):
            prefix = f"{case_id}[{index}]"
            if not isinstance(memory, dict):
                errors.append(f"{prefix}: expected memory must be an object")
                continue
            for field in EXTRACTION_FIELDS:
                if field not in memory:
                    errors.append(f"{prefix}: missing {field}")
            statement = memory.get("statement")
            if not isinstance(statement, str) or len(statement) < 10:
                errors.append(f"{prefix}: invalid statement")
                statement = ""
            if _norm(statement) in seen_statements:
                errors.append(f"{prefix}: duplicate statement in case")
            seen_statements.add(_norm(statement))
            case_expected_statements.add(_norm(statement))
            expected_statements.append(_norm(statement))
            if _norm(statement) in development_statements:
                errors.append(f"{prefix}: statement duplicates a development expected statement")
            evidence = memory.get("evidence_quote")
            if not isinstance(evidence, str) or len(evidence) < 10:
                errors.append(f"{prefix}: invalid evidence_quote")
            elif evidence not in text:
                errors.append(f"{prefix}: evidence_quote is not an exact substring")
            category = memory.get("category")
            if category not in EXTRACTION_CATEGORIES:
                errors.append(f"{prefix}: invalid category")
            else:
                categories.add(category)
            if memory.get("claimant") not in CLAIMANTS:
                errors.append(f"{prefix}: invalid claimant")
            if memory.get("epistemic_status") not in EPISTEMIC_STATUSES:
                errors.append(f"{prefix}: invalid epistemic_status")
            if memory.get("source_stance") not in SOURCE_STANCES:
                errors.append(f"{prefix}: invalid source_stance")
            if memory.get("extraction_certainty") not in CERTAINTIES:
                errors.append(f"{prefix}: invalid extraction_certainty")
            if memory.get("recurrence") not in RECURRENCES:
                errors.append(f"{prefix}: invalid recurrence")
            if not isinstance(memory.get("uncertainty"), bool):
                errors.append(f"{prefix}: uncertainty must be boolean")

            for field in ACCEPTABLE_LIST_FIELDS:
                values = memory.get(field)
                if not isinstance(values, list) or not values:
                    errors.append(f"{prefix}: {field} must be a non-empty list")
            acceptable_statements = memory.get("acceptable_statements") or []
            if statement not in acceptable_statements:
                errors.append(f"{prefix}: acceptable_statements must include the canonical statement")
            for alt in acceptable_statements:
                if not isinstance(alt, str) or len(alt) < 10:
                    errors.append(f"{prefix}: invalid acceptable statement")
            acceptable_evidence = memory.get("acceptable_evidence_quotes") or []
            if evidence not in acceptable_evidence:
                errors.append(f"{prefix}: acceptable_evidence_quotes must include the canonical quote")
            for quote in acceptable_evidence:
                if not isinstance(quote, str) or quote not in text:
                    errors.append(f"{prefix}: acceptable evidence quote is not an exact substring")
            for alt in memory.get("acceptable_categories") or []:
                if alt not in EXTRACTION_CATEGORIES:
                    errors.append(f"{prefix}: invalid acceptable category")
            for alt in memory.get("acceptable_source_stances") or []:
                if alt not in SOURCE_STANCES:
                    errors.append(f"{prefix}: invalid acceptable source stance")
            for alt in memory.get("acceptable_recurrences") or []:
                if alt not in RECURRENCES:
                    errors.append(f"{prefix}: invalid acceptable recurrence")
            for alt in memory.get("acceptable_claimants") or []:
                if alt not in CLAIMANTS:
                    errors.append(f"{prefix}: invalid acceptable claimant")
            for alt in memory.get("acceptable_extraction_certainties") or []:
                if alt not in CERTAINTIES:
                    errors.append(f"{prefix}: invalid acceptable extraction certainty")
            for alt in memory.get("acceptable_uncertainty") or []:
                if not isinstance(alt, bool):
                    errors.append(f"{prefix}: acceptable uncertainty must be boolean")

        for forbidden_statement in forbidden:
            if _norm(forbidden_statement) in case_expected_statements:
                errors.append(f"{case_id}: forbidden statement duplicates an expected statement")

    for language in LANGUAGES:
        if language_counts[language] != 10:
            errors.append(f"held-out language {language}: expected 10, got {language_counts[language]}")
        if empty_by_language[language] < 1:
            errors.append(f"held-out language {language}: needs at least one legitimate-empty case")
    if len(categories) < 8:
        errors.append(f"held-out categories: expected at least 8, got {len(categories)}")
    return errors


def evidence_relation(prediction_quote: str, expected: dict[str, Any]) -> str | None:
    """Return exact/broader/narrower/None without claiming semantic entailment."""
    quote = str(prediction_quote or "")
    acceptable = [str(item) for item in expected.get("acceptable_evidence_quotes", [])]
    if quote in acceptable:
        return "exact"
    if any(item and item in quote for item in acceptable):
        return "broader"
    if any(item and quote and quote in item for item in acceptable):
        return "narrower"
    normalized_quote = _norm(quote)
    normalized_acceptable = [_norm(item) for item in acceptable]
    if any(item and item in normalized_quote for item in normalized_acceptable):
        return "broader"
    if any(item and normalized_quote and normalized_quote in item for item in normalized_acceptable):
        return "narrower"
    return None


def match_prediction(prediction: dict[str, Any], expected: dict[str, Any]) -> dict[str, Any]:
    statement = _norm(prediction.get("statement"))
    acceptable_statements = {_norm(item) for item in expected.get("acceptable_statements", [])}
    relation = evidence_relation(prediction.get("evidence_quote"), expected)
    category_match = prediction.get("category") in (expected.get("acceptable_categories") or [expected.get("category")])
    claimant_match = prediction.get("claimant") in (expected.get("acceptable_claimants") or [expected.get("claimant")])
    stance_match = prediction.get("source_stance") in (
        expected.get("acceptable_source_stances") or [expected.get("source_stance")]
    )
    recurrence_match = prediction.get("recurrence") in (
        expected.get("acceptable_recurrences") or [expected.get("recurrence")]
    )
    certainty_match = prediction.get("extraction_certainty") in (
        expected.get("acceptable_extraction_certainties") or [expected.get("extraction_certainty")]
    )
    uncertainty_match = prediction.get("uncertainty") in (
        expected.get("acceptable_uncertainty") or [expected.get("uncertainty")]
    )
    epistemic_match = prediction.get("epistemic_status") == expected.get("epistemic_status")
    return {
        "statement_match": statement in acceptable_statements,
        "evidence_relation": relation,
        "evidence_match": relation is not None,
        "category_match": category_match,
        "claimant_match": claimant_match,
        "stance_match": stance_match,
        "recurrence_match": recurrence_match,
        "certainty_match": certainty_match,
        "uncertainty_match": uncertainty_match,
        "epistemic_match": epistemic_match,
        "concept_match": bool(statement in acceptable_statements and relation is not None and claimant_match),
    }


def best_expected_matches(prediction: dict[str, Any], case: dict[str, Any]) -> list[dict[str, Any]]:
    matches = []
    for expected in case.get("expected_memories", []):
        result = match_prediction(prediction, expected)
        if result["concept_match"]:
            matches.append({"expected": expected, **result})
    return matches


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate the 4V.R held-out extraction dataset.")
    parser.add_argument("--check", action="store_true", help="validate labels and freeze manifest")
    parser.add_argument("--path", type=Path, default=HELDOUT_PATH)
    args = parser.parse_args()
    data = load_json(args.path)
    development = load_json(DEVELOPMENT_PATH)
    errors = validate_heldout_dataset(data, development)
    if errors:
        print(json.dumps({"status": "FAIL", "errors": errors}, indent=2, ensure_ascii=False))
        return 1
    if args.check:
        print(json.dumps({
            "status": "PASS",
            "cases": len(data["cases"]),
            "languages": data["language_counts"],
            "expected_concepts": data["expected_concept_count"],
            "empty_cases": data["empty_case_count"],
            "categories": sorted({m["category"] for c in data["cases"] for m in c["expected_memories"]}),
        }, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
