"""Offline checks for the fixed triage suite and its content-free decision."""
import copy
import json
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from integrations.n8n.connectors import provider_benchmark as benchmark

ROOT = Path(__file__).resolve().parents[2]


def plan():
    return {
        "run_id": "n8n-portfolio-test", "mode": "live", "suite": benchmark.TRIAGE_SUITE,
        "minimum_quality": 0.9,
        "profiles": [{"id": "flash", "provider": "deepseek", "model": "deepseek-flash", "thinking": False}],
        "probes": list(benchmark.PROBES), "repetitions": 2, "max_logical_probes": 6,
        "max_output_tokens": 64, "timeout_seconds": 30, "baseline_run_id": None,
        "minimum_success_rate": 0.95, "max_p95_increase_percent": 20,
    }


def test_suite_contract_and_bounds():
    current = plan()
    assert benchmark.normalize_plan(current) == current
    legacy = {k: v for k, v in current.items() if k not in {"suite", "minimum_quality"}}
    assert benchmark.contract(current) != benchmark.contract(legacy)
    for changes in ({"suite": "arbitrary-prompt"}, {"minimum_quality": float("nan")},
                    {"minimum_quality": True}, {"max_logical_probes": 1}):
        with pytest.raises(benchmark.Blocked):
            benchmark.normalize_plan({**current, **changes})


@pytest.mark.parametrize("probe", benchmark.PROBES)
def test_triage_wire_requires_exact_fixed_prompt(probe):
    current = plan()
    row = {"provider": "deepseek", "requested_model": "deepseek-flash", "thinking": False, "probe": probe}
    payload = {"model": "deepseek-flash",
               "messages": [{"role": "user", "content": benchmark.synthetic_prompt(probe, current["suite"])}],
               "temperature": 0, "max_tokens": 64, "thinking": {"type": "disabled"}}
    if probe == "streaming":
        payload.update(stream=True, stream_options={"include_usage": True})
    if probe == "structured":
        payload["response_format"] = {"type": "json_object"}
    def request(body):
        return httpx.Request("POST", "https://api.deepseek.com/chat/completions", json=body)
    benchmark.validate_probe_wire(current, row, request(payload))
    altered = copy.deepcopy(payload)
    altered["messages"][0]["content"] = "Unapproved text"
    with pytest.raises(benchmark.Blocked):
        benchmark.validate_probe_wire(current, row, request(altered))
    with pytest.raises(benchmark.Blocked):
        benchmark.validate_probe_wire({k: v for k, v in current.items() if k != "suite"}, row, request(payload))


def test_portfolio_uses_complete_cost_and_identity_evidence():
    current = {**plan(), "baseline_run_id": "n8n-baseline-test"}
    rows = [{"index": i, "profile_id": "flash", "status": "passed", "identity": "match",
             "latency_ms": 100 + i} for i in range(6)]
    finops = {"entries": [{"index": i, "estimated_cost_usd": 0.001} for i in range(6)]}
    comparison = {"regressions": [], "missing_evidence": []}
    result = benchmark.portfolio_summary(rows, current, finops, comparison)
    assert result["recommended_profile"] == "flash"
    assert result["profiles"][0]["quality"] == 1
    assert benchmark.validate_portfolio_summary(result, benchmark.contract(current)) == result
    finops["entries"][0]["estimated_cost_usd"] = None
    rows[0]["identity"] = "unknown"
    blocked = benchmark.portfolio_summary(rows, current, finops, comparison)
    assert blocked["recommended_profile"] is None
    assert "cost_evidence_incomplete" in blocked["profiles"][0]["exclusion_reasons"]
    assert "model_identity_unverified" in blocked["profiles"][0]["exclusion_reasons"]
    altered = copy.deepcopy(result)
    altered["profiles"][0]["unexpected"] = "not public"
    with pytest.raises(benchmark.Blocked):
        benchmark.validate_portfolio_summary(altered, benchmark.contract(current))


def test_portable_export_is_current_and_shell_free():
    subprocess.run([sys.executable, str(ROOT / "integrations/n8n/export_provider_demo.py"), "--check"],
                   cwd=ROOT, check=True)
    workflow = json.loads((ROOT / "integrations/n8n/portfolio/provider_reliability_demo.json").read_text(encoding="utf-8"))
    assert not workflow["active"]
    assert all(n["type"] != "n8n-nodes-base.executeCommand" for n in workflow["nodes"])

@pytest.mark.parametrize("probe", benchmark.PROBES)
def test_triage_guarded_adapter_with_mock_transport(tmp_path, monkeypatch, probe):
    import asyncio
    import dotenv
    import psyche.config as config_module

    monkeypatch.delenv("PSYCHE_RESTRICTED_BETA", raising=False)
    monkeypatch.setenv("PSYCHE_N8N_LIVE", "1")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "synthetic-only-not-a-real-key")
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *_a, **_kw: False)
    config = config_module.Config(data_dir=tmp_path / "must-not-open")
    monkeypatch.setattr(config_module, "load_config", lambda *_a: config)
    seen = []

    async def responder(request):
        payload = json.loads(await request.aread())
        seen.append(payload)
        if probe == "streaming":
            chunk = {"id": "test", "object": "chat.completion.chunk", "created": 1,
                     "model": "deepseek-flash", "choices": [{"index": 0,
                     "delta": {"content": "reset password"}, "finish_reason": "stop"}]}
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  text=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n")
        content = '{"category":"account","priority":"high"}' if probe == "structured" else "billing"
        return httpx.Response(200, json={"id": "test", "object": "chat.completion", "created": 1,
            "model": "deepseek-flash", "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
            "finish_reason": "stop"}], "usage": {"prompt_tokens": 11, "completion_tokens": 3, "total_tokens": 14}})

    original = benchmark.probe_http_client
    monkeypatch.setattr(benchmark, "probe_http_client",
                        lambda p, r, checkpoint: original(p, r, checkpoint, transport=httpx.MockTransport(responder)))
    current = plan()
    job = {"index": 0, "profile": current["profiles"][0], "probe": probe, "repetition": 1}
    record = benchmark.result_record(current, job)
    asyncio.run(benchmark.live_probe(current, job, record, lambda: None))
    assert record["status"] == "passed", record
    assert record["identity"] == "match" and record["logical_calls"] == 1
    assert len(seen) == 1 and seen[0]["messages"][0]["content"] == benchmark.synthetic_prompt(probe, current["suite"])
    assert not config.data_dir.exists()
