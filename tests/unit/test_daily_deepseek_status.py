import json
from types import SimpleNamespace

import httpx

from integrations.n8n.connectors import daily_deepseek_status as status


def test_fixed_single_request_without_pricing_or_budget(monkeypatch, tmp_path):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "synthetic-test-key")
    monkeypatch.delenv("PSYCHE_RESTRICTED_BETA", raising=False)
    monkeypatch.setattr("dotenv.load_dotenv", lambda *a: None)
    monkeypatch.setattr("psyche.config.load_config", lambda *a: SimpleNamespace(
        privacy=SimpleNamespace(cloud_processing_allowed=True)))
    calls = []

    def handle(request):
        calls.append(request)
        body = json.loads(request.content)
        assert body == {"model": "deepseek-flash", "messages": [{"role": "user", "content": "Reply exactly OK."}],
                        "max_tokens": 8, "temperature": 0, "thinking": {"type": "disabled"}}
        assert str(request.url) == "https://api.deepseek.com/chat/completions"
        return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}],
                                          "usage": {"prompt_tokens": 7, "completion_tokens": 1}})

    result = status.run(tmp_path, transport=httpx.MockTransport(handle))
    assert len(calls) == 1 and result["status"] == "passed" and result["output_tokens"] == 1
