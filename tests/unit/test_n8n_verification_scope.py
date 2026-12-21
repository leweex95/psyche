import json

import pytest

from integrations.n8n.connectors import monitoring_dispatch as dispatch
from integrations.n8n.connectors import monitoring_model_evaluation as model
from integrations.n8n.connectors import monitoring_workflows as workflows
from integrations.n8n.connectors import monitoring_live_safety as safety
from integrations.n8n import upgrade_verification_scope as migration


@pytest.mark.parametrize("kind", ["safety", "retrieval", "safety-live", *sorted(model.KINDS)])
def test_managed_planners_accept_only_named_scopes(kind):
    graph = workflows.make_workflow(kind, "psyche-monitor-" + "a" * 64, False)
    nodes = {n["name"]: n["parameters"] for n in graph["nodes"]}
    planners = [n for n in nodes.values() if "verificationScope" in n.get("jsCode", "")]
    assert len(planners) == 1
    code = planners[0]["jsCode"]
    assert "['reduced','full'].includes(scope)" in code
    assert workflows.supports_verification_scope(graph)
    assert not workflows.supports_verification_scope(workflows.original(kind))
    if kind.startswith("eval-") or kind == "safety-live":
        assert "--scope=" in code
        assert any("p.scope==='reduced'?1:" in n.get("jsCode", "") for n in nodes.values())
    elif kind == "retrieval":
        assert "--scope=" in code
    else:
        assert "modes.slice(0,1)" in code


def test_reduced_contracts_preserve_full_workload_identity():
    full = model.contract("conversation", "n8n-eval-conversation-42-1760000000000")
    reduced = model.contract("conversation", full["run_id"], "reduced")
    assert full["case_count"] == 31 and reduced["case_count"] == 1
    assert reduced["full_case_count"] == 31
    assert reduced["dataset_sha256"] == full["dataset_sha256"]
    assert reduced["max_case_attempts"] == reduced["max_run_attempts"] == 8
    assert safety.manifest_for("n8n-live-safety-42-1760000000000", "reduced")["case_count"] == 1


def test_scoped_dispatch_is_one_use_and_rejects_unknown_scope(tmp_path, monkeypatch):
    monkeypatch.setattr(dispatch, "TICKETS", tmp_path)
    # Ticket paths are restricted to the repository root.
    monkeypatch.setattr(dispatch, "ROOT", tmp_path)
    ticket = "a" * 32
    with pytest.raises(ValueError):
        dispatch.issue(ticket, "safety", {"scope": "unlimited"})
    dispatch.issue(ticket, "safety", {"scope": "reduced"})
    result = dispatch.resolve("safety", ticket, "42")
    assert result["verificationScope"] == "reduced" and result["config"] is None
    with pytest.raises(FileExistsError):
        dispatch.resolve("safety", ticket, "42")


def test_upgrade_plans_without_writes_and_rejects_modified_graph():
    graph = workflows.make_workflow("retrieval", "psyche-monitor-" + "a" * 64, False)
    graph.update(id="abc123", active=True)
    for node in graph["nodes"]:
        params = node.get("parameters", {})
        if "verificationScope" in params.get("jsCode", ""):
            params["jsCode"] = "legacy planner"

    class Client:
        def workflows(self):
            return [graph], False

        def executions(self):
            return [], False

    class History:
        def registration(self):
            return {"retrieval": {"id": "abc123", "fingerprint": workflows.fingerprint(graph),
                                  "capability": "psyche-monitor-" + "a" * 64, "schedule": False}}

    assert migration.upgrade(Client(), History()) == ["retrieval"]

    class ChangedHistory:
        def registration(self):
            return {"retrieval": {"id": "abc123", "fingerprint": "0" * 64}}

    with pytest.raises(ValueError, match="registered graph changed"):
        migration.upgrade(Client(), ChangedHistory())
