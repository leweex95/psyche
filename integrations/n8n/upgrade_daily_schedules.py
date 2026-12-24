"""Plan migration from native cron triggers to the local daily coordinator."""
import argparse
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from integrations.n8n.connectors import monitoring_daily_claim as claims
from integrations.n8n.connectors import monitoring_direct as direct
from integrations.n8n.connectors import monitoring_workflows as definitions


def remove_schedules(graph):
    removed = {n["name"] for n in graph["nodes"] if n["type"] == "n8n-nodes-base.scheduleTrigger"}
    if removed:
        removed.update({"Inspect Provider Catch-up", "Run Only If Provider Day Missed"})
    connections = {}
    for source, outputs in graph["connections"].items():
        if source in removed:
            continue
        connections[source] = {port: [[edge for edge in group if edge["node"] not in removed]
                                     for group in groups] for port, groups in outputs.items()}
    return {**graph, "nodes": [n for n in graph["nodes"] if n["name"] not in removed], "connections": connections}


def payload(graph):
    allowed = {"executionOrder", "saveManualExecutions", "saveExecutionProgress", "saveDataErrorExecution",
               "saveDataSuccessExecution", "timezone", "callerPolicy"}
    return {**{k: graph[k] for k in ("name", "nodes", "connections")},
            "settings": {**{k: v for k, v in graph.get("settings", {}).items() if k in allowed},
                         "timezone": "Europe/Budapest"}}


def upgrade(client, history, *, apply=False, claim_path=None):
    raw, limited = client.workflows()
    executions, limited_runs = client.executions()
    rows = [direct.metadata(e) for e in executions]
    if limited or limited_runs or any(r["status"] in {"new", "running", "waiting", "unknown"} for r in rows):
        raise ValueError("complete_idle_inventory_required")
    by_id = {w["id"]: w for w in raw}
    work, records = [], []
    for kind, reg in history.registration().items():
        if kind == "provider":
            continue  # Legacy benchmark requires hard output caps unavailable in TextGenHub.
        current = by_id.get(reg["id"])
        if not current or current.get("active") is not True:
            raise ValueError("managed_workflow_unavailable")
        graph = {**current, **direct.active_graph(current)}
        if definitions.fingerprint(graph) != reg["fingerprint"]:
            raise ValueError("managed_workflow_changed")
        for row in rows:
            if row["workflow_id"] == reg["id"]:
                if row["started_ms"] is None:
                    raise ValueError("execution_time_unavailable")
                records.append((kind, row["started_ms"], row["id"]))
        work.append((kind, reg, payload(graph), payload(remove_schedules(graph))))
    if not apply:
        return [kind for kind, *_ in work]
    backup = direct.STORE / ("daily-schedule-upgrade-" + str(time.time_ns()))
    backup.mkdir(parents=True, exist_ok=False)
    (backup / "graphs.json").write_text(json.dumps(work), encoding="utf-8")
    claims.initialize(records, claim_path)
    for kind, reg, previous, updated in work:
        endpoint = "/api/v1/workflows/" + direct.safe_id(reg["id"])
        try:
            client.request("PUT", endpoint, body=updated)
            client.publish(reg["id"])
            observed, partial = client.workflows()
            current = next(w for w in observed if w["id"] == reg["id"])
            digest = definitions.fingerprint(updated)
            if partial or current.get("active") is not True or definitions.fingerprint(direct.active_graph(current)) != digest:
                raise ValueError("published_graph_verification_failed")
            with history.db() as db:
                count = db.execute("UPDATE managed SET fingerprint=?,schedule=1 WHERE kind=? AND id=? AND fingerprint=?",
                                   (digest, kind, reg["id"], reg["fingerprint"])).rowcount
                if count != 1:
                    raise ValueError("registration_changed")
        except Exception:
            client.request("PUT", endpoint, body=previous)
            client.publish(reg["id"])
            raise
    return [kind for kind, *_ in work]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=5678)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    from psyche.remote_crypto import protected_path, read_protected
    key = read_protected(protected_path("n8n-monitoring.dpapi"))["api_key"]
    client = direct.N8n(args.port, key)
    history = direct.History(direct.STORE / f"instance-{args.port}.sqlite3")
    kinds = upgrade(client, history, apply=args.apply)
    print(json.dumps({"applied": args.apply, "workflows": kinds}))


if __name__ == "__main__":
    main()
