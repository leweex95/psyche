"""Offline tests for the bounded DeepSeek evaluation transport."""
from types import SimpleNamespace

import pytest

from integrations.n8n.connectors import monitoring_deepseek as transport
from integrations.n8n.connectors import monitoring_model_selection as selection


def test_selection_and_distinct_contracts():
    assert selection.validate({"provider": "deepseek"}) == {"provider": "deepseek"}
    assert selection.is_deepseek({"provider": "deepseek"})
    assert selection.ask_options({"provider": "deepseek"}) == {}
    with pytest.raises(ValueError):
        selection.validate({"provider": "deepseek", "model": "other"})
    assert transport.plan_hash(256) != transport.plan_hash(1500)
    assert selection.deepseek_model(selection.validate({"provider": "deepseek", "model": "deepseek-v4-pro"})) == "deepseek-v4-pro"
    assert selection.deepseek_model({"provider": "deepseek"}) == "deepseek-flash"


def test_diagnostic_model_and_shared_contract_are_bound(monkeypatch):
    from integrations.n8n.connectors.monitoring_local import build_direct_plan
    from psyche.llm import shared_admission as shared

    first = build_direct_plan({"mode": "deepseek-pilot", "authorized": True, "model": "deepseek-v4-pro"},
                              "n8n-local-123456abcdef-1760000000000", allow_live=True)
    second = {**first, "run_id": "n8n-local-123456abcdef-1760000000001"}
    monkeypatch.setattr(transport, "tariff_for", lambda model: {"input": 100, "output": 200})
    assert first["profiles"][0]["model"] == "deepseek-v4-pro"
    assert shared.native_contract(first)[0] == shared.native_contract(second)[0]
    assert shared.native_cost(first, [64]) == (len(b"Synthetic reliability test. Reply with exactly OK, without punctuation.") + 4096) * 100 + 64 * 200
    assert transport.plan_hash(256, "deepseek-v4-pro") != transport.plan_hash(256)
    with pytest.raises(ValueError):
        build_direct_plan({"mode": "deepseek-pilot", "authorized": True, "model": "unknown"},
                          first["run_id"], allow_live=True)


def test_request_reserves_before_dispatch(monkeypatch):
    events = []
    authority = SimpleNamespace(
        reserve=lambda *args, **kwargs: events.append(("reserve", args, kwargs)),
        claim=lambda *args, **kwargs: events.append(("claim", args, kwargs)),
    )
    class Client:
        def __init__(self, **kwargs):
            assert kwargs["max_retries"] == 0
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def create(self, **kwargs):
            events.append(("request", kwargs))
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="answer"))])
    import openai
    import psyche.restricted_beta as restricted
    monkeypatch.setattr(restricted, "deny_external", lambda: None)
    monkeypatch.setattr(transport, "authorize", lambda limit, model="deepseek-flash", **kwargs: authority)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "synthetic-test-key")
    monkeypatch.setattr(openai, "OpenAI", Client)
    assert transport.ask("synthetic prompt", 256) == "answer"
    assert [event[0] for event in events] == ["reserve", "claim", "request"]
    assert events[0][1][2] == (len(b"synthetic prompt") + 4096) * 300 + 256 * 1200
    assert events[2][1]["model"] == "deepseek-flash"
    assert events[2][1]["max_tokens"] == 256


def test_denial_and_oversize_never_dispatch(monkeypatch):
    import psyche.restricted_beta as restricted
    monkeypatch.setattr(restricted, "deny_external", lambda: None)
    def deny(*_, **kwargs):
        raise ValueError("denied")
    monkeypatch.setattr(transport, "authorize", deny)
    with pytest.raises(ValueError, match="denied"):
        transport.ask("synthetic", 256)
    with pytest.raises(ValueError, match="deepseek_prompt_bound_exceeded"):
        transport.ask("x" * (transport.MAX_PROMPT_BYTES + 1), 256)
