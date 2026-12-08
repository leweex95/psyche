"""Metadata-only telemetry from the owned n8n 2.8.4 event log.

Never read an interactive n8n database or forward event payloads. Node "finished"
is evidence of a node end, not a provider-success assertion.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime
from pathlib import Path

from integrations.n8n.connectors import provider_benchmark as benchmark

EVENT_LOG = "psycheMonitoringEvents.log"
MAX_LOG_BYTES = 2_000_000
FINAL_PROBE_STATES = {"passed", "failed", "unsupported", "blocked", "executor_error", "indeterminate"}
EVENTS = {
    "n8n.workflow.started", "n8n.workflow.success", "n8n.workflow.failed",
    "n8n.node.started", "n8n.node.finished",
}


def epoch_ms(value) -> int | None:
    if not isinstance(value, str) or len(value) > 40:
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            return None
        result = int(stamp.timestamp() * 1000)
        return result if 0 < result < 8_640_000_000_000_000 else None
    except (ValueError, OverflowError, OSError):
        return None


def event_trace(path: Path, workflow: dict, execution_filter: str | None = None) -> dict:
    nodes = {
        node["id"]: {"id": node["id"], "name": node["name"], "type": node["type"].rsplit(".", 1)[-1],
                     "status": "unobserved", "started_ms": None, "finished_ms": None}
        for node in workflow["nodes"] if not node["type"].endswith(".stickyNote")
    }
    names = {node["name"]: node["id"] for node in nodes.values()}
    edges = [
        {"from": names[source], "to": names[edge["node"]], "output": index}
        for source, connection in workflow["connections"].items() if source in names
        for index, output in enumerate(connection.get("main", []))
        for edge in output if edge["node"] in names
    ]
    state = "unobserved"
    execution_id = None
    last_event_ms = None
    available = False
    seen = set()
    try:
        if path.is_file() and not path.is_symlink() and (execution_filter is not None or path.stat().st_size <= MAX_LOG_BYTES):
            with path.open("rb") as file:
                start = max(0, path.stat().st_size - MAX_LOG_BYTES) if execution_filter is not None else 0
                file.seek(start)
                if start:
                    file.readline()
                raw = file.read(MAX_LOG_BYTES + 1)
            if len(raw) > MAX_LOG_BYTES:
                raw = b""
            else:
                available = True
            for line in raw.splitlines():
                try:
                    event = json.loads(line)
                    if not isinstance(event, dict):
                        continue
                    kind = event.get("eventName")
                    payload = event.get("payload")
                    if kind not in EVENTS or not isinstance(payload, dict) or payload.get("workflowId") != workflow["id"]:
                        continue
                    eid = payload.get("executionId")
                    stamp = epoch_ms(event.get("ts"))
                    if not isinstance(eid, str) or not re.fullmatch(r"[0-9]{1,20}", eid) or stamp is None:
                        continue
                    if execution_filter is not None and eid != execution_filter:
                        continue
                    if execution_id is None:
                        if kind != "n8n.workflow.started" and execution_filter is None:
                            continue
                        execution_id = eid
                    if eid != execution_id:
                        continue
                    event_id = event.get("id")
                    if isinstance(event_id, str):
                        if event_id in seen:
                            continue
                        seen.add(event_id)
                    if kind == "n8n.workflow.started":
                        if state == "unobserved":
                            state = "running"
                    elif kind == "n8n.workflow.success":
                        state = "completed"
                    elif kind == "n8n.workflow.failed":
                        state = "failed"
                        failed = names.get(payload.get("lastNodeExecuted"))
                        if failed:
                            nodes[failed]["status"] = "failed"
                    else:
                        node = nodes.get(payload.get("nodeId"))
                        if node is None or payload.get("nodeName") != node["name"]:
                            continue
                        if kind == "n8n.node.started":
                            if node["started_ms"] is None:
                                node["started_ms"] = stamp
                            if node["status"] == "unobserved":
                                node["status"] = "running"
                        elif node["status"] != "failed":
                            node["status"] = "finished"
                            node["finished_ms"] = stamp
                    last_event_ms = max(last_event_ms or stamp, stamp)
                except (ValueError, TypeError, KeyError):
                    # Ignore partial lines and unrelated/invalid records, never echo them.
                    continue
    except OSError:
        pass
    return {"source": "n8n_event_bus", "available": available, "execution_id": execution_id,
            "state": state, "last_event_ms": last_event_ms, "nodes": list(nodes.values()), "edges": edges}


def probe_snapshot(plan: dict) -> list[dict]:
    directory = benchmark.run_path(plan["run_id"]) / "probes"
    safe = directory.is_dir() and not directory.is_symlink() and directory.resolve().is_relative_to(benchmark.ROOT.resolve())
    rows = []
    for job in benchmark.jobs_for(plan):
        index = job["index"]
        row = {"index": index, "profile": job["profile"]["id"], "probe": job["probe"],
               "repetition": job["repetition"], "status": "unobserved"}
        path = directory / f"{index:04}.json"
        try:
            if safe and path.is_file() and not path.is_symlink() and path.stat().st_size <= 16_384:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if (isinstance(raw, dict) and raw.get("run_id") == plan["run_id"] and raw.get("index") == index
                        and raw.get("profile_id") == row["profile"] and raw.get("probe") == row["probe"]
                        and raw.get("repetition") == row["repetition"]
                        and raw.get("status") in FINAL_PROBE_STATES | {"running"}):
                    row["status"] = raw["status"]
        except (OSError, ValueError, TypeError):
            pass
        rows.append(row)
    return rows


def snapshot(path: Path, workflow: dict, plan: dict) -> dict:
    return {"schema_version": 1, "run_id": plan["run_id"], "observed_ms": time.time_ns() // 1_000_000,
            **event_trace(path, workflow), "probes": probe_snapshot(plan)}
