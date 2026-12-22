"""Native local retrieval benchmark: real cached model, frozen workload, no LLM."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
RUNS = ROOT / "evals/results/n8n-retrieval"
MODEL_PATH = ROOT / "evals/results/n8n-retrieval-model"
RUN_ID = re.compile(r"n8n-retrieval-[0-9]{1,20}-[0-9]{13}")
METRICS = {
    "retrieval_recall_at_1": ("ratio", "automated_proxy"),
    "retrieval_recall_at_5": ("ratio", "automated_proxy"),
    "retrieval_precision_at_5": ("ratio", "automated_proxy"),
    "retrieval_mrr": ("ratio", "automated_proxy"),
    "retrieval_ndcg_at_5": ("ratio", "automated_proxy"),
    "retrieval_distractor_surfaced": ("items", "automated_proxy"),
    "retrieval_query_latency_ms": ("ms", "measured"),
    "retrieval_local_embedding_dimension": ("dimensions", "deterministic_assertion"),
    "retrieval_provider_request_count": ("requests", "instrumented_logical_calls"),
    "retrieval_semantic_review": ("cases", "human_review"),
}
STATES = {"completed", "failed", "cancelled", "started"}


def require(ok, message="invalid retrieval evidence"):
    if not ok:
        raise ValueError(message)


def run_path(run_id):
    require(isinstance(run_id, str) and RUN_ID.fullmatch(run_id))
    require(RUNS.resolve().is_relative_to(ROOT.resolve()) and not RUNS.is_symlink())
    path = RUNS / run_id
    require(not path.is_symlink() and path.resolve().parent == RUNS.resolve())
    return path


def read(path):
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= 8_000_000)
    require(path.resolve().parent == path.parent.resolve())
    value = json.loads(path.read_text(encoding="utf-8"))
    require(isinstance(value, dict))
    return value


def model_digest():
    path = MODEL_PATH
    require(path.is_dir() and not path.is_symlink() and path.resolve().is_relative_to(ROOT.resolve()),
            "offline embedding model not provisioned")
    # Dedicated model directory only. Reject symlinks and bound the read.
    files = sorted(path.rglob("*"))
    require(0 < len(files) <= 128 and all(not p.is_symlink() and p.resolve().is_relative_to(path.resolve()) for p in files))
    digest = hashlib.sha256()
    total = 0
    for file in files:
        if not file.is_file():
            require(file.is_dir())
            continue
        size = file.stat().st_size
        total += size
        require(total <= 2_000_000_000)
        digest.update(file.relative_to(path).as_posix().encode() + b"\0" + str(size).encode() + b"\0")
        with file.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1_048_576), b""):
                digest.update(chunk)
    require(total > 0 and any(p.suffix == ".onnx" for p in files))
    return digest.hexdigest()


def number(value):
    require(value is None or type(value) in {int, float} and math.isfinite(value) and value >= 0)
    return value


def metrics(values):
    require(isinstance(values, list) and len(values) <= len(METRICS))
    result, seen = [], set()
    for item in values:
        name = item["name"]
        require(name in METRICS and name not in seen and (item["unit"], item["evidence_class"]) == METRICS[name])
        seen.add(name)
        state, value = item["status"], number(item["value"])
        require(state in {"measured", "partial", "missing"} and (state == "missing") == (value is None))
        require(item["unit"] != "ratio" or value is None or value <= 1)
        require(name != "retrieval_provider_request_count" or value == 0)
        require(name != "retrieval_semantic_review" or value is None)
        require(item["aggregation"] in {"mean", "sum", "weighted_ratio"})
        result.append({k: item[k] for k in ("name", "unit", "evidence_class", "status", "value", "aggregation")})
    return result


def project(run_id, *, terminal=False):
    from evals.registry import SUITES, load_dataset
    from psyche.evaluation.runner import CONTRACT_VERSION, sha256_file, sha256_json
    from psyche.memory.embeddings import FastEmbedLocalProvider

    path = run_path(run_id)
    manifest, result, identity = (read(path / name) for name in ("manifest.json", "results.json", "identity.json"))
    suite = SUITES["retrieval-local"]
    ids = [c["id"] for c in load_dataset(suite["dataset"], "retrieval-local")]
    scope = identity.get("verification_scope", "full")
    require(scope in {"full", "reduced"})
    if scope == "reduced":
        ids = ids[:3]
    require(identity.get("run_id") == run_id and isinstance(identity.get("model_sha256"), str)
            and re.fullmatch(r"[a-f0-9]{64}", identity["model_sha256"]))
    require(manifest["suite"] == "retrieval-local" and manifest["provider"] == "controlled"
            and manifest["contract_version"] == result["contract_version"] == CONTRACT_VERSION
            and manifest["evaluator_version"] == suite["evaluator_version"]
            and manifest["dataset_sha256"] == sha256_file(suite["dataset"])
            and manifest["case_ids"] == ids and manifest["case_ids_sha256"] == sha256_json(ids)
            and manifest["case_count"] == len(ids) == (3 if scope == "reduced" else 30))
    config = manifest["runtime_configuration"]
    require(config["embedding_provider"] == "fastembed" and config["embedding_model"] == FastEmbedLocalProvider.DEFAULT_MODEL
            and config["cloud_processing_allowed"] is False)
    require(result["request_ledger"]["observed_logical_requests"] == 0)
    state = result["run_status"]
    require(state in {"running", "completed", "partial", "interrupted", "budget_exceeded"}
            and (not terminal or state != "running"))
    raw = result["case_results"]
    require(isinstance(raw, list) and len(raw) <= len(ids))
    by_id = {}
    for case in raw:
        require(case["case_id"] in ids and case["case_id"] not in by_id and case["status"] in STATES)
        by_id[case["case_id"]] = case
    rows = []
    for index, cid in enumerate(ids):
        case = by_id.get(cid)
        rows.append({"index": index, "status": case["status"] if case else "unobserved",
                     "duration_ms": number(case.get("duration_ms")) if case else None,
                     "metrics": metrics(case["metrics"]) if case else []})
    counts = {key: sum(r["status"] == key for r in rows) for key in (*sorted(STATES), "unobserved")}
    require(all(result[key + "_cases"] == counts[key] for key in STATES))
    if terminal and state == "completed":
        require(counts["completed"] == len(ids))
    if not terminal and state == "completed" and counts["completed"] < len(ids):
        state = "running"
    # Only clean, identified source snapshots can participate in comparisons.
    commit = manifest.get("repository_commit")
    compatibility = None
    if manifest.get("repository_dirty") is False and isinstance(commit, str) and re.fullmatch(r"[a-f0-9]{40,64}", commit):
        compatibility = sha256_json({
            **({"verification_scope": "reduced"} if scope == "reduced" else {}),
            "commit": commit, "dataset": manifest["dataset_sha256"], "model": identity["model_sha256"],
            "evaluator": manifest["evaluator_version"], "prompt": manifest["prompt_bundle_sha256"],
            "metric_contract": manifest["metric_contract_version"], "runtime": config,
            "dependencies": identity.get("dependencies"),
        })
    return {"schema_version": 1, "workflow_id": "retrieval-local", "run_id": run_id,
            **({"verification_scope": "reduced", "full_case_count": 30} if scope == "reduced" else {}),
            "compatibility_key": compatibility,
            "mode": "offline_evaluation", "execution_status": state,
            "decision": "inconclusive" if state != "completed" else "measured",
            "dataset_sha256": manifest["dataset_sha256"], "model": FastEmbedLocalProvider.DEFAULT_MODEL,
            "model_sha256": identity["model_sha256"], "evaluator_version": manifest["evaluator_version"],
            "case_count": len(ids), "counts": counts, "cases": rows,
            "metrics": metrics(result["aggregate_metrics"]), "provider_calls": 0,
            "actual_cost_usd": None}


# Fixed child entrypoint. Local-files-only model loading plus Python-level
# socket audit denial (defense in depth, not an OS sandbox).
CHILD = """
import runpy, sys
def deny_network(event, args):
    if event in {'socket.connect', 'socket.getaddrinfo', 'socket.gethostbyname', 'socket.gethostbyaddr', 'socket.sendto'}:
        raise RuntimeError('offline network denied')
sys.addaudithook(deny_network)
runpy.run_module('evals.unified', run_name='__main__')
"""


def execute(run_id, scope="full"):
    from integrations.n8n.connectors.provider_benchmark import atomic_json
    path = run_path(run_id)
    digest = model_digest()
    path.mkdir(parents=True, exist_ok=False)
    from importlib.metadata import version
    dependencies = {name: version(name) for name in ("fastembed", "onnxruntime", "numpy")}
    require(scope in {"full", "reduced"})
    atomic_json(path / "identity.json", {"run_id": run_id, "model_sha256": digest, "dependencies": dependencies,
                                         **({"verification_scope": "reduced"} if scope == "reduced" else {})})
    with tempfile.TemporaryDirectory(prefix="psyche-retrieval-") as directory:
        work = Path(directory)
        env = {key: os.environ[key] for key in ("SystemRoot", "SYSTEMROOT", "WINDIR", "PATH", "PATHEXT", "COMSPEC")
               if key in os.environ}
        env.update({"PYTHONPATH": os.pathsep.join((str(ROOT), str(ROOT / "src"))),
                    "PYTHONNOUSERSITE": "1", "PYTHONUTF8": "1", "HOME": str(work), "USERPROFILE": str(work),
                    "APPDATA": str(work), "LOCALAPPDATA": str(work), "TEMP": str(work), "TMP": str(work),
                    "TMPDIR": str(work), "PSYCHE_EVAL_TEMP_ROOT": str(work / "data"),
                    "PSYCHE_EVAL_LIVE": "0", "PSYCHE_N8N_LIVE": "0",
                    "PSYCHE_CLOUD_PROCESSING_ALLOWED": "false", "HF_HUB_OFFLINE": "1",
                    "TRANSFORMERS_OFFLINE": "1", "PSYCHE_EVALUATION_LOCAL_MODEL": str(MODEL_PATH),
                    "PSYCHE_EVALUATION_EMBEDDING_CACHE": str(work / "cache")})
        process = subprocess.run([sys.executable, "-c", CHILD, "--suite", "retrieval-local",
                                  "--provider", "controlled", "--run-dir", str(path),
                                  "--max-cases", "3" if scope == "reduced" else "30", *(["--retrieval-sample"] if scope == "reduced" else []), "--max-requests", "0",
                                  "--max-estimated-tokens", "0", "--max-cost-usd", "0"],
                                 env=env, cwd=work, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, timeout=600, check=False)
    require(model_digest() == digest, "embedding model changed during run")
    report = project(run_id, terminal=True)
    require(process.returncode == (0 if report["execution_status"] == "completed" else 1))
    atomic_json(path / "report.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--scope", choices=("full", "reduced"), default="full")
    args = parser.parse_args()
    try:
        print(json.dumps(execute(args.run_id, args.scope), allow_nan=False))
        return 0
    except Exception:
        print('{"error":"local_retrieval_unavailable_or_failed"}')
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
