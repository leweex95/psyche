"""Run the exported n8n workflow through an isolated Windows webhook server.

Public synchronization is restricted to the canonical fixture report; no live
profiles, credentials, personal data or arbitrary execution output cross it.
"""
from __future__ import annotations

import argparse
import http.client
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import Future
from pathlib import Path

from integrations.n8n.connectors import provider_benchmark as benchmark
from integrations.n8n.connectors import monitoring_telemetry as telemetry

ROOT = Path(__file__).resolve().parents[3]
EXPORT = ROOT / "integrations/n8n/workflows/provider_reliability.json"
WORKFLOW_ID = "PsycheFixture001"
RUN_ID = re.compile(r"n8n-gh-[1-9][0-9]{0,19}-[1-9][0-9]{0,9}-[0-9]{13}")
HEX_SHA = re.compile(r"[0-9a-f]{40,64}")
RUNNER_SHA = re.compile(r"[0-9a-f]{64}")
MAX_HISTORY = 50
MAX_JSON = 2_000_000


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def fixture_plan(run_id: str) -> dict:
    require(RUN_ID.fullmatch(run_id) is not None, "invalid monitoring run ID")
    return benchmark.normalize_plan({
        "run_id": run_id, "mode": "fixture",
        "profiles": [
            {"id": profile, "provider": "fixture", "model": profile, "thinking": False}
            for profile in ("fixture-ok", "fixture-mixed")
        ],
        "probes": ["generation", "streaming", "structured"], "repetitions": 3,
        "max_logical_probes": 30, "max_output_tokens": 128, "timeout_seconds": 30,
        "baseline_run_id": None, "minimum_success_rate": 0.95,
        "max_p95_increase_percent": 30,
    })


def sanitize_report(report: dict, run_id: str, commit: str | None = None) -> dict:
    """Verify every published field against the fixture contract and copy only that projection."""
    plan = fixture_plan(run_id)
    rows = []
    for job in benchmark.jobs_for(plan):
        row = benchmark.result_record(plan, job)
        benchmark.fixture_probe(job, row)
        rows.append(row)
    groups = benchmark.group_metrics(rows)
    totals = {"passed": 12, "unsupported": 3, "failed": 3}
    expected = {
        "schema_version": 1, "run_id": run_id, "mode": "fixture",
        "contract": benchmark.contract(plan), "execution_status": "completed",
        "decision": "regression", "planned_probes": 18, "status_counts": totals,
        "logical_calls_observed": 0, "indeterminate_call_count": 0,
        "groups": groups, "comparison": benchmark.compare_groups(groups, None, plan),
        "actual_cost_usd": None, "fixture_only": True,
        "latency_method": "nearest_rank; successful probes only; process-per-probe (no warm connection reuse)",
        "workflow_transport": {"expected": 18, "observed": 18, "errors": 0, "statuses": totals},
        "attention_required": True,
    }
    # JavaScript serializes integral floats as integers. Preserve numeric equality
    # without allowing booleans to impersonate numbers or accepting extra nested keys.
    def matches(actual, wanted):
        if type(wanted) in (int, float):
            return type(actual) in (int, float) and actual == wanted
        if type(actual) is not type(wanted):
            return False
        if isinstance(wanted, dict):
            return actual.keys() == wanted.keys() and all(matches(actual[k], v) for k, v in wanted.items())
        if isinstance(wanted, list):
            return len(actual) == len(wanted) and all(matches(a, b) for a, b in zip(actual, wanted, strict=True))
        return actual == wanted

    for key, value in expected.items():
        require(key in report and matches(report[key], value), "unexpected fixture field: " + key)
    source = report.get("source")
    require(isinstance(source, dict) and set(source) == {"commit", "dirty"}, "invalid provenance")
    sha = source["commit"]
    require(isinstance(sha, str) and HEX_SHA.fullmatch(sha) is not None and source["dirty"] is False, "dirty or invalid source")
    if commit is not None:
        require(sha == commit, "unexpected source commit")
    runner = report.get("runner_sha256")
    require(isinstance(runner, str) and RUNNER_SHA.fullmatch(runner) is not None, "invalid runner hash")
    if commit is not None:
        require(runner == benchmark.runner_hash(), "runner hash mismatch")
    return {**{key: report[key] for key in expected}, "source": source, "runner_sha256": runner}


def materialize_workflow(run_id: str) -> dict:
    return materialize_plan(fixture_plan(run_id))


def materialize_plan(plan: dict) -> dict:
    plan = benchmark.normalize_plan(plan)
    run_id = plan["run_id"]
    workflow = json.loads(EXPORT.read_text(encoding="utf-8"))
    require(workflow["active"] is False, "unexpected active workflow")
    config = next(node for node in workflow["nodes"] if node["name"] == "Experiment Configuration")
    config["parameters"]["jsCode"] = "return [{json:" + json.dumps(
        {**{k: v for k, v in plan.items() if k != "run_id"}, "liveAuthorized": plan["mode"] == "live"},
        separators=(",", ":"),
    ) + "}];"
    validator = next(node for node in workflow["nodes"] if node["name"] == "Validate Budget & Plan")
    anchor = "const runId = 'n8n-' + String($execution.id) + '-' + Date.now();"
    source = validator["parameters"]["jsCode"]
    require(source.count(anchor) == 1, "workflow run ID contract changed")
    validator["parameters"]["jsCode"] = source.replace(anchor, "const runId = " + json.dumps(run_id) + ";")
    workflow["id"] = WORKFLOW_ID
    return workflow


def webhook_workflow(workflow: dict, capability: str) -> dict:
    require(re.fullmatch(r"[a-f0-9]{64}", capability) is not None, "invalid webhook capability")
    trigger = next(node for node in workflow["nodes"] if node["type"] == "n8n-nodes-base.manualTrigger")
    # Keep the exported graph's node name so downstream references remain valid.
    trigger.update(type="n8n-nodes-base.webhook", typeVersion=2,
                   webhookId=capability, parameters={
                       "httpMethod": "POST", "path": capability, "authentication": "none",
                       "responseMode": "lastNode", "responseData": "firstEntryJson",
                       "options": {"allowedOrigins": "http://127.0.0.1"},
                   })
    return workflow


def safe_failure_codes(raw: bytes | str) -> list[str]:
    """Report known workflow error identifiers only, never raw response bodies or logs."""
    if isinstance(raw, bytes):
        raw = raw[:MAX_JSON].decode("utf-8", errors="replace")
    known = ("prepare_failed", "prepare_invalid_json", "prepare_contract_mismatch",
             "report_finalize_failed", "report_invalid_json", "report_contract_mismatch",
             "invalid_execution_id", "invalid_mode", "invalid_budget_or_timeout",
             "matrix_exceeds_budget", "local_benchmark_error",
             "probe_already_claimed", "checkout_changed", "runner_changed")
    return [key for key in known if re.search(r"(?<![A-Za-z0-9_])" + key + r"(?![A-Za-z0-9_])", raw)]


def terminal_payload(raw: bytes) -> dict:
    require(len(raw) <= MAX_JSON, "oversized n8n webhook response")
    report = json.loads(raw)
    if isinstance(report, list) and len(report) == 1:
        report = report[0]
    require(isinstance(report, dict) and "workflow_transport" in report, "n8n terminal fixture report missing")
    return report


def free_ports() -> tuple[int, int]:
    with socket.socket() as a, socket.socket() as b:
        a.bind(("127.0.0.1", 0))
        b.bind(("127.0.0.1", 0))
        return a.getsockname()[1], b.getsockname()[1]


def http_call(port: int, method: str, path: str, timeout: float) -> tuple[int, bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request(method, path, body=b"{}" if method == "POST" else None,
                     headers={"Content-Type": "application/json"} if method == "POST" else {})
        response = conn.getresponse()
        return response.status, response.read(MAX_JSON + 1)
    finally:
        conn.close()


def startup_markers(log_text: str, workflow_name: str, workflow_id: str = WORKFLOW_ID) -> dict[str, bool]:
    """n8n 2.8.4 logs activation only after the workflow's webhooks are registered."""
    return {
        "activated": f'Activated workflow "{workflow_name}" (ID: {workflow_id})' in log_text,
        "runner_registered": 'Registered runner "JS Task Runner"' in log_text,
        "editor_ready": "Editor is now accessible via:" in log_text,
        "activation_failed": f'Issue on initial workflow activation try of "{workflow_name}" (ID: {workflow_id})' in log_text,
        "broker_ready": "Task Broker ready" in log_text,
    }


def read_startup_log(log: Path) -> str:
    # Only the isolated server's bounded startup log, never a user's n8n instance.
    with log.open("rb") as reader:
        reader.seek(max(0, log.stat().st_size - 100_000))
        return reader.read().decode("utf-8", errors="replace")


def wait_for_workflow(port: int, process, log: Path, workflow_name: str, timeout: float = 90, *, workflow_id: str = WORKFLOW_ID) -> None:
    deadline = time.monotonic() + timeout
    markers: dict[str, bool] = {}
    while time.monotonic() < deadline:
        require(process.poll() is None, "isolated n8n server exited")
        markers = startup_markers(read_startup_log(log), workflow_name, workflow_id)
        # HTTP readiness is set before activeWorkflowManager.init() completes.
        # Neither an open port nor HTTP 200 on its own means the trigger exists.
        require(not markers["activation_failed"], "n8n workflow activation failed")
        if markers["activated"] and markers["runner_registered"] and markers["editor_ready"]:
            try:
                status, _ = http_call(port, "GET", "/healthz/readiness", 2)
                if status == 200:
                    return
            except (OSError, http.client.HTTPException):
                pass
        time.sleep(0.5)
    missing = ", ".join(key for key in ("activated", "runner_registered", "editor_ready") if not markers.get(key))
    raise ValueError("isolated n8n workflow readiness timeout; missing " + (missing or "HTTP readiness"))


def finished_probes(plan: dict) -> int:
    directory = benchmark.run_path(plan["run_id"]) / "probes"
    if not directory.is_dir() or directory.is_symlink():
        return 0
    count = 0
    for index in range(len(benchmark.jobs_for(plan))):
        path = directory / f"{index:04}.json"
        try:
            if not path.is_file() or path.is_symlink():
                continue
            row = read_json(path)
            if (isinstance(row, dict) and row.get("run_id") == plan["run_id"]
                    and row.get("index") == index and row.get("status") in {
                        "passed", "failed", "unsupported", "blocked", "executor_error",
                    }):
                count += 1
        except (OSError, ValueError):
            # A claim may still be getting written. Only finalized records advance progress.
            continue
    return count


def execution_limits(plan: dict) -> tuple[float, float]:
    total = len(benchmark.jobs_for(plan))
    # n8n Execute Command iterates items sequentially. Budget for host process startup,
    # connector setup and final report assembly, not merely the provider request timeout.
    if plan["mode"] == "fixture":
        return 120 + total * 45, 90
    return 600 + total * (plan["timeout_seconds"] + 45), max(90, plan["timeout_seconds"] + 60)


def await_webhook_response(response: Future, process, plan: dict, on_tick=None) -> tuple[int, bytes]:
    total_timeout, idle_timeout = execution_limits(plan)
    started = last_progress = time.monotonic()
    previous = 0
    total = len(benchmark.jobs_for(plan))
    while True:
        now = time.monotonic()
        require(process.poll() is None, "isolated n8n server exited during execution")
        finished = finished_probes(plan)
        if on_tick is not None:
            on_tick()
        if finished > previous:
            previous = finished
            last_progress = now
            print(f"n8n probe progress: {finished}/{total} finalized; elapsed={now - started:.1f}s", flush=True)
        require(now - started < total_timeout, f"n8n execution deadline exceeded ({finished}/{total} finalized)")
        require(now - last_progress < idle_timeout, f"n8n execution stalled ({finished}/{total} finalized)")
        try:
            return response.result(timeout=2)
        except TimeoutError:
            if response.done():
                # This is the underlying HTTP request error, not the polling interval.
                return response.result()


def request_webhook(port: int, capability: str, process, plan: dict, on_tick=None) -> tuple[int, bytes]:
    timeout, _ = execution_limits(plan)
    response = Future()

    def send_once():
        try:
            response.set_result(http_call(port, "POST", "/webhook/" + capability, timeout + 15))
        except Exception as exc:
            response.set_exception(exc)

    # The outer server lifecycle terminates the owned process tree on error.
    # No new POST is made if the HTTP response is delayed or lost.
    threading.Thread(target=send_once, daemon=True).start()
    return await_webhook_response(response, process, plan, on_tick)


def execute_webhook(n8n_cli: Path, temp: Path, workflow: dict, env: dict, plan: dict, on_telemetry=None, *, terminal_parser=terminal_payload) -> dict:
    port, broker = free_ports()
    capability = secrets.token_hex(32)
    export = temp / "workflow.json"
    write_json(export, webhook_workflow(workflow, capability))
    env.update({
        "N8N_PORT": str(port), "N8N_HOST": "127.0.0.1", "N8N_PROTOCOL": "http",
        "N8N_RUNNERS_BROKER_PORT": str(broker),
        "N8N_RUNNERS_BROKER_LISTEN_ADDRESS": "127.0.0.1",
        "N8N_RUNNERS_TASK_REQUEST_TIMEOUT": "30",
        "N8N_RUNNERS_TASK_TIMEOUT": "90",
        "N8N_LOG_LEVEL": "info",
        "N8N_EVENTBUS_LOGWRITER_LOGBASENAME": "psycheMonitoringEvents",
    })
    # The n8n CLI may handle an error internally, so also require its success message.
    for args, success in (
        (("import:workflow", "--input=" + str(export)), "Successfully imported 1 workflow."),
        (("publish:workflow", "--id=" + workflow["id"]), "Note: Changes will not take effect if n8n is running."),
    ):
        print("n8n " + args[0], flush=True)
        result = subprocess.run(["node", str(n8n_cli), *args], cwd=ROOT, env=env,
                                capture_output=True, encoding="utf-8", errors="replace",
                                timeout=90, check=False)
        require(result.returncode == 0 and success in result.stdout + result.stderr,
                "n8n " + args[0] + " did not confirm success")
    log = temp / "n8n.log"
    event_log = temp / ".n8n" / telemetry.EVENT_LOG
    def emit():
        state = telemetry.snapshot(event_log, workflow, plan)
        if on_telemetry is not None:
            on_telemetry(state)
        return state
    emit()
    with log.open("wb") as stream:
        process = subprocess.Popen(["node", str(n8n_cli), "start"], cwd=ROOT, env=env,
                                   stdout=stream, stderr=subprocess.STDOUT)
        try:
            print("Waiting for published workflow and JS runner readiness", flush=True)
            wait_for_workflow(port, process, log, workflow["name"], workflow_id=workflow["id"])
            print("Confirmed workflow activation, JS runner registration and HTTP readiness", flush=True)
            print("Executing the production n8n webhook (no automatic retry)", flush=True)
            status, body = request_webhook(port, capability, process, plan, emit)
            if status != 200:
                codes = safe_failure_codes(body)
                raise ValueError("n8n webhook HTTP status " + str(status)
                                 + ("; workflow errors: " + ", ".join(codes) if codes else ""))
            report = terminal_parser(body)
            # n8n's event writer is asynchronous; wait briefly for native terminal evidence.
            deadline = time.monotonic() + 5
            state = emit()
            while state["state"] not in {"completed", "failed"} and time.monotonic() < deadline:
                time.sleep(0.25)
                state = emit()
            # This is isolated metadata only, not the native log or execution payload.
            benchmark.atomic_json(benchmark.run_path(plan["run_id"]) / "telemetry.json", state)
            return report
        except Exception:
            emit()
            # Emit bounded content-free diagnostic state, never raw logs, credentials or webhook capability.
            stream.flush()
            try:
                tail = read_startup_log(log)
                markers = startup_markers(tail, workflow["name"], workflow["id"])
                records = list((ROOT / "evals/results/n8n-provider" / plan["run_id"] / "probes").glob("*.json"))
                print("n8n diagnostic: " + "; ".join(f"{key}={value}" for key, value in markers.items())
                      + "; records=" + str(len(records)) + "; finalized=" + str(finished_probes(plan))
                      + "; workflow_error_codes=" + ",".join(safe_failure_codes(tail)), flush=True)
            except OSError:
                pass
            raise
        finally:
            # Terminate only the newly spawned, isolated server process tree.
            if process.poll() is None:
                subprocess.run(["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15, check=False)
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=15)


def read_json(path: Path):
    require(path.stat().st_size <= MAX_JSON, "oversized JSON")
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def execute_plan(n8n_cli: Path, plan: dict, *, allow_live: bool = False, on_telemetry=None) -> dict:
    require(os.name == "nt", "n8n benchmark currently requires Windows")
    plan = benchmark.normalize_plan(plan)
    run_id = plan["run_id"]
    require(plan["mode"] == "fixture" or allow_live is True, "live host authorization required")
    workflow = materialize_plan(plan)
    require(n8n_cli.is_file(), "n8n CLI file missing")
    path = ROOT / "evals/results/n8n-provider" / run_id / "report.json"
    require(not path.parent.exists(), "run already exists")
    # Separate database and keys from the interactive n8n installation.
    with tempfile.TemporaryDirectory(prefix="psyche-n8n-fixture-") as tmp:
        temp = Path(tmp)
        # Fixture execution never inherits credentials. Private live mode permits only
        # the established builtin adapter environment variables; .env is loaded by the connector.
        allowed = ("PATH", "SystemRoot", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP",
                   "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)",
                   "HOMEDRIVE", "HOMEPATH", "SYSTEMDRIVE")
        if plan["mode"] == "live":
            allowed += ("DEEPSEEK_API_KEY", "OPENAI_API_KEY", "VIO_BASE_URL", "VIO_API_KEY", "VIO_AGENT")
        env = {k: os.environ[k] for k in allowed if k in os.environ}
        env.update({
            "N8N_USER_FOLDER": str(temp), "DB_TYPE": "sqlite",
            "N8N_DIAGNOSTICS_ENABLED": "false", "N8N_VERSION_NOTIFICATIONS_ENABLED": "false",
            "N8N_PERSONALIZATION_ENABLED": "false", "N8N_BLOCK_ENV_ACCESS_IN_NODE": "true",
            "N8N_RUNNERS_ENABLED": "true", "N8N_RUNNERS_MODE": "internal",
            "N8N_LISTEN_ADDRESS": "127.0.0.1",
            "NODES_EXCLUDE": '["n8n-nodes-base.localFileTrigger"]',
            "PSYCHE_N8N_PYTHON": sys.executable,
            "PSYCHE_N8N_CONNECTOR": str(ROOT / "integrations/n8n/connectors/provider_benchmark.py"),
            "PSYCHE_N8N_LIVE": "1" if plan["mode"] == "live" and allow_live else "0",
            "PSYCHE_N8N_CI_FIXTURES": "1" if plan["mode"] == "fixture" else "0",
        })
        terminal = execute_webhook(n8n_cli, temp, workflow, env, plan, on_telemetry)
        persisted = read_json(path)
        require(terminal.get("run_id") == run_id and terminal.get("mode") == plan["mode"], "terminal run mismatch")
        require(all(terminal.get(k) == v for k, v in persisted.items()), "persisted report mismatch")
        transport = terminal.get("workflow_transport", {})
        require(transport.get("expected") == len(benchmark.jobs_for(plan)), "invalid transport contract")
        # Save the verified n8n envelope only to the same ignored, local run directory.
        write_json(path.parent / "n8n-report.json", terminal)
        return terminal


def run_fixture(n8n_cli: Path, output: Path, run_id: str, commit: str, *, publish_progress: bool = False) -> None:
    plan = fixture_plan(run_id)
    publisher = None
    if publish_progress:
        from integrations.n8n.connectors import monitoring_public_progress
        workflow = webhook_workflow(materialize_plan(plan), "a" * 64)
        publisher = monitoring_public_progress.authorized_publisher(plan, workflow)
    terminal = execute_plan(n8n_cli, plan, on_telemetry=publisher.publish if publisher else None)
    report = sanitize_report(terminal, run_id, commit)
    write_json(output, report)
    trace = read_json(benchmark.run_path(run_id) / "telemetry.json")
    require(trace["state"] == "completed" and trace["execution_id"] is not None, "native n8n workflow completion event missing")
    finished = {node["name"] for node in trace["nodes"] if node["status"] == "finished"}
    # The fixture selects the API route and the attention terminal. Browser,
    # portable demo and accepted-live branches must remain unobserved.
    not_on_fixture_route = {"Accepted Live Report", "Browser Route", "Simulate Candidate & Baseline",
                            "Score Synthetic Answers", "Portfolio Decision", "Candidate Timed Out?",
                            "Handle Simulated Timeout", "Normalize Executor Failure"}
    required = {node["name"] for node in trace["nodes"]} - not_on_fixture_route
    require(required == finished and all(row["status"] in telemetry.FINAL_PROBE_STATES for row in trace["probes"]),
            "native n8n node or probe evidence incomplete")
    write_json(output.with_name("telemetry.json"), trace)
    if publisher is not None and publisher.had_error:
        print("Public progress channel was unavailable at completion.", flush=True)
    print("Verified native n8n telemetry: " + str(len(finished)) + " finished nodes; 18/18 finalized probe records.", flush=True)
    print("Verified 18/18 fixture probes and zero transport errors; no provider calls.", flush=True)


def merge_history(existing: Path, incoming: Path, output: Path, commit: str) -> None:
    report = read_json(incoming)
    new = sanitize_report(report, report["run_id"], commit)
    old = read_json(existing) if existing.is_file() else []
    require(isinstance(old, list) and len(old) <= MAX_HISTORY, "invalid public history")
    by_id = {}
    for previous in old:
        clean = sanitize_report(previous, previous["run_id"])
        by_id[clean["run_id"]] = clean
    if new["run_id"] in by_id:
        require(by_id[new["run_id"]] == new, "run ID collision")
    by_id[new["run_id"]] = new
    latest = sorted(by_id.values(), key=lambda row: int(row["run_id"].rsplit("-", 1)[1]), reverse=True)
    write_json(output, latest[:MAX_HISTORY])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    run = sub.add_parser("run")
    run.add_argument("--n8n-cli", type=Path, required=True)
    run.add_argument("--output", type=Path, required=True)
    run.add_argument("--publish-progress", action="store_true")
    merge = sub.add_parser("merge-history")
    merge.add_argument("--existing", type=Path, required=True)
    merge.add_argument("--incoming", type=Path, required=True)
    merge.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    commit = os.environ.get("GITHUB_SHA", "")
    require(HEX_SHA.fullmatch(commit) is not None, "missing trusted checkout SHA")
    if args.action == "run":
        run_id = f"n8n-gh-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}-{time.time_ns() // 1_000_000}"
        run_fixture(args.n8n_cli, args.output, run_id, commit, publish_progress=args.publish_progress)
    else:
        merge_history(args.existing, args.incoming, args.output, commit)


if __name__ == "__main__":
    main()
