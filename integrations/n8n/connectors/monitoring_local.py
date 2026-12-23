"""Loopback monitoring API and bounded n8n benchmark control.

Never bind to a non-loopback interface. Never send local reports to GitHub.
The optional dashboard is allowed from one exact owner-controlled origin.
"""
from __future__ import annotations

import argparse
import hmac
import json
import mimetypes
import re
import secrets
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from integrations.n8n.connectors import monitoring_fixture as engine
from integrations.n8n.connectors import provider_benchmark as benchmark
from integrations.n8n.connectors import safety_benchmark as safety

ROOT = engine.ROOT
RESULTS = ROOT / "evals/results/n8n-provider"
HOST = "127.0.0.1"
PORT = 8765
ORIGIN = f"http://{HOST}:{PORT}"
PAGES_ORIGIN = "https://leweex95.github.io"
BASE = "/psyche-monitoring/"
LIVE_PROFILES = {
    "deepseek-flash": ("deepseek", "deepseek-flash"),
    "deepseek-pro": ("deepseek", "deepseek-v4-pro"),
    "openai": ("openai", None),
    "vio": ("vio", None),
}
PROBES = ["generation", "streaming", "structured"]
LOCAL_ID = re.compile(r"n8n-local-[a-f0-9]{12}-[0-9]{13}")
REPORT_LIMIT = 50


def build_plan(body: dict, run_id: str, *, allow_live: bool, max_repetitions: int = 10) -> dict:
    engine.require(isinstance(body, dict) and LOCAL_ID.fullmatch(run_id) is not None, "invalid request")
    mode = body.get("mode")
    if mode == "fixture":
        engine.require(set(body) == {"mode"}, "fixture accepts no overrides")
        plan = engine.fixture_plan("n8n-gh-1-1-1760000000000")
        return benchmark.normalize_plan({**plan, "run_id": run_id})
    engine.require(mode == "live" and allow_live is True and body.get("authorized") is True, "explicit live authorization required")
    engine.require(set(body) == {"mode", "authorized", "profiles", "openai_model", "repetitions", "max_output_tokens"}, "invalid live fields")
    ids = body["profiles"]
    engine.require(isinstance(ids, list) and 1 <= len(ids) <= len(LIVE_PROFILES)
                   and all(isinstance(x, str) and x in LIVE_PROFILES for x in ids)
                   and len(set(ids)) == len(ids), "invalid or duplicate profiles")
    selected = []
    for profile in ids:
        provider, model = LIVE_PROFILES[profile]
        if provider == "openai":
            model = body["openai_model"]
            engine.require(isinstance(model, str) and benchmark.safe_model(model) == model
                           and not model.startswith("REPLACE_"), "explicit OpenAI model required")
        selected.append({"id": profile, "provider": provider, "model": model, "thinking": False})
    reps, output = body["repetitions"], body["max_output_tokens"]
    engine.require(type(reps) is int and 1 <= reps <= max_repetitions <= 20, "repetitions out of range")
    engine.require(type(output) is int and 1 <= output <= 128, "output cap must be 1–128")
    total = len(selected) * len(PROBES) * reps
    engine.require(total <= 120 and total * output <= 15360, "local live budget exceeded")
    return benchmark.normalize_plan({
        "run_id": run_id, "mode": "live", "profiles": selected, "probes": PROBES,
        "repetitions": reps, "max_logical_probes": total, "max_output_tokens": output,
        "timeout_seconds": 30, "baseline_run_id": None, "minimum_success_rate": 0.95,
        "max_p95_increase_percent": 30,
    })


def build_direct_plan(body: dict, run_id: str, *, allow_live: bool) -> dict:
    """Build a bounded DeepSeek diagnostic for a supported model."""
    engine.require(isinstance(body, dict) and set(body) in ({"mode", "authorized"}, {"mode", "authorized", "model"})
                   and body["mode"] in {"deepseek-pilot", "deepseek-full"} and body["authorized"] is True,
                   "only the bounded DeepSeek diagnostic is available")
    model = body.get("model", "deepseek-flash")
    profiles = {"deepseek-flash": "deepseek-flash", "deepseek-v4-pro": "deepseek-pro"}
    engine.require(isinstance(model, str) and model in profiles, "unsupported DeepSeek model")
    plan = build_plan({"mode": "live", "authorized": True, "profiles": [profiles[model]],
                       "openai_model": "", "repetitions": 1, "max_output_tokens": 64},
                      run_id, allow_live=allow_live)
    return benchmark.normalize_plan({**plan, "probes": ["generation"] if body["mode"] == "deepseek-pilot" else PROBES,
                                     "max_logical_probes": 1 if body["mode"] == "deepseek-pilot" else len(PROBES)})


def preview_plan(body, *, allow_live):
    run_id = f"n8n-local-{secrets.token_hex(6)}-{time.time_ns() // 1_000_000}"
    if isinstance(body, dict) and body.get("mode") in {"deepseek-pilot", "deepseek-full"}:
        return build_direct_plan(body, run_id, allow_live=allow_live)
    return build_plan(body, run_id, allow_live=allow_live, max_repetitions=20)


def safe_report(path: Path) -> dict | None:
    # Only benchmark report files under the ignored results root, never other local data.
    try:
        if path.is_symlink() or path.parent.is_symlink() or path.resolve().parent.parent != RESULTS.resolve():
            return None
        report = engine.read_json(path)
        if not isinstance(report, dict) or report.get("schema_version") != 1 or report.get("run_id") != path.parent.name:
            return None
        if report.get("mode") not in {"fixture", "live"}:
            return None
        return report
    except (OSError, ValueError):
        return None


def persist_n8n_key(api_key: str) -> None:
    if sys.platform == "win32":
        from psyche.remote_crypto import protected_path, write_protected
        write_protected(protected_path("n8n-monitoring.dpapi"), {"api_key": api_key})


def clear_n8n_key() -> None:
    if sys.platform == "win32":
        from psyche.remote_crypto import protected_path
        protected_path("n8n-monitoring.dpapi").unlink(missing_ok=True)


def restore_n8n_connection(monitor) -> bool:
    if sys.platform != "win32":
        return False
    from psyche.remote_crypto import protected_path, read_protected
    saved = read_protected(protected_path("n8n-monitoring.dpapi"))
    if saved is None:
        return False
    if set(saved) != {"api_key"} or not isinstance(saved["api_key"], str):
        raise ValueError("Invalid protected n8n settings")
    monitor.restore(saved["api_key"])
    return True


def connect_n8n(monitor, api_key: str) -> dict:
    # Validate the shape before protecting the key, then keep it across
    # transient n8n outages so the monitor can reconnect on its next poll.
    from integrations.n8n.connectors.monitoring_direct import N8n
    N8n(monitor.port, api_key)
    try:
        persist_n8n_key(api_key)
    except Exception:
        raise ValueError("Could not protect the n8n API key on this Windows account.") from None
    monitor.restore(api_key)
    monitor.sync()
    if monitor.error and re.match(r"n8n API HTTP (401|403)\b", monitor.error):
        clear_n8n_key()
        raise ValueError(monitor.error)
    return monitor.snapshot()


def history() -> list[dict]:
    if not RESULTS.is_dir() or RESULTS.is_symlink() or not RESULTS.resolve().is_relative_to(ROOT.resolve()):
        return []
    paths = sorted(
        (p for p in RESULTS.iterdir() if p.is_dir() and not p.is_symlink()
         and p.name.startswith("n8n-") and benchmark.valid_id(p.name)),
        key=lambda p: p.stat().st_mtime, reverse=True,
    )
    reports = []
    for directory in paths[:REPORT_LIMIT]:
        report = safe_report(directory / "n8n-report.json") or safe_report(directory / "report.json")
        if report is not None:
            reports.append(report)
    return reports


CATALOG = ROOT / "evals/results/n8n-monitoring-catalog"


def record_trigger(current: dict) -> None:
    key = "safety-degraded" if current["mode"] == "safety" else "provider-reliability"
    CATALOG.mkdir(parents=True, exist_ok=True)
    engine.require(CATALOG.resolve().is_relative_to(ROOT.resolve()) and not CATALOG.is_symlink(),
                   "invalid monitoring catalog directory")
    benchmark.atomic_json(CATALOG / (key + ".json"),
                          {k: current[k] for k in ("run_id", "mode", "status", "triggered_ms")})


def workflow_catalog(current: dict | None) -> list[dict]:
    items = []
    for key in ("provider-reliability", "safety-degraded"):
        record = None
        try:
            path = CATALOG / (key + ".json")
            if CATALOG.resolve().is_relative_to(ROOT.resolve()) and not path.is_symlink() and not CATALOG.is_symlink():
                value = engine.read_json(path)
                if (isinstance(value, dict) and benchmark.valid_id(value.get("run_id"))
                        and value.get("status") in {"running", "completed", "incomplete", "failed"}
                        and type(value.get("triggered_ms")) is int):
                    record = value
        except (OSError, ValueError, TypeError):
            pass
        output = None
        if record:
            run_id = record["run_id"]
            active = current is not None and current["run_id"] == run_id
            status = current["status"] if active else ("interrupted" if record["status"] == "running" else record["status"])
            try:
                directory = benchmark.run_path(run_id)
                if key == "safety-degraded":
                    file = directory / "safety-report.json"
                    if not file.is_symlink() and not directory.is_symlink():
                        output = safety.clean_report(engine.read_json(file), run_id)
                else:
                    output = safe_report(directory / "n8n-report.json")
            except (OSError, ValueError, TypeError, KeyError):
                pass
            if status != "completed":
                output = None
            items.append({"id": key, "run_id": run_id, "triggered_ms": record["triggered_ms"],
                          "trigger": "local operator", "status": status, "output": output})
        else:
            # Previously persisted output is still evidence, but not a recorded trigger.
            if key == "provider-reliability":
                output = next((r for r in history() if r.get("workflow_transport") is not None), None)
            items.append({"id": key, "run_id": output["run_id"] if output else None,
                          "triggered_ms": None, "trigger": None, "status": "output_only" if output else "never_observed",
                          "output": output})
    return items


class Operator:
    def __init__(self, n8n_cli: Path, allow_live: bool):
        self.n8n_cli = n8n_cli
        self.allow_live = allow_live
        self.token = secrets.token_urlsafe(32)
        self.lock = threading.Lock()
        self.current: dict | None = None
        self.telemetry: dict | None = None

    def start(self, body: dict) -> dict:
        run_id = f"n8n-local-{secrets.token_hex(6)}-{time.time_ns() // 1_000_000}"
        is_safety = body == {"mode": "safety"}
        if is_safety:
            run_id = run_id.replace("n8n-local-", "n8n-safety-local-", 1)
        plan = safety.plan_for(run_id) if is_safety else build_plan(body, run_id, allow_live=self.allow_live)
        with self.lock:
            if self.current and self.current["status"] == "running":
                raise ValueError("An experiment is already running")
            if self.current and self.current["mode"] == "live" and self.current["status"] in {"failed", "incomplete"}:
                raise ValueError("Review the interrupted live run and restart the local operator before another experiment")
            self.current = {"run_id": run_id, "mode": "safety" if is_safety else plan["mode"], "status": "running",
                            "planned": len(benchmark.jobs_for(plan)), "error": None}
            self.telemetry = None
            self.current["triggered_ms"] = time.time_ns() // 1_000_000
            snapshot = dict(self.current)
            record_trigger(snapshot)
        # Non-daemon: Ctrl+C closes the UI but does not silently kill an authorized paid run.
        threading.Thread(target=self._execute, args=(plan, is_safety), daemon=False).start()
        return snapshot

    def _execute(self, plan: dict, is_safety: bool = False) -> None:
        try:
            def on_telemetry(value):
                with self.lock:
                    if self.current and self.current["run_id"] == value["run_id"]:
                        self.telemetry = value
            terminal = (safety.execute_safety(self.n8n_cli, plan["run_id"], on_telemetry) if is_safety
                        else engine.execute_plan(self.n8n_cli, plan, allow_live=self.allow_live, on_telemetry=on_telemetry))
            status = "completed" if terminal.get("execution_status") == "completed" else "incomplete"
            error = None
        except Exception:
            # No exception bodies, raw provider output, keys or prompts in the HTTP response.
            status, error = "failed", "n8n benchmark failed; inspect local run records. Do not automatically retry."
        with self.lock:
            if self.current and self.current["run_id"] == plan["run_id"]:
                self.current.update(status=status, error=error)
                record_trigger(self.current)

    def state(self) -> dict:
        with self.lock:
            current = dict(self.current) if self.current else None
            trace = self.telemetry
        if current:
            directory = RESULTS / current["run_id"] / "probes"
            counts: dict[str, int] = {}
            if (directory.is_dir() and not directory.is_symlink()
                    and directory.resolve().is_relative_to(ROOT.resolve())
                    and directory.resolve().parent.parent == RESULTS.resolve()):
                for path in directory.glob("[0-9][0-9][0-9][0-9].json"):
                    try:
                        if path.is_symlink():
                            continue
                        row = engine.read_json(path)
                        status = row.get("status")
                        if row.get("run_id") == current["run_id"] and status in {
                            "running", "passed", "failed", "unsupported", "blocked", "executor_error", "indeterminate"
                        }:
                            counts[status] = counts.get(status, 0) + 1
                    except (OSError, ValueError, AttributeError):
                        continue
            current["telemetry"] = trace
            current["counts"] = counts
            current["finished"] = sum(v for k, v in counts.items() if k != "running")
        return {"live_enabled": self.allow_live, "current": current}


def handler_for(operator: Operator, dist: Path, direct=None):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass  # no tokens, request bodies or URLs in logs

        def send_bytes(self, status: int, data: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", f"default-src 'self'; connect-src 'self' {ORIGIN}; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            path = urlsplit(self.path).path
            if (self.headers.get("Origin") == PAGES_ORIGIN and self.dashboard_referrer_ok() and
                    (path == "/api/session" or path.startswith("/api/direct/"))):
                self.send_header("Access-Control-Allow-Origin", PAGES_ORIGIN)
                self.send_header("Vary", "Origin")
            self.end_headers()
            self.wfile.write(data)

        def reply(self, status: int, obj: dict | list) -> None:
            self.send_bytes(status, json.dumps(obj, allow_nan=False).encode("utf-8"), "application/json")

        def do_OPTIONS(self):
            origin = self.headers.get("Origin")
            requested_method = self.headers.get("Access-Control-Request-Method")
            requested_headers = {value.strip().lower() for value in
                                 self.headers.get("Access-Control-Request-Headers", "").split(",") if value.strip()}
            private_network = self.headers.get("Access-Control-Request-Private-Network")
            path = urlsplit(self.path).path
            if (not self.host_ok() or origin != PAGES_ORIGIN or not self.dashboard_referrer_ok() or
                    not (path == "/api/session" or path.startswith("/api/direct/")) or
                    requested_method not in {"GET", "POST"} or
                    not requested_headers.issubset({"authorization", "content-type", "accept"}) or
                    private_network not in {None, "true"}):
                self.reply(403, {"error": "Origin not allowed"})
                return
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", PAGES_ORIGIN)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, Accept")
            self.send_header("Access-Control-Max-Age", "600")
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.send_header("Vary", "Origin")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def host_ok(self) -> bool:
            return self.headers.get("Host") == f"{HOST}:{PORT}"

        def dashboard_referrer_ok(self) -> bool:
            referrer = urlsplit(self.headers.get("Referer", ""))
            return (referrer.scheme == "https" and referrer.netloc == "leweex95.github.io" and
                    referrer.path in {"/psyche-monitoring/", "/psyche-monitoring/dev/"} and not referrer.query)

        def same_origin(self) -> bool:
            origin = self.headers.get("Origin", ORIGIN)
            site = self.headers.get("Sec-Fetch-Site")
            return (self.host_ok() and
                    ((origin == ORIGIN and site in {None, "same-origin"}) or
                     (origin == PAGES_ORIGIN and site in {None, "cross-site"} and self.dashboard_referrer_ok())))

        def authorized(self) -> bool:
            supplied = self.headers.get("Authorization", "")
            return self.same_origin() and hmac.compare_digest(supplied.encode("utf-8"), ("Bearer " + operator.token).encode("utf-8"))

        def do_GET(self):
            if not self.host_ok():
                self.reply(403, {"error": "Invalid host"})
                return
            path = urlsplit(self.path).path
            if path == "/api/session":
                if not self.same_origin():
                    self.reply(403, {"error": "Same-origin browser required"})
                else:
                    self.reply(200, {"token": operator.token})
                return
            if path.startswith("/api/"):
                if not self.authorized():
                    self.reply(403, {"error": "Unauthorized"})
                elif path == "/api/direct/state" and direct is not None:
                    self.reply(200, direct.snapshot())
                elif path == "/api/direct/operations" and direct is not None:
                    self.reply(200, direct.operations())
                elif path == "/api/direct/budget" and direct is not None:
                    from integrations.n8n.connectors import monitoring_budget
                    self.reply(200, monitoring_budget.state())
                elif path == "/api/direct/provider-daily" and direct is not None:
                    try:
                        self.reply(200, direct.daily_provider_history())
                    except (ValueError, OSError, TypeError):
                        self.reply(400, {"error": "Daily provider evidence unavailable."})
                elif path == "/api/direct/finops" and direct is not None:
                    self.reply(200, direct.finops_history())
                elif path == "/api/direct/evaluations" and direct is not None:
                    self.reply(200, direct.evaluation_catalog())
                elif path.startswith("/api/direct/safety-label-review/") and direct is not None:
                    from integrations.n8n.connectors import monitoring_safety_review
                    try:
                        match = re.fullmatch(r"/api/direct/safety-label-review/([A-Za-z0-9_-]{1,48})/([0-9]{1,3})", path)
                        if not match:
                            raise ValueError("invalid safety review case")
                        self.reply(200, monitoring_safety_review.view(match[1], int(match[2])))
                    except Exception:
                        self.reply(400, {"error": "Synthetic safety review unavailable or invalid."})
                elif path == "/api/direct/human-review-intake" and direct is not None:
                    from integrations.n8n.connectors import monitoring_review_intake
                    self.reply(200, monitoring_review_intake.catalog())
                elif path.startswith("/api/direct/human-review/") and direct is not None:
                    from integrations.n8n.connectors import monitoring_human_review
                    try:
                        match = re.fullmatch(r"/api/direct/human-review/(?:(reviewed-original|[0-9]{8}T[0-9]{6}Z)/)?([A-Za-z0-9_-]{1,48})/([0-9]{1,3})", path)
                        if not match:
                            raise ValueError("invalid review case")
                        self.reply(200, monitoring_human_review.view(match[2], int(match[3]), match[1] or "reviewed-original"))
                    except Exception:
                        self.reply(400, {"error": "Synthetic review unavailable or invalid; inspect local encrypted evidence."})
                elif path.startswith("/api/direct/human-review-agreement/") and direct is not None:
                    from integrations.n8n.connectors import monitoring_human_review
                    try:
                        match = re.fullmatch(r"/api/direct/human-review-agreement/([A-Za-z0-9_-]{1,48})/([0-9]{1,20})", path)
                        if not match:
                            raise ValueError("invalid review execution")
                        self.reply(200, monitoring_human_review.compare_execution(direct, match[1], match[2]))
                    except Exception:
                        self.reply(400, {"error": "Complete reference review and correlated local judge evidence required."})
                elif path.startswith("/api/direct/history/") and direct is not None:
                    try:
                        self.reply(200, direct.history_for(path.rsplit("/", 1)[1]))
                    except ValueError:
                        self.reply(404, {"error": "Workflow not discovered"})
                elif path.startswith("/api/direct/execution/") and direct is not None:
                    try:
                        self.reply(200, direct.inspect(path.rsplit("/", 1)[1]))
                    except ValueError:
                        self.reply(404, {"error": "Execution not discovered"})
                elif path == "/api/state":
                    self.reply(200, operator.state())
                elif path == "/api/reports":
                    self.reply(200, history())
                elif path == "/api/workflows":
                    self.reply(200, workflow_catalog(operator.state()["current"]))
                else:
                    self.reply(404, {"error": "Unknown API"})
                return
            if path == "/":
                self.send_response(302)
                self.send_header("Location", BASE)
                self.end_headers()
                return
            if not path.startswith(BASE):
                self.reply(404, {"error": "Not found"})
                return
            relative = path[len(BASE):] or "index.html"
            # Vite assets only; no arbitrary directory serving or path traversal.
            if relative != "index.html" and not re.fullmatch(r"assets/[A-Za-z0-9_.-]+", relative):
                self.reply(404, {"error": "Not found"})
                return
            file = (dist / relative).resolve()
            if not file.is_relative_to(dist) or not file.is_file():
                self.reply(404, {"error": "Not found"})
                return
            content_type = {".js": "text/javascript", ".css": "text/css", ".html": "text/html"}.get(file.suffix)
            self.send_bytes(200, file.read_bytes(), content_type or mimetypes.guess_type(file)[0] or "application/octet-stream")

        def do_POST(self):
            if self.path not in {"/api/run", "/api/direct/connect", "/api/direct/disconnect", "/api/direct/install", "/api/direct/launch", "/api/direct/refresh", "/api/direct/budget-quote", "/api/direct/budget-settings", "/api/direct/alert-action", "/api/direct/human-review-case", "/api/direct/safety-label-review-case"} or not self.authorized() or not self.same_origin():
                # Discard only a bounded body before closing. Unread bytes can
                # reset the connection on Windows before the 403 reaches clients.
                self.close_connection = True
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if 0 < length <= 8192:
                        self.connection.settimeout(1)
                        self.rfile.read(length)
                except (ValueError, OSError):
                    pass
                self.reply(403, {"error": "Unauthorized"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 8192 or self.headers.get_content_type() != "application/json":
                    raise ValueError("Invalid request body")
                body = json.loads(self.rfile.read(length))
                if self.path == "/api/run" and direct is None:
                    if body.get("mode") == "fixture":
                        self.reply(403, {"error": "Fixture execution is test-only"})
                    else:
                        self.reply(202, operator.start(body))
                elif direct is not None and self.path.startswith("/api/direct/"):
                    action = self.path.rsplit("/", 1)[1]
                    if action == "connect" and set(body) == {"api_key"}:
                        snapshot = connect_n8n(direct, body["api_key"])
                        self.reply(200, snapshot)
                    elif action == "disconnect" and body == {}:
                        direct.disconnect()
                        clear_n8n_key()
                        self.reply(200, direct.snapshot())
                    elif action == "install":
                        self.reply(201, direct.install(body))
                    elif action == "safety-label-review-case":
                        from integrations.n8n.connectors import monitoring_safety_review
                        try:
                            self.reply(200, monitoring_safety_review.submit(body))
                        except Exception:
                            self.reply(400, {"error": "Safety verdict not saved; check case identity and existing encrypted record."})
                    elif action == "human-review-case":
                        from integrations.n8n.connectors import monitoring_human_review
                        try:
                            self.reply(200, monitoring_human_review.submit(body))
                        except Exception:
                            self.reply(400, {"error": "Review not saved; check case identity, completeness and existing encrypted record."})
                    elif action == "alert-action":
                        self.reply(200, direct.update_alert(body))
                    elif action == "budget-settings":
                        from integrations.n8n.connectors import monitoring_budget
                        self.reply(200, monitoring_budget.settings(body))
                    elif action == "budget-quote":
                        from integrations.n8n.connectors import monitoring_budget
                        # Quote is read-only and cannot authorize/dispatch a run.
                        plan = preview_plan({**body, "authorized": True}, allow_live=direct.allow_live)
                        self.reply(200, monitoring_budget.quote(plan))
                    elif action == "launch":
                        if isinstance(body, dict) and isinstance(body.get("plan"), dict) and body["plan"].get("mode") in {"live", "deepseek-pilot", "deepseek-full"}:
                            from integrations.n8n.connectors import monitoring_budget
                            preview = preview_plan(body["plan"], allow_live=direct.allow_live)
                            quote = monitoring_budget.quote(preview)
                            if not quote["allowed"]:
                                self.reply(400, {"error": quote["reason"]})
                                return
                        self.reply(202, direct.launch(body))
                    elif action == "refresh" and body == {}:
                        direct.inventory_at = 0; direct.sync(); self.reply(200, direct.snapshot())
                    else:
                        self.reply(400, {"error": "Invalid direct action"})
                else:
                    self.reply(403, {"error": "Isolated execution disabled in direct mode"})
            except (ValueError, KeyError, TypeError, OSError) as exc:
                message = str(exc)
                allowed = {"n8n connection unavailable", "invalid API key", "invalid n8n response",
                           "Could not protect the n8n API key on this Windows account.",
                           "connection stale", "connect to n8n first", "managed workflow already registered",
                           "existing managed workflow found; do not overwrite or duplicate",
                           "only unchanged published managed workflows can be launched",
                           "managed execution already active or inventory incomplete",
                           "previous dispatch not yet correlated",
                           "Browser evaluation blocked by retained or unavailable lease; review original execution. Do not retry.",
                           "TextGenHub session lock present or session state unavailable; review local browser state. Do not retry.",
                           "alert not discovered", "alert evidence changed", "alert already acknowledged",
                           "alert must be acknowledged first", "invalid alert action", "previous execution is not confirmed terminal",
                           "Dispatch response uncertain; do not retry. Check actual executions."}
                safe = message if message in allowed or re.fullmatch(r"n8n API HTTP [0-9]{3}", message) else "Invalid plan, budget, authorization, or active run."
                self.reply(500 if message == "Could not protect the n8n API key on this Windows account." else 400,
                           {"error": safe})

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, required=True)
    parser.add_argument("--n8n-cli", type=Path, required=True)
    parser.add_argument("--allow-live", action="store_true")
    parser.add_argument("--direct", action="store_true")
    parser.add_argument("--n8n-port", type=int, default=5678)
    parser.add_argument("--event-log", type=Path)
    args = parser.parse_args()
    dist = args.dist.resolve()
    engine.require((dist / "index.html").is_file(), "Build the monitoring frontend first")
    engine.require(args.n8n_cli.is_file(), "n8n CLI file missing")
    operator = Operator(args.n8n_cli.resolve(), args.allow_live)
    direct = None
    if args.direct:
        from integrations.n8n.connectors import monitoring_direct
        direct = monitoring_direct.Monitor(args.n8n_port, args.allow_live, args.event_log)
        try:
            if restore_n8n_connection(direct):
                print("Saved n8n key loaded. Monitoring will retry unavailable connections automatically.", flush=True)
        except Exception:
            direct.error = "Cannot load saved n8n settings. Check the Windows account that saved them"
            print(direct.error, flush=True)
        direct.start_polling()
    with ThreadingHTTPServer((HOST, PORT), handler_for(operator, dist, direct)) as server:
        print("Private monitoring UI: " + ORIGIN + BASE, flush=True)
        print("Live host opt-in: " + str(args.allow_live), flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
