"""No provider, no real monitoring data, no production history writes."""
from copy import deepcopy
from datetime import datetime, timezone, date
import json

import pytest

from integrations.n8n.connectors import monitoring_evaluation_controls as controls
from integrations.n8n.connectors import monitoring_model_evaluation as native
from integrations.n8n.connectors import monitoring_browser_lease as lease
from tests.integration.p1_dashboard_fixture import make_report


@pytest.mark.parametrize("suite", native.SUITE_COUNTS)
def test_all_nine_report_contracts(suite):
    report = make_report(suite)
    assert controls.validate_report(report)["complete"]
    bad = deepcopy(report)
    bad["cases"][0]["metrics"][0]["evidence_class"] = "provider_reported"
    with pytest.raises(ValueError, match="metric_provenance_invalid"):
        controls.validate_report(bad)
    bad = deepcopy(report)
    bad["cases"][0]["metrics"].pop()
    with pytest.raises(ValueError, match="required_metric_missing"):
        controls.validate_report(bad)
    bad = deepcopy(report)
    bad["metrics"][0]["value"] = 0.123
    with pytest.raises(ValueError, match="aggregate_metric_mismatch"):
        controls.validate_report(bad)
    assert not controls.validate_report(make_report(suite, state="incomplete"))["complete"]
    with pytest.raises(ValueError):
        controls.validate_report(make_report(suite, state="running"))


def test_preflight_missing_dependency_never_claims(tmp_path, monkeypatch):
    monkeypatch.setattr(native, "ROOT", tmp_path)
    monkeypatch.setattr(native, "CLAIM", tmp_path / "active.json")
    monkeypatch.delenv("PSYCHE_N8N_TEXTGENHUB", raising=False)
    monkeypatch.setattr(lease, "browser_session_lock", lambda: "unavailable")
    monkeypatch.setattr(controls, "encrypted_storage_available", lambda: False)
    monkeypatch.setattr(lease, "available_sessions_state", lambda: "unavailable")
    result = controls.preflight("conversation")
    assert not result["ready"] and not result["checks"]["host_opt_in"]
    assert not result["checks"]["session_inventory"] and result["provider_calls"] == 0
    assert not native.CLAIM.exists()


def test_checkpoint_duplicate_orphan_and_unexpected_file_fail_closed(tmp_path):
    report = make_report("conversation")
    path = tmp_path / "run"
    cases = path / "cases"
    cases.mkdir(parents=True)
    (cases / "0000.json").write_text(json.dumps(report["cases"][0]))
    assert controls.checkpoint_rows(path, report)[1]["status"] == "unobserved"
    duplicate = deepcopy(report["cases"][1])
    duplicate["attempts"][0]["invocation_id"] = report["cases"][0]["attempts"][0]["invocation_id"]
    file = cases / "0001.json"
    file.write_text(json.dumps(duplicate))
    with pytest.raises(ValueError, match="duplicate_invocation"):
        controls.checkpoint_rows(path, report)
    file.unlink()
    extra = cases / "9999.json"
    extra.write_text("{}")
    with pytest.raises(ValueError, match="unexpected"):
        controls.checkpoint_rows(path, report)
    extra.unlink()
    (cases / "0001.worker.json").write_text(json.dumps({"run_id": report["run_id"], "index": 1}))
    with pytest.raises(ValueError, match="orphan"):
        controls.checkpoint_rows(path, report)


def test_durable_circuit_latch_blocks_cross_run_claim(tmp_path, monkeypatch):
    claim = tmp_path / "active.json"
    report = make_report("conversation", state="incomplete")
    assert controls.stop_reason(report["cases"]) == "uncertain_completion"
    controls.trip(claim, "uncertain_completion", report["run_id"])
    controls.trip(claim, "critical_quality_failure", "other")
    assert controls.breaker_reason(claim) == "uncertain_completion"
    monkeypatch.setenv("PSYCHE_N8N_TEXTGENHUB", "1")
    monkeypatch.delenv("PSYCHE_N8N_TEXTGENHUB_UNATTENDED", raising=False)
    monkeypatch.setattr(lease, "browser_session_lock", lambda: "none_observed")
    with pytest.raises(ValueError, match="evaluation_circuit_open"):
        lease.claim_browser(claim, tmp_path / "another", "n8n-eval-conversation-43-1760000000000")
    assert not claim.exists()
    assert controls.breaker_path(claim).exists()


def test_configured_threshold_and_critical_failure():
    row = native.initial("synthetic", 0, "failed")
    row["duration_ms"] = 10
    row["attempts"] = [{"status": "returned"}]
    assert controls.stop_reason([row, row], threshold=3) is None
    assert controls.stop_reason([row, row, row], threshold=3) == "systemic_case_failures"
    completed = {"status": "completed", "metrics": [{"name": "source_integrity_violations", "value": 1}]}
    assert controls.stop_reason([completed]) == "critical_quality_failure"


@pytest.mark.parametrize("attempt,identity,category,completion", [
    ({"http_status": 401, "transport_state": "headers_received"}, None, "authentication_or_authorization", "uncertain_completion"),
    ({"http_status": 429}, None, "rate_limit", "uncertain_completion"),
    ({"failure_class": "timeout"}, None, "timeout", "uncertain_completion"),
    ({"failure_class": "malformed_response", "status": "returned"}, None, "malformed_response", "response_returned"),
    ({"status": "returned"}, "mismatch", "model_mismatch", "response_returned"),
    ({"status": "indeterminate"}, None, "unknown", "uncertain_completion"),
    ({"transport_state": "not_observed"}, None, "unknown", "submission_not_observed"),
])
def test_failure_classification(attempt, identity, category, completion):
    result = controls.classify_attempt(attempt, identity=identity)
    assert result == {"failure_class": category, "completion": completion, "retry_authorized": False}


def test_paired_cross_commit_regression_and_incompatible_prompt():
    baseline = make_report("consolidation", quality=1)
    current = make_report("consolidation", eid=43, quality=0.8, commit="f" * 40)
    result = controls.regression(current, baseline)
    assert result["regression"] and result["comparable"]
    assert any(r["statistical_deterioration"] and r["threshold_breached"] for r in result["changes"])
    current["prompt_bundle_sha256"] = "f" * 64
    assert not controls.regression(current, baseline)["comparable"]


def test_nine_suite_serial_forecast_requires_complete_samples_and_dst():
    now = datetime(2026, 12, 16, 3, 0, tzinfo=timezone.utc)
    stamp = int(now.timestamp() * 1000)
    rows, contracts = [], {}
    for i, suite in enumerate(native.SUITE_COUNTS):
        for j in range(3):
            report = make_report(suite, eid=i * 10 + j + 1)
            contracts[suite] = {k: report[k] for k in controls.COMPARISON_FIELDS}
            rows.append({"report": report, "started_ms": stamp - 3_600_000 * (j + 1),
                         "stopped_ms": stamp - 3_600_000 * (j + 1) + 600_000})
    assert controls.forecast(rows[:-1], now, candidate=contracts)["decision"] == "insufficient_evidence"
    assert controls.forecast(rows, now, candidate=contracts)["serial_estimate_ms"] == 6_480_000
    assert controls.forecast(rows, now, candidate=contracts)["decision"] == "fits"
    assert controls.forecast(rows, now)["decision"] == "insufficient_evidence"
    for day, expected in ((datetime(2026, 3, 28, 12, tzinfo=timezone.utc), 23),
                          (datetime(2026, 10, 24, 12, tzinfo=timezone.utc), 25)):
        a, b = controls.daily_window(day)
        assert b - a == expected * 3_600_000


def test_usage_missing_not_zero_and_no_double_count():
    keys = ("reported_input_tokens", "reported_output_tokens", "estimated_input_tokens",
            "estimated_output_tokens", "estimated_cost_nano_usd", "reserved_nano_usd", "billed_nano_usd")
    blank = dict.fromkeys(keys)
    entries = [{"id": "p", "kind": "provider_attempt", **blank, "reported_input_tokens": 40, "estimated_cost_nano_usd": 123},
               {"id": "b", "kind": "browser_attempt", **blank},
               {"id": "r", "kind": "reservation", **blank, "reserved_nano_usd": 500}]
    result = controls.reconcile_usage(entries)["evidence"]
    assert result["reported_input_tokens"]["observed_sum"] == 40
    assert result["reported_input_tokens"]["total"] is None
    assert result["reserved_nano_usd"]["total"] == 500
    assert result["billed_nano_usd"]["total"] is None
    with pytest.raises(ValueError):
        controls.reconcile_usage(entries + [entries[0]])
    with pytest.raises(ValueError):
        controls.reconcile_usage([{**entries[0], "billed_nano_usd": 1}])


def test_full_plan_quote_refuses_unknown_and_over_cap(monkeypatch):
    from psyche.llm import pilot_budget
    monkeypatch.setattr(pilot_budget, "PRICE_VALID_THROUGH", date(2099, 1, 1))
    plan = {"candidate_sha256": "a" * 64, "browser_suites": native.SUITE_COUNTS,
            "paid_stages": [{"stage": name, "case_count": count, "max_attempts_per_case": 2,
                             "max_output_tokens": 128, "provider": "deepseek", "model": "deepseek-flash",
                             "retries": 0, "bound_enforced": True} for name, count in controls.PAID_MINIMUM.items()]}
    result = controls.full_plan_quote(plan, remaining_nano_usd=50_000_000)
    assert result["complete_plan_bound"] and result["decision"] == "over_requested_balance"
    assert controls.full_plan_quote(plan)["decision"] == "quote_only"
    assert result["full_paid_reservation_nano_usd"] > 50_000_000
    assert result["browser_actual_cost_usd"] is None and not result["paid_dispatch_allowed"]
    plan["paid_stages"].pop()
    assert controls.full_plan_quote(plan)["full_paid_reservation_nano_usd"] is None


def test_native_usage_report_projection_preserves_unknown_billing_and_duplicate_ids():
    report = make_report("conversation")
    result = controls.usage_from_reports([report], reservations=[{"id": "one", "reserved_nano_usd": 123}])
    assert result["evidence"]["reported_input_tokens"]["expected_count"] == 31
    assert result["evidence"]["reported_input_tokens"]["total"] is None
    assert result["evidence"]["reserved_nano_usd"]["total"] == 123
    assert result["evidence"]["billed_nano_usd"]["total"] is None
    with pytest.raises(ValueError, match="duplicate_run"):
        controls.usage_from_reports([report, report])


def test_existing_history_is_read_only_and_forecast_correlates_reports(tmp_path):
    import sqlite3
    path = tmp_path / "history.sqlite3"
    now = datetime(2026, 12, 16, 3, 0, tzinfo=timezone.utc)
    stamp = int(now.timestamp()*1000)
    candidate = {}
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE managed(id TEXT,kind TEXT)")
        db.execute("CREATE TABLE executions(id TEXT,workflow_id TEXT,started INTEGER,row TEXT,detail TEXT)")
        for i, suite in enumerate(native.SUITE_COUNTS):
            wid = f"synthetic-{i}"
            db.execute("INSERT INTO managed VALUES (?,?)", (wid,"eval-"+suite))
            for j in range(3):
                eid = str(i*10+j+1)
                report = make_report(suite, eid)
                candidate[suite] = {k:report[k] for k in controls.COMPARISON_FIELDS}
                start = stamp - (j+1)*3600000
                row = {"id":eid,"workflow_id":wid,"status":"success","started_ms":start,"stopped_ms":start+600000}
                detail = {"output_state":"validated","output":report}
                db.execute("INSERT INTO executions VALUES (?,?,?,?,?)",
                           (eid,wid,start,json.dumps(row),json.dumps(detail)))
    before = path.read_bytes()
    result = controls.history_forecast(path, now, candidate=candidate)
    assert result["decision"] == "fits" and result["serial_estimate_ms"] == 6480000
    assert path.read_bytes() == before


def test_regression_requires_distinct_execution_and_invocation_identity():
    baseline = make_report("consolidation")
    assert not controls.regression(baseline, baseline)["comparable"]

    renamed = deepcopy(baseline)
    renamed["run_id"] = renamed["run_id"].rsplit("-", 1)[0] + "-1760000000001"
    for row in renamed["cases"]:
        row["run_id"] = renamed["run_id"]
    assert not controls.regression(renamed, baseline)["comparable"]

    other = make_report("consolidation", eid=43)
    other["cases"][0]["attempts"][0]["invocation_id"] = baseline["cases"][0]["attempts"][0]["invocation_id"]
    assert not controls.regression(other, baseline)["comparable"]

    missing = make_report("consolidation", eid=44)
    del missing["cases"][0]["attempts"][0]["invocation_id"]
    assert not controls.regression(missing, baseline)["comparable"]
    assert controls.regression(make_report("consolidation", eid=45), baseline)["comparable"]


def test_forecast_excludes_every_conflicting_execution_or_invocation():
    now = datetime(2026, 12, 16, 3, 0, tzinfo=timezone.utc)
    stamp = int(now.timestamp() * 1000)
    reports = [make_report("conversation", eid=i) for i in range(1, 5)]
    contract = {"conversation": {k: reports[0][k] for k in controls.COMPARISON_FIELDS}}
    rows = [{"report": r, "started_ms": stamp - 120000, "stopped_ms": stamp - 1000} for r in reports]
    assert next(r for r in controls.forecast(rows, now, candidate=contract)["suites"] if r["suite"] == "conversation")["sample_runs"] == 4

    reports[1]["cases"][0]["attempts"][0]["invocation_id"] = reports[0]["cases"][0]["attempts"][0]["invocation_id"]
    result = controls.forecast(rows, now, candidate=contract)
    assert result["excluded"]["duplicate_or_reused_identity"] == 2
    assert next(r for r in result["suites"] if r["suite"] == "conversation")["sample_runs"] == 2
    assert result["decision"] == "insufficient_evidence"
    assert controls.forecast(list(reversed(rows)), now, candidate=contract) == result

    # A new timestamp cannot make the same execution a fresh observation.
    fresh = make_report("conversation", eid=5)
    alias = deepcopy(fresh)
    alias["run_id"] = alias["run_id"].rsplit("-", 1)[0] + "-1760000000001"
    for index, row in enumerate(alias["cases"]):
        row["run_id"] = alias["run_id"]
        row["attempts"][0]["invocation_id"] = f"{index+1:032x}"
    duplicate_rows = [{"report": r, "started_ms": stamp - 120000, "stopped_ms": stamp - 1000}
                      for r in (fresh, alias)]
    result = controls.forecast(duplicate_rows, now, candidate=contract)
    assert result["excluded"]["duplicate_or_reused_identity"] == 2
    assert next(r for r in result["suites"] if r["suite"] == "conversation")["sample_runs"] == 0
