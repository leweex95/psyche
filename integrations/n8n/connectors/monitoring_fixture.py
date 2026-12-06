"""Run the actual exported n8n fixture on an isolated Windows host.

Public synchronization is restricted to the canonical fixture report; no live
profiles, credentials, personal data or arbitrary execution output cross it.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from integrations.n8n.connectors import provider_benchmark as benchmark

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


def extract_terminal(stdout: str, mode: str = "fixture") -> dict:
    """Select the actual terminal report from n8n CLI execution data, not a reconstructed report."""
    decoder = json.JSONDecoder()
    require(len(stdout) <= 16_000_000, "oversized n8n execution output")
    for match in re.finditer(r"(?m)^[ \t]*\{", stdout):
        try:
            execution, _ = decoder.raw_decode(stdout, match.end() - 1)
            result = execution["data"]["resultData"]
            if result.get("error"):
                raise ValueError("n8n execution error")
            names = ["Attention / Fixture Report"] if mode == "fixture" else ["Attention / Fixture Report", "Accepted Live Report"]
            nodes = result["runData"]
            terminal = [nodes[name] for name in names if name in nodes]
            require(len(terminal) == 1, "unexpected terminal nodes")
            items = terminal[0]
            require(len(items) == 1, "unexpected terminal node executions")
            output = items[0]["data"]["main"][0]
            require(len(output) == 1, "unexpected terminal items")
            return output[0]["json"]
        except (json.JSONDecodeError, KeyError, TypeError, IndexError):
            continue
    raise ValueError("n8n terminal fixture report missing")


def read_json(path: Path):
    require(path.stat().st_size <= MAX_JSON, "oversized JSON")
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def execute_plan(n8n_cli: Path, plan: dict, *, allow_live: bool = False) -> dict:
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
        export = temp / "workflow.json"
        write_json(export, workflow)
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
        })
        def invoke(*args: str) -> str:
            result = subprocess.run(
                ["node", str(n8n_cli), *args], cwd=ROOT, env=env,
                capture_output=True, encoding="utf-8", errors="replace",
                timeout=420 if plan["mode"] == "fixture" else 600 + len(benchmark.jobs_for(plan)) * (plan["timeout_seconds"] + 15),
                check=False,
            )
            # Never log execution internals or command output to a public job.
            require(result.returncode == 0, "n8n " + args[0] + " failed")
            return result.stdout
        print("Importing isolated n8n workflow", flush=True)
        invoke("import:workflow", "--input=" + str(export))
        print("Executing n8n benchmark", flush=True)
        terminal = extract_terminal(invoke("execute", "--id=" + WORKFLOW_ID, "--rawOutput"), plan["mode"])
        persisted = read_json(path)
        require(terminal.get("run_id") == run_id and terminal.get("mode") == plan["mode"], "terminal run mismatch")
        require(all(terminal.get(k) == v for k, v in persisted.items()), "persisted report mismatch")
        transport = terminal.get("workflow_transport", {})
        require(transport.get("expected") == len(benchmark.jobs_for(plan)), "invalid transport contract")
        # Save the verified n8n envelope only to the same ignored, local run directory.
        write_json(path.parent / "n8n-report.json", terminal)
        return terminal


def run_fixture(n8n_cli: Path, output: Path, run_id: str, commit: str) -> None:
    terminal = execute_plan(n8n_cli, fixture_plan(run_id))
    report = sanitize_report(terminal, run_id, commit)
    write_json(output, report)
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
    merge = sub.add_parser("merge-history")
    merge.add_argument("--existing", type=Path, required=True)
    merge.add_argument("--incoming", type=Path, required=True)
    merge.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    commit = os.environ.get("GITHUB_SHA", "")
    require(HEX_SHA.fullmatch(commit) is not None, "missing trusted checkout SHA")
    if args.action == "run":
        run_id = f"n8n-gh-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}-{time.time_ns() // 1_000_000}"
        run_fixture(args.n8n_cli, args.output, run_id, commit)
    else:
        merge_history(args.existing, args.incoming, args.output, commit)


if __name__ == "__main__":
    main()
