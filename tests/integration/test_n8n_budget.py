"""Provider execution without monetary configuration; no network calls."""
import json

from integrations.n8n.connectors import provider_benchmark as benchmark

def plan(run_id="n8n-42-1760000000000"):
    return {"run_id": run_id, "mode": "live",
            "profiles": [{"id": "deepseek-flash", "provider": "deepseek", "model": "deepseek-flash", "thinking": False}],
            "probes": ["generation"], "repetitions": 1, "max_logical_probes": 1, "max_output_tokens": 128,
            "timeout_seconds": 30, "baseline_run_id": None, "minimum_success_rate": 0.95,
            "max_p95_increase_percent": 30}


def test_connector_prepares_and_runs_without_monetary_configuration(tmp_path, monkeypatch):
    monkeypatch.setenv("PSYCHE_N8N_LIVE", "1")
    monkeypatch.setattr(benchmark, "ROOT", tmp_path)
    monkeypatch.setattr(benchmark, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(benchmark, "git_metadata", lambda: {"commit": "a" * 40, "dirty": False})
    p = plan()
    benchmark.prepare(json.dumps(p).encode().hex())
    manifest = benchmark.read_json(benchmark.run_path(p["run_id"]) / "manifest.json")
    assert manifest["pricing_snapshot"] is None
    assert "budget_reservation" not in manifest
    async def synthetic(plan, job, record, checkpoint):
        record["status"] = "passed"
        checkpoint()
    monkeypatch.setattr(benchmark, "live_probe", synthetic)
    assert benchmark.run_probe(p["run_id"], 0)["status"] == "passed"
