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
async def test_private_provider_dispatches_without_monetary_configuration(monkeypatch):
    import httpx
    from psyche.config import LLMConfig
    from psyche.llm.base import LLMMessage
    from psyche.llm.cloud import provider_for
    monkeypatch.setenv("DEEPSEEK_API_KEY", "synthetic-key")
    attempts = []
    def transport(request):
        attempts.append(request.url.host)
        return httpx.Response(429, json={"error": {"message": "synthetic rate limit"}})
    config = LLMConfig(provider="deepseek", model="deepseek-flash", max_retries=5)
    config._private_pilot = True
    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        provider = provider_for(config, http_client=client)
        assert provider.max_retries == 0
        with pytest.raises(ProviderError):
            await provider.generate([LLMMessage(role="user", content="Fictional test.")], 0, 32)
        assert attempts == ["api.deepseek.com"]
        await provider.client.close()
