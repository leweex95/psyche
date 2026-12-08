"""Ephemeral encrypted remote voice session, using the existing voice pipeline.

Browser audio and local synthesis travel only as authenticated encrypted
packets. No audio files, retries, provider fallback or raw transport logging.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import struct
import threading
import time
from pathlib import Path

from .cloud_bridge import BridgeError
from .remote_crypto import IDENT
from .web import ApiError, METHODS
from .web_tasks import extraction_config
from .web_voice import LocalTestResponder
from .voice.events import AudioFrame

FRAME_BYTES = 960  # 30 ms, mono PCM16 at 16 kHz
MAX_PACKET = 65536
MAX_SESSION = 15 * 60
MAX_MIC_BATCH = FRAME_BYTES * 4
ACK_TIMEOUT = 8


class VoiceCipher:
    """Distinct authenticated domain and strictly ordered per-direction counters."""

    def __init__(self, key, ident, send_direction):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        if not isinstance(ident, str) or not IDENT.fullmatch(ident) or send_direction not in {"up", "down"}:
            raise BridgeError("Invalid voice connection.")
        self.cipher = AESGCM(key)
        self.ident = ident
        self.send_direction = send_direction
        self.send_seq = self.recv_seq = 0

    def aad(self, direction, sequence):
        return f"psyche-voice-v1|{self.ident}|{direction}|{sequence}".encode("ascii")

    def seal(self, value):
        data = json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
        if len(data) > MAX_PACKET - 36:
            raise BridgeError("Voice packet exceeds limit.")
        seq = self.send_seq
        nonce = os.urandom(12)
        result = struct.pack(">Q", seq) + nonce + self.cipher.encrypt(nonce, data, self.aad(self.send_direction, seq))
        self.send_seq += 1
        return result

    def open(self, packet):
        if not isinstance(packet, bytes) or not 36 <= len(packet) <= MAX_PACKET:
            raise BridgeError("Invalid encrypted voice packet.")
        seq = struct.unpack(">Q", packet[:8])[0]
        if seq != self.recv_seq:
            raise BridgeError("Voice packet order invalid.")
        direction = "up" if self.send_direction == "down" else "down"
        try:
            value = json.loads(self.cipher.decrypt(packet[8:20], packet[20:], self.aad(direction, seq)))
        except Exception:
            raise BridgeError("Voice packet authentication failed.") from None
        if not isinstance(value, dict):
            raise BridgeError("Invalid voice packet.")
        self.recv_seq += 1
        return value


class BrowserAudio:
    """Continuous input and one bounded acknowledged output chunk at a time."""

    def __init__(self, send):
        self.send = send
        self.input = asyncio.Queue(maxsize=32)
        self.pending = {}
        self.sequence = 0

    def receive(self, message):
        kind = message.get("kind")
        if kind == "mic" and set(message) == {"kind", "pcm"}:
            encoded = message["pcm"]
            if not isinstance(encoded, str) or len(encoded) > MAX_MIC_BATCH * 2:
                raise BridgeError("Invalid browser microphone data.")
            try:
                pcm = base64.b64decode(encoded, validate=True)
            except ValueError:
                raise BridgeError("Invalid browser microphone data.") from None
            if not FRAME_BYTES <= len(pcm) <= MAX_MIC_BATCH or len(pcm) % FRAME_BYTES:
                raise BridgeError("Invalid browser microphone frame size.")
            for offset in range(0, len(pcm), FRAME_BYTES):
                try:
                    self.input.put_nowait(AudioFrame(data=pcm[offset:offset+FRAME_BYTES],
                                                     sample_rate=16000, captured_at=time.perf_counter()))
                except asyncio.QueueFull:
                    raise BridgeError("Browser microphone overflow.") from None
        elif kind == "ack" and set(message) == {"kind", "id"} and type(message["id"]) is int:
            # Late acknowledgments from cancelled audio must never complete new audio.
            ack = self.pending.get(message["id"])
            if ack is not None and not ack.done():
                ack.set_result(None)
            elif not 0 <= message["id"] < self.sequence:
                raise BridgeError("Invalid browser playback acknowledgment.")
        else:
            raise BridgeError("Unsupported voice message.")

    async def frames(self):
        while True:
            yield await self.input.get()

    async def wait_oldest(self):
        if self.pending:
            ident = next(iter(self.pending))
            await asyncio.wait_for(self.pending[ident], ACK_TIMEOUT)
            self.pending.pop(ident, None)

    async def drain(self):
        # The sentence marker may only become durable after all prior
        # scheduled audio has been acknowledged by browser playback.
        while self.pending:
            await self.wait_oldest()

    async def play(self, chunks, interrupted):
        try:
            async for chunk in chunks:
                if interrupted.is_set():
                    break
                if not chunk or len(chunk) > 4096 or len(chunk) % 2:
                    raise BridgeError("Invalid local speech audio.")
                ident = self.sequence
                self.sequence += 1
                self.pending[ident] = asyncio.get_running_loop().create_future()
                await self.send({"kind": "audio", "id": ident, "pcm": base64.b64encode(chunk).decode("ascii")})
                # A three-chunk window avoids a network round-trip gap
                # between each 85 ms audio chunk, but stays bounded.
                if len(self.pending) >= 3:
                    await self.wait_oldest()
            await self.drain()
        finally:
            for ack in self.pending.values():
                if not ack.done():
                    ack.cancel()
            self.pending.clear()


def local_components(config):
    """Reuse cached local models; never initiate downloads remotely."""
    from faster_whisper import WhisperModel
    from .voice.synthesis import LocalPiperSynthesizer
    from .voice.transcription import LocalWhisperTranscriber
    from .voice.vad import UtteranceSegmenter, WebRtcSpeechClassifier

    root = Path(config.data_dir) / "models"
    settings = config.voice

    def cached_whisper(*args, **kwargs):
        return WhisperModel(*args, **kwargs, local_files_only=True)

    def no_download(*_args):
        raise BridgeError("Prepare local Piper voice before starting browser voice.")

    transcriber = LocalWhisperTranscriber(settings.stt_model, root / "faster-whisper", model_factory=cached_whisper)
    synth = LocalPiperSynthesizer(settings.tts_voice, root / "piper", downloader=no_download)
    transcriber.prepare()
    synth.prepare()
    vad = UtteranceSegmenter(WebRtcSpeechClassifier(settings.vad.aggressiveness),
                             sample_rate=16000, frame_ms=30,
                             end_silence_ms=settings.vad.end_silence_ms, pre_roll_ms=settings.vad.pre_roll_ms)
    return vad, transcriber, synth


class RemoteVoice:
    def __init__(self, origin, token, key, app, *, connector=None, components=local_components):
        self.origin, self.token, self.key, self.app = origin, token, key, app
        self.connector, self.components = connector, components
        self.thread = None
        self.stop_event = threading.Event()
        self.connected = threading.Event()
        self.failed = False

    @property
    def active(self):
        return self.thread is not None and self.thread.is_alive()

    def prepare(self, ident, body):
        if self.active or self.app.tasks_active_for_voice():
            raise ApiError(409, "Wait for the active workspace operation to finish.")
        if (set(body) != {"mode", "method", "consent", "fingerprint", "auto_extract"}
                or body.get("mode") not in {"test", "conversation"}
                or body.get("method") not in METHODS
                or body.get("consent") is not True or type(body.get("auto_extract")) is not bool):
            raise ApiError(400, "Confirm voice mode and provider consent.")
        diagnostic = body["mode"] == "test"
        if diagnostic:
            config = self.app.base_config()
            if body["auto_extract"]:
                raise ApiError(400, "The voice test does not extract or save memory.")
        else:
            self.app.check_cloud(body, "/api/turn")
            config = extraction_config(self.app.config(), body["auto_extract"])
        self.stop_event.clear()
        self.connected.clear()
        self.failed = False
        self.thread = threading.Thread(target=self._worker, args=(ident, config, body["method"], diagnostic),
                                       name="psyche-remote-voice", daemon=True)
        self.thread.start()
        if not self.connected.wait(10) or self.failed:
            self.stop_event.set()
            raise ApiError(503, "Voice connection unavailable. Check the updated Worker and local voice dependencies.")
        return {"id": ident, "mode": body["mode"], "max_seconds": MAX_SESSION}

    def stop(self):
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join(timeout=12)

    def _worker(self, ident, config, method, diagnostic):
        try:
            asyncio.run(self._run(ident, config, method, diagnostic))
        except Exception:
            self.failed = True
        finally:
            self.connected.set()

    async def _run(self, ident, config, method, diagnostic):
        from websockets.asyncio.client import connect

        class NoRedirect(connect):
            def process_redirect(self, exc):
                return exc

        # No proxy or redirects with bridge authentication. Never log frames.
        logger = logging.Logger("psyche.remote.voice", logging.CRITICAL + 1)
        connector = self.connector or NoRedirect
        url = self.origin.replace("https://", "wss://", 1) + "/bridge/voice/" + ident
        async with connector(url, additional_headers={"Authorization": "Bearer " + self.token},
                             proxy=None, compression=None, max_size=MAX_PACKET, max_queue=16,
                             open_timeout=8, close_timeout=2, logger=logger) as socket:
            self.connected.set()
            cipher = VoiceCipher(self.key, ident, "down")
            lock = asyncio.Lock()

            async def send(value):
                async with lock:
                    await asyncio.wait_for(socket.send(cipher.seal(value)), 5)

            async def stop_watch():
                while not self.stop_event.is_set():
                    await asyncio.sleep(.1)

            async def drive():
                # Relay-ready is metadata only. Browser must authenticate
                # possession of the pairing key before speech/model work.
                if await asyncio.wait_for(socket.recv(), 30) != "ready":
                    raise BridgeError("Voice peer unavailable.")
                hello = cipher.open(await asyncio.wait_for(socket.recv(), 10))
                if hello != {"kind": "hello"}:
                    raise BridgeError("Voice handshake failed.")
                await send({"kind": "state", "state": "preparing"})
                # Do not accept microphone audio before local models are ready.
                vad, transcriber, synth = await asyncio.to_thread(self.components, config)
                audio = BrowserAudio(send)

                class BrowserTranscriber:
                    async def transcribe(self, frames):
                        await send({"kind": "state", "state": "transcribing"})
                        return await transcriber.transcribe(frames)
                async def receive():
                    while True:
                        value = cipher.open(await socket.recv())
                        if value == {"kind": "stop"}:
                            return
                        audio.receive(value)

                async def on_event(event):
                    kind = event.type.value
                    if kind == "error":
                        await send({"kind": "state", "state": "error"})
                    elif kind in {"transcript_final", "response_text_delta", "speech_started",
                                  "generation_started", "playback_started", "playback_interrupted",
                                  "turn_completed"}:
                        value = {"kind": "event", "event": kind, "turn": event.turn_id}
                        # Diagnostic speech is not retained or returned as text.
                        if not diagnostic and kind in {"transcript_final", "response_text_delta"}:
                            value["text"] = str(event.payload.get("text", ""))[:20000]
                        await send(value)

                from .voice.pipeline import VoiceTurnPipeline
                db = provider = orch = sid = None
                try:
                    if diagnostic:
                        orch = LocalTestResponder()
                        sid = "remote-voice-test"
                    else:
                        from .conversation.orchestrator import ConversationOrchestrator
                        from .llm.cloud import providers_for
                        db = self.app.database(config.data_dir)
                        provider = providers_for(config.llm)
                        orch = ConversationOrchestrator(db, provider, config)
                        sid = await orch.start_session(method, "voice")
                        await orch.start_extraction_worker()
                    pipeline = VoiceTurnPipeline(orch, audio, vad, BrowserTranscriber(), synth, audio, on_event=on_event)
                    await send({"kind": "state", "state": "listening"})
                    tasks = {asyncio.create_task(receive()), asyncio.create_task(pipeline.run(sid))}
                    try:
                        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                        for task in done:
                            task.result()
                    finally:
                        for task in tasks:
                            if not task.done():
                                task.cancel()
                        await asyncio.gather(*tasks, return_exceptions=True)
                finally:
                    try:
                        if not diagnostic and orch is not None and sid is not None:
                            await orch.end_session(sid)
                    finally:
                        try:
                            if not diagnostic and orch is not None:
                                await orch.close_extraction_worker()
                        finally:
                            try:
                                if provider is not None:
                                    await provider.aclose()
                            finally:
                                if db is not None:
                                    db.close()

            tasks = {asyncio.create_task(drive()), asyncio.create_task(stop_watch()),
                     asyncio.create_task(socket.wait_closed())}
            try:
                done, _ = await asyncio.wait(tasks, timeout=MAX_SESSION, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
            except Exception:
                try:
                    await send({"kind": "state", "state": "error"})
                except Exception:
                    pass
                raise
            finally:
                for task in tasks:
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
