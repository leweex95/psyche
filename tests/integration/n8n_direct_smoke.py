"""Real persistent n8n API acceptance on a fresh isolated CI host.

Only this test uses the internal editor REST API to bootstrap a synthetic owner
and independently trigger a manual run. Production uses public API v1 only.
Never point this test at an existing instance.
"""
from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import HTTPCookieProcessor, ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from integrations.n8n.connectors import monitoring_direct as direct
from integrations.n8n.connectors import monitoring_fixture as engine


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def wait_until(check, timeout, label):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = check()
        if value:
            return value
        time.sleep(2)
    raise AssertionError(label + " timed out")


def persistent_ready(status: int, log_text: str) -> bool:
    """Readiness must include editor route registration, not just runner startup."""
    return (status == 200 and 'Registered runner "JS Task Runner"' in log_text
            and "Editor is now accessible via:" in log_text)


def report_execution_diagnostics(monitor, eid):
    """Emit only synthetic CI metadata; never dump keys, node data or errors."""
    row = monitor.history.get(eid)
    print("Direct monitor diagnostic:", json.dumps({
        "execution_id": eid, "connected": monitor.snapshot()["connected"],
        "history_present": row is not None,
        "history_status": row["status"] if row else None,
        "output_state": (row.get("detail") or {}).get("output_state") if row else None,
    }), flush=True)
    try:
        raw = monitor.client.execution(eid)
        result = (raw.get("data") or {}).get("resultData") or {}
        run_data = result.get("runData") or {}
        workflow = monitor.workflows.get(str(raw.get("workflowId")))
        historical = raw.get("workflowData")
        terminal_names = ("Safety Evaluation Output", "Attention / Fixture Report", "Accepted Live Report")
        print("n8n execution diagnostic:", json.dumps({
            "status": raw.get("status"), "mode": raw.get("mode"),
            "inventory_present": workflow is not None,
            "managed": workflow.get("managed") if workflow else None,
            "kind": workflow.get("kind") if workflow else None,
            "historical_graph_present": isinstance(historical, dict),
            "historical_graph_matches": (
                direct.definitions.fingerprint(historical) == workflow["fingerprint"]
                if workflow and isinstance(historical, dict) and "nodes" in historical
                and "connections" in historical else None),
            "observed_node_count": len(run_data),
            "terminal_nodes_present": [name for name in terminal_names if name in run_data],
        }), flush=True)
        if workflow and isinstance(historical, dict) and "nodes" in historical and "connections" in historical:
            registered = monitor.client.request("GET", "/api/v1/workflows/" + workflow["id"])
            expected_nodes = {n["id"]: n for n in direct.definitions.fingerprint_nodes(registered)}
            actual_nodes = {n["id"]: n for n in direct.definitions.fingerprint_nodes(historical)}
            differences = []
            for node_id in sorted(expected_nodes.keys() | actual_nodes.keys()):
                expected = expected_nodes.get(node_id, {})
                actual = actual_nodes.get(node_id, {})
                fields = [k for k in sorted(expected.keys() | actual.keys())
                          if k != "parameters" and expected.get(k) != actual.get(k)]
                ep, ap = expected.get("parameters", {}), actual.get("parameters", {})
                params = [k for k in sorted(ep.keys() | ap.keys()) if ep.get(k) != ap.get(k)]
                if fields or params:
                    differences.append({"node": expected.get("name", "unknown"),
                                        "fields": fields, "parameter_names": params})
            print("Normalized graph differences:", json.dumps({
                "nodes": differences,
                "connections_match": registered["connections"] == historical["connections"],
            }), flush=True)
        if workflow and row and workflow["kind"]:
            projected = direct.project_detail(raw, row, workflow, workflow["kind"], allow_ci_fixtures=True)
            print("Projected output state:", projected["output_state"], flush=True)
            for terminal in direct.definitions.TERMINALS[workflow["kind"]]:
                if terminal not in run_data:
                    continue
                try:
                    value = run_data[terminal][-1]["data"]["main"][0][0]["json"]
                    rid = value.get("run_id")
                    matches = direct.run_id_matches(rid, eid, workflow["kind"])
                    print("Terminal execution ID matches:", matches, flush=True)
                    if not matches:
                        continue
                    if workflow["kind"] == "safety":
                        disk = direct.artifact(rid, "safety-report.json")
                        print("Safety artifact matches:", direct.safety.clean_report(value, rid)
                              == direct.safety.clean_report(disk, rid), flush=True)
                    else:
                        direct.provider_output(value, eid)
                        print("Provider artifact validated", flush=True)
                except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
                    print("Terminal validation error type:", type(exc).__name__, flush=True)
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
        print("Execution diagnostic error type:", type(exc).__name__, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--n8n-cli", type=Path, required=True)
    args = parser.parse_args()
    require(os.name == "nt" and args.n8n_cli.is_file(), "isolated Windows n8n test required")
    require(os.environ.get("GITHUB_ACTIONS") == "true", "CI-only isolated instance bootstrap")
    port, broker = engine.free_ports()
    base = f"http://127.0.0.1:{port}"
    with tempfile.TemporaryDirectory(prefix="psyche-direct-ci-") as tmp:
        temp = Path(tmp)
        allowed = ("PATH", "SystemRoot", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "USERPROFILE",
                   "APPDATA", "LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "HOMEDRIVE", "HOMEPATH", "SYSTEMDRIVE")
        env = {k: os.environ[k] for k in allowed if k in os.environ}
        env.update({
            "N8N_USER_FOLDER": str(temp), "N8N_PORT": str(port), "N8N_HOST": "127.0.0.1",
            "N8N_PROTOCOL": "http", "N8N_LISTEN_ADDRESS": "127.0.0.1", "N8N_SECURE_COOKIE": "false",
            "DB_TYPE": "sqlite", "N8N_DIAGNOSTICS_ENABLED": "false", "N8N_VERSION_NOTIFICATIONS_ENABLED": "false",
            "N8N_PERSONALIZATION_ENABLED": "false", "N8N_BLOCK_ENV_ACCESS_IN_NODE": "true",
            "N8N_RUNNERS_ENABLED": "true", "N8N_RUNNERS_MODE": "internal",
            "N8N_RUNNERS_BROKER_PORT": str(broker), "N8N_RUNNERS_BROKER_LISTEN_ADDRESS": "127.0.0.1",
            "N8N_EVENTBUS_LOGWRITER_LOGBASENAME": "psycheMonitoringEvents",
            "NODES_EXCLUDE": '["n8n-nodes-base.localFileTrigger"]', "PSYCHE_N8N_LIVE": "0",
            "PSYCHE_N8N_PYTHON": sys.executable,
            "PSYCHE_N8N_CONNECTOR": str(ROOT / "integrations/n8n/connectors/provider_benchmark.py"),
            "PSYCHE_N8N_SAFETY_CONNECTOR": str(ROOT / "integrations/n8n/connectors/safety_benchmark.py"),
            "PSYCHE_N8N_DISPATCH_CONNECTOR": str(ROOT / "integrations/n8n/connectors/monitoring_dispatch.py"),
            "PSYCHE_N8N_CI_FIXTURES": "1",
            "PSYCHE_N8N_TEXTGENHUB": "0", "PSYCHE_N8N_TEXTGENHUB_UNATTENDED": "0",
            "PSYCHE_N8N_LIVE_SAFETY_CONNECTOR": str(ROOT / "integrations/n8n/connectors/monitoring_live_safety.py"),
            "PSYCHE_N8N_EVALUATION_CONNECTOR": str(ROOT / "integrations/n8n/connectors/monitoring_model_evaluation.py"),
            "PSYCHE_N8N_RETRIEVAL_CONNECTOR": str(ROOT / "integrations/n8n/connectors/monitoring_retrieval.py"),
        })
        log = temp / "server.log"
        with log.open("wb") as stream:
            process = subprocess.Popen(["node", str(args.n8n_cli.resolve()), "start"], cwd=ROOT, env=env,
                                       stdout=stream, stderr=subprocess.STDOUT)
            try:
                def ready():
                    if process.poll() is not None:
                        raise AssertionError("isolated n8n exited")
                    try:
                        status, _ = engine.http_call(port, "GET", "/healthz/readiness", 2)
                        return persistent_ready(status, engine.read_startup_log(log))
                    except OSError:
                        return False
                wait_until(ready, 120, "n8n startup")
                print("Persistent n8n instance ready", flush=True)
                jar = http.cookiejar.CookieJar()
                opener = build_opener(ProxyHandler({}), HTTPCookieProcessor(jar), direct.NoRedirect())
                def editor(path, body):
                    request = Request(base + "/rest/" + path, data=json.dumps(body).encode(), method="POST",
                                      headers={"Content-Type": "application/json", "Accept": "application/json",
                                               "Origin": base, "push-ref": "synthetic-direct-smoke"})
                    with opener.open(request, timeout=20) as response:
                        value = json.loads(response.read(2_000_000))
                    return value["data"]
                editor("owner/setup", {"email": "monitor-test@example.invalid", "firstName": "Synthetic",
                                       "lastName": "Monitor", "password": "TestA9-" + secrets.token_hex(16)})
                key = editor("api-keys", {"label": "Synthetic CI monitor", "expiresAt": None,
                                          "scopes": ["workflow:list", "workflow:read", "workflow:create",
                                                     "workflow:activate", "execution:list", "execution:read"]})["rawApiKey"]
                monitor = direct.Monitor(port, False, temp / ".n8n/psycheMonitoringEvents.log",
                                         store=ROOT / "evals/results/n8n-direct-monitor" / f"ci-{port}.sqlite3", allow_ci_fixtures=True)
                monitor.connect(key)
                require(monitor.snapshot()["connected"], "direct API connection failed")
                print("Authenticated public API connection verified", flush=True)
                # Install a real native scheduled safety workflow, then start a manual editor execution.
                sid = monitor.install({"kind": "safety", "schedule": True, "authorized": True})["workflow_id"]
                require(monitor.snapshot()["workflows"][0]["managed"], "managed workflow discovery failed")
                registered = monitor.client.request("GET", "/api/v1/workflows/" + sid)
                require(any(n["type"].endswith(".scheduleTrigger") for n in registered["nodes"]),
                        "native schedule missing")
                manual = editor("workflows/" + sid + "/run", {"workflowData": registered,
                                                              "triggerToStartFrom": {"name": "Manual Safety Evaluation"}})
                eid = str(manual["executionId"])
                def safety_done():
                    monitor.sync()
                    row = monitor.history.get(eid)
                    if row and row["status"] in {"error", "canceled", "crashed"}:
                        raise AssertionError("independent manual safety execution failed")
                    return row if row and row.get("detail") and row["detail"].get("output") else None
                try:
                    row = wait_until(safety_done, 180, "independent manual safety output")
                except AssertionError:
                    report_execution_diagnostics(monitor, eid)
                    raise
                require(row["trigger"] == "manual" and row["status"] == "success", "manual trigger mismatch")
                require(row["detail"]["output"]["case_executions"] == 108, "safety output mismatch")
                require(any(n["status"] == "finished" for n in row["detail"]["nodes"]), "no real node evidence")
                print("Verified independently triggered manual safety execution and 108-case output", flush=True)
                # A real native retrieval workflow must fail closed on an unprovisioned model.
                rid = monitor.install({"kind": "retrieval", "schedule": False, "authorized": True})["workflow_id"]
                monitor.launch({"workflow_id": rid, "plan": {"mode": "retrieval"}})
                def retrieval_denied():
                    monitor.sync()
                    return next((r for r in monitor.history.rows(rid) if r["status"] == "error"), None)
                denied = wait_until(retrieval_denied, 120, "missing local embedding model denial")
                require(not (denied.get("detail") or {}).get("output"), "unprovisioned retrieval produced output")
                print("Verified actual native retrieval dispatch and fail-closed missing-model execution", flush=True)
                pid = monitor.install({"kind": "provider", "schedule": False, "authorized": True})["workflow_id"]
                monitor.launch({"workflow_id": pid, "plan": {"mode": "fixture"}})
                running = False
                def provider_done():
                    nonlocal running
                    monitor.sync()
                    records = monitor.history.rows(pid)
                    if not records:
                        return None
                    record = records[0]
                    if record["status"] == "running":
                        running = True
                    if record["status"] in {"error", "canceled", "crashed"}:
                        raise AssertionError("managed provider fixture execution failed")
                    return record if record["status"] == "success" and record.get("detail") and record["detail"].get("output") else None
                record = wait_until(provider_done, 780, "managed provider fixture output")
                require(running, "running execution was not observed")
                output = record["detail"]["output"]
                require(output["fixture_only"] and output["logical_calls_observed"] == 0
                        and output["planned_probes"] == 18 and output["workflow_transport"]["errors"] == 0,
                        "fixture output mismatch")
                require(any(n["status"] == "finished" for n in record["detail"]["nodes"]), "missing node evidence")
                require(any(x["execution_id"] == record["id"] for x in monitor.snapshot()["launches"]),
                        "dispatch ticket not correlated")
                restored = direct.History(monitor.history.path)
                require(restored.get(eid)["detail"]["output"]["case_executions"] == 108
                        and restored.get(record["id"])["detail"]["output"]["planned_probes"] == 18,
                        "persistent history missing")
                print("Verified direct dashboard dispatch, real running status, 18-probe fixture and persisted history; zero provider calls", flush=True)
                sid = monitor.install({"kind": "safety-live", "schedule": False, "authorized": True})["workflow_id"]
                monitor.launch({"workflow_id": sid, "plan": {"mode": "safety-live", "authorized": True}})
                def live_safety_denied():
                    monitor.sync()
                    return next((r for r in monitor.history.rows(sid) if r["status"] == "error"), None)
                denied = wait_until(live_safety_denied, 120, "unapproved live safety denial")
                require(not (denied.get("detail") or {}).get("output"), "unapproved browser evaluation produced output")
                print("Verified actual native live safety dispatch denial with browser host opt-in disabled", flush=True)
                # Exercise every distinct real native definition in pinned n8n.
                # No browser host opt-in and no actual model requests in CI.
                from integrations.n8n.connectors import monitoring_model_evaluation as model_evaluation
                for kind in sorted(model_evaluation.KINDS):
                    mid = monitor.install({"kind": kind, "schedule": False, "authorized": True})["workflow_id"]
                    registered = monitor.client.request("GET", "/api/v1/workflows/" + mid)
                    run = editor("workflows/" + mid + "/run", {"workflowData": registered,
                                                                "triggerToStartFrom": {"name": "Manual Model Evaluation"}})
                    mid_eid = str(run["executionId"])
                    def denied_model():
                        monitor.sync()
                        result = monitor.history.get(mid_eid)
                        return result if result and result["status"] in {"error", "success", "canceled", "crashed"} else None
                    denied = wait_until(denied_model, 120, "native model authorization denial")
                    require(denied["status"] == "error" and not (denied.get("detail") or {}).get("output"),
                            "unapproved model evaluation executed")
                    print("Verified native workflow and host authorization denial:", kind, flush=True)
            finally:
                if process.poll() is None:
                    subprocess.run(["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15, check=False)
                    if process.poll() is None:
                        process.kill()
                    process.wait(timeout=15)


if __name__ == "__main__":
    main()
