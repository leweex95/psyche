"""Read-only daily acceptance audit for the nine native TextGenHub suites.

No workflow launch, retry, lease release, or paid provider call is performed.
The most recent *closed* 03:00 Budapest-to-03:00 schedule window is audited.
A missing run is never counted as completed; incomplete discovery is explicit.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from integrations.n8n.connectors.monitoring_model_evaluation import SUITE_COUNTS

ZONE = ZoneInfo("Europe/Budapest")


def closed_window(now: datetime) -> tuple[int, int]:
    if now.tzinfo is None:
        raise ValueError("timezone-aware time required")
    local = now.astimezone(ZONE)
    end_date = local.date() if local.time() >= time(3) else local.date() - timedelta(days=1)
    start = datetime.combine(end_date - timedelta(days=1), time(3), ZONE)
    end = datetime.combine(end_date, time(3), ZONE)
    return int(start.timestamp() * 1000), int(end.timestamp() * 1000)


def audit(snapshot: dict, operations: dict, now: datetime) -> dict:
    start, end = closed_window(now)
    if "scheduled_execution_ids" in operations:
        # Coordinator claims use Budapest calendar days.
        local = now.astimezone(ZONE)
        end_dt = datetime.combine(local.date(), time.min, ZONE)
        start_dt = datetime.combine(local.date() - timedelta(days=1), time.min, ZONE)
        start, end = int(start_dt.timestamp() * 1000), int(end_dt.timestamp() * 1000)
    scheduled_ids = set(operations.get("scheduled_execution_ids", ()))
    current = int(now.timestamp() * 1000)
    sync = operations.get("last_sync_ms")
    fresh = (snapshot.get("connected") is True
             and operations.get("connected") is True
             and type(sync) is int and end <= sync <= current
             and current - sync <= 60_000
             and snapshot.get("last_sync_ms") == sync)
    complete_discovery = (fresh and snapshot.get("limited") is False
                          and operations.get("discovery_limited") is False
                          and operations.get("history_at_capacity") is False)
    workflows = snapshot.get("workflows", [])
    executions = operations.get("executions", [])
    results = []
    for suite, expected in SUITE_COUNTS.items():
        candidates = [w for w in workflows if w.get("kind") == "eval-" + suite
                      and w.get("managed") is True]
        row = {"suite": suite, "expected_cases": expected, "workflow_id": None,
               "scheduled_executions": [], "status": "unavailable"}
        if not fresh:
            pass
        elif len(candidates) != 1:
            row["status"] = ("not_installed" if not candidates and complete_discovery
                             else "ambiguous_or_incomplete_inventory")
        else:
            workflow = candidates[0]
            row["workflow_id"] = workflow["id"]
            observed = [r for r in executions if r.get("workflow_id") == workflow["id"]
                        and (r.get("trigger") == "trigger" or r.get("id") in scheduled_ids)
                        and type(r.get("started_ms")) is int
                        and start <= r["started_ms"] < end]
            row["scheduled_executions"] = sorted(r["id"] for r in observed)
            if workflow.get("active") is not True or workflow.get("schedule") is not True:
                row["status"] = "schedule_not_enabled"
            elif not complete_discovery:
                row["status"] = "incomplete_discovery"
            elif not observed:
                row["status"] = "missing_scheduled_execution"
            elif len(observed) != 1:
                row["status"] = "multiple_scheduled_executions"
            else:
                r = observed[0]
                stopped = r.get("stopped_ms")
                if r.get("status") in {"new", "running", "waiting"}:
                    row["status"] = "deadline_missed_running"
                elif r.get("status") != "success":
                    row["status"] = "execution_failed_or_unknown"
                elif type(stopped) is not int or not r["started_ms"] <= stopped < end:
                    row["status"] = "deadline_missed_or_unverified"
                elif (r.get("output_available") is not True or r.get("data_kind") != "live"
                      or r.get("decision") != "measured"):
                    row["status"] = "terminal_evidence_incomplete"
                else:
                    row["status"] = "completed"
        results.append(row)
    completed = sum(r["status"] == "completed" for r in results)
    return {"schema_version": 1, "window_start_ms": start, "window_end_ms": end,
            "timezone": str(ZONE), "last_sync_ms": sync, "discovery_complete": complete_discovery,
            "expected_suites": len(results), "completed_suites": completed,
            "expected_cases": sum(SUITE_COUNTS.values()),
            "completed_suite_cases": sum(r["expected_cases"] for r in results if r["status"] == "completed"),
            "decision": "pass" if completed == len(results) else "not_verified",
            "suites": results}


def collect_audit(monitor, *, clock=None):
    """Refresh missing terminal evidence in at most two additional GET-only polls.

    The initial connect performs one bounded sync. Nine suites can exceed that
    sync's eight-detail limit. Prioritize only discovered scheduled execution
    IDs with incomplete evidence; never launch or retry an execution.
    """
    clock = clock or (lambda: datetime.now(ZONE))
    result = audit(monitor.snapshot(), monitor.operations(), clock())
    for _ in range(2):
        missing = [eid for row in result["suites"]
                   if row["status"] == "terminal_evidence_incomplete"
                   for eid in row["scheduled_executions"]]
        if not missing:
            break
        monitor.sync(priority_ids=missing)
        result = audit(monitor.snapshot(), monitor.operations(), clock())
    return result


def main() -> int:
    from integrations.n8n.connectors.monitoring_direct import Monitor

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=5678)
    args = parser.parse_args()
    monitor = Monitor(args.port, allow_live=False)
    try:
        key = os.environ.get("PSYCHE_N8N_API_KEY") or getpass.getpass("Local n8n API key: ")
        monitor.connect(key)
        result = collect_audit(monitor)
        print(json.dumps(result, allow_nan=False))
        return 0 if result["decision"] == "pass" else 1
    except Exception:
        print(json.dumps({"decision": "not_verified", "error": "audit_unavailable"}))
        return 2
    finally:
        monitor.disconnect()


if __name__ == "__main__":
    raise SystemExit(main())
