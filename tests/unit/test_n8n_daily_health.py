from integrations.n8n.connectors import monitoring_daily_health as health
from integrations.n8n.connectors import monitoring_workflows as workflows

import pytest


def inventory(now):
    return {"connected": True, "last_sync_ms": now, "limited": False, "workflows": [
        {"kind": kind, "active": True, "managed": True, "fingerprint": "abc",
         "schedule": False, "latest": {"id": "123", "status": "success", "stopped_ms": now - 1000,
                    "workflow_fingerprint": "abc", "output_available": True, "decision": "measured"}}
        for kind in sorted(health.EXPECTED)
    ]}


def test_health_distinguishes_stale_failed_and_unverified():
    now = 1_800_000_000_000
    snapshot = inventory(now)
    snapshot["workflows"][0]["latest"]["stopped_ms"] = now - 8 * 86_400_000
    snapshot["workflows"][1]["latest"]["status"] = "error"
    snapshot["workflows"][2]["latest"]["workflow_fingerprint"] = "old"
    report = health.audit(snapshot, now, 7)
    assert [r["state"] for r in report["workflows"][:3]] == ["stale", "failed", "unverified"]
    assert report["provider_calls"] == 0


def test_unavailable_inventory_never_reports_healthy():
    report = health.audit({"connected": False}, 1_800_000_000_000, 7)
    assert {r["state"] for r in report["workflows"]} == {"inventory_unavailable"}


def test_health_workflow_requires_schedule_and_has_daily_trigger():
    capability = "psyche-monitor-" + "a" * 64
    with pytest.raises(ValueError):
        workflows.make_workflow("health-daily", capability, False)
    workflow = workflows.make_workflow("health-daily", capability, True)
    schedules = [n for n in workflow["nodes"] if n["type"] == "n8n-nodes-base.scheduleTrigger"]
    # The local coordinator owns daily scheduling.
    assert not schedules
    for kind in ("eval-conversation", "safety-live"):
        graph = workflows.make_workflow(kind, capability, True)
        assert not any(n["type"] == "n8n-nodes-base.scheduleTrigger" for n in graph["nodes"])
