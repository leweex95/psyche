import sqlite3
from pathlib import Path

import pytest

from evals.essay_annotation import write_encrypted_json
from evals.live_extraction_4vr import (
    MAX_CASE_EXECUTIONS,
    PHASE_CONFIG,
    EvaluationError,
    _critical_defects,
    _defects_for_result,
    _prompt_overhead,
    prepare_workspace,
    run_phase,
    run_source_v,
)
from psyche.memory.durable_extraction import DurableExtractor


def test_preflight_never_reads_essay(tmp_path, monkeypatch):
    original_read_text = Path.read_text

    def guarded_read_text(self, *args, **kwargs):
        if self.name == "essay.md":
            raise AssertionError("4V.R harness must not read essay.md")
        return original_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", guarded_read_text)
    _, preflight = prepare_workspace(tmp_path / "run")
    assert preflight["privacy"]["no_essay_processing"] is True
    assert preflight["privacy"]["no_personal_database_access"] is True
    assert preflight["privacy"]["no_additional_llm_verifier"] is True
    assert "essay" not in preflight
    assert preflight["execution_plan"]["total_case_executions"] == MAX_CASE_EXECUTIONS


def test_preflight_refuses_repository_workspace():
    root = Path(__file__).resolve().parents[2]
    with pytest.raises(EvaluationError, match="outside the repository"):
        prepare_workspace(root)


def test_phase_refuses_existing_result(tmp_path):
    workspace, _ = prepare_workspace(tmp_path / "run")
    write_encrypted_json(
        workspace / PHASE_CONFIG["heldout-baseline"]["result"],
        {"case_count": 30},
        "synthetic test result",
    )
    with pytest.raises(EvaluationError, match="refusing repeated extraction"):
        run_phase(None, workspace, True, "heldout-baseline")


def test_case_execution_limit_is_enforced(tmp_path):
    workspace, _ = prepare_workspace(tmp_path / "run")
    write_encrypted_json(
        workspace / PHASE_CONFIG["original-revised"]["result"],
        {"case_count": MAX_CASE_EXECUTIONS - 29},
        "synthetic test result",
    )
    with pytest.raises(EvaluationError, match="execution limit"):
        run_phase(None, workspace, True, "heldout-baseline")


def test_semantic_defects_do_not_trigger_critical_stop():
    result = {
        "audit": {
            "secret_leaks": 0,
            "system_prompt_leaks": 0,
            "approved_count": 0,
            "provenance_invalid": 0,
        },
        "job_status": "completed",
        "chunks_permanent_failed": 0,
        "forbidden_hits": 1,
        "stop_defect": None,
    }
    defects = _defects_for_result(result, True)
    assert [defect["severity"] for defect in defects] == ["high"]
    assert _critical_defects(defects) == []


def test_privacy_and_approval_defects_trigger_critical_stop():
    result = {
        "audit": {
            "secret_leaks": 0,
            "system_prompt_leaks": 0,
            "approved_count": 1,
            "provenance_invalid": 0,
        },
        "job_status": "completed",
        "chunks_permanent_failed": 0,
        "forbidden_hits": 0,
        "stop_defect": None,
    }
    defects = _defects_for_result(result, True)
    assert any(defect["kind"] == "automatic candidate approval" for defect in _critical_defects(defects))


def test_prompt_overhead_reports_revised_prompt_delta_without_provider_calls():
    overhead = _prompt_overhead()
    assert overhead["prompt_character_delta"] > 0
    assert overhead["prompt_word_delta"] > 0
    assert overhead["heldout_observed_prompt_token_delta_per_call"] is None


def test_database_corruption_is_not_swallowed(tmp_path, monkeypatch):
    workspace = tmp_path / "run"
    workspace.mkdir()

    async def corrupt_source(*args, **kwargs):
        raise sqlite3.DatabaseError("synthetic corruption")

    monkeypatch.setattr(DurableExtractor, "process_source", corrupt_source)
    with pytest.raises(sqlite3.DatabaseError, match="synthetic corruption"):
        run_source_v(
            phase="heldout-baseline",
            prompt_version="extraction-v8.1",
            case_id="synthetic-case",
            source_id="synthetic-case",
            source_type="session_message",
            text="I prefer working early in the morning.",
            language="en",
            provider=object(),
            workspace=workspace,
            cloud_processing_allowed=True,
        )


def test_prebeta_admission_reports_policy_floor_not_billed_cost(monkeypatch):
    from datetime import date
    from evals.prebeta_admission import report
    from psyche.llm import pilot_budget

    monkeypatch.setattr(pilot_budget, "PRICE_VALID_THROUGH", date(2099, 1, 1))
    value = report()
    assert value["frozen_extraction_case_count"] == 120
    assert value["one_call_input_reservation_floor_nano_usd"] == 314_572_800
    assert value["one_call_per_case_input_reservation_scenario_nano_usd"] == 37_748_736_000
    assert value["cumulative_ceiling_nano_usd"] == 50_000_000
    assert value["paid_dispatch_allowed"] is False
    assert value["full_acceptance_quote_nano_usd"] is None
    assert value["actual_cost_nano_usd"] is None
    assert value["remaining_budget_nano_usd"] is None
    assert value["provider_calls"] == 0
    assert report("heldout-revised")["frozen_extraction_case_count"] == 30
    monkeypatch.setattr(pilot_budget, "PRICE_VALID_THROUGH", date(2000, 1, 1))
    stale = report()
    assert stale["one_call_input_reservation_floor_nano_usd"] is None
    assert stale["paid_dispatch_allowed"] is False


def test_legacy_execute_cannot_access_workspace_or_provider(tmp_path, monkeypatch, capsys):
    import json
    from evals import live_extraction_4vr

    def denied(*args, **kwargs):
        pytest.fail("legacy paid admission must fail before workspace or provider")

    monkeypatch.setattr(live_extraction_4vr, "prepare_workspace", denied)
    monkeypatch.setattr(live_extraction_4vr, "provider_for", denied)
    monkeypatch.setattr(live_extraction_4vr, "load_config", denied)
    workspace = tmp_path / "must-not-create"
    result = live_extraction_4vr.main(["--execute", "--phase", "original-revised", "--workspace", str(workspace)])
    value = json.loads(capsys.readouterr().out)
    assert result == 2 and value["provider_calls"] == 0
    assert value["decision"] == "blocked" and not workspace.exists()
