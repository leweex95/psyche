import json

from integrations.n8n.connectors import monitoring_local
from psyche import remote_crypto


def test_existing_n8n_key_is_protected_reused_and_removed(tmp_path, monkeypatch):
    monkeypatch.setattr(monitoring_local.sys, "platform", "win32")
    path = tmp_path / "n8n-monitoring.dpapi"
    monkeypatch.setattr(remote_crypto, "protected_path", lambda name: path if name == "n8n-monitoring.dpapi" else None)
    monkeypatch.setattr(remote_crypto, "write_protected", lambda target, value: target.write_text(json.dumps(value)))
    monkeypatch.setattr(remote_crypto, "read_protected", lambda target: json.loads(target.read_text()) if target.exists() else None)

    monitoring_local.persist_n8n_key("SYNTHETIC_EXISTING_N8N_KEY")
    assert path.exists()

    class Monitor:
        connected_key = None

        def restore(self, key):
            self.connected_key = key

    monitor = Monitor()
    assert monitoring_local.restore_n8n_connection(monitor) is True
    assert monitor.connected_key == "SYNTHETIC_EXISTING_N8N_KEY"
    monitoring_local.clear_n8n_key()
    assert not path.exists()


def test_non_windows_key_lifecycle_stays_in_memory(monkeypatch):
    monkeypatch.setattr(monitoring_local.sys, "platform", "linux")
    assert monitoring_local.restore_n8n_connection(object()) is False
    monitoring_local.persist_n8n_key("SYNTHETIC_KEY")
    monitoring_local.clear_n8n_key()


def test_n8n_monitoring_vault_name_is_explicitly_allowlisted(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert remote_crypto.protected_path("n8n-monitoring.dpapi") == tmp_path / "Psyche" / "n8n-monitoring.dpapi"
