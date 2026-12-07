from contextlib import nullcontext
import json
import sys
from io import BytesIO
from types import SimpleNamespace
from email.message import Message
from urllib.error import HTTPError, URLError

import pytest

from psyche import cloud_bridge as bridge

ORIGIN = "https://psyche-private.fixture.workers.dev"
TOKEN = "B" * 43
ID = "C" * 43


class Response(BytesIO):
    def __init__(self, value, *, raw=None, content_type="application/json"):
        super().__init__(raw if raw is not None else json.dumps(value).encode())
        self.status = 200
        self.headers = Message()
        self.headers["Content-Type"] = content_type


class Opener:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.requests = []

    def open(self, request, timeout):
        self.requests.append((request, timeout))
        result = next(self.responses)
        if isinstance(result, Exception):
            raise result
        return result


def test_ping_protocol_no_arbitrary_dispatch():
    opener = Opener([Response({"protocol": 1, "command": {"op": "ping", "id": ID}}),
                     Response({"protocol": 1, "accepted": True})])
    client = bridge.BridgeClient(ORIGIN, TOKEN, opener=opener)
    assert client.step()
    assert [r.full_url for r, _ in opener.requests] == [ORIGIN + "/bridge/poll", ORIGIN + "/bridge/ack"]
    assert [json.loads(r.data) for r, _ in opener.requests] == [{"protocol": 1}, {"protocol": 1, "id": ID}]
    assert all(r.get_header("Authorization") == "Bearer " + TOKEN and timeout == 8
               for r, timeout in opener.requests)
    assert all(r.get_header("Origin") is None for r, _ in opener.requests)


@pytest.mark.parametrize("command", [
    {"op": "read_file", "id": ID}, {"op": "ping", "id": ID, "message": "synthetic"},
    {"op": "ping", "id": "../etc/passwd"}, ["ping"], {"op": "turn", "id": ID},
])
def test_untrusted_commands_rejected(command):
    opener = Opener([Response({"protocol": 1, "command": command})])
    with pytest.raises(bridge.BridgeError, match="Unsupported bridge command"):
        bridge.BridgeClient(ORIGIN, TOKEN, opener=opener).step()
    assert len(opener.requests) == 1


@pytest.mark.parametrize("origin", [
    "http://psyche-private.fixture.workers.dev", "https://evil.invalid",
    ORIGIN + "/", ORIGIN + "/bridge", ORIGIN + ":443", ORIGIN + "?x=y",
    "https://psyche-private.fixture.workers.dev.evil.invalid",
    "https://user@psyche-private.fixture.workers.dev",
])
def test_origin_is_pinned(origin):
    with pytest.raises(bridge.BridgeError):
        bridge.BridgeClient(origin, TOKEN)


def test_no_redirect_or_oversized_response():
    assert bridge.NoRedirect().redirect_request(None, None, 302, "", {}, "https://evil.invalid") is None
    opener = Opener([Response(None, raw=b"x" * (bridge.MAX_RESPONSE + 1))])
    with pytest.raises(bridge.BridgeError, match="exceeded"):
        bridge.BridgeClient(ORIGIN, TOKEN, opener=opener).step()


def test_http_errors_sanitized():
    error = HTTPError(ORIGIN, 403, "synthetic secret marker", {}, BytesIO(b"private"))
    with pytest.raises(bridge.BridgeError, match="authorization rejected") as caught:
        bridge.BridgeClient(ORIGIN, TOKEN, opener=Opener([error])).step()
    assert "secret marker" not in str(caught.value)


def test_automatic_recovery_backoff_and_no_secret_output(monkeypatch):
    client = bridge.BridgeClient(ORIGIN, TOKEN, opener=Opener([]))
    values = iter([URLError("secret"), URLError("secret"), False, True, KeyboardInterrupt()])
    sleeps, reports, opened = [], [], []

    def step():
        value = next(values)
        if isinstance(value, KeyboardInterrupt):
            raise value
        if isinstance(value, URLError):
            raise bridge.BridgeError("Unavailable.")
        return value

    monkeypatch.setattr(client, "step", step)
    client.run(sleep=sleeps.append, report=reports.append, jitter=lambda a, b: 0, on_connect=opened.append)
    assert sleeps == [10, 20, 10, 10]
    assert opened == [ORIGIN]
    assert reports.count("Connected to private workspace.") == 1
    assert "Synthetic connection test acknowledged." in reports
    assert TOKEN not in " ".join(reports)


@pytest.mark.skipif(sys.platform != "win32", reason="Real Windows DPAPI acceptance")
def test_settings_dpapi_roundtrip(tmp_path):
    path = tmp_path / "bridge.dpapi"
    bridge.save_settings(path, ORIGIN, TOKEN)
    assert TOKEN.encode() not in path.read_bytes()
    assert bridge.load_settings(path) == (ORIGIN, TOKEN)
    replacement = "D" * 43
    bridge.save_settings(path, ORIGIN, replacement)
    assert bridge.load_settings(path) == (ORIGIN, replacement)
    assert not list(tmp_path.glob(".bridge-*.tmp"))


def test_no_plaintext_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(bridge.sys, "platform", "linux")
    path = tmp_path / "bridge.dpapi"
    with pytest.raises(bridge.BridgeError):
        bridge.save_settings(path, ORIGIN, TOKEN)
    assert not path.exists()


def test_setup_uses_hidden_prompt_and_reuses_settings(tmp_path, monkeypatch):
    path = tmp_path / "bridge.dpapi"
    monkeypatch.setattr(bridge, "settings_path", lambda: path)
    monkeypatch.setattr(bridge, "single_instance", lambda p: nullcontext())
    from psyche import remote_bridge
    monkeypatch.setattr(remote_bridge, "pairing", lambda *args: None)
    monkeypatch.setattr(bridge.sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr("builtins.input", lambda _: ORIGIN)
    monkeypatch.setattr(bridge.getpass, "getpass", lambda _: TOKEN)
    calls = []

    def save(p, origin, token):
        assert (p, origin, token) == (path, ORIGIN, TOKEN)
        p.touch()
        calls.append("save")

    monkeypatch.setattr(bridge, "save_settings", save)
    monkeypatch.setattr(bridge, "load_settings", lambda p: (ORIGIN, TOKEN))
    monkeypatch.setattr(bridge, "BridgeClient", lambda o, t: SimpleNamespace(run=lambda **kw: calls.append("run")))
    bridge.start_bridge()
    bridge.start_bridge()
    bridge.start_bridge(configure=True)
    assert calls == ["save", "run", "run", "save", "run"]
