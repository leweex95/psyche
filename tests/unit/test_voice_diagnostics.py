import json

import pytest

from psyche.voice.diagnostics import has_usable_input_signal, write_voice_report


def test_voice_report_is_metadata_only_and_drops_unapproved_fields(tmp_path):
    secret_phrase = "synthetic sensitive speech marker"
    report = write_voice_report(tmp_path, {
        "checks": {"stt": True},
        "latency_ms": {"stt_transcription": 123},
        "transcript": secret_phrase,
        "audio_pcm": secret_phrase.encode(),
    })

    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["results"] == {
        "checks": {"stt": True},
        "latency_ms": {"stt_transcription": 123},
    }
    assert secret_phrase not in report.read_text(encoding="utf-8")


@pytest.mark.parametrize(("peak", "rms", "expected"), [
    (0, 0, False),
    (1, 0.5, False),
    (15, 2, False),
    (16, 1, False),
    (16, 1.1, True),
    (8469, 833.4, True),
])
def test_input_signal_rejects_silence_and_dither(peak, rms, expected):
    assert has_usable_input_signal({"peak": peak, "rms": rms}) is expected
