"""n8n adapter for the existing bounded synthetic memory experiment runner."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[3]
RUNNER = ROOT / "evals" / "memory_optimization.py"
RUN_ID = re.compile(r"n8n-memory-[0-9]{1,20}")
CONFIGS = ("memory-v2", "memory-v3", "memory-v4")


def validate(run_id, experiment):
    if not RUN_ID.fullmatch(run_id) or experiment not in CONFIGS:
        raise ValueError("invalid_memory_experiment")


def state_root():
    value = os.environ.get("PSYCHE_N8N_MEMORY_STATE")
    if not value:
        raise ValueError("PSYCHE_N8N_MEMORY_STATE must name a persistent directory")
    return Path(value).resolve()


def environment(root, run_id):
    return {**os.environ, "PSYCHE_MEMORY_EXPERIMENT_DIR": str(root / "runs" / run_id),
            "PSYCHE_MEMORY_HISTORY": str(root / "history.jsonl"),
            "PSYCHE_MEMORY_STOP": str(root / "STOP")}


def command(experiment, execute=False):
    return [sys.executable, str(RUNNER), "--experiment", experiment] + (["--execute"] if execute else [])


def prepare(root, run_id, experiment):
    validate(run_id, experiment)
    env = environment(root, run_id)
    if not (root / "history.jsonl").exists():
        env["PSYCHE_MEMORY_HISTORY"] = str(ROOT / "evals" / "experiments" / "memory-history.jsonl")
    completed = subprocess.run(command(experiment), env=env, capture_output=True, text=True,
                               timeout=60, check=True, cwd=ROOT)
    forecast = next(json.loads(line) for line in completed.stdout.splitlines()
                    if line.startswith("{") and json.loads(line).get("phase") == "forecast")
    return {"run_id": run_id, "experiment": experiment, "status": "prepared", "forecast": forecast}


def append_history(root, run_id, run_dir, status):
    usage = []
    for path in run_dir.glob("*/usage.jsonl"):
        usage.extend(json.loads(line) for line in path.read_text(encoding="utf-8").splitlines())
    entry = {"run_id": run_id, "recorded_at": datetime.now(timezone.utc).isoformat(),
             "status": status, "requests": len(usage), "actual_cost_usd": None,
             "estimated_cost_usd": sum(row["estimated_cost_usd"] or 0 for row in usage),
             "unpriced_requests": sum(row["estimated_cost_usd"] is None for row in usage)}
    with (root / "history.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(entry, sort_keys=True) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    return entry


def execute(root, run_id, experiment):
    validate(run_id, experiment)
    if os.environ.get("PSYCHE_N8N_LIVE") != "1":
        raise ValueError("live_host_opt_in_required")
    root.mkdir(parents=True, exist_ok=True)
    lock = root / "active"
    lock.mkdir()  # A stale lock requires inspection after an interrupted process.
    try:
        if (root / "STOP").exists():
            raise ValueError("memory_experiment_stopped")
        history = root / "history.jsonl"
        if not history.exists():
            history.write_text((ROOT / "evals" / "experiments" / "memory-history.jsonl").read_text(
                encoding="utf-8"), encoding="utf-8")
        run_dir = root / "runs" / run_id
        run_dir.mkdir(parents=True, exist_ok=False)
        status = "interrupted"
        try:
            with (run_dir / "events.jsonl").open("w", encoding="utf-8") as events:
                result = subprocess.run(command(experiment, True), env=environment(root, run_id),
                                        stdout=events, stderr=subprocess.DEVNULL, cwd=ROOT, timeout=10800)
            status = "completed" if result.returncode == 0 else "failed"
        finally:
            accounting = append_history(root, run_id, run_dir, status)
        if status != "completed":
            return {"run_id": run_id, "status": status, "accounting": accounting}
        report = json.loads((run_dir / "development" / "report.json").read_text(encoding="utf-8"))
        selection = json.loads((run_dir / "development-selection.json").read_text(encoding="utf-8"))
        return {"run_id": run_id, "status": status, "experiment": experiment,
                "metrics": report["metrics"], "failure_analysis": report["failure_analysis"],
                "selection": selection, "accounting": accounting}
    finally:
        lock.rmdir()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "execute"))
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--experiment", required=True)
    parser.add_argument("--authorized", action="store_true")
    args = parser.parse_args()
    if args.action == "execute" and not args.authorized:
        raise ValueError("explicit_live_authorization_required")
    root = state_root()
    result = (prepare(root, args.run_id, args.experiment) if args.action == "prepare"
              else execute(root, args.run_id, args.experiment))
    print(json.dumps(result, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
