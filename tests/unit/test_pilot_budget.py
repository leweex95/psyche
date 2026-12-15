"""Offline reservation tests, no network or credentials."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import sqlite3

import pytest

from psyche.llm import pilot_budget
from psyche.llm.errors import ProviderError


@pytest.fixture
def budget(tmp_path, monkeypatch):
    monkeypatch.setattr(pilot_budget, "PRICE_VALID_THROUGH", date(2099, 1, 1))
    return pilot_budget.PilotBudget(tmp_path / "pilot.sqlite3")


def reserve(budget):
    return budget.reserve("deepseek", "deepseek-flash", [{"role":"user","content":"Fictional"}], 32)


def test_no_implicit_creation_or_refund(budget):
    assert not budget.status()["available"]
    with pytest.raises(ProviderError):
        reserve(budget)
    assert not budget.path.exists()
    budget.configure(50_000_000)
    first = reserve(budget)
    assert first > 0
    restored = pilot_budget.PilotBudget(budget.path)
    restored.configure(50_000_000)
    assert restored.status()["reserved_nano_usd"] == first
    restored.configure(0)
    with pytest.raises(ProviderError):
        reserve(restored)
    assert restored.status()["reserved_nano_usd"] == first


def test_atomic_limit_across_workers(budget):
    budget.configure(5_000_000)
    def attempt(_):
        try:
            return reserve(budget)
        except ProviderError:
            return 0
    with ThreadPoolExecutor(max_workers=8) as pool:
        costs = list(pool.map(attempt, range(20)))
    state = budget.status()
    assert 0 < sum(costs) == state["reserved_nano_usd"] <= 5_000_000
    assert 0 in costs
    assert state["remaining_nano_usd"] < max(costs)


def test_unknown_expired_corrupt_and_excessive_fail_closed(budget, monkeypatch):
    with pytest.raises(ProviderError):
        budget.configure(50_000_001)
    budget.configure(50_000_000)
    with pytest.raises(ProviderError):
        budget.reserve("openai", "unknown", [], 10)
    monkeypatch.setattr(pilot_budget, "PRICE_VALID_THROUGH", date(2000, 1, 1))
    with pytest.raises(ProviderError, match="expired"):
        reserve(budget)
    monkeypatch.setattr(pilot_budget, "PRICE_VALID_THROUGH", date(2099, 1, 1))
    with sqlite3.connect(budget.path) as conn:
        conn.execute("DROP TABLE pilot")
    with pytest.raises(ProviderError):
        reserve(budget)
    with pytest.raises(ProviderError):
        budget.configure(50_000_000)


@pytest.mark.asyncio
async def test_real_sdk_adapter_blocks_before_transport_and_retains_failed_reservations(budget, monkeypatch):
    import httpx
    from pydantic import BaseModel

    from psyche.config import LLMConfig
    from psyche.llm.base import LLMMessage
    from psyche.llm.cloud import provider_for

    class Result(BaseModel):
        ok: bool

    monkeypatch.setenv("DEEPSEEK_API_KEY", "fictional-test-key")
    # This legacy reservation test uses an explicit in-process MockTransport.
    # Production shared admission is tested separately and never bypassed by environment flags.
    from psyche.llm import shared_admission
    monkeypatch.setattr(shared_admission, "reserve_pilot_transport", lambda *_: None)
    attempts = []

    def transport(request):
        attempts.append(request.url.host)
        # Fail after dispatch. SDK retry must stay disabled.
        return httpx.Response(429, json={"error": {"message": "synthetic rate limit"}})

    config = LLMConfig(provider="deepseek", model="deepseek-flash", max_retries=5)
    config._pilot_budget_path = budget.path
    messages = [LLMMessage(role="user", content="Fictional test.")]
    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        provider = provider_for(config, http_client=client)
        assert provider.max_retries == 0
        assert provider.client.max_retries == 0
        with pytest.raises(ProviderError):
            await provider.generate(messages, 0, 32)
        assert attempts == []
        budget.configure(50_000_000)
        previous = 0
        for mode in ("generation", "stream", "structured"):
            with pytest.raises(ProviderError):
                if mode == "generation":
                    await provider.generate(messages, 0, 32)
                elif mode == "stream":
                    async for _ in provider.stream(messages, 0, 32):
                        pass
                else:
                    await provider.generate_structured(messages, Result, 32)
            reserved = budget.status()["reserved_nano_usd"]
            assert reserved > previous
            previous = reserved
        assert attempts == ["api.deepseek.com"] * 3
        budget.configure(previous)
        with pytest.raises(ProviderError):
            await provider.generate(messages, 0, 32)
        assert len(attempts) == 3
        assert budget.status()["reserved_nano_usd"] == previous
        await provider.client.close()
