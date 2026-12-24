from datetime import datetime, timedelta

import pytest

from integrations.n8n.connectors.monitoring_daily_acceptance import ZONE, audit, closed_window
from integrations.n8n.connectors.monitoring_model_evaluation import SUITE_COUNTS


NOW = datetime(2026, 12, 15, 8, tzinfo=ZONE)


def inputs():
    start, end = closed_window(NOW)
    sync = int(NOW.timestamp() * 1000)
    workflows = [{"id": str(i), "kind": "eval-" + suite, "managed": True,
                  "active": True, "schedule": True} for i, suite in enumerate(SUITE_COUNTS, 1)]
    runs = [{"id": str(i), "workflow_id": w["id"], "trigger": "trigger", "started_ms": start,
             "stopped_ms": end - 1, "status": "success", "output_available": True,
             "data_kind": "live", "decision": "measured"} for i, w in enumerate(workflows, 1)]
    return ({"connected": True, "last_sync_ms": sync, "limited": False, "workflows": workflows},
            {"connected": True, "last_sync_ms": sync, "discovery_limited": False,
             "history_at_capacity": False, "executions": runs})


def test_all_nine_suites_complete():
    report = audit(*inputs(), NOW)
    assert report["decision"] == "pass"
    assert report["completed_suites"] == 9
    assert report["completed_suite_cases"] == sum(SUITE_COUNTS.values())


@pytest.mark.parametrize(("updates", "expected"), [
    ({"trigger": "manual"}, "missing_scheduled_execution"),
    ({"status": "running", "stopped_ms": None}, "deadline_missed_running"),
    ({"status": "error"}, "execution_failed_or_unknown"),
    ({"output_available": False}, "terminal_evidence_incomplete"),
    ({"decision": "inconclusive"}, "terminal_evidence_incomplete"),
    ({"data_kind": "fixture"}, "terminal_evidence_incomplete"),
    ({"stopped_ms": int(NOW.timestamp() * 1000)}, "deadline_missed_or_unverified"),
])
def test_failure_is_not_completion(updates, expected):
    snapshot, operations = inputs()
    operations["executions"][0].update(updates)
    report = audit(snapshot, operations, NOW)
    assert report["decision"] == "not_verified"
    assert report["completed_suites"] == 8
    assert report["suites"][0]["status"] == expected


def test_stale_and_truncated_data_never_pass():
    snapshot, operations = inputs()
    operations["history_at_capacity"] = True
    assert audit(snapshot, operations, NOW)["completed_suites"] == 0
    operations["history_at_capacity"] = False
    assert audit(snapshot, operations, NOW + timedelta(minutes=2))["completed_suites"] == 0


def test_multiple_runs_and_disabled_schedule_never_pass():
    snapshot, operations = inputs()
    operations["executions"].append({**operations["executions"][0], "id": "100"})
    snapshot["workflows"][1]["active"] = False
    results = audit(snapshot, operations, NOW)["suites"]
    assert results[0]["status"] == "multiple_scheduled_executions"
    assert results[1]["status"] == "schedule_not_enabled"


def test_dst_window_and_before_schedule():
    start, end = closed_window(datetime(2026, 3, 29, 8, tzinfo=ZONE))
    assert end - start == 23 * 3600 * 1000
    start, end = closed_window(datetime(2026, 10, 25, 8, tzinfo=ZONE))
    assert end - start == 25 * 3600 * 1000
    assert closed_window(datetime(2026, 12, 15, 2, tzinfo=ZONE)) == closed_window(
        datetime(2026, 12, 14, 8, tzinfo=ZONE))


def test_cli_collects_ninth_terminal_report_without_launching():
    from integrations.n8n.connectors.monitoring_daily_acceptance import collect_audit

    snapshot, operations = inputs()
    operations["executions"][-1]["output_available"] = False
    operations["executions"][-1]["data_kind"] = None
    operations["executions"][-1]["decision"] = None
    calls = []

    class Monitor:
        def snapshot(self):
            return snapshot
        def operations(self):
            return operations
        def sync(self, *, priority_ids):
            calls.append(priority_ids)
            operations["executions"][-1].update(
                output_available=True, data_kind="live", decision="measured")

    result = collect_audit(Monitor(), clock=lambda: NOW)
    assert result["decision"] == "pass"
    assert calls == [[operations["executions"][-1]["id"]]]


def test_cli_bounded_read_only_refresh_never_hides_missing_or_invalid_evidence():
    from integrations.n8n.connectors.monitoring_daily_acceptance import collect_audit

    snapshot, operations = inputs()
    operations["executions"][0]["output_available"] = False
    operations["executions"][1]["trigger"] = "manual"
    calls = []

    class Monitor:
        def snapshot(self):
            return snapshot
        def operations(self):
            return operations
        def sync(self, *, priority_ids):
            calls.append(priority_ids)

    result = collect_audit(Monitor(), clock=lambda: NOW)
    assert result["decision"] == "not_verified"
    assert result["completed_suites"] == 7
    assert calls == [[operations["executions"][0]["id"]]] * 2


def test_detail_polling_rotates_failed_recent_executions_and_prioritizes_known_ids(tmp_path, monkeypatch):
    from integrations.n8n.connectors import monitoring_direct as direct
    from integrations.n8n.connectors import monitoring_workflows as managed

    # Keep the temporary test store inside the test-only allowed root.
    monkeypatch.setattr(direct, "ROOT", tmp_path)
    workflow = managed.original("provider")
    workflow.update(id="abc", active=False)
    calls = []

    class Client:
        def workflows(self):
            return [workflow], False
        def executions(self):
            return [{"id": str(i), "workflowId": "abc", "status": "success", "mode": "trigger",
                     "startedAt": "2026-12-15T00:00:00Z"} for i in range(1, 13)], False
        def execution(self, eid):
            calls.append(eid)
            raise ValueError("synthetic unavailable detail")

    monitor = direct.Monitor(5678, False, store=tmp_path / "history.sqlite3")
    monitor.client = Client()
    monitor.sync()
    assert len(calls) == direct.MAX_DETAIL_FETCHES
    first = set(calls)
    monitor.sync()
    assert len(calls) == 2 * direct.MAX_DETAIL_FETCHES
    assert set(calls) == {str(i) for i in range(1, 13)}
    assert len(set(calls[direct.MAX_DETAIL_FETCHES:]) - first) == 4
    before = len(calls)
    monitor.sync(priority_ids=["1", "unknown"])
    assert calls[before] == "1"
    assert "unknown" not in calls
    assert len(monitor._detail_last_attempt) <= 12

def test_coordinator_webhooks_require_correlated_scheduled_ids():
    snapshot, operations = inputs()
    start = int(datetime(2026, 12, 14, tzinfo=ZONE).timestamp() * 1000)
    end = int(datetime(2026, 12, 15, tzinfo=ZONE).timestamp() * 1000)
    for row in operations["executions"]:
        row.update(trigger="webhook", started_ms=start, stopped_ms=end - 1)
    operations["scheduled_execution_ids"] = [row["id"] for row in operations["executions"]]
    assert audit(snapshot, operations, NOW)["decision"] == "pass"
    operations["scheduled_execution_ids"].pop()
    assert audit(snapshot, operations, NOW)["suites"][-1]["status"] == "missing_scheduled_execution"
