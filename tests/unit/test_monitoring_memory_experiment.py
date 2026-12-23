import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from integrations.n8n.connectors import monitoring_memory_experiment as memory


def test_rejects_untrusted_config_and_requires_live_host(tmp_path, monkeypatch):
    monkeypatch.delenv("PSYCHE_N8N_LIVE", raising=False)
    with pytest.raises(ValueError, match="invalid_memory_experiment"):
        memory.validate("n8n-memory-1;exit", "memory-v2")
    with pytest.raises(ValueError, match="invalid_memory_experiment"):
        memory.validate("n8n-memory-1", "unknown")
    with pytest.raises(ValueError, match="live_host_opt_in_required"):
        memory.execute(tmp_path, "n8n-memory-1", "memory-v2")


def test_persists_history_and_prevents_replay(tmp_path, monkeypatch):
    monkeypatch.setenv("PSYCHE_N8N_LIVE", "1")
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        run_dir = Path(kwargs["env"]["PSYCHE_MEMORY_EXPERIMENT_DIR"])
        dev = run_dir / "development"
        dev.mkdir()
        (dev / "usage.jsonl").write_text(json.dumps({"estimated_cost_usd": 0.02}) + "\n")
        (dev / "report.json").write_text(json.dumps({"metrics": {}, "failure_analysis": {}}))
        (run_dir / "development-selection.json").write_text(json.dumps({"selected_prompt": "v1"}))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(memory.subprocess, "run", run)
    result = memory.execute(tmp_path, "n8n-memory-1", "memory-v2")
    assert result["accounting"]["estimated_cost_usd"] == 0.02
    assert result["accounting"]["actual_cost_usd"] is None
    with pytest.raises(FileExistsError):
        memory.execute(tmp_path, "n8n-memory-1", "memory-v2")
    assert len(calls) == 1
    assert not (tmp_path / "active").exists()


def test_stop_prevents_dispatch(tmp_path, monkeypatch):
    monkeypatch.setenv("PSYCHE_N8N_LIVE", "1")
    (tmp_path / "STOP").touch()
    monkeypatch.setattr(memory.subprocess, "run", lambda *a, **k: pytest.fail("unexpected dispatch"))
    with pytest.raises(ValueError, match="memory_experiment_stopped"):
        memory.execute(tmp_path, "n8n-memory-2", "memory-v2")
    assert not (tmp_path / "active").exists()


def test_preparation_uses_real_offline_forecast(tmp_path):
    result = memory.prepare(tmp_path, "n8n-memory-42", "memory-v4")
    assert result["status"] == "prepared"
    assert result["forecast"]["prompts"] == ["extraction-v8.3", "extraction-v8.5"]
    assert result["forecast"]["planning_estimate_usd"] < result["forecast"]["estimated_upper_bound_usd"]
    assert not (tmp_path / "runs").exists()
