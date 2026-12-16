"""Synthetic-only remote workspace tests; no actual credentials or providers."""
from copy import deepcopy
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from psyche.cloud_bridge import BridgeError, single_instance
from psyche.config import Config
from psyche.remote_bridge import RemoteBridgeClient
from psyche.remote_crypto import ReplayGuard, b64, key_bytes, seal, unseal, read_protected, write_protected
from psyche.remote_workspace import RemoteApplication
from psyche.web import ApiError

KEY = bytes(range(32))
ORIGIN = "https://psyche-private.fixture.workers.dev"
TOKEN = "B" * 43
ID = "C" * 43


class Store:
    def __init__(self):
        self.data = {}

    def read(self, path):
        return deepcopy(self.data.get(str(path)))

    def write(self, path, value):
        self.data[str(path)] = deepcopy(value)


class SyntheticApplication:
    def __init__(self):
        self.calls = []
        self.tasks = SimpleNamespace(active=False, join=lambda: None)

    def dispatch(self, path, body):
        self.calls.append((path, deepcopy(body)))
        if path == "/api/memory":
            return {"memories": [{"id": f"m{i:03}", "statement": f"Synthetic memory {i}"} for i in range(60)],
                    "relations": [{"from": "m000", "to": "m059", "id": "r"}], "proposals": []}
        if path == "/api/history":
            return {"messages": [{"role": "user", "content": str(i)} for i in range(70)], "status": "active"}
        return {"ok": True}


@pytest.fixture
def remote(tmp_path, monkeypatch):
    import dotenv
    from datetime import date
    from psyche.llm import pilot_budget
    monkeypatch.setattr(pilot_budget, "PRICE_VALID_THROUGH", date(2099, 1, 1))
    monkeypatch.setattr(dotenv, "load_dotenv", lambda: None)
    for name in ("DEEPSEEK_API_KEY", "OPENAI_API_KEY", "VIO_API_KEY", "VIO_BASE_URL", "VIO_AGENT", "OPENAI_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    store = Store()
    base = Config(data_dir=tmp_path / "synthetic")
    fake = SyntheticApplication()

    async def probe(config):
        return {"generation": True, "streaming": True, "structured": True,
                "safety": True, "model_match": True, "extraction": True,
                "verification": True, "consolidation": True, "ready": True}

    app = RemoteApplication(path=tmp_path / "settings", read=store.read, write=store.write,
                            base_config=lambda: base.model_copy(deep=True),
                            application=fake, probe=probe)
    try:
        yield app, fake, store, base
    finally:
        app.close()


def save(app, primary=None, fallback=None, operations=None, keys=None):
    return app.dispatch("/api/remote-settings-save", {
        "primary": primary or {"provider": "deepseek", "model": "deepseek-flash"},
        "fallback": fallback, "operations": operations or {}, "keys": keys or {}, "confirm": True,
    })


def test_crypto_integrity_direction_expiry_and_replay(tmp_path):
    expires = int(time.time() * 1000) + 60_000
    value = {"path": "/api/remote-settings-save", "body": {"key": "synthetic-secret-marker"}}
    packet = seal(KEY, "request", ID, expires, value)
    assert "synthetic-secret-marker" not in json.dumps(packet)
    assert key_bytes(b64(KEY)) == KEY
    assert unseal(KEY, "request", ID, expires, packet) == value
    for direction, ident, end, key in [
        ("response", ID, expires, KEY), ("request", "D" * 43, expires, KEY),
        ("request", ID, expires + 1, KEY), ("request", ID, expires, b"x" * 32),
    ]:
        with pytest.raises(BridgeError):
            unseal(key, direction, ident, end, packet)
    with pytest.raises(BridgeError):
        unseal(KEY, "request", ID, expires, packet, now=expires)
    store = Store()
    guard = ReplayGuard(tmp_path / "replay", store.read, store.write)
    guard.claim(ID, expires)
    # A new instance simulates restart. Request ID remains consumed.
    with pytest.raises(BridgeError, match="Duplicate"):
        ReplayGuard(tmp_path / "replay", store.read, store.write).claim(ID, expires)


def test_provider_settings_consent_and_explicit_fallback(remote):
    app, fake, store, base = remote
    status = save(app, fallback={"provider": "openai", "model": "synthetic-model"},
                  keys={"deepseek": "synthetic-deepseek-key", "openai": "synthetic-openai-key"})
    assert os.getenv("OPENAI_BASE_URL") == "https://api.openai.com/v1"
    assert status["credentials"]["deepseek"]
    assert "synthetic-deepseek-key" not in json.dumps(status)
    assert os.getenv("DEEPSEEK_API_KEY") == "synthetic-deepseek-key"
    assert not status["validated"]
    payload = {"id": "synthetic", "message": "Synthetic", "consent": True,
               "fingerprint": status["fingerprint"], "auto_extract": True}
    with pytest.raises(ApiError, match="Validate"):
        app.dispatch("/api/turn", payload)
    with pytest.raises(ApiError):
        app.dispatch("/api/remote-probe", {"consent": False})
    app.dispatch("/api/pilot-budget", {"limit_nano_usd": 50_000_000, "confirm": True})
    status = app.dispatch("/api/remote-probe", {"consent": True})
    assert status["validated"]
    assert store.read(app.path)["validation"]["checks"]["ready"]
    with pytest.raises(ApiError):
        app.dispatch("/api/turn", {**payload, "fingerprint": "wrong"})
    with pytest.raises(ApiError):
        app.dispatch("/api/turn", {**payload, "consent": False})
    base.safety.enabled = False
    with pytest.raises(ApiError):
        app.dispatch("/api/turn", payload)
    base.safety.enabled = True
    app.dispatch("/api/turn", payload)
    assert fake.calls[-1][0] == "/api/turn"
    assert fake.calls[-1][1]["background"] is True
    assert "fingerprint" not in fake.calls[-1][1]
    assert fake.calls[-1][1]["use_stored_context"] is False
    app.dispatch("/api/turn", {**payload, "use_stored_context": True})
    assert fake.calls[-1][1]["use_stored_context"] is True
    with pytest.raises(ApiError, match="Invalid stored-context"):
        app.dispatch("/api/turn", {**payload, "use_stored_context": "true"})
    # Explicit fallback never runs a provider or replays the prior message.
    n = len(fake.calls)
    status = app.dispatch("/api/remote-fallback", {"confirm": True})
    assert status["primary"]["provider"] == "openai" and not status["validated"]
    assert len(fake.calls) == n
    with pytest.raises(ApiError, match="priced configuration"):
        app.dispatch("/api/remote-probe", {"consent": True})
    save(app)
    assert app.dispatch("/api/remote-probe", {"consent": True})["validated"]
    os.environ["DEEPSEEK_API_KEY"] = "changed-synthetic-key"
    assert not app.status()["validated"]
    with pytest.raises(ApiError):
        app.dispatch("/api/turn", payload)
    assert not any(call[0] == "/api/remote-fallback" for call in fake.calls)


def test_remote_routes_and_pagination(remote):
    app, fake, _, _ = remote
    for path in ["/api/voice-start", "/api/settings-save", "/api/audio-devices", "/api/prepare-voice",
                 "/.env", "/api/arbitrary", "https://evil.invalid"]:
        with pytest.raises(ApiError):
            app.dispatch(path, {})
    with pytest.raises(ApiError):
        app.dispatch("/api/import", {"_progress": "synthetic"})
    assert not fake.calls
    data = app.dispatch("/api/memory", {"offset": 0, "limit": 30})
    assert len(data["memories"]) == 30 and data["total"] == 60 and len(data["relations"]) == 1
    assert app.dispatch("/api/memory", {"offset": 30, "limit": 30})["memories"][0]["id"] == "m030"
    history = app.dispatch("/api/history", {"id": "synthetic", "offset": 0, "limit": 40})
    assert history["messages"][0]["content"] == "30"
    assert app.dispatch("/api/history", {"id": "synthetic", "offset": 40, "limit": 40})["messages"][-1]["content"] == "29"
    with pytest.raises(ApiError):
        app.dispatch("/api/memory", {"limit": 500})


def test_per_operation_and_textgenhub_boundary(remote, monkeypatch):
    app, _, _, _ = remote
    status = save(app, operations={"safety": {"provider": "openai", "model": "synthetic-safety"}},
                  keys={"deepseek": "synthetic-deepseek", "openai": "synthetic-openai"})
    assert status["effective"]["safety"]["provider"] == "openai"
    assert app.config().llm.operations["safety"].model == "synthetic-safety"
    with pytest.raises(ApiError, match="VIO"):
        save(app, primary={"provider": "vio", "model": "invented-agent"})
    monkeypatch.setenv("VIO_AGENT", "configured-agent")
    monkeypatch.setenv("VIO_BASE_URL", "http://127.0.0.1")
    with pytest.raises(ApiError, match="HTTPS"):
        save(app, primary={"provider": "vio", "model": "configured-agent"})
    monkeypatch.setenv("VIO_BASE_URL", "https://synthetic.invalid/v1")
    assert save(app, primary={"provider": "vio", "model": "configured-agent"},
                keys={"vio": "synthetic-vio"})["credentials"]["vio"]
    status = save(app, primary={"provider": "textgenhub.chatgpt", "model": "chatgpt"})
    assert all(v.output_budget_policy == "advisory" for v in app.config().llm.operations.values())
    status = app.dispatch("/api/remote-probe", {"consent": True})
    with pytest.raises(ApiError, match="synthetic-probe-only"):
        app.dispatch("/api/turn", {"consent": True, "fingerprint": status["fingerprint"]})


def test_bridge_executes_authenticated_request_once(remote, tmp_path):
    app, fake, store, _ = remote
    guard = ReplayGuard(tmp_path / "replay", store.read, store.write)
    client = RemoteBridgeClient(ORIGIN, TOKEN, KEY, app=app, guard=guard)
    try:
        expires = int(time.time() * 1000) + 60_000
        job = {"id": ID, "expires": expires,
               "packet": seal(KEY, "request", ID, expires, {"path": "/api/start", "body": {"method": "auto"}})}
        response = unseal(KEY, "response", ID, expires, client.execute(job))
        assert response["ok"] is True
        assert fake.calls == [("/api/start", {"method": "auto"})]
        response = unseal(KEY, "response", ID, expires, client.execute(job))
        assert response["ok"] is False
        assert len(fake.calls) == 1
        tampered = {**job, "id": "E" * 43}
        response = unseal(KEY, "response", tampered["id"], expires, client.execute(tampered))
        assert response["ok"] is False
        assert len(fake.calls) == 1
    finally:
        client.executor.shutdown()


@pytest.mark.skipif(sys.platform != "win32", reason="Real Windows DPAPI/SQLCipher acceptance")
def test_windows_dpapi_and_actual_memory_lifecycle(tmp_path, monkeypatch):
    import dotenv
    monkeypatch.setattr(dotenv, "load_dotenv", lambda: None)
    vault = tmp_path / "vault.dpapi"
    write_protected(vault, {"key": "synthetic-marker"})
    assert b"synthetic-marker" not in vault.read_bytes()
    assert read_protected(vault) == {"key": "synthetic-marker"}
    app = RemoteApplication(path=tmp_path / "settings.dpapi",
                            base_config=lambda: Config(data_dir=tmp_path / "db"))
    try:
        doc = app.dispatch("/api/import", {"essay": "Synthetic example: I enjoy drawing pictures after a long day."})
        snapshot = app.dispatch("/api/memory", {"limit": 30})
        assert snapshot["total"] == 1
        m = snapshot["memories"][0]
        assert m["sources"][0]["id"] == doc["id"]
        app.dispatch("/api/memory-review", {"id": m["id"], "action": "approved"})
        assert app.dispatch("/api/memory", {})["memories"][0]["status"] == "approved"
        app.dispatch("/api/memory-correct", {"id": m["id"], "statement": "Synthetic correction.", "confirm": True})
        corrected = app.dispatch("/api/memory", {})["memories"][0]
        assert corrected["statement"] == "Synthetic correction."
        assert corrected["id"] != m["id"]
        assert corrected["status"] == "approved"
        assert corrected["epistemic_status"] == "user_confirmed"
        assert corrected["sources"][0]["type"] == "user_correction"
        assert app.dispatch("/api/delete-document", {"id": doc["id"], "confirm": True})["deleted"]
        assert not app.dispatch("/api/documents", {})["documents"]
        remaining = app.dispatch("/api/memory", {})
        assert remaining["total"] == 1
        assert remaining["memories"][0]["id"] == corrected["id"]
        assert all(source["id"] != doc["id"] for source in remaining["memories"][0]["sources"])
        # The independent correction remains until the owner explicitly forgets it.
        app.dispatch("/api/memory-forget", {"id": corrected["id"], "confirm": True})
        assert app.dispatch("/api/memory", {})["total"] == 0

        # A memory with no independent correction is removed with its only source.
        other = app.dispatch("/api/import", {"essay": "Synthetic example: I like reading books in the evening."})
        pending = app.dispatch("/api/memory", {})["memories"]
        assert len(pending) == 1
        assert pending[0]["sources"][0]["id"] == other["id"]
        app.dispatch("/api/memory-review", {"id": pending[0]["id"], "action": "approved"})
        assert app.dispatch("/api/delete-document", {"id": other["id"], "confirm": True})["deleted"]
        assert app.dispatch("/api/memory", {})["total"] == 0
    finally:
        app.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows lock and PowerShell acceptance")
def test_windows_instance_lock_and_autostart_script_parses(tmp_path):
    lock = tmp_path / "bridge.lock"
    with single_instance(lock):
        with pytest.raises(BridgeError):
            with single_instance(lock):
                pass
    with single_instance(lock):
        pass
    script = Path(__file__).resolve().parents[2] / "scripts" / "private_autostart.ps1"
    command = "$e=$null;$t=$null;[void][System.Management.Automation.Language.Parser]::ParseFile('" + str(script).replace("'", "''") + "',[ref]$t,[ref]$e);if($e.Count){exit 1}"
    assert subprocess.run(["powershell.exe", "-NoProfile", "-Command", command], check=False).returncode == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("reply,raw_json,expected", [
    ("Blue birds rest quietly beside a small river.", '{"ok":true}', True),
    ("Too short.", '{"ok":true}', False),
    ("Blue birds rest quietly beside a small river.", 'Here: {"ok":true}', False),
    ("Blue birds rest quietly beside a small river.", '{"ok":"true"}', False),
])
async def test_textgenhub_advisory_probe_isolated(monkeypatch, reply, raw_json, expected):
    from psyche.llm import cloud
    from psyche.llm.textgenhub import TextgenhubChatGPTProvider
    from psyche.remote_workspace import probe_all

    prompts = []
    replies = iter([reply, "OK", raw_json, '{"ok":true}'])

    def ask(prompt, **kwargs):
        prompts.append(prompt)
        assert kwargs["max_trials"] == 1
        return next(replies)

    def factory(llm):
        assert llm.provider == "textgenhub.chatgpt"
        assert not llm.operations and not llm.http_adapters
        return TextgenhubChatGPTProvider(ask=ask, max_trials=llm.textgenhub.max_trials)

    monkeypatch.setattr(cloud, "provider_for", factory)
    config = Config()
    config.llm.provider = "textgenhub.chatgpt"
    config.llm.model = "chatgpt"
    result = await probe_all(config)
    assert result["textgenhub_synthetic_passed"] is expected
    assert result["textgenhub_buffered_delivery"]
    assert result["textgenhub_schema_validation"]
    assert result["textgenhub_model_identity_unavailable"] is True
    assert result["textgenhub_prompt_length_control"] is True
    assert result["ready"] is expected
    assert "model_match" not in result
    assert "hard_output_budget_enforced" not in result
    assert len(prompts) == 4
    assert all("[RESPONSE LENGTH]" in prompt for prompt in prompts)
    assert config.llm.textgenhub.max_trials == 10
    assert reply not in json.dumps(result)


@pytest.mark.asyncio
async def test_textgenhub_probe_stops_on_transport_failure(monkeypatch):
    from psyche.llm import cloud
    from psyche.llm.textgenhub import TextgenhubChatGPTProvider
    from psyche.remote_workspace import probe_all

    calls = []

    def ask(prompt, **kwargs):
        calls.append(prompt)
        raise RuntimeError("synthetic-secret-marker")

    monkeypatch.setattr(cloud, "provider_for", lambda llm: TextgenhubChatGPTProvider(ask=ask))
    config = Config()
    config.llm.provider = "textgenhub.chatgpt"
    result = await probe_all(config)
    assert len(calls) == 1
    assert not result["textgenhub_synthetic_passed"] and not result["ready"]
    assert "synthetic-secret-marker" not in json.dumps(result)


@pytest.mark.asyncio
async def test_mixed_configuration_does_not_certify_untested_api_provider(monkeypatch):
    from psyche import remote_workspace
    from psyche.config import OperationLLMConfig

    async def probe(config):
        return {"ready": True, "textgenhub_synthetic_passed": True}

    monkeypatch.setattr(remote_workspace, "probe_textgenhub", probe)
    config = Config()
    config.llm.operations["extraction"] = OperationLLMConfig(provider="textgenhub.chatgpt")
    result = await remote_workspace.probe_all(config)
    assert result["textgenhub_synthetic_passed"] is True
    assert result["textgenhub_only_configuration"] is False
    assert result["ready"] is False


def test_textgenhub_real_probe_success_is_cached_but_personal_content_remains_blocked(remote, monkeypatch):
    from psyche.llm import cloud
    from psyche.llm.textgenhub import TextgenhubChatGPTProvider
    from psyche.remote_workspace import probe_all

    app, fake, store, _ = remote
    replies = iter(["Blue birds rest quietly beside a small river.", "OK", '{"ok":true}', '{"ok":true}'])
    monkeypatch.setattr(cloud, "provider_for", lambda llm: TextgenhubChatGPTProvider(
        ask=lambda *_args, **_kwargs: next(replies),
    ))
    app.probe = probe_all
    save(app, primary={"provider": "textgenhub.chatgpt", "model": "chatgpt"})
    status = app.dispatch("/api/remote-probe", {"consent": True})
    assert status["validated"] is True
    assert status["validation"]["textgenhub_synthetic_passed"] is True
    assert status["textgenhub_personal_allowed"] is False
    assert store.read(app.path)["validation"]["checks"]["ready"] is True
    with pytest.raises(ApiError, match="synthetic-probe-only"):
        app.dispatch("/api/turn", {"consent": True, "fingerprint": status["fingerprint"]})
    assert not fake.calls


def test_bridge_wakes_for_completed_request_without_shortening_idle_poll(remote, tmp_path, monkeypatch):
    from concurrent.futures import Future
    from psyche import remote_bridge

    app, *_ = remote
    client = RemoteBridgeClient(ORIGIN, TOKEN, KEY, app=app)
    sleeps, waits = [], []
    try:
        monkeypatch.setattr(remote_bridge, "wait", lambda futures, timeout: waits.append((futures, timeout)))
        client._wait_next_poll(sleeps.append)
        assert sleeps == [client.poll_seconds]
        future = Future()
        client.future = future
        client._wait_next_poll(sleeps.append)
        assert waits == [((future,), client.poll_seconds)]
        future.set_result("synthetic")
        client._wait_next_poll(sleeps.append)
        assert len(waits) == 2
        assert sleeps == [client.poll_seconds]
    finally:
        client.executor.shutdown(wait=True)


def test_pilot_stored_context_host_ceiling_and_request_copy(remote):
    from psyche.web import conversation_config

    app, fake, _, base = remote
    base.privacy.stored_context_allowed = False
    save(app, keys={"deepseek": "synthetic-key"})
    app.dispatch("/api/pilot-budget", {"limit_nano_usd": 50_000_000, "confirm": True})
    status = app.dispatch("/api/remote-probe", {"consent": True})
    assert status["stored_context_allowed"] is False
    payload = {"id": "synthetic", "message": "Synthetic", "consent": True,
               "fingerprint": status["fingerprint"], "auto_extract": False}
    with pytest.raises(ApiError, match="Stored context is disabled"):
        app.dispatch("/api/turn", {**payload, "use_stored_context": True})
    assert not fake.calls
    app.dispatch("/api/turn", payload)
    assert fake.calls[-1][1]["use_stored_context"] is False
    base.privacy.stored_context_allowed = True
    base.longitudinal.enabled = True
    effective = conversation_config(base, {**payload, "use_stored_context": False})
    assert not effective.privacy.stored_context_allowed and not effective.longitudinal.enabled
    assert base.privacy.stored_context_allowed and base.longitudinal.enabled
    assert effective.safety.enabled


def test_pilot_context_opt_out_skips_stored_reads_preserving_current_session():
    from psyche.conversation.context_assembly import ContextAssembler

    class StoreWithoutStoredAccess:
        def get_message_records(self, session_id):
            return [{"role": "user", "content": "Current session marker", "id": "m1"}]

        def list_sessions(self):
            return [("s", "supportive", "text", "2026-01-01", "active")]

        def search_memories(self, *args, **kwargs):
            raise AssertionError("stored memory read while opted out")

        def get_current_memory_profile(self):
            raise AssertionError("profile read while opted out")

        def list_active_context(self):
            raise AssertionError("active context read while opted out")

        def search_longitudinal_items(self, *args, **kwargs):
            raise AssertionError("longitudinal search while opted out")

    config = Config()
    config.privacy.stored_context_allowed = False
    config.longitudinal.enabled = True
    context = ContextAssembler(StoreWithoutStoredAccess(), config).assemble("s", "Fictional current turn")
    assert context.messages[0].role == "system"
    assert any("Current session marker" in message.content for message in context.messages)
    assert context.messages[-1].content == "Fictional current turn"
    assert not context.longitudinal_items and not context.inactive_longitudinal_items


def test_paid_workspace_admission_rejects_before_probe_or_task(remote, monkeypatch):
    from datetime import date
    from psyche.llm import pilot_budget

    app, fake, store, _ = remote
    save(app, keys={"deepseek": "synthetic-key"})
    calls = []

    async def probe(config):
        calls.append("probe")
        return {"ready": True}

    app.probe = probe
    with pytest.raises(ApiError, match="Configure the cumulative"):
        app.dispatch("/api/remote-probe", {"consent": True})
    assert not calls and not fake.calls
    app.dispatch("/api/pilot-budget", {"limit_nano_usd": 5_000_000, "confirm": True})
    with pytest.raises(ApiError, match="Insufficient remaining"):
        app.dispatch("/api/remote-probe", {"consent": True})
    assert not calls
    app.dispatch("/api/pilot-budget", {"limit_nano_usd": 50_000_000, "confirm": True})
    status = app.dispatch("/api/remote-probe", {"consent": True})
    assert calls == ["probe"] and status["validated"]
    payload = {"consent": True, "fingerprint": status["fingerprint"], "message": "Fictional"}
    app.dispatch("/api/pilot-budget", {"limit_nano_usd": 0, "confirm": True})
    for path in ("/api/turn", "/api/extract", "/api/document-connections", "/api/suggest-connections"):
        with pytest.raises(ApiError, match="Insufficient remaining"):
            app.dispatch(path, payload)
    with pytest.raises(ApiError, match="Insufficient remaining"):
        app.dispatch("/api/remote-probe", {"consent": True})
    assert app.is_validated()
    assert not fake.calls
    app.dispatch("/api/pilot-budget", {"limit_nano_usd": 50_000_000, "confirm": True})
    monkeypatch.setattr(pilot_budget, "PRICE_VALID_THROUGH", date(2000, 1, 1))
    with pytest.raises(ApiError, match="pricing expired"):
        app.dispatch("/api/turn", payload)
    assert not fake.calls and calls == ["probe"]


def test_restricted_encrypted_request_denied_without_dispatch_and_replay(remote, tmp_path, monkeypatch):
    app, fake, store, _ = remote
    monkeypatch.setenv("PSYCHE_RESTRICTED_BETA", "1")
    guard = ReplayGuard(tmp_path / "replay", store.read, store.write)
    client = RemoteBridgeClient(ORIGIN, TOKEN, KEY, app=app, guard=guard)
    expires = int(time.time() * 1000) + 60_000
    marker = "synthetic-credential-test-marker"
    packet = seal(KEY, "request", ID, expires, {"path": "/api/remote-settings-save", "body": {"key": marker}})
    try:
        assert marker not in json.dumps(packet)
        command = {"id": ID, "expires": expires, "packet": packet}
        answer = unseal(KEY, "response", ID, expires, client.execute(command))
        assert answer["status"] == 403 and answer["ok"] is False
        assert marker not in json.dumps(answer) and not fake.calls
        replay = unseal(KEY, "response", ID, expires, client.execute(command))
        assert replay["status"] == 403 and not fake.calls
    finally:
        client.executor.shutdown(wait=True)
