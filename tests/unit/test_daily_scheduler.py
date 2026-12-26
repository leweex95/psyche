from types import SimpleNamespace
from datetime import datetime, timedelta, timezone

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


def test_provider_only_seeds_and_dispatches_once_per_utc_day(tmp_path, monkeypatch):
    ledger = tmp_path / "claims.sqlite3"
    monkeypatch.setattr(scheduler.claims, "DB", ledger)
    monkeypatch.setattr(scheduler.daily, "authorize", lambda **kw: None)
    registrations = {"provider-daily": {"id": "1", "schedule": True},
                     "safety-live": {"id": "2", "schedule": True}}
    monitor = SimpleNamespace(
        history=SimpleNamespace(registration=lambda: registrations),
        client=SimpleNamespace(executions=lambda: ([], False)),
        workflows={wid: {"managed": True, "active": True, "graph": {"nodes": []}}
                   for wid in ("1", "2")})
    scheduler.initialize_claims(monitor)
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(scheduler.claims, "today",
                        lambda kind, now=None: clock[0].date().isoformat())
    clock = [now]
    calls = []

    def launch(body, **kwargs):
        assert kwargs["queued"] is True
        scheduler.claims.reserve("provider-daily", "ticket")
        calls.append(body)

    monitor.launch = launch
    assert scheduler.tick(monitor, provider_only=True) == ["provider-daily"]
    assert scheduler.tick(monitor, provider_only=True) == []
    clock[0] += timedelta(days=1)
    assert scheduler.tick(monitor, provider_only=True) == ["provider-daily"]
    assert [call["workflow_id"] for call in calls] == ["1", "1"]


def test_initialization_rejects_incomplete_history(tmp_path, monkeypatch):
    import pytest
    monkeypatch.setattr(scheduler.claims, "DB", tmp_path / "claims.sqlite3")
    monitor = SimpleNamespace(client=SimpleNamespace(executions=lambda: ([], True)))
    with pytest.raises(ValueError, match="complete_execution_history_required"):
        scheduler.initialize_claims(monitor)
    assert not scheduler.claims.DB.exists()
