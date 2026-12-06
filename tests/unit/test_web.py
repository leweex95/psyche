"""Synthetic-only tests for the local web boundary."""
import http.client
import json
import threading
from types import SimpleNamespace

import pytest

from psyche.web import LocalApplication, LocalServer


class FakeDB:
    def __init__(self):
        self.rows = []
        self.messages = []
        self.closed = 0

    def list_sessions(self):
        return self.rows

    def create_session(self, method, mode):
        self.rows.append(("synthetic", method, mode, "2026-01-01", "active"))
        return "synthetic"

    def get_message_records(self, sid):
        return self.messages

    def end_session(self, sid):
        self.rows[0] = (*self.rows[0][:4], "completed")

    def close(self):
        self.closed += 1


@pytest.fixture
def local():
    db = FakeDB()
    config = SimpleNamespace(privacy=SimpleNamespace(cloud_processing_allowed=True),
                             safety=SimpleNamespace(enabled=True),
                             extraction=SimpleNamespace(async_enabled=False))

    async def turn(_config, store, sid, message):
        store.messages.extend([{"role": "user", "content": message},
                               {"role": "assistant", "content": "Synthetic response."}])

    with LocalServer(0, LocalApplication(lambda: (config, db), turn)) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            yield server, db, config
        finally:
            server.shutdown()
            thread.join(timeout=3)


def request(server, path, data=None, headers=None, method="POST"):
    h = {"Host": server.expected_host, "Origin": server.origin,
         "X-Psyche-Token": server.token, "Content-Type": "application/json"}
    h.update(headers or {})
    conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    try:
        conn.request(method, path, json.dumps(data or {}) if method == "POST" else None, h)
        r = conn.getresponse()
        return r.status, dict(r.getheaders()), r.read()
    finally:
        conn.close()


def test_public_origin_never_reaches_storage(local):
    server, db, _ = local
    for headers in ({"Origin": "https://example.github.io"}, {"Host": "evil.example"},
                    {"X-Psyche-Token": "invalid"}, {"Sec-Fetch-Site": "cross-site"}):
        status, response_headers, _ = request(server, "/api/start", {"method": "auto"}, headers)
        assert status == 403
        assert "Access-Control-Allow-Origin" not in response_headers
    assert not db.rows and db.closed == 0
    assert request(server, "/api/sessions", method="GET")[0] == 404
    assert request(server, "/api/start", method="OPTIONS")[0] == 403


def test_local_lifecycle_and_fail_closed(local):
    server, db, config = local
    assert request(server, "/", method="GET")[0] == 200
    status, headers, _ = request(server, "/", method="GET")
    assert headers["Cache-Control"] == "no-store"
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
    assert request(server, "/api/start", {"method": "unknown"})[0] == 400
    assert request(server, "/api/start", {"method": "auto"})[0] == 200
    payload = {"id": "synthetic", "message": "<script>synthetic</script>", "consent": True}
    assert request(server, "/api/turn", {**payload, "consent": False})[0] == 403
    config.safety.enabled = False
    assert request(server, "/api/turn", payload)[0] == 403
    config.safety.enabled = True
    config.privacy.cloud_processing_allowed = False
    assert request(server, "/api/turn", payload)[0] == 403
    config.privacy.cloud_processing_allowed = True
    config.extraction.async_enabled = True
    assert request(server, "/api/turn", payload)[0] == 409
    config.extraction.async_enabled = False
    assert not db.messages
    status, _, raw = request(server, "/api/turn", payload)
    assert status == 200
    assert json.loads(raw)["messages"][0]["content"] == payload["message"]
    assert request(server, "/api/history", {"id": "synthetic"})[0] == 200
    assert request(server, "/api/end", {"id": "synthetic"})[0] == 200
    assert request(server, "/api/turn", payload)[0] == 409
