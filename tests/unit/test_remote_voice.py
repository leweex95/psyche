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
