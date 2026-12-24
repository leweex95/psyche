from types import SimpleNamespace

from integrations.n8n.connectors import monitoring_daily_scheduler as scheduler


def test_tick_launches_one_due_workflow(monkeypatch):
    monkeypatch.setattr(scheduler.claims, "available", lambda kind: True)
    monkeypatch.setattr(scheduler, "plan_for", lambda kind: {"mode": kind, "authorized": True})
    calls = []
    monitor = SimpleNamespace(
        history=SimpleNamespace(registration=lambda: {
            "safety-live": {"id": "1", "schedule": True},
            "retrieval": {"id": "2", "schedule": True}}),
        workflows={"1": {"managed": True, "active": True, "graph": {"nodes": []}},
                   "2": {"managed": True, "active": True, "graph": {"nodes": []}}},
        launch=lambda body, **kw: calls.append(body))
    assert scheduler.tick(monitor) == ["retrieval", "safety-live"]
    assert len(calls) == 2 and calls[0]["workflow_id"] == "2"


def test_native_schedule_is_never_raced(monkeypatch):
    monkeypatch.setattr(scheduler.claims, "available", lambda _: True)
    monkeypatch.setattr(scheduler, "plan_for", lambda _: (_ for _ in ()).throw(AssertionError("unexpected")))
    monitor = SimpleNamespace(
        history=SimpleNamespace(registration=lambda: {"safety-live": {"id": "1", "schedule": True}}),
        workflows={"1": {"managed": True, "active": True,
                         "graph": {"nodes": [{"type": "n8n-nodes-base.scheduleTrigger"}]}}})
    assert scheduler.tick(monitor) == []
