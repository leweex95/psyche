"""Local audio diagnostics, speech setup, and voice doctor commands."""

import asyncio
import time

import typer
from dotenv import load_dotenv
from rich.table import Table

from ..config import load_config
from ..voice.audio import AudioDeviceError, SoundDeviceMicrophone, negotiate_input_format
from ..voice.diagnostics import capture_input_levels, has_usable_input_signal, write_voice_report
from ..voice.playback import SoundDeviceAudioPlayer
from ..voice.synthesis import LocalPiperSynthesizer, SynthesisError
from ..voice.transcription import LocalWhisperTranscriber, TranscriptionError
from ..voice.vad import SpeechStarted, UtteranceCompleted, UtteranceSegmenter, WebRtcSpeechClassifier
from .runtime import console

audio_app = typer.Typer(help="Inspect local audio devices")
voice_app = typer.Typer(help="Set up local speech models")


def doctor_voice(config) -> None:
    """Run explicit hardware checks; audio and recognized words remain in memory only."""
    try:
        import sounddevice as sd
    except ImportError as exc:
        console.print("[red]Voice diagnostics require `pip install -e '.[voice]'`.[/red]")
        report_path = write_voice_report(config.data_dir, {
            "checks": {"microphone_capture": False, "stt": False, "tts": False,
                       "playback": False, "interruption": False},
            "errors": ["audio dependencies unavailable"],
        })
        console.print(f"Metadata-only voice report: {report_path}")
        raise typer.Exit(1) from exc

    results: dict = {"checks": {}, "latency_ms": {}, "device_names": {}}
    try:
        devices = sd.query_devices()
        host_apis = sd.query_hostapis()
        default_input, default_output = sd.default.device
    except Exception as exc:
        report_path = write_voice_report(config.data_dir, {
            "checks": {"device_enumeration": False},
            "errors": [f"device enumeration: {type(exc).__name__}"],
        })
        console.print(f"[red]Could not enumerate audio devices ({type(exc).__name__}).[/red]")
        console.print(f"Metadata-only voice report: {report_path}")
        raise typer.Exit(1) from exc

    table = Table("Index", "Device", "Host API", "Input ch", "Output ch", "Default")
    input_devices, output_devices = [], []
    for index, info in enumerate(devices):
        ins, outs = int(info.get("max_input_channels", 0)), int(info.get("max_output_channels", 0))
        if ins < 1 and outs < 1:
            continue
        api_index = int(info.get("hostapi", -1))
        api_name = host_apis[api_index].get("name", "unknown") if 0 <= api_index < len(host_apis) else "unknown"
        default = []
        if ins and index == default_input:
            default.append("input")
        if outs and index == default_output:
            default.append("output")
        table.add_row(str(index), str(info.get("name", "Unknown")), api_name,
                      str(ins), str(outs), ", ".join(default))
        if ins:
            input_devices.append(index)
        if outs:
            output_devices.append(index)
    console.print(table)

    selected_input = _audio_device_value(config.voice.input_device)
    selected_output = _audio_device_value(config.voice.output_device)
    try:
        results["device_names"] = {
            "input": str(sd.query_devices(selected_input, "input").get("name", "default")) if selected_input is not None else "system default",
            "output": str(sd.query_devices(selected_output, "output").get("name", "default")) if selected_output is not None else "system default",
        }
    except Exception as exc:
        results["device_names"] = {"input": "system default", "output": "system default"}
        results.setdefault("errors", []).append(f"configured device selection: {type(exc).__name__}")

    # Capture levels and STT are independent checks. No waveform or transcript is
    # written to the report or printed to the terminal.
    try:
        console.print("Microphone level check: speak a short, non-sensitive test phrase when prompted.")
        started = time.perf_counter()
        levels = capture_input_levels(sd, selected_input, config.voice.sample_rate, 4.0)
        results["latency_ms"]["microphone_capture"] = round((time.perf_counter() - started) * 1000)
        results["checks"]["microphone_capture"] = has_usable_input_signal(levels["mixed_level"])
        results["microphone_levels"] = levels["mixed_level"]
        console.print(f"Microphone signal: {'detected' if results['checks']['microphone_capture'] else 'silent or below noise floor'}; "
                      f"peak {levels['mixed_level']['peak']}, RMS {levels['mixed_level']['rms']}.")
    except Exception as exc:
        results["checks"]["microphone_capture"] = False
        results["errors"] = [f"microphone capture: {type(exc).__name__}"]
        console.print(f"[red]Microphone capture failed ({type(exc).__name__}).[/red]")

    transcriber = LocalWhisperTranscriber(
        config.voice.stt_model, config.data_dir / "models" / "faster-whisper",
    )
    try:
        started = time.perf_counter()
        transcriber.prepare()
        results["latency_ms"]["stt_model_load"] = round((time.perf_counter() - started) * 1000)
        microphone = SoundDeviceMicrophone(
            sample_rate=config.voice.sample_rate, frame_ms=config.voice.frame_ms, device=selected_input,
        )
        console.print("STT check: speak one short, non-sensitive sentence after recording starts; it will not be displayed or saved.")

        async def record_phrase():
            stream = microphone.frames()
            frames, count = [], 0
            try:
                async for frame in stream:
                    frames.append(frame)
                    count += len(frame.data) // 2
                    if count >= config.voice.sample_rate * 6:
                        break
            finally:
                await stream.aclose()
            return frames

        started = time.perf_counter()
        frames = asyncio.run(record_phrase())
        results["latency_ms"]["stt_capture"] = round((time.perf_counter() - started) * 1000)
        started = time.perf_counter()
        transcript = asyncio.run(transcriber.transcribe(frames))
        results["latency_ms"]["stt_transcription"] = round((time.perf_counter() - started) * 1000)
        results["checks"]["stt"] = bool(transcript.strip())
        results["stt_text_characters"] = len(transcript)
        del transcript, frames
        console.print("Local STT: " + ("recognized speech (text withheld)" if results["checks"]["stt"] else "no speech recognized"))
    except Exception as exc:
        results["checks"]["stt"] = False
        results.setdefault("errors", []).append(f"local STT: {type(exc).__name__}")
        console.print(f"[red]Local STT check failed ({type(exc).__name__}).[/red]")

    synthesizer = LocalPiperSynthesizer(
        config.voice.tts_voice, config.data_dir / "models" / "piper",
    )
    try:
        started = time.perf_counter()
        synthesizer.prepare()
        results["latency_ms"]["tts_model_load"] = round((time.perf_counter() - started) * 1000)
        async def synthesize_test():
            return [chunk async for chunk in synthesizer.synthesize(
                "Psyche local voice diagnostic. This is a playback and interruption test."
            )]
        started = time.perf_counter()
        audio_chunks = asyncio.run(synthesize_test())
        results["latency_ms"]["tts_synthesis"] = round((time.perf_counter() - started) * 1000)
        player = SoundDeviceAudioPlayer(sample_rate=24000, device=selected_output)
        console.print("Playback check: Psyche will speak a fixed diagnostic phrase. Confirm whether it is audible.")
        interrupted = asyncio.Event()

        async def diagnostic_chunks(audio_chunks=audio_chunks):
            # Long enough to allow the manual interruption test; only fixed text is spoken.
            for _ in range(12):
                for chunk in audio_chunks:
                    yield chunk

        async def play_and_measure_interruption():
            import msvcrt
            # Discard pending keys so only a fresh Enter can trigger barge-in.
            while msvcrt.kbhit():
                msvcrt.getwch()
            playback = asyncio.create_task(player.play(diagnostic_chunks(), interrupted))
            console.print("When speech begins, press Enter to test interruption.")
            interruption_started = None
            while not playback.done():
                if msvcrt.kbhit() and msvcrt.getwch() in ("\r", "\n"):
                    interruption_started = time.perf_counter()
                    interrupted.set()
                    break
                await asyncio.sleep(0.01)
            await playback
            if interruption_started is not None:
                return round((time.perf_counter() - interruption_started) * 1000)
            return None

        started = time.perf_counter()
        stop_latency = asyncio.run(play_and_measure_interruption())
        results["latency_ms"]["playback_until_stop"] = round((time.perf_counter() - started) * 1000)
        results["latency_ms"]["interruption_to_stop"] = stop_latency
        results["checks"]["playback"] = typer.confirm("Was the diagnostic speech audible?", default=False)
        results["checks"]["interruption"] = stop_latency is not None
    except Exception as exc:
        results["checks"].update({"tts": False, "playback": False, "interruption": False})
        results.setdefault("errors", []).append(f"local TTS/playback: {type(exc).__name__}")
        console.print(f"[red]Local TTS/playback diagnostic failed ({type(exc).__name__}).[/red]")
    else:
        results["checks"]["tts"] = bool(audio_chunks)
        del audio_chunks

    report_path = write_voice_report(config.data_dir, results)
    console.print(f"Metadata-only voice report: {report_path}")
    passed = all(results["checks"].get(key, False) for key in ("microphone_capture", "stt", "tts", "playback", "interruption"))
    console.print("Voice diagnostic: " + ("all requested checks passed" if passed else "one or more checks need attention"))
    if not passed:
        raise typer.Exit(1)


def _audio_device_value(value: str | int | None) -> str | int | None:
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return value


@audio_app.command("check")
def audio_check(
    seconds: float = typer.Option(5.0, "--seconds", min=1.0, max=15.0),
    device: str | None = typer.Option(None, "--device", help="Input device index or name (defaults to voice.input_device / Windows default)."),
):
    """Measure local microphone levels without saving or uploading audio."""
    try:
        import sounddevice as sd
    except ImportError as exc:
        raise typer.BadParameter("Install voice support with `pip install -e '.[voice]'`.") from exc

    config = load_config()
    selected_device = _audio_device_value(device if device is not None else config.voice.input_device)
    try:
        devices = sd.query_devices()
        host_apis = sd.query_hostapis()
        default_input, default_output = sd.default.device
    except Exception as exc:
        console.print(f"[red]Could not enumerate audio devices:[/red] {exc}")
        raise typer.Exit(1) from exc

    device_table = Table("Index", "Input device", "Host API", "Channels", "Default")
    for index, info in enumerate(devices):
        input_channels = int(info.get("max_input_channels", 0))
        if input_channels < 1:
            continue
        api_index = int(info.get("hostapi", -1))
        api_name = host_apis[api_index].get("name", "unknown") if 0 <= api_index < len(host_apis) else "unknown"
        device_table.add_row(
            str(index), str(info.get("name", "Unknown")), api_name, str(input_channels),
            "yes" if index == default_input else "",
        )
    console.print(device_table)

    output_table = Table("Index", "Output device", "Host API", "Channels", "Default")
    for index, info in enumerate(devices):
        output_channels = int(info.get("max_output_channels", 0))
        if output_channels < 1:
            continue
        api_index = int(info.get("hostapi", -1))
        api_name = host_apis[api_index].get("name", "unknown") if 0 <= api_index < len(host_apis) else "unknown"
        output_table.add_row(
            str(index), str(info.get("name", "Unknown")), api_name, str(output_channels),
            "yes" if index == default_output else "",
        )
    console.print(output_table)

    try:
        info, sample_rate, channels = negotiate_input_format(sd, selected_device, config.voice.sample_rate)
    except AudioDeviceError as exc:
        console.print(f"[red]Microphone check failed:[/red] {exc}")
        raise typer.Exit(1) from exc

    api_index = int(info.get("hostapi", -1))
    api_name = host_apis[api_index].get("name", "unknown") if 0 <= api_index < len(host_apis) else "unknown"
    console.print(
        f"Selected input: #{info.get('index', '?')} {info.get('name', 'Unknown')} "
        f"({api_name}); capture format {sample_rate} Hz, {channels} channel(s)."
    )
    console.print(
        f"Capturing for about {seconds:g} seconds now. Speak a normal sentence at your usual distance. "
        "Audio stays in memory for level measurements only; it is not saved or uploaded."
    )
    try:
        result = capture_input_levels(sd, selected_device, config.voice.sample_rate, seconds)
    except AudioDeviceError as exc:
        console.print(f"[red]Microphone check failed:[/red] {exc}")
        raise typer.Exit(1) from exc

    for index, level in enumerate(result["channel_levels"], start=1):
        dbfs = f"{level['dbfs']} dBFS" if level["dbfs"] is not None else "silence"
        console.print(
            f"Channel {index}: RMS {level['rms']} ({dbfs}), peak {level['peak']}, "
            f"nonzero {level['nonzero']}/{level['samples']} samples, clipped {level['clipped']}"
        )
    mixed = result["mixed_level"]
    mixed_dbfs = f"{mixed['dbfs']} dBFS" if mixed["dbfs"] is not None else "silence"
    console.print(
        f"Psyche mono mix: RMS {mixed['rms']} ({mixed_dbfs}), peak {mixed['peak']}, "
        f"nonzero {mixed['nonzero']}/{mixed['samples']} samples, clipped {mixed['clipped']}"
    )
    if result["statuses"]:
        console.print(f"[yellow]Input status notices:[/yellow] {', '.join(result['statuses'])}")
    if not has_usable_input_signal(mixed):
        console.print("[red]Microphone signal is silent or below the noise floor (peak >= 16 and RMS > 1 required).[/red]")
        raise typer.Exit(1)
    else:
        console.print("Signal detected. This level check does not determine whether speech is intelligible.")


@audio_app.command("transcribe-check")
def audio_transcribe_check(
    seconds: float = typer.Option(8.0, "--seconds", min=2.0, max=20.0),
    device: str | None = typer.Option(None, "--device", help="Input device index or name (defaults to voice.input_device / Windows default)."),
):
    """Test microphone-to-Whisper locally without VAD, storage, or an LLM."""
    config = load_config()
    selected_device = _audio_device_value(device if device is not None else config.voice.input_device)
    transcriber = LocalWhisperTranscriber(
        config.voice.stt_model, config.data_dir / "models" / "faster-whisper",
    )
    microphone = SoundDeviceMicrophone(
        sample_rate=config.voice.sample_rate,
        frame_ms=config.voice.frame_ms,
        device=selected_device,
    )
    try:
        transcriber.prepare()
        console.print(
            f"Recording locally for {seconds:g} seconds. Say one sentence, then remain quiet. "
            "Audio stays in memory and is not saved, uploaded, or sent to an LLM."
        )

        async def capture():
            frames = []
            captured_samples = 0
            target_samples = int(seconds * config.voice.sample_rate)
            stream = microphone.frames()
            try:
                async for frame in stream:
                    frames.append(frame)
                    captured_samples += len(frame.data) // 2
                    if captured_samples >= target_samples:
                        break
            finally:
                await stream.aclose()
            return frames

        frames = asyncio.run(capture())
        transcript = asyncio.run(transcriber.transcribe(frames))
    except (AudioDeviceError, TranscriptionError) as exc:
        console.print(f"[red]Local microphone transcription check failed:[/red] {exc}")
        raise typer.Exit(1) from exc

    if transcript:
        console.print(f"Local Whisper transcript: {transcript}")
    else:
        console.print(
            "Local Whisper returned no transcript. The issue is in the captured audio or local speech recognition, "
            "before VAD and before any LLM request."
        )


@audio_app.command("vad-check")
def audio_vad_check(
    seconds: float = typer.Option(8.0, "--seconds", min=2.0, max=20.0),
    device: str | None = typer.Option(None, "--device", help="Input device index or name (defaults to voice.input_device / Windows default)."),
):
    """Check local VAD utterance completion and Whisper without an LLM."""
    config = load_config()
    voice = config.voice
    selected_device = _audio_device_value(device if device is not None else voice.input_device)
    transcriber = LocalWhisperTranscriber(
        voice.stt_model, config.data_dir / "models" / "faster-whisper",
    )
    microphone = SoundDeviceMicrophone(
        sample_rate=voice.sample_rate, frame_ms=voice.frame_ms, device=selected_device,
    )
    segmenter = UtteranceSegmenter(
        WebRtcSpeechClassifier(voice.vad.aggressiveness),
        sample_rate=voice.sample_rate,
        frame_ms=voice.frame_ms,
        end_silence_ms=voice.vad.end_silence_ms,
        pre_roll_ms=voice.vad.pre_roll_ms,
    )
    try:
        transcriber.prepare()
        console.print(
            f"Recording locally for {seconds:g} seconds with the configured VAD. "
            "Say one sentence, then remain quiet. Audio stays in memory and is not saved, uploaded, or sent to an LLM."
        )

        async def capture_and_segment():
            utterances = []
            speech_starts = 0
            silence_closed = 0
            end_flushed = 0
            captured_samples = 0
            target_samples = int(seconds * voice.sample_rate)
            stream = microphone.frames()

            async def limited_frames():
                nonlocal captured_samples
                try:
                    async for frame in stream:
                        yield frame
                        captured_samples += len(frame.data) // 2
                        if captured_samples >= target_samples:
                            break
                finally:
                    await stream.aclose()

            async for event in segmenter.events(limited_frames()):
                if isinstance(event, SpeechStarted):
                    speech_starts += 1
                elif isinstance(event, UtteranceCompleted):
                    utterances.append(event.frames)
                    if event.reason == "stream_end":
                        end_flushed += 1
                    else:
                        silence_closed += 1
            return speech_starts, utterances, silence_closed, end_flushed

        speech_starts, utterances, silence_closed, end_flushed = asyncio.run(capture_and_segment())
        transcripts = [asyncio.run(transcriber.transcribe(frames)) for frames in utterances]
    except (AudioDeviceError, TranscriptionError) as exc:
        console.print(f"[red]Local VAD check failed:[/red] {exc}")
        raise typer.Exit(1) from exc

    console.print(
        f"VAD speech starts: {speech_starts}; completed utterances: {len(utterances)}; "
        f"silence-closed: {silence_closed}; flushed at recording end: {end_flushed}"
    )
    if not utterances:
        console.print(
            "VAD did not complete an utterance during the recording. The live-session issue is in VAD segmentation, "
            "before Whisper and before any LLM request."
        )
    elif end_flushed:
        console.print(
            "At least one utterance was still active when recording stopped and was flushed for this diagnostic; "
            "that does not count as VAD detecting live end-silence."
        )
    for index, (frames, transcript) in enumerate(zip(utterances, transcripts), start=1):
        duration = len(frames) * voice.frame_ms / 1000
        console.print(f"Utterance {index} ({duration:.2f}s): {transcript or '[no Whisper transcript]'}")


@voice_app.command("setup")
def voice_setup():
    """Download and initialize local speech-recognition and speech voices."""
    load_dotenv()
    config = load_config()
    transcriber = LocalWhisperTranscriber(
        config.voice.stt_model, config.data_dir / "models" / "faster-whisper",
    )
    synthesizer = LocalPiperSynthesizer(
        config.voice.tts_voice, config.data_dir / "models" / "piper",
    )
    console.print("Preparing local model weights. This downloads model files only; microphone audio is never uploaded.")
    try:
        transcriber.prepare()
        synthesizer.prepare()
    except (TranscriptionError, SynthesisError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    console.print(
        f"Local voice models ready: faster-whisper {config.voice.stt_model}; "
        f"Piper {config.voice.tts_voice}."
    )
