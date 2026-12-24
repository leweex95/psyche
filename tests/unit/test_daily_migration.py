from types import SimpleNamespace
from integrations.n8n import upgrade_daily_schedules as migration


def test_published_version_preserves_workflow_resource_name(monkeypatch):
    graph = {"name": "Managed", "nodes": [], "connections": {}, "settings": {}}
    raw = {**graph, "id": "abc", "active": True,
           "activeVersion": {"name": None, "nodes": [], "connections": {}}}
    monkeypatch.setattr(migration.definitions, "fingerprint", lambda value: "digest")
    client = SimpleNamespace(workflows=lambda: ([raw], False), executions=lambda: ([], False))
    history = SimpleNamespace(registration=lambda: {"safety": {"id": "abc", "fingerprint": "digest"}})
    assert migration.upgrade(client, history) == ["safety"]
    captured = []
    original = migration.payload
    def capture(value):
        captured.append(value["name"])
        return original(value)
    monkeypatch.setattr(migration, "payload", capture)
    migration.upgrade(client, history)
    assert captured == ["Managed", "Managed"]

def test_provider_evidence_uses_an_n8n_expression():
    command = migration.provider_evidence_command()
    assert command.startswith("={{ ") and command.endswith(" }}")
    assert "String($execution.id)" in command
    assert "--execution-id=" in command
