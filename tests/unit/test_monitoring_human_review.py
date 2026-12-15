"""Offline human review tests; real DPAPI persistence on Windows."""
import json
import sys
from copy import deepcopy

import pytest

from evals import independent_memory_review as review
from integrations.n8n.connectors import monitoring_human_review as human


def sample():
    case = {"case_id": "test", "language": "en", "source": "I think it might rain.",
            "references": [{"category": "belief", "statement": "I think it might rain."}],
            "candidates": [{"candidate_id": "test:0", "statement": "It will rain.",
                            "category": "belief", "evidence_valid": True}]}
    packet = {"schema": "psyche-independent-memory-review-v1", "scope": "historical_synthetic",
              "phase": "original-revised", "cases": [case]}
    packet["packet_sha256"] = review.digest(packet)
    row = {"case_id": "test", "references_reviewed": True,
           "claims": [{"candidate_id": "test:0", "support": "unsupported",
                       "epistemic_preserved": False, "reference_indices": [], "severity": "high"}]}
    return packet, row


def test_provisional_agreement_cannot_certify_model_identity_or_independence():
    packet, row = sample()
    model = deepcopy(row)
    model["references_reviewed"] = False
    model["claims"][0].update(support="strict", epistemic_preserved=True)
    result = human.agreement(packet, [row], [model])
    assert result["metrics"]["high_risk_false_strict_acceptance"]["value"] == 1
    assert not result["numerical_calibration_floor_met"]
    model["claims"] = deepcopy(row["claims"])
    result = human.agreement(packet, [row], [model])
    assert result["numerical_calibration_floor_met"]
    assert result["judge_served_model"] is None
    assert not result["calibration_qualified"] and not result["current_production_acceptance"]
    row["references_reviewed"] = False
    with pytest.raises(ValueError, match="reference review incomplete"):
        human.agreement(packet, [row], [model])


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI requires Windows")
def test_local_human_review_resume_immutable_and_encrypted(tmp_path, monkeypatch):
    packet, row = sample()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(human.historical, "load_local_packet", lambda: packet)
    body = {"reviewer_code": "reviewer-a", "packet_sha256": packet["packet_sha256"],
            "index": 0, "verdict": row, "confirmed": True}
    initial = human.view("reviewer-a", 0)
    assert initial["saved"] is None and initial["progress"]["saved_cases"] == 0
    for changes in ({"confirmed": False}, {"packet_sha256": "bad"}, {"index": 1}, {"reviewer_code": "../escape"}):
        with pytest.raises(ValueError):
            human.submit({**body, **changes})
    result = human.submit(body)
    assert result["saved_cases"] == 1 and result["reference_accepted_cases"] == 1
    assert result["score"]["metrics"]["strict_claim_support"]["value"] == 0
    assert result["score"]["independent_review_required"]
    assert not result["reviewer_independence_verified"]
    assert human.view("reviewer-a", 0)["saved"] == row
    assert human.view("reviewer-b", 0)["saved"] is None
    target = human.case_file(human.directory("reviewer-a", packet["packet_sha256"]), 0)
    with pytest.raises((ValueError, UnicodeDecodeError)):
        json.loads(target.read_bytes())
    with pytest.raises(ValueError, match="already saved"):
        human.submit(body)
