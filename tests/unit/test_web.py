"""Synthetic-only tests for the local web boundary."""
import asyncio
from contextlib import nullcontext
import http.client
import os
import struct
import sys
from pathlib import Path
import json
import threading
import time
from types import SimpleNamespace

import pytest

from psyche.web import LocalApplication, LocalServer
from psyche.web_tasks import LocalTaskController, extraction_config
from psyche.web_voice import VoiceController, level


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

    def document_import_transaction(self):
        return nullcontext()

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

    def list_extraction_jobs(self):
        return []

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
                             llm=SimpleNamespace(provider="synthetic", model="synthetic"),
                             voice=SimpleNamespace(input_device=None, output_device=None))

    async def turn(_config, store, sid, message):
        store.messages.extend([{"role": "user", "content": message},
                               {"role": "assistant", "content": "Synthetic response."}])

    with LocalServer(0, LocalApplication(lambda: (config, db), turn)) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            yield server, db, config
        finally:
            server.app.voice.stop()
            server.app.voice.join()
            server.app.tasks.join()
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
def test_browser_workflow(local, monkeypatch):
    from playwright.sync_api import sync_playwright

    from psyche import web
    from psyche.commands import sessions

    async def fake_extract(config, db, document, progress=None):
        if progress is not None:
            progress(1, 1)
        return {"added": 1, "chunks_failed": 0}

    async def fake_connections(config, db, document_id, offset, limit, progress):
        progress(1, 1)
        return {"processed": 1, "total": 1, "count": 1, "next_offset": None}

    monkeypatch.setattr(web, "extract_document", fake_extract)
    monkeypatch.setattr(web, "suggest_document_connections", fake_connections)
    server, _, _ = local
    monkeypatch.setattr(sessions, "audio_ready_for_session", lambda: True)
    monkeypatch.setattr(server.app.voice, "_local_components", lambda config: synthetic_audio_components())
    output = Path(os.environ["PSYCHE_WEB_SCREENSHOTS"])
    output.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for width, height, suffix in [(1365, 900, "desktop"), (390, 844, "mobile")]:
            page = browser.new_page(viewport={"width": width, "height": height})
            errors, external = [], []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.on("dialog", lambda dialog: dialog.accept())
            page.on("request", lambda req: external.append(req.url) if not req.url.startswith(server.origin + "/") else None)
            page.goto(server.origin)
            page.locator("#token").fill(server.token)
            page.locator("#connect").click()
            page.locator("#workspace").wait_for(state="visible")
            page.locator("#start").click()
            page.locator("#consent").check()
            page.locator("#auto-extract").check()
            page.locator("#message").fill("<script>synthetic</script>")
            page.locator("#send").click()
            page.locator("#transcript").get_by_text("Synthetic response.").first.wait_for()
            page.screenshot(path=str(output / ("conversation-" + suffix + ".png")), full_page=True)
            page.locator('[data-view="essay"]').click()
            page.locator("#essay-text").fill("Synthetic example: I enjoy painting after a long day at the studio " + suffix + ".")
            page.locator("#import").click()
            page.locator("#extract-result").get_by_text("1 new verbatim candidates", exact=False).wait_for()
            page.locator("#extract-consent").check()
            page.locator("#infer-after").check()
            page.locator("#extract").click()
            page.locator("#extract-result").get_by_text("1 proposals returned", exact=False).wait_for()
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
            page.locator("#voice-test").click()
            page.locator("#voice-test-result").get_by_text("Recognized turns: 1", exact=False).wait_for()
            page.locator("#voice-stop").wait_for()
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


def wait_task(server):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        status, _, raw = request(server, "/api/task-status")
        assert status == 200
        result = json.loads(raw)
        if result["state"] != "running":
            return result
        time.sleep(.02)
    pytest.fail("Synthetic local task did not finish.")


def test_background_turn_explicit_extraction_and_read_only_while_active(local):
    server, db, config = local
    entered, release = threading.Event(), threading.Event()

    async def controlled_turn(effective, store, sid, message):
        assert effective.extraction.async_enabled
        assert not config.extraction.async_enabled
        store.messages.append({"role": "user", "content": message})
        entered.set()
        await asyncio.to_thread(release.wait, 3)
        store.messages.append({"role": "assistant", "content": "Synthetic response."})

    server.app.turn = controlled_turn
    assert request(server, "/api/start", {"method": "auto"})[0] == 200
    payload = {"id": "synthetic", "message": "synthetic private marker", "consent": True,
               "auto_extract": True, "background": True}
    assert request(server, "/api/turn", {**payload, "consent": False})[0] == 403
    try:
        assert request(server, "/api/turn", payload)[0] == 200
        assert entered.wait(2)
        assert request(server, "/api/turn", payload)[0] == 409
        assert request(server, "/api/start", {"method": "auto"})[0] == 409
        assert request(server, "/api/history", {"id": "synthetic"})[0] == 200
        assert request(server, "/api/memory")[0] == 200
        assert request(server, "/api/task-status", headers={"Origin": "https://example.github.io"})[0] == 403
        _, _, raw = request(server, "/api/task-status")
        assert b"synthetic private marker" not in raw
    finally:
        release.set()
    task = wait_task(server)
    assert task["state"] == "completed" and task["result"] == {}
    assert len(db.messages) == 2 and not config.extraction.async_enabled


def test_background_extraction_progress_is_visible_without_source_content(local, monkeypatch):
    from psyche import web

    server, _db, _config = local
    entered, release = threading.Event(), threading.Event()

    async def controlled_extract(config, db, document, progress=None):
        assert progress is not None
        progress(0, 2)
        progress(1, 2)
        entered.set()
        await asyncio.to_thread(release.wait, 3)
        progress(2, 2)
        return {"chunks_total": 2, "chunks_completed": 2, "added": 1}

    monkeypatch.setattr(web, "extract_document", controlled_extract)
    status, _, raw = request(server, "/api/import", {"essay": "Synthetic source content for progress."})
    assert status == 200
    ident = json.loads(raw)["id"]
    try:
        assert request(server, "/api/extract", {"id": ident, "consent": True, "background": True})[0] == 200
        assert entered.wait(2)
        _, _, raw = request(server, "/api/task-status")
        task = json.loads(raw)
        assert task["state"] == "running"
        assert task["progress"] == {"completed": 1, "total": 2}
        assert b"Synthetic source content" not in raw
    finally:
        release.set()
    task = wait_task(server)
    assert task["state"] == "completed"
    assert task["progress"] == {"completed": 2, "total": 2}
    assert task["result"]["chunks_total"] == task["result"]["chunks_completed"] == 2


def test_longitudinal_page_and_source_scope(local, monkeypatch):
    server, db, _config = local
    rows = [
        {"id": "item-1", "session_id": "session-a", "category": "disclosure",
         "content": "Synthetic recorded concern.", "epistemic_status": "user_reported",
         "lifecycle_status": "active", "topic": "Drawing", "created_at": "2026-01-01",
         "source_message_ids": ["source-a"], "sources": [{"message_id": "source-a", "role": "claim_evidence"}]},
        {"id": "item-2", "session_id": "session-b", "category": "hypothesis",
         "content": "Synthetic tentative hypothesis.", "epistemic_status": "model_hypothesis",
         "lifecycle_status": "closed", "topic": "Drawing", "created_at": "2026-01-02",
         "source_message_ids": ["source-b"], "sources": [{"message_id": "source-b", "role": "claim_evidence"}]},
        {"id": "removed", "session_id": "session-c", "category": "disclosure",
         "content": "Removed source marker.", "lifecycle_status": "invalidated",
         "topic": "Drawing", "created_at": "2026-01-03", "source_message_ids": ["source-c"]},
    ]
    monkeypatch.setattr(db, "list_longitudinal_items", lambda **kwargs: rows, raising=False)
    monkeypatch.setattr(db, "get_source_message", lambda ident: {
        "id": ident, "role": "user", "content": "Exact source marker."}, raising=False)
    code, _, raw = request(server, "/api/longitudinal", {"limit": 1})
    assert code == 200
    page = json.loads(raw)
    assert page["total"] == 2 and page["items"][0]["id"] == "item-2"
    assert page["themes"] == [{"topic": "Drawing", "session_count": 2, "item_count": 2}]
    assert b"Removed source marker" not in raw and b"Exact source marker" not in raw
    assert request(server, "/api/longitudinal", {"limit": 51})[0] == 400
    assert request(server, "/api/longitudinal-evidence", {"id": "item-1", "message_id": "source-b"})[0] == 404
    assert request(server, "/api/longitudinal-evidence", {"id": "removed", "message_id": "source-c"})[0] == 404
    code, _, raw = request(server, "/api/longitudinal-evidence", {"id": "item-1", "message_id": "source-a"})
    assert code == 200 and json.loads(raw)["content"] == "Exact source marker."


def test_task_failure_and_status_never_retain_content():
    tasks = LocalTaskController()

    def work():
        raise ValueError("synthetic private marker")

    tasks.start("extract", work)
    tasks.join()
    assert tasks.snapshot()["state"] == "failed"
    assert "private marker" not in repr(tasks.snapshot())

    tasks.start("extract", lambda: {"added": 3, "messages": ["private marker"], "other": "private marker"})
    tasks.join()
    assert tasks.snapshot()["result"] == {"added": 3}


def test_config_opt_in_does_not_mutate_actual_config():
    from psyche.config import Config

    original = Config()
    effective = extraction_config(original, True)
    assert effective.extraction.async_enabled
    assert not original.extraction.async_enabled
    assert effective.privacy == original.privacy and effective.llm == original.llm


@pytest.mark.asyncio
async def test_conversation_worker_lifecycle(monkeypatch):
    from psyche import web
    from psyche.conversation import orchestrator
    from psyche.llm import cloud

    calls = []

    class Registry:
        async def aclose(self):
            calls.append("provider-close")

    class Orchestrator:
        def __init__(self, db, provider, config):
            assert config.extraction.async_enabled

        async def start_extraction_worker(self):
            calls.append("start")

        async def process_turn(self, sid, message):
            calls.append("turn")
            return "Synthetic response."

        async def close_extraction_worker(self):
            calls.append("worker-close")

    monkeypatch.setattr(cloud, "providers_for", lambda config: Registry())
    monkeypatch.setattr(orchestrator, "ConversationOrchestrator", Orchestrator)
    config = SimpleNamespace(llm=object(), extraction=SimpleNamespace(async_enabled=True))
    assert await web.conversation_turn(config, object(), "synthetic", "synthetic") == "Synthetic response."
    assert calls == ["start", "turn", "worker-close", "provider-close"]


@pytest.mark.asyncio
async def test_document_connections_bound_scope(monkeypatch):
    from psyche import web
    from psyche.llm import cloud
    from psyche.memory import consolidation

    store = FakeDB()
    for doc in ("selected", "other"):
        for i in range(3):
            store.add_memory_with_provenance("Synthetic statement", "personal_history",
                                             doc, "imported_document", "char:0-20", "pending")
    calls = []
    progress = []

    class Registry:
        def for_operation(self, operation):
            assert operation == "consolidation"
            return object()

        async def aclose(self):
            calls.append("closed")

    class Engine:
        def __init__(self, provider, db, candidate_limit, cloud_processing_allowed):
            assert candidate_limit == 5 and cloud_processing_allowed

        async def classify_candidate(self, mid):
            calls.append(mid)
            return [{"id": "synthetic"}]

    monkeypatch.setattr(cloud, "providers_for", lambda config: Registry())
    monkeypatch.setattr(consolidation, "SemanticConsolidator", Engine)
    result = await web.suggest_document_connections(SimpleNamespace(llm=object()), store, "selected",
                                                    0, 2, lambda *x: progress.append(x))
    assert result == {"count": 2, "processed": 2, "total": 3, "next_offset": 2}
    assert calls == ["mem-0", "mem-1", "closed"] and progress == [(1, 2), (2, 2)]
    result = await web.suggest_document_connections(SimpleNamespace(llm=object()), store, "selected", 2, 2)
    assert result["next_offset"] is None and calls[-2:] == ["mem-2", "closed"]
    assert all(m["status"] == "pending" for m in store.memories.values())


def test_settings_and_probe_consent(local, monkeypatch):
    from psyche import config as config_module
    from psyche import web

    server, _, _ = local
    saved = []
    monkeypatch.setattr(config_module, "save_llm_settings", lambda **kw: saved.append(kw))
    payload = {"provider": "openai", "model": "synthetic-model"}
    assert request(server, "/api/settings-save", payload)[0] == 403
    assert request(server, "/api/settings-save", {**payload, "confirm": True})[0] == 200
    assert saved == [payload]
    assert request(server, "/api/settings-save", {"provider": "bad", "model": "x", "confirm": True})[0] == 400
    assert request(server, "/api/provider-probe", {"background": True})[0] == 403
    assert request(server, "/api/prepare-voice", {"background": True})[0] == 403

    async def fake_probe(config):
        return {"ready": True, "generation": True, "streaming": True,
                "structured": True, "safety": True, "model_match": True, "private": "marker"}

    monkeypatch.setattr(web, "probe_provider", fake_probe)
    assert request(server, "/api/provider-probe", {"background": True, "consent": True})[0] == 200
    result = wait_task(server)["result"]
    assert result["ready"] and result["model_match"] and "private" not in result


@pytest.mark.asyncio
async def test_provider_probe_only_fixed_synthetic_prompts(monkeypatch):
    from psyche import web
    from psyche.llm import base, cloud

    operations = []
    requests = []

    class Registry:
        def for_operation(self, operation):
            operations.append(operation)
            return SimpleNamespace(operation=operation)

        async def aclose(self):
            operations.append("closed")

    async def fake_request(provider, request):
        requests.append(request)
        return SimpleNamespace(text="OK", structured=SimpleNamespace(ok=True),
                               requested_model="synthetic", served_model="synthetic")

    async def fake_stream(provider, request):
        requests.append(request)
        yield SimpleNamespace(delta="OK", served_model="synthetic")

    monkeypatch.setattr(cloud, "providers_for", lambda config: Registry())
    monkeypatch.setattr(base, "request_provider", fake_request)
    monkeypatch.setattr(base, "stream_provider", fake_stream)
    result = await web.probe_provider(SimpleNamespace(llm=object()))
    assert result["ready"] and len(requests) == 4
    assert operations == ["conversation", "conversation", "safety", "closed"]
    assert all(len(r.messages) == 1 and r.messages[0].content.startswith("Synthetic") for r in requests)


def test_windows_launcher_reuses_install_and_local_configuration(tmp_path, monkeypatch):
    from scripts import start_web

    root = tmp_path
    (root / "pyproject.toml").write_text("synthetic project", encoding="utf-8")
    (root / ".env").write_text("SYNTHETIC=fixture", encoding="utf-8")
    exe = root / ".venv" / "Scripts" / "python.exe"
    exe.parent.mkdir(parents=True)
    exe.touch()
    calls = []
    monkeypatch.setattr(start_web.sys, "platform", "win32")
    monkeypatch.setattr(start_web.sys, "version_info", (3, 13))
    monkeypatch.setattr(start_web.subprocess, "check_output", lambda *a, **k: "3.13")
    monkeypatch.setattr(start_web, "run",
                        lambda args, *a, **k: calls.append([str(x) for x in args]) or SimpleNamespace(returncode=0))
    assert start_web.prepare_environment(root) == exe
    assert sum("pip" in c for c in calls) == 1
    calls.clear()
    assert start_web.prepare_environment(root) == exe
    assert not any("pip" in c for c in calls)
    assert (root / ".env").read_text(encoding="utf-8") == "SYNTHETIC=fixture"


def synthetic_audio_components():
    class Microphone:
        async def frames(self):
            yield object()

    class VAD:
        async def utterances(self, frames):
            async for frame in frames:
                yield [frame]

    class Transcriber:
        async def transcribe(self, frames):
            return "synthetic private marker"

    class Synthesizer:
        async def synthesize(self, text):
            assert any(fragment in text for fragment in ("local Psyche voice test", "local recognizer", "interrupt this reply", "test phrase"))
            assert "private marker" not in text
            yield b"\0\0"

    class Player:
        async def play(self, chunks, interrupted):
            async for _ in chunks:
                pass

    return Microphone(), VAD(), Transcriber(), Synthesizer(), Player()


def test_local_voice_test_never_calls_provider_or_saves_session(local, monkeypatch):
    from psyche.commands import sessions
    from psyche.llm import cloud

    server, db, config = local
    config.privacy.cloud_processing_allowed = False
    config.safety.enabled = False
    monkeypatch.setattr(sessions, "audio_ready_for_session", lambda: True)
    monkeypatch.setattr(server.app.voice, "_local_components", lambda config: synthetic_audio_components())

    def forbid(*args, **kwargs):
        pytest.fail("Local voice diagnostic must not use a provider.")

    monkeypatch.setattr(cloud, "providers_for", forbid)
    assert request(server, "/api/voice-test-start")[0] == 403
    assert request(server, "/api/voice-test-start", {"confirm": True},
                   {"Origin": "https://example.github.io"})[0] == 403
    assert request(server, "/api/voice-test-start", {"confirm": True})[0] == 200
    server.app.voice.join()
    _, _, raw = request(server, "/api/voice-status")
    result = json.loads(raw)
    assert result["mode"] == "test" and result["id"] is None and not result["active"]
    assert result["state"] == "idle" and result["checks"]["transcribed"] == 1
    assert result["checks"]["playback_started"] == 1 and result["checks"]["completed"] == 1
    assert b"private marker" not in raw
    assert db.rows == [] and db.messages == []


def test_voice_test_has_hard_deadline():
    controller = VoiceController(lambda: (None, None))
    controller.deadline = time.monotonic() + 60
    controller.hard_deadline = time.monotonic() - 1
    controller.snapshot()
    assert controller.expired()


def test_audio_devices_validate_direction_and_consent(local, monkeypatch):
    from psyche import config as config_module
    from psyche import web

    server, _, _ = local
    saved = []
    devices = [
        {"id": 0, "name": "Synthetic input", "inputs": 1, "outputs": 0,
         "default_input": True, "default_output": False},
        {"id": 1, "name": "Synthetic output", "inputs": 0, "outputs": 2,
         "default_input": False, "default_output": True},
    ]
    monkeypatch.setattr(web, "enumerate_audio_devices", lambda: devices)
    monkeypatch.setattr(config_module, "save_voice_devices", lambda data: saved.append(data))
    status, _, raw = request(server, "/api/audio-devices")
    assert status == 200 and json.loads(raw)["devices"] == devices
    assert request(server, "/api/audio-devices-save", {"input": 0})[0] == 403
    assert request(server, "/api/audio-devices-save", {"input": 1, "confirm": True})[0] == 400
    assert request(server, "/api/audio-devices-save", {"input": True, "confirm": True})[0] == 400
    assert request(server, "/api/audio-devices-save", {"input": 0, "output": 1, "confirm": True})[0] == 200
    assert saved == [{"input_device": 0, "output_device": 1}]


def test_audio_device_settings_preserve_other_config(tmp_path):
    import yaml
    from psyche.config import save_voice_devices

    path = tmp_path / "local.yaml"
    original = {"llm": {"provider": "deepseek", "model": "synthetic"},
                "voice": {"stt_model": "base", "input_device": 3},
                "privacy": {"cloud_processing_allowed": False}}
    path.write_text(yaml.safe_dump(original), encoding="utf-8")
    save_voice_devices({"input_device": None, "output_device": 2}, config_path=path)
    updated = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert updated["llm"] == original["llm"] and updated["privacy"] == original["privacy"]
    assert updated["voice"] == {"stt_model": "base", "input_device": None, "output_device": 2}
    assert not list(tmp_path.glob(".psyche-local-*.tmp"))
