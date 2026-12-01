"""Offline checks for the R3.2 synthetic contract diagnostic.

The diagnostic itself is live-opt-in. These tests cover the parts that must stay
correct offline: synthetic fixture validity, content-free capture, and strict
classification of response shapes against the production contract.
"""

import json

import pytest

from evals import live_r3_contract_diagnostic as diag
from psyche.llm.base import LLMMessage
from psyche.memory.verification import ClaimVerifier, verification_contract_prompt


def test_fixtures_are_synthetic_and_pass_the_production_structural_gate():
    verifier = ClaimVerifier(provider=None, enabled=True, selective=False)
    assert [len(case["candidates"]) for case in diag.CASES] == [1, 1, 2, 3, 3, 2, 4, 2, 2, 2, 2, 6]
    assert sum(len(case["candidates"]) for case in diag.CASES) == 30
    for case in diag.CASES:
        assert case["source_text"].startswith("Synthetic transcript:")
        for candidate in case["candidates"]:
            assert candidate["evidence_quote"] in case["source_text"]
            assert verifier._structural_issues(
                candidate,
                source_text=case["source_text"],
                evidence_quote=candidate["evidence_quote"],
            ) == []


def test_shape_capture_never_contains_prompt_or_content_text():
    marker = "UNIQUE-CONTENT-MARKER-0123456789"
    text = json.dumps({"items": [{"candidate_index": 0, "verdict": marker}]})
    shape = diag._shape(text)

    assert marker not in json.dumps(shape)
    assert shape["item_count"] == 1
    assert shape["item_key_sets"] == [["candidate_index", "verdict"]]


@pytest.mark.parametrize(("text", "expected_issue"), [
    ('{"items": [{"candidate_index": 0, "verdict": "supported"}]}', None),
    ('{"results": [{"candidate_index": 0, "verdict": "supported"}]}', "alias_envelope_key"),
    ('{"verdicts": [{"candidate_index": 0, "verdict": "supported"}]}', "alias_envelope_key"),
    ('{"verdict": "supported", "candidate_index": 0}', "flat_verdict_object"),
    ('{"items": [{"candidate_index": 0, "supported": true}]}', "missing_verdict_field"),
    ('{"items": [{"candidate_index": 0, "label": "supported"}]}', "missing_verdict_field"),
    ('{"items": [{"verdict": "supported"}]}', "missing_index_field"),
    ('{"items": []}', "count_mismatch"),
    ('[{"candidate_index": 0, "verdict": "supported"}]', "bare_list_envelope"),
    ('{"items": [{"candidate_index": 0, "verd', "invalid_json"),
])
def test_classification_rejects_every_noncanonical_shape(text, expected_issue):
    shape = diag._shape(text)
    issues = diag._issues(shape, 1)

    if expected_issue is None:
        assert issues == []
        assert diag._classify(shape, 1) == "ok"
    else:
        assert expected_issue in issues
        assert diag._classify(shape, 1) != "ok"


def test_prompt_flags_detect_the_explicit_contract_markers():
    contract = verification_contract_prompt(2)
    messages = [
        LLMMessage(role="system", content=("You are a strict verifier. " + contract)),
        LLMMessage(role="user", content="{}"),
    ]
    flags = diag._prompt_flags(messages)

    assert flags["mentions_items_envelope"] is True
    assert flags["mentions_candidate_index"] is True
    assert flags["mentions_required_fields"] is True
    assert flags["mentions_one_verdict_per_candidate"] is True

    legacy = [
        LLMMessage(role="system", content=(
            "Return supported only when the evidence entails the statement. Output JSON only."
        )),
        LLMMessage(role="user", content="{}"),
    ]
    legacy_flags = diag._prompt_flags(legacy)
    assert legacy_flags["mentions_items_envelope"] is False
    assert legacy_flags["mentions_candidate_index"] is False
    assert legacy_flags["mentions_one_verdict_per_candidate"] is False


def test_classification_counts_multiple_violations():
    shape = diag._shape('{"items": [{"candidate_index": 0, "label": "supported"}]}')
    # Wrong count is not the issue here; the missing canonical verdict is.
    assert diag._issues(shape, 1) == ["missing_verdict_field"]

    shape = diag._shape('{"results": [{"candidate_index": 0, "supported": true}]}')
    assert diag._issues(shape, 2) == [
        "alias_envelope_key", "count_mismatch", "missing_verdict_field",
    ]
