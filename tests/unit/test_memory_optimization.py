import asyncio
from copy import deepcopy
from types import SimpleNamespace

import pytest

from evals import memory_optimization as opt
from psyche.llm.shared_admission import Authority


def metrics():
    return {"valid_only_recall": 0.5, "unsupported_claim_count": 1,
            "false_quarantine_label_aligned_count": 1,
            "epistemic_preservation": {"claimant": {"rate": 0.8}},
            "operational_reliability": {"failed_requests": 0}}


def test_selection_requires_strict_improvement_without_regression():
    baseline = metrics()
    candidate = deepcopy(baseline)
    assert not opt.choose(baseline, candidate)
    candidate["valid_only_recall"] = 0.6
    assert opt.choose(baseline, candidate)
    candidate["epistemic_preservation"]["claimant"]["rate"] = 0.7
    assert not opt.choose(baseline, candidate)
    candidate["epistemic_preservation"]["claimant"]["rate"] = None
    assert not opt.choose(baseline, candidate)


@pytest.mark.asyncio
async def test_accounting_claims_and_cancellation(tmp_path, monkeypatch):
    class Raw:
        model = opt.MODEL
        last_structured_call = None

        async def generate_structured(self, messages, model, **kwargs):
            self.last_structured_call = {"served_model": opt.MODEL, "prompt_tokens": 100,
                                         "completion_tokens": 20}
            return SimpleNamespace(items=[])

    monkeypatch.setattr(opt, "RESULTS", tmp_path)
    ledger = Authority.provision(tmp_path / "ledger.sqlite3", opt.IDENTITY, pilot_nano=0,
                                 monitoring_micros=0, receipt=opt.IDENTITY, confirmed_quiescent=True)
    provider = opt.AccountedProvider(Raw(), ledger, "a" * 64, tmp_path / "usage.jsonl", "v1", "b" * 64)
    provider.begin_case()
    await provider.generate_structured([], type("ExtractionResult", (), {}), 512)
    assert provider.records[0]["estimated_cost_usd"] > 0
    assert provider.records[0]["actual_cost_usd"] is None
    assert ledger.status()["reserved_nano_usd"] > 0
    (tmp_path / "STOP").touch()
    with pytest.raises(asyncio.CancelledError):
        await provider.generate_structured([], type("ExtractionResult", (), {}), 512)
    assert len(provider.records) == 1
