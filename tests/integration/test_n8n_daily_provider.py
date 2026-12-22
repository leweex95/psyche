import json
from contextlib import nullcontext
import sys
from types import SimpleNamespace

import pytest

from integrations.n8n.connectors import monitoring_daily_provider as daily
from integrations.n8n.connectors import monitoring_workflows as workflows
from integrations.n8n.connectors import monitoring_dispatch as dispatch


def test_authorized_recheck_archives_prior_and_can_only_be_used_once(tmp_path):
    file = tmp_path / "2026-01-02.json"
    first = {"day": "2026-01-02", "execution_id": "42"}
    daily.claim_day(file, first)
    with pytest.raises(FileExistsError):
        daily.claim_day(file, {**first, "execution_id": "43"})
    (tmp_path / "2026-01-02.recheck.json").write_text(json.dumps({
        "day": first["day"], "prior_execution_id": "42", "authorized_recheck": True}))
    daily.claim_day(file, {**first, "execution_id": "43"})
    assert json.loads((tmp_path / "2026-01-02.recheck-used.json").read_text())["prior_report"] == first
    with pytest.raises(FileExistsError):
        daily.claim_day(file, {**first, "execution_id": "44"})



def test_daily_requires_explicit_live_and_unattended_authorization(monkeypatch):
    for key in ("PSYCHE_N8N_DAILY_PROVIDER_PROBE", "PSYCHE_N8N_LIVE", "PSYCHE_N8N_TEXTGENHUB",
                "PSYCHE_N8N_TEXTGENHUB_UNATTENDED"):
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(ValueError):
        daily.authorize(unattended=True)
    monkeypatch.setenv("PSYCHE_N8N_DAILY_PROVIDER_PROBE", "1")
    monkeypatch.setenv("PSYCHE_N8N_LIVE", "1")
    monkeypatch.setenv("PSYCHE_N8N_TEXTGENHUB", "1")
    monkeypatch.setenv("PSYCHE_RESTRICTED_BETA", "1")
    with pytest.raises(ValueError):
        daily.authorize(unattended=True)
    monkeypatch.delenv("PSYCHE_RESTRICTED_BETA")
    with pytest.raises(ValueError):
        daily.authorize(unattended=True)


def test_daily_workflow_is_scheduled_and_disallows_offline_install():
    cap = "psyche-monitor-" + "a" * 64
    with pytest.raises(ValueError):
        workflows.make_workflow("provider-daily", cap, False)
    graph = workflows.make_workflow("provider-daily", cap, True)
    assert any(n["type"] == "n8n-nodes-base.scheduleTrigger" for n in graph["nodes"])
    assert any(n["name"] == "Dashboard Webhook" for n in graph["nodes"])
    assert workflows.fingerprint(graph) != workflows.fingerprint(workflows.original("provider-daily"))


def test_daily_history_projects_only_allowlisted_metadata(tmp_path, monkeypatch):
    monkeypatch.setattr(daily, "REPORTS", tmp_path)
    monkeypatch.setattr(daily, "ROOT", tmp_path.parent)
    report = {"schema_version": 1, "day": "2026-01-02", "execution_id": "42", "secret": "discard",
              "providers": [{"provider": "deepseek", "status": "passed", "latency_ms": 12},
                            {"provider": "textgenhub.chatgpt", "status": "blocked", "latency_ms": None}]}
    (tmp_path / "2026-01-02.json").write_text(json.dumps(report), encoding="utf-8")
    assert "secret" not in daily.history()["days"][0]
    report["providers"][0]["latency_ms"] = -1
    (tmp_path / "2026-01-02.json").write_text(json.dumps(report), encoding="utf-8")
    assert daily.history()["days"] == []


def test_daily_dispatch_requires_unattended_authorization(monkeypatch):
    def denied(**_kwargs):
        raise ValueError("denied")
    monkeypatch.setattr(daily, "authorize", denied)
    with pytest.raises(ValueError, match="denied"):
        dispatch.resolve("provider-daily", "offline", "42")


@pytest.mark.parametrize("scope", ["reduced", "full"])
def test_daily_claim_limits_each_provider_to_one_call(tmp_path, monkeypatch, scope):
    monkeypatch.setattr(daily, "REPORTS", tmp_path / "reports")
    monkeypatch.setattr(daily, "ROOT", tmp_path)
    monkeypatch.setattr(daily, "authorize", lambda **_: None)
    from integrations.n8n.connectors import daily_deepseek_status
    calls = []
    monkeypatch.setattr(daily_deepseek_status, "run", lambda *a: calls.append("deepseek") or {"status": "passed", "latency_ms": 4})
    monkeypatch.setattr(daily.safety, "config_for_browser", lambda: SimpleNamespace(session=None, typing_speed=None))
    claim = tmp_path / "claim.json"
    monkeypatch.setattr(daily.safety, "claim_path", lambda: claim)
    def claim_browser(path, _dir, rid):
        path.write_text(json.dumps({"run_id": rid}))
        return 2, 9224
    monkeypatch.setattr(daily, "claim_browser", claim_browser)
    monkeypatch.setattr(daily, "browser_gate", lambda _: nullcontext())
    monkeypatch.setattr("psyche.restricted_beta.deny_external", lambda: None)
    def ask(*args, **kwargs):
        assert kwargs["session"] == 2
        calls.append("textgenhub")
        return "OK"
    monkeypatch.setitem(sys.modules, "textgenhub.webui", SimpleNamespace(chatgpt=SimpleNamespace(ask=ask)))
    report = daily.run("42", unattended=scope == "full", scope=scope)
    assert daily.clean_report(report, "42") == report
    assert all(r["actual_cost_usd"] is None for r in report["providers"])
    assert report["providers"][0]["input_tokens"] is None
    browser = report["providers"][1]
    if scope == "full" or daily.datetime.fromtimestamp(report["started_ms"] / 1000, daily.timezone.utc).toordinal() % 2 == 1:
        assert (browser["input_tokens"], browser["output_tokens"], browser["token_source"], browser["retry_count"]) == (6, 1, "estimated", 0)
    else:
        assert browser["input_tokens"] is None and browser["retry_count"] is None
    assert sum(r["status"] == "passed" for r in report["providers"]) == (2 if scope == "full" else 1)
    with pytest.raises(FileExistsError):
        daily.run("43", unattended=True)
    assert len(calls) == (2 if scope == "full" else 1)
