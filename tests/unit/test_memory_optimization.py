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


def test_case_diagnostics_excludes_source_text():
    case = {"id": "synthetic-1", "expected_memories": [
        {"statement": "A", "evidence_quote": "B"}]}
    result = {"candidates": [{"matched_expected_claim": False, "statement": "A", "evidence_quote": "C"}],
              "expected_claim_count": 1, "matched_expected_claims": 0,
              "valid_evidence_matched_claims": 0, "candidate_count": 1,
              "matched_category": {"correct": 0, "eligible": 0},
              "epistemic_preservation": {}, "verification_kinds": {}}
    diagnostic = opt.diagnose_case(case, result)
    assert diagnostic["alignment_mismatches"] == {"statement_only": 1, "quote_only": 0, "neither": 0}
    assert "statement" not in diagnostic


@pytest.mark.asyncio
async def test_cached_usage_priced_at_versioned_rate(tmp_path, monkeypatch):
    class Raw:
        model = opt.MODEL
        last_structured_call = None

        async def generate_structured(self, messages, model, **kwargs):
            self.last_structured_call = {"served_model": opt.MODEL, "prompt_tokens": 100,
                "completion_tokens": 20, "cached_input_tokens": 80, "uncached_input_tokens": 20}
            return SimpleNamespace(items=[])

    monkeypatch.setattr(opt, "RESULTS", tmp_path)
    ledger = Authority.provision(tmp_path / "ledger.sqlite3", opt.IDENTITY, pilot_nano=0,
                                 monitoring_micros=0, receipt=opt.IDENTITY, confirmed_quiescent=True)
    provider = opt.AccountedProvider(Raw(), ledger, "a" * 64, tmp_path / "usage.jsonl", "v1", "b" * 64)
    provider.begin_case()
    await provider.generate_structured([], type("ExtractionResult", (), {}), 512)
    row = provider.records[0]
    assert row["cost_method"] == "cache_tiered"
    assert row["estimated_cost_usd"] == pytest.approx((80 * 0.006 + 20 * 0.30 + 20 * 1.20) / 1e6)
    assert row["pricing_version"]


def test_selection_ignores_only_fields_without_labels():
    baseline = metrics()
    candidate = deepcopy(baseline)
    baseline["epistemic_preservation"]["uncertainty"] = {"rate": None, "eligible": 0}
    candidate["epistemic_preservation"]["uncertainty"] = {"rate": None, "eligible": 0}
    candidate["valid_only_recall"] = 0.6
    assert opt.choose(baseline, candidate)
    candidate["epistemic_preservation"]["uncertainty"]["eligible"] = 1
    assert not opt.choose(baseline, candidate)


def test_frozen_selection_rejects_changed_evidence(tmp_path, monkeypatch):
    import hashlib
    import json

    directory = tmp_path / "evals/experiments"
    directory.mkdir(parents=True)
    dataset = tmp_path / "development.json"
    dataset.write_bytes(b"synthetic development")
    dataset_hash = hashlib.sha256(dataset.read_bytes()).hexdigest()
    evidence = {"plan": {"dataset_sha256": dataset_hash}, "metrics": {opt.EXTRACTION_PROMPT_V83: {}},
                "selection": {"selected_prompt": opt.EXTRACTION_PROMPT_V83}}
    raw = json.dumps(evidence).encode()
    name = "memory-iteration-123.json"
    (directory / name).write_bytes(raw)
    blob = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
    (directory / "memory-selection-v1.json").write_text(json.dumps({
        "selected_prompt": opt.EXTRACTION_PROMPT_V83, "evidence_file": name,
        "evidence_git_blob_sha": blob, "development_dataset_sha256": dataset_hash}))
    monkeypatch.setattr(opt, "ROOT", tmp_path)
    monkeypatch.setattr(opt, "FROZEN_DATASET", dataset)
    assert opt.frozen_prompt() == opt.EXTRACTION_PROMPT_V83
    (directory / name).write_bytes(raw + b" ")
    with pytest.raises(ValueError, match="Invalid frozen development selection"):
        opt.frozen_prompt()
