"""One fixed, non-thinking DeepSeek status request for daily reliability only."""
import json
import os
import time

from integrations.n8n.connectors import provider_benchmark as benchmark

PROMPT = "Reply exactly OK."


def run(root, *, transport=None):
    # The daily runner authorizes the operation before reaching this function.
    from psyche.restricted_beta import deny_external
    from psyche.config import load_config
    from dotenv import load_dotenv
    import httpx

    deny_external()
    config = load_config(root / "config/default.yaml")
    benchmark.require(config.privacy.cloud_processing_allowed, "cloud_processing_disabled")
    load_dotenv(root / ".env")
    key = os.environ.get("DEEPSEEK_API_KEY")
    benchmark.require(bool(key), "deepseek_key_unavailable")
    body = {"model": "deepseek-flash", "messages": [{"role": "user", "content": PROMPT}],
            "max_tokens": 8, "temperature": 0, "thinking": {"type": "disabled"}}
    started = time.perf_counter()
    with httpx.Client(transport=transport or httpx.HTTPTransport(retries=0, trust_env=False),
                      trust_env=False, follow_redirects=False, timeout=30) as client:
        with client.stream("POST", "https://api.deepseek.com/chat/completions", json=body,
                           headers={"Authorization": "Bearer " + key}) as response:
            benchmark.require(response.status_code == 200, "deepseek_http_error")
            data = bytearray()
            for chunk in response.iter_bytes():
                data.extend(chunk)
                benchmark.require(len(data) <= 65536, "deepseek_response_too_large")
    elapsed = round((time.perf_counter() - started) * 1000, 3)
    value = json.loads(data)
    content = value["choices"][0]["message"]["content"]
    usage = value.get("usage") or {}
    def count(name):
        n = usage.get(name)
        return n if type(n) is int and 0 <= n <= 1000000000 else None
    passed = isinstance(content, str) and content.strip() == "OK"
    return {"status": "passed" if passed else "failed", "latency_ms": elapsed,
            "failure_class": None if passed else "unexpected_synthetic_answer",
            "input_tokens": count("prompt_tokens"), "output_tokens": count("completion_tokens"), "retry_count": 0}
