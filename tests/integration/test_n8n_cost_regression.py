"""CI-only cost comparison contracts, using authored rates and usage."""
from copy import deepcopy

import pytest

from integrations.n8n.connectors import monitoring_finops as finops
from integrations.n8n.connectors import monitoring_direct as direct


def report(tokens=1000):
    catalog = finops.validate_catalog({"schema_version": 1, "effective_at": "2026-01-01T00:00:00Z",
                                       "rates": [{"provider": "deepseek", "model": "model-test",
                                                  "input_usd_per_million": "2",
                                                  "output_usd_per_million": "4"}]})
    row = {"index": 0, "mode": "live", "logical_calls": 1, "provider": "deepseek",
           "requested_model": "model-test", "served_model": "model-test", "identity": "match",
           "probe": "generation", "status": "passed", "input_tokens": tokens, "output_tokens": 0,
           "usage_source": "reported", "retry_count": 0}
    return {"mode": "live", "fixture_only": False, "execution_status": "completed", "decision": "pass",
            "contract": {"mode": "live", "probes": ["generation"]}, "runner_sha256": "a" * 64,
            "planned_probes": 1, "logical_calls_observed": 1, "indeterminate_call_count": 0,
            "status_counts": {"passed": 1}, "groups": [],
            "finops": finops.summarize([row], catalog)}


def test_complete_identically_priced_workload_cost_delta():
    old, new = report(), report(1500)
    delta = finops.comparable_run_cost(new, old)
    assert delta["baseline_usd"] == 0.002
    assert delta["current_usd"] == 0.003
    assert delta["delta_usd"] == 0.001
    assert delta["delta_percent"] == 50
    assert delta["matched_probes"] == 1
    assert direct.evaluate_alert({"status": "success"}, {"output": new},
                                 [{"status": "success", "detail": {"output": old}}])["kind"] == "provider_cost_regression"
    assert direct.evaluate_alert({"status": "success"}, {"output": report(1300)},
                                 [{"status": "success", "detail": {"output": old}}]) is None


@pytest.mark.parametrize("change", ["fixture", "workload", "runner", "unknown", "failure", "price", "identity", "partial", "tampered"])
def test_missing_or_incompatible_evidence_is_not_a_regression(change):
    old, new = report(), deepcopy(report(1500))
    if change == "fixture":
        new["fixture_only"] = True
    elif change == "workload":
        new["contract"]["probes"] = ["streaming"]
    elif change == "runner":
        new["runner_sha256"] = "b" * 64
    elif change == "unknown":
        new["indeterminate_call_count"] = 1
    elif change == "failure":
        new["status_counts"] = {"failed": 1}
    elif change == "price":
        new["finops"]["pricing_version"] = "c" * 64
    elif change == "identity":
        new["finops"]["entries"][0].update(requested_model="another", served_model="another")
    elif change == "partial":
        new["finops"]["coverage"] = "partial"
    else:
        new["finops"]["estimated_cost_usd"] = 99
    assert finops.comparable_run_cost(new, old) is None


def test_zero_baseline_never_becomes_infinite_percent():
    result = finops.comparable_run_cost(report(), report(0))
    assert result["delta_usd"] == 0.002
    assert result["delta_percent"] is None

def test_native_finops_preserves_reported_usage_subsets_and_legacy_rows():
    from types import SimpleNamespace
    import pytest
    from integrations.n8n.connectors import monitoring_finops as finops, provider_benchmark as benchmark

    row = {"index": 0, "mode": "live", "logical_calls": 1, "provider": "deepseek",
           "requested_model": "model-test", "served_model": "model-test", "identity": "match",
           "probe": "generation", "status": "passed", "input_tokens": 1000, "output_tokens": 500,
           "usage_source": "reported", "retry_count": 0}
    provider = SimpleNamespace(last_usage={"prompt_tokens": 1000, "completion_tokens": 500,
                                          "prompt_cache_hit_tokens": 250, "prompt_cache_miss_tokens": 750,
                                          "completion_tokens_details": {"reasoning_tokens": 100}})
    benchmark.record_usage_details(row, provider)
    assert [row[k] for k in finops.USAGE_SUBSETS] == [250, 750, 100]
    ledger = finops.summarize([row], None)
    assert finops.validate_summary(ledger) == ledger
    legacy = {**ledger, "entries": [{k: v for k, v in ledger["entries"][0].items() if k not in finops.USAGE_SUBSETS}]}
    assert finops.validate_summary(legacy) == legacy
    for changes in ({"cached_input_tokens": 1001}, {"uncached_input_tokens": 800}, {"reasoning_output_tokens": 501}):
        with pytest.raises(ValueError):
            finops.validate_summary({**ledger, "entries": [{**ledger["entries"][0], **changes}]})
    assert ledger["estimated_cost_usd"] is None and ledger["actual_cost_usd"] is None

def test_cache_tiered_estimates_require_complete_reported_subsets():
    catalog = finops.validate_catalog({"schema_version": 1, "effective_at": "2026-01-01T00:00:00Z",
                                       "rates": [{"provider": "deepseek", "model": "model-test",
                                                  "input_usd_per_million": "2",
                                                  "cache_hit_input_usd_per_million": "0.5",
                                                  "output_usd_per_million": "4"}]})
    row = {"index": 0, "mode": "live", "logical_calls": 1, "provider": "deepseek",
           "requested_model": "model-test", "served_model": "model-test", "identity": "match",
           "probe": "generation", "status": "passed", "input_tokens": 1000, "output_tokens": 100,
           "cached_input_tokens": 400, "uncached_input_tokens": 600,
           "usage_source": "reported", "retry_count": 0}
    ledger = finops.summarize([row], catalog)
    assert ledger["estimated_cost_usd"] == 0.0018
    assert ledger["entries"][0]["pricing_method"] == "cache_tiered"
    assert ledger["actual_cost_usd"] is None
    assert finops.validate_summary(ledger) == ledger
    partial = finops.summarize([{**row, "cached_input_tokens": None}], catalog)
    assert partial["estimated_cost_usd"] is None and partial["coverage"] == "unavailable"
    with pytest.raises(ValueError):
        finops.validate_catalog({**catalog, "rates": [{**catalog["rates"][0], "cache_hit_input_usd_per_million": "3"}]})
