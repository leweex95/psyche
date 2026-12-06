"""Offline n8n workflow and production adapter boundary tests."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from integrations.n8n.connectors import provider_benchmark as benchmark
from psyche import config as config_module
from psyche.llm import cloud

ROOT = Path(__file__).resolve().parents[2]


def test_exported_workflow_fixture():
    node = shutil.which("node")
    if node is None:
        if os.environ.get("CI", "").casefold() == "true":
            pytest.fail("Node.js is required for the canonical n8n workflow test")
        pytest.skip("Install Node.js for the optional local n8n integration test")
    result = subprocess.run(
        [node, str(ROOT / "tests" / "integration" / "test_n8n_workflow.js")],
        cwd=ROOT, env={**os.environ, "PYTHON": sys.executable, "PSYCHE_N8N_LIVE": "0"},
        capture_output=True, text=True, timeout=180, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "13 offline checks passed" in result.stdout


@pytest.mark.asyncio
async def test_live_probe_requires_host_opt_in_before_config(monkeypatch):
    monkeypatch.delenv("PSYCHE_N8N_LIVE", raising=False)
    monkeypatch.setattr(config_module, "load_config", lambda *_a: pytest.fail("must not read configuration"))
    with pytest.raises(benchmark.Blocked, match="live_environment_not_authorized"):
        await benchmark.live_probe({}, {}, {})


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["generation", "streaming", "structured"])
async def test_probe_uses_production_adapter_with_mock_transport(tmp_path, monkeypatch, kind):
    import dotenv

    monkeypatch.setenv("PSYCHE_N8N_LIVE", "1")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "synthetic-only-not-a-real-key")
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *_a, **_kw: False)
    config = config_module.Config(data_dir=tmp_path / "must-not-open")
    monkeypatch.setattr(config_module, "load_config", lambda *_a: config)
    payloads = []
    model = "deepseek-flash"

    async def responder(request):
        payload = json.loads(await request.aread())
        payloads.append(payload)
        if payload.get("stream"):
            chunk = {"id": "test", "object": "chat.completion.chunk", "created": 1,
                     "model": model, "choices": [{"index": 0, "delta": {"content": "OK"},
                                                  "finish_reason": "stop"}]}
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  text=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n")
        content = '{"ok": true}' if kind == "structured" else "OK"
        return httpx.Response(200, json={
            "id": "test", "object": "chat.completion", "created": 1, "model": model,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 3, "total_tokens": 14},
        })

    original_factory = cloud.provider_for

    def factory(llm, *, operation):
        assert operation == "conversation"
        provider = original_factory(
            llm, operation=operation,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(responder)),
        )
        assert provider.max_retries == 0
        return provider

    monkeypatch.setattr(cloud, "provider_for", factory)
    plan = {"run_id": "n8n-test", "mode": "live", "max_output_tokens": 32, "timeout_seconds": 5}
    job = {"index": 0, "profile": {"id": "test", "provider": "deepseek", "model": model, "thinking": False},
           "probe": kind, "repetition": 1}
    record = benchmark.result_record(plan, job)
    await benchmark.live_probe(plan, job, record)
    assert record["status"] == "passed", record
    assert record["logical_calls"] == 1
    assert record["identity"] == "match"
    assert record["latency_ms"] is not None
    assert len(payloads) == 1
    assert payloads[0]["max_tokens"] == 32
    assert payloads[0]["thinking"] == {"type": "disabled"}
    if kind == "streaming":
        assert record["ttft_ms"] is not None
        assert record["input_tokens"] is None
    else:
        assert record["input_tokens"] == 11
        assert record["output_tokens"] == 3
    assert not config.data_dir.exists()
    assert "synthetic-only-not-a-real-key" not in json.dumps(record)
