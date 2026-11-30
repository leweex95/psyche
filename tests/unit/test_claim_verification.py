import json
from pathlib import Path

from psyche.memory.verification import (
    ClaimVerifier,
    requires_verification,
    verify_candidate,
)

ROOT = Path(__file__).resolve().parents[2]
DATASET = json.loads((ROOT / "evals" / "extraction_dataset.json").read_text(encoding="utf-8"))
CASES = {case["id"]: case for case in DATASET["cases"]}


def case_candidate(case_id: str, statement: str | None = None, **overrides):
    case = CASES[case_id]
    expected = case["expected_memories"][0]
    item = dict(expected)
    if statement is not None:
        item["statement"] = statement
    item.setdefault("uncertainty", True)
    item.update(overrides)
    return item, case["text"]


def test_supported_simple_claim_passes_without_selective_checks():
    verifier = ClaimVerifier()
    candidate = {
        "statement": "I like quiet mornings.",
        "evidence_quote": "I like quiet mornings.",
        "category": "preference",
        "claimant": "user",
        "epistemic_status": "user_reported",
        "source_stance": "asserted",
        "extraction_certainty": "clear",
        "recurrence": "unknown",
        "importance": 3,
        "uncertainty": False,
    }
    source = "I like quiet mornings."
    result = verifier.verify(candidate, source_text=source)
    assert result.status == "supported"
    assert result.supported is True
    assert result.selective is False
    assert result.auto_approved is False
    assert result.candidate["review_status"] == "pending"
    assert requires_verification(candidate) is False


def test_ext012_unsupported_mental_state_is_quarantined():
    candidate, source = case_candidate(
        "ext-012",
        statement="My colleague doesn't trust me.",
        source_stance="asserted",
        uncertainty=False,
    )
    result = verify_candidate(candidate, source_text=source)
    assert result.status == "quarantined"
    assert result.supported is False
    assert result.selective is True
    assert result.candidate is None
    assert result.quarantined_candidate is not None
    assert result.quarantined_candidate["review_status"] == "pending"
    assert any("mental state" in reason for reason in result.reasons)
    assert result.auto_approved is False


def test_ext012_tentative_interpretation_is_supported():
    candidate, source = case_candidate("ext-012")
    result = ClaimVerifier().verify(candidate, source_text=source)
    assert result.status == "supported"
    assert result.supported is True
    assert result.candidate["uncertainty"] is True
    assert result.candidate["source_stance"] == "tentative"


def test_ext053_open_branch_is_downgraded_when_resolved():
    candidate, source = case_candidate(
        "ext-053",
        statement="I stayed in that job because I feared disappointing my father.",
        source_stance="asserted",
        uncertainty=False,
    )
    result = verify_candidate(candidate, source_text=source)
    assert result.status == "downgraded"
    assert result.supported is False
    assert result.candidate is not None
    assert result.candidate["uncertainty"] is True
    assert result.candidate["source_stance"] == "tentative"
    assert result.candidate["extraction_certainty"] == "ambiguous"
    assert any("conditional" in reason or "open branch" in reason for reason in result.reasons)


def test_ext053_preserved_open_branch_is_supported():
    candidate, source = case_candidate("ext-053")
    result = ClaimVerifier().verify(candidate, source_text=source)
    assert result.status == "supported"
    assert result.supported is True


def test_missing_evidence_quote_is_rejected():
    candidate = {
        "statement": "I like quiet mornings.",
        "evidence_quote": "This quote is not in the source.",
        "category": "preference",
        "claimant": "user",
        "epistemic_status": "user_reported",
        "source_stance": "asserted",
        "extraction_certainty": "clear",
        "recurrence": "unknown",
        "importance": 3,
        "uncertainty": False,
    }
    result = verify_candidate(candidate, source_text="I like quiet mornings.")
    assert result.status == "rejected"
    assert result.candidate is None
    assert "evidence_quote is not an exact substring of the source" in result.reasons


def test_negation_drop_is_detected():
    candidate = {
        "statement": "I trust my colleague.",
        "evidence_quote": "I do not trust my colleague.",
        "category": "belief",
        "claimant": "user",
        "epistemic_status": "user_reported",
        "source_stance": "asserted",
        "extraction_certainty": "clear",
        "recurrence": "unknown",
        "importance": 3,
        "uncertainty": False,
    }
    result = verify_candidate(candidate, source_text="I do not trust my colleague.")
    assert result.status in {"downgraded", "quarantined"}
    assert any("negation" in reason for reason in result.reasons)


def test_verification_never_auto_approves():
    candidate, source = case_candidate("ext-012")
    result = verify_candidate(candidate, source_text=source)
    assert result.auto_approved is False
    assert result.review_status == "pending"
    if result.candidate is not None:
        assert result.candidate.get("auto_approved") is False
        assert result.candidate.get("review_status") == "pending"


def test_verification_result_is_serializable():
    candidate, source = case_candidate("ext-012")
    result = verify_candidate(candidate, source_text=source)
    data = result.to_dict()
    assert data["verification_id"]
    assert data["status"] == result.status
    assert "reasons" in data
