"""Synthetic-only tests for the local web boundary."""
import http.client
import os
import struct
import sys
from pathlib import Path
import json
import threading
from types import SimpleNamespace

import pytest

from psyche.web import LocalApplication, LocalServer
from psyche.web_voice import level


class FakeDB:
    def __init__(self):
        self.rows = []
        self.messages = []
        self.closed = 0
        self.docs = {}
        self.memories = {}
        self.sources = {}

    def list_sessions(self):
        return self.rows

    def create_session(self, method, mode):
        self.rows.append(("synthetic", method, mode, "2026-01-01", "active"))
        return "synthetic"

    def get_message_records(self, sid):
        return self.messages

    def end_session(self, sid):
        self.rows[0] = (*self.rows[0][:4], "completed")

    def documents(self):
        return list(self.docs.values())

    def import_document(self, name, content, digest):
        if any(row[2] == content for row in self.docs.values()):
            return None
        doc = "doc-" + str(len(self.docs))
        self.docs[doc] = (doc, name, content)
        return doc

    def get_document(self, doc):
        return self.docs.get(doc)

    def delete_document(self, doc):
        self.docs.pop(doc, None)
        for mid, sources in self.sources.items():
            if any(row[0] == doc for row in sources):
                self.memories[mid]["status"] = "deleted"
        return True

    def add_memory_with_provenance(self, statement, category, doc, source_type, span, status):
        mid = "mem-" + str(len(self.memories))
        self.memories[mid] = {"id": mid, "statement": statement, "category": category,
                              "status": status, "epistemic_status": "user_reported"}
        self.sources[mid] = [(doc, source_type, span)]
        return mid, True, True

    def list_memories(self):
        return [(m["id"], m["category"], m["statement"], m["epistemic_status"], 1, 1, m["status"])
                for m in self.memories.values()]

    def get_memory(self, mid):
        m = self.memories.get(mid)
        return dict(m) if m else None

    def get_memory_sources(self, mid):
        return self.sources[mid]

    def list_verification_audits(self, mid):
        return []

    def list_memory_relations(self, status):
        return []

    def list_consolidation_proposals(self, status):
        return []

    def set_memory_status(self, mid, status):
        self.memories[mid]["status"] = status
        return True

    def correct_memory(self, mid, statement):
        self.memories[mid]["statement"] = statement
        return True

    def close(self):
        self.closed += 1


@pytest.fixture
def local():
    db = FakeDB()
    config = SimpleNamespace(privacy=SimpleNamespace(cloud_processing_allowed=True),
                             safety=SimpleNamespace(enabled=True),
                             extraction=SimpleNamespace(async_enabled=False),
                             llm=SimpleNamespace(provider="synthetic", model="synthetic"))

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


def test_memory_lifecycle_and_consent(local):
    server, db, config = local
    essay = "Synthetic example: I enjoy drawing pictures after a long day."
    assert request(server, "/api/import", {"essay": essay},
                   {"Origin": "https://example.github.io"})[0] == 403
    assert not db.docs
    status, _, raw = request(server, "/api/import", {"essay": essay})
    assert status == 200
    doc = json.loads(raw)["id"]
    assert request(server, "/api/import", {"essay": essay})[0] == 409
    assert request(server, "/api/extract", {"id": doc, "consent": False})[0] == 403
    config.privacy.cloud_processing_allowed = False
    assert request(server, "/api/extract", {"id": doc, "consent": True})[0] == 403
    _, _, raw = request(server, "/api/memory")
    m = json.loads(raw)["memories"][0]
    assert m["status"] == "pending" and m["sources"][0]["id"] == doc
    mid = m["id"]
    assert request(server, "/api/memory-review", {"id": mid, "action": "approved"})[0] == 200
    assert request(server, "/api/memory-review", {"id": mid, "action": "approved"})[0] == 409
    assert request(server, "/api/memory-correct", {"id": mid, "statement": "Synthetic correction."})[0] == 409
    assert request(server, "/api/memory-correct", {"id": mid, "statement": "Synthetic correction.",
                                                    "confirm": True})[0] == 200
    assert request(server, "/api/memory-forget", {"id": mid})[0] == 400
    assert request(server, "/api/delete-document", {"id": doc, "confirm": True})[0] == 200
    _, _, raw = request(server, "/api/memory")
    assert json.loads(raw)["memories"] == []


def test_voice_level_and_no_consent(local):
    server, _, _ = local
    assert level(b"") == level(b"\0") == level(b"\0\0") == 0
    assert 0 < level(struct.pack("<h", 1000)) < 1
    assert level(struct.pack("<h", 32767)) == 1
    assert request(server, "/api/voice-start", {"method": "auto", "consent": False})[0] == 403
    assert not server.app.voice.active
    assert request(server, "/api/voice-status", headers={"Origin": "https://example.github.io"})[0] == 403


@pytest.mark.skipif(sys.platform != "win32", reason="SQLCipher/DPAPI requires Windows")
def test_real_encrypted_memory_adapter(tmp_path):
    from psyche.storage.database import Database

    config = SimpleNamespace(privacy=SimpleNamespace(cloud_processing_allowed=False),
                             safety=SimpleNamespace(enabled=True))
    app = LocalApplication(lambda: (config, Database(tmp_path / "synthetic")))
    doc = app.dispatch("/api/import", {"essay": "Synthetic example: I enjoy drawing pictures after a long day."})["id"]
    snapshot = app.dispatch("/api/memory", {})
    assert len(snapshot["memories"]) == 1
    candidate = snapshot["memories"][0]
    assert candidate["status"] == "pending"
    assert candidate["sources"][0]["id"] == doc
    app.dispatch("/api/memory-review", {"id": candidate["id"], "action": "approved"})
    assert app.dispatch("/api/memory", {})["memories"][0]["status"] == "approved"
    app.dispatch("/api/delete-document", {"id": doc, "confirm": True})
    assert not app.dispatch("/api/memory", {})["memories"]


@pytest.mark.skipif(os.environ.get("PSYCHE_WEB_BROWSER_TEST") != "1", reason="Explicit synthetic browser gate")
def test_browser_workflow(local):
    from playwright.sync_api import sync_playwright

    server, _, _ = local
    output = Path(os.environ["PSYCHE_WEB_SCREENSHOTS"])
    output.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for width, height, suffix in [(1365, 900, "desktop"), (390, 844, "mobile")]:
            page = browser.new_page(viewport={"width": width, "height": height})
            errors, external = [], []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.on("request", lambda req: external.append(req.url) if not req.url.startswith(server.origin + "/") else None)
            page.goto(server.origin)
            page.locator("#token").fill(server.token)
            page.locator("#connect").click()
            page.locator("#workspace").wait_for(state="visible")
            page.locator("#start").click()
            page.locator("#consent").check()
            page.locator("#message").fill("<script>synthetic</script>")
            page.locator("#send").click()
            page.locator("#transcript").get_by_text("Synthetic response.").first.wait_for()
            page.screenshot(path=str(output / ("conversation-" + suffix + ".png")), full_page=True)
            page.locator('[data-view="essay"]').click()
            page.locator("#essay-text").fill("Synthetic example: I enjoy painting after a long day at the studio " + suffix + ".")
            page.locator("#import").click()
            page.locator("#extract-result").get_by_text("1 new verbatim candidates", exact=False).wait_for()
            page.screenshot(path=str(output / ("essay-" + suffix + ".png")), full_page=True)
            page.locator('[data-view="memory"]').click()
            card = page.locator("#memory-list article").filter(has_text="studio " + suffix)
            card.get_by_role("button", name="Approve", exact=True).click()
            page.locator("#memory-filter").select_option("approved")
            page.locator("#memory-list").get_by_text("studio " + suffix, exact=False).first.wait_for()
            page.screenshot(path=str(output / ("memory-" + suffix + ".png")), full_page=True)
            page.locator('[data-view="knowledge"]').click()
            page.locator("#graph circle").first.wait_for()
            page.locator("#graph-nodes button").first.click()
            page.locator("#graph-detail article").wait_for()
            page.screenshot(path=str(output / ("knowledge-" + suffix + ".png")), full_page=True)
            page.locator('[data-view="voice"]').click()
            assert page.locator("#voice-start").is_disabled()
            page.screenshot(path=str(output / ("voice-" + suffix + ".png")), full_page=True)
            page.locator('[data-view="history"]').click()
            page.locator("#sessions").get_by_role("button", name="Inspect", exact=True).first.click()
            page.locator("#history-transcript").get_by_text("Synthetic response.").first.wait_for()
            page.screenshot(path=str(output / ("history-" + suffix + ".png")), full_page=True)
            page.locator('[data-view="settings"]').click()
            page.locator("#readiness").get_by_text("provider: synthetic").wait_for()
            page.screenshot(path=str(output / ("settings-" + suffix + ".png")), full_page=True)
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            assert page.evaluate("localStorage.length === 0 && sessionStorage.length === 0")
            page.locator("#lock").click()
            page.locator("#unlock").wait_for()
            assert "Synthetic response." not in page.locator("body").inner_text()
            assert not page.locator("#memory-list").inner_text()
            assert not errors and not external
            page.close()
        browser.close()
