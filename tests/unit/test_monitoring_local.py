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


def test_connect_saves_key_and_keeps_retrying_across_n8n_outage(monkeypatch):
    events = []

    class Monitor:
        port = 5678
        error = None

        def restore(self, key):
            events.append(("restore", key))

        def sync(self):
            events.append(("sync", None))
            self.error = "n8n connection unavailable. Retrying automatically with the current key"

        def snapshot(self):
            return {"connected": False, "error": self.error}

    monkeypatch.setattr(monitoring_local, "persist_n8n_key", lambda key: events.append(("persist", key)))
    monitor = Monitor()
    result = monitoring_local.connect_n8n(monitor, "SYNTHETIC_EXISTING_N8N_KEY")
    assert [event[0] for event in events] == ["persist", "restore", "sync"]
    assert result["connected"] is False
    assert "Retrying automatically" in result["error"]


def test_connect_clears_saved_key_only_when_n8n_rejects_it(monkeypatch):
    events = []

    class Monitor:
        port = 5678
        error = None

        def restore(self, key):
            events.append(("restore", key))

        def sync(self):
            self.error = "n8n API HTTP 401. Check key validity and workflow and execution read permissions"

        def snapshot(self):
            return {"connected": False, "error": self.error}

    monkeypatch.setattr(monitoring_local, "persist_n8n_key", lambda key: events.append(("persist", key)))
    monkeypatch.setattr(monitoring_local, "clear_n8n_key", lambda: events.append(("clear", None)))
    import pytest
    with pytest.raises(ValueError, match="n8n API HTTP 401"):
        monitoring_local.connect_n8n(Monitor(), "SYNTHETIC_EXISTING_N8N_KEY")
    assert [event[0] for event in events] == ["persist", "restore", "clear"]


def test_n8n_monitoring_vault_name_is_explicitly_allowlisted(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert remote_crypto.protected_path("n8n-monitoring.dpapi") == tmp_path / "Psyche" / "n8n-monitoring.dpapi"


def test_windows_monitor_startup_scripts_parse():
    import os
    from pathlib import Path
    import shutil
    import subprocess
    import pytest

    if os.name != "nt":
        pytest.skip("Windows PowerShell parser required")
    shell = shutil.which("powershell.exe")
    assert shell, "Windows PowerShell must be available"
    root = Path(__file__).resolve().parents[2]
    for name in ("autostart-monitoring.ps1", "start-monitoring-bg.ps1"):
        script = root / "integrations" / "n8n" / name
        command = (
            '$errors = $null; $tokens = $null; '
            '[System.Management.Automation.Language.Parser]::ParseFile('
            '$env:PSYCHE_TEST_SCRIPT, [ref]$tokens, [ref]$errors) | Out-Null; '
            'if ($errors.Count) { exit 1 }'
        )
        subprocess.run(
            [shell, "-NoProfile", "-NonInteractive", "-Command", command],
            env={**os.environ, "PSYCHE_TEST_SCRIPT": str(script)}, check=True,
        )
