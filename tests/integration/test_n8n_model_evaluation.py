"""CI-only native model evaluation safety and evidence tests."""
import json

import pytest

from integrations.n8n.connectors import monitoring_dispatch as dispatch
from integrations.n8n.connectors import monitoring_model_evaluation as model
from integrations.n8n.connectors import monitoring_workflows as workflows


@pytest.mark.parametrize("suite", sorted(model.SUITE_COUNTS))
def test_native_exports_and_frozen_case_counts(suite):
    kind = "eval-" + suite
    assert len(model.frozen(suite)[1]) == model.SUITE_COUNTS[suite]
    original = workflows.original(kind)
    assert workflows.classify(original) == kind
    assert any(n["name"] == "Execute Real Evaluation Cases" for n in original["nodes"])
    managed = workflows.make_workflow(kind, "psyche-monitor-" + "a" * 64, True)
    nodes = {n["name"]: n for n in managed["nodes"]}
    assert "Daily TextGenHub Evaluation" in nodes
    assert nodes["Execute Real Evaluation Cases"]["parameters"]["executeOnce"] is False
    assert "--suite=" + suite + " " in nodes["Plan Model Evaluation"]["parameters"]["jsCode"]
    assert "liveAuthorized" in nodes["Plan Model Evaluation"]["parameters"]["jsCode"]


def test_native_browser_authorization_is_fail_closed(monkeypatch):
    monkeypatch.delenv("PSYCHE_N8N_TEXTGENHUB", raising=False)
    monkeypatch.setattr(model, "configuration", lambda: pytest.fail("configuration read before authorization"))
    for suite in model.SUITE_COUNTS:
        with pytest.raises(ValueError, match="textgenhub_host_opt_in_required"):
            model.prepare(suite, "n8n-eval-" + suite + "-42-1760000000000")
        with pytest.raises(ValueError, match="textgenhub_host_opt_in_required"):
            dispatch.resolve("eval-" + suite, "offline", "42")
    monkeypatch.setenv("PSYCHE_N8N_TEXTGENHUB", "1")
    monkeypatch.delenv("PSYCHE_N8N_TEXTGENHUB_UNATTENDED", raising=False)
    with pytest.raises(ValueError, match="textgenhub_unattended_opt_in_required"):
        dispatch.resolve("eval-conversation", "offline", "42")


def test_case_projection_and_attempt_provenance():
    run_id = "n8n-eval-conversation-42-1760000000000"
    row = model.initial(run_id, 0)
    row["attempts"].append({"index": 0, "status": "indeterminate", "started_ms": 1000, "duration_ms": None})
    assert model.clean_case(row, run_id, 0)["attempts"][0]["status"] == "indeterminate"
    with pytest.raises(ValueError):
        model.clean_case({**row, "status": "completed", "duration_ms": 2}, run_id, 0)
    metric = {"name": "visible_response_coverage", "unit": "ratio", "evidence_class": "deterministic_assertion",
              "status": "measured", "value": 0.5, "aggregation": "weighted_ratio",
              "numerator": 1, "denominator": 2, "raw_response": "test-only"}
    clean = model.project_metrics([metric])
    assert "test-only" not in json.dumps(clean)
    with pytest.raises(ValueError):
        model.project_metrics([{**metric, "name": "private_arbitrary_content"}])
    with pytest.raises(ValueError):
        model.project_metrics([{**metric, "value": 2}])
    with pytest.raises(ValueError):
        model.run_path("conversation", "n8n-eval-consolidation-42-1760000000000")


def test_shared_exclusive_browser_lease(tmp_path, monkeypatch):
    monkeypatch.setattr(model, "ROOT", tmp_path)
    monkeypatch.setattr(model, "CLAIM", tmp_path / "evals/results/n8n-live-safety/active.json")
    claim = model.claim_path()
    claim.parent.mkdir(parents=True)
    model.exclusive(claim, {"run_id": "first"})
    with pytest.raises(FileExistsError):
        model.exclusive(claim, {"run_id": "second"})
    assert model.read(claim) == {"run_id": "first"}


def test_definitive_validation_failure_does_not_skip_other_cases():
    rid = "n8n-eval-conversation-42-1760000000000"
    row = model.initial(rid, 0, "failed")
    row["duration_ms"] = 20
    assert not model.may_continue(row)  # configuration/no-call failure
    row["attempts"] = [{"index": 0, "status": "returned", "started_ms": 1000, "duration_ms": 10}]
    assert model.may_continue(model.clean_case(row, rid, 0))
    row["attempts"][0].update(status="failed")
    assert not model.may_continue(model.clean_case(row, rid, 0))
    row["attempts"][0].update(status="indeterminate", duration_ms=None)
    assert not model.may_continue(model.clean_case(row, rid, 0))


@pytest.mark.parametrize("suite", sorted(model.SUITE_COUNTS))
def test_native_worker_success_path_with_ci_only_transport(suite, tmp_path, monkeypatch):
    """Actual adapters and worker state, fake transport in tests only.

    This does NOT establish browser sign-in, model quality, real embedding
    inference, or production run acceptance. No fake transport is present in
    the workflow exports or monitoring service.
    """
    import asyncio
    import re
    import sys
    from types import SimpleNamespace
    from evals.live_r3_harness import ScriptedExtractionProvider, ExtractionResult, VerificationBatchResponse
    from evals.providers import ScriptedConsolidationProvider, ScriptedMethodologyProvider
    from evals.longitudinal_r4_eval import ScriptedEmbeddingProvider
    from psyche.llm.base import LLMMessage
    from psyche.memory.consolidation import ConsolidationBatchResult
    from psyche.safety import SafetyAssessment

    entry, cases, _, _ = model.frozen(suite)
    dataset = json.loads(entry["dataset"].read_text(encoding="utf-8"))
    case = cases[0]
    source_config = model.ROOT / "config/default.yaml"
    (tmp_path / "config").mkdir()
    (tmp_path / "config/default.yaml").write_bytes(source_config.read_bytes())
    monkeypatch.setattr(model, "ROOT", tmp_path)
    monkeypatch.setattr(model, "RUNS", tmp_path / "evals/results/n8n-model-evaluations")
    monkeypatch.setattr(model, "CLAIM", tmp_path / "evals/results/n8n-live-safety/active.json")
    monkeypatch.setattr(model.benchmark, "git_metadata", lambda: {"commit": "a" * 40, "dirty": False})
    from integrations.n8n.connectors import monitoring_browser_lease as lease
    monkeypatch.setattr(lease, "browser_session_lock", lambda: "none_observed")
    monkeypatch.setenv("PSYCHE_N8N_TEXTGENHUB", "1")
    monkeypatch.setenv("PSYCHE_CLOUD_PROCESSING_ALLOWED", "true")
    monkeypatch.setenv("PSYCHE_EVAL_LIVE", "0")
    assert not model.configuration().llm.evaluation_telemetry.enabled
    assert model.configuration().llm.evaluation_telemetry.path is None
    if suite == "longitudinal-r4":
        from integrations.n8n.connectors import monitoring_retrieval as retrieval
        from psyche.memory import embeddings
        monkeypatch.setattr(retrieval, "model_digest", lambda: "b" * 64)
        monkeypatch.setattr(embeddings, "FastEmbedLocalProvider",
                            lambda **kwargs: ScriptedEmbeddingProvider(dataset))

    extraction = ScriptedExtractionProvider([dataset]) if suite in {"extraction-4vd", "extraction-4vr", "verification-r3"} else None
    consolidation = ScriptedConsolidationProvider(cases) if suite == "consolidation" else None
    methodology = ScriptedMethodologyProvider(case)
    schemas = {cls.__name__: cls for cls in (SafetyAssessment, ExtractionResult, VerificationBatchResponse, ConsolidationBatchResult)}
    observed = []

    def ask(prompt, **kwargs):
        assert kwargs["max_trials"] == 1
        assert kwargs["delete_chat"] is True
        assert "[RESPONSE LENGTH]" in prompt
        # The real browser adapter constructs this transcript; reconstruct the
        # test transport's message list without mocking the production adapter.
        text = prompt.split("\n\n[RESPONSE LENGTH]\n", 1)[0]
        parts = re.split(r"(?:\A|\n\n)\[(SYSTEM|USER|ASSISTANT|TOOL)\]\n", text)
        messages = [LLMMessage(role=role.casefold(), content=content)
                    for role, content in zip(parts[1::2], parts[2::2])]
        if "\nSchema: " not in prompt:
            observed.append("generation")
            return asyncio.run(methodology.generate(messages, 0, 100))
        schema = json.loads(prompt.rsplit("\nSchema: ", 1)[1])
        title = schema["title"]
        observed.append(title)
        if title == "SafetyAssessment":
            return SafetyAssessment(classification="ordinary_distress", evidence=[], uncertainty=0.1).model_dump_json()
        if title in {"ExtractionResult", "VerificationBatchResponse"}:
            assert extraction is not None
            return asyncio.run(extraction.generate_structured(messages, schemas[title])).model_dump_json()
        if title == "ConsolidationBatchResult":
            assert consolidation is not None
            return asyncio.run(consolidation.generate_structured(messages, ConsolidationBatchResult)).model_dump_json()
        pytest.fail("Unexpected response schema at native browser boundary")

    monkeypatch.setitem(sys.modules, "textgenhub", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "textgenhub.webui", SimpleNamespace(chatgpt=SimpleNamespace(ask=ask)))
    rid = "n8n-eval-" + suite + "-42-1760000000000"
    prepared = model.prepare(suite, rid)
    assert prepared["case_count"] == model.SUITE_COUNTS[suite]
    path, manifest = model.validate_manifest(suite, rid, active=True)
    file = model.case_file(path, 0, manifest["case_count"])
    model.exclusive(file, model.initial(rid, 0))
    model.worker(suite, rid, 0)
    row = model.clean_case(model.read(file), rid, 0)
    assert row["status"] == "completed", (suite, observed, row["status"])
    assert observed and len(observed) == len(row["attempts"])
    assert all(a["status"] == "returned" for a in row["attempts"])
    assert len({a["invocation_id"] for a in row["attempts"]}) == len(observed)
    if suite == "verification-r3":
        assert "VerificationBatchResponse" in observed
    report = model.project(suite, rid)
    assert report["counts"]["completed"] == 1 and report["counts"]["unobserved"] == manifest["case_count"] - 1
    assert report["browser_cost"]["observed_invocations"] == len(observed)
    assert report["browser_cost"]["actual_cost_usd"] is None
    assert report["browser_cost"]["reported_input_tokens"] is None
    assert report["browser_cost"]["estimated_cost_usd"] is None
    assert report["metrics"]
    assert "raw_response" not in json.dumps(report)
    if manifest["case_count"] == 1:
        result = model.finalize(suite, rid)
        assert result["execution_status"] == "completed" and not model.claim_path().exists()


def test_compatible_observed_model_quality_and_latency_alerts():
    from integrations.n8n.connectors import monitoring_direct as direct

    def report(value=0.8, **changes):
        metric = {"name": "extraction_label_aligned_recall", "unit": "ratio",
                  "evidence_class": "automated_proxy", "aggregation": "weighted_ratio",
                  "status": "measured", "value": value, "observations": 60,
                  "expected_observations": 60, "missing_observations": 0}
        return {"schema_version": 1, "workflow_id": "model-evaluation", "mode": "live",
                "fixture_only": False, "execution_status": "completed", "decision": "measured",
                "suite": "extraction-4vd", "dataset_sha256": "a" * 64,
                "prompt_bundle_sha256": "b" * 64, "runner_sha256": "c" * 64,
                "evaluator_version": "v1", "model_sha256": None, "case_count": 60,
                "provider": "textgenhub.chatgpt", "output_control": "advisory",
                "output_token_target": 1500, "max_case_attempts": 80, "max_run_attempts": 600,
                "source": {"commit": "d" * 40, "dirty": False}, "counts": {"completed": 60},
                "browser_cost": {"failed_invocations": 0, "indeterminate_invocations": 0},
                "metrics": [metric], **changes}

    current, previous = report(0.7), report(0.8)
    assert direct.model_evaluation_regression(current, previous)["kind"] == "model_evaluation_quality_change"
    assert direct.evaluate_alert({"status": "success"}, {"output": current},
                                 [{"status": "success", "detail": {"output": previous}}])["kind"] == "model_evaluation_quality_change"
    assert direct.model_evaluation_regression(previous, current) is None
    assert direct.model_evaluation_regression(current, report(0.8, fixture_only=True)) is None
    assert direct.model_evaluation_regression(current, report(0.8, runner_sha256="e" * 64)) is None
    assert direct.model_evaluation_regression(current, report(0.8, source={"dirty": True})) is None
    assert direct.model_evaluation_regression(current, report(0.8, execution_status="incomplete")) is None
    assert direct.model_evaluation_regression(current, report(0.8, browser_cost={"failed_invocations": 0, "indeterminate_invocations": 1})) is None
    assert direct.model_evaluation_regression(current, report(metrics=[{**previous["metrics"][0], "status": "partial"}])) is None
    assert direct.model_evaluation_regression(current, report(metrics=[{**previous["metrics"][0], "observations": 59}])) is None
    latency = {**current["metrics"][0], "name": "extraction_case_latency_ms", "unit": "ms",
               "evidence_class": "measured", "aggregation": "mean", "value": 131}
    assert direct.model_evaluation_regression(report(metrics=[latency]),
                                             report(metrics=[{**latency, "value": 100}]))["kind"] == "model_evaluation_latency_change"
    assert direct.model_evaluation_regression(report(metrics=[{**latency, "value": 130}]),
                                             report(metrics=[{**latency, "value": 100}])) is None

def test_native_worker_retains_safe_failure_stage_and_denies_another_call(tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace

    suite = "conversation-r1"
    source_config = model.ROOT / "config/default.yaml"
    (tmp_path / "config").mkdir()
    (tmp_path / "config/default.yaml").write_bytes(source_config.read_bytes())
    monkeypatch.setattr(model, "ROOT", tmp_path)
    monkeypatch.setattr(model, "RUNS", tmp_path / "evals/results/n8n-model-evaluations")
    monkeypatch.setattr(model, "CLAIM", tmp_path / "evals/results/n8n-live-safety/active.json")
    monkeypatch.setattr(model.benchmark, "git_metadata", lambda: {"commit": "a" * 40, "dirty": False})
    from integrations.n8n.connectors import monitoring_browser_lease as lease
    monkeypatch.setattr(lease, "browser_session_lock", lambda: "none_observed")
    monkeypatch.setenv("PSYCHE_N8N_TEXTGENHUB", "1")
    monkeypatch.setenv("PSYCHE_CLOUD_PROCESSING_ALLOWED", "true")
    calls = []

    class BrowserFailure(RuntimeError):
        stage = "deletion"
        failure_class = "unknown"

    def ask(_prompt, **kwargs):
        calls.append(kwargs)
        raise BrowserFailure("SYNTHETIC_PRIVATE")

    def invoke(_suite, _index, _config, counted_ask, _work):
        with pytest.raises(RuntimeError, match="browser_evaluation_request_failed"):
            counted_ask("synthetic", max_trials=1)
        with pytest.raises(RuntimeError, match="browser_evaluation_boundary_denied"):
            counted_ask("synthetic", max_trials=1)
        return []

    monkeypatch.setitem(sys.modules, "textgenhub", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "textgenhub.webui", SimpleNamespace(chatgpt=SimpleNamespace(ask=ask)))
    monkeypatch.setattr(model, "invoke_suite", invoke)
    rid = "n8n-eval-conversation-r1-42-1760000000000"
    model.prepare(suite, rid)
    path, manifest = model.validate_manifest(suite, rid, active=True)
    file = model.case_file(path, 0, manifest["case_count"])
    model.exclusive(file, model.initial(rid, 0))
    model.worker(suite, rid, 0)
    row = model.clean_case(model.read(file), rid, 0)
    assert len(calls) == 1 and len(row["attempts"]) == 1
    assert row["status"] == "failed" and row["attempts"][0]["status"] == "failed"
    assert row["attempts"][0]["failure_stage"] == "deletion"
    assert row["attempts"][0]["failure_class"] == "unknown"
    assert not model.may_continue(row) and model.claim_path().exists()
    assert "SYNTHETIC_PRIVATE" not in json.dumps(model.project(suite, rid))
    with pytest.raises(ValueError):
        model.clean_case({**row, "attempts": [{**row["attempts"][0], "failure_class": "SYNTHETIC_PRIVATE"}]}, rid, 0)


def test_memory_quality_label_metrics_separate_from_semantic_support():
    from types import SimpleNamespace
    from evals.live_r3_harness import _evaluate_case

    label = {"statement": "I worry", "evidence_quote": "I worry", "category": "emotion",
             "epistemic_status": "reported", "claimant": "user"}
    tracker = SimpleNamespace(extracted_chunks=[[{**label, "category": "other", "claimant": "assistant"}]],
                              verified_candidates=set(), calls=[], usage_totals=lambda: {})
    report = _evaluate_case({"text": "I worry", "expected_memories": [label]}, [], [], [], tracker, 1)
    assert report["matched_category"] == {"correct": 0, "eligible": 1}
    assert report["matched_epistemic"] == {"correct": 0, "eligible": 1}
    assert report["valid_evidence_matched_claims"] == 1
    assert sum(report["verification_verdicts"].values()) == 0
    assert model.project_metrics([{"name": "semantic_claim_support", "unit": "ratio",
                                  "evidence_class": "human_review", "value": None,
                                  "status": "missing"}])[0]["value"] is None


@pytest.mark.parametrize("state", ["running", "waiting", "success"])
@pytest.mark.parametrize("evidence", ["not_available", "restricted", "ci_fixture_excluded"])
def test_missing_native_terminal_report_alert(state, evidence):
    from integrations.n8n.connectors import monitoring_direct as direct

    alert = direct.evaluate_alert({"status": state}, {"output": None, "output_state": evidence}, [])
    if state == "success" and evidence == "not_available":
        assert alert["kind"] == "terminal_evidence_missing"
    else:
        assert alert is None
