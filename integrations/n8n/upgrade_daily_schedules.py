"""Plan migration from native cron triggers to the local daily coordinator."""
import argparse
import json
from pathlib import Path
import sys
import time
import uuid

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


def provider_evidence_command():
    prefix = ("powershell.exe -NoLogo -NoProfile -NonInteractive -Command "
              "\"$ErrorActionPreference='Stop'; $script=Join-Path (Split-Path -Parent $env:PSYCHE_N8N_DISPATCH_CONNECTOR) "
              "'monitoring_provider_evidence.py'; & $env:PSYCHE_N8N_PYTHON $script --execution-id=")
    suffix = "; exit $LASTEXITCODE\""
    return "={{ " + json.dumps(prefix) + " + String($execution.id) + " + json.dumps(suffix) + " }}"


def add_provider_evidence(graph):
    """Keep the manual benchmark path and add a read-only daily evidence path."""
    graph = remove_schedules(graph)
    nodes = list(graph["nodes"])
    connections = dict(graph["connections"])
    anchor = "Validate Dispatch Authorization"
    if anchor not in connections or any(n["name"] == "Use Daily Provider Evidence" for n in nodes):
        raise ValueError("unexpected_provider_graph")
    original = connections[anchor]
    def node(name, kind, version, position, parameters):
        return {"id": str(uuid.uuid5(uuid.NAMESPACE_URL, "psyche-provider-evidence/" + name)),
                "name": name, "type": "n8n-nodes-base." + kind, "typeVersion": version,
                "position": position, "parameters": parameters}
    gate = node("Use Daily Provider Evidence", "if", 2.2, [200, 200],
                {"conditions": {"options": {"caseSensitive": True, "leftValue": "", "typeValidation": "strict", "version": 2},
                                "conditions": [{"id": "daily-evidence", "leftValue": "={{ $json.dailyEvidence === true }}",
                                                "rightValue": True, "operator": {"type": "boolean", "operation": "true", "singleValue": True}}],
                                "combinator": "and"}, "options": {}})
    command = provider_evidence_command()
    run = node("Read Daily Provider Evidence", "executeCommand", 1, [420, 400],
               {"executeOnce": True, "command": command})
    output = node("Daily Provider Evidence", "code", 2, [640, 400],
                  {"jsCode": "const r=$input.first().json;if(r.exitCode!==0||typeof r.stdout!=='string')throw Error('daily_evidence_unavailable');"
                   "const v=JSON.parse(r.stdout.trim());if(v.source!=='daily-provider')throw Error('invalid_daily_evidence');return [{json:v}];"})
    nodes.extend([gate, run, output])
    edge = lambda name: {"node": name, "type": "main", "index": 0}
    connections[anchor] = {"main": [[edge(gate["name"])]]}
    connections[gate["name"]] = {"main": [[edge(run["name"])], original["main"][0]]}
    connections[run["name"]] = {"main": [[edge(output["name"])]]}
    return {**graph, "nodes": nodes, "connections": connections}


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
        current = by_id.get(reg["id"])
        if not current or current.get("active") is not True:
            raise ValueError("managed_workflow_unavailable")
        version = direct.active_graph(current)
        # n8n activeVersion may contain a null name and settings. The workflow
        # resource owns those fields; only the published graph comes from the version.
        graph = {**current, "nodes": version["nodes"], "connections": version["connections"]}
        if definitions.fingerprint(graph) != reg["fingerprint"]:
            raise ValueError("managed_workflow_changed")
        for row in rows:
            if row["workflow_id"] == reg["id"]:
                if row["started_ms"] is None:
                    raise ValueError("execution_time_unavailable")
                records.append((kind, row["started_ms"], row["id"]))
        updated = add_provider_evidence(graph) if kind == "provider" else remove_schedules(graph)
        work.append((kind, reg, payload(graph), payload(updated)))
    if not apply:
        return [kind for kind, *_ in work]
    backup = direct.STORE / ("daily-schedule-upgrade-" + str(time.time_ns()))
    backup.mkdir(parents=True, exist_ok=False)
    (backup / "graphs.json").write_text(json.dumps(work), encoding="utf-8")
    claims.initialize(records, claim_path)
    for kind, reg, previous, updated in work:
        endpoint = "/api/v1/workflows/" + direct.safe_id(reg["id"])
        changed = False
        try:
            client.request("PUT", endpoint, body=updated)
            changed = True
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
            if changed:
                client.request("PUT", endpoint, body=previous)
                client.publish(reg["id"])
            raise
    return [kind for kind, *_ in work]


def repair_provider_evidence(client, history):
    """Repair only the published read-only evidence command, without launching it."""
    reg = history.registration()["provider"]
    raw, limited = client.workflows()
    runs, limited_runs = client.executions()
    if limited or limited_runs or any(direct.metadata(r)["workflow_id"] == reg["id"]
            and direct.metadata(r)["status"] in {"new", "running", "waiting", "unknown"} for r in runs):
        raise ValueError("provider_workflow_not_idle")
    current = next(w for w in raw if w["id"] == reg["id"])
    version = direct.active_graph(current)
    graph = {**current, "nodes": version["nodes"], "connections": version["connections"]}
    if current.get("active") is not True or definitions.fingerprint(graph) != reg["fingerprint"]:
        raise ValueError("managed_workflow_changed")
    previous = payload(graph)
    updated = json.loads(json.dumps(previous))
    node = next(n for n in updated["nodes"] if n["name"] == "Read Daily Provider Evidence")
    if node["type"] != "n8n-nodes-base.executeCommand":
        raise ValueError("unexpected_provider_evidence_node")
    node["parameters"]["command"] = provider_evidence_command()
    digest = definitions.fingerprint(updated)
    if digest == reg["fingerprint"]:
        return
    backup = direct.STORE / ("provider-evidence-repair-" + str(time.time_ns()) + ".json")
    with backup.open("x", encoding="utf-8") as file:
        json.dump({"registration": reg, "graph": previous}, file)
    endpoint = "/api/v1/workflows/" + direct.safe_id(reg["id"])
    changed = False
    try:
        client.request("PUT", endpoint, body=updated)
        changed = True
        client.publish(reg["id"])
        observed, partial = client.workflows()
        current = next(w for w in observed if w["id"] == reg["id"])
        if partial or current.get("active") is not True or definitions.fingerprint(direct.active_graph(current)) != digest:
            raise ValueError("published_graph_verification_failed")
        with history.db() as db:
            count = db.execute("UPDATE managed SET fingerprint=? WHERE kind=? AND id=? AND fingerprint=?",
                               (digest, "provider", reg["id"], reg["fingerprint"])).rowcount
            if count != 1:
                raise ValueError("registration_changed")
    except Exception:
        if changed:
            client.request("PUT", endpoint, body=previous)
            client.publish(reg["id"])
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=5678)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--repair-provider-evidence", action="store_true")
    args = parser.parse_args()
    from psyche.remote_crypto import protected_path, read_protected
    key = read_protected(protected_path("n8n-monitoring.dpapi"))["api_key"]
    client = direct.N8n(args.port, key)
    history = direct.History(direct.STORE / f"instance-{args.port}.sqlite3")
    if args.repair_provider_evidence:
        if not args.apply:
            raise ValueError("repair_requires_apply")
        repair_provider_evidence(client, history)
        print(json.dumps({"provider_evidence_repaired": True}))
        return
    kinds = upgrade(client, history, apply=args.apply)
    print(json.dumps({"applied": args.apply, "workflows": kinds}))


if __name__ == "__main__":
    main()
