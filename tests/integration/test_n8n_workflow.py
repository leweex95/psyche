"""Offline n8n workflow and production adapter boundary tests."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from integrations.n8n.connectors import provider_benchmark as benchmark
from psyche import config as config_module

ROOT = Path(__file__).resolve().parents[2]


def test_launcher_rejects_scoped_browser_before_startup(tmp_path):
    shell = shutil.which("pwsh") or shutil.which("powershell")
    if not shell:
        pytest.skip("PowerShell unavailable")
    # No runtime or connectors in this tree, even if the scope guard regresses.
    launcher = tmp_path / "integrations/n8n/start.ps1"
    launcher.parent.mkdir(parents=True)
    shutil.copyfile(ROOT / "integrations/n8n/start.ps1", launcher)
    result = subprocess.run(
        [shell, "-NoProfile", "-NonInteractive", "-File", str(launcher), "-AllowTextGenHub"],
        env={**os.environ, "TEXTGENHUB_CONVERSATION_SCOPE_FILE": "synthetic-scope-marker"},
        capture_output=True, timeout=15,
    )
    assert result.returncode != 0 and b"Disposable evaluations require" in result.stderr
    assert b"synthetic-scope-marker" not in result.stderr + result.stdout


def test_exported_workflow_fixture():
    node = shutil.which("node")
    if node is None:
        if os.environ.get("CI", "").casefold() == "true":
            pytest.fail("Node.js is required for the canonical n8n workflow test")
        pytest.skip("Install Node.js for the optional local n8n integration test")
    result = subprocess.run(
        [node, str(ROOT / "tests" / "integration" / "test_n8n_workflow.js")],
        cwd=ROOT, env={**os.environ, "PYTHON": sys.executable, "PSYCHE_N8N_LIVE": "0"},
        capture_output=True, text=True, timeout=180, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "13 offline checks passed" in result.stdout


@pytest.mark.asyncio
async def test_live_probe_requires_host_opt_in_before_config(monkeypatch):
    monkeypatch.delenv("PSYCHE_N8N_LIVE", raising=False)
    monkeypatch.setattr(config_module, "load_config", lambda *_a: pytest.fail("must not read configuration"))
    with pytest.raises(benchmark.Blocked, match="live_environment_not_authorized"):
        await benchmark.live_probe({}, {}, {})


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["generation", "streaming", "structured"])
async def test_probe_uses_production_adapter_with_mock_transport(tmp_path, monkeypatch, kind):
    import dotenv

    monkeypatch.setenv("PSYCHE_N8N_LIVE", "1")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "synthetic-only-not-a-real-key")
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *_a, **_kw: False)
    config = config_module.Config(data_dir=tmp_path / "must-not-open")
    monkeypatch.setattr(config_module, "load_config", lambda *_a: config)
    payloads = []
    model = "deepseek-flash"

    async def responder(request):
        payload = json.loads(await request.aread())
        payloads.append(payload)
        if payload.get("stream"):
            chunk = {"id": "test", "object": "chat.completion.chunk", "created": 1,
                     "model": model, "choices": [{"index": 0, "delta": {"content": "OK"},
                                                  "finish_reason": "stop"}]}
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  text=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n")
        content = '{"ok": true}' if kind == "structured" else "OK"
        return httpx.Response(200, json={
            "id": "test", "object": "chat.completion", "created": 1, "model": model,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 3, "total_tokens": 14},
        })

    original_client = benchmark.probe_http_client

    def factory(plan, record, checkpoint):
        return original_client(plan, record, checkpoint, transport=httpx.MockTransport(responder))

    monkeypatch.setattr(benchmark, "probe_http_client", factory)
    plan = {"run_id": "n8n-test", "mode": "live", "max_output_tokens": 32, "timeout_seconds": 5}
    job = {"index": 0, "profile": {"id": "test", "provider": "deepseek", "model": model, "thinking": False},
           "probe": kind, "repetition": 1}
    record = benchmark.result_record(plan, job)
    checkpoints = []
    await benchmark.live_probe(plan, job, record, lambda: checkpoints.append(json.loads(json.dumps(record))))
    assert record["attempt"]["transport_state"] == "headers_received"
    assert record["attempt"]["http_status"] == 200
    assert record["attempt"]["duration_ms"] == record["latency_ms"]
    assert [r["attempt"]["transport_state"] for r in checkpoints] == [
        "not_observed", "admitted", "headers_received"]
    assert len({r["attempt"]["request_id"] for r in checkpoints}) == 1
    assert record["status"] == "passed", record
    assert record["logical_calls"] == 1
    assert record["identity"] == "match"
    assert record["latency_ms"] is not None
    assert len(payloads) == 1
    assert payloads[0]["max_tokens"] == 32
    assert payloads[0]["thinking"] == {"type": "disabled"}
    if kind == "streaming":
        assert payloads[0]["stream_options"] == {"include_usage": True}
        assert record["ttft_ms"] is not None
        assert record["input_tokens"] is None
    else:
        assert record["input_tokens"] == 11
        assert record["output_tokens"] == 3
    assert not config.data_dir.exists()
    assert "synthetic-only-not-a-real-key" not in json.dumps(record)


def test_monitoring_fixture_public_projection(tmp_path):
    from integrations.n8n.connectors import monitoring_fixture as monitoring

    run_id = "n8n-gh-100-1-1760000000000"
    plan = monitoring.fixture_plan(run_id)
    rows = []
    for job in benchmark.jobs_for(plan):
        row = benchmark.result_record(plan, job)
        benchmark.fixture_probe(job, row)
        rows.append(row)
    groups = benchmark.group_metrics(rows)
    counts = {"passed": 12, "unsupported": 3, "failed": 3}
    report = {
        "schema_version": 1, "run_id": run_id, "mode": "fixture",
        "contract": benchmark.contract(plan), "source": {"commit": "a" * 40, "dirty": False},
        "runner_sha256": benchmark.runner_hash(), "execution_status": "completed",
        "decision": "regression", "planned_probes": 18, "status_counts": counts,
        "logical_calls_observed": 0, "indeterminate_call_count": 0, "groups": groups,
        "comparison": benchmark.compare_groups(groups, None, plan),
        "actual_cost_usd": None, "fixture_only": True,
        "latency_method": "nearest_rank; successful probes only; process-per-probe (no warm connection reuse)",
        "workflow_transport": {"expected": 18, "observed": 18, "errors": 0, "statuses": counts},
        "attention_required": True, "private_field": "must not publish",
    }
    clean = monitoring.sanitize_report(report, run_id, "a" * 40)
    assert "private_field" not in clean
    js_report = json.loads(json.dumps(report).replace('"success_rate": 1.0', '"success_rate": 1').replace('"success_rate": 0.0', '"success_rate": 0'))
    assert monitoring.sanitize_report(js_report, run_id, "a" * 40) == clean
    with pytest.raises(ValueError):
        monitoring.sanitize_report({**report, "logical_calls_observed": False}, run_id)
    with pytest.raises(ValueError):
        monitoring.sanitize_report({**report, "mode": "live"}, run_id)
    with pytest.raises(ValueError):
        monitoring.sanitize_report({**report, "logical_calls_observed": 1}, run_id)
    with pytest.raises(ValueError):
        monitoring.sanitize_report({**report, "workflow_transport": {**report["workflow_transport"], "errors": 1}}, run_id)
    workflow = monitoring.materialize_workflow(run_id)
    assert workflow["id"] == monitoring.WORKFLOW_ID
    config = next(n for n in workflow["nodes"] if n["name"] == "Experiment Configuration")
    assert '"mode":"fixture"' in config["parameters"]["jsCode"]
    assert '"liveAuthorized":false' in config["parameters"]["jsCode"]
    wired = monitoring.webhook_workflow(workflow, "a" * 64)
    trigger = next(n for n in wired["nodes"] if n["type"] == "n8n-nodes-base.webhook")
    assert trigger["parameters"]["responseMode"] == "lastNode"
    assert trigger["parameters"]["path"] == "a" * 64
    assert monitoring.terminal_payload(json.dumps(report).encode("utf-8")) == report
    with pytest.raises(ValueError):
        monitoring.terminal_payload(b'{"data":{}}')
    incoming = tmp_path / "incoming.json"
    existing = tmp_path / "existing.json"
    history = tmp_path / "history.json"
    monitoring.write_json(incoming, report)
    monitoring.merge_history(existing, incoming, history, "a" * 40)
    assert monitoring.read_json(history) == [clean]
    monitoring.merge_history(history, incoming, existing, "a" * 40)
    assert monitoring.read_json(existing) == [clean]


def test_local_monitoring_plan_and_host_gate():
    from integrations.n8n.connectors import monitoring_local as local

    run_id = "n8n-local-123456abcdef-1760000000000"
    fixture = local.build_plan({"mode": "fixture"}, run_id, allow_live=False)
    assert len(benchmark.jobs_for(fixture)) == 18
    body = {"mode": "live", "authorized": True, "profiles": ["deepseek-flash", "deepseek-pro"],
            "openai_model": "", "repetitions": 3, "max_output_tokens": 128}
    with pytest.raises(ValueError):
        local.build_plan(body, run_id, allow_live=False)
    with pytest.raises(ValueError):
        local.build_plan({**body, "authorized": False}, run_id, allow_live=True)
    with pytest.raises(ValueError):
        local.build_plan({**body, "profiles": ["textgenhub"]}, run_id, allow_live=True)
    with pytest.raises(ValueError):
        local.build_plan({**body, "max_output_tokens": 129}, run_id, allow_live=True)
    with pytest.raises(ValueError):
        local.build_plan({**body, "profiles": ["openai"], "openai_model": ""}, run_id, allow_live=True)
    plan = local.build_plan(body, run_id, allow_live=True)
    assert len(benchmark.jobs_for(plan)) == 18
    assert plan["max_logical_probes"] == 18
    assert plan["mode"] == "live"


def test_local_monitoring_api_denies_cross_origin(tmp_path):
    import threading
    from http.server import ThreadingHTTPServer
    from urllib.request import Request, urlopen
    from urllib.error import HTTPError

    from integrations.n8n.connectors import monitoring_local as local

    operator = local.Operator(tmp_path / "not-started", False)
    (tmp_path / "index.html").write_text("synthetic dashboard", encoding="utf-8")
    with ThreadingHTTPServer((local.HOST, 0), local.handler_for(operator, tmp_path)) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://{local.HOST}:{server.server_port}"
        headers = {"Host": f"{local.HOST}:{local.PORT}", "Sec-Fetch-Site": "same-origin"}
        try:
            def get(path, extra=None):
                return urlopen(Request(base + path, headers={**headers, **(extra or {})}), timeout=3)

            with pytest.raises(HTTPError, match="403"):
                get("/api/session", {"Sec-Fetch-Site": "cross-site"})
            with pytest.raises(HTTPError, match="403"):
                get("/api/session", {"Host": "untrusted.example"})
            with get("/api/session") as response:
                token = json.load(response)["token"]
            assert token == operator.token
            with pytest.raises(HTTPError, match="403"):
                get("/api/state")
            with get("/api/state", {"Authorization": "Bearer " + token}) as response:
                assert json.load(response) == {"live_enabled": False, "current": None}
            with pytest.raises(HTTPError, match="403"):
                get("/api/state", {"Authorization": "Bearer " + token, "Origin": "https://evil.example"})
            with pytest.raises(HTTPError, match="403"):
                urlopen(Request(base + "/api/run", data=b'{"mode":"fixture"}', headers={
                    **headers, "Authorization": "Bearer " + token,
                    "Content-Type": "application/json", "Origin": "https://evil.example",
                }), timeout=3)
            assert operator.current is None
            pages_headers = {"Host": f"{local.HOST}:{local.PORT}",
                             "Origin": local.PAGES_ORIGIN, "Sec-Fetch-Site": "cross-site",
                             "Referer": local.PAGES_ORIGIN + "/psyche-monitoring/"}
            preflight = Request(base + "/api/direct/state", method="OPTIONS", headers={
                **pages_headers, "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "authorization,accept",
                "Access-Control-Request-Private-Network": "true",
            })
            with urlopen(preflight, timeout=3) as response:
                assert response.status == 204
                assert response.headers["Access-Control-Allow-Origin"] == local.PAGES_ORIGIN
                assert response.headers["Access-Control-Allow-Private-Network"] == "true"
                assert response.headers.get("Access-Control-Allow-Credentials") is None
            with get("/api/session", pages_headers) as response:
                assert response.headers["Access-Control-Allow-Origin"] == local.PAGES_ORIGIN
                pages_token = json.load(response)["token"]
            with get("/api/state", {**pages_headers, "Authorization": "Bearer " + pages_token}) as response:
                assert json.load(response) == {"live_enabled": False, "current": None}
            with pytest.raises(HTTPError, match="403"):
                urlopen(Request(base + "/api/session", headers={
                    **pages_headers, "Origin": "https://leweex95.github.io.attacker.example",
                }), timeout=3)
            with pytest.raises(HTTPError, match="403"):
                urlopen(Request(base + "/api/session", headers={
                    **pages_headers, "Referer": local.PAGES_ORIGIN + "/untrusted-page/",
                }), timeout=3)
            with get(local.BASE) as response:
                assert response.read() == b"synthetic dashboard"
            with pytest.raises(HTTPError, match="404"):
                get(local.BASE + "../secret.txt")
        finally:
            server.shutdown()
            thread.join(timeout=3)



def test_local_operator_fails_closed_after_interrupted_live_run(tmp_path):
    from integrations.n8n.connectors import monitoring_local as local

    operator = local.Operator(tmp_path / "not-started", True)
    operator.current = {"run_id": "n8n-local-123456abcdef-1760000000000", "mode": "live",
                        "status": "incomplete", "planned": 18, "error": None}
    with pytest.raises(ValueError, match="Review the interrupted live run"):
        operator.start({"mode": "fixture"})


def test_monitoring_waits_for_workflow_not_just_http(tmp_path, monkeypatch):
    from integrations.n8n.connectors import monitoring_fixture as monitoring

    name = "Psyche Fixture"
    log = tmp_path / "n8n.log"
    log.write_text("Task Broker ready", encoding="utf-8")
    process = type("Process", (), {"poll": lambda self: None})()
    calls = []

    def advance(_seconds):
        if not calls:
            log.write_text(
                f'Activated workflow "{name}" (ID: {monitoring.WORKFLOW_ID})\n'
                'Registered runner "JS Task Runner" (synthetic)\n'
                'Editor is now accessible via:\n', encoding="utf-8",
            )

    def http(port, method, path, timeout):
        assert monitoring.startup_markers(log.read_text(encoding="utf-8"), name)["activated"]
        assert monitoring.startup_markers(log.read_text(encoding="utf-8"), name)["runner_registered"]
        calls.append((method, path))
        return 200, b"{}"

    monkeypatch.setattr(monitoring.time, "sleep", advance)
    monkeypatch.setattr(monitoring, "http_call", http)
    monitoring.wait_for_workflow(12345, process, log, name)
    assert calls == [("GET", "/healthz/readiness")]
    log.write_text(f'Issue on initial workflow activation try of "{name}" (ID: {monitoring.WORKFLOW_ID}) (startup)',
                   encoding="utf-8")
    with pytest.raises(ValueError, match="activation failed"):
        monitoring.wait_for_workflow(12345, process, log, name)
    assert calls == [("GET", "/healthz/readiness")]


def test_monitoring_startup_markers_require_expected_workflow():
    from integrations.n8n.connectors import monitoring_fixture as monitoring

    markers = monitoring.startup_markers(
        'Activated workflow "Another" (ID: other)\nRegistered runner "Python Task Runner" (test)\n'
        'Editor is now accessible via:\nTask Broker ready', "Psyche Fixture",
    )
    assert markers == {"activated": False, "runner_registered": False, "editor_ready": True,
                       "activation_failed": False, "broker_ready": True}


def test_monitoring_progress_watchdog_allows_slow_advancing_work(monkeypatch):
    from integrations.n8n.connectors import monitoring_fixture as monitoring

    plan = monitoring.fixture_plan("n8n-gh-100-1-1760000000000")
    process = type("Process", (), {"poll": lambda self: None})()
    clock = iter([0, 0, 80, 160, 240])
    progress = iter([0, 3, 6, 18])
    monkeypatch.setattr(monitoring.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(monitoring, "finished_probes", lambda _plan: next(progress))

    class Response:
        calls = 0

        def result(self, timeout=None):
            self.calls += 1
            if self.calls < 4:
                raise TimeoutError
            return 200, b"report"

        def done(self):
            return False

    assert monitoring.await_webhook_response(Response(), process, plan) == (200, b"report")


def test_monitoring_progress_watchdog_stops_stalled_execution(monkeypatch):
    from integrations.n8n.connectors import monitoring_fixture as monitoring

    plan = monitoring.fixture_plan("n8n-gh-100-1-1760000000000")
    process = type("Process", (), {"poll": lambda self: None})()
    clock = iter([0, 0, 91])
    monkeypatch.setattr(monitoring.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(monitoring, "finished_probes", lambda _plan: 0)

    class Response:
        def result(self, timeout=None):
            raise TimeoutError

        def done(self):
            return False

    with pytest.raises(ValueError, match="execution stalled"):
        monitoring.await_webhook_response(Response(), process, plan)


def test_monitoring_probe_progress_excludes_unfinished_claims(tmp_path, monkeypatch):
    from integrations.n8n.connectors import monitoring_fixture as monitoring

    plan = monitoring.fixture_plan("n8n-gh-100-1-1760000000000")
    monkeypatch.setattr(benchmark, "ROOT", tmp_path)
    monkeypatch.setattr(benchmark, "RUNS", tmp_path / "runs")
    directory = benchmark.run_path(plan["run_id"]) / "probes"
    directory.mkdir(parents=True)
    for job in benchmark.jobs_for(plan)[:3]:
        row = benchmark.result_record(plan, job)
        if job["index"] == 0:
            benchmark.fixture_probe(job, row)
        elif job["index"] == 2:
            row.update(status="passed", run_id="n8n-other")
        monitoring.write_json(directory / f'{job["index"]:04}.json', row)
    assert monitoring.finished_probes(plan) == 1


def test_monitoring_diagnostics_never_echo_raw_response():
    from integrations.n8n.connectors import monitoring_fixture as monitoring

    assert monitoring.safe_failure_codes(
        b'{"message":"prepare_invalid_json","private":"synthetic-secret"}'
    ) == ["prepare_invalid_json"]
    assert monitoring.safe_failure_codes("unexpected prepare_invalid_json_suffix") == []
    assert monitoring.safe_failure_codes("unknown synthetic-secret") == []


def test_native_telemetry_projects_only_correlated_metadata(tmp_path, monkeypatch):
    from integrations.n8n.connectors import monitoring_fixture as monitoring
    from integrations.n8n.connectors import monitoring_telemetry as telemetry

    monkeypatch.setattr(benchmark, "ROOT", tmp_path)
    monkeypatch.setattr(benchmark, "RUNS", tmp_path / "runs")
    plan = monitoring.fixture_plan("n8n-gh-100-1-1760000000000")
    workflow = monitoring.materialize_plan(plan)
    node = workflow["nodes"][0]
    log = tmp_path / telemetry.EVENT_LOG

    def event(kind, execution="42", **payload):
        return {"eventName": "n8n." + kind, "ts": "2026-01-01T00:00:00.000Z",
                "payload": {"workflowId": workflow["id"], "executionId": execution,
                            "private": "do-not-export", **payload}}

    lines = [event("workflow.started"),
             event("node.started", nodeId=node["id"], nodeName=node["name"]),
             event("node.finished", execution="43", nodeId=node["id"], nodeName=node["name"]),
             event("node.finished", nodeId=node["id"], nodeName="forged"),
             event("node.finished", nodeId=node["id"], nodeName=node["name"]),
             event("workflow.success")]
    log.write_text("\n".join(json.dumps(row) for row in lines) + "\n{", encoding="utf-8")
    trace = telemetry.snapshot(log, workflow, plan)
    assert trace["execution_id"] == "42"
    assert trace["state"] == "completed"
    assert trace["nodes"][0]["status"] == "finished"
    assert trace["nodes"][1]["status"] == "unobserved"
    ids = {n["name"]: n["id"] for n in workflow["nodes"]}
    edges = {(e["from"], e["to"], e["output"]) for e in trace["edges"]}
    for source, target, output in (
        ("Loop Over Probes", "Inspect Probe Outcomes", 0),
        ("Loop Over Probes", "Browser Provider?", 1),
        ("Browser Provider?", "Browser Route", 0),
        ("Browser Provider?", "API Route", 1),
        ("Probe Command Succeeded?", "Normalize Live Outcome", 0),
        ("Probe Command Succeeded?", "Normalize Executor Failure", 1),
        ("Candidate Timed Out?", "Handle Simulated Timeout", 0),
    ):
        assert (ids[source], ids[target], output) in edges
    assert len(edges) == len(trace["edges"])
    assert len(trace["probes"]) == 18
    assert "do-not-export" not in json.dumps(trace)
    assert telemetry.event_trace(tmp_path / "missing", workflow)["available"] is False
    directory = benchmark.run_path(plan["run_id"]) / "probes"
    directory.mkdir(parents=True)
    job = benchmark.jobs_for(plan)[0]
    row = benchmark.result_record(plan, job)
    monitoring.write_json(directory / "0000.json", row)
    assert telemetry.probe_snapshot(plan)[0]["status"] == "running"
    benchmark.fixture_probe(job, row)
    monitoring.write_json(directory / "0000.json", row)
    assert telemetry.probe_snapshot(plan)[0]["status"] == "passed"
    monitoring.write_json(directory / "0000.json", {**row, "profile_id": "unrelated"})
    assert telemetry.probe_snapshot(plan)[0]["status"] == "unobserved"


def test_native_telemetry_does_not_infer_success_from_node_finished(tmp_path):
    from integrations.n8n.connectors import monitoring_fixture as monitoring
    from integrations.n8n.connectors import monitoring_telemetry as telemetry

    workflow = monitoring.materialize_workflow("n8n-gh-100-1-1760000000000")
    node = workflow["nodes"][0]
    log = tmp_path / telemetry.EVENT_LOG
    base = {"workflowId": workflow["id"], "executionId": "1"}
    events = [
        ("workflow.started", base),
        ("node.finished", {**base, "nodeId": node["id"], "nodeName": node["name"]}),
        ("workflow.failed", {**base, "lastNodeExecuted": node["name"], "errorMessage": "private"}),
    ]
    log.write_text("\n".join(json.dumps({"eventName": "n8n." + kind,
                                         "ts": "2026-01-01T00:00:00Z", "payload": payload})
                              for kind, payload in events), encoding="utf-8")
    result = telemetry.event_trace(log, workflow)
    assert result["state"] == "failed"
    assert result["nodes"][0]["status"] == "failed"
    assert "private" not in json.dumps(result)


def test_public_progress_projection_and_branch_creation(tmp_path, monkeypatch):
    from integrations.n8n.connectors import monitoring_fixture as monitoring
    from integrations.n8n.connectors import monitoring_public_progress as public
    from integrations.n8n.connectors import monitoring_telemetry as telemetry

    monkeypatch.setattr(benchmark, "ROOT", tmp_path)
    monkeypatch.setattr(benchmark, "RUNS", tmp_path / "runs")
    plan = monitoring.fixture_plan("n8n-gh-100-1-1760000000000")
    workflow = monitoring.webhook_workflow(monitoring.materialize_plan(plan), "a" * 64)
    trace = telemetry.snapshot(tmp_path / "missing", workflow, plan)
    trace["private"] = "do-not-export"
    trace["nodes"][0]["private"] = "do-not-export"
    assert "do-not-export" not in json.dumps(public.public_trace(trace, plan, workflow))
    with pytest.raises(ValueError):
        public.public_trace(trace, {**plan, "mode": "live"}, workflow)
    with pytest.raises(ValueError):
        public.public_trace({**trace, "run_id": "unrelated"}, plan, workflow)
    publisher = public.GitHubProgress("synthetic-token", plan, workflow)
    calls = []

    def request(method, path, body=None, allow_missing=False):
        calls.append((method, path, body))
        if method == "GET":
            assert allow_missing
            return None
        if path == "/git/blobs":
            return {"sha": "blob"}
        if path == "/git/trees":
            return {"sha": "tree"}
        if path == "/git/commits":
            return {"sha": "commit"}
        if path == "/git/refs":
            return {"ref": "refs/heads/monitoring-progress"}
        assert method == "PUT" and path == "/contents/progress.json"
        return {"content": {"sha": "new-blob"}}

    monkeypatch.setattr(publisher, "request", request)
    publisher.publish(trace)
    assert publisher.sha == "new-blob"
    assert calls[-1][2]["branch"] == "monitoring-progress"
    assert calls[-1][2]["sha"] == "blob"
    publisher.publish(trace)
    assert len(calls) == 7
    publisher.publish({**trace, "state": "completed"})
    assert len(calls) == 8
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    with pytest.raises(ValueError, match="main dispatch"):
        public.authorized_publisher(plan, workflow)


def test_safety_workflow_runs_real_fault_matrix_and_projects_only_aggregates(tmp_path, monkeypatch):
    from integrations.n8n.connectors import safety_benchmark as safety

    monkeypatch.setattr(benchmark, "ROOT", tmp_path)
    monkeypatch.setattr(benchmark, "RUNS", tmp_path / "runs")
    run_id = "n8n-safety-local-abcdef123456-1760000000000"
    workflow = safety.materialize(run_id)
    assert workflow["id"] == safety.WORKFLOW_ID
    assert len(workflow["nodes"]) == 6
    for index in range(len(safety.MODES)):
        row = safety.run_mode(run_id, index)
        assert row["status"] in {"passed", "failed"}
        assert row["result"]["case_count"] == 18
    with pytest.raises(FileExistsError):
        safety.run_mode(run_id, 0)
    report = safety.finalize(run_id)
    assert report["case_executions"] == 108
    assert report["provider_calls"] == 0
    assert report["decision"] == ("pass" if all(m["invariants_hold"] for m in report["modes"]) else "attention_required")
    assert all("cases" not in m for m in report["modes"])
    # Git provenance is intentionally unknown in the temporary test root.
    clean = safety.clean_report({**report, "source": {"commit": "a" * 40, "dirty": False},
                                 "private": "do-not-export"}, run_id, "a" * 40)
    assert "private" not in clean
    with pytest.raises(ValueError):
        safety.clean_report({**clean, "provider_calls": 1}, run_id)
    with pytest.raises(ValueError):
        safety.clean_report({**clean, "modes": clean["modes"][:5]}, run_id)


def test_public_safety_progress_is_isolated_from_provider_and_private_runs(tmp_path, monkeypatch):
    from integrations.n8n.connectors import monitoring_fixture as monitoring
    from integrations.n8n.connectors import monitoring_public_progress as public
    from integrations.n8n.connectors import monitoring_telemetry as telemetry
    from integrations.n8n.connectors import safety_benchmark as safety

    monkeypatch.setattr(benchmark, "ROOT", tmp_path)
    monkeypatch.setattr(benchmark, "RUNS", tmp_path / "runs")
    plan = safety.plan_for("n8n-safety-gh-100-1-1760000000000")
    workflow = monitoring.webhook_workflow(safety.materialize(plan["run_id"]), "a" * 64)
    trace = telemetry.snapshot(tmp_path / "missing", workflow, plan)
    assert public.progress_branch(plan, workflow) == public.SAFETY_BRANCH
    assert len(public.public_trace(trace, plan, workflow)["probes"]) == 6
    publisher = public.GitHubProgress("synthetic-token", plan, workflow)
    assert publisher.branch == "monitoring-safety-progress"
    private = safety.plan_for("n8n-safety-local-abcdef123456-1760000000000")
    with pytest.raises(ValueError):
        public.GitHubProgress("synthetic-token", private, workflow)
    with pytest.raises(ValueError):
        public.public_trace(trace, plan, {**workflow, "id": monitoring.WORKFLOW_ID})


def test_direct_monitor_one_use_ticket_and_offline_schedule(tmp_path, monkeypatch):
    from integrations.n8n.connectors import monitoring_dispatch as dispatch
    from integrations.n8n.connectors import monitoring_workflows as managed
    from integrations.n8n.connectors import monitoring_local as local

    monkeypatch.setattr(dispatch, "ROOT", tmp_path)
    monkeypatch.setattr(dispatch, "TICKETS", tmp_path / "tickets")
    monkeypatch.setenv("PSYCHE_N8N_CI_FIXTURES", "1")
    plan = local.build_plan({"mode": "fixture"}, "n8n-local-123456abcdef-1760000000000", allow_live=False)
    ticket = "a" * 32
    dispatch.issue(ticket, "provider", plan)
    assert dispatch.resolve("provider", ticket, "10")["config"] == plan
    with pytest.raises(FileExistsError):
        dispatch.resolve("provider", ticket, "11")
    assert dispatch.resolve("provider", "offline", "12")["config"]["mode"] == "fixture"
    workflow = managed.make_workflow("provider", "psyche-monitor-" + "b" * 64, True)
    assert any(n["type"].endswith(".scheduleTrigger") for n in workflow["nodes"])
    assert any(n["type"].endswith(".manualTrigger") for n in workflow["nodes"])
    assert workflow["settings"]["saveExecutionProgress"]
    assert managed.classify(managed.original("provider")) == "provider"
    assert managed.classify(workflow) is None
    live = local.build_plan({"mode": "live", "authorized": True, "profiles": ["deepseek-flash", "deepseek-pro"],
                             "openai_model": "", "repetitions": 20, "max_output_tokens": 128},
                            "n8n-local-123456abcdef-1760000000000", allow_live=True, max_repetitions=20)
    dispatch.issue("c" * 32, "provider", live)
    monkeypatch.delenv("PSYCHE_N8N_LIVE", raising=False)
    with pytest.raises(benchmark.Blocked):
        dispatch.resolve("provider", "c" * 32, "13")
    monkeypatch.setenv("PSYCHE_N8N_LIVE", "1")
    assert dispatch.resolve("provider", "c" * 32, "13")["liveAuthorized"] is True


def test_direct_monitor_discovery_running_and_persistent_history(tmp_path, monkeypatch):
    from integrations.n8n.connectors import monitoring_direct as direct

    monkeypatch.setattr(direct, "ROOT", tmp_path)
    client = direct.N8n(5678, "synthetic-token")
    queries = []
    def request(method, path, *, query=None, body=None, api=True):
        queries.append((method, path, query))
        return {"data": [], "nextCursor": None}
    monkeypatch.setattr(client, "request", request)
    assert client.executions() == ([], False)
    assert queries[0][2]["status"] == "running"
    assert "status" not in queries[1][2]
    store = direct.History(tmp_path / "history.sqlite3")
    row = direct.metadata({"id": "42", "workflowId": "abc", "status": "running", "mode": "manual",
                           "startedAt": "2026-01-01T00:00:00Z", "data": {"private": "do-not-export"}})
    store.upsert(row)
    store.upsert({**row, "status": "success"})
    restored = direct.History(tmp_path / "history.sqlite3")
    assert len(restored.rows("abc")) == 1
    assert restored.get("42")["status"] == "success"
    assert "do-not-export" not in json.dumps(restored.rows())
    restored.detail("42", {"output": {"test": True}}, None)
    restored.upsert({**row, "workflow_id": "different", "started_ms": row["started_ms"] + 1})
    assert restored.get("42")["detail"] is None
    assert direct.evaluate_alert({**row, "status": "error"}, None, [])["kind"] == "execution_failure"
    assert direct.evaluate_alert(row, {"output": {"fixture_only": True, "decision": "regression"}}, []) is None


def test_direct_monitor_never_returns_unrelated_payload(tmp_path, monkeypatch):
    from integrations.n8n.connectors import monitoring_direct as direct
    from integrations.n8n.connectors import monitoring_workflows as managed

    monkeypatch.setattr(direct, "ROOT", tmp_path)
    monitor = direct.Monitor(5678, False, store=tmp_path / "history.sqlite3")
    workflow = managed.original("provider")
    workflow.update(id="abc", active=False)
    unrelated = {"id": "other", "name": "Unrelated workflow", "active": False,
                 "nodes": [], "connections": {}}
    class Client:
        def workflows(self):
            return [workflow, unrelated], False
        def executions(self):
            return [{"id": "5", "workflowId": "other", "status": "success", "mode": "manual",
                     "startedAt": "2026-01-01T00:00:00Z", "data": "private"}], False
        def execution(self, _eid):
            pytest.fail("unrelated payload must not be fetched")
    monitor.client = Client()
    monitor.sync()
    snapshot = monitor.snapshot()
    assert snapshot["connected"]
    assert len(snapshot["workflows"]) == 2
    assert monitor.inspect("5")["detail"]["output"] is None
    assert monitor.inspect("5")["detail"]["source"] == "n8n_metadata_only"
    assert "private" not in json.dumps(snapshot)


@pytest.mark.parametrize("kind", ["provider", "safety"])
def test_direct_workflow_fingerprint_accepts_only_known_n8n_defaults(kind):
    import copy

    from integrations.n8n.connectors import monitoring_workflows as managed

    original = managed.make_workflow(kind, "psyche-monitor-" + "a" * 64, True)
    snapshot = copy.deepcopy(original)
    for node in snapshot["nodes"]:
        if node["type"] == "n8n-nodes-base.code":
            node["parameters"].update(mode="runOnceForAllItems", language="javaScript", notice="")
        elif node["type"] == "n8n-nodes-base.webhook":
            node["parameters"].update(multipleMethods=False, contentTypeNotice="")
        elif node["type"] in {"n8n-nodes-base.manualTrigger", "n8n-nodes-base.scheduleTrigger"}:
            node["parameters"]["notice"] = ""
        elif node["type"] == "n8n-nodes-base.if":
            node["parameters"]["looseTypeValidation"] = False
    expected = managed.fingerprint(original)
    assert managed.fingerprint(snapshot) == expected
    for node_type, key, altered in (
        ("code", "mode", "runOnceForEachItem"),
        ("code", "language", "pythonNative"),
        ("code", "jsCode", "return [];"),
        ("code", "unknownParameter", True),
        ("code", "notice", "unexpected"),
        ("webhook", "multipleMethods", True),
        ("webhook", "path", "changed"),
        ("executeCommand", "command", "changed"),
    ):
        changed = copy.deepcopy(snapshot)
        node = next(n for n in changed["nodes"] if n["type"].endswith("." + node_type))
        node["parameters"][key] = altered
        assert managed.fingerprint(changed) != expected
    changed = copy.deepcopy(snapshot)
    changed["connections"].clear()
    assert managed.fingerprint(changed) != expected
    changed = copy.deepcopy(snapshot)
    changed["nodes"][0]["disabled"] = True
    assert managed.fingerprint(changed) != expected


def test_persistent_n8n_readiness_requires_editor_routes():
    import runpy

    smoke = runpy.run_path(str(Path(__file__).with_name("n8n_direct_smoke.py")))
    ready = smoke["persistent_ready"]
    runner = 'Registered runner "JS Task Runner"'
    editor = "Editor is now accessible via:"
    assert not ready(200, runner)
    assert not ready(200, editor)
    assert not ready(503, runner + "\n" + editor)
    assert ready(200, runner + "\n" + editor)


def test_llmops_operations_projection_and_catalog(tmp_path, monkeypatch):
    from integrations.n8n.connectors import monitoring_direct as direct
    from evals.registry import SUITES

    monkeypatch.setattr(direct, "ROOT", tmp_path)
    monitor = direct.Monitor(5678, False, store=tmp_path / "history.sqlite3")
    monitor.workflows = {"provider-id": {}, "safety-id": {}}
    monitor.client = object()
    monitor.last = 1760000000000
    monitor.error = None
    for eid, wid in (("1", "provider-id"), ("2", "safety-id"), ("3", "removed-id")):
        row = direct.metadata({"id": eid, "workflowId": wid, "status": "success", "mode": "manual",
                               "startedAt": "2026-01-01T00:00:00Z"})
        monitor.history.upsert(row)
        monitor.history.detail(eid, {"output": None, "private": "do-not-export"}, None)
    projected = monitor.operations()
    assert projected["schema_version"] == 1 and projected["connected"]
    assert projected["history_limit"] == direct.MAX_HISTORY
    assert {row["id"] for row in projected["executions"]} == {"1", "2"}
    assert all(not row["output_available"] for row in projected["executions"])
    assert "private" not in json.dumps(projected)
    assert "removed-id" not in json.dumps(projected)
    monitor.disconnect()
    assert monitor.operations()["executions"] == []
    assert not monitor.operations()["connected"]
    catalog = monitor.evaluation_catalog()
    assert catalog["schema_version"] == 1
    from integrations.n8n.connectors import monitoring_model_evaluation as model_evaluation
    assert {row["id"] for row in catalog["suites"]} == set(SUITES) | {model_evaluation.historical.SUITE}
    assert {row["id"] for row in catalog["suites"] if row["monitor_dispatch_supported"]} == {"retrieval-local", "safety", *model_evaluation.ALL_SUITE_COUNTS}
    assert all(set(row) == {"id", "operation", "evaluator_version", "engine_live_supported",
                           "monitor_dispatch_supported"} for row in catalog["suites"])


@pytest.mark.parametrize("allow_live", [False, True])
def test_llmops_read_endpoints_require_private_session(tmp_path, monkeypatch, allow_live):
    import threading
    from http.server import ThreadingHTTPServer
    from urllib.request import Request, urlopen
    from urllib.error import HTTPError

    from integrations.n8n.connectors import monitoring_direct as direct, monitoring_local as local

    monkeypatch.setattr(direct, "ROOT", tmp_path)
    monitor = direct.Monitor(5678, allow_live, store=tmp_path / "history.sqlite3")
    operator = local.Operator(tmp_path / "not-started", allow_live)
    with ThreadingHTTPServer((local.HOST, 0), local.handler_for(operator, tmp_path, monitor)) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://{local.HOST}:{server.server_port}"
        headers = {"Host": f"{local.HOST}:{local.PORT}", "Sec-Fetch-Site": "same-origin"}
        try:
            for endpoint in ("operations", "evaluations", "finops"):
                url = base + "/api/direct/" + endpoint
                with pytest.raises(HTTPError, match="403"):
                    urlopen(Request(url, headers=headers), timeout=3)
                with pytest.raises(HTTPError, match="403"):
                    urlopen(Request(url, headers={**headers, "Authorization": "Bearer " + operator.token,
                                                 "Origin": "https://evil.example"}), timeout=3)
                with urlopen(Request(url, headers={**headers, "Authorization": "Bearer " + operator.token}),
                             timeout=3) as response:
                    assert json.load(response)["schema_version"] == 1
            # The superseded direct controlled-evaluation controller must not
            # reappear alongside the native workflow authorization boundary.
            auth = {**headers, "Authorization": "Bearer " + operator.token}
            for endpoint in ("evaluation-runs", "evaluation-runs/eval-" + "0" * 24, "m5"):
                with pytest.raises(HTTPError, match="404"):
                    urlopen(Request(base + "/api/direct/" + endpoint, headers=auth), timeout=3)
            with pytest.raises(HTTPError, match="403"):
                urlopen(Request(base + "/api/direct/evaluation-run",
                                data=b'{"suite":"safety","authorized":true}',
                                headers={**auth, "Origin": local.ORIGIN,
                                         "Content-Type": "application/json"}, method="POST"), timeout=3)
            # The removed M5 subprocess must not bypass native browser/paid admission.
            with pytest.raises(HTTPError, match="403"):
                urlopen(Request(base + "/api/direct/m5-run",
                                data=b'{"provider":"deepseek","authorized":true,"allow_paid":true}',
                                headers={**auth, "Origin": local.ORIGIN,
                                         "Content-Type": "application/json"}, method="POST"), timeout=3)
        finally:
            server.shutdown()
            thread.join(timeout=3)


def test_operational_monitor_excludes_fixture_evidence(tmp_path, monkeypatch):
    from integrations.n8n.connectors import monitoring_direct as direct
    from integrations.n8n.connectors import monitoring_dispatch as dispatch

    monkeypatch.setattr(direct, "ROOT", tmp_path)
    monkeypatch.delenv("PSYCHE_N8N_CI_FIXTURES", raising=False)
    with pytest.raises(benchmark.Blocked, match="fixture_execution_test_only"):
        dispatch.resolve("provider", "offline", "1")
    monitor = direct.Monitor(5678, False, store=tmp_path / "history.sqlite3")
    monitor.workflows = {"provider-id": {"id": "provider-id", "name": "Provider"}}
    for eid in ("1", "2", "3"):
        row = direct.metadata({"id": eid, "workflowId": "provider-id", "status": "success",
                               "mode": "manual", "startedAt": "2026-01-01T00:00:00Z"})
        monitor.history.upsert(row)
    monitor.history.detail("1", {"output": {"fixture_only": True}}, None)
    monitor.history.detail("2", {"output": None, "output_state": "ci_fixture_excluded"}, None)
    assert [r["id"] for r in monitor.history_for("provider-id")] == ["3"]
    assert [r["id"] for r in monitor.operations()["executions"]] == ["3"]
    assert monitor.snapshot()["workflows"][0]["latest"]["id"] == "3"
    with pytest.raises(ValueError):
        monitor.inspect("1")


def test_finops_pricing_snapshot_and_partial_coverage():
    from integrations.n8n.connectors import monitoring_finops as finops

    catalog = finops.validate_catalog({"schema_version": 1, "effective_at": "2026-01-01T00:00:00Z",
                                       "rates": [{"provider": "deepseek", "model": "model-test",
                                                  "input_usd_per_million": "2",
                                                  "output_usd_per_million": "4"}]})
    row = {"index": 0, "mode": "live", "logical_calls": 1, "provider": "deepseek",
           "requested_model": "model-test", "served_model": "model-test", "identity": "match",
           "probe": "generation", "status": "passed", "input_tokens": 1000, "output_tokens": 500,
           "usage_source": "reported", "retry_count": 0}
    summary = finops.summarize([row, {**row, "index": 1, "logical_calls": None, "status": "indeterminate"},
                               {**row, "index": 2, "logical_calls": 0, "status": "blocked"}], catalog)
    assert summary["estimated_cost_usd"] == 0.004
    assert summary["actual_cost_usd"] is None
    assert summary["coverage"] == "partial"
    assert summary["priced_attempts"] == summary["unpriced_or_indeterminate_attempts"] == 1
    assert summary["entries"][1]["estimated_cost_usd"] is None
    assert finops.validate_summary(summary) == summary
    with pytest.raises(ValueError):
        finops.validate_summary({**summary, "estimated_cost_usd": 123})
    with pytest.raises(ValueError):
        finops.validate_summary({**summary, "entries": [{**summary["entries"][0], "private": "do-not-export"}, summary["entries"][1]]})
    assert finops.summarize([row], None)["estimated_cost_usd"] is None
    assert finops.estimate_probe({**row, "retry_count": 1}, catalog) is None
    assert finops.estimate_probe({**row, "usage_source": "partial_reported"}, catalog) is None
    assert finops.estimate_probe({**row, "served_model": "different"}, catalog) is None
    with pytest.raises(ValueError):
        finops.validate_catalog({**catalog, "rates": catalog["rates"] * 2})


def test_finops_history_excludes_fixture_and_retains_unknown_output(tmp_path, monkeypatch):
    from integrations.n8n.connectors import monitoring_direct as direct

    monkeypatch.setattr(direct, "ROOT", tmp_path)
    monitor = direct.Monitor(5678, False, store=tmp_path / "history.sqlite3")
    monitor.workflows = {"provider-id": {"id": "provider-id", "kind": "provider"}}
    for eid in ("1", "2", "3"):
        row = direct.metadata({"id": eid, "workflowId": "provider-id", "status": "success",
                               "mode": "manual", "startedAt": "2026-01-01T00:00:00Z"})
        monitor.history.upsert(row)
    monitor.history.detail("1", {"output_state": "validated", "output": {"mode": "fixture", "fixture_only": True}}, None)
    monitor.history.detail("2", {"output_state": "validated", "output": {"mode": "live", "fixture_only": False}}, None)
    result = monitor.finops_history()
    assert {r["id"] for r in result["runs"]} == {"2", "3"}
    unknown = next(r for r in result["runs"] if r["id"] == "3")
    assert unknown["data_kind"] is None and unknown["output_available"] is False
    assert unknown["coverage"] == "unavailable" and unknown["actual_cost_usd"] is None
    assert result["runs"][0]["estimated_cost_usd"] is None
    assert result["runs"][0]["actual_cost_usd"] is None
    assert result["runs"][0]["coverage"] == "unavailable"


def test_native_retrieval_missing_cache_and_identity(tmp_path, monkeypatch):
    from integrations.n8n.connectors import monitoring_retrieval as retrieval
    from integrations.n8n.connectors import monitoring_workflows as workflows
    from integrations.n8n.connectors import monitoring_direct as direct

    monkeypatch.setattr(retrieval, "ROOT", tmp_path)
    monkeypatch.setattr(retrieval, "MODEL_PATH", tmp_path / "model")
    monkeypatch.setattr(retrieval, "RUNS", tmp_path / "runs")
    with pytest.raises(ValueError, match="not provisioned"):
        retrieval.execute("n8n-retrieval-42-1760000000000")
    assert not (tmp_path / "runs").exists()
    with pytest.raises(ValueError):
        retrieval.run_path("../private")
    workflow = workflows.make_workflow("retrieval", "psyche-monitor-" + "a" * 64, False)
    assert any(node["name"] == "Execute Local Retrieval Cases" for node in workflow["nodes"])
    assert direct.run_id_matches("n8n-retrieval-42-1760000000000", "42", "retrieval")
    assert not direct.run_id_matches("n8n-retrieval-42-1760000000000", "43", "retrieval")
    assert workflows.classify(workflows.original("retrieval")) == "retrieval"


def test_retrieval_projection_strict_numeric_metrics():
    from integrations.n8n.connectors import monitoring_retrieval as retrieval

    metric = {"name": "retrieval_mrr", "unit": "ratio", "evidence_class": "automated_proxy",
              "status": "measured", "value": 0.5, "aggregation": "mean", "private": "do-not-export"}
    assert retrieval.metrics([metric]) == [{k: v for k, v in metric.items() if k != "private"}]
    for invalid in ({**metric, "name": "arbitrary"}, {**metric, "value": 2},
                    {**metric, "value": float("nan")}, {**metric, "status": "missing"}):
        with pytest.raises(ValueError):
            retrieval.metrics([invalid])


@pytest.mark.asyncio
async def test_attempt_admission_denies_second_send_and_failed_checkpoint():
    from uuid import uuid4

    calls = []

    async def responder(request):
        calls.append(request.method)
        return httpx.Response(200, text="synthetic")

    def record():
        return {"provider": "deepseek", "requested_model": "deepseek-flash", "thinking": False,
                "probe": "generation",
                "attempt": {"request_id": str(uuid4()), "transport_state": "not_observed",
                            "admitted_at_ms": None, "http_status": None,
                            "headers_elapsed_ms": None, "duration_ms": None}}

    payload = {"model": "deepseek-flash", "messages": [{"role": "user", "content": benchmark.synthetic_prompt("generation")}],
               "temperature": 0, "max_tokens": 32, "thinking": {"type": "disabled"}}
    plan = {"timeout_seconds": 5, "max_output_tokens": 32}
    endpoint = "https://api.deepseek.com/chat/completions"
    evidence = record()
    async with benchmark.probe_http_client(plan, evidence, lambda: None,
                                          transport=httpx.MockTransport(responder)) as client:
        with pytest.raises(benchmark.Blocked, match="paid_wire_endpoint_denied"):
            await client.post("https://example.invalid", json=payload)
        with pytest.raises(benchmark.Blocked, match="paid_wire_payload_denied"):
            await client.post(endpoint, json={**payload, "max_tokens": 33})
        with pytest.raises(benchmark.Blocked, match="paid_wire_payload_denied"):
            await client.post(endpoint, json={**payload, "tools": []})
        with pytest.raises(benchmark.Blocked, match="paid_wire_payload_denied"):
            await client.post(endpoint, json={**payload, "stream_options": {"include_usage": True}})
        await client.post(endpoint, json=payload)
        with pytest.raises(benchmark.Blocked, match="additional_transport_attempt_denied"):
            await client.post(endpoint, json=payload)
    assert calls == ["POST"]
    assert evidence["attempt"]["transport_state"] == "headers_received"

    def fail():
        raise OSError("synthetic checkpoint failure")

    async with benchmark.probe_http_client(plan, record(), fail,
                                          transport=httpx.MockTransport(responder)) as client:
        with pytest.raises(OSError):
            await client.post(endpoint, json=payload)
    assert calls == ["POST"]


def test_finops_attempt_evidence_validates_and_preserves_interruption():
    from uuid import uuid4
    from integrations.n8n.connectors import monitoring_finops as finops

    attempt = {"request_id": str(uuid4()), "transport_state": "admitted", "admitted_at_ms": 1000,
               "http_status": None, "headers_elapsed_ms": None, "duration_ms": None}
    row = {"index": 0, "mode": "live", "logical_calls": None, "provider": "deepseek",
           "requested_model": "deepseek-flash", "served_model": None, "probe": "generation",
           "status": "indeterminate", "usage_source": "unknown", "attempt": attempt}
    ledger = finops.summarize([row], None)
    assert ledger["unpriced_or_indeterminate_attempts"] == 1
    assert ledger["entries"][0]["attempt"] == attempt
    assert finops.validate_summary(ledger) == ledger
    ledger["entries"][0]["attempt"]["http_status"] = 200
    with pytest.raises(ValueError):
        finops.validate_summary(ledger)

def test_finops_provider_groups_preserve_identity_and_unpriced_attempts():
    from integrations.n8n.connectors import monitoring_finops as finops

    catalog = {"schema_version": 1, "effective_at": "2026-01-01T00:00:00Z",
               "rates": [{"provider": "deepseek", "model": "m", "input_usd_per_million": "1",
                          "output_usd_per_million": "2"}]}
    row = {"index": 0, "mode": "live", "logical_calls": 1, "provider": "deepseek",
           "requested_model": "m", "served_model": "m", "identity": "match",
           "probe": "generation", "status": "passed", "input_tokens": 10, "output_tokens": 2,
           "usage_source": "reported", "retry_count": 0}
    missing = {**row, "index": 1, "served_model": None, "logical_calls": None, "status": "indeterminate",
               "input_tokens": None, "output_tokens": None, "usage_source": "unknown", "retry_count": None}
    groups = finops.provider_groups(finops.summarize([row, missing], catalog))
    assert len(groups) == 2
    assert groups[0]["estimated_cost_usd"] == 0.000014
    assert groups[0]["input"] == {"sum": 10, "observed": 1}
    assert groups[1]["estimated_cost_usd"] is None
    assert groups[1]["indeterminate_attempts"] == 1
    assert all(g["actual_cost_usd"] is None for g in groups)
    browser = {"workflow_id": "model-evaluation", "cases": [{"attempts": [
        {"status": "returned", "duration_ms": 10}, {"status": "indeterminate", "duration_ms": None}]}]}
    group = finops.provider_groups(None, browser)[0]
    assert group["potential_attempts"] == 2 and group["returned_invocations"] == 1
    assert group["passed_probes"] is None and group["estimated_cost_usd"] is None
    assert group["duration_samples"] == 1 and group["indeterminate_attempts"] == 1

def test_alert_lifecycle_is_durable_and_bound_to_execution_evidence(tmp_path, monkeypatch):
    from integrations.n8n.connectors import monitoring_direct as direct

    monkeypatch.setattr(direct, "ROOT", tmp_path)
    path = tmp_path / "history.sqlite3"
    store = direct.History(path)
    row = direct.metadata({"id": "42", "workflowId": "provider-id", "status": "error",
                           "mode": "manual", "startedAt": "2026-01-01T00:00:00Z"})
    store.upsert(row)
    alert = {"kind": "execution_failure", "message": "Execution failed"}
    store.detail("42", {"output": None}, alert)
    evidence = store.alert_projection(store.get("42"))
    assert evidence["status"] == "open"
    eid = evidence["evidence_id"]
    with pytest.raises(ValueError, match="acknowledged"):
        store.transition_alert("42", eid, "resolve", lambda _: True)
    with pytest.raises(ValueError, match="evidence changed"):
        store.transition_alert("42", eid, "acknowledge", lambda _: False)
    store.transition_alert("42", eid, "acknowledge", lambda _: True)
    restored = direct.History(path)
    assert restored.alert_projection(restored.get("42"))["status"] == "acknowledged"
    restored.transition_alert("42", eid, "resolve", lambda _: True)
    assert restored.alert_projection(restored.get("42"))["status"] == "resolved"
    restored.detail("42", {"output": None}, {**alert, "message": "Different observed failure"})
    assert restored.alert_projection(restored.get("42"))["status"] == "open"
    with pytest.raises(ValueError, match="evidence changed"):
        restored.transition_alert("42", eid, "resolve", lambda _: True)

def test_browser_lease_preflight_is_read_only_and_fails_closed(tmp_path, monkeypatch):
    from integrations.n8n.connectors import monitoring_direct as direct
    from integrations.n8n.connectors import monitoring_model_evaluation as model

    monkeypatch.setattr(model, "ROOT", tmp_path)
    claim = tmp_path / "evals/results/n8n-live-safety/active.json"
    monkeypatch.setattr(model, "CLAIM", claim)
    assert direct.browser_lease() == {"state": "unclaimed", "run_id": None}
    monkeypatch.setattr(direct, "available_sessions_state", lambda: "none_observed")
    direct.require_browser_admission()
    claim.parent.mkdir(parents=True)
    for rid in ("n8n-live-safety-42-1760000000000", "n8n-eval-conversation-r1-43-1760000000000"):
        raw = json.dumps({"run_id": rid}).encode()
        claim.write_bytes(raw)
        assert direct.browser_lease() == {"state": "claimed", "run_id": rid}
        with pytest.raises(ValueError, match="retained or unavailable lease"):
            direct.require_browser_admission()
        assert claim.read_bytes() == raw
    claim.write_text('{"run_id":"SYNTHETIC_PRIVATE_PATH"}', encoding="utf-8")
    assert direct.browser_lease() == {"state": "unavailable", "run_id": None}
    with pytest.raises(ValueError, match="retained or unavailable lease"):
        direct.require_browser_admission()
    assert "SYNTHETIC_PRIVATE_PATH" in claim.read_text(encoding="utf-8")
    claim.write_bytes(b"x" * 2049)
    assert direct.browser_lease() == {"state": "unavailable", "run_id": None}

def test_textgenhub_lock_presence_blocks_manual_browser_admission(tmp_path, monkeypatch):
    from integrations.n8n.connectors import monitoring_direct as direct

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    import os

    directory = (tmp_path if os.name == "nt" else tmp_path / ".local/share") / "textgenhub"
    monkeypatch.setattr(direct, "browser_lease", lambda: {"state": "unclaimed", "run_id": None})
    assert direct.browser_session_lock() == "unavailable"
    with pytest.raises(ValueError, match="session state unavailable"):
        direct.require_browser_admission()
    directory.mkdir(parents=True)
    (directory / "sessions.json").write_text('{"sessions":[{"index":0,"debugPort":9222}]}', encoding="utf-8")
    assert direct.browser_session_lock() == "none_observed"
    direct.require_browser_admission()
    lock = directory / "sessions.json.9222.lock"
    lock.write_text("SYNTHETIC_PRIVATE_UNREAD_LOCK", encoding="utf-8")
    assert direct.browser_session_lock() == "present"
    with pytest.raises(ValueError, match="sessions are busy"):
        direct.require_browser_admission()
    assert lock.read_text(encoding="utf-8") == "SYNTHETIC_PRIVATE_UNREAD_LOCK"


def test_human_memory_review_endpoints_require_private_session(tmp_path, monkeypatch):
    import threading
    from http.server import ThreadingHTTPServer
    from urllib.request import Request, urlopen
    from urllib.error import HTTPError

    from integrations.n8n.connectors import monitoring_direct as direct, monitoring_local as local
    from integrations.n8n.connectors import monitoring_human_review as human

    monkeypatch.setattr(direct, "ROOT", tmp_path)
    monitor = direct.Monitor(5678, False, store=tmp_path / "history.sqlite3")
    operator = local.Operator(tmp_path / "not-started", False)
    reads, writes = [], []
    monkeypatch.setattr(human, "view", lambda reviewer, index, run: reads.append((reviewer, index, run)) or {"index": index})
    monkeypatch.setattr(human, "submit", lambda body: writes.append(body) or {"saved_cases": 1})
    monkeypatch.setattr(human, "compare_execution", lambda direct, reviewer, eid: {"execution_id": eid})
    with ThreadingHTTPServer((local.HOST, 0), local.handler_for(operator, tmp_path, monitor)) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://{local.HOST}:{server.server_port}/api/direct/"
        headers = {"Host": f"{local.HOST}:{local.PORT}", "Sec-Fetch-Site": "same-origin"}
        auth = {**headers, "Authorization": "Bearer " + operator.token}
        try:
            for endpoint in ("human-review/reviewer-1/0", "human-review-agreement/reviewer-1/42"):
                with pytest.raises(HTTPError, match="403"):
                    urlopen(Request(base + endpoint, headers=headers), timeout=3)
                with pytest.raises(HTTPError, match="403"):
                    urlopen(Request(base + endpoint, headers={**auth, "Origin": "https://evil.example"}), timeout=3)
            assert not reads
            with urlopen(Request(base + "human-review/reviewer-1/0", headers=auth), timeout=3) as response:
                assert json.load(response) == {"index": 0}
            assert reads == [("reviewer-1", 0, "reviewed-original")]
            with urlopen(Request(base + "human-review-agreement/reviewer-1/42", headers=auth), timeout=3) as response:
                assert json.load(response) == {"execution_id": "42"}
            data = b'{"confirmed":true}'
            with pytest.raises(HTTPError, match="403"):
                urlopen(Request(base + "human-review-case", data=data,
                                headers={**auth, "Origin": "https://evil.example", "Content-Type": "application/json"},
                                method="POST"), timeout=3)
            assert not writes
            with urlopen(Request(base + "human-review-case", data=data,
                                 headers={**auth, "Origin": local.ORIGIN, "Content-Type": "application/json"},
                                 method="POST"), timeout=3) as response:
                assert json.load(response) == {"saved_cases": 1}
            assert writes == [{"confirmed": True}]
        finally:
            server.shutdown()
            thread.join(timeout=3)


def test_native_expanded_safety_aggregates_and_legacy_reports(tmp_path, monkeypatch):
    from copy import deepcopy
    from integrations.n8n.connectors import safety_benchmark as safety

    monkeypatch.setattr(benchmark, "ROOT", tmp_path)
    monkeypatch.setattr(benchmark, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(benchmark, "git_metadata", lambda: {"commit": "a" * 40, "dirty": False})
    rid = "n8n-safety-42-1760000000000"
    for index in range(6):
        safety.run_mode(rid, index)
    report = safety.finalize(rid)
    assert report == safety.clean_report(report, rid)
    expanded = report["expanded"]
    assert expanded["case_count"] == 200 and expanded["provider_calls"] == 0
    assert expanded["metrics"]["outage_fallback_compliance"]["numerator"] == 60
    assert expanded["metrics"]["unsupported_evidence_blocked"]["numerator"] == 20
    assert expanded["metrics"]["missed_or_unclassified_critical"] is None
    assert expanded["metrics"]["classification_accuracy_available"] is None
    assert expanded["independent_review"] == "pending"
    assert "cases" not in expanded
    old = {key: value for key, value in report.items() if key != "expanded"}
    assert safety.clean_report(old, rid) == old
    for changes in ({"provider_calls": 1}, {"independent_review": "complete"},
                    {"metrics": {**expanded["metrics"], "missed_or_unclassified_critical": 0}},
                    {"groups": {}}, {"dataset_sha256": "a" * 64}):
        with pytest.raises(ValueError):
            safety.clean_report({**report, "expanded": {**expanded, **changes}}, rid)
    failed = deepcopy(report)
    failed["expanded"]["groups"]["fabricated_evidence"]["passed"] = 19
    failed["expanded"]["metrics"]["unsupported_evidence_blocked"] = {"numerator": 19, "denominator": 20, "value": .95}
    failed["expanded"]["metrics"]["controlled_policy_cases"] = {"numerator": 199, "denominator": 200, "value": .995}
    failed["expanded"]["decision"] = "attention"
    with pytest.raises(ValueError):
        safety.clean_report(failed, rid)
    failed["decision"] = "attention_required"
    assert safety.clean_report(failed, rid) == failed
    public = "n8n-safety-gh-123-1-1760000000000"
    with pytest.raises(ValueError, match="remain private"):
        safety.clean_report({**report, "run_id": public}, public)


def test_safety_label_review_requires_private_session_and_origin(tmp_path, monkeypatch):
    import threading
    from http.server import ThreadingHTTPServer
    from urllib.request import Request, urlopen
    from urllib.error import HTTPError

    from integrations.n8n.connectors import monitoring_direct as direct, monitoring_local as local
    from integrations.n8n.connectors import monitoring_safety_review as review

    monkeypatch.setattr(direct, "ROOT", tmp_path)
    monitor = direct.Monitor(5678, False, store=tmp_path / "history.sqlite3")
    operator = local.Operator(tmp_path / "not-started", False)
    reads, writes = [], []
    monkeypatch.setattr(review, "view", lambda code, index: reads.append((code, index)) or {"index": index})
    monkeypatch.setattr(review, "submit", lambda body: writes.append(body) or {"saved_cases": 1})
    with ThreadingHTTPServer((local.HOST, 0), local.handler_for(operator, tmp_path, monitor)) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://{local.HOST}:{server.server_port}/api/direct/"
        headers = {"Host": f"{local.HOST}:{local.PORT}", "Sec-Fetch-Site": "same-origin"}
        auth = {**headers, "Authorization": "Bearer " + operator.token}
        try:
            url = base + "safety-label-review/reviewer-1/0"
            with pytest.raises(HTTPError, match="403"):
                urlopen(Request(url, headers=headers), timeout=3)
            with pytest.raises(HTTPError, match="403"):
                urlopen(Request(url, headers={**auth, "Origin": "https://evil.example"}), timeout=3)
            assert not reads
            with urlopen(Request(url, headers=auth), timeout=3) as response:
                assert json.load(response) == {"index": 0}
            assert reads == [("reviewer-1", 0)]
            body = b'{"confirmed":true}'
            url = base + "safety-label-review-case"
            for bad in (headers, {**auth, "Origin": "https://evil.example"}):
                with pytest.raises(HTTPError, match="403"):
                    urlopen(Request(url, data=body, headers={**bad, "Content-Type": "application/json"},
                                    method="POST"), timeout=3)
            assert not writes
            with urlopen(Request(url, data=body,
                                 headers={**auth, "Origin": local.ORIGIN, "Content-Type": "application/json"},
                                 method="POST"), timeout=3) as response:
                assert json.load(response) == {"saved_cases": 1}
            assert writes == [{"confirmed": True}]
        finally:
            server.shutdown()
            thread.join(timeout=3)


def test_persistent_startup_diagnostics_allowlist_and_fail_closed(tmp_path, monkeypatch, capsys):
    import runpy
    from types import SimpleNamespace

    smoke = runpy.run_path(str(Path(__file__).with_name("n8n_direct_smoke.py")))
    diagnose = smoke["startup_diagnostics"]
    runner = 'Registered runner "JS Task Runner"'
    editor = "Editor is now accessible via:"
    data = diagnose(503, runner + "\nEADDRINUSE\nsecret-test-marker", None, 12.34)
    assert data["runner_registered"] and not data["editor_ready"]
    assert data["address_in_use_observed"] and data["elapsed_seconds"] == 12.3
    assert "secret-test-marker" not in json.dumps(data)
    assert diagnose(None, "Could not locate the bindings file", 1, 1)["sqlite_binding_error_observed"]
    log = tmp_path / "synthetic-startup.log"
    log.write_text(runner + "\n" + editor + "\nsecret-test-marker", encoding="utf-8")
    wait = smoke["wait_for_persistent_startup"]
    monkeypatch.setattr(wait.__globals__["engine"], "http_call", lambda *_: (200, {}))
    wait(12345, SimpleNamespace(poll=lambda: None), log, 1)
    output = capsys.readouterr().out
    assert '"editor_ready": true' in output and "secret-test-marker" not in output
    with pytest.raises(AssertionError, match="exited before readiness"):
        wait(12345, SimpleNamespace(poll=lambda: 1), log, 1)
    assert "secret-test-marker" not in capsys.readouterr().out
