"""Synthetic definition version evidence for the private monitor."""
from integrations.n8n.connectors import monitoring_direct as direct
from integrations.n8n.connectors import monitoring_workflows as definitions


def definition():
    return {"nodes": [{"id": "node1", "name": "Trigger", "type": "n8n-nodes-base.manualTrigger",
                       "typeVersion": 1, "parameters": {}}], "connections": {}}


def test_saved_definition_identity_and_change():
    import pytest
    row = {"id": "12", "workflow_id": "abc"}
    original = definition()
    changed = definition()
    changed["nodes"][0]["parameters"]["example"] = True
    raw = {"id": "12", "workflowId": "abc", "workflowData": original}
    assert direct.saved_fingerprint(raw, row) == definitions.fingerprint(original)
    assert direct.saved_fingerprint({**raw, "workflowData": changed}, row) != definitions.fingerprint(original)
    assert direct.saved_fingerprint({**raw, "workflowData": None}, row) is None
    with pytest.raises(ValueError):
        direct.saved_fingerprint({**raw, "workflowId": "other"}, row)


def test_versions_are_retained_by_workflow_id(tmp_path, monkeypatch):
    monkeypatch.setattr(direct, "ROOT", tmp_path)
    history = direct.History(tmp_path / "versions.sqlite3")
    first = definitions.fingerprint(definition())
    second = "a" * 64
    history.observe_versions([{"id": "abc", "fingerprint": first}])
    history.observe_versions([{"id": "abc", "fingerprint": second}])
    history.observe_versions([{"id": "abc", "fingerprint": first}])
    assert {v["fingerprint"] for v in history.versions("abc")} == {first, second}
    assert history.versions("other") == []

def test_modified_registered_definition_keeps_identity_without_trusted_controls(tmp_path, monkeypatch):
    monkeypatch.setattr(direct, "ROOT", tmp_path)
    monitor = direct.Monitor(5678, False, store=tmp_path / "versions.sqlite3")
    original = definition()
    trusted = definitions.fingerprint(original)
    monkeypatch.setattr(monitor.history, "registration", lambda: {
        "provider": {"id": "abc", "fingerprint": trusted, "schedule": False}
    })
    modified = definition()
    modified["nodes"][0]["parameters"]["changed"] = True
    entry = monitor.inventory([{**modified, "id": "abc", "name": "Synthetic", "active": True}])["abc"]
    assert entry["kind"] == "provider"
    assert not entry["managed"]
    assert entry["trusted_fingerprint"] == trusted
    assert entry["fingerprint"] != trusted
    row = {"id": "12", "workflow_id": "abc", "status": "success"}
    raw = {"id": "12", "workflowId": "abc", "workflowData": modified, "data": {}}
    detail = direct.project_detail(raw, row, entry, entry["kind"])
    assert detail["output"] is None
    assert detail["output_state"] == "restricted"
