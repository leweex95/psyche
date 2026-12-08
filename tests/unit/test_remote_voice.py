"""Synthetic voice transport, no hardware or provider calls."""
import asyncio
import base64
from types import SimpleNamespace

import pytest

from psyche.cloud_bridge import BridgeError
from psyche.remote_voice import BrowserAudio, RemoteVoice, VoiceCipher, FRAME_BYTES
from psyche.web import ApiError

KEY = bytes(range(32))
ID = "A" * 43


def test_voice_cipher_order_direction_and_connection_binding():
    down = VoiceCipher(KEY, ID, "down")
    up = VoiceCipher(KEY, ID, "up")
    first = down.seal({"kind": "state", "state": "listening"})
    second = down.seal({"kind": "state", "state": "speaking"})
    with pytest.raises(BridgeError):
        up.open(second)
    with pytest.raises(BridgeError):
        VoiceCipher(KEY, "B" * 43, "up").open(first)
    with pytest.raises(BridgeError):
        down.open(first)
    assert up.open(first)["state"] == "listening"
    with pytest.raises(BridgeError):
        up.open(first)
    assert up.open(second)["state"] == "speaking"


@pytest.mark.asyncio
async def test_browser_audio_frames_and_acknowledged_playback():
    sent = []
    async def send(value):
        sent.append(value)
    audio = BrowserAudio(send)
    audio.receive({"kind": "mic", "pcm": base64.b64encode(bytes(FRAME_BYTES * 2)).decode()})
    frames = audio.frames()
    assert len((await anext(frames)).data) == FRAME_BYTES
    assert (await anext(frames)).sample_rate == 16000
    with pytest.raises(BridgeError):
        audio.receive({"kind": "mic", "pcm": "AAAA"})
    async def chunks():
        yield b"\0\0" * 100
    task = asyncio.create_task(audio.play(chunks(), asyncio.Event()))
    await asyncio.sleep(0)
    assert sent[0]["id"] == 0 and not task.done()
    audio.receive({"kind": "ack", "id": 0})
    await asyncio.wait_for(task, 1)


def test_voice_rejects_unconsented_or_busy_preparation():
    app = SimpleNamespace(tasks_active_for_voice=lambda: True)
    voice = RemoteVoice("https://example.invalid", "token", KEY, app)
    with pytest.raises(ApiError):
        voice.prepare(ID, {})
    app.tasks_active_for_voice = lambda: False
    with pytest.raises(ApiError):
        voice.prepare(ID, {"mode": "test", "method": "auto", "consent": False,
                           "fingerprint": "", "auto_extract": False})


@pytest.mark.asyncio
async def test_remote_sentence_marker_waits_for_playback_ack():
    from psyche.voice.queues import PlaybackQueue

    sent = []
    async def send(value):
        sent.append(value)
    audio = BrowserAudio(send)
    queue = PlaybackQueue()
    await queue.put(b"\0\0" * 100)
    await queue.put(b"\0\0" * 100)
    await queue.mark_spoken("Synthetic sentence.")
    await queue.finish()
    task = asyncio.create_task(audio.play(queue.chunks(before_marker=audio.drain), queue.interrupted))
    for _ in range(100):
        if len(sent) == 2:
            break
        await asyncio.sleep(.001)
    assert len(sent) == 2 and not queue.played_text
    audio.receive({"kind": "ack", "id": 0})
    await asyncio.sleep(.01)
    assert not queue.played_text
    audio.receive({"kind": "ack", "id": 1})
    await asyncio.wait_for(task, 1)
    assert queue.played_text == ["Synthetic sentence."]


@pytest.mark.asyncio
async def test_remote_interruption_never_persists_unacknowledged_sentence():
    from psyche.voice.queues import PlaybackQueue

    sent = asyncio.Event()
    async def send(value):
        sent.set()
    audio = BrowserAudio(send)
    queue = PlaybackQueue()
    await queue.put(b"\0\0" * 100)
    await queue.mark_spoken("Not yet heard.")
    task = asyncio.create_task(audio.play(queue.chunks(before_marker=audio.drain), queue.interrupted))
    await asyncio.wait_for(sent.wait(), 1)
    await queue.interrupt()
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert queue.played_text == []
    audio.receive({"kind": "ack", "id": 0})  # stale; cannot acknowledge new audio


@pytest.mark.asyncio
async def test_remote_diagnostic_runs_production_pipeline_over_encrypted_socket():
    from psyche.config import Config
    from psyche.voice.vad import UtteranceSegmenter

    class TestClassifier:
        def is_speech(self, data, sample_rate):
            return any(data)

    class TestSTT:
        async def transcribe(self, frames):
            assert all(f.sample_rate == 16000 and len(f.data) == FRAME_BYTES for f in frames)
            return "Synthetic phrase."

    class TestTTS:
        async def synthesize(self, text):
            assert text
            yield b"\0\0" * 100

    class Socket:
        def __init__(self):
            self.messages = asyncio.Queue()
            self.closed = asyncio.Event()
            self.client = VoiceCipher(KEY, ID, "up")
            self.events = []
            self.audio_chunks = 0

        async def recv(self):
            return await self.messages.get()

        async def send(self, packet):
            value = self.client.open(packet)
            self.events.append(value)
            if value == {"kind": "state", "state": "listening"}:
                voiced = b"\1\0" * (FRAME_BYTES // 2)
                for pcm in (voiced * 4, voiced * 4, bytes(FRAME_BYTES * 4), bytes(FRAME_BYTES * 4)):
                    self.messages.put_nowait(self.client.seal({"kind": "mic", "pcm": base64.b64encode(pcm).decode()}))
            elif value["kind"] == "audio":
                self.audio_chunks += 1
                self.messages.put_nowait(self.client.seal({"kind": "ack", "id": value["id"]}))
            elif value.get("event") == "turn_completed":
                self.messages.put_nowait(self.client.seal({"kind": "stop"}))

        async def wait_closed(self):
            await self.closed.wait()

        async def __aenter__(self):
            self.messages.put_nowait("ready")
            self.messages.put_nowait(self.client.seal({"kind": "hello"}))
            return self

        async def __aexit__(self, *_args):
            self.closed.set()

    socket = Socket()
    def connector(url, **kwargs):
        assert url == "wss://psyche-private.fixture.workers.dev/bridge/voice/" + ID
        assert kwargs["proxy"] is None and kwargs["compression"] is None
        return socket
    def forbidden(*_args):
        pytest.fail("Diagnostic must not access the database or provider")
    app = SimpleNamespace(database=forbidden, check_cloud=forbidden)
    voice = RemoteVoice("https://psyche-private.fixture.workers.dev", "synthetic-token", KEY, app,
                        connector=connector, components=lambda _: (
                            UtteranceSegmenter(TestClassifier(), end_silence_ms=120, pre_roll_ms=0),
                            TestSTT(), TestTTS()))
    await asyncio.wait_for(voice._run(ID, Config(), "auto", True), 5)
    assert socket.closed.is_set()
    assert socket.audio_chunks >= 1
    assert any(v.get("event") == "turn_completed" for v in socket.events)
    assert all("text" not in v for v in socket.events)
    assert not any(v.get("state") == "error" for v in socket.events)
