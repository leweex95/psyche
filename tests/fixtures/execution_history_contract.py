"""Synthetic, content-free projections for the Monitoring contract tests."""
import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from integrations.n8n.connectors import monitoring_direct as direct
from integrations.n8n.connectors import monitoring_daily_provider as daily

NOW = 1760000000000
HASH = "a" * 64


def model_report(eid):
    rid = f"n8n-eval-conversation-r1-{eid}-1760000000000"
    metric = {"name": "visible_response_coverage", "unit": "ratio", "evidence_class": "deterministic_assertion",
              "status": "measured", "value": 1, "aggregation": None, "numerator": 1, "denominator": 1,
              "observations": 1, "expected_observations": 1, "missing_observations": 0}
    cases = []
    for i in range(10):
        state = "completed" if i == 0 else "failed" if i == 1 else "blocked"
        count = 22 if i == 0 else 1 if i == 1 else 0
        attempts = [{"index": j, "status": "failed" if i == 1 else "returned",
                     "started_ms": NOW + j + 1, "duration_ms": 10,
                     "invocation_id": f"{j + i * 100:032x}"} for j in range(count)]
        cases.append({"run_id": rid, "index": i, "status": state, "duration_ms": 100 if i < 2 else None,
                      "attempts": attempts, "metrics": [metric] if i == 0 else []})
    return {"schema_version": 1, "workflow_id": "model-evaluation", "suite": "conversation-r1", "run_id": rid,
            "mode": "live", "fixture_only": False, "provider": "textgenhub.chatgpt", "output_control": "advisory",
            "output_token_target": 1500, "case_count": 10, "max_case_attempts": 80, "max_run_attempts": 600,
            "execution_status": "incomplete", "decision": "inconclusive", "dataset_sha256": HASH,
            "prompt_bundle_sha256": HASH, "runner_sha256": HASH, "model_sha256": None,
            "evaluator_version": "synthetic-v1", "source": {"commit": "a" * 40, "dirty": False},
            "counts": {"completed": 1, "failed": 1, "blocked": 8, "running": 0, "unobserved": 0},
            "cases": cases, "metrics": [], "actual_cost_usd": None,
            "browser_cost": {"coverage": "unavailable", "currency": "USD", "provider": "textgenhub.chatgpt",
                             "observed_invocations": 23, "returned_invocations": 22, "failed_invocations": 1,
                             "indeterminate_invocations": 0, "reported_input_tokens": None,
                             "reported_output_tokens": None, "actual_cost_usd": None, "estimated_cost_usd": None}}


def projections():
    rows = []
    for eid, status, kind in [("46", "success", "eval-conversation-r1"),
                             ("45", "crashed", "eval-conversation-r1"),
                             ("53", "success", "provider-daily"), ("54", "success", "provider-daily")]:
        names = (["Manual Trigger", "Run Daily Probes", "Daily Provider Output"] if kind == "provider-daily"
                 else ["Plan Model Evaluation", "Claim Model Evaluation", "Model Evaluation Output"])
        graph = {"nodes": [{"id": ident, "name": name, "type": node_type}
                           for ident, name, node_type in zip(("plan", "claim", "output"), names,
                                                             ("code", "executeCommand", "code"))],
                 "edges": [{"from": "plan", "to": "claim", "output": 0},
                           {"from": "claim", "to": "output", "output": 0}]}
        wid = "conversation-id" if eid in ("45", "46") else "daily-id"
        row = {"id": eid, "workflow_id": wid, "status": status, "trigger": "webhook",
               "started_ms": NOW, "stopped_ms": NOW + 1000}
        workflow = {"id": wid, "graph": graph, "fingerprint": HASH}
        run = {"Plan Model Evaluation": [{"startTime": NOW, "executionTime": 5}],
               "Claim Model Evaluation": [{"startTime": NOW + 5, "executionTime": 5,
                                           **({"executionStatus": "error"} if eid == "45" else {})}]}
        report = model_report(eid) if eid == "46" else None
        if report:
            run["Claim Model Evaluation"] = [{"startTime": NOW + i, "executionTime": 1} for i in range(22)]
            run["Model Evaluation Output"] = [{"startTime": NOW + 30, "executionTime": 1,
                                               "data": {"main": [[{"json": report}]]}}]
        with tempfile.TemporaryDirectory() as tmp:
            if kind == "provider-daily":
                decision = "pass" if eid == "54" else "attention_required"
                report = {"schema_version": 1, "day": "2025-10-09", "execution_id": eid, "started_ms": NOW,
                          "execution_status": "completed", "decision": decision,
                          "providers": [{"provider": p, "status": "passed" if decision == "pass" or p == "deepseek"
                                         else "failed", "latency_ms": 10} for p in ("deepseek", "textgenhub.chatgpt")]}
                Path(tmp, "2025-10-09.json").write_text(json.dumps(report), encoding="utf-8")
                run = {"Manual Trigger": [{"startTime": NOW, "executionTime": 1}],
                       "Run Daily Probes": [{"startTime": NOW + 1, "executionTime": 10}],
                       "Daily Provider Output": [{"startTime": NOW + 11, "executionTime": 1,
                                                 "data": {"main": [[{"json": report}]]}}]}
            raw = {"id": eid, "workflowId": wid, "data": {"resultData": {"runData": run}}}
            with patch.object(direct, "now_ms", return_value=NOW), patch.object(daily, "REPORTS", Path(tmp)), \
                 patch.object(direct.model_evaluation, "project", return_value=report), \
                 patch.object(direct.model_evaluation, "read", return_value=report):
                detail = direct.project_detail(raw, row, workflow, kind)
        stored = {**row, "detail": {**detail, "workflow_fingerprint": HASH}}
        rows.append({"summary": direct.Monitor.summary(stored), "inspection": {**stored, "alert": None}})
    return rows


if __name__ == "__main__":
    print(json.dumps(projections(), separators=(",", ":"), sort_keys=True))
