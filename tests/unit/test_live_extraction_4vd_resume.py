from pathlib import Path

import pytest

from evals.live_extraction_4vd import EvaluationError
from evals.live_extraction_4vd_resume import (
    PRIOR_CASE_IDS,
    _build_preflight,
    _critical_defects,
    _prepare_resume_workspace,
)


def test_critical_defects_filters_only_critical() -> None:
    result = {
        "defects": [
            {"kind": "forbidden statement persisted", "severity": "high"},
            {"kind": "secret leak", "severity": "critical"},
            {"kind": "category drift", "severity": "low"},
        ]
    }
    assert _critical_defects(result) == [{"kind": "secret leak", "severity": "critical"}]


def test_prepare_resume_workspace_rejects_nonempty(tmp_path: Path) -> None:
    workspace = tmp_path / "resume"
    workspace.mkdir()
    (workspace / "existing.txt").write_text("do not overwrite", encoding="utf-8")
    with pytest.raises(EvaluationError, match="not empty"):
        _prepare_resume_workspace(workspace, {})


def test_build_preflight_records_no_essay_read() -> None:
    prior = {
        "workspace": Path("C:/synthetic-prior"),
        "artifacts": {"synthetic_result_sha256": "0" * 64},
        "result": {"status": "stopped", "stop_reason": [{"kind": "high"}]},
    }
    preflight = _build_preflight(prior)
    assert preflight["authorization"]["essay_read"] is False
    assert preflight["authorization"]["essay_transmission"] is False
    assert preflight["authorization"]["essay_extraction"] is False
    assert preflight["reuse"]["case_ids"] == PRIOR_CASE_IDS
    assert preflight["evaluator"]["forbidden_matcher"] == "conditional-aware"
