import pytest
from integrations.n8n.connectors import monitoring_direct as direct


def test_queue_admission_requires_live_lease_owner(monkeypatch):
    from integrations.n8n.connectors import monitoring_evaluation_controls as controls
    monkeypatch.setattr(controls, "breaker_reason", lambda path: None)
    monkeypatch.setattr(direct, "browser_lease", lambda: {
        "state": "claimed", "run_id": "n8n-eval-conversation-42-1798118594305"})
    monkeypatch.setattr(direct, "available_sessions_state", lambda: "present")
    with pytest.raises(ValueError, match="queue admission"):
        direct.require_browser_admission(queued=True, active_ids={"41"})
    direct.require_browser_admission(queued=True, active_ids={"42"})
    with pytest.raises(ValueError):
        direct.require_browser_admission()
