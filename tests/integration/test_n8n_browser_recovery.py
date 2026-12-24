"""Offline recovery contract tests; no browser, network, or provider calls."""
import json

import pytest

from integrations.n8n.connectors import monitoring_browser_lease as lease
from integrations.n8n.connectors import monitoring_browser_recovery as recovery
from integrations.n8n.connectors import monitoring_model_evaluation as model

RID = "n8n-eval-conversation-r1-42-1760000000000"


class FakeN8n:
    def __init__(self, status="error"):
        self.status = status

    def request(self, method, path, *, query):
        assert method == "GET" and path == "/api/v1/executions/42"
        assert query == {"includeData": "false"}
        return {"id": "42", "status": self.status, "stoppedAt": "2026-12-15T00:00:00Z"}


@pytest.fixture
def claim(tmp_path, monkeypatch):
    path = tmp_path / "active.json"
    path.write_text(json.dumps({"run_id": RID}), encoding="utf-8")
    monkeypatch.setattr(model, "ROOT", tmp_path)
    monkeypatch.setattr(model, "CLAIM", path)
    monkeypatch.setattr(lease, "browser_session_lock", lambda: "none_observed")
    return path


def test_recovery_requires_attestation_terminal_execution_and_free_browser(claim, monkeypatch):
    with pytest.raises(ValueError, match="confirmation"):
        recovery.reconcile(FakeN8n(), RID)
    with pytest.raises(ValueError, match="terminal"):
        recovery.reconcile(FakeN8n("running"), RID, confirmed_quiescent=True)
    monkeypatch.setattr(lease, "browser_session_lock", lambda: "present")
    with pytest.raises(ValueError, match="session_lock"):
        recovery.reconcile(FakeN8n(), RID, confirmed_quiescent=True)
    assert claim.exists()
    assert not lease.recovery_record(claim, RID).exists()


def test_recovery_refuses_active_guard_or_wrong_run(claim):
    with lease.browser_gate(claim):
        with pytest.raises(FileExistsError):
            recovery.reconcile(FakeN8n(), RID, confirmed_quiescent=True)
    with pytest.raises(ValueError, match="identity_mismatch"):
        recovery.reconcile(FakeN8n(), RID.replace("-42-", "-43-"), confirmed_quiescent=True)
    assert claim.exists()


def test_recovery_preserves_unknown_and_prevents_replay(claim, monkeypatch):
    report = recovery.reconcile(FakeN8n(), RID, confirmed_quiescent=True)
    assert report["disposition"] == "abandoned_inconclusive"
    assert report["remote_completion_verified"] is False
    assert report["replay_permitted"] is False
    assert not claim.exists()
    assert lease.recovery_record(claim, RID).is_file()
    monkeypatch.setenv("PSYCHE_N8N_TEXTGENHUB", "1")
    with pytest.raises(ValueError, match="already_exists"):
        lease.claim_browser(claim, claim.parent / "unused-run-dir", RID)
    new_run = RID.replace("-42-", "-43-")
    monkeypatch.setattr(lease, "select_free_session", lambda: (0, 9222))
    lease.claim_browser(claim, claim.parent / "new-run-dir", new_run)
    assert model.read(claim) == {"run_id": new_run}


def test_daily_provider_claim_can_be_reconciled_with_attestation(claim):
    daily_id = "n8n-daily-provider-42-1760000000000"
    claim.write_text(json.dumps({"run_id": daily_id}), encoding="utf-8")
    assert recovery.execution_for(daily_id) == "42"
    with pytest.raises(ValueError, match="confirmation"):
        recovery.reconcile(FakeN8n(), daily_id)
    report = recovery.reconcile(FakeN8n(), daily_id, confirmed_quiescent=True)
    assert report["disposition"] == "abandoned_inconclusive"
    assert report["replay_permitted"] is False


def test_monitor_recovery_requires_matching_claim_and_confirmation(claim, monkeypatch):
    from integrations.n8n.connectors import monitoring_direct as direct
    from types import SimpleNamespace
    import threading
    monitor = SimpleNamespace(client=FakeN8n(), error=None, last=direct.now_ms(),
                              lock=threading.RLock(), snapshot=lambda: {"recovered": True})
    monkeypatch.setattr(direct, "browser_lease", lambda: {"state": "claimed", "run_id": RID})
    with pytest.raises(ValueError, match="confirmation"):
        direct.Monitor.recover_browser(monitor, {"run_id": RID, "confirmed_quiescent": False})
    with pytest.raises(ValueError, match="claim changed"):
        direct.Monitor.recover_browser(monitor, {"run_id": RID.replace("-42-", "-43-"), "confirmed_quiescent": True})
    monitor.client = FakeN8n("running")
    with pytest.raises(ValueError, match="recovery denied"):
        direct.Monitor.recover_browser(monitor, {"run_id": RID, "confirmed_quiescent": True})
    assert claim.exists()
    monitor.client = FakeN8n()
    assert direct.Monitor.recover_browser(monitor, {"run_id": RID, "confirmed_quiescent": True}) == {"recovered": True}
    assert not claim.exists()
