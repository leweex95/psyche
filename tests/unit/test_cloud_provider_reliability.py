from datetime import datetime, timezone

import pytest

from integrations.n8n.connectors.cloud_provider_reliability import run


def test_requires_opt_in(monkeypatch):
    monkeypatch.delenv("PSYCHE_CLOUD_PROVIDER_AUTHORIZED", raising=False)
    with pytest.raises(ValueError, match="not_authorized"):
        run("123", probe=lambda _: pytest.fail("unexpected call"))


def test_reports_real_probe_and_missing_browser(monkeypatch):
    monkeypatch.setenv("PSYCHE_CLOUD_PROVIDER_AUTHORIZED", "1")
    monkeypatch.delenv("PSYCHE_RESTRICTED_BETA", raising=False)
    result = run("123", probe=lambda _: {"status": "passed", "latency_ms": 12},
                 now=datetime(2026, 12, 24, tzinfo=timezone.utc))
    assert result["day"] == "2026-12-24"
    assert result["providers"][0]["status"] == "passed"
    assert result["providers"][1]["status"] == "unsupported"


def test_failure_does_not_expose_exception(monkeypatch):
    monkeypatch.setenv("PSYCHE_CLOUD_PROVIDER_AUTHORIZED", "1")
    monkeypatch.delenv("PSYCHE_RESTRICTED_BETA", raising=False)

    def fail(_):
        raise RuntimeError("secret")

    result = run("123", probe=fail)
    assert result["providers"][0]["status"] == "blocked"
    assert "secret" not in str(result)
