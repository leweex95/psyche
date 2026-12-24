import runpy
from pathlib import Path

from integrations.n8n.connectors import monitoring_direct as direct
import pytest


def test_execution_history_projection_contract():
    fixture = runpy.run_path(str(Path(__file__).parents[1] / "fixtures" / "execution_history_contract.py"))
    rows = {r["summary"]["id"]: r for r in fixture["projections"]()}
    assert rows["46"]["summary"]["status"] == "success"
    assert rows["46"]["summary"]["decision"] == "inconclusive"
    iterations = next(n for n in rows["46"]["inspection"]["detail"]["node_iterations"] if n["total"] == 22)
    assert iterations["truncated"] and len(iterations["iterations"]) == direct.MAX_NODE_ITERATIONS
    assert [t["index"] for t in iterations["iterations"]] == list(range(2, 22))
    assert rows["45"]["summary"]["decision"] is None
    assert any(n["status"] == "failed" for n in rows["45"]["inspection"]["detail"]["nodes"])
    for eid, decision in (("53", "attention_required"), ("54", "pass")):
        detail = rows[eid]["inspection"]["detail"]
        assert detail["daily_provider"]["execution_id"] == eid
        assert detail["daily_provider"]["decision"] == rows[eid]["summary"]["decision"] == decision
        assert detail["output_state"] == "validated"


def test_retained_removed_workflow_remains_readable(tmp_path, monkeypatch):
    monkeypatch.setattr(direct, "ROOT", tmp_path)
    monitor = direct.Monitor(5678, False, store=tmp_path / "history.sqlite3")
    monitor.client = object()
    monitor.last = 1760000000000
    monitor.error = None
    row = {"id": "45", "workflow_id": "removed", "status": "crashed", "trigger": "manual",
           "started_ms": 1760000000000, "stopped_ms": 1760000001000}
    monitor.history.upsert(row)
    assert monitor.operations()["executions"][0]["id"] == "45"
    assert monitor.history_for("removed")[0]["id"] == "45"
    assert monitor.inspect("45")["workflow_id"] == "removed"
    with pytest.raises(ValueError):
        monitor.history_for("not-retained")
    with pytest.raises(ValueError):
        monitor.inspect("46")
    monitor.disconnect()
    assert monitor.operations()["executions"] == []
    with pytest.raises(ValueError):
        monitor.history_for("removed")
    with pytest.raises(ValueError):
        monitor.inspect("45")
