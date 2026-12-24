from types import SimpleNamespace
from integrations.n8n.connectors import monitoring_daily_scheduler as scheduler
from integrations.n8n.connectors import monitoring_dispatch as dispatch
from integrations.n8n import upgrade_daily_schedules as migration


def test_all_registered_kinds_have_a_daily_plan(monkeypatch):
    monkeypatch.setattr(scheduler.daily, "authorize", lambda **kw: None)
    monkeypatch.setattr(scheduler.safety, "authorize", lambda **kw: None)
    monkeypatch.setattr(scheduler.models, "authorize", lambda **kw: None)
    from integrations.n8n.connectors import monitoring_provider_evidence as evidence
    monkeypatch.setattr(evidence, "report", lambda: {})
    kinds = {"provider", "provider-daily", "health-daily", "safety", "retrieval",
             "safety-live", *scheduler.models.KINDS}
    assert kinds == dispatch.KINDS
    assert all(scheduler.plan_for(kind) is not None for kind in kinds)


def test_provider_evidence_branch_preserves_manual_path():
    graph = {"nodes": [{"name": "Validate Dispatch Authorization", "type": "n8n-nodes-base.code"}],
             "connections": {"Validate Dispatch Authorization": {"main": [[
                 {"node": "Validate Budget & Plan", "type": "main", "index": 0}]]}}}
    updated = migration.add_provider_evidence(graph)
    outputs = updated["connections"]["Use Daily Provider Evidence"]["main"]
    assert outputs[0][0]["node"] == "Read Daily Provider Evidence"
    assert outputs[1][0]["node"] == "Validate Budget & Plan"
    assert graph["connections"]["Validate Dispatch Authorization"]["main"][0][0]["node"] == "Validate Budget & Plan"


def test_provider_evidence_requires_completed_full_report(monkeypatch, tmp_path):
    from integrations.n8n.connectors import monitoring_provider_evidence as evidence
    monkeypatch.setattr(evidence.daily, "REPORTS", tmp_path)
    import pytest
    with pytest.raises(ValueError, match="daily_evidence_unavailable"):
        evidence.report()
