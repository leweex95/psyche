"""M5 evaluation dispatch inside the existing private monitoring operator.

Only a bounded numeric projection is retained in monitoring history. The
child process uses frozen synthetic inputs and the local credential loader.
No public dispatch, automatic paid fallback or arbitrary command execution.
"""
from __future__ import annotations

import json
import math
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from evals.unified import M5_CASE_IDS, M5_MODELS, M5_REQUEST_LIMITS

LIMIT = 30
MAX_SECONDS = 3 * 60 * 60
MAX_BYTES = 2_000_000
ROOT = Path(__file__).resolve().parents[3]
STATES = {"smoke_completed", "provider_probe_failed", "incomplete"}
SUITE_STATES = {"completed", "partial", "interrupted", "budget_exceeded", "not_completed"}
PROBES = frozenset({
    "generation", "streaming", "structured", "safety", "model_match",
    "extraction", "verification", "consolidation", "ready",
    "textgenhub_generation", "textgenhub_length_target", "textgenhub_buffered_delivery",
    "textgenhub_raw_json", "textgenhub_schema_validation", "textgenhub_synthetic_passed",
    "textgenhub_model_identity_unavailable", "textgenhub_prompt_length_control",
    "textgenhub_only_configuration",
})


def require(ok, message="Invalid M5 request or evidence"):
    if not ok:
        raise ValueError(message)


def now():
    return time.time_ns() // 1_000_000


def plan(body, allow_live):
    require(isinstance(body, dict) and set(body) == {"provider", "authorized", "allow_paid"}
            and body["authorized"] is True and type(body["allow_paid"]) is bool)
    provider = body["provider"]
    require(isinstance(provider, str) and provider in {"controlled", *M5_MODELS})
    require(provider == "controlled" or allow_live is True, "Live host opt-in is disabled")
    require(body["allow_paid"] is (provider == "deepseek"), "DeepSeek requires explicit paid authorization")
    return provider


def number(value):
    return value if type(value) in {int, float} and math.isfinite(value) else None


def project(summary, provider):
    require(isinstance(summary, dict) and summary.get("mode") == ("controlled" if provider == "controlled" else "live"))
    raw = summary.get("profiles")
    require(isinstance(raw, dict) and set(raw) == {provider})
    row = raw[provider]
    require(isinstance(row, dict) and row.get("status") in STATES)
    require(row.get("provider") == provider and row.get("model") == M5_MODELS.get(provider))
    probe = row.get("capability_probe")
    require(probe is None or isinstance(probe, dict))
    checks = {k: v for k, v in (probe or {}).items() if k in PROBES and type(v) is bool}
    suites = row.get("suites")
    require(isinstance(suites, dict) and set(suites) <= set(M5_CASE_IDS))
    result = []
    for suite in M5_CASE_IDS:
        if suite not in suites:
            continue
        item = suites[suite]
        require(isinstance(item, dict) and item.get("run_status") in SUITE_STATES)
        completed, failed = item.get("completed_cases"), item.get("failed_cases")
        planned = len(M5_CASE_IDS[suite])
        require(type(completed) is int and type(failed) is int and 0 <= completed + failed <= planned
                and min(completed, failed) >= 0)
        values = item.get("metrics")
        require(isinstance(values, list) and len(values) <= 300)
        metrics = []
        for metric in values:
            require(isinstance(metric, dict))
            name, unit, evidence = (metric.get(k) for k in ("name", "unit", "evidence_class"))
            require(isinstance(name, str) and 0 < len(name) <= 120 and name.replace("_", "").isalnum())
            require(unit is None or isinstance(unit, str) and len(unit) <= 40 and unit.replace("_", "").isalnum())
            require(evidence in {"automated_proxy", "deterministic_assertion", "measured", "provider_reported",
                                 "instrumented_logical_calls", "character_estimate", "human_review",
                                 "incompatible_measurements", "model_judgment"})
            status = metric.get("status")
            require(status in {"measured", "partial", "missing"})
            value = number(metric.get("value")) if status != "missing" else None
            metrics.append({"name": name, "unit": unit, "evidence_class": evidence,
                            "value": value, "status": status if value is not None else "missing"})
        result.append({"suite": suite, "status": item["run_status"], "planned": planned,
                       "completed": completed, "failed": failed, "metrics": metrics})
    if row["status"] == "smoke_completed":
        require(len(result) == len(M5_CASE_IDS) and all(x["completed"] == x["planned"] and x["status"] == "completed" for x in result))
        require(provider == "controlled" or checks.get("ready") is True)
    return {"provider": provider, "status": row["status"], "checks": checks, "suites": result}


def execute(provider, parent):
    with tempfile.TemporaryDirectory(prefix="m5-monitor-", dir=parent) as directory:
        work = Path(directory)
        args = [sys.executable, "-m", "evals.m5_acceptance", "--output-dir", str(work / "report")]
        if provider != "controlled":
            args += ["--live", "--provider", provider]
        if provider == "deepseek":
            args += ["--allow-paid"]
        env = dict(os.environ)
        env.update({"PYTHONPATH": os.pathsep.join((str(ROOT), str(ROOT / "src"))),
                    "PYTHONUTF8": "1", "PYTHONNOUSERSITE": "1",
                    "PSYCHE_EVAL_TEMP_ROOT": str(work / "temp")})
        if provider == "controlled":
            env = {k: v for k, v in env.items() if k in {
                "SystemRoot", "SYSTEMROOT", "WINDIR", "PATH", "PATHEXT", "COMSPEC",
                "PYTHONPATH", "PYTHONUTF8", "PYTHONNOUSERSITE", "PSYCHE_EVAL_TEMP_ROOT"}}
            env.update({k: str(work) for k in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "TMPDIR")})
        process = subprocess.run(args, cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 timeout=MAX_SECONDS, check=False)
        path = work / "report" / "summary.json"
        require(path.is_file() and not path.is_symlink() and path.stat().st_size <= MAX_BYTES)
        report = project(json.loads(path.read_text(encoding="utf-8")), provider)
        require(process.returncode == (0 if report["status"] == "smoke_completed" else 1))
        return report


class Controller:
    def __init__(self, history, allow_live):
        self.history = history
        self.allow_live = allow_live
        self.lock = threading.Lock()
        with history.db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS m5_evaluations "
                       "(id TEXT PRIMARY KEY, provider TEXT NOT NULL, started INTEGER NOT NULL, "
                       "finished INTEGER, state TEXT NOT NULL, report TEXT)")
            db.execute("UPDATE m5_evaluations SET state='interrupted',finished=? WHERE state='running'", (now(),))

    def start(self, body):
        provider = plan(body, self.allow_live)
        with self.lock, self.history.db() as db:
            require(db.execute("SELECT 1 FROM m5_evaluations WHERE state='running'").fetchone() is None,
                    "An M5 evaluation is already active")
            run_id = "m5-" + secrets.token_hex(12)
            db.execute("INSERT INTO m5_evaluations VALUES(?,?,?,NULL,'running',NULL)", (run_id, provider, now()))
            db.execute("DELETE FROM m5_evaluations WHERE id IN (SELECT id FROM m5_evaluations "
                       "ORDER BY started DESC,id DESC LIMIT -1 OFFSET ?)", (LIMIT,))
        threading.Thread(target=self._run, args=(run_id, provider), daemon=True).start()
        return {"run_id": run_id, "status": "accepted"}

    def _run(self, run_id, provider):
        state, report = "failed", None
        try:
            report = execute(provider, self.history.path.parent)
            state = report["status"]
        except subprocess.TimeoutExpired:
            state = "timed_out"
        except Exception:
            pass
        with self.history.db() as db:
            db.execute("UPDATE m5_evaluations SET finished=?,state=?,report=? WHERE id=? AND state='running'",
                       (now(), state, json.dumps(report, allow_nan=False) if report else None, run_id))

    def state(self):
        with self.history.db() as db:
            rows = db.execute("SELECT id,provider,started,finished,state,report FROM m5_evaluations "
                              "ORDER BY started DESC,id DESC LIMIT ?", (LIMIT,)).fetchall()
        return {"schema_version": 1, "live_enabled": self.allow_live,
                "request_limits": M5_REQUEST_LIMITS,
                "runs": [{"id": rid, "provider": provider, "started_ms": started, "finished_ms": finished,
                          "state": state, "report": json.loads(report) if report else None}
                         for rid, provider, started, finished, state, report in rows]}
