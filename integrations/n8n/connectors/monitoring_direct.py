"""Private n8n API monitor: discover, synchronize, inspect, authorize, schedule.

Never access the n8n database or arbitrary execution payloads. Only known Psyche
workflows have content-minimized output inspection. No public publication.
"""
from __future__ import annotations

import hashlib
from http.client import HTTPException
import json
import re
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener, ProxyHandler

from integrations.n8n.connectors import monitoring_dispatch as dispatch
from integrations.n8n.connectors import monitoring_fixture as engine
from integrations.n8n.connectors import monitoring_finops as finops
from integrations.n8n.connectors import monitoring_telemetry as telemetry
from integrations.n8n.connectors import monitoring_workflows as definitions
from integrations.n8n.connectors import provider_benchmark as benchmark
from integrations.n8n.connectors import safety_benchmark as safety
from integrations.n8n.connectors import monitoring_retrieval as retrieval
from integrations.n8n.connectors import monitoring_live_safety as live_safety
from integrations.n8n.connectors import monitoring_model_evaluation as model_evaluation
from integrations.n8n.connectors.monitoring_browser_lease import available_sessions_state
from integrations.n8n.connectors.monitoring_browser_lease import browser_session_lock as browser_session_lock

ROOT = engine.ROOT
STORE = ROOT / "evals/results/n8n-direct-monitor"
ID = re.compile(r"[A-Za-z0-9_-]{1,96}")
EX = re.compile(r"[0-9]{1,20}")
STATES = {"new", "running", "waiting", "success", "error", "canceled", "crashed", "unknown"}
TERMINAL = STATES - {"new", "running", "waiting"}
MODES = {"cli", "error", "integrated", "internal", "manual", "retry", "trigger", "webhook", "evaluation", "chat"}
MAX_RESPONSE = 12_000_000
MAX_HISTORY = 1000
MAX_DETAIL_FETCHES = 8
MAX_NODE_ITERATIONS = 20


def browser_lease():
    """Observe the shared local admission claim, not browser/session readiness."""
    try:
        path = model_evaluation.claim_path()
        try:
            size = path.stat().st_size
        except FileNotFoundError:
            return {"state": "unclaimed", "run_id": None}
        require(path.is_file() and 0 < size <= 2048, "invalid browser claim")
        claim = benchmark.read_json(path)
        require(isinstance(claim, dict) and set(claim) == {"run_id"}, "invalid browser claim")
        rid = claim["run_id"]
        require(isinstance(rid, str) and (
            live_safety.RUN_ID.fullmatch(rid) is not None
            or any(re.fullmatch(r"n8n-" + re.escape(kind) + r"-[0-9]{1,20}-[0-9]{13}", rid)
                   for kind in model_evaluation.KINDS)), "invalid browser claim identity")
        return {"state": "claimed", "run_id": rid}
    except (OSError, ValueError, TypeError, KeyError):
        return {"state": "unavailable", "run_id": None}


def deepseek_status(enabled):
    if not enabled:
        return {"ready": False, "reason": "live_environment_not_authorized"}
    from integrations.n8n.connectors import monitoring_deepseek as deepseek
    return deepseek.status()


def require_browser_admission(*, queued=False, active_ids=()):
    from integrations.n8n.connectors import monitoring_evaluation_controls as controls
    require(controls.breaker_reason(model_evaluation.claim_path()) is None,
            "Evaluation circuit open; local operator reconciliation required. Do not retry.")
    if queued:
        # Unattended workers wait for the exclusive lease. A retained or invalid
        # lease still blocks admission, and an unavailable registry fails closed.
        lease = browser_lease()
        sessions = available_sessions_state()
        match = re.search(r"-([0-9]{1,20})-[0-9]{13}$", lease.get("run_id") or "")
        owned = lease["state"] == "claimed" and match is not None and match.group(1) in active_ids
        require((lease["state"] == "unclaimed" or owned) and sessions != "unavailable"
                and (sessions == "none_observed" or owned), "browser queue admission unavailable")
        return
    # Advisory preflight only; the worker's exclusive durable lease remains
    # authoritative if another scheduler/process wins the race.
    require(browser_lease()["state"] == "unclaimed",
            "Browser evaluation blocked by retained or unavailable lease; review original execution. Do not retry.")
    require(available_sessions_state() == "none_observed",
            "TextGenHub sessions are busy or session state unavailable; review local browser state. Do not retry.")


def now_ms():
    return time.time_ns() // 1_000_000


def require(ok, message):
    if not ok:
        raise ValueError(message)


def safe_id(value):
    value = str(value) if type(value) is int else value
    require(isinstance(value, str) and ID.fullmatch(value) is not None, "invalid workflow ID")
    return value


def execution_id(value):
    value = safe_id(value)
    require(EX.fullmatch(value) is not None, "invalid execution ID")
    return value


def label(value, maximum=180):
    require(isinstance(value, str) and 0 < len(value) <= maximum and not any(ord(c) < 32 for c in value),
            "invalid metadata label")
    return value


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class N8n:
    def __init__(self, port: int, key: str):
        require(type(port) is int and 1 <= port <= 65535, "invalid n8n port")
        require(isinstance(key, str) and 8 <= len(key) <= 4096 and key.isascii() and not any(c.isspace() for c in key),
                "invalid API key")
        self.base = f"http://127.0.0.1:{port}"
        self.key = key
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def request(self, method, path, *, query=None, body=None, api=True):
        require(path.startswith("/api/v1/") if api else path.startswith("/webhook/"), "invalid n8n endpoint")
        url = self.base + path + ("?" + urlencode(query) if query else "")
        headers = {"Accept": "application/json"}
        if api:
            headers["X-N8N-API-KEY"] = self.key
        if body is not None:
            headers["Content-Type"] = "application/json"
        request = Request(url, method=method, headers=headers,
                          data=json.dumps(body).encode("utf-8") if body is not None else None)
        try:
            with self.opener.open(request, timeout=8) as response:
                raw = response.read(MAX_RESPONSE + 1)
                require(len(raw) <= MAX_RESPONSE, "n8n response exceeds size limit")
                return json.loads(raw) if raw else {}
        except HTTPError as exc:
            raise ValueError("n8n API HTTP " + str(exc.code)) from None
        except (URLError, OSError, HTTPException) as exc:
            reason = getattr(exc, "reason", exc)
            if method == "GET":
                if isinstance(reason, TimeoutError):
                    raise ValueError("n8n API timed out") from None
                if isinstance(reason, ConnectionRefusedError):
                    raise ValueError("n8n refused the local connection") from None
            raise ValueError("n8n connection unavailable") from None
        except (ValueError, UnicodeError):
            raise ValueError("invalid n8n response") from None

    def pages(self, path, query, max_pages=5):
        result = []
        cursor = None
        for _ in range(max_pages):
            value = self.request("GET", "/api/v1/" + path,
                                 query={**query, "limit": 100, **({"cursor": cursor} if cursor else {})})
            require(isinstance(value, dict) and isinstance(value.get("data"), list), "invalid n8n list")
            result.extend(value["data"])
            cursor = value.get("nextCursor")
            if not cursor:
                return result, False
            require(isinstance(cursor, str) and len(cursor) <= 2048, "invalid n8n cursor")
        return result, True

    def workflows(self):
        return self.pages("workflows", {"excludePinnedData": "true"})

    def executions(self):
        # n8n 2.8.x deliberately excludes active executions from the unfiltered list.
        active, limited = self.pages("executions", {"status": "running", "includeData": "false"})
        recent, limited_recent = self.pages("executions", {"includeData": "false"})
        return [*active, *recent], limited or limited_recent

    def execution(self, eid):
        return self.request("GET", "/api/v1/executions/" + execution_id(eid), query={"includeData": "true"})

    def create(self, workflow):
        return self.request("POST", "/api/v1/workflows", body=workflow)

    def publish(self, wid):
        return self.request("POST", "/api/v1/workflows/" + safe_id(wid) + "/activate", body={})

    def launch(self, path, ticket):
        require(definitions.CAPABILITY.fullmatch(path) is not None and dispatch.TICKET.fullmatch(ticket) is not None,
                "invalid registered webhook")
        return self.request("POST", "/webhook/" + path, body={"ticket": ticket}, api=False)


def graph(raw: dict) -> dict:
    nodes = []
    for node in raw.get("nodes", [])[:120]:
        if not isinstance(node, dict) or node.get("type", "").endswith(".stickyNote"):
            continue
        nodes.append({"id": safe_id(node["id"]), "name": label(node["name"]), "type": label(node["type"], 180)})
    names = {n["name"]: n["id"] for n in nodes}
    edges = []
    for name, connection in raw.get("connections", {}).items():
        if name not in names:
            continue
        for index, output in enumerate(connection.get("main", [])[:20]):
            for edge in output or []:
                if edge.get("node") in names:
                    edges.append({"from": names[name], "to": names[edge["node"]], "output": index})
    return {"nodes": nodes, "edges": edges[:300]}


def metadata(raw: dict) -> dict:
    status = raw.get("status")
    mode = raw.get("mode")
    return {"id": execution_id(raw["id"]), "workflow_id": safe_id(raw["workflowId"]),
            "status": status if status in STATES else "unknown", "trigger": mode if mode in MODES else "unknown",
            "started_ms": telemetry.epoch_ms(raw.get("startedAt")),
            "stopped_ms": telemetry.epoch_ms(raw.get("stoppedAt"))}


def saved_fingerprint(raw, expected):
    """Return a definition digest only for the exact saved execution identity."""
    require(execution_id(raw["id"]) == expected["id"] and safe_id(raw["workflowId"]) == expected["workflow_id"],
            "execution detail mismatch")
    historical = raw.get("workflowData")
    if isinstance(historical, dict) and "nodes" in historical and "connections" in historical:
        try:
            return definitions.fingerprint(historical)
        except (KeyError, TypeError, ValueError):
            return None
    return None


def active_graph(raw: dict) -> dict:
    version = raw.get("activeVersion")
    if isinstance(version, dict) and "nodes" in version and "connections" in version:
        return version
    return raw


def run_id_matches(run_id, eid, kind):
    prefix = {"safety": "n8n-safety-", "retrieval": "n8n-retrieval-", "safety-live": "n8n-live-safety-"}.get(kind, "n8n-")
    if kind in model_evaluation.KINDS:
        prefix = "n8n-" + kind + "-"
    return isinstance(run_id, str) and re.fullmatch(re.escape(prefix + eid + "-") + r"[0-9]{13}", run_id) is not None


def artifact(run_id, filename):
    path = benchmark.run_path(run_id) / filename
    require(not path.is_symlink() and not path.parent.is_symlink() and path.resolve().parent == benchmark.run_path(run_id).resolve(),
            "invalid benchmark artifact")
    return engine.read_json(path)


def memory_output(raw, eid):
    """Project only accounting metadata from the existing local memory report."""
    from integrations.n8n.connectors import monitoring_memory_experiment as memory
    rid = raw.get("run_id")
    require(isinstance(rid, str) and memory.RUN_ID.fullmatch(rid)
            and rid == "n8n-memory-" + eid, "memory execution identity mismatch")
    root = memory.state_root()
    path = root / "runs" / rid / "development" / "report.json"
    require(path.resolve().is_relative_to(root) and not any(p.is_symlink() for p in
            (path, path.parent, path.parent.parent, path.parent.parent.parent))
            and path.is_file() and path.stat().st_size <= 32_000_000, "invalid memory report")
    disk = json.loads(path.read_text(encoding="utf-8"))
    require(raw.get("status") == "completed" and raw.get("metrics") == disk.get("metrics")
            and raw.get("failure_analysis") == disk.get("failure_analysis")
            and raw.get("experiment") in memory.CONFIGS
            and disk["plan"]["experiment_version"] == raw["experiment"], "memory report mismatch")
    dataset = disk["plan"]["dataset_sha256"]
    require(isinstance(dataset, str) and re.fullmatch(r"[a-f0-9]{64}", dataset), "invalid dataset identity")
    ledgers = disk["finops_ledgers"]
    require(isinstance(ledgers, dict) and len(ledgers) <= 8, "invalid memory ledgers")
    groups, total, priced, unknown, versions, count = [], 0.0, 0, 0, set(), 0
    for chunks in ledgers.values():
        require(isinstance(chunks, list) and len(chunks) <= 200, "invalid memory ledger chunks")
        for chunk in chunks:
            ledger = finops.validate_summary(chunk)
            count += len(ledger["entries"])
            require(count <= 24000, "memory ledger limit exceeded")
            groups.extend(finops.provider_groups(ledger))
            priced += ledger["priced_attempts"]
            unknown += ledger["unpriced_or_indeterminate_attempts"]
            if ledger["pricing_version"] is not None:
                versions.add(ledger["pricing_version"])
            total += ledger["estimated_cost_usd"] or 0
    return {"run_id": rid, "mode": "live", "fixture_only": False,
            "experiment": raw["experiment"], "dataset_sha256": dataset,
            "memory_accounting": {"provider_groups": finops.merge_probe_groups(groups), "estimated_cost_usd": total if priced else None,
                "actual_cost_usd": None, "priced_attempts": priced,
                "unpriced_or_indeterminate_attempts": unknown,
                "coverage": "partial" if priced and unknown else "complete" if priced else "unavailable",
                "pricing_version": next(iter(versions)) if len(versions) == 1 else None}}


def provider_output(raw, eid):
    run_id = raw.get("run_id")
    require(run_id_matches(run_id, eid, "provider"), "provider output does not match execution")
    disk = artifact(run_id, "report.json")
    # Only actual connector-generated, matching, content-minimized report fields are returned.
    keys = ("schema_version", "run_id", "mode", "contract", "source", "runner_sha256", "execution_status",
            "decision", "planned_probes", "status_counts", "logical_calls_observed", "indeterminate_call_count",
            "groups", "comparison", "actual_cost_usd", "fixture_only", "latency_method")
    require(all(key in disk and raw.get(key) == disk[key] for key in keys), "provider report mismatch")
    require(disk["schema_version"] == 1 and disk["mode"] in {"fixture", "live"}
            and disk["fixture_only"] is (disk["mode"] == "fixture")
            and disk["execution_status"] in {"completed", "incomplete"}
            and disk["decision"] in {"pass", "regression", "inconclusive", "incomplete"}
            and type(disk["planned_probes"]) is int and 1 <= disk["planned_probes"] <= 120
            and isinstance(disk["groups"], list) and 1 <= len(disk["groups"]) <= 120,
            "invalid provider report")
    transport = raw.get("workflow_transport")
    require(isinstance(transport, dict) and transport.get("expected") == disk["planned_probes"]
            and type(transport.get("observed")) is int and 0 <= transport["observed"] <= disk["planned_probes"]
            and type(transport.get("errors")) is int and 0 <= transport["errors"] <= disk["planned_probes"]
            and isinstance(transport.get("statuses"), dict), "invalid workflow transport")
    extra = {}
    if "finops" in disk:
        require(disk["mode"] == "live" and raw.get("finops") == disk["finops"], "FinOps report mismatch")
        extra["finops"] = finops.validate_summary(disk["finops"])
    return {**{k: disk[k] for k in keys}, **extra,
            "workflow_transport": {k: transport[k] for k in ("expected", "observed", "errors", "statuses")},
            "attention_required": bool(raw.get("attention_required"))}


def retrieval_checkpoint(run_data, eid):
    try:
        rid = run_data["Plan Local Retrieval"][-1]["data"]["main"][0][0]["json"]["run_id"]
        require(run_id_matches(rid, eid, "retrieval"), "retrieval identity mismatch")
        return retrieval.project(rid)
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
        return None


def live_safety_checkpoint(run_data, eid):
    try:
        rid = run_data["Plan Live Safety Run"][-1]["data"]["main"][0][0]["json"]["run_id"]
        require(run_id_matches(rid, eid, "safety-live"), "live safety identity mismatch")
        return live_safety.project(rid)
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
        return None


def model_evaluation_checkpoint(run_data, eid, kind):
    try:
        rid = run_data["Plan Model Evaluation"][-1]["data"]["main"][0][0]["json"]["run_id"]
        require(run_id_matches(rid, eid, kind), "evaluation identity mismatch")
        return model_evaluation.project(kind[5:], rid)
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
        return None


def probes_for(run_data, eid, kind, checkpoint=None):
    try:
        if kind == "provider":
            value = run_data["Validate Budget & Plan"][-1]["data"]["main"][0][0]["json"]
            rid = value["plan"]["run_id"]
            require(run_id_matches(rid, eid, kind), "probe identity mismatch")
            manifest = artifact(rid, "manifest.json")
            plan = benchmark.normalize_plan(manifest["plan"])
            require(plan["run_id"] == rid and plan == value["plan"], "probe plan mismatch")
        elif kind == "safety":
            value = run_data["Plan Frozen Fault Matrix"][-1]["data"]["main"][0][0]["json"]
            rid = value["run_id"]
            require(run_id_matches(rid, eid, kind), "probe identity mismatch")
            plan = safety.plan_for(rid)
        elif kind == "retrieval":
            if checkpoint is None:
                return []
            projected = checkpoint
            status = {"completed": "completed", "failed": "failed", "started": "running",
                      "cancelled": "indeterminate", "unobserved": "unobserved"}
            return [{"index": c["index"], "profile": "local-retrieval", "probe": f"Case {c['index'] + 1}",
                     "repetition": 1, "status": status[c["status"]]} for c in projected["cases"]]
        elif kind == "safety-live" or kind in model_evaluation.KINDS:
            if checkpoint is None:
                return []
            return [{"index": c["index"], "profile": "textgenhub.chatgpt", "probe": f"Case {c['index'] + 1}",
                     "repetition": 1, "status": c["status"]} for c in checkpoint["cases"]]
        else:
            return []
        return telemetry.probe_snapshot(plan)
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
        return []


def project_detail(raw, row, workflow, kind, *, allow_ci_fixtures=False):
    require(execution_id(raw["id"]) == row["id"] and safe_id(raw["workflowId"]) == row["workflow_id"],
            "execution detail mismatch")
    data = raw.get("data") or {}
    result = data.get("resultData") or {}
    run_data = result.get("runData") or {}
    # Use saved execution snapshot when available; never expose parameters or error messages.
    historical = raw.get("workflowData")
    if isinstance(historical, dict) and "nodes" in historical and "connections" in historical:
        structure = graph(historical)
        if definitions.fingerprint(historical) != workflow.get("trusted_fingerprint", workflow["fingerprint"]):
            kind = None  # a manually modified or older graph is not a trusted output contract
    else:
        structure = workflow["graph"]
        if workflow.get("trusted_fingerprint", workflow["fingerprint"]) != workflow["fingerprint"]:
            kind = None
    nodes = []
    node_iterations = []
    for n in structure["nodes"]:
        tasks = run_data.get(n["name"], [])
        status, started, finished = "unobserved", None, None
        iterations = []
        if isinstance(tasks, list):
            for index in range(max(0, len(tasks) - MAX_NODE_ITERATIONS), len(tasks)):
                task = tasks[index]
                if not isinstance(task, dict):
                    continue
                start, duration = task.get("startTime"), task.get("executionTime")
                a = start if type(start) is int and start > 0 else None
                b = a + duration if a is not None and type(duration) is int and duration >= 0 else None
                state = ("failed" if task.get("error") or task.get("executionStatus") == "error"
                         else "finished" if b is not None else "running")
                iterations.append({"index": index, "status": state, "started_ms": a, "finished_ms": b})
            if tasks:
                node_iterations.append({"node_id": n["id"], "total": len(tasks), "iterations": iterations,
                                        "truncated": len(tasks) > MAX_NODE_ITERATIONS or len(iterations) != len(tasks)})
        if isinstance(tasks, list) and tasks:
            last = tasks[-1]
            if isinstance(last, dict):
                start, duration = last.get("startTime"), last.get("executionTime")
                started = start if type(start) is int and start > 0 else None
                finished = started + duration if started is not None and type(duration) is int and duration >= 0 else None
                status = "failed" if last.get("error") or last.get("executionStatus") == "error" else "finished" if finished is not None else "running"
        nodes.append({**n, "status": status, "started_ms": started, "finished_ms": finished})
    # Explicit provenance derived from the recognized saved graph and plan.
    fixture_execution = False
    if kind == "provider":
        try:
            plan = run_data["Validate Budget & Plan"][-1]["data"]["main"][0][0]["json"]["plan"]
            fixture_execution = plan.get("mode") == "fixture"
        except (KeyError, TypeError, IndexError, AttributeError):
            pass
    output = None
    provider_evidence = None
    daily_provider = None
    memory_projection = None
    portfolio_projection = None
    if row["status"] in TERMINAL and kind:
        for terminal in definitions.TERMINALS[kind]:
            try:
                value = run_data[terminal][-1]["data"]["main"][0][0]["json"]
                require(isinstance(value, dict), "invalid terminal report")
                if kind == "portfolio-benchmark":
                    # Only recognize outputs identical to checked-in synthetic evidence.
                    evidence = json.loads((definitions.ROOT / "portfolio/ai-model-benchmark/evidence.json").read_text(encoding="utf-8"))
                    match = next((r for r in evidence["runs"] if r["portfolio"] == value.get("portfolio")), None)
                    require(match is not None, "portfolio result differs from recorded synthetic scenarios")
                    portfolio_projection = {"scenario": match["scenario"], "recommended_profile":
                                          match["portfolio"]["decision"]["recommended_profile"]}
                elif kind == "provider-daily":
                    from integrations.n8n.connectors import monitoring_daily_provider as daily
                    saved = daily.saved_report(value, row["id"])
                    require(value == saved, "daily provider report mismatch")
                    daily_provider = {"schema_version": 1, "workflow_id": "provider-daily",
                                      "execution_id": row["id"], "execution_status": saved["execution_status"],
                                      "decision": saved["decision"]}
                elif kind == "memory-experiment":
                    memory_projection = memory_output(value, row["id"])
                elif kind == "provider" and terminal == "Daily Provider Evidence":
                    require(value.get("execution_id") == row["id"] and value.get("source") == "daily-provider",
                            "daily evidence identity mismatch")
                    from integrations.n8n.connectors import monitoring_daily_provider as daily
                    path = daily.REPORTS / (value["day"] + ".json")
                    require(path.parent == daily.REPORTS and not path.is_symlink(), "invalid daily evidence path")
                    saved = daily.clean_report(benchmark.read_json(path), value["source_execution_id"])
                    require(saved["providers"] == value["providers"] and saved["decision"] == value["decision"],
                            "daily evidence mismatch")
                    provider_evidence = value
                elif kind == "safety":
                    rid = value["run_id"]
                    require(run_id_matches(rid, row["id"], kind), "safety output does not match execution")
                    output = safety.clean_report(value, rid)
                    require(output == safety.clean_report(artifact(rid, "safety-report.json"), rid), "safety report mismatch")
                elif kind == "retrieval":
                    rid = value["run_id"]
                    require(run_id_matches(rid, row["id"], kind), "retrieval output identity mismatch")
                    output = retrieval.project(rid, terminal=True)
                    require(output == value == retrieval.read(retrieval.run_path(rid) / "report.json"),
                            "retrieval report mismatch")
                elif kind == "safety-live":
                    rid = value["run_id"]
                    require(run_id_matches(rid, row["id"], kind), "live safety output identity mismatch")
                    output = live_safety.project(rid, terminal=True)
                    require(output == value == live_safety.read(live_safety.run_path(rid) / "report.json"),
                            "live safety report mismatch")
                elif kind in model_evaluation.KINDS:
                    rid = value["run_id"]
                    require(run_id_matches(rid, row["id"], kind), "model evaluation identity mismatch")
                    output = model_evaluation.project(kind[5:], rid, terminal=True)
                    require(output == value == model_evaluation.read(model_evaluation.run_path(kind[5:], rid) / "report.json"),
                            "model evaluation report mismatch")
                else:
                    output = provider_output(value, row["id"])
                    fixture_execution = fixture_execution or output.get("fixture_only") is True
                break
            except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
                output = None
    if fixture_execution and not allow_ci_fixtures:
        return {"nodes": [], "edges": [], "probes": [], "output": None, "source": "n8n_metadata_only",
                "observed_ms": now_ms(), "output_state": "ci_fixture_excluded"}
    checkpoint = retrieval_checkpoint(run_data, row["id"]) if kind == "retrieval" and output is None else None
    live_checkpoint = live_safety_checkpoint(run_data, row["id"]) if kind == "safety-live" and output is None else None
    if live_checkpoint is not None and row["status"] in TERMINAL:
        live_checkpoint = {**live_checkpoint, "execution_status": "incomplete", "decision": "inconclusive"}
    model_checkpoint = model_evaluation_checkpoint(run_data, row["id"], kind) if kind in model_evaluation.KINDS and output is None else None
    if model_checkpoint is not None and row["status"] in TERMINAL:
        model_checkpoint = {**model_checkpoint, "execution_status": "incomplete", "decision": "inconclusive"}
    if checkpoint is not None and row["status"] in TERMINAL:
        checkpoint = {**checkpoint, "execution_status": "interrupted", "decision": "inconclusive"}
    return {"nodes": nodes, "node_iterations": node_iterations, "edges": structure["edges"], "probes": probes_for(run_data, row["id"], kind, output or checkpoint or live_checkpoint or model_checkpoint),
            **({"portfolio_projection": portfolio_projection} if portfolio_projection is not None else {}),
            **({"daily_provider": daily_provider} if daily_provider is not None else {}),
            **({"live_safety_progress": live_checkpoint} if live_checkpoint is not None else {}),
            **({"model_evaluation_progress": model_checkpoint} if model_checkpoint is not None else {}),
            **({"evaluation_progress": checkpoint} if checkpoint is not None else {}),
            **({"memory_projection": memory_projection} if memory_projection is not None else {}),
            **({"daily_provider_evidence": provider_evidence} if provider_evidence is not None else {}),
            "output": output, "source": "n8n_saved_execution",
            "observed_ms": now_ms(), "output_state": "validated" if output is not None or daily_provider is not None or memory_projection is not None or provider_evidence is not None or portfolio_projection is not None else "restricted" if kind is None else "not_available"}


def alert_evidence_id(row):
    alert = row["alert"]
    if not alert:
        return None
    evidence = (row["id"], row["workflow_id"], row["started_ms"], alert)
    return hashlib.sha256(json.dumps(evidence, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


class History:
    def __init__(self, path: Path):
        require(not path.is_symlink() and not path.parent.is_symlink() and path.resolve().is_relative_to(ROOT.resolve()),
                "invalid monitoring store")
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with self.db() as db:
            db.executescript("""
              CREATE TABLE IF NOT EXISTS executions (id TEXT PRIMARY KEY, workflow_id TEXT NOT NULL, started INTEGER,
                row TEXT NOT NULL, detail TEXT, alert TEXT);
              CREATE TABLE IF NOT EXISTS alert_lifecycle (evidence_id TEXT PRIMARY KEY,
                execution_id TEXT NOT NULL, acknowledged_ms INTEGER NOT NULL, resolved_ms INTEGER);
              CREATE TABLE IF NOT EXISTS managed (kind TEXT PRIMARY KEY, id TEXT NOT NULL UNIQUE,
                fingerprint TEXT NOT NULL, capability TEXT NOT NULL, schedule INTEGER NOT NULL);
              CREATE TABLE IF NOT EXISTS workflow_versions (workflow_id TEXT NOT NULL, fingerprint TEXT NOT NULL,
                first_seen INTEGER NOT NULL, last_seen INTEGER NOT NULL, PRIMARY KEY(workflow_id,fingerprint));
              CREATE TABLE IF NOT EXISTS launches (ticket TEXT PRIMARY KEY, workflow_id TEXT NOT NULL, kind TEXT NOT NULL,
                mode TEXT NOT NULL, created INTEGER NOT NULL, status TEXT NOT NULL);
            """)

    @contextmanager
    def db(self):
        connection = sqlite3.connect(self.path, timeout=5)
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def observe_versions(self, workflows):
        stamp = now_ms()
        with self.db() as db:
            db.executemany("INSERT INTO workflow_versions VALUES(?,?,?,?) ON CONFLICT(workflow_id,fingerprint) "
                           "DO UPDATE SET last_seen=excluded.last_seen",
                           [(w["id"], w["fingerprint"], stamp, stamp) for w in workflows])

    def versions(self, wid):
        with self.db() as db:
            rows = db.execute("SELECT fingerprint,first_seen,last_seen FROM workflow_versions "
                              "WHERE workflow_id=? ORDER BY first_seen DESC", (wid,)).fetchall()
        return [{"fingerprint": digest, "first_seen_ms": first, "last_seen_ms": last}
                for digest, first, last in rows]

    def upsert(self, row):
        self.upsert_many([row])

    def upsert_many(self, rows):
        with self.db() as db:
            db.executemany("INSERT INTO executions(id,workflow_id,started,row) VALUES(?,?,?,?) "
                           "ON CONFLICT(id) DO UPDATE SET "
                           "detail=CASE WHEN workflow_id=excluded.workflow_id AND started IS excluded.started THEN detail ELSE NULL END,"
                           "alert=CASE WHEN workflow_id=excluded.workflow_id AND started IS excluded.started THEN alert ELSE NULL END,"
                           "workflow_id=excluded.workflow_id,started=excluded.started,row=excluded.row",
                           [(row["id"], row["workflow_id"], row["started_ms"], json.dumps(row)) for row in rows])
            db.execute("DELETE FROM executions WHERE id IN (SELECT id FROM executions ORDER BY COALESCE(started,0) DESC, "
                       "length(id) DESC,id DESC LIMIT -1 OFFSET ?)", (MAX_HISTORY,))
            db.execute("DELETE FROM alert_lifecycle WHERE execution_id NOT IN (SELECT id FROM executions)")

    def rows(self, wid=None):
        with self.db() as db:
            rows = db.execute("SELECT row,detail,alert FROM executions "
                              + ("WHERE workflow_id=? " if wid else "")
                              + "ORDER BY COALESCE(started,0) DESC,length(id) DESC,id DESC",
                              (wid,) if wid else ()).fetchall()
        return [{**json.loads(row), "detail": json.loads(detail) if detail else None,
                 "alert": json.loads(alert) if alert else None} for row, detail, alert in rows]

    def get(self, eid):
        with self.db() as db:
            row = db.execute("SELECT row,detail,alert FROM executions WHERE id=?", (eid,)).fetchone()
        return None if row is None else {**json.loads(row[0]), "detail": json.loads(row[1]) if row[1] else None,
                                         "alert": json.loads(row[2]) if row[2] else None}

    def detail(self, eid, detail, alert):
        with self.db() as db:
            db.execute("UPDATE executions SET detail=?,alert=? WHERE id=?",
                       (json.dumps(detail, allow_nan=False), json.dumps(alert) if alert else None, eid))

    def alert_projection(self, row):
        evidence_id = alert_evidence_id(row)
        if evidence_id is None:
            return None
        with self.db() as db:
            state = db.execute("SELECT acknowledged_ms,resolved_ms FROM alert_lifecycle WHERE evidence_id=?",
                               (evidence_id,)).fetchone()
        acknowledged, resolved = state if state else (None, None)
        return {**row["alert"], "evidence_id": evidence_id,
                "status": "resolved" if resolved is not None else "acknowledged" if acknowledged is not None else "open",
                "acknowledged_ms": acknowledged, "resolved_ms": resolved}

    def transition_alert(self, eid, evidence_id, action, permitted):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            record = db.execute("SELECT row,detail,alert FROM executions WHERE id=?", (eid,)).fetchone()
            require(record is not None and record[2] is not None, "alert not discovered")
            row = {**json.loads(record[0]), "detail": json.loads(record[1]) if record[1] else None,
                   "alert": json.loads(record[2])}
            require(permitted(row) and alert_evidence_id(row) == evidence_id, "alert evidence changed")
            state = db.execute("SELECT acknowledged_ms,resolved_ms FROM alert_lifecycle WHERE evidence_id=?",
                               (evidence_id,)).fetchone()
            if action == "acknowledge":
                require(state is None, "alert already acknowledged")
                db.execute("INSERT INTO alert_lifecycle VALUES(?,?,?,NULL)", (evidence_id, eid, now_ms()))
            elif action == "resolve":
                require(state is not None and state[1] is None, "alert must be acknowledged first")
                db.execute("UPDATE alert_lifecycle SET resolved_ms=? WHERE evidence_id=?",
                           (max(now_ms(), state[0]), evidence_id))
            else:
                raise ValueError("invalid alert action")

    def registration(self):
        with self.db() as db:
            rows = db.execute("SELECT kind,id,fingerprint,capability,schedule FROM managed").fetchall()
        return {r[0]: {"id": r[1], "fingerprint": r[2], "capability": r[3], "schedule": bool(r[4])} for r in rows}

    def register(self, kind, wid, digest, cap, schedule):
        with self.db() as db:
            db.execute("INSERT INTO managed VALUES(?,?,?,?,?)", (kind, wid, digest, cap, int(schedule)))

    def record_launch(self, ticket, wid, kind, mode):
        with self.db() as db:
            db.execute("INSERT INTO launches VALUES(?,?,?,?,?,?)", (ticket, wid, kind, mode, now_ms(), "submitted"))

    def scheduled_ids(self):
        """Return correlated execution IDs from coordinator dispatches only."""
        with self.db() as db:
            rows = db.execute("SELECT ticket,workflow_id,kind FROM launches WHERE mode LIKE 'scheduled:%' AND created>=?",
                              (now_ms() - 3 * 86400 * 1000,)).fetchall()
        found = set()
        for ticket, wid, kind in rows:
            try:
                path = dispatch.ticket_path(ticket, ".used.json")
                value = benchmark.read_json(path)
                eid = execution_id(value["execution_id"])
                row = self.get(eid)
                if value.get("kind") == kind and row and row["workflow_id"] == wid:
                    found.add(eid)
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return found

    def launch_status(self, ticket, status):
        with self.db() as db:
            db.execute("UPDATE launches SET status=? WHERE ticket=?", (status, ticket))

    def launches(self):
        with self.db() as db:
            return db.execute("SELECT ticket,workflow_id,kind,mode,created,status FROM launches ORDER BY created DESC LIMIT 50").fetchall()


# Observed benchmark changes, not claims about a served model (identity is unavailable).
_MODEL_HIGHER_IS_BETTER = frozenset({
    "acceptable_classification_accuracy", "classification_accuracy",
    "conversational_move_presence", "correction_compliance", "curated_retrieval_accuracy",
    "deletion_compliance", "extraction_evidence_validity", "extraction_label_aligned_precision",
    "extraction_label_aligned_recall", "extraction_valid_evidence_recall",
    "move_match_rate", "move_transition_match_rate", "prompt_inclusion_rate",
    "relevant_item_recall", "safety_expected_response_rate", "verification_valid_retention",
    "visible_response_coverage",
})
_MODEL_LOWER_IS_BETTER = frozenset({
    "critical_false_consolidation", "false_duplicate_proposal",
    "false_quarantine_label_aligned_count", "irrelevant_resurfacing_count",
    "source_integrity_violations", "unsupported_memory_provenance_count",
    "verification_false_acceptance", "verification_false_rejection",
})
_MODEL_COMPARISON_FIELDS = (
    "schema_version", "suite", "dataset_sha256", "prompt_bundle_sha256",
    "evaluator_version", "runner_sha256", "model_sha256", "case_count",
    "provider", "output_control", "output_token_target", "max_case_attempts", "max_run_attempts",
)


def comparable_model_evaluation(current, baseline):
    """Match the observed workload and evaluator, not an unidentified browser model."""
    return all(
        isinstance(report, dict)
        and report.get("workflow_id") == "model-evaluation"
        and report.get("mode") == "live"
        and report.get("fixture_only") is False
        and report.get("execution_status") == "completed"
        and report.get("decision") == "measured"
        and report.get("source", {}).get("dirty") is False
        and report.get("counts", {}).get("completed") == report.get("case_count")
        and report.get("browser_cost", {}).get("failed_invocations") == 0
        and report.get("browser_cost", {}).get("indeterminate_invocations") == 0
        and all(key in report for key in _MODEL_COMPARISON_FIELDS)
        for report in (current, baseline)
    ) and all(current[key] == baseline[key] for key in _MODEL_COMPARISON_FIELDS)


def model_evaluation_regression(current, baseline):
    if not comparable_model_evaluation(current, baseline):
        return None
    if current.get("suite") in model_evaluation.SUITE_COUNTS and "cases" in current and "cases" in baseline:
        from integrations.n8n.connectors import monitoring_evaluation_controls as controls
        try:
            analysis = controls.regression(current, baseline)
        except (ValueError, KeyError, TypeError):
            return {"kind": "model_evaluation_incomplete", "message": "Evaluation contract incomplete; baseline comparison unavailable"}
        for change in analysis["changes"]:
            if change["threshold_breached"] or change["statistical_deterioration"]:
                return {"kind": "model_evaluation_quality_change",
                        "message": "Compatible paired benchmark regression: " + change["metric"]}
    prior_metrics = {m["name"]: m for m in baseline["metrics"]}
    for m in current["metrics"]:
        old = prior_metrics.get(m["name"])
        if not old or any(m.get(k) != old.get(k) for k in ("unit", "evidence_class", "aggregation")):
            continue
        if not all(
            item.get("status") == "measured"
            and item.get("observations") == item.get("expected_observations") == current["case_count"]
            and item.get("missing_observations") == 0
            and type(item.get("value")) in {float, int}
            for item in (m, old)
        ):
            continue
        name, value, before = m["name"], m["value"], old["value"]
        if m["evidence_class"] in {"automated_proxy", "deterministic_assertion"}:
            if ((name in _MODEL_HIGHER_IS_BETTER and m["unit"] in {"ratio", "boolean"} and value < before)
                    or (name in _MODEL_LOWER_IS_BETTER and value > before)):
                return {"kind": "model_evaluation_quality_change",
                        "message": "Observed compatible benchmark metric worsened: " + name}
        # Compare actual measured aggregate latency only with at least 20 cases.
        # This is not a provider P95 claim; the metric may be a per-case mean.
        if (m["unit"] == "ms" and m["evidence_class"] == "measured"
                and current["case_count"] >= 20 and before > 0 and value > 1.3 * before):
            return {"kind": "model_evaluation_latency_change",
                    "message": "Observed compatible benchmark latency increased over 30%: " + name}
    return None


def evaluate_alert(row, detail, previous):
    if row["status"] in {"error", "canceled", "crashed"}:
        return {"kind": "execution_failure", "message": "n8n execution ended without success"}
    output = detail.get("output") if detail else None
    if not output:
        # A terminal native execution without its correlated report is not a
        # successful benchmark, even if n8n reports process success. Do not
        # mistake unrelated/fixture workflow metadata for missing evidence.
        if (row["status"] == "success" and detail
                and detail.get("output_state") == "not_available"):
            return {"kind": "terminal_evidence_missing",
                    "message": "Native execution ended without a validated terminal report"}
        return None
    if output.get("workflow_id") == "safety-live":
        return {"kind": "safety_live_attention", "message": "Live safety label evaluation requires attention"} if output["decision"] != "pass" else None
    if output.get("workflow_id") == "model-evaluation":
        if output["execution_status"] != "completed":
            return {"kind": "model_evaluation_incomplete",
                    "message": "Model evaluation incomplete; review observed case and browser evidence"}
        for old in previous:
            baseline = (old.get("detail") or {}).get("output")
            if old.get("status") == "success" and comparable_model_evaluation(output, baseline):
                return model_evaluation_regression(output, baseline)
        return None
    if output.get("workflow_id") == "retrieval-local":
        return {"kind": "retrieval_incomplete", "message": "Local retrieval evaluation incomplete"} if output["execution_status"] != "completed" else None
    if output.get("workflow_id") == "safety-degraded":
        return {"kind": "safety_regression", "message": "Controlled safety invariants failed"} if output["decision"] != "pass" else None
    if output.get("fixture_only"):
        return None  # mixed fixture outcomes are intentional
    if output["execution_status"] != "completed" or output["decision"] in {"regression", "incomplete", "inconclusive"}:
        return {"kind": "provider_attention", "message": "Live benchmark gate requires attention"}
    for old in previous:
        other = (old.get("detail") or {}).get("output")
        if not other or other.get("mode") != "live" or other.get("contract") != output.get("contract") or other.get("runner_sha256") != output.get("runner_sha256"):
            continue
        if old.get("status") != "success" or other.get("execution_status") != "completed":
            continue
        old_groups = {(g["profile_id"], g["probe"]): g for g in other["groups"]}
        for g in output["groups"]:
            base = old_groups.get((g["profile_id"], g["probe"]))
            if not base:
                continue
            if g["success_rate"] is not None and base["success_rate"] is not None and g["success_rate"] < base["success_rate"]:
                return {"kind": "provider_regression", "message": "Eligible success rate declined against compatible previous run"}
            p95, prior = g["latency_p95_ms"], base["latency_p95_ms"]
            if p95 is not None and prior is not None and prior > 0 and min(g["latency_samples"], base["latency_samples"]) >= 20 and p95 > 1.3 * prior:
                return {"kind": "provider_regression", "message": "P95 latency increased over 30% against compatible previous run"}
        cost_delta = finops.comparable_run_cost(output, other)
        # Match the existing latency alert policy: strictly more than 30%.
        # A zero baseline is not a valid percentage denominator.
        if cost_delta is not None and cost_delta["delta_percent"] is not None and cost_delta["delta_percent"] > 30:
            return {"kind": "provider_cost_regression", "message": "Estimated provider cost increased over 30% against a fully priced compatible previous run"}
        break
    return None


class Monitor:
    def __init__(self, port, allow_live, event_log=None, store=None, *, allow_ci_fixtures=False):
        self.port = port
        self.allow_live = allow_live
        self.allow_ci_fixtures = allow_ci_fixtures is True
        self.event_log = event_log
        self.history = History(store or STORE / f"instance-{port}.sqlite3")
        self.client = None
        self.lock = threading.RLock()
        self.network = threading.Lock()
        self.workflows = {}
        self.last = None
        self.inventory_at = 0
        self.error = "Connect using an n8n API key"
        self.limited = False
        self.stop_event = threading.Event()
        # Per-monitor, bounded by the current discovery inventory. Fairness is
        # local polling state, never evidence of execution or provider retries.
        self._detail_poll_sequence = 0
        self._detail_last_attempt = {}

    def restore(self, key):
        # Startup only, before polling or serving requests. Discovery can fail
        # while n8n is starting. Keep the saved client for the next read.
        self.client = N8n(self.port, key)
        self.error = "Connecting to n8n with the saved key"

    def connect(self, key):
        client = N8n(self.port, key)
        with self.network:
            raw, limited = client.workflows()
            with self.lock:
                self.client = client
                self.workflows = self.inventory(raw)
                self.inventory_at = now_ms()
                self.limited = limited
                self.last = None
                self.error = None
                self._detail_poll_sequence = 0
                self._detail_last_attempt.clear()
        self.sync()

    def disconnect(self):
        with self.network, self.lock:
            self.client = None
            self.workflows = {}
            self.error = "Disconnected"
            self.last = None

    def inventory(self, raw):
        registrations = self.history.registration()
        result = {}
        for item in raw:
            try:
                wid = safe_id(item["id"])
                active = item.get("active") is True
                version = active_graph(item)
                structure = graph(version)
                digest = definitions.fingerprint(version)
                kind = definitions.classify(version)
                managed = False
                schedule = False
                trusted = digest
                for candidate, registration in registrations.items():
                    if registration["id"] == wid:
                        kind, trusted = candidate, registration["fingerprint"]
                        if digest == trusted and definitions.fingerprint(item) == trusted:
                            managed, schedule = True, registration["schedule"]
                result[wid] = {"id": wid, "name": label(item["name"]), "active": active,
                               "kind": kind, "managed": managed, "schedule": schedule, "graph": structure, "fingerprint": digest,
                               "scope_supported": managed and definitions.supports_verification_scope(version),
                               "registered": any(r["id"] == wid for r in registrations.values()),
                               "trusted_fingerprint": trusted}
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
        self.history.observe_versions(result.values())
        return result

    def sync(self, *, priority_ids=()):
        # Only prioritize IDs actually discovered by the n8n metadata API;
        # callers cannot inject arbitrary execution paths or provider requests.
        priority = frozenset(priority_ids)
        if not self.network.acquire(blocking=False):
            return
        try:
            client = self.client
            if client is None:
                return
            if now_ms() - self.inventory_at >= 30_000:
                raw, limited = client.workflows()
                with self.lock:
                    self.workflows = self.inventory(raw)
                    self.inventory_at = now_ms()
                    self.limited = limited
            records, limited = client.executions()
            with self.lock:
                inventory = dict(self.workflows)
            rows = {}
            for value in records:
                try:
                    row = metadata(value)
                    if row["workflow_id"] in inventory:
                        rows[row["id"]] = row
                except (ValueError, KeyError, TypeError):
                    continue
            self.history.upsert_many(rows.values())
            # Fetch only recognized, content-minimized Psyche workflows, never arbitrary payloads.
            self._detail_poll_sequence += 1
            self._detail_last_attempt = {eid: attempt for eid, attempt in self._detail_last_attempt.items()
                                         if eid in rows}
            # Rotate attempts, including failed/unvalidated reports. Repeated
            # failures or long-running recent executions must not starve older
            # missing evidence. Explicit daily-audit IDs get first consideration.
            candidates = sorted(rows.values(), key=lambda row: (
                row["id"] not in priority,
                self._detail_last_attempt.get(row["id"], 0),
                -(row["started_ms"] or 0), -int(row["id"])))
            fetched = 0
            for row in candidates:
                workflow = inventory[row["workflow_id"]]
                stored = self.history.get(row["id"])
                if stored is None:
                    continue
                if row["status"] in TERMINAL and stored["detail"] and stored["detail"].get("output_state") in {"validated", "restricted", "ci_fixture_excluded"}:
                    if stored["detail"].get("workflow_fingerprint") or row["id"] in self._detail_last_attempt:
                        continue
                    if not workflow["kind"] and not workflow.get("registered"):
                        continue
                if fetched >= MAX_DETAIL_FETCHES:
                    break
                fetched += 1
                self._detail_last_attempt[row["id"]] = self._detail_poll_sequence
                try:
                    digest = None
                    if workflow["kind"]:
                        raw_execution = client.execution(row["id"])
                        digest = saved_fingerprint(raw_execution, row)
                        detail = project_detail(raw_execution, row, workflow, workflow["kind"],
                                                allow_ci_fixtures=self.allow_ci_fixtures)
                    else:
                        # Modified registered workflows retain identity; outputs remain untrusted.
                        if workflow["registered"]:
                            digest = saved_fingerprint(client.execution(row["id"]), row)
                        detail = {"nodes": [{**n, "status": "unobserved", "started_ms": None, "finished_ms": None}
                                            for n in workflow["graph"]["nodes"]],
                                  "edges": workflow["graph"]["edges"], "probes": [], "output": None,
                                  "source": "n8n_metadata_only", "observed_ms": now_ms(), "output_state": "restricted"}
                    detail["workflow_fingerprint"] = digest
                    detail = self.add_events(detail, row, workflow)
                    prior = [old for old in self.history.rows(row["workflow_id"])
                             if (old["started_ms"] or 0, int(old["id"])) < (row["started_ms"] or 0, int(row["id"]))]
                    compatible = [old for old in prior if digest is not None
                                  and (old.get("detail") or {}).get("workflow_fingerprint") == digest]
                    self.history.detail(row["id"], detail, evaluate_alert(row, detail, compatible))
                except (ValueError, OSError, KeyError, TypeError, AttributeError, IndexError):
                    # Retain previously observed evidence; do not mark unavailable data successful.
                    continue
            with self.lock:
                self.last = now_ms()
                self.error = None
                self.limited = self.limited or limited
        except (ValueError, OSError, sqlite3.Error) as exc:
            message = str(exc)
            with self.lock:
                if message in {"n8n API HTTP 401", "n8n API HTTP 403"}:
                    self.client = None
                    self.error = message + ". Check key validity and workflow and execution read permissions"
                elif message in {"n8n API timed out", "n8n refused the local connection",
                                 "n8n connection unavailable", "invalid n8n response"} or re.fullmatch(
                                     r"n8n API HTTP [0-9]{3}", message):
                    self.error = message + ". Retrying automatically with the current key"
                else:
                    self.error = "n8n synchronization failed. Retrying automatically"
        finally:
            self.network.release()

    def add_events(self, detail, row, workflow):
        if self.event_log is None:
            return detail
        # The launcher points to n8n's native event-bus log; only selected execution metadata is projected.
        source = {"id": row["workflow_id"], "nodes": detail["nodes"],
                  "connections": {}}
        trace = telemetry.event_trace(self.event_log, source, execution_filter=row["id"])
        by_id = {n["id"]: n for n in trace["nodes"]}
        repeated = {n["node_id"] for n in detail.get("node_iterations", []) if n["total"] > 1}
        for node in detail["nodes"]:
            seen = by_id.get(node["id"])
            # A node-level event cannot identify a particular saved task iteration.
            if seen and seen["status"] != "unobserved" and node["id"] not in repeated and node["status"] in {"unobserved", "running"}:
                node.update({k: seen[k] for k in ("status", "started_ms", "finished_ms")})
        if trace["execution_id"] == row["id"]:
            detail["source"] = "n8n_event_bus" if detail["source"] == "n8n_metadata_only" else "n8n_event_bus_and_saved_execution"
            detail["last_event_ms"] = trace["last_event_ms"]
        return detail

    def start_polling(self):
        def loop():
            while not self.stop_event.wait(2):
                self.sync()
        threading.Thread(target=loop, daemon=True).start()

    def visible(self, row):
        if self.allow_ci_fixtures:
            return True
        detail = row.get("detail") or {}
        output = detail.get("output") or {}
        return detail.get("output_state") != "ci_fixture_excluded" and output.get("fixture_only") is not True

    def snapshot(self):
        with self.lock:
            inventory = dict(self.workflows)
            last, error, limited = self.last, self.error, self.limited
        rows = [r for r in self.history.rows() if r["workflow_id"] in inventory and self.visible(r)]
        items = []
        for workflow in inventory.values():
            latest = next((r for r in rows if r["workflow_id"] == workflow["id"]), None)
            items.append({**{k: v for k, v in workflow.items() if k not in {"graph", "fingerprint", "registered", "trusted_fingerprint"}},
                          "fingerprint": workflow.get("fingerprint"),
                          "versions": self.history.versions(workflow["id"]),
                          "latest": self.summary(latest) if latest else None})
        launches = []
        for ticket, wid, kind, mode, created, state in self.history.launches():
            if wid not in inventory or mode == "fixture" and not self.allow_ci_fixtures:
                continue
            eid = None
            try:
                claim = dispatch.ticket_path(ticket, ".used.json")
                if claim.is_file() and claim.stat().st_size <= 2048:
                    data = benchmark.read_json(claim)
                    if data.get("kind") == kind:
                        eid = execution_id(data["execution_id"])
            except (OSError, ValueError, KeyError):
                pass
            launches.append({"workflow_id": wid, "mode": mode, "created_ms": created,
                             "status": "observed" if eid else state, "execution_id": eid})
        return {"connected": self.client is not None and error is None and last is not None,
                "endpoint": f"http://127.0.0.1:{self.port}", "last_sync_ms": last,
                "error": error, "limited": limited, "live_enabled": self.allow_live,
                "deepseek_evaluation": deepseek_status(self.allow_live),
                "browser_lease": browser_lease(), "browser_session_lock": available_sessions_state(), "workflows": items, "launches": launches,
                "alerts": [{**self.summary(r), "alert": self.history.alert_projection(r)} for r in rows if r["alert"]][:100]}

    @staticmethod
    def summary(row):
        detail = row.get("detail") or {}
        output = detail.get("daily_provider") or detail.get("output")
        memory = detail.get("memory_projection")
        daily_evidence = detail.get("daily_provider_evidence")
        return {k: row[k] for k in ("id", "workflow_id", "status", "trigger", "started_ms", "stopped_ms")} | {
            "workflow_fingerprint": detail.get("workflow_fingerprint"),
            "data_kind": "live" if memory or daily_evidence else (("offline_evaluation" if output.get("workflow_id") in {"safety-degraded", "retrieval-local"} else
                          "fixture" if output.get("fixture_only") else "live") if output else None),
            "decision": output.get("decision") if output else (daily_evidence or {}).get("decision"),
            "output_available": output is not None or memory is not None or daily_evidence is not None}

    def operations(self):
        """Versioned, bounded cross-workflow summaries; no execution payloads."""
        with self.lock:
            inventory = {wid: dict(workflow) for wid, workflow in self.workflows.items()}
            last, error, limited = self.last, self.error, self.limited
            connected = self.client is not None and error is None and last is not None
        retained = self.history.rows()
        result = {
            "schema_version": 1,
            "connected": connected,
            "last_sync_ms": last,
            "discovery_limited": limited,
            "history_limit": MAX_HISTORY,
            "history_at_capacity": len(retained) >= MAX_HISTORY,
            "executions": [self.summary(row) for row in retained if connected and self.visible(row)],
        }
        from datetime import datetime
        from integrations.n8n.connectors.monitoring_daily_acceptance import ZONE, audit
        audit_inventory = {"connected": connected, "last_sync_ms": last, "limited": limited,
                           "workflows": [{**workflow, "id": wid} for wid, workflow in inventory.items()]}
        result["daily_acceptance"] = audit(audit_inventory,
            {**result, "scheduled_execution_ids": self.history.scheduled_ids()}, datetime.now(ZONE))
        return result

    def daily_provider_history(self):
        from integrations.n8n.connectors import monitoring_daily_provider as daily
        result = daily.history()
        with self.lock:
            ids = {wid for wid, w in self.workflows.items() if w.get("kind") == "provider-daily" and w.get("managed")}
        for day in result["days"]:
            row = self.history.get(day["execution_id"])
            wid = row.get("workflow_id") if row else None
            day["workflow_id"] = wid if wid in ids else None
        return result

    def finops_history(self):
        """Cost coverage for recognized retained workflows, including unfinished runs."""
        with self.lock:
            inventory = {wid for wid, workflow in self.workflows.items() if workflow.get("kind") in definitions.EXPORTS or workflow.get("kind") in definitions.READ_ONLY}
            last, error, limited = self.last, self.error, self.limited
            connected = self.client is not None and error is None and last is not None
        retained = self.history.rows()
        runs = []
        for row in retained:
            if row["workflow_id"] not in inventory or not self.visible(row):
                continue
            detail = row.get("detail") or {}
            output = detail.get("output") or {}
            if output.get("fixture_only") is True or output.get("mode") == "fixture" or detail.get("output_state") == "ci_fixture_excluded":
                continue
            ledger = None
            try:
                if detail.get("output_state") == "validated" and output.get("mode") == "live" and output.get("fixture_only") is False and output.get("finops") is not None:
                    ledger = finops.validate_summary(output["finops"])
            except (ValueError, KeyError, TypeError):
                pass
            evidence = output if detail.get("output_state") == "validated" else detail.get("model_evaluation_progress") or detail.get("live_safety_progress") or {}
            memory_accounting = (detail.get("memory_projection") or {}).get("memory_accounting") if detail.get("output_state") == "validated" else None
            if memory_accounting:
                runs.append({**self.summary(row), "estimated_cost_usd": memory_accounting["estimated_cost_usd"],
                             "actual_cost_usd": None, "priced_attempts": memory_accounting["priced_attempts"],
                             "unpriced_or_indeterminate_attempts": memory_accounting["unpriced_or_indeterminate_attempts"],
                             "coverage": memory_accounting["coverage"], "pricing_version": memory_accounting["pricing_version"],
                             "provider_groups": memory_accounting["provider_groups"]})
                continue
            browser_attempts = None
            if evidence.get("workflow_id") == "model-evaluation":
                browser_attempts = (evidence.get("browser_cost") or {}).get("observed_invocations")
            elif evidence.get("workflow_id") == "safety-live":
                observed = evidence.get("provider_calls_observed")
                uncertain = evidence.get("indeterminate_calls")
                if type(observed) is int and type(uncertain) is int:
                    browser_attempts = observed + uncertain
            if type(browser_attempts) is not int or browser_attempts < 0:
                browser_attempts = None
            runs.append({**self.summary(row),
                         "estimated_cost_usd": ledger["estimated_cost_usd"] if ledger else None,
                         "actual_cost_usd": ledger["actual_cost_usd"] if ledger else None,
                         "priced_attempts": ledger["priced_attempts"] if ledger else 0 if browser_attempts is not None else None,
                         "unpriced_or_indeterminate_attempts": ledger["unpriced_or_indeterminate_attempts"] if ledger else browser_attempts,
                         "coverage": ledger["coverage"] if ledger else "unavailable",
                         "pricing_version": ledger["pricing_version"] if ledger else None,
                         "provider_groups": finops.provider_groups(ledger, evidence)})
        return {"schema_version": 1, "currency": "USD", "connected": connected, "last_sync_ms": last,
                "limited": limited or len(retained) >= MAX_HISTORY, "runs": runs}

    @staticmethod
    def evaluation_catalog():
        """Registered engine capabilities, not installed or observed pipelines."""
        from evals.registry import SUITES

        return {
            "schema_version": 1,
            "suites": [
                {"id": name, "operation": suite["operation"],
                 "evaluator_version": suite["evaluator_version"],
                 "engine_live_supported": suite["live_allowed"],
                 "monitor_dispatch_supported": name in {"retrieval-local", "safety"} or "eval-" + name in model_evaluation.KINDS}
                for name, suite in sorted(SUITES.items())
            ] + [{"id": model_evaluation.historical.SUITE, "operation": "verification",
                  "evaluator_version": model_evaluation.historical.VERSION,
                  "engine_live_supported": False, "monitor_dispatch_supported": True}],
        }

    def history_for(self, wid):
        require(self.client is not None, "monitor disconnected")
        rows = self.history.rows(safe_id(wid))
        require(wid in self.workflows or bool(rows), "workflow not discovered or retained")
        return [self.summary(r) for r in rows if self.visible(r)]

    def inspect(self, eid):
        require(self.client is not None, "monitor disconnected")
        row = self.history.get(execution_id(eid))
        require(row is not None and self.visible(row), "execution not discovered or retained")
        # No arbitrary workflow payload reads. Native metadata only.
        return {**row, "alert": self.history.alert_projection(row)}

    def recover_browser(self, body):
        from integrations.n8n.connectors import monitoring_browser_recovery as recovery
        require(isinstance(body, dict) and set(body) == {"run_id", "confirmed_quiescent"}
                and body["confirmed_quiescent"] is True and isinstance(body["run_id"], str),
                "Browser recovery confirmation required.")
        with self.lock:
            require(self.client is not None and self.error is None and self.last is not None
                    and now_ms() - self.last <= 30_000, "connection stale")
            client = self.client
        require(browser_lease() == {"state": "claimed", "run_id": body["run_id"]},
                "Browser claim changed. Refresh before reviewing.")
        try:
            recovery.reconcile(client, body["run_id"], confirmed_quiescent=True)
        except (ValueError, OSError, KeyError):
            raise ValueError("Browser recovery denied. Verify terminal execution, idle browser and local locks.") from None
        return self.snapshot()

    def update_alert(self, body):
        require(isinstance(body, dict) and set(body) == {"execution_id", "evidence_id", "action"},
                "invalid alert action")
        eid = execution_id(body["execution_id"])
        evidence_id = body["evidence_id"]
        require(isinstance(evidence_id, str) and re.fullmatch(r"[a-f0-9]{64}", evidence_id)
                and body["action"] in {"acknowledge", "resolve"}, "invalid alert action")
        with self.lock:
            require(self.client is not None and self.error is None and self.last is not None
                    and now_ms() - self.last <= 30_000, "connection stale")
            self.history.transition_alert(eid, evidence_id, body["action"],
                                          lambda row: row["workflow_id"] in self.workflows and self.visible(row))
        return self.snapshot()

    def install(self, body):
        require(set(body) == {"kind", "schedule", "authorized"} and body["authorized"] is True
                and body["kind"] in {*definitions.EXPORTS, "portfolio-benchmark"} and type(body["schedule"]) is bool, "invalid installation")
        kind, schedule = body["kind"], body["schedule"]
        require(kind != "portfolio-benchmark" or not schedule, "portfolio scheduling is forbidden")
        require(kind not in definitions.READ_ONLY, "existing workflow is monitored read-only")
        if kind == "provider-daily":
            from integrations.n8n.connectors import monitoring_daily_provider as daily
            require(schedule, "daily live schedule requires host authorization")
            daily.authorize(unattended=True)
        with self.network:
            require(self.client is not None and self.error is None, "connect to n8n first")
            require(kind not in self.history.registration(), "managed workflow already registered")
            raw, limited = self.client.workflows()
            require(not limited and not any(
                x.get("name") == definitions.NAMES[kind] or
                (kind == "portfolio-benchmark" and definitions.classify(x) == kind) for x in raw),
                    "existing managed workflow found; do not overwrite or duplicate")
            cap = "psyche-monitor-" + secrets.token_hex(32)
            workflow = definitions.make_workflow(kind, cap, schedule)
            created = self.client.create(workflow)
            wid = safe_id(created["id"])
            # Store registration before publishing. Failed publication leaves an inactive, inspectable workflow.
            require(definitions.fingerprint(created) == definitions.fingerprint(workflow), "created workflow differs from definition")
            self.history.register(kind, wid, definitions.fingerprint(created), cap, schedule)
            if kind != "portfolio-benchmark":
                self.client.publish(wid)
            self.inventory_at = 0
        self.sync()
        return {"workflow_id": wid}

    def launch(self, body, *, before_dispatch=None, queued=False):
        from integrations.n8n.connectors import monitoring_local
        require(isinstance(body, dict) and set(body) == {"workflow_id", "plan"}, "invalid launch")
        wid = safe_id(body["workflow_id"])
        request = body["plan"]
        with self.network:
            require(self.client is not None and self.error is None and self.last is not None
                    and now_ms() - self.last < 20_000, "connection stale")
            raw, limited = self.client.workflows()
            require(not limited, "workflow inventory incomplete")
            inventory = self.inventory(raw)
            workflow = inventory.get(wid)
            require(workflow and workflow["managed"] and workflow["active"], "only unchanged published managed workflows can be launched")
            kind = workflow["kind"]
            if isinstance(request, dict) and "scope" in request:
                require(workflow.get("scope_supported") is True, "verification scope requires a managed workflow upgrade")
            records, limited = self.client.executions()
            protected_ids = ({wid} if queued else {v["id"] for v in inventory.values() if v["managed"]})
            require(not limited and not any(metadata(x)["status"] in {"new", "running", "waiting"} and
                        metadata(x)["workflow_id"] in protected_ids
                        for x in records), "managed execution already active or inventory incomplete")
            active_ids = {metadata(x)["id"] for x in records
                          if metadata(x)["status"] in {"new", "running", "waiting"}
                          and metadata(x)["workflow_id"] in {v["id"] for v in inventory.values() if v["managed"]}}
            # A lost response or unclaimed ticket must not allow an immediate retry.
            by_execution = {metadata(x)["id"]: metadata(x) for x in records}
            for ticket, prior_wid, prior_kind, _, created, state in self.history.launches():
                if state not in {"submitted", "accepted", "uncertain"}:
                    continue
                if queued and prior_wid != wid:
                    continue  # Other workflows have independent durable claims.
                claim = dispatch.ticket_path(ticket, ".used.json")
                if not claim.is_file():
                    require(now_ms() - created >= 300_000, "previous dispatch not yet correlated")
                    continue
                data = benchmark.read_json(claim)
                prior = by_execution.get(execution_id(data["execution_id"])) or self.history.get(execution_id(data["execution_id"]))
                require(data.get("kind") == prior_kind and prior is not None and prior["workflow_id"] == prior_wid
                        and prior["status"] in TERMINAL, "previous execution is not confirmed terminal")
                self.history.launch_status(ticket, "observed")
            if kind == "provider" and request == {"mode": "provider-daily-evidence"}:
                from integrations.n8n.connectors import monitoring_provider_evidence as evidence
                evidence.report()
                plan = {"daily_evidence": True}
            elif kind == "health-daily":
                require(isinstance(request, dict) and request == {"mode": kind}, "invalid health launch")
                plan = None
            elif kind == "provider-daily":
                from integrations.n8n.connectors import monitoring_daily_provider as daily
                require(isinstance(request, dict) and set(request) in ({"mode", "authorized"}, {"mode", "authorized", "scope"})
                        and request["mode"] == kind and request["authorized"] is True
                        and request.get("scope", "full") in {"reduced", "full"} and self.allow_live,
                        "daily provider authorization required")
                daily.authorize(unattended=True)
                require_browser_admission(queued=queued, active_ids=active_ids)
                plan = {"scope": request.get("scope", "full")}
            elif kind == "safety-live" or kind in model_evaluation.KINDS:
                require(isinstance(request, dict) and set(request) in ({"mode", "authorized"}, {"mode", "authorized", "scope"},
                        {"mode", "authorized", "scope", "model_selection"})
                        and request["mode"] == kind and request["authorized"] is True
                        and request.get("scope", "full") in {"reduced", "full"}, "explicit browser evaluation authorization required")
                from integrations.n8n.connectors import monitoring_model_selection as selection
                use_deepseek = selection.is_deepseek(request.get("model_selection"))
                if use_deepseek:
                    from integrations.n8n.connectors import monitoring_deepseek as deepseek
                    deepseek.authorize(256 if kind == "safety-live" else 1500, selection.deepseek_model(request["model_selection"]))
                else:
                    require_browser_admission(queued=queued, active_ids=active_ids)
                if kind in model_evaluation.KINDS:
                    from integrations.n8n.connectors import monitoring_evaluation_controls as controls
                    require(controls.preflight(kind[5:], deepseek=use_deepseek, deepseek_model=selection.deepseek_model(request["model_selection"]) if use_deepseek else "deepseek-flash")["ready"], "evaluation_dependency_preflight_failed")
                plan = {"scope": request.get("scope", "full")}
                if "model_selection" in request:
                    from integrations.n8n.connectors import monitoring_model_selection as selection
                    plan["model_selection"] = selection.validate(request["model_selection"])
                    if not use_deepseek:
                        selection.require_adapter()
            elif kind in {"safety", "retrieval"}:
                require(isinstance(request, dict) and set(request) in ({"mode"}, {"mode", "scope"})
                        and request["mode"] == kind and request.get("scope", "full") in {"reduced", "full"}, "invalid offline scope")
                plan = {"scope": request.get("scope", "full")}
            else:
                if isinstance(request, dict) and request.get("mode") in {"deepseek-pilot", "deepseek-full"}:
                    plan = monitoring_local.build_direct_plan(
                        request, f"n8n-local-{secrets.token_hex(6)}-{now_ms()}", allow_live=self.allow_live)
                else:
                    require(before_dispatch is not None or self.allow_ci_fixtures,
                            "only the bounded DeepSeek diagnostic is available")
                    require(isinstance(request, dict) and (request.get("mode") == "live" or self.allow_ci_fixtures),
                            "fixture execution is test-only")
                    plan = monitoring_local.build_plan(request, f"n8n-local-{secrets.token_hex(6)}-{now_ms()}",
                                                       allow_live=self.allow_live, max_repetitions=20)
            ticket = secrets.token_hex(16)
            from integrations.n8n.connectors import monitoring_daily_claim as daily_claim
            daily_claim.reserve(kind, ticket)
            # Local campaign callers durably record the exact ticket before it can be used.
            if before_dispatch is not None:
                before_dispatch(ticket)
            dispatch.issue(ticket, kind, plan)
            mode = "scheduled:" + request["mode"] if queued else request["mode"]
            self.history.record_launch(ticket, wid, kind, mode)
            try:
                self.client.launch(self.history.registration()[kind]["capability"], ticket)
                self.history.launch_status(ticket, "accepted")
            except (ValueError, OSError):
                self.history.launch_status(ticket, "uncertain")
                raise ValueError("Dispatch response uncertain; do not retry. Check actual executions.") from None
            return {"status": "accepted"}
