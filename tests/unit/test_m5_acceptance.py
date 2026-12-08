"""M5 scope, isolation and real controlled smoke path."""
import json
import os
import sys
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from evals import m5_acceptance, unified
from evals.providers import InstrumentedProvider
from psyche.config import Config, OperationLLMConfig
from psyche.evaluation.runner import EvaluationError
from psyche.llm.base import LLMMessage, build_request, request_provider
from psyche.llm.textgenhub import TextgenhubChatGPTProvider


def test_fixed_samples_use_frozen_inputs_and_cover_relationship_classes():
    for suite, ids in unified.M5_CASE_IDS.items():
        cases = unified.load_dataset(unified.SUITES[suite]["dataset"], suite)
        selected = unified.m5_cases(suite, cases)
        assert tuple(case["id"] for case in selected) == ids
        assert len(ids) == len(set(ids))
    selected = unified.m5_cases("consolidation", unified.load_dataset(
        unified.SUITES["consolidation"]["dataset"], "consolidation",
    ))
    assert {case["expected_classification"] for case in selected} == {
        "DUPLICATE", "REFINEMENT", "RELATED", "CONTRADICTION", "EVOLUTION", "DISTINCT", "UNCERTAIN",
    }


@pytest.mark.parametrize("provider", unified.M5_MODELS)
def test_profile_isolates_all_destinations_and_preserves_original(provider):
    base = Config()
    base.llm.operations["safety"] = OperationLLMConfig(provider="vio", model="agent")
    base.extraction.async_enabled = True
    cfg = unified.m5_config(base, provider)
    assert base.llm.operations["safety"].provider == "vio"
    assert base.extraction.async_enabled
    assert not cfg.extraction.async_enabled and not cfg.retrieval.semantic_enabled
    assert not cfg.llm.http_adapters and not cfg.llm.evaluation_telemetry.enabled
    assert cfg.llm.max_retries == 0
    assert set(cfg.llm.operations) == {"conversation", "safety", "extraction", "verification", "consolidation"}
    for op in cfg.llm.operations.values():
        assert op.provider == provider and op.max_retries == 0
        assert op.model == (None if provider == "textgenhub.chatgpt" else "deepseek-flash")
        assert op.output_budget_policy == ("advisory" if provider == "textgenhub.chatgpt" else "required")
    with pytest.raises(EvaluationError):
        unified.m5_config(base, "vio")
    base.privacy.cloud_processing_allowed = False
    with pytest.raises(EvaluationError):
        unified.m5_config(base, provider)


@pytest.mark.asyncio
async def test_textgenhub_evaluation_preserves_schema_and_advisory_target(monkeypatch):
    prompts = []

    def ask(prompt, **kwargs):
        prompts.append(prompt)
        return '{"ok":true}'

    provider = TextgenhubChatGPTProvider(ask=ask)
    monkeypatch.setattr(unified, "provider_for", lambda *_a, **_kw: provider)
    config = unified.m5_config(Config(), "textgenhub.chatgpt")
    wrapped = InstrumentedProvider(unified._evaluation_provider(config, "extraction"))

    class Probe(BaseModel):
        ok: bool

    request = build_request(wrapped, [LLMMessage(role="user", content="Synthetic")],
                            response_model=Probe, max_output_tokens=73)
    assert request.output_budget_policy == "advisory"
    result = await request_provider(wrapped, request)
    assert result.structured.ok
    assert "approximately 73 output tokens" in prompts[0]
    assert '"ok"' in prompts[0]
    assert wrapped.requests == 1


@pytest.mark.parametrize("extra", [
    ["--provider", "vio", "--live-provider"],
    ["--provider", "deepseek", "--model", "different-model", "--live-provider"],
    ["--provider", "deepseek", "--live-provider", "--max-requests", "1000"],
    ["--provider", "deepseek", "--live-provider", "--generation-parameters", '{"max_output_tokens":9000}'],
    ["--provider", "deepseek", "--live-provider", "--dataset", "evals/consolidation_dataset.json"],
])
def test_m5_scope_refuses_expansion_before_provider_creation(monkeypatch, tmp_path, extra):
    monkeypatch.setenv("PSYCHE_EVAL_LIVE", "1")
    monkeypatch.setattr(unified, "provider_for", lambda *_a, **_kw: pytest.fail("No provider construction"))
    assert unified.main(["--m5-smoke", "--suite", "consolidation", "--run-dir", str(tmp_path / "run"), *extra],
                        config_override=Config()) == 2


def test_m5_live_gate_requires_explicit_host_opt_in(monkeypatch, tmp_path):
    monkeypatch.delenv("PSYCHE_EVAL_LIVE", raising=False)
    monkeypatch.setattr(unified, "provider_for", lambda *_a, **_kw: pytest.fail("No provider construction"))
    assert unified.main(["--m5-smoke", "--suite", "extraction-4vr", "--provider", "deepseek",
                         "--live-provider", "--run-dir", str(tmp_path / "run")], config_override=Config()) == 2


def test_failed_capability_probe_does_not_send_followup_requests(monkeypatch, tmp_path):
    async def probe(_config):
        return {"ready": False}
    monkeypatch.setattr(m5_acceptance, "probe_all", probe)
    monkeypatch.setattr(unified, "main", lambda *_a, **_kw: pytest.fail("Failed provider probe must stop profile"))
    result = m5_acceptance.run_profile("deepseek", Config(), tmp_path, live=True, allow_paid=True)
    assert result["status"] == "provider_probe_failed"
    assert not result["suites"]


def test_local_launcher_uses_existing_credential_loader_without_database(monkeypatch, tmp_path):
    monkeypatch.setattr(unified, "EVALS_ROOT", tmp_path)
    monkeypatch.delenv("PSYCHE_EVAL_LIVE", raising=False)
    closed = []

    def app(*, database):
        with pytest.raises(EvaluationError):
            database()
        return SimpleNamespace(base_config=Config, close=lambda: closed.append(True))

    def run(provider, base, run_dir, *, live, allow_paid=False):
        assert provider == "deepseek" and live and allow_paid
        assert os.environ["PSYCHE_EVAL_LIVE"] == "1"
        return {"status": "smoke_completed", "suites": {}}

    monkeypatch.setattr(m5_acceptance, "RemoteApplication", app)
    monkeypatch.setattr(m5_acceptance, "run_profile", run)
    assert m5_acceptance.main(["--live", "--provider", "deepseek", "--allow-paid"]) == 0
    assert closed and "PSYCHE_EVAL_LIVE" not in os.environ
    files = list(tmp_path.glob("results/m5-*/summary.json"))
    assert len(files) == 1
    assert json.loads(files[0].read_text())["mode"] == "live"


@pytest.mark.skipif(sys.platform != "win32", reason="Structural suites require Windows encrypted storage")
def test_m5_controlled_smoke_runs_all_fixed_suites_without_live_provider(monkeypatch, tmp_path):
    monkeypatch.setattr(unified, "EVALUATION_TEMP_ROOT", tmp_path / "isolated")
    monkeypatch.setattr(unified, "provider_for", lambda *_a, **_kw: pytest.fail("No live provider in controlled smoke"))
    result = m5_acceptance.run_profile("controlled", Config(), tmp_path / "reports", live=False)
    assert result["status"] == "smoke_completed", result
    assert set(result["suites"]) == set(unified.M5_CASE_IDS)
    for suite, row in result["suites"].items():
        assert row["completed_cases"] == len(unified.M5_CASE_IDS[suite])
        assert row["failed_cases"] == 0
        assert row["metrics"]


@pytest.mark.parametrize("args", [
    ["--live", "--provider", "deepseek"],
    ["--live", "--provider", "both"],
    ["--live", "--allow-paid"],
    ["--provider", "deepseek", "--allow-paid"],
])
def test_launcher_rejects_implicit_paid_or_combined_run(monkeypatch, args):
    monkeypatch.setattr(m5_acceptance, "RemoteApplication", lambda **_kw: pytest.fail("No credential access"))
    with pytest.raises(SystemExit) as exc:
        m5_acceptance.main(args)
    assert exc.value.code == 2


def test_default_live_run_only_calls_textgenhub_even_with_paid_environment(monkeypatch, tmp_path):
    monkeypatch.setattr(unified, "EVALS_ROOT", tmp_path)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "synthetic-not-a-real-key")
    monkeypatch.setattr(m5_acceptance, "RemoteApplication", lambda **_kw: SimpleNamespace(
        base_config=Config, close=lambda: None,
    ))
    calls = []

    def fail(provider, base, run_dir, *, live, allow_paid=False):
        calls.append((provider, live, allow_paid))
        return {"status": "provider_probe_failed"}

    monkeypatch.setattr(m5_acceptance, "run_profile", fail)
    assert m5_acceptance.main(["--live"]) == 1
    assert calls == [("textgenhub.chatgpt", True, False)]


def test_direct_paid_entrypoints_refuse_without_explicit_authorization(monkeypatch, tmp_path):
    async def probe(_config):
        pytest.fail("No live probe allowed")
    monkeypatch.setattr(m5_acceptance, "probe_all", probe)
    with pytest.raises(EvaluationError, match="paid authorization"):
        m5_acceptance.run_profile("deepseek", Config(), tmp_path, live=True)
    monkeypatch.setenv("PSYCHE_EVAL_LIVE", "1")
    monkeypatch.setattr(unified, "provider_for", lambda *_a, **_kw: pytest.fail("No paid provider construction"))
    assert unified.main(["--m5-smoke", "--suite", "conversation", "--live-provider",
                         "--provider", "deepseek", "--run-dir", str(tmp_path / "run")],
                        config_override=Config()) == 2


@pytest.mark.parametrize("body,live", [
    ({"provider": "deepseek", "authorized": True, "allow_paid": False}, True),
    ({"provider": "deepseek", "authorized": True, "allow_paid": True}, False),
    ({"provider": "textgenhub.chatgpt", "authorized": True, "allow_paid": True}, True),
    ({"provider": "both", "authorized": True, "allow_paid": False}, True),
    ({"provider": "textgenhub.chatgpt", "authorized": False, "allow_paid": False}, True),
])
def test_monitoring_m5_denies_invalid_or_unapproved_dispatch(body, live):
    from integrations.n8n.connectors.monitoring_m5 import plan
    with pytest.raises(ValueError):
        plan(body, live)


def test_monitoring_m5_projection_excludes_untrusted_content():
    from integrations.n8n.connectors.monitoring_m5 import project
    summary = {"mode": "live", "profiles": {"textgenhub.chatgpt": {
        "provider": "textgenhub.chatgpt", "model": "chatgpt", "status": "provider_probe_failed",
        "capability_probe": {"ready": False, "arbitrary_secret": "secret-marker"}, "suites": {},
    }}}
    report = project(summary, "textgenhub.chatgpt")
    assert report["checks"] == {"ready": False}
    assert "secret-marker" not in json.dumps(report)
    with pytest.raises(ValueError):
        project(summary, "deepseek")


def test_monitoring_m5_dispatch_is_single_provider_and_paid_opt_in():
    from integrations.n8n.connectors.monitoring_m5 import plan
    assert plan({"provider": "controlled", "authorized": True, "allow_paid": False}, False) == "controlled"
    assert plan({"provider": "textgenhub.chatgpt", "authorized": True, "allow_paid": False}, True) == "textgenhub.chatgpt"
    assert plan({"provider": "deepseek", "authorized": True, "allow_paid": True}, True) == "deepseek"
