from types import SimpleNamespace
import struct
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from psyche import cli
from psyche.config import load_config


class FakeDB:
    def __init__(self):
        self.closed = 0

    def close(self):
        self.closed += 1

    def session_exists(self, _session_id):
        return True


def test_config_set_persists_provider_and_model_without_environment_model_override(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PSYCHE_LLM_PROVIDER", "deepseek")
    monkeypatch.delenv("DATA_DIR", raising=False)
    runner = CliRunner()

    selected_provider = runner.invoke(cli.app, ["config", "set", "--provider", "vio"])
    assert selected_provider.exit_code == 0, selected_provider.output
    config = load_config()
    assert config.llm.provider == "vio"
    assert config.llm.model == "deepseek-chat"

    selected_model = runner.invoke(cli.app, ["config", "set", "--model", "selected-backend-model"])
    assert selected_model.exit_code == 0, selected_model.output
    config = load_config()
    assert config.llm.provider == "vio"
    assert config.llm.model == "selected-backend-model"
    assert (tmp_path / "config" / "local.yaml").exists()


def test_provider_initialization_failure_closes_database_for_start_and_resume(monkeypatch):
    config = SimpleNamespace(
        privacy=SimpleNamespace(cloud_processing_allowed=True),
        llm=SimpleNamespace(model="test-model", request_timeout_seconds=1),
    )
    database = FakeDB()
    monkeypatch.setattr(cli, "services", lambda: (config, database))

    def fail_provider(*_args):
        raise cli.ProviderError("safe provider failure")

    monkeypatch.setattr(cli, "providers_for", lambda _config: fail_provider())
    runner = CliRunner()

    start = runner.invoke(cli.app, ["session", "start"])
    assert start.exit_code == 2
    assert "safe provider failure" in start.output
    assert database.closed == 1

    resume = runner.invoke(cli.app, ["session", "resume", "existing-session"])
    assert resume.exit_code == 2
    assert "safe provider failure" in resume.output
    assert database.closed == 2


def test_chat_event_loop_keeps_extraction_running_while_input_is_blocked(monkeypatch):
    import asyncio
    import threading

    started = threading.Event()

    class BackgroundOrchestrator:
        config = SimpleNamespace(extraction=SimpleNamespace(async_enabled=True))
        last_memory_candidate_id = None
        last_extraction_job_id = None

        def __init__(self):
            self.task = None
            self.ended = []

        async def start_extraction_worker(self):
            async def mark_started():
                await asyncio.sleep(0)
                started.set()
            self.task = asyncio.create_task(mark_started())

        async def close_extraction_worker(self):
            await self.task

        async def end_session(self, session_id):
            self.ended.append(session_id)

    def prompt(*_args, **_kwargs):
        assert started.wait(timeout=1), "background extraction paused while waiting for input"
        return "/end"

    monkeypatch.setattr(cli.typer, "prompt", prompt)
    database = FakeDB()
    orchestrator = BackgroundOrchestrator()

    cli._run_chat(orchestrator, database, "session-background")

    assert orchestrator.ended == ["session-background"]
    assert database.closed == 1


def test_extraction_status_exposes_failures_and_pending_review_count(monkeypatch):
    class StatusDB(FakeDB):
        def count_memories(self, status):
            return 2

        def list_extraction_jobs(self):
            return [{
                "id": "job-1", "source_type": "session_message", "source_id": "message-1",
                "status": "permanent_failed", "completed_chunks": 0, "total_chunks": 1,
                "attempt_count": 1, "last_error": "RuntimeError",
            }]

        def get_extraction_chunks(self, _job_id):
            return [{
                "chunk_index": 0, "status": "permanent_failed", "attempt_count": 3,
                "start_offset": 0, "end_offset": 42,
            }]

    database = StatusDB()
    monkeypatch.setattr(cli, "services", lambda: (SimpleNamespace(), database))

    result = CliRunner().invoke(cli.app, ["memory", "extract-status"])

    assert result.exit_code == 0, result.output
    assert "Pending memory review: 2" in result.output
    assert "permanent_failed" in result.output
    assert "RuntimeError" in result.output


def test_memory_review_reports_zero_pending_without_prompting(monkeypatch):
    class EmptyReviewDB(FakeDB):
        def list_memories(self, _status):
            return []

        def count_memories(self, _status):
            return 0

    database = EmptyReviewDB()
    monkeypatch.setattr(cli, "services", lambda: (SimpleNamespace(), database))
    monkeypatch.setattr(cli.typer, "prompt", lambda *_args, **_kwargs: pytest.fail("no review prompt expected"))

    result = CliRunner().invoke(cli.app, ["memory", "review"])

    assert result.exit_code == 0, result.output
    assert "Pending memory review: 0" in result.output
    assert database.closed == 1


def test_audio_check_is_local_and_reports_selected_input_levels(monkeypatch):
    info = {
        "index": 0, "name": "Test microphone", "hostapi": 0,
        "max_input_channels": 1, "default_samplerate": 16000,
    }

    class FakeStream:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        def __enter__(self):
            pcm = struct.pack("<h", 500) * 16000
            self.kwargs["callback"](pcm, 16000, None, 0)
            return self

        def __exit__(self, *_args):
            return False

    class FakeSoundDevice:
        RawInputStream = FakeStream
        default = SimpleNamespace(device=(0, -1))

        @staticmethod
        def query_devices(device=None, kind=None):
            return info if kind == "input" else [info]

        @staticmethod
        def query_hostapis():
            return ({"name": "Test API"},)

        @staticmethod
        def check_input_settings(**_kwargs):
            return None

    config = SimpleNamespace(voice=SimpleNamespace(input_device=None, sample_rate=16000))
    monkeypatch.setitem(sys.modules, "sounddevice", FakeSoundDevice)
    monkeypatch.setattr(cli, "load_config", lambda: config)

    result = CliRunner().invoke(cli.app, ["audio", "check", "--seconds", "1"])

    assert result.exit_code == 0, result.output
    assert "Test microphone" in result.output
    assert "Psyche mono mix: RMS 500.0" in result.output
    assert "not saved" in result.output
    assert "uploaded" in result.output


@pytest.mark.parametrize(
    ("transcript", "expected"),
    [
        ("A clear local test transcript.", "Local Whisper transcript: A clear local test transcript."),
        ("", "before VAD and before any LLM request"),
    ],
)
def test_audio_transcribe_check_uses_only_local_capture_and_whisper(monkeypatch, transcript, expected):
    config = SimpleNamespace(
        voice=SimpleNamespace(input_device=None, sample_rate=16000, frame_ms=30, stt_model="base"),
        data_dir=Path("test-data"),
    )
    monkeypatch.setattr(cli, "load_config", lambda: config)
    constructions = []

    class FakeTranscriber:
        def __init__(self, *args):
            constructions.append(("transcriber", args))

        def prepare(self):
            constructions.append(("prepare",))

        async def transcribe(self, frames):
            constructions.append(("transcribe", len(frames)))
            return transcript

    class FakeMicrophone:
        def __init__(self, **kwargs):
            constructions.append(("microphone", kwargs))

        async def frames(self):
            frame = SimpleNamespace(data=b"\0\0" * 16000)
            yield frame
            yield frame

    monkeypatch.setattr(cli, "LocalWhisperTranscriber", FakeTranscriber)
    monkeypatch.setattr(cli, "SoundDeviceMicrophone", FakeMicrophone)
    monkeypatch.setattr(cli, "provider_for", lambda *_args: pytest.fail("local audio check must not initialize an LLM"))

    result = CliRunner().invoke(cli.app, ["audio", "transcribe-check", "--seconds", "2"])

    assert result.exit_code == 0, result.output
    assert expected in result.output
    assert "not saved, uploaded, or sent to an LLM" in result.output
    assert ("transcribe", 2) in constructions


def test_audio_vad_check_reports_completed_utterance_and_local_transcript(monkeypatch):
    frame = SimpleNamespace(data=b"\0\0" * 16000, sample_rate=16000, channels=1)
    config = SimpleNamespace(
        voice=SimpleNamespace(
            input_device=None, sample_rate=16000, frame_ms=30, stt_model="base",
            vad=SimpleNamespace(aggressiveness=2, end_silence_ms=550, pre_roll_ms=240),
        ),
        data_dir=Path("test-data"),
    )
    monkeypatch.setattr(cli, "load_config", lambda: config)

    class FakeTranscriber:
        def __init__(self, *_args):
            pass

        def prepare(self):
            pass

        async def transcribe(self, frames):
            assert frames == [frame]
            return "VAD local test transcript."

    class FakeMicrophone:
        def __init__(self, **_kwargs):
            pass

        async def frames(self):
            yield frame

    class FakeSegmenter:
        def __init__(self, *_args, **_kwargs):
            pass

        async def events(self, frames):
            async for _frame in frames:
                yield cli.SpeechStarted([])
                yield cli.UtteranceCompleted([frame])

    monkeypatch.setattr(cli, "LocalWhisperTranscriber", FakeTranscriber)
    monkeypatch.setattr(cli, "SoundDeviceMicrophone", FakeMicrophone)
    monkeypatch.setattr(cli, "WebRtcSpeechClassifier", lambda *_args: object())
    monkeypatch.setattr(cli, "UtteranceSegmenter", FakeSegmenter)
    monkeypatch.setattr(cli, "provider_for", lambda *_args: pytest.fail("local VAD check must not initialize an LLM"))

    result = CliRunner().invoke(cli.app, ["audio", "vad-check", "--seconds", "2"])

    assert result.exit_code == 0, result.output
    output = " ".join(result.output.split())
    assert "VAD speech starts: 1; completed utterances: 1" in output
    assert "silence-closed: 1; flushed at recording end: 0" in output
    assert "VAD local test transcript." in output
    assert "not saved, uploaded, or sent to an LLM" in output


def test_import_audio_uses_local_transcriber_without_cloud_provider(tmp_path, monkeypatch):
    audio_file = tmp_path / "speech.wav"
    audio_file.write_bytes(b"synthetic local audio")

    class FakeDB:
        def __init__(self):
            self.stored = None
            self.closed = False

        def has_document_hash(self, _digest):
            return False

        def import_document(self, name, text, digest):
            self.stored = (name, text, digest)
            return "doc-local"

        def add_memory_with_provenance(self, *_args, **_kwargs):
            return "memory", True, True

        def close(self):
            self.closed = True

    database = FakeDB()
    config = SimpleNamespace(
        data_dir=tmp_path / "data", voice=SimpleNamespace(stt_model="tiny"),
        privacy=SimpleNamespace(cloud_processing_allowed=False),
    )
    monkeypatch.setattr(cli, "services", lambda: (config, database))
    calls = []

    class FakeTranscriber:
        def __init__(self, model, model_dir):
            calls.append((model, model_dir))

        async def transcribe_file(self, path):
            assert path == audio_file
            return "A local transcript long enough for a candidate."

    monkeypatch.setattr(cli, "LocalWhisperTranscriber", FakeTranscriber)
    monkeypatch.setattr(cli, "provider_for", lambda *_args: pytest.fail("audio import must not initialize an LLM"))

    result = CliRunner().invoke(cli.app, ["import-audio", str(audio_file)], input="y\n")

    assert result.exit_code == 0, result.output
    assert "locally" in result.output
    assert calls == [("tiny", config.data_dir / "models" / "faster-whisper")]
    assert database.stored[1] == "A local transcript long enough for a candidate."
    assert database.closed


def test_audio_import_persists_timed_segments_and_candidate_provenance(tmp_path, monkeypatch):
    audio_file = tmp_path / "timed.wav"
    audio_file.write_bytes(b"synthetic local audio")

    class FakeDB:
        def __init__(self):
            self.spans = []
            self.segments = []

        def has_document_hash(self, _digest): return False
        def import_document(self, *_args): return "doc-timed"
        def add_document_segments(self, _document_id, segments): self.segments = segments
        def add_memory_with_provenance(self, *args, **_kwargs):
            self.spans.append(args[4])
            return "memory", True, True
        def close(self): pass

    database = FakeDB()
    config = SimpleNamespace(data_dir=tmp_path / "data", voice=SimpleNamespace(stt_model="tiny"))
    monkeypatch.setattr(cli, "services", lambda: (config, database))

    class FakeTranscriber:
        def __init__(self, *_args): pass
        async def transcribe_file_segments(self, _path):
            return [{"start": 2.25, "end": 4.75,
                     "text": "I often feel anxious before important work meetings."}]

    monkeypatch.setattr(cli, "LocalWhisperTranscriber", FakeTranscriber)
    monkeypatch.setattr(cli, "provider_for", lambda *_args: pytest.fail("audio import must not initialize an LLM"))
    result = CliRunner().invoke(cli.app, ["import-audio", str(audio_file)], input="y\n")

    assert result.exit_code == 0, result.output
    assert database.segments[0]["start"] == 2.25
    assert database.spans[0].startswith("char:0-")
    assert ";time:2.25-4.75" in database.spans[0]


def test_provider_doctor_uses_only_synthetic_capability_probes(monkeypatch):
    from psyche.config import LLMConfig
    from psyche.cli import _doctor_provider

    class FakeProvider:
        async def generate(self, messages, *_args):
            assert "Synthetic capability check" in messages[0].content
            return "OK"

        async def stream(self, messages, *_args):
            assert "Synthetic capability check" in messages[0].content
            yield "O"
            yield "K"

        async def generate_structured(self, messages, response_model):
            assert "Return JSON only" in messages[0].content
            return response_model(ok=True)

    config = SimpleNamespace(
        privacy=SimpleNamespace(cloud_processing_allowed=True),
        llm=LLMConfig(),
    )
    monkeypatch.setattr(cli, "provider_for", lambda _config: FakeProvider())
    _doctor_provider(config)


def test_pause_can_be_ended_without_resuming(monkeypatch):
    class FakeDB:
        closed = False
        def close(self): self.closed = True

    class FakeOrchestrator:
        ended = []
        async def end_session(self, session_id): self.ended.append(session_id)

    prompts = iter(["/pause", "/end"])
    monkeypatch.setattr(cli.typer, "prompt", lambda *_args, **_kwargs: next(prompts))
    db, orchestrator = FakeDB(), FakeOrchestrator()
    cli._run_chat(orchestrator, db, "session-pause")

    assert orchestrator.ended == ["session-pause"]
    assert db.closed is True
