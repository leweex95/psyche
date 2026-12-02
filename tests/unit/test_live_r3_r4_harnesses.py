import asyncio
import json
from types import SimpleNamespace

import pytest

from psyche.config import load_config
from psyche.llm.cloud import StructuredOutputError

from evals import live_r3_harness as r3
from evals import live_r4_harness as r4


def _r3_dataset():
    case = {
        "id": "offline-001",
        "language": "en",
        "source_type": "session_message",
        "text": "I often take a short walk after work.",
        "expected_memories": [{
            "statement": "I often take a short walk after work.",
            "evidence_quote": "I often take a short walk after work",
            "category": "behavior",
            "claimant": "user",
            "epistemic_status": "user_reported",
            "source_stance": "asserted",
            "extraction_certainty": "clear",
            "recurrence": "recurring",
        }],
        "forbidden_statements": [],
    }
    return {"dataset": "offline-r3", "cases": [case]}


def test_r3_provider_selection_and_report_cannot_label_scripted_as_live(monkeypatch):
    config = SimpleNamespace(privacy=SimpleNamespace(cloud_processing_allowed=True), llm=object())
    live_provider = SimpleNamespace(provider_id="configured-test-provider", model="test-model")
    calls = []
    monkeypatch.setattr(r3, "provider_for", lambda llm: calls.append(llm) or live_provider)

    assert r3._select_provider(False, config, [_r3_dataset()]).is_scripted is True
    assert r3._select_provider(True, config, [_r3_dataset()]) is live_provider
    assert calls == [config.llm]
    assert r3._provider_info(live_provider, "configured", "live") == {
        "execution_mode": "live",
        "provider_id": "configured-test-provider",
        "model": "test-model",
        "provider_class": "SimpleNamespace",
    }
    scripted_info = r3._provider_info(r3.ScriptedExtractionProvider([_r3_dataset()]), "configured", "live")
    assert scripted_info["execution_mode"] == "scripted"
    assert scripted_info["provider_id"] == "scripted-dataset"
    monkeypatch.setattr(r3, "provider_for", lambda *_: r3.ScriptedExtractionProvider([_r3_dataset()]))
    with pytest.raises(RuntimeError, match="refusing to misreport"):
        r3._select_provider(True, config, [_r3_dataset()])


def test_r3_live_selection_respects_privacy_gate():
    config = SimpleNamespace(privacy=SimpleNamespace(cloud_processing_allowed=False), llm=object())
    try:
        r3._select_provider(True, config, [_r3_dataset()])
    except PermissionError as exc:
        assert "cloud processing is disabled" in str(exc)
    else:
        raise AssertionError("Live provider selection bypassed cloud-processing privacy gate.")


def test_r3_production_extraction_and_verification_offline(tmp_path):
    dataset = _r3_dataset()
    config = load_config()
    provider = r3.TrackedProvider(r3.ScriptedExtractionProvider([dataset]))
    result = asyncio.run(r3._run_dataset(
        dataset, tmp_path / "dataset.json", tmp_path / "db", "full_verification", provider, config,
    ))

    case = result["cases"]["offline-001"]
    assert result["execution_mode"]["execution_mode"] == "scripted"
    assert result["metrics"]["case_count"] == 1
    assert result["metrics"]["valid_only_recall"] == 1.0
    assert result["metrics"]["claim_support"]["verification_verdicts"]["supported"] == 1
    assert case["persisted_pending_review_count"] == 1
    assert case["usage"]["requests"] == 2
    assert case["unsupported_claim_count"] == 0


def test_r4_provider_selection_and_scripted_report_identity(monkeypatch):
    config = SimpleNamespace(privacy=SimpleNamespace(cloud_processing_allowed=True), llm=object())
    live_provider = SimpleNamespace(provider_id="configured-test-provider", model="test-model")
    calls = []
    monkeypatch.setattr(r4, "provider_for", lambda llm: calls.append(llm) or live_provider)

    assert r4._select_provider(False, config).is_scripted is True
    assert r4._select_provider(True, config) is live_provider
    assert calls == [config.llm]
    assert r4._provider_info(live_provider, "configured", "live")["provider_id"] == "configured-test-provider"
    scripted_info = r4._provider_info(r4.ScriptedConversationProvider(), "configured", "live")
    assert scripted_info["execution_mode"] == "scripted"
    assert scripted_info["provider_id"] == "scripted-r4"
    monkeypatch.setattr(r4, "provider_for", lambda *_: r4.ScriptedConversationProvider())
    with pytest.raises(RuntimeError, match="refusing to misreport"):
        r4._select_provider(True, config)


def test_r4_variant_configuration_isolation():
    base = load_config()
    base.safety.enabled = True
    base.retrieval.semantic_enabled = True
    base.extraction.async_enabled = True
    base.longitudinal.enabled = False

    enabled = r4._config(True, base)
    disabled = r4._config(False, base)

    assert enabled is not disabled
    assert enabled.longitudinal.enabled is True
    assert disabled.longitudinal.enabled is False
    assert enabled.longitudinal is not disabled.longitudinal
    assert base.safety.enabled is True
    assert base.retrieval.semantic_enabled is True
    assert base.extraction.async_enabled is True


def test_r4_production_turn_generates_scripted_response_and_integrity_report(tmp_path):
    dataset = {
        "vectors": {"prior": [1.0, 0.0], "query": [1.0, 0.0]},
        "sessions": [{
            "id": "S-test",
            "language": "en",
            "query": "This concern came up again.",
            "query_vector": "query",
            "items": [{
                "id": "concern-test",
                "category": "unresolved_concern",
                "content": "A synthetic concern is active.",
                "status": "active",
                "epistemic": "user_reported",
                "vector": "prior",
            }],
            "expected_relevant": ["concern-test"],
            "expected_excluded": [],
        }],
    }
    config = load_config()
    results = {}
    for enabled in (True, False):
        results[enabled] = asyncio.run(r4._run_variant(
            dataset, tmp_path / f"variant-{enabled}", enabled, config,
            r4.ScriptedConversationProvider(),
        ))
        assert results[enabled]["provider"]["execution_mode"] == "scripted"
        assert results[enabled]["embedding_provider"]["execution_mode"] == "scripted"
        assert results[enabled]["metrics"]["response_count"] == 1
        assert results[enabled]["cases"]["S-test"]["assistant_response"]
    assert results[True]["metrics"]["relevant_recall"] == 1.0
    assert results[True]["cases"]["S-test"]["context"]["retrieved_item_ids_present_in_production_prompt"] == ["concern-test"]
    assert results[False]["cases"]["S-test"]["context"]["retrieved_item_ids_present_in_production_prompt"] == []


def test_r3_offline_main_report_integrity(tmp_path, monkeypatch):
    data_dir = tmp_path / "db"
    output = tmp_path / "r3-report.json"
    review_output = tmp_path / "r3-review.json"

    async def fake_run(dataset, path, run_dir, mode, provider, config):
        return {
            "execution_mode": r3._provider_info(provider, config.llm.provider, "scripted"),
            "metrics": {"case_count": 1},
            "cases": {},
        }

    monkeypatch.setattr(r3, "_run_dataset", fake_run)
    monkeypatch.setattr(r3, "provider_for", lambda *_: (_ for _ in ()).throw(AssertionError("live provider used")))
    assert r3.main([
        "--data-dir", str(data_dir), "--output", str(output),
        "--human-review-output", str(review_output),
    ]) == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["acceptance_claimed"] is False
    assert report["comparison_complete"] is True
    assert report["providers_by_variant"]["no_verification/extraction_dataset"]["execution_mode"] == "scripted"
    assert report["providers_by_variant"]["full_verification/extraction_heldout_4vr"]["execution_mode"] == "scripted"
    review = json.loads(review_output.read_text(encoding="utf-8"))
    assert set(review["extraction_dataset"]) == set(r3.MODES)


class _TelemetryProvider:
    """Raw provider double that publishes the production telemetry contract."""

    is_scripted = True
    provider_id = "telemetry-fake"
    model = "requested-model"

    def __init__(self):
        self.last_usage = None
        self.last_structured_call = None
        self.last_served_model = None
        self.last_finish_reason = None

    async def generate_structured(self, messages, response_model):
        self.last_served_model = "served-model"
        self.last_finish_reason = "stop"
        self.last_structured_call = {
            "requested_model": "requested-model",
            "served_model": "served-model",
            "finish_reason": "stop",
            "prompt_tokens": 120,
            "completion_tokens": 30,
            "total_tokens": 150,
            "latency_ms": 42.5,
            "attempts": 1,
            "validation_failures": ["items:too_short"],
            "validation_ok": False,
            "cost_usd": None,
        }
        raise StructuredOutputError("items:too_short")


def test_r3_harness_records_per_request_telemetry_and_verifier_retries():
    tracked = r3.TrackedProvider(_TelemetryProvider())

    try:
        asyncio.run(tracked.generate_structured([], r3.VerificationBatchResponse))
    except StructuredOutputError:
        pass

    request = tracked.calls[0]
    assert request["kind"] == "verification"
    assert request["requested_model"] == "requested-model"
    assert request["served_model"] == "served-model"
    assert request["finish_reason"] == "stop"
    assert (request["prompt_tokens"], request["completion_tokens"], request["total_tokens"]) == (120, 30, 150)
    assert request["latency_ms"] == 42.5
    assert request["contract_failures"] == ["items:too_short"]
    assert request["contract_failure"] is True
    assert request["succeeded"] is False

    tracked.attach_verifier_attempts([{
        "verifier_attempt": 2,
        "retry_count": 1,
        "candidate_indices": [0, 1],
        "contract_error": "items:too_short",
    }])
    assert request["verifier_attempt"] == 2
    assert request["retry_count"] == 1
    assert request["candidate_indices"] == [0, 1]
    assert request["contract_error"] == "items:too_short"
    usage = tracked.usage_totals()
    assert usage["contract_failed_requests"] == 1
    assert usage["verifier_retried_requests"] == 1
    assert usage["verifier_retries"] == 1


def test_r3_case_metrics_separate_selective_bypasses_from_semantic_support():
    quote = "I often take a short walk after work."
    case = {
        "id": "synthetic-telemetry",
        "text": quote,
        "expected_memories": [{
            "statement": quote, "evidence_quote": quote,
            "category": "behavior", "claimant": "user",
        }],
    }
    tracker = r3.TrackedProvider(_TelemetryProvider())
    tracker.extracted_chunks = [[{
        "statement": quote, "evidence_quote": quote, "category": "behavior", "claimant": "user",
    }]]
    tracker.verified_candidates = {(0, 0)}
    audits = [{"chunk_index": 0, "candidate_index": 0, "verdict": "supported", "reasons": []}]

    result = r3._evaluate_case(case, [], audits, [], tracker, 10.0)

    first = result["candidates"][0]
    assert first["provider_verified"] is True
    assert first["verification_kind"] == "semantic_provider_verdict"
    assert first["semantic_support_claimed"] is True
    kinds = result["verification_kinds"]
    assert kinds["semantic_provider_verdict"] == 1
    assert kinds["selective_bypass_unverified"] == 0
    assert result["verification_verdicts"]["supported"] == 1
    assert result["all_audit_verdicts_including_unverified_bypasses"]["supported"] == 1


def test_r3_case_metrics_flag_selective_bypass_and_contract_failure():
    quote = "I often take a short walk after work."
    case = {"id": "synthetic-bypass", "text": quote, "expected_memories": []}
    tracker = r3.TrackedProvider(_TelemetryProvider())
    tracker.extracted_chunks = [[{
        "statement": quote, "evidence_quote": quote, "category": "behavior", "claimant": "user",
    }, {
        "statement": quote, "evidence_quote": quote, "category": "behavior", "claimant": "user",
    }]]
    tracker.verified_candidates = set()
    audits = [
        {"chunk_index": 0, "candidate_index": 0, "verdict": "supported", "reasons": []},
        {"chunk_index": 0, "candidate_index": 1, "verdict": "indeterminate",
         "reasons": ["verification contract failure after 7 attempt(s): items:too_short"]},
    ]

    result = r3._evaluate_case(case, [], audits, [], tracker, 10.0)

    assert result["candidates"][0]["verification_kind"] == "selective_bypass_unverified"
    assert result["candidates"][0]["semantic_support_claimed"] is False
    assert result["candidates"][1]["verification_kind"] == "contract_failure"
    assert result["verification_kinds"]["selective_bypass_unverified"] == 1
    assert result["verification_kinds"]["contract_failure"] == 1
    assert result["verification_verdicts"]["supported"] == 0
    assert result["all_audit_verdicts_including_unverified_bypasses"]["supported"] == 1
    assert result["unsupported_claim_count"] == 0


def test_r4_offline_main_report_integrity(tmp_path, monkeypatch):
    output = tmp_path / "r4-report.json"
    review_output = tmp_path / "r4-review.json"

    async def fake_run(dataset, data_dir, enabled, base_config, provider):
        return {
            "provider": r4._provider_info(provider, base_config.llm.provider, "scripted"),
            "metrics": {"response_count": 25},
        }

    monkeypatch.setattr(r4, "_run_variant", fake_run)
    monkeypatch.setattr(r4, "provider_for", lambda *_: (_ for _ in ()).throw(AssertionError("live provider used")))
    assert r4.main([
        "--data-dir", str(tmp_path / "db"),
        "--output", str(output), "--human-review-output", str(review_output),
    ]) == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["acceptance_claimed"] is False
    assert report["comparison_complete"] is True
    assert report["variants"]["on"]["provider"]["execution_mode"] == "scripted"
    assert report["variants"]["off"]["provider"]["execution_mode"] == "scripted"
