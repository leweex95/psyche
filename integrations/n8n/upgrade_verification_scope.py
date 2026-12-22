"""Upgrade registered managed n8n graphs in place. Defaults to a read-only plan."""
import argparse
import json
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from integrations.n8n.connectors import monitoring_direct as direct
from integrations.n8n.connectors import monitoring_workflows as definitions

KINDS = {"safety", "retrieval", "safety-live", "provider-daily", *definitions.MODEL_EVALUATION_KINDS}


def payload(graph):
    allowed = {"executionOrder", "saveManualExecutions", "saveExecutionProgress",
               "saveDataErrorExecution", "saveDataSuccessExecution", "timezone", "callerPolicy"}
    return {**{k: graph[k] for k in ("name", "nodes", "connections")},
            "settings": {k: v for k, v in graph.get("settings", {}).items() if k in allowed}}


def upgrade(client, history, *, apply=False):
    raw, limited = client.workflows()
    executions, limited_executions = client.executions()
    direct.require(not limited and not limited_executions and not any(
        direct.metadata(e)["status"] in {"new", "running", "waiting"} for e in executions),
        "complete inventory and an idle n8n instance are required")
    by_id = {direct.safe_id(w["id"]): w for w in raw}
    work = []
    for kind, registration in history.registration().items():
        if kind not in KINDS:
            continue
        wid = registration["id"]
        direct.require(wid in by_id and by_id[wid].get("active") is True, "registered workflow unavailable")
        previous = {**by_id[wid], **direct.active_graph(by_id[wid])}
        direct.require(definitions.fingerprint(previous) == registration["fingerprint"], "registered graph changed")
        if any("verificationScope" in n.get("parameters", {}).get("jsCode", "") for n in previous["nodes"]):
            continue
        next_graph = definitions.make_workflow(kind, registration["capability"], registration["schedule"])
        work.append((kind, registration, previous, next_graph))
    if not apply:
        return [kind for kind, *_ in work]
    # Keep recoverable copies in the ignored local results directory.
    backup = direct.STORE / ("scope-upgrade-" + str(time.time_ns()))
    backup.mkdir(parents=True, exist_ok=False)
    for kind, registration, previous, next_graph in work:
        wid = registration["id"]
        path = backup / (kind + ".json")
        with path.open("x", encoding="utf-8") as handle:
            json.dump(payload(previous), handle)
            handle.flush()
            os.fsync(handle.fileno())
        endpoint = "/api/v1/workflows/" + direct.safe_id(wid)
        try:
            client.request("PUT", endpoint, body=payload(next_graph))
            client.publish(wid)
            observed, partial = client.workflows()
            current = next((w for w in observed if w["id"] == wid), None)
            direct.require(not partial and current and current.get("active") is True
                           and definitions.fingerprint(direct.active_graph(current)) == definitions.fingerprint(next_graph),
                           "published graph verification failed")
            with history.db() as db:
                cursor = db.execute("UPDATE managed SET fingerprint=? WHERE kind=? AND id=? AND fingerprint=?",
                                    (definitions.fingerprint(next_graph), kind, wid, registration["fingerprint"]))
                direct.require(cursor.rowcount == 1, "registration changed during upgrade")
        except Exception:
            # Restore the saved active graph before reporting failure. A failed
            # restore requires local review of the backup and n8n state.
            client.request("PUT", endpoint, body=payload(previous))
            client.publish(wid)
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
