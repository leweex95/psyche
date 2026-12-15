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
