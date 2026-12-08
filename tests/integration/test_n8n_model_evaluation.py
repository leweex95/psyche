"""CI-only native model evaluation safety and evidence tests."""
import json

import pytest

from integrations.n8n.connectors import monitoring_dispatch as dispatch
from integrations.n8n.connectors import monitoring_model_evaluation as model
from integrations.n8n.connectors import monitoring_workflows as workflows


@pytest.mark.parametrize("suite", sorted(model.SUITE_COUNTS))
def test_native_exports_and_frozen_case_counts(suite):
    kind = "eval-" + suite
    assert len(model.frozen(suite)[1]) == model.SUITE_COUNTS[suite]
    original = workflows.original(kind)
    assert workflows.classify(original) == kind
    assert any(n["name"] == "Execute Real Evaluation Cases" for n in original["nodes"])
    managed = workflows.make_workflow(kind, "psyche-monitor-" + "a" * 64, True)
    nodes = {n["name"]: n for n in managed["nodes"]}
    assert "Daily TextGenHub Evaluation" in nodes
    assert nodes["Execute Real Evaluation Cases"]["parameters"]["executeOnce"] is False
    assert "--suite=" + suite + " " in nodes["Plan Model Evaluation"]["parameters"]["jsCode"]
    assert "liveAuthorized" in nodes["Plan Model Evaluation"]["parameters"]["jsCode"]


def test_native_browser_authorization_is_fail_closed(monkeypatch):
    monkeypatch.delenv("PSYCHE_N8N_TEXTGENHUB", raising=False)
    monkeypatch.setattr(model, "configuration", lambda: pytest.fail("configuration read before authorization"))
    for suite in model.SUITE_COUNTS:
        with pytest.raises(ValueError, match="textgenhub_host_opt_in_required"):
            model.prepare(suite, "n8n-eval-" + suite + "-42-1760000000000")
        with pytest.raises(ValueError, match="textgenhub_host_opt_in_required"):
            dispatch.resolve("eval-" + suite, "offline", "42")
    monkeypatch.setenv("PSYCHE_N8N_TEXTGENHUB", "1")
    monkeypatch.delenv("PSYCHE_N8N_TEXTGENHUB_UNATTENDED", raising=False)
    with pytest.raises(ValueError, match="textgenhub_unattended_opt_in_required"):
        dispatch.resolve("eval-conversation", "offline", "42")


def test_case_projection_and_attempt_provenance():
    run_id = "n8n-eval-conversation-42-1760000000000"
    row = model.initial(run_id, 0)
    row["attempts"].append({"index": 0, "status": "indeterminate", "started_ms": 1000, "duration_ms": None})
    assert model.clean_case(row, run_id, 0)["attempts"][0]["status"] == "indeterminate"
    with pytest.raises(ValueError):
        model.clean_case({**row, "status": "completed", "duration_ms": 2}, run_id, 0)
    metric = {"name": "visible_response_coverage", "unit": "ratio", "evidence_class": "deterministic_assertion",
              "status": "measured", "value": 0.5, "aggregation": "weighted_ratio",
              "numerator": 1, "denominator": 2, "raw_response": "test-only"}
    clean = model.project_metrics([metric])
    assert "test-only" not in json.dumps(clean)
    with pytest.raises(ValueError):
        model.project_metrics([{**metric, "name": "private_arbitrary_content"}])
    with pytest.raises(ValueError):
        model.project_metrics([{**metric, "value": 2}])
    with pytest.raises(ValueError):
        model.run_path("conversation", "n8n-eval-consolidation-42-1760000000000")


def test_shared_exclusive_browser_lease(tmp_path, monkeypatch):
    monkeypatch.setattr(model, "ROOT", tmp_path)
    monkeypatch.setattr(model, "CLAIM", tmp_path / "evals/results/n8n-live-safety/active.json")
    claim = model.claim_path()
    claim.parent.mkdir(parents=True)
    model.exclusive(claim, {"run_id": "first"})
    with pytest.raises(FileExistsError):
        model.exclusive(claim, {"run_id": "second"})
    assert model.read(claim) == {"run_id": "first"}
