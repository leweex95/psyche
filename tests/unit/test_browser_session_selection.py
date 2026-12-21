import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from integrations.n8n.connectors import monitoring_browser_lease as lease


class BrowserSessionSelectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.directory = self.root / "textgenhub"
        self.directory.mkdir()
        self.registry = self.directory / "sessions.json"
        self.registry.write_text(json.dumps({"sessions": [
            {"index": 2, "debugPort": 9224, "provider": "chatgpt"}, {"index": 0, "debugPort": 9222, "provider": "chatgpt"},
        ]}), encoding="utf-8")
        self.patch = patch.object(lease, "session_directory", return_value=self.directory)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_selects_another_session_when_first_is_locked(self):
        lock = self.directory / "sessions.json.9222.lock"
        lock.write_text("uncertain", encoding="utf-8")
        self.assertEqual(lease.select_free_session(), (2, 9224))
        self.assertEqual(lease.available_sessions_state(), "none_observed")
        self.assertEqual(lock.read_text(encoding="utf-8"), "uncertain")

    def test_prefers_configured_session_and_falls_back_when_locked(self):
        with patch.dict("os.environ", {"PSYCHE_TEXTGENHUB_SESSION": "2"}):
            self.assertEqual(lease.select_free_session(), (2, 9224))
            (self.directory / "sessions.json.9224.lock").touch()
            self.assertEqual(lease.select_free_session(), (0, 9222))

    def test_invalid_preference_fails_closed(self):
        with patch.dict("os.environ", {"PSYCHE_TEXTGENHUB_SESSION": "invalid"}):
            with self.assertRaisesRegex(ValueError, "registry_unavailable"):
                lease.select_free_session()

    def test_all_busy_and_invalid_registry_are_distinct(self):
        for port in (9222, 9224):
            (self.directory / f"sessions.json.{port}.lock").touch()
        self.assertEqual(lease.available_sessions_state(), "present")
        self.registry.write_text("{}", encoding="utf-8")
        self.assertEqual(lease.available_sessions_state(), "unavailable")

    def test_duplicate_ports_fail_closed(self):
        self.registry.write_text(json.dumps({"sessions": [
            {"index": 0, "debugPort": 9222}, {"index": 1, "debugPort": 9222},
        ]}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "registry_unavailable"):
            lease.select_free_session()

    def test_binding_pins_index_and_rejects_changed_port(self):
        run = self.root / "run"
        run.mkdir()
        lease.bind_session(run, lease.select_free_session())
        self.assertEqual(lease.run_session(run), 0)
        self.registry.write_text(json.dumps({"sessions": [{"index": 0, "debugPort": 9333}]}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "binding_unavailable"):
            lease.run_session(run)

    def test_binding_cannot_be_overwritten(self):
        run = self.root / "run"
        run.mkdir()
        lease.bind_session(run, (0, 9222))
        with self.assertRaises(FileExistsError):
            lease.bind_session(run, (2, 9224))


if __name__ == "__main__":
    unittest.main()

