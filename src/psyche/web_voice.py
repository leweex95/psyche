"""Local hardware voice adapter; only state and audio levels reach the browser."""
import asyncio
import math
import struct
import threading
import time

from .web_tasks import extraction_config

LEASE_SECONDS = 12
TEST_SECONDS = 90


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


class LocalTestResponder:
    """Fixed local reply. Does not persist, retain or transmit recognized words."""

    async def stream_response_turn(self, session_id, user_text):
        yield ("This is the local Psyche voice test. Your speech reached the local recognizer. "
               "You can interrupt this reply, then speak another short test phrase.")

    def persist_voice_response(self, session_id, response):
        pass

    def persist_partial_voice_response(self, session_id, response, delivery_status):
        pass


def enumerate_audio_devices():
    """Device enumeration only: no stream is opened."""
    import sounddevice as sd

    default_input, default_output = sd.default.device
    return [
        {"id": index, "name": str(info.get("name", "Unknown")),
         "inputs": int(info.get("max_input_channels", 0)),
         "outputs": int(info.get("max_output_channels", 0)),
         "default_input": index == default_input, "default_output": index == default_output}
        for index, info in enumerate(sd.query_devices())
        if int(info.get("max_input_channels", 0)) or int(info.get("max_output_channels", 0))
    ]


class VoiceController:
    def __init__(self, services):
        self.services = services
        self.lock = threading.Lock()
        self.thread = None
        self.stop_event = threading.Event()
        self.deadline = 0.0
        self.hard_deadline = None
        self.state = {"state": "idle", "input": 0.0, "output": 0.0, "id": None, "error": None,
                      "mode": "conversation", "checks": {}}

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

    def start(self, method, auto_extract=False, diagnostic=False):
        if self.active:
            raise RuntimeError("Voice is already active.")
        self.stop_event.clear()
        with self.lock:
            self.deadline = time.monotonic() + LEASE_SECONDS
            self.hard_deadline = None
            self.state = {"state": "preparing", "input": 0.0, "output": 0.0, "id": None, "error": None,
                          "mode": "test" if diagnostic else "conversation",
                          "checks": {"transcribed": 0, "playback_started": 0, "completed": 0, "interrupted": 0}
                          if diagnostic else {}}
        self.thread = threading.Thread(target=self._worker, args=(method, auto_extract, diagnostic), name="psyche-voice")
        self.thread.start()

    def stop(self):
        self.stop_event.set()

    def join(self):
        if self.thread is not None:
            self.thread.join()

    def expired(self):
        with self.lock:
            now = time.monotonic()
            return (self.stop_event.is_set() or now > self.deadline
                    or (self.hard_deadline is not None and now > self.hard_deadline))

    def _worker(self, method, auto_extract, diagnostic):
        db = None
        try:
            config, db = self.services()
            if diagnostic:
                db.close()
                db = None
                asyncio.run(self._run_local_test(config))
                return
            if (not config.privacy.cloud_processing_allowed or not config.safety.enabled
                    or (getattr(getattr(config, "extraction", None), "async_enabled", False) and not auto_extract)):
                raise RuntimeError("Restricted voice settings changed.")
            asyncio.run(self._run(extraction_config(config, auto_extract), db, method))
        except Exception:
            self.update(state="error", error=("Local voice test failed. Check speech models and audio devices."
                                               if diagnostic else "Voice failed. Check local models, devices and provider settings."))
        finally:
            if db is not None:
                db.close()
            with self.lock:
                if self.state["state"] != "error":
                    self.state["state"] = "idle"
                self.state.update(input=0.0, output=0.0)

    def _local_components(self, config):
        from .voice.audio import SoundDeviceMicrophone
        from .voice.playback import SoundDeviceAudioPlayer
        from .voice.synthesis import LocalPiperSynthesizer
        from .voice.transcription import LocalWhisperTranscriber
        from .voice.vad import UtteranceSegmenter, WebRtcSpeechClassifier

        voice = config.voice
        transcriber = LocalWhisperTranscriber(voice.stt_model, config.data_dir / "models" / "faster-whisper")
        synth = LocalPiperSynthesizer(voice.tts_voice, config.data_dir / "models" / "piper")
        transcriber.prepare()
        if self.expired():
            return None
        synth.prepare()
        if self.expired():
            return None
        mic = MeteredMicrophone(SoundDeviceMicrophone(
            sample_rate=voice.sample_rate, frame_ms=voice.frame_ms, device=voice.input_device,
        ), self.meter)
        player = MeteredPlayer(SoundDeviceAudioPlayer(sample_rate=24000, device=voice.output_device), self.meter)
        vad = UtteranceSegmenter(WebRtcSpeechClassifier(voice.vad.aggressiveness),
                                 sample_rate=voice.sample_rate, frame_ms=voice.frame_ms,
                                 end_silence_ms=voice.vad.end_silence_ms, pre_roll_ms=voice.vad.pre_roll_ms)
        return mic, vad, transcriber, synth, player

    async def _drive_pipeline(self, pipeline, sid):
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

    def _test_event(self, event):
        # The event payload may contain recognized words; never inspect it.
        key = {"transcript_final": "transcribed", "playback_started": "playback_started",
               "turn_completed": "completed", "playback_interrupted": "interrupted"}.get(event.type.value)
        if key:
            with self.lock:
                checks = self.state["checks"]
                self.state["checks"] = dict(checks, **{key: checks.get(key, 0) + 1})

    async def _run_local_test(self, config):
        from .voice.pipeline import VoiceTurnPipeline

        components = self._local_components(config)
        if components is None or self.expired():
            return
        with self.lock:
            self.hard_deadline = time.monotonic() + TEST_SECONDS
        pipeline = VoiceTurnPipeline(LocalTestResponder(), *components, on_event=self._test_event)
        self.update(state="listening")
        await self._drive_pipeline(pipeline, "local-voice-test")

    async def _run(self, config, db, method):
        from .conversation.orchestrator import ConversationOrchestrator
        from .llm.cloud import providers_for
        from .voice.pipeline import VoiceTurnPipeline

        components = self._local_components(config)
        if components is None or self.expired():
            return
        provider = providers_for(config.llm)
        sid = None
        orch = None
        try:
            orch = ConversationOrchestrator(db, provider, config)
            pipeline = VoiceTurnPipeline(orch, *components)
            sid = await orch.start_session(method, "voice")
            await orch.start_extraction_worker()
            self.update(id=sid, state="listening")
            try:
                await self._drive_pipeline(pipeline, sid)
            finally:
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
