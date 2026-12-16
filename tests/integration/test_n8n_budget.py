"""CI-only budget admission tests; no provider credentials or network."""
import json
import threading

import pytest

from integrations.n8n.connectors import monitoring_budget as budget
from integrations.n8n.connectors import monitoring_finops as finops
from integrations.n8n.connectors import provider_benchmark as benchmark


@pytest.fixture
def configured(tmp_path, monkeypatch):
    from psyche.llm import shared_admission
    # Legacy per-run/day calculations use fictional tariffs and an offline test
    # seam. The real shared authority separately enforces the cumulative cap.
    monkeypatch.setattr(shared_admission, "shared_native_quote", lambda *_: True)
    monkeypatch.setattr(shared_admission, "reserve_native_transport", lambda *_: None)
    monkeypatch.setattr(budget, "ROOT", tmp_path)
    monkeypatch.setattr(benchmark, "RUNS", tmp_path / "evals/results/n8n-provider")
    monkeypatch.setattr(benchmark, "ROOT", tmp_path)
    catalog = {"schema_version": 1, "effective_at": "2026-01-01T00:00:00Z",
               "rates": [{"provider": "deepseek", "model": "deepseek-flash",
                          "input_usd_per_million": "1", "output_usd_per_million": "2"}]}
    body = {"authorized": True, "catalog": catalog, "max_run_usd": 2, "max_daily_reserved_usd": 2}
    assert budget.settings(body)["configured"]
    return body


def plan(run_id="n8n-42-1760000000000"):
    return {"run_id": run_id, "mode": "live",
            "profiles": [{"id": "deepseek-flash", "provider": "deepseek", "model": "deepseek-flash", "thinking": False}],
            "probes": ["generation"], "repetitions": 1, "max_logical_probes": 1, "max_output_tokens": 128,
            "timeout_seconds": 30, "baseline_run_id": None, "minimum_success_rate": 0.95,
            "max_p95_increase_percent": 30}


def test_quote_reserve_and_fail_closed(configured):
    p = plan()
    catalog = finops.snapshot(budget.ROOT)
    quote = budget.quote(p)
    assert quote["allowed"] and quote["reservation_usd"] == 1.048832
    assert budget.state()["reserved_usd"] == 0
    res = budget.reserve(p, catalog)
    manifest = {"pricing_snapshot": catalog, "budget_reservation": res}
    budget.authorize_probe(p, manifest)
    assert budget.state()["reserved_usd"] == quote["reservation_usd"]
    assert not budget.quote(plan("n8n-43-1760000000000"))["allowed"]
    with pytest.raises(ValueError):
        budget.reserve(p, catalog)
    with pytest.raises(ValueError):
        budget.authorize_probe({**p, "max_output_tokens": 64}, manifest)
    with pytest.raises(ValueError):
        budget.authorize_probe(p, {**manifest, "budget_reservation": {}})
    budget.settings({**configured, "max_run_usd": 1})
    with pytest.raises(ValueError):
        budget.authorize_probe(p, manifest)


def test_unknown_provider_and_no_prices_fail_closed(configured):
    p = plan()
    assert not budget.quote({**p, "profiles": [{"id": "openai", "provider": "openai", "model": "unknown", "thinking": False}]})["allowed"]
    budget.path_for("n8n-pricing.json").unlink()
    assert not budget.quote(p)["allowed"]
    assert not budget.state()["configured"]


def test_parallel_reservations_cannot_overspend(configured):
    catalog = finops.snapshot(budget.ROOT)
    barrier = threading.Barrier(2)
    outcomes = []

    def attempt(run_id):
        barrier.wait()
        try:
            budget.reserve(plan(run_id), catalog)
            outcomes.append("accepted")
        except ValueError:
            outcomes.append("denied")

    threads = [threading.Thread(target=attempt, args=(f"n8n-{i}-1760000000000",)) for i in (42, 43)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)
    assert sorted(outcomes) == ["accepted", "denied"]
    assert budget.state()["reserved_usd"] == 1.048832


def test_connector_preparation_and_suspended_reservation(configured, monkeypatch):
    monkeypatch.setenv("PSYCHE_N8N_LIVE", "1")
    p = plan()
    monkeypatch.setattr(benchmark, "git_metadata", lambda: {"commit": "a" * 40, "dirty": False})
    benchmark.prepare(json.dumps(p).encode().hex())
    manifest = benchmark.read_json(benchmark.run_path(p["run_id"]) / "manifest.json")
    assert manifest["budget_reservation"]["reserved_usd"] == 1.048832
    budget.authorize_probe(p, manifest)
    budget.observe_probe(p, benchmark.jobs_for(p)[0], {"logical_calls": 1, "output_tokens": 129})
    with pytest.raises(ValueError, match="budget_reservation_invalid"):
        budget.authorize_probe(p, manifest)
    async def forbidden(*args):
        pytest.fail("unfunded probe reached provider")
    monkeypatch.setattr(benchmark, "live_probe", forbidden)
    row = benchmark.run_probe(p["run_id"], 0)
    assert row["status"] == "blocked" and row["logical_calls"] == 0


def test_cumulative_cap_survives_utc_day_change_and_policy_rewrite(configured, monkeypatch):
    # Synthetic tariffs only; actual provider rates are never assumed.
    catalog = {**configured["catalog"], "rates": [{**configured["catalog"]["rates"][0],
                                                 "input_usd_per_million": "0.02", "output_usd_per_million": "0.02"}]}
    policy = {**configured, "catalog": catalog, "max_run_usd": 0.05, "max_daily_reserved_usd": 0.05,
              "max_total_reserved_usd": 0.05}
    budget.settings(policy)
    catalog = finops.snapshot(budget.ROOT)
    first, second, third = (plan(f"n8n-{i}-1760000000000") for i in (42, 43, 44))
    monkeypatch.setattr(budget, "day", lambda: "2026-12-08")
    budget.reserve(first, catalog)
    monkeypatch.setattr(budget, "day", lambda: "2026-12-09")
    budget.reserve(second, catalog)
    budget.settings(policy)
    state = budget.state()
    assert state["reserved_usd"] < state["total_reserved_usd"] < 0.05
    quote = budget.quote(third)
    assert quote["allowed"] is False and quote["max_total_reserved_usd"] == 0.05
    with pytest.raises(ValueError, match="budget_limit_exceeded"):
        budget.reserve(third, catalog)

def test_capacity_warnings_and_cache_rates_never_reduce_reservation(configured):
    catalog = {**configured["catalog"], "rates": [{**configured["catalog"]["rates"][0],
                                                     "cache_hit_input_usd_per_million": "0.001"}]}
    policy = {**configured, "catalog": catalog, "max_total_reserved_usd": 2}
    budget.settings(policy)
    normalized = finops.snapshot(budget.ROOT)
    p = plan()
    q = budget.quote(p)
    assert q["reservation_usd"] == 1.048832
    assert q["bound_basis"] == "full_context_upper_bound"
    assert q["capacity"]["total_remaining_usd"] == 2
    assert q["capacity"]["total_after_forecast_usd"] == 0.951168
    budget.reserve(p, normalized)
    denied = budget.quote(plan("n8n-43-1760000000000"))
    assert not denied["allowed"]
    assert denied["capacity"]["warnings"] == ["daily", "cumulative"]
    assert denied["capacity"]["total_after_forecast_usd"] == 0
