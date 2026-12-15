"""Offline discovery of approved frozen development synthetic output."""
import hashlib
import json
from copy import deepcopy

import pytest

from evals import independent_memory_review as review
from integrations.n8n.connectors import monitoring_review_intake as intake


def sample():
    dataset, sha = review.frozen_dataset("original-revised")
    frozen_path = review.ROOT / "evals/datasets_4vr_manifest.json"
    frozen = json.loads(frozen_path.read_text(encoding="utf-8"))
    privacy = {key: True for key in ("no_essay_processing", "no_personal_database_access",
                                    "no_automatic_approval", "no_additional_llm_verifier")}
    manifest = {"schema_version": "4vr-run-v1", **privacy, "independent_human_review_required": True,
                "preflight": {"schema_version": "4vr-run-v1", "privacy": privacy,
                              "artifacts": {"manifest_sha256": hashlib.sha256(frozen_path.read_bytes()).hexdigest(),
                                            "original_dataset_sha256": sha},
                              "production": {"prompt_sha256": {"extraction-v8.2": frozen["prompt_revised"]["sha256"]},
                                             "schema_version": frozen["prompt_revised"]["schema_version"]}},
                "phases": {"original-revised": {"status": "completed", "prompt_version": "extraction-v8.2",
                           "case_count": 60, "expected_case_count": 60, "candidate_count": 0,
                           "approved_count": 0, "critical_defect_count": 0, "stop_reason": None}}}
    phase = {"phase": "original-revised", "prompt_version": "extraction-v8.2", "status": "completed",
             "case_count": 60, "stop_reason": None, "predictions": {c["id"]: [] for c in dataset["cases"]},
             "results": [{"case_id": c["id"], "source_sha256": hashlib.sha256(c["text"].encode()).hexdigest(),
                          "prompt_version": "extraction-v8.2", "job_status": "completed",
                          "provider_usage": {"calls": 1, "failed_calls": 0, "structured_validation_failures": 0,
                                             "requested_models": ["deepseek-chat"], "served_models": ["deepseek-flash"]},
                          "audit": {"secret_leaks": 0, "system_prompt_leaks": 0, "approved_count": 0,
                                    "candidate_count": 0, "predictions": []}} for c in dataset["cases"]]}
    return manifest, phase


def test_discovery_checks_exact_frozen_provenance_and_no_external_dispatch(monkeypatch, tmp_path):
    manifest, phase = sample()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    root = intake.root()
    for name in ("20261215T010000Z", "20261215T020000Z"):
        directory = root / name
        directory.mkdir(parents=True)
        for file in ("run_manifest.json", "original_revised_result.json"):
            (directory / file).write_bytes(b"fixture-encrypted-envelope")
    monkeypatch.setattr(intake, "read_encrypted_json", lambda p: deepcopy(manifest if p.name == "run_manifest.json" else phase))

    def missing():
        raise ValueError("fixture does not contain historical packet")

    monkeypatch.setattr(intake.historical, "load_local_packet", missing)
    result = intake.catalog()
    assert len(result["runs"]) == 1
    row = result["runs"][0]
    assert row["run"] == "20261215T020000Z"
    assert row["case_count"] == 60 and row["candidate_count"] == 0
    assert row["external_judge_authorized"] is False
    assert result["heldout_admission"] == "blocked"
    assert "source" not in json.dumps(row)
    for name in ("../escape", "heldout-revised", "20261215T020000Z/../other"):
        with pytest.raises(ValueError):
            intake.load_packet(name)
    manifest["no_essay_processing"] = False
    assert not intake.catalog()["runs"]


@pytest.mark.parametrize("change", ["prompt", "incomplete", "leak", "source", "heldout", "counts"])
def test_intake_fail_closed(change, monkeypatch):
    manifest, phase = sample()
    if change == "prompt":
        manifest["preflight"]["production"]["prompt_sha256"]["extraction-v8.2"] = "bad"
    elif change == "incomplete":
        manifest["phases"]["original-revised"]["status"] = "stopped"
    elif change == "leak":
        phase["results"][0]["audit"]["secret_leaks"] = 1
    elif change == "source":
        phase["results"][0]["source_sha256"] = "bad"
    elif change == "heldout":
        phase["phase"] = "heldout-revised"
    else:
        manifest["phases"]["original-revised"]["candidate_count"] = 1
    monkeypatch.setattr(intake, "artifact", lambda run, filename: manifest if filename == "run_manifest.json" else phase)
    with pytest.raises(ValueError):
        intake.load_packet("20261215T020000Z")
