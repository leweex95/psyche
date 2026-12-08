"""Bounded local execution of registered frozen controlled evaluation suites.

Only this adapter's own temporary output is read. The durable dashboard store
contains numeric evidence, never generated text, raw manifests or provider traces.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from evals.registry import ROOT, SUITES, FROZEN_DATASET_MANIFEST
from psyche.evaluation.runner import CONTRACT_VERSION, sha256_file

# Local embedding evaluation can download a model and requires separate acceptance.
SUPPORTED = frozenset({
    "conversation", "conversation-r1", "conversation-moves", "safety",
    "extraction-4vd", "extraction-4vr", "verification-r3", "consolidation",
    "longitudinal", "longitudinal-r4",
})
MAX_RUNS = 30
MAX_SECONDS = 300
MAX_ARTIFACT_BYTES = 16_000_000
RUN_ID = re.compile(r"eval-[0-9a-f]{24}")
IDENTIFIER = re.compile(r"[A-Za-z0-9_.-]{1,120}")
CASE_STATES = {"completed", "failed", "cancelled", "started"}
RESULT_STATES = {"completed", "partial", "interrupted", "budget_exceeded"}
METRIC_STATES = {"measured", "partial", "missing"}
EVIDENCE_CLASSES = {
    "automated_proxy", "deterministic_assertion", "measured", "provider_reported",
    "instrumented_logical_calls", "character_estimate", "human_review",
    "incompatible_measurements",
}


def require(condition, message="invalid controlled evaluation evidence"):
    if not condition:
        raise ValueError(message)


def timestamp():
    return time.time_ns() // 1_000_000


def read_artifact(path: Path):
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= MAX_ARTIFACT_BYTES)
    return json.loads(path.read_text(encoding="utf-8"))


def finite(value):
    return value if type(value) in {int, float} and math.isfinite(value) else None


def project_metrics(values):
    require(isinstance(values, list) and len(values) <= 300)
    result = []
    for item in values:
        require(isinstance(item, dict))
        name = item.get("name")
        require(isinstance(name, str) and IDENTIFIER.fullmatch(name))
        unit = item.get("unit")
        require(unit is None or isinstance(unit, str) and IDENTIFIER.fullmatch(unit))
        evidence = item.get("evidence_class")
        require(evidence in EVIDENCE_CLASSES)
        status = item.get("status")
        require(status in METRIC_STATES)
        value = finite(item.get("value"))
        if status == "missing":
            value = None
        result.append({
            "name": name, "value": value, "unit": unit, "evidence_class": evidence,
            "status": "missing" if value is None else status,
            "aggregation": item.get("aggregation") if item.get("aggregation") in {"mean", "sum", "weighted_ratio"} else None,
            "observations": finite(item.get("observations")),
            "expected_observations": finite(item.get("expected_observations")),
        })
    require(len({item["name"] for item in result}) == len(result))
    return result


def project_result(suite: str, manifest: dict, result: dict):
    require(suite in SUPPORTED)
    require(manifest.get("suite") == suite and manifest.get("provider") == "controlled")
    require(manifest.get("contract_version") == CONTRACT_VERSION == result.get("contract_version"))
    require(manifest.get("metric_contract_version") == CONTRACT_VERSION)
    require(manifest.get("evaluator_version") == SUITES[suite]["evaluator_version"])
    runtime = manifest.get("runtime_configuration")
    require(isinstance(runtime, dict) and runtime.get("execution_mode") == "controlled"
            and runtime.get("cloud_processing_allowed") is False)
    frozen = read_artifact(FROZEN_DATASET_MANIFEST)
    require(frozen.get("synthetic_only") is True)
    dataset_hash = frozen["datasets"][suite]["sha256"]
    require(manifest.get("dataset_sha256") == dataset_hash == sha256_file(SUITES[suite]["dataset"]))
    ids = manifest.get("case_ids")
    require(isinstance(ids, list) and 0 < len(ids) <= 100 and all(isinstance(x, str) for x in ids))
    require(len(set(ids)) == len(ids) == manifest.get("case_count"))
    require(result.get("run_status") in RESULT_STATES)
    raw_cases = result.get("case_results")
    require(isinstance(raw_cases, list) and len(raw_cases) <= len(ids))
    by_id = {}
    for case in raw_cases:
        require(isinstance(case, dict) and case.get("case_id") in ids
                and case["case_id"] not in by_id and case.get("status") in CASE_STATES)
        by_id[case["case_id"]] = case
    cases = []
    for index, case_id in enumerate(ids, 1):
        case = by_id.get(case_id)
        cases.append({
            "index": index,
            "status": case["status"] if case else "unobserved",
            "duration_ms": finite(case.get("duration_ms")) if case else None,
            "metrics": project_metrics(case.get("metrics", [])) if case else [],
        })
    counts = {state: sum(case["status"] == state for case in cases)
              for state in (*sorted(CASE_STATES), "unobserved")}
    require(all(result.get(key + "_cases") == counts[key] for key in ("completed", "failed", "cancelled", "started")))
    require(result["run_status"] != "completed" or counts["completed"] == len(ids))
    # Exact workload and configuration compatibility; the raw provenance never crosses the API.
    keys = ("suite", "dataset_sha256", "case_ids_sha256", "metric_contract_version",
            "evaluator_version", "provider", "requested_model", "prompt_bundle_sha256",
            "generation_parameters", "runtime_configuration", "seed")
    fingerprint = hashlib.sha256(json.dumps({key: manifest.get(key) for key in keys},
                                          sort_keys=True, allow_nan=False).encode()).hexdigest()
    budget = manifest.get("budget") or {}
    estimate = manifest.get("pre_execution_estimate") or {}
    return {
        "schema_version": 1, "suite": suite, "data_kind": "controlled_evaluation",
        "run_status": result["run_status"], "compatibility_key": fingerprint,
        "dataset_sha256": dataset_hash, "evaluator_version": SUITES[suite]["evaluator_version"],
        "case_count": len(ids), "counts": counts, "cases": cases,
        "metrics": project_metrics(result.get("aggregate_metrics", [])),
        "budget": {key: finite(budget.get(key)) for key in
                   ("max_cases", "max_requests", "max_estimated_tokens", "max_cost_usd")},
        "estimate": {key: finite(estimate.get(key)) for key in
                     ("cases", "logical_requests", "estimated_total_tokens", "estimated_cost_usd")},
    }


def command(suite: str, work: Path):
    require(suite in SUPPORTED, "unsupported controlled suite")
    # Do not inherit provider credentials, local settings, browser configuration or user data paths.
    env = {key: os.environ[key] for key in ("SystemRoot", "SYSTEMROOT", "WINDIR", "PATH", "PATHEXT", "COMSPEC")
           if key in os.environ}
    env.update({
        "PYTHONPATH": os.pathsep.join((str(ROOT), str(ROOT / "src"))),
        "PYTHONUTF8": "1", "PYTHONNOUSERSITE": "1",
        "HOME": str(work), "USERPROFILE": str(work), "APPDATA": str(work), "LOCALAPPDATA": str(work),
        "TMP": str(work), "TEMP": str(work), "TMPDIR": str(work),
        "DATA_DIR": str(work / "data"), "PSYCHE_EVAL_TEMP_ROOT": str(work / "temp"),
        "PSYCHE_EVAL_LIVE": "0", "PSYCHE_N8N_LIVE": "0",
        "PSYCHE_CLOUD_PROCESSING_ALLOWED": "false", "PSYCHE_RETRIEVAL_SEMANTIC_ENABLED": "false",
        "PSYCHE_SAFETY_ENABLED": "true", "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
    })
    return [sys.executable, "-m", "evals.unified", "--suite", suite, "--provider", "controlled",
            "--run-dir", str(work / "output"), "--max-cases", "100", "--max-requests", "5000",
            "--max-estimated-tokens", "20000000", "--max-cost-usd", "0"], env


def execute(suite: str, parent: Path):
    with tempfile.TemporaryDirectory(prefix="controlled-", dir=parent) as directory:
        work = Path(directory)
        (work / "temp").mkdir()
        args, env = command(suite, work)
        process = subprocess.run(args, cwd=work, env=env, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 timeout=MAX_SECONDS, check=False)
        manifest = read_artifact(work / "output" / "manifest.json")
        result = read_artifact(work / "output" / "results.json")
        report = project_result(suite, manifest, result)
        require(process.returncode == 0 if report["run_status"] == "completed" else process.returncode == 1)
        return report


class Controller:
    """One bounded run at a time; store only validated projections in the private SQLite database."""

    def __init__(self, history):
        self.history = history
        self.lock = threading.Lock()
        with history.db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS controlled_evaluations "
                       "(id TEXT PRIMARY KEY, suite TEXT NOT NULL, started INTEGER NOT NULL, "
                       "finished INTEGER, state TEXT NOT NULL, report TEXT)")
            db.execute("UPDATE controlled_evaluations SET state='interrupted', finished=? "
                       "WHERE state='running'", (timestamp(),))

    def start(self, body):
        require(isinstance(body, dict) and set(body) == {"suite", "mode", "authorized"}
                and body.get("authorized") is True and body.get("mode") == "controlled"
                and isinstance(body.get("suite"), str) and body["suite"] in SUPPORTED,
                "explicit controlled evaluation authorization required")
        suite = body["suite"]
        with self.lock:
            with self.history.db() as db:
                require(db.execute("SELECT 1 FROM controlled_evaluations WHERE state='running'").fetchone() is None,
                        "controlled evaluation already running")
                run_id = "eval-" + secrets.token_hex(12)
                db.execute("INSERT INTO controlled_evaluations VALUES(?,?,?,NULL,'running',NULL)",
                           (run_id, suite, timestamp()))
                db.execute("DELETE FROM controlled_evaluations WHERE id IN (SELECT id FROM controlled_evaluations "
                           "ORDER BY started DESC,id DESC LIMIT -1 OFFSET ?)", (MAX_RUNS,))
            worker = threading.Thread(target=self._run, args=(run_id, suite), daemon=True)
            worker.start()
        return {"run_id": run_id, "status": "accepted"}

    def _run(self, run_id, suite):
        report = None
        state = "failed"
        try:
            report = execute(suite, self.history.path.parent)
            state = report["run_status"]
        except subprocess.TimeoutExpired:
            state = "timed_out"
        except Exception:
            pass  # Content, paths, provider exceptions and stdout are not exported.
        with self.history.db() as db:
            db.execute("UPDATE controlled_evaluations SET finished=?,state=?,report=? WHERE id=? AND state='running'",
                       (timestamp(), state, json.dumps(report, allow_nan=False) if report else None, run_id))

    def list(self):
        with self.history.db() as db:
            rows = db.execute("SELECT id,suite,started,finished,state,report IS NOT NULL "
                              "FROM controlled_evaluations ORDER BY started DESC,id DESC LIMIT ?", (MAX_RUNS,)).fetchall()
        return {"schema_version": 1, "history_limit": MAX_RUNS, "runs": [
            {"id": eid, "suite": suite, "started_ms": started, "finished_ms": finished,
             "state": state, "output_available": bool(available), "data_kind": "controlled_evaluation"}
            for eid, suite, started, finished, state, available in rows]}

    def inspect(self, run_id):
        require(isinstance(run_id, str) and RUN_ID.fullmatch(run_id))
        with self.history.db() as db:
            row = db.execute("SELECT report FROM controlled_evaluations WHERE id=?", (run_id,)).fetchone()
        require(row is not None, "unknown controlled evaluation")
        return {"schema_version": 1, "id": run_id, "report": json.loads(row[0]) if row[0] else None}
