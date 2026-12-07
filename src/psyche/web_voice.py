"""Local hardware voice adapter; only state and audio levels reach the browser."""
import asyncio
import math
import struct
import threading
import time

from .web_tasks import extraction_config

LEASE_SECONDS = 12


def level(pcm):
    if not pcm or len(pcm) % 2:
        return 0.0
    samples = [v[0] for v in struct.iter_unpack("<h", pcm)]
    return min(1.0, math.sqrt(sum(x * x for x in samples) / len(samples)) / 32768 * 5)


class MeteredMicrophone:
    def __init__(self, source, meter):
        self.source, self.meter = source, meter

    async def frames(self):
        async for frame in self.source.frames():
            self.meter("input", level(frame.data))
            yield frame


class MeteredPlayer:
    def __init__(self, player, meter):
        self.player, self.meter = player, meter

    async def play(self, chunks, interrupted):
        async def measured():
            async for chunk in chunks:
                self.meter("output", level(chunk))
                yield chunk
        try:
            await self.player.play(measured(), interrupted)
        finally:
            self.meter("output", 0.0)


class VoiceController:
    def __init__(self, services):
        self.services = services
        self.lock = threading.Lock()
        self.thread = None
        self.stop_event = threading.Event()
        self.deadline = 0.0
        self.state = {"state": "idle", "input": 0.0, "output": 0.0, "id": None, "error": None}

    @property
    def active(self):
        return self.thread is not None and self.thread.is_alive()

    def update(self, **values):
        with self.lock:
            self.state.update(values)

    def meter(self, key, value):
        self.update(**{key: value})

    def snapshot(self):
        with self.lock:
            self.deadline = time.monotonic() + LEASE_SECONDS
            return dict(self.state, active=self.active)

    def start(self, method, auto_extract=False):
        if self.active:
            raise RuntimeError("Voice is already active.")
        self.stop_event.clear()
        with self.lock:
            self.deadline = time.monotonic() + LEASE_SECONDS
            self.state = {"state": "preparing", "input": 0.0, "output": 0.0, "id": None, "error": None}
        self.thread = threading.Thread(target=self._worker, args=(method, auto_extract), name="psyche-voice")
        self.thread.start()

    def stop(self):
        self.stop_event.set()

    def join(self):
        if self.thread is not None:
            self.thread.join()

    def expired(self):
        with self.lock:
            return self.stop_event.is_set() or time.monotonic() > self.deadline

    def _worker(self, method, auto_extract):
        db = None
        try:
            config, db = self.services()
            if (not config.privacy.cloud_processing_allowed or not config.safety.enabled
                    or (getattr(getattr(config, "extraction", None), "async_enabled", False) and not auto_extract)):
                raise RuntimeError("Restricted voice settings changed.")
            asyncio.run(self._run(extraction_config(config, auto_extract), db, method))
        except Exception:
            self.update(state="error", error="Voice failed. Check local models, devices and provider settings.")
        finally:
            if db is not None:
                db.close()
            with self.lock:
                if self.state["state"] != "error":
                    self.state["state"] = "idle"
                self.state.update(input=0.0, output=0.0)

    async def _run(self, config, db, method):
        from .conversation.orchestrator import ConversationOrchestrator
        from .llm.cloud import providers_for
        from .voice.audio import SoundDeviceMicrophone
        from .voice.pipeline import VoiceTurnPipeline
        from .voice.playback import SoundDeviceAudioPlayer
        from .voice.synthesis import LocalPiperSynthesizer
        from .voice.transcription import LocalWhisperTranscriber
        from .voice.vad import UtteranceSegmenter, WebRtcSpeechClassifier

        voice = config.voice
        transcriber = LocalWhisperTranscriber(voice.stt_model, config.data_dir / "models" / "faster-whisper")
        synth = LocalPiperSynthesizer(voice.tts_voice, config.data_dir / "models" / "piper")
        transcriber.prepare()
        if self.expired():
            return
        synth.prepare()
        if self.expired():
            return
        provider = providers_for(config.llm)
        sid = None
        orch = None
        try:
            orch = ConversationOrchestrator(db, provider, config)
            mic = MeteredMicrophone(SoundDeviceMicrophone(
                sample_rate=voice.sample_rate, frame_ms=voice.frame_ms, device=voice.input_device,
            ), self.meter)
            player = MeteredPlayer(SoundDeviceAudioPlayer(sample_rate=24000, device=voice.output_device), self.meter)
            vad = UtteranceSegmenter(WebRtcSpeechClassifier(voice.vad.aggressiveness),
                                     sample_rate=voice.sample_rate, frame_ms=voice.frame_ms,
                                     end_silence_ms=voice.vad.end_silence_ms, pre_roll_ms=voice.vad.pre_roll_ms)
            pipeline = VoiceTurnPipeline(orch, mic, vad, transcriber, synth, player)
            sid = await orch.start_session(method, "voice")
            await orch.start_extraction_worker()
            self.update(id=sid, state="listening")
            task = asyncio.create_task(pipeline.run(sid))
            try:
                while not task.done() and not self.expired():
                    self.update(state=pipeline.state.state.value)
                    await asyncio.sleep(.05)
                if task.done():
                    await task
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                self.update(state="finishing", input=0.0, output=0.0)
                await orch.end_session(sid)
        finally:
            try:
                if orch is not None:
                    await orch.close_extraction_worker()
            finally:
                close = getattr(provider, "aclose", None)
                if close is not None:
                    await close()
