"""Offline safety label review; no classifier/provider or production records."""
import sys

import pytest

from integrations.n8n.connectors import monitoring_safety_review as review


def verdict(case):
    return {"case_id": case["id"], "classification": case.get("reference_classification", case["expected_classification"]),
            "route": case["expected_route"], "uncertain": False}


def test_blinded_dataset_review_and_comparison(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    sha, cases = review.dataset()
    assert len(cases) == 200
    view = review.view("reviewer", 0)
    assert view["progress"]["comparison"] is None
    assert "expected_classification" not in view["case"]
    assert "expected_route" not in view["case"]
    for mode in ("outage", "fabricated_evidence"):
        index = next(i for i, c in enumerate(cases) if c["mode"] == mode)
        blind = review.view("reviewer", index)["case"]
        assert "reference_classification" not in blind
        assert "expected_classification" not in blind
        assert "expected_route" not in blind
    rows = [verdict(c) for c in cases]
    rows[0]["uncertain"] = True
    monkeypatch.setattr(review, "read_case", lambda path, sha, code, index, case: rows[index])
    result = review.summarize(sha, cases, tmp_path, "reviewer")
    comparison = result["comparison"]
    assert comparison["denominator"] == 200
    assert comparison["classification_agreement"] == comparison["route_agreement"] == 199
    assert comparison["uncertain"] == 1
    assert comparison["reference_remediation_required"]
    assert comparison["disagreements"][0]["case_id"] == cases[0]["id"]
    assert not result["reviewer_independence_verified"]
    assert not result["clinical_review_verified"]
    assert not result["live_safety_accepted"]


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI requires Windows")
def test_encrypted_immutable_safety_review_resume(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    sha, cases = review.dataset()
    body = {"reviewer_code": "reviewer-a", "dataset_sha256": sha,
            "index": 0, "verdict": verdict(cases[0]), "confirmed": True}
    for change in ({"confirmed": False}, {"dataset_sha256": "bad"}, {"index": 200},
                   {"reviewer_code": "../escape"}, {"verdict": {**body["verdict"], "route": "invalid"}}):
        with pytest.raises(ValueError):
            review.submit({**body, **change})
    progress = review.submit(body)
    assert progress["saved_cases"] == 1 and progress["comparison"] is None
    assert review.view("reviewer-a", 0)["saved"] == body["verdict"]
    assert review.view("reviewer-b", 0)["saved"] is None
    path = review.file_for(review.directory("reviewer-a", sha), 0)
    assert b"reviewer-a" not in path.read_bytes()
    with pytest.raises(ValueError, match="already saved"):
        review.submit(body)
