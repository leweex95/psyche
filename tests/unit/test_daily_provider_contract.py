import os

import pytest

from integrations.n8n.connectors import monitoring_daily_provider as daily


def test_daily_opt_in_is_separate_from_full_evaluations(monkeypatch):
    monkeypatch.delenv("PSYCHE_N8N_DAILY_PROVIDER_PROBE", raising=False)
    monkeypatch.delenv("PSYCHE_N8N_DAILY_PROVIDER_UNATTENDED", raising=False)
    with pytest.raises(ValueError):
        daily.authorize(unattended=True)
    monkeypatch.setenv("PSYCHE_N8N_DAILY_PROVIDER_PROBE", "1")
    with pytest.raises(ValueError):
        daily.authorize(unattended=True)
    monkeypatch.setenv("PSYCHE_N8N_DAILY_PROVIDER_UNATTENDED", "1")
    daily.authorize(unattended=True)


def test_probe_permissions_are_restored(monkeypatch):
    monkeypatch.delenv("PSYCHE_N8N_LIVE", raising=False)
    monkeypatch.setenv("PSYCHE_N8N_TEXTGENHUB", "0")
    with daily.probe_permissions():
        assert os.environ["PSYCHE_N8N_LIVE"] == "1"
        assert os.environ["PSYCHE_N8N_TEXTGENHUB"] == "1"
    assert "PSYCHE_N8N_LIVE" not in os.environ
    assert os.environ["PSYCHE_N8N_TEXTGENHUB"] == "0"


def test_daily_provider_report_rejects_extra_content():
    value = {"schema_version": 1, "day": "2027-01-15", "execution_id": "123",
             "started_ms": 1800000000000, "execution_status": "completed", "decision": "pass",
             "providers": [{"provider": p, "status": "passed", "latency_ms": 10}
                           for p in ("deepseek", "textgenhub.chatgpt")]}
    from datetime import datetime, timezone
    value["day"] = datetime.fromtimestamp(value["started_ms"] / 1000, timezone.utc).date().isoformat()
    assert daily.clean_report(value, "123") == value
    with pytest.raises(ValueError):
        daily.clean_report(value, "124")
    value["providers"][0]["response"] = "unexpected"
    with pytest.raises(ValueError):
        daily.clean_report(value, "123")
