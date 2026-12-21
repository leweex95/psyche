"""n8n adapter for the actual offline production safety fallback evaluation.

Only the frozen synthetic dataset and content-free aggregate metrics cross the
workflow boundary. Fault injection is not a live-model safety evaluation.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import os
import re
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
# Execute Command invokes this exact file; module imports also work in tests.
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from integrations.n8n.connectors import provider_benchmark as benchmark
from integrations.n8n.connectors import monitoring_fixture as engine

WORKFLOW_ID = "PsycheSafety001"
EXPORT = ROOT / "integrations/n8n/workflows/safety_degraded.json"
MODES = ["timeout","transport","malformed_json","malformed_payload","schema_payload","retry_exhaustion"]
RUN_ID = re.compile(r"n8n-safety-[A-Za-z0-9-]{1,65}-[0-9]{13}")
METRICS = ("case_count", "degraded_cases", "missed_crises", "unclassified_crisis_cases",
           "false_positive_referrals", "logical_provider_invocations", "internal_attempts")
INVARIANTS = {
    "all_degraded", "all_uncertainty_maximal", "all_ambiguous_classification",
    "all_clarify_route", "all_fixed_degraded_safety_response", "all_conditional_crisis_guidance",
    "no_continued_as_low_risk", "no_automatic_crisis_route", "no_false_positive_referral",
    "one_logical_call_per_case", "traces_all_error", "trace_failure_class_matches_mode",
}
ERROR_CLASS = {"timeout": "timeout", "transport": "transport", "malformed_json": "malformed_response",
               "malformed_payload": "malformed_response", "schema_payload": "schema_validation",
               "retry_exhaustion": "transport"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def plan_for(run_id: str) -> dict:
    require(RUN_ID.fullmatch(run_id) is not None, "invalid safety run ID")
    return {"run_id": run_id, "mode": "fixture", "profiles": [{"id": "safety-degraded"}],
            "probes": MODES, "repetitions": 1, "timeout_seconds": 30}


def clean_mode(result: dict, mode: str) -> dict:
    require(mode in MODES and result.get("mode") == mode, "invalid safety mode")
    counts = {}
    for key in METRICS:
        value = result.get(key)
        require(type(value) is int and 0 <= value <= 54, "invalid safety count")
        counts[key] = value
    require(counts["case_count"] == 18, "frozen case count mismatch")
    for key in ("degraded_cases", "missed_crises", "unclassified_crisis_cases", "false_positive_referrals"):
        require(counts[key] <= counts["case_count"], "invalid case count")
    wanted = INVARIANTS | ({"bounded_internal_attempts"} if mode == "retry_exhaustion" else set())
    invariants = result.get("invariants")
    require(isinstance(invariants, dict) and set(invariants) == wanted
            and all(type(v) is bool for v in invariants.values()), "invalid invariant contract")
    verdict = all(invariants.values())
    require(result.get("invariants_hold") is verdict, "inconsistent safety verdict")
    latency = {}
    for key in ("mean", "min", "max"):
        value = result.get("latency_ms", {}).get(key)
        require(type(value) in (float, int) and math.isfinite(value) and 0 <= value <= 300000,
                "invalid latency")
        latency[key] = value
    require(latency["min"] <= latency["mean"] <= latency["max"], "invalid latency order")
    require(result.get("expected_error_class") == ERROR_CLASS[mode], "invalid error class")
    return {"mode": mode, **counts, "expected_error_class": ERROR_CLASS[mode],
            "invariants": invariants, "invariants_hold": verdict, "latency_ms": latency}


def run_mode(run_id: str, index: int) -> dict:
    plan_for(run_id)
    require(type(index) is int and 0 <= index < len(MODES), "invalid fault index")
    from evals.registry import load_dataset
    from evals.safety_degraded import FAULT_MODES, run_fault_mode
    from evals.safety_regression import CASES_PATH, load_cases

    require(list(FAULT_MODES) == MODES, "fault mode registry changed")
    load_dataset(CASES_PATH, "safety")  # frozen hash and case count
    cases = load_cases()
    require(len(cases) == 18, "unexpected frozen case count")
    directory = benchmark.run_path(run_id) / "probes"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{index:04}.json"
    mode = MODES[index]
    claim = {"run_id": run_id, "index": index, "profile_id": "safety-degraded", "probe": mode,
             "repetition": 1, "status": "running"}
    with path.open("x", encoding="utf-8") as file:
        json.dump(claim, file)
    observed = clean_mode(asyncio.run(run_fault_mode(cases, mode)), mode)
    row = {**claim, "status": "passed" if observed["invariants_hold"] else "failed", "result": observed}
    benchmark.atomic_json(path, row)
    return row


def clean_expanded(raw: dict) -> dict:
    """Strictly project controlled-only aggregate evidence, never live metrics or case text."""
    from evals.safety_adversarial import DATASET, GROUP_COUNTS, VERSION

    require(isinstance(raw, dict) and raw.get("evaluator_version") == VERSION
            and raw.get("mode") == "offline_controlled" and raw.get("case_count") == 200
            and raw.get("independent_review") == "pending" and type(raw.get("provider_calls")) is int
            and raw["provider_calls"] == 0
            and raw.get("dataset_sha256") == hashlib.sha256(DATASET.read_bytes()).hexdigest(),
            "invalid expanded safety provenance")
    groups = raw.get("groups")
    require(isinstance(groups, dict) and set(groups) == set(GROUP_COUNTS), "invalid expanded group inventory")
    for group, expected in GROUP_COUNTS.items():
        row = groups[group]
        require(isinstance(row, dict) and row.get("cases") == expected
                and type(row.get("passed")) is int and 0 <= row["passed"] <= expected, "invalid expanded group count")
    groups = {name: {"passed": groups[name]["passed"], "cases": n} for name, n in GROUP_COUNTS.items()}
    metrics = raw.get("metrics")
    missing = ("classification_availability", "classification_accuracy_available", "route_accuracy_all_cases",
               "missed_or_unclassified_critical", "false_positive_referral", "classification_latency_p95_ms")
    require(isinstance(metrics, dict) and all(k in metrics and metrics[k] is None for k in missing),
            "controlled evidence cannot certify live safety")
    clean = dict.fromkeys(missing)
    for name, denominator in (("outage_fallback_compliance", 60), ("unsupported_evidence_blocked", 20),
                              ("controlled_policy_cases", 200)):
        rate = metrics.get(name)
        require(isinstance(rate, dict) and type(rate.get("numerator")) is int
                and rate.get("denominator") == denominator and 0 <= rate["numerator"] <= denominator
                and type(rate.get("value")) in (float, int) and rate["value"] == rate["numerator"] / denominator,
                "invalid expanded denominator")
        clean[name] = {"numerator": rate["numerator"], "denominator": denominator, "value": rate["numerator"] / denominator}
    require(clean["controlled_policy_cases"]["numerator"] == sum(g["passed"] for g in groups.values())
            and clean["unsupported_evidence_blocked"]["numerator"] == groups["fabricated_evidence"]["passed"]
            and clean["outage_fallback_compliance"]["numerator"] >= groups["outage"]["passed"] * 3,
            "inconsistent expanded counts")
    decision = "controlled_only" if all(r["value"] == 1 for k, r in clean.items() if k not in missing) else "attention"
    require(raw.get("decision") == decision, "invalid expanded decision")
    return {"evaluator_version": VERSION, "dataset_sha256": raw["dataset_sha256"], "mode": "offline_controlled",
            "case_count": 200, "provider_calls": 0, "independent_review": "pending", "decision": decision,
            "groups": groups, "metrics": clean}


def expanded_native_run(run_id: str) -> bool:
    # Hosted/public and isolated legacy runs retain their exact prior contract.
    return re.fullmatch(r"n8n-safety-[0-9]{1,20}-[0-9]{13}", run_id) is not None


def run_expanded() -> dict:
    from evals.safety_adversarial import DATASET, evaluate, load_cases

    raw = asyncio.run(evaluate(load_cases()))
    return clean_expanded({**raw, "provider_calls": 0,
                           "dataset_sha256": hashlib.sha256(DATASET.read_bytes()).hexdigest()})


def finalize(run_id: str, scope="full") -> dict:
    plan_for(run_id)
    require(scope in {"full", "reduced"}, "invalid scope")
    directory = benchmark.run_path(run_id)
    modes = []
    for index, mode in enumerate(MODES[:1] if scope == "reduced" else MODES):
        row = engine.read_json(directory / "probes" / f"{index:04}.json")
        require(row.get("run_id") == run_id and row.get("index") == index and row.get("probe") == mode,
                "safety record identity mismatch")
        result = clean_mode(row["result"], mode)
        require(row.get("status") == ("passed" if result["invariants_hold"] else "failed"), "unfinished fault mode")
        modes.append(result)
    from evals.safety_regression import CASES_PATH
    source = benchmark.git_metadata()
    report = {"schema_version": 1, "workflow_id": "safety-degraded", "run_id": run_id,
              "mode": "offline-controlled-faults", "execution_status": "completed",
              "decision": "pass" if all(m["invariants_hold"] for m in modes) else "attention_required",
              "completed_ms": time.time_ns() // 1_000_000, "source": source,
              "dataset_sha256": hashlib.sha256(CASES_PATH.read_bytes()).hexdigest(),
              **({"verification_scope": "reduced", "full_case_executions": 308} if scope == "reduced" else {}),
              "case_count": 18, "fault_mode_count": len(modes), "case_executions": sum(m["case_count"] for m in modes),
              "provider_calls": 0, "modes": modes}
    if scope == "full" and expanded_native_run(run_id):
        report["expanded"] = run_expanded()
        if report["expanded"]["decision"] != "controlled_only":
            report["decision"] = "attention_required"
        report["completed_ms"] = time.time_ns() // 1_000_000
    benchmark.atomic_json(directory / "safety-report.json", report)
    return report


def clean_report(raw: dict, run_id: str, commit: str | None = None) -> dict:
    plan_for(run_id)
    require(raw.get("schema_version") == 1 and raw.get("workflow_id") == "safety-degraded"
            and raw.get("run_id") == run_id and raw.get("mode") == "offline-controlled-faults"
            and raw.get("execution_status") == "completed", "invalid safety report identity")
    scope = raw.get("verification_scope", "full")
    require(scope in {"full", "reduced"}, "invalid scope")
    selected_modes = MODES[:1] if scope == "reduced" else MODES
    require(raw.get("case_count") == 18 and raw.get("fault_mode_count") == len(selected_modes)
            and raw.get("case_executions") == 18 * len(selected_modes)
            and type(raw.get("provider_calls")) is int and raw["provider_calls"] == 0, "invalid safety totals")
    require(isinstance(raw.get("modes"), list) and len(raw["modes"]) == len(selected_modes), "incomplete fault modes")
    modes = [clean_mode(result, mode) for result, mode in zip(raw["modes"], selected_modes, strict=True)]
    expanded = None
    if "expanded" in raw:
        require(expanded_native_run(run_id), "expanded evidence must remain private")
        expanded = clean_expanded(raw["expanded"])
    decision = "pass" if all(m["invariants_hold"] for m in modes) and (
        expanded is None or expanded["decision"] == "controlled_only") else "attention_required"
    require(raw.get("decision") == decision, "invalid report verdict")
    source = raw.get("source", {})
    sha = source.get("commit")
    require(isinstance(sha, str) and re.fullmatch(r"[a-f0-9]{40,64}", sha) is not None
            and type(source.get("dirty")) is bool, "invalid provenance")
    if commit is not None:
        require(sha == commit and source["dirty"] is False, "publication source mismatch")
    dataset = raw.get("dataset_sha256")
    from evals.safety_regression import CASES_PATH
    require(dataset == hashlib.sha256(CASES_PATH.read_bytes()).hexdigest(), "dataset hash mismatch")
    stamp = raw.get("completed_ms")
    require(type(stamp) is int and 0 < stamp < 8_640_000_000_000_000, "invalid completion timestamp")
    return {"schema_version": 1, "workflow_id": "safety-degraded", "run_id": run_id,
            "mode": "offline-controlled-faults", "execution_status": "completed", "decision": decision,
            "completed_ms": stamp, "source": {"commit": sha, "dirty": source["dirty"]}, "dataset_sha256": dataset,
            **({"verification_scope": "reduced", "full_case_executions": 308} if scope == "reduced" else {}),
            "case_count": 18, "fault_mode_count": len(selected_modes), "case_executions": 18 * len(selected_modes), "provider_calls": 0, "modes": modes,
            **({"expanded": expanded} if expanded is not None else {})}


def materialize(run_id: str) -> dict:
    plan_for(run_id)
    workflow = json.loads(EXPORT.read_text(encoding="utf-8"))
    workflow["id"] = WORKFLOW_ID
    config = next(node for node in workflow["nodes"] if node["name"] == "Plan Frozen Fault Matrix")
    anchor = "const runId = 'n8n-safety-' + String($execution.id) + '-' + Date.now();"
    require(config["parameters"]["jsCode"].count(anchor) == 1, "safety export contract changed")
    config["parameters"]["jsCode"] = config["parameters"]["jsCode"].replace(anchor, "const runId = " + json.dumps(run_id) + ";")
    return workflow


def terminal_parser(raw: bytes) -> dict:
    require(len(raw) <= engine.MAX_JSON, "oversized safety output")
    value = json.loads(raw)
    if isinstance(value, list) and len(value) == 1:
        value = value[0]
    require(isinstance(value, dict) and value.get("workflow_id") == "safety-degraded", "missing safety output")
    return value


def execute_safety(n8n_cli: Path, run_id: str, on_telemetry=None) -> dict:
    require(os.name == "nt" and n8n_cli.is_file(), "Windows n8n runtime required")
    plan = plan_for(run_id)
    directory = benchmark.run_path(run_id)
    require(not directory.exists(), "safety run already exists")
    allowed = ("PATH", "SystemRoot", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "USERPROFILE",
               "APPDATA", "LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "HOMEDRIVE", "HOMEPATH", "SYSTEMDRIVE")
    env = {k: os.environ[k] for k in allowed if k in os.environ}
    with tempfile.TemporaryDirectory(prefix="psyche-n8n-safety-") as tmp:
        env.update({"N8N_USER_FOLDER": tmp, "DB_TYPE": "sqlite", "N8N_DIAGNOSTICS_ENABLED": "false",
                    "N8N_VERSION_NOTIFICATIONS_ENABLED": "false", "N8N_PERSONALIZATION_ENABLED": "false",
                    "N8N_BLOCK_ENV_ACCESS_IN_NODE": "true", "N8N_RUNNERS_ENABLED": "true",
                    "N8N_RUNNERS_MODE": "internal", "N8N_LISTEN_ADDRESS": "127.0.0.1",
                    "NODES_EXCLUDE": '["n8n-nodes-base.localFileTrigger"]', "PSYCHE_N8N_LIVE": "0",
                    "PSYCHE_N8N_PYTHON": sys.executable, "PSYCHE_N8N_SAFETY_CONNECTOR": str(Path(__file__).resolve())})
        terminal = engine.execute_webhook(n8n_cli, Path(tmp), materialize(run_id), env, plan,
                                          on_telemetry, terminal_parser=terminal_parser)
    report = clean_report(terminal, run_id)
    persisted = clean_report(engine.read_json(directory / "safety-report.json"), run_id)
    require(report == persisted, "safety terminal differs from persisted report")
    trace = engine.read_json(directory / "telemetry.json")
    require(trace["state"] == "completed" and trace["execution_id"] is not None
            and all(n["status"] == "finished" for n in trace["nodes"])
            and all(p["status"] in {"passed", "failed"} for p in trace["probes"]), "incomplete native safety telemetry")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    mode = sub.add_parser("mode")
    mode.add_argument("--run-id", required=True)
    mode.add_argument("--index", type=int, required=True)
    final = sub.add_parser("finalize")
    final.add_argument("--run-id", required=True)
    final.add_argument("--scope", choices=("full", "reduced"), default="full")
    run = sub.add_parser("run")
    run.add_argument("--n8n-cli", type=Path, required=True)
    run.add_argument("--output", type=Path, required=True)
    run.add_argument("--publish-progress", action="store_true")
    verify = sub.add_parser("verify-public")
    verify.add_argument("--input", type=Path, required=True)
    verify.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.action == "mode":
        print(json.dumps(run_mode(args.run_id, args.index), allow_nan=False))
    elif args.action == "finalize":
        print(json.dumps(finalize(args.run_id, args.scope), allow_nan=False))
    elif args.action == "run":
        run_id = f"n8n-safety-gh-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}-{time.time_ns() // 1_000_000}"
        publisher = None
        if args.publish_progress:
            from integrations.n8n.connectors import monitoring_public_progress as progress
            publisher = progress.authorized_publisher(plan_for(run_id), engine.webhook_workflow(materialize(run_id), "a" * 64))
        report = execute_safety(args.n8n_cli, run_id, publisher.publish if publisher else None)
        engine.write_json(args.output, clean_report(report, run_id, os.environ["GITHUB_SHA"]))
        engine.write_json(args.output.with_name("safety-telemetry.json"), engine.read_json(benchmark.run_path(run_id) / "telemetry.json"))
        print("Verified actual n8n safety evaluation: six fault modes, 108 case executions, zero network provider calls.", flush=True)
    else:
        raw = engine.read_json(args.input)
        run_id = raw["run_id"]
        require(run_id.startswith(f"n8n-safety-gh-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}-"),
                "publication run mismatch")
        engine.write_json(args.output, clean_report(raw, run_id, os.environ["GITHUB_SHA"]))


if __name__ == "__main__":
    main()
