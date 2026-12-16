"""Synthetic UI-only report fixtures. Never install or publish as run history."""
import json
from pathlib import Path
import sys

from integrations.n8n.connectors import monitoring_model_evaluation as native
from integrations.n8n.connectors import monitoring_evaluation_controls as controls
from psyche.evaluation.runner import aggregate_metrics


def make_report(suite, eid=42, *, state="completed", quality=1, elapsed_ms=1000, commit="a" * 40):
    size = native.SUITE_COUNTS[suite]
    rid = f"n8n-eval-{suite}-{eid}-1760000000000"
    rows = []
    metrics = []
    for name in sorted(controls.REQUIRED[suite]):
        unit, evidence, value, n, d = "ratio", "automated_proxy", quality, quality, 1
        if name in controls.HUMAN_ONLY:
            unit, evidence, value, n, d = "ratio", "human_review", None, None, None
        elif name == "extraction_provider_support_rate":
            evidence = "model_judgment"
        elif name.endswith("_ms"):
            unit, evidence, value, n, d = "ms", "measured", elapsed_ms, None, None
        elif name in controls.CRITICAL_ZERO:
            unit, evidence, value, n, d = "items", "deterministic_assertion", 0, None, None
        elif name in controls.CRITICAL_ONE:
            value = n = 1
        metrics.append({"name": name, "unit": unit, "evidence_class": evidence, "value": value,
                        "status": "missing" if value is None else "measured", "numerator": n, "denominator": d})
    metrics = native.project_metrics(metrics)
    for i in range(size):
        row = native.initial(rid, i, "unobserved")
        if state == "completed":
            row.update(status="completed", duration_ms=elapsed_ms, metrics=metrics,
                       attempts=[{"index": 0, "invocation_id": f"{i+1:032x}", "status": "returned",
                                  "started_ms": 1760000000000 + i * 1000, "duration_ms": elapsed_ms}])
        elif state == "incomplete":
            if i == 0:
                row.update(status="failed", duration_ms=100, attempts=[{"index": 0, "invocation_id": "a" * 32,
                           "status": "failed", "started_ms": 1760000000000, "duration_ms": 100,
                           "failure_stage": "generation", "failure_class": "timeout"}])
            else:
                row["status"] = "blocked"
        elif state == "running" and i == 0:
            row.update(status="running", attempts=[{"index": 0, "invocation_id": "a" * 32,
                       "status": "indeterminate", "started_ms": 1760000000000, "duration_ms": None}])
        rows.append(row)
    counts = {s: sum(r["status"] == s for r in rows) for s in native.STATES}
    attempts = [a for row in rows for a in row["attempts"]]
    aggregate = native.project_metrics(aggregate_metrics(rows))
    for m in aggregate:
        m["expected_observations"] = size
        if m["observations"] is not None:
            m["missing_observations"] = size - m["observations"]
    return {"schema_version": 1, "suite": suite, "run_id": rid, "case_count": size,
            "dataset_sha256": "b" * 64, "prompt_bundle_sha256": "c" * 64, "runner_sha256": "d" * 64,
            "model_sha256": "e" * 64 if suite == "longitudinal-r4" else None,
            "evaluator_version": "synthetic-ui-fixture-v1", "source": {"commit": commit, "dirty": False},
            "provider": "textgenhub.chatgpt", "max_case_attempts": 80, "max_run_attempts": 600,
            "output_token_target": 1500, "output_control": "advisory", "workflow_id": "model-evaluation",
            "mode": "live", "fixture_only": False, "execution_status": state,
            "decision": "measured" if state == "completed" else "inconclusive",
            "counts": counts, "cases": rows, "metrics": aggregate, "actual_cost_usd": None,
            "browser_cost": {"coverage": "unavailable", "currency": "USD", "provider": "textgenhub.chatgpt",
                             "observed_invocations": len(attempts), **{s + "_invocations": sum(a["status"] == s for a in attempts)
                             for s in native.ATTEMPT_STATES}, "reported_input_tokens": None, "reported_output_tokens": None,
                             "actual_cost_usd": None, "estimated_cost_usd": None}}


if __name__ == "__main__":
    reports = {}
    for i, suite in enumerate(native.SUITE_COUNTS):
        reports[suite] = {state: make_report(suite, 100+i*10+j, state=state)
                          for j, state in enumerate(("completed", "incomplete", "running"))}
        for report in reports[suite].values():
            controls.validate_report(report, require_terminal=report["execution_status"] != "running")
    Path(sys.argv[1]).write_text(json.dumps(reports, allow_nan=False), encoding="utf-8")
