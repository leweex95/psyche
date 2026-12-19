"""Audio command tests at the public CLI entry point with local fakes."""

import struct
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from psyche import cli
from psyche.commands import sessions as session_commands
from psyche.commands import voice


def test_audio_check_is_local_and_reports_selected_input_levels(monkeypatch):
    info = {
        "index": 0, "name": "Test microphone", "hostapi": 0,
        "max_input_channels": 1, "max_output_channels": 2, "default_samplerate": 16000,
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
    monkeypatch.setattr(voice, "load_config", lambda: config)

    result = CliRunner().invoke(cli.app, ["audio", "check", "--seconds", "1"])

    assert result.exit_code == 0, result.output
    assert "Test microphone" in result.output
    assert "Output device" in result.output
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
    monkeypatch.setattr(voice, "load_config", lambda: config)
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

    monkeypatch.setattr(voice, "LocalWhisperTranscriber", FakeTranscriber)
    monkeypatch.setattr(voice, "SoundDeviceMicrophone", FakeMicrophone)
    monkeypatch.setattr(session_commands, "providers_for", lambda *_args: pytest.fail("local audio check must not initialize an LLM"))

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
    monkeypatch.setattr(voice, "load_config", lambda: config)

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
                yield voice.SpeechStarted([])
                yield voice.UtteranceCompleted([frame])

    monkeypatch.setattr(voice, "LocalWhisperTranscriber", FakeTranscriber)
    monkeypatch.setattr(voice, "SoundDeviceMicrophone", FakeMicrophone)
    monkeypatch.setattr(voice, "WebRtcSpeechClassifier", lambda *_args: object())
    monkeypatch.setattr(voice, "UtteranceSegmenter", FakeSegmenter)
    monkeypatch.setattr(session_commands, "providers_for", lambda *_args: pytest.fail("local VAD check must not initialize an LLM"))

    result = CliRunner().invoke(cli.app, ["audio", "vad-check", "--seconds", "2"])

    assert result.exit_code == 0, result.output
    output = " ".join(result.output.split())
    assert "VAD speech starts: 1; completed utterances: 1" in output
    assert "silence-closed: 1; flushed at recording end: 0" in output
    assert "VAD local test transcript." in output
    assert "not saved, uploaded, or sent to an LLM" in output
