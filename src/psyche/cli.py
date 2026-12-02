import asyncio
import hashlib
import inspect
from importlib.util import find_spec
import json
import os
import re
import statistics
import time
from pathlib import Path
from pydantic import BaseModel

import typer
from dotenv import load_dotenv
from rich.console import Console
from rich.table import Table

from .config import load_config, save_llm_settings
from .storage.database import Database
from .storage.encryption import EncryptionError
from .llm.cloud import ProviderError, provider_for, providers_for
from .llm.base import LLMMessage, build_request, request_provider, stream_provider
from .conversation.orchestrator import ConversationOrchestrator
from .memory.durable_extraction import DurableExtractor
from .memory.embeddings import EmbeddingProviderError, MemoryEmbeddingService, embedding_provider_for
from .voice.audio import AudioDeviceError, SoundDeviceMicrophone, negotiate_input_format
from .voice.diagnostics import capture_input_levels, write_voice_report
from .voice.playback import SoundDeviceAudioPlayer
from .voice.pipeline import VoiceTurnPipeline
from .voice.synthesis import LocalPiperSynthesizer, SynthesisError
from .voice.transcription import LocalWhisperTranscriber, TranscriptionError
from .voice.vad import SpeechStarted, UtteranceCompleted, UtteranceSegmenter, WebRtcSpeechClassifier

app = typer.Typer(help="Local-first psychological support companion", no_args_is_help=True)
session_app = typer.Typer(help="Manage conversation sessions")
sessions_app = typer.Typer(help="Inspect stored sessions")
config_app = typer.Typer(help="View and update configuration")
memory_app = typer.Typer(help="Review and manage memory")
from psyche.commands import memory_context as cli_memory_context
memory_context_app = cli_memory_context.memory_context_app
memory_app.add_typer(memory_context_app, name="context")
audio_app = typer.Typer(help="Inspect local audio devices")
voice_app = typer.Typer(help="Set up local speech models")
app.add_typer(session_app, name="session")
app.add_typer(sessions_app, name="sessions")
app.add_typer(config_app, name="config")
app.add_typer(memory_app, name="memory")
app.add_typer(audio_app, name="audio")
app.add_typer(voice_app, name="voice")
console = Console()


def services():
    load_dotenv()
    config = load_config()
    db = Database(config.data_dir)
    return config, db


def _close_provider_clients_sync(provider) -> None:
    close = getattr(provider, "aclose", None)
    if close is not None:
        asyncio.run(close())


def _require_cloud_processing(config, db=None) -> None:
    if not getattr(getattr(config, "privacy", None), "cloud_processing_allowed", True):
        if db is not None:
            db.close()
        raise typer.BadParameter(
            "Cloud processing is disabled in configuration; the selected text LLM is not local."
        )


@app.command()
def init():
    """Initialize encrypted local storage."""
    try:
        _, db = services()
        db.close()
    except (EncryptionError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    console.print("Encrypted local storage initialized.")
    console.print("Cloud conversations send bounded conversation context to the configured LLM provider.")


@config_app.command("show")
def config_show():
    """Display effective configuration without credentials."""
    config = load_config()
    console.print_json(json.dumps(config.model_dump(mode="json"), indent=2))


@config_app.command("set")
def config_set(
    provider: str | None = typer.Option(None, "--provider", help="LLM provider name."),
    model: str | None = typer.Option(None, "--model", help="Backend model identifier."),
):
    """Set the provider and/or backend model in config/local.yaml."""
    if provider is None and model is None:
        raise typer.BadParameter("Provide --provider, --model, or both.")
    try:
        save_llm_settings(provider=provider, model=model)
    except (OSError, ValueError) as exc:
        raise typer.BadParameter("Could not save the LLM settings.") from exc
    console.print("LLM settings saved to config/local.yaml.")


@app.command()
def doctor(
    voice: bool = typer.Option(False, "--voice", help="Run local microphone, STT, TTS, playback, and interruption diagnostics."),
    provider: bool = typer.Option(False, "--provider", help="Send synthetic probes to verify live model, streaming, and structured output."),
):
    """Check configuration and encrypted storage; optionally run voice diagnostics."""
    try:
        config, db = services()
        db.close()
        console.print(f"[green]Encrypted database: OK[/green] ({config.data_dir})")
    except Exception as exc:
        console.print(f"[red]Storage check failed:[/red] {exc}")
        raise typer.Exit(1)
    voice_dependencies = all(find_spec(name) for name in ("sounddevice", "webrtcvad", "faster_whisper", "piper"))
    console.print("Local audio/STT/TTS dependencies: " + ("available" if voice_dependencies else "missing (install the optional voice dependencies)"))
    console.print("Live voice: " + ("local speech path ready; model/device acceptance still needs a real run" if voice_dependencies else "not ready; install optional voice dependencies"))
    provider = config.llm.provider.casefold()
    env = os.environ
    if provider == "deepseek":
        llm_configured = bool(env.get("DEEPSEEK_API_KEY"))
    elif provider == "vio":
        llm_configured = all(env.get(name) for name in ("VIO_BASE_URL", "VIO_API_KEY", "VIO_AGENT"))
    elif provider.startswith("textgenhub."):
        llm_configured = find_spec("textgenhub") is not None
    else:
        llm_configured = bool(env.get("OPENAI_API_KEY"))
    console.print("LLM configuration: " + ("present (quota/connectivity not checked)" if llm_configured else f"missing required settings for {config.llm.provider}"))
    if voice:
        _doctor_voice(config)
    if provider:
        _doctor_provider(config)


def _doctor_provider(config) -> None:
    """Explicit opt-in, synthetic-only capability/connectivity probe."""
    if not config.privacy.cloud_processing_allowed:
        console.print("[yellow]Provider probe skipped: cloud processing is disabled in configuration.[/yellow]")
        raise typer.Exit(1)
    class ProbeResult(BaseModel):
        ok: bool

    try:
        client = provider_for(config.llm)
        messages = [LLMMessage(role="user", content="Synthetic capability check. Reply with only OK.")]
        started = time.perf_counter()
        response = asyncio.run(request_provider(client, build_request(
            client, messages, temperature=0, max_output_tokens=16,
            timeout_seconds=config.llm.request_timeout_seconds,
            prompt_version="provider-diagnostic-v1",
        )))
        generation_ms = round((time.perf_counter() - started) * 1000)
        started = time.perf_counter()
        streamed = asyncio.run(_collect_provider_stream(client, messages, config))
        streaming_ms = round((time.perf_counter() - started) * 1000)
        started = time.perf_counter()
        structured = asyncio.run(request_provider(client, build_request(
            client, [LLMMessage(role="user", content='Return JSON only: {"ok": true}')],
            response_model=ProbeResult, max_output_tokens=16,
            timeout_seconds=config.llm.request_timeout_seconds,
            prompt_version="provider-diagnostic-v1",
        )))
        structured_ms = round((time.perf_counter() - started) * 1000)
    except ProviderError as exc:
        console.print(f"[red]Provider capability probe failed:[/red] {exc}")
        raise typer.Exit(1) from exc
    console.print(f"Model generation: {'OK' if bool((response.text or '').strip()) else 'FAILED'} ({generation_ms} ms).")
    console.print(f"Streaming generation: {'OK' if bool(streamed.strip()) else 'FAILED'} ({streaming_ms} ms).")
    console.print(f"Structured output: {'OK' if structured.structured.ok else 'FAILED'} ({structured_ms} ms).")
    console.print("Context-window limit and provider retention are not discoverable through this generic probe.")
    if not (response.text or "").strip() or not streamed.strip() or not structured.structured.ok:
        raise typer.Exit(1)


async def _collect_provider_stream(client, messages, config) -> str:
    parts = []
    request = build_request(
        client, messages, temperature=0,
        max_output_tokens=min(config.llm.max_output_tokens, 16),
        timeout_seconds=config.llm.request_timeout_seconds,
        prompt_version="provider-diagnostic-v1",
    )
    async for event in stream_provider(client, request):
        parts.append(event.delta)
    return "".join(parts)


def _doctor_voice(config) -> None:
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
        results["checks"]["microphone_capture"] = levels["mixed_level"]["peak"] > 0
        results["microphone_levels"] = levels["mixed_level"]
        console.print(f"Microphone signal: {'detected' if results['checks']['microphone_capture'] else 'silent'}; "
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
        default_input = sd.default.device[0]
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
    if mixed["peak"] == 0:
        console.print("[red]No nonzero signal reached Psyche's mono capture mix during this check.[/red]")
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


@session_app.command("start")
def session_start(mode: str = typer.Option("text", "--mode"), method: str = typer.Option("auto", "--method")):
    """Start an interactive text or experimental voice conversation."""
    if mode not in {"text", "voice"}:
        raise typer.BadParameter("Mode must be text or voice.")
    if method not in {"auto", "cbt", "schema", "supportive"}:
        raise typer.BadParameter("Method must be auto, cbt, schema, or supportive.")
    db = None
    provider = None
    try:
        config, db = services()
        _require_cloud_processing(config, db)
        provider = providers_for(config.llm)
        if hasattr(provider, "for_operation"):
            provider.for_operation("conversation")
            if getattr(getattr(config, "safety", None), "enabled", True):
                provider.for_operation("safety")
        orch = ConversationOrchestrator(db, provider, config)
    except (EncryptionError, ProviderError) as exc:
        if provider is not None:
            _close_provider_clients_sync(provider)
        if db is not None:
            db.close()
        raise typer.BadParameter(str(exc)) from exc
    if mode == "voice":
        if not audio_ready_for_session():
            _close_provider_clients_sync(provider)
            db.close()
            raise typer.BadParameter("Install voice dependencies with `pip install -e '.[voice]'`.")
        transcriber = LocalWhisperTranscriber(
            config.voice.stt_model, config.data_dir / "models" / "faster-whisper",
        )
        synthesizer = LocalPiperSynthesizer(
            config.voice.tts_voice, config.data_dir / "models" / "piper",
        )
        console.print("Loading local speech models. Missing model weights may be downloaded; user audio is never uploaded.")
        try:
            transcriber.prepare()
            synthesizer.prepare()
        except (TranscriptionError, SynthesisError) as exc:
            _close_provider_clients_sync(provider)
            db.close()
            raise typer.BadParameter(str(exc)) from exc
        sid = asyncio.run(orch.start_session(method, "voice"))
        console.print(f"Voice session {sid} · {method}. Speak to take turns; press Ctrl+C to stop.")
        _run_voice(orch, db, sid, config, transcriber, synthesizer)
        return
    sid = asyncio.run(orch.start_session(method))
    console.print(f"Session {sid} · {method}. Type /help for commands.")
    _run_chat(orch, db, sid)


def audio_ready_for_session() -> bool:
    return all(find_spec(name) for name in ("sounddevice", "webrtcvad", "faster_whisper", "piper"))


def _run_voice(orch, db, sid, config, transcriber, synthesizer):
    asyncio.run(_run_voice_async(orch, db, sid, config, transcriber, synthesizer))


async def _run_voice_async(orch, db, sid, config, transcriber, synthesizer):
    voice = config.voice
    microphone = SoundDeviceMicrophone(
        sample_rate=voice.sample_rate, frame_ms=voice.frame_ms, device=voice.input_device,
    )
    vad = UtteranceSegmenter(
        WebRtcSpeechClassifier(voice.vad.aggressiveness), sample_rate=voice.sample_rate,
        frame_ms=voice.frame_ms, end_silence_ms=voice.vad.end_silence_ms,
        pre_roll_ms=voice.vad.pre_roll_ms,
    )
    def render_voice_event(event):
        if event.type.value == "speech_started":
            console.print("\n[bold]You (listening):[/bold] ", end="")
        elif event.type.value == "transcript_partial":
            console.print(event.payload.get("text", ""), end="", style="dim")
        elif event.type.value == "transcript_final":
            console.print(f"\n[bold]You (final):[/bold] {event.payload.get('text', '')}")
        elif event.type.value == "response_text_delta":
            if event.payload.get("first"):
                console.print("[bold cyan]Psyche:[/bold cyan] ", end="")
            console.print(event.payload.get("text", ""), end="", style="cyan")
        elif event.type.value in {"turn_completed", "playback_interrupted"}:
            console.print()
            if event.type.value == "turn_completed" and orch.last_memory_candidate_id:
                console.print("A self-reported detail is pending memory review; use `psyche memory review`.")
            elif event.type.value == "turn_completed" and getattr(orch, "last_extraction_job_id", None):
                console.print("Memory extraction was queued; use `psyche memory extract-status` for progress.")

    pipeline = VoiceTurnPipeline(
        orch, microphone, vad,
        transcriber,
        synthesizer,
        SoundDeviceAudioPlayer(sample_rate=24000, device=voice.output_device),
        on_event=render_voice_event,
    )
    console.print(
        "Local audio notice: microphone audio is transcribed on this device and assistant speech is synthesized "
        "on this device; audio is not sent to DeepSeek or stored as raw audio. The transcript, bounded recent "
        "context, current profile, relevant approved memories, and prompts are sent to the configured text LLM. "
        "To prevent echo-triggered cutoffs, speech detected while Psyche is speaking is ignored; wait until its "
        "reply finishes before speaking. Echo suppression is not implemented, so headphones are recommended."
    )
    if getattr(getattr(getattr(orch, "config", None), "extraction", None), "async_enabled", False):
        console.print(
            "Asynchronous memory extraction is enabled for completed, delivered voice turns; "
            "candidates remain pending review."
        )
    handed_off = False
    try:
        start_extraction = getattr(orch, "start_extraction_worker", None)
        if start_extraction is not None:
            await start_extraction()
        while True:
            try:
                await pipeline.run(sid)
                break
            except (KeyboardInterrupt, EOFError):
                await orch.end_session(sid)
                console.print("Voice session saved and ended.")
                break
            except Exception as exc:
                console.print(f"[red]Voice turn failed:[/red] {exc}")
                console.print("Completed user turns and any fully spoken response prefix remain saved.")
                try:
                    action = (await asyncio.to_thread(
                        typer.prompt,
                        "Choose: [r]etry listening, [t]ext mode in this session, or [e]nd",
                        default="t",
                    )).strip().casefold()
                except (EOFError, KeyboardInterrupt):
                    action = "e"
                if action in {"r", "retry"}:
                    continue
                if action in {"t", "text"}:
                    handed_off = True
                    break
                await orch.end_session(sid)
                console.print("Voice session saved and ended.")
                break
    finally:
        stage_medians = {
            name: round(statistics.median(samples) * 1000)
            for name, samples in pipeline.stage_seconds.items() if samples
        }
        if stage_medians:
            report_path = write_voice_report(config.data_dir, {"checks": {}, "latency_ms": stage_medians})
            console.print(f"Voice stage medians (ms): {stage_medians}")
            console.print(f"Metadata-only stage report: {report_path}")
        close_extraction = getattr(orch, "close_extraction_worker", None)
        try:
            if close_extraction is not None:
                await close_extraction()
        finally:
            if not handed_off:
                close_providers = getattr(orch, "close_provider_clients", None)
                if close_providers is not None:
                    await close_providers()
    if handed_off:
        await _run_chat_async(orch, db, sid)
    else:
        db.close()


@session_app.command("resume")
def session_resume(session_id: str):
    """Continue an existing session by its ID."""
    db = None
    provider = None
    try:
        config, db = services()
        if not db.session_exists(session_id):
            db.close()
            raise typer.BadParameter("Session not found.")
        _require_cloud_processing(config, db)
        provider = providers_for(config.llm)
        if hasattr(provider, "for_operation"):
            provider.for_operation("conversation")
            if getattr(getattr(config, "safety", None), "enabled", True):
                provider.for_operation("safety")
    except (EncryptionError, ProviderError) as exc:
        if provider is not None:
            _close_provider_clients_sync(provider)
        if db is not None:
            db.close()
        raise typer.BadParameter(str(exc)) from exc
    _run_chat(ConversationOrchestrator(db, provider, config), db, session_id)


def _run_chat(orch, db, sid):
    asyncio.run(_run_chat_async(orch, db, sid))


async def _run_chat_async(orch, db, sid):
    console.print(
        "Cloud processing notice: your messages, bounded recent session context, current profile, "
        "relevant approved memories, and system/method instructions are sent to your configured LLM provider. "
        "Provider retention is outside this app's control."
    )
    if getattr(getattr(getattr(orch, "config", None), "extraction", None), "async_enabled", False):
        console.print(
            "Asynchronous memory extraction is enabled: completed, delivered user turns may be sent "
            "to the configured LLM for durable extraction. Candidates remain pending review."
        )
    try:
        start_extraction = getattr(orch, "start_extraction_worker", None)
        if start_extraction is not None:
            await start_extraction()
        while True:
            text = await asyncio.to_thread(
                typer.prompt, "You", prompt_suffix=": ", default="", show_default=False,
            )
            command = text.strip().casefold()
            if command == "/help":
                console.print("/pause, /resume, /method [auto|cbt|schema|supportive], /memory, /end, /help")
            elif command == "/pause":
                console.print("Paused. Type /resume to continue or /end to save and finish.")
                while True:
                    paused_command = (await asyncio.to_thread(
                        typer.prompt, "Paused", default="/resume", show_default=False,
                    )).strip().casefold()
                    if paused_command == "/resume":
                        console.print("Session active.")
                        break
                    if paused_command == "/end":
                        await orch.end_session(sid)
                        console.print("Session saved and ended.")
                        return
                    console.print("While paused, use /resume to continue or /end to finish.")
            elif command == "/resume":
                console.print("Session active.")
            elif command == "/method":
                method = (await asyncio.to_thread(
                    typer.prompt, "Method (auto/cbt/schema/supportive)",
                )).strip().casefold()
                if method not in {"auto", "cbt", "schema", "supportive"}:
                    console.print("Choose auto, cbt, schema, or supportive.")
                else:
                    db.conn.execute("UPDATE sessions SET methodology=? WHERE id=?", (method, sid))
                    db.conn.commit()
                    console.print(f"Method set to {method}.")
            elif command == "/memory":
                for row in db.list_memories("approved"):
                    console.print(f"{row[0]} · {row[2]} [{row[3]}]")
            elif command == "/end":
                await orch.end_session(sid)
                console.print("Session saved and ended.")
                return
            elif text.strip():
                try:
                    reply = await orch.process_turn(sid, text)
                    console.print(f"[cyan]Psyche:[/cyan] {reply}")
                    if orch.last_memory_candidate_id:
                        console.print("A self-reported detail is pending memory review; use `psyche memory review`.")
                    elif getattr(orch, "last_extraction_job_id", None):
                        console.print("Memory extraction was queued; use `psyche memory extract-status` for progress.")
                except ProviderError as exc:
                    console.print(f"[red]{exc}[/red] Your user turn is saved; retry by sending another message.")
    except (EOFError, KeyboardInterrupt):
        console.print("Session left open and saved. Resume it with `psyche session resume ID`.")
    finally:
        close_extraction = getattr(orch, "close_extraction_worker", None)
        try:
            if close_extraction is not None:
                await close_extraction()
        finally:
            try:
                close_providers = getattr(orch, "close_provider_clients", None)
                if close_providers is not None:
                    await close_providers()
            finally:
                db.close()


@sessions_app.command("list")
def sessions_list():
    """List previous sessions."""
    _, db = services()
    table = Table("ID", "Method", "Mode", "Started", "Status")
    for row in db.list_sessions():
        table.add_row(*[str(value) for value in row])
    console.print(table)
    db.close()


@sessions_app.command("show")
def sessions_show(session_id: str):
    """Display a session recap and transcript."""
    _, db = services()
    if not db.session_exists(session_id):
        db.close()
        raise typer.BadParameter("Session not found.")
    get_summary = getattr(db, "get_session_summary", None)
    summary = get_summary(session_id) if get_summary else None
    if summary:
        console.print("[bold]Evidence-linked extractive recap (derived; not interpretation):[/bold]")
        console.print(summary["content"])
    for message in db.get_message_records(session_id):
        note = {
            "interrupted": " [spoken prefix; interrupted]",
            "incomplete": " [spoken prefix; response incomplete]",
        }.get(message["delivery_status"], "")
        console.print(f"[bold]{message['role']}:[/bold] {message['content']}{note}")
    db.close()


@app.command("import")
def import_file(file: Path):
    """Import a UTF-8 text/Markdown source as verbatim review candidates."""
    if file.suffix.casefold() not in {".txt", ".md", ".markdown"}:
        raise typer.BadParameter("Only UTF-8 text and Markdown imports are currently supported.")
    try:
        content = file.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise typer.BadParameter("Could not read the file as UTF-8 text.") from exc
    if not content.strip():
        raise typer.BadParameter("The source file is empty.")
    _, db = services()
    doc_id = db.import_document(file.name, content, hashlib.sha256(content.encode("utf-8")).hexdigest())
    if doc_id is None:
        db.close()
        console.print("Already imported: identical content hash.")
        return
    added, linked, unchanged = _add_verbatim_candidates(db, doc_id, content)
    db.close()
    console.print(
        f"Imported source {doc_id}; {added} new candidates pending review, "
        f"{linked} existing candidates linked, {unchanged} already-linked candidates unchanged."
    )


def _add_verbatim_candidates(db, document_id: str, content: str,
                            audio_segments: list[dict] | None = None) -> tuple[int, int, int]:
    segment_ranges: list[tuple[int, int, float, float]] = []
    if audio_segments:
        cursor = 0
        for segment in audio_segments:
            start = cursor
            end = start + len(segment["text"])
            segment_ranges.append((start, end, float(segment["start"]), float(segment["end"])))
            cursor = end + 1
    candidates = [match for match in re.finditer(r"[^\n.!?]+(?:[.!?]+|$)", content)
                  if len(match.group().strip()) >= 35
                  and not match.group().strip().startswith(("#", ">"))]
    added = linked = unchanged = 0
    for match in candidates:
        statement = match.group().strip()[:2000]
        start = match.start() + len(match.group()) - len(match.group().lstrip())
        end = start + len(statement)
        source_span = f"char:{start}-{end}"
        linked_segments = [item for item in segment_ranges if item[0] < end and item[1] > start]
        if linked_segments:
            source_span += f";time:{min(item[2] for item in linked_segments):.2f}-{max(item[3] for item in linked_segments):.2f}"
        _, created, new_evidence = db.add_memory_with_provenance(
            statement, "personal_history", document_id, "imported_document",
            source_span, status="pending",
        )
        if created:
            added += 1
        elif new_evidence:
            linked += 1
        else:
            unchanged += 1
    return added, linked, unchanged


@app.command("import-audio")
def import_audio(
    file: Path = typer.Argument(...),
    model: str | None = typer.Option(None, "--model", help="Local faster-whisper model name or path."),
):
    """Transcribe an audio file locally; raw audio is not copied or uploaded."""
    allowed_extensions = {".mp3", ".wav", ".m4a", ".mp4", ".mpeg", ".mpga", ".webm", ".oga", ".ogg", ".flac"}
    if file.suffix.casefold() not in allowed_extensions:
        raise typer.BadParameter("Use a supported audio file: mp3, wav, m4a, mp4, mpeg, mpga, webm, oga, ogg, or flac.")
    if not file.is_file():
        raise typer.BadParameter("Audio file not found.")
    try:
        config, db = services()
    except EncryptionError as exc:
        raise typer.BadParameter(str(exc)) from exc
    try:
        digest = hashlib.sha256()
        with file.open("rb") as audio_file:
            for block in iter(lambda: audio_file.read(1024 * 1024), b""):
                digest.update(block)
        content_hash = digest.hexdigest()
        if db.has_document_hash(content_hash):
            console.print("This audio file was already imported; no duplicate transcript was made.")
            return
        if not typer.confirm(
            "Transcribe this audio file locally and store its transcript? The audio will not be uploaded or copied into Psyche's database.",
            default=False,
        ):
            console.print("Audio transcription cancelled; no data was sent or stored.")
            return
        try:
            transcriber = LocalWhisperTranscriber(
                model or config.voice.stt_model,
                config.data_dir / "models" / "faster-whisper",
            )
            audio_segments = None
            if callable(getattr(transcriber, "transcribe_file_segments", None)):
                audio_segments = asyncio.run(transcriber.transcribe_file_segments(file))
                transcript = " ".join(segment["text"].strip() for segment in audio_segments).strip()
            else:
                transcript = asyncio.run(transcriber.transcribe_file(file))
        except TranscriptionError as exc:
            console.print(f"[red]{exc}[/red]")
            raise typer.Exit(code=1) from exc
        if not transcript:
            raise typer.BadParameter("Local transcription returned no speech; no source was stored.")
        document_id = db.import_document(f"{file.name} (transcript)", transcript, content_hash)
        if document_id is None:
            console.print("This audio file was already imported; no duplicate transcript was stored.")
            return
        if audio_segments and callable(getattr(db, "add_document_segments", None)):
            db.add_document_segments(document_id, audio_segments)
        added, linked, unchanged = _add_verbatim_candidates(db, document_id, transcript, audio_segments)
        console.print(
            f"Local transcript stored as source {document_id}; raw audio was not retained or uploaded. "
            f"{added} candidates pending review, {linked} existing candidates linked, "
            f"{unchanged} already-linked candidates unchanged."
        )
        console.print(f"For opt-in semantic extraction, run `psyche memory extract --document-id {document_id}`.")
    finally:
        db.close()


@memory_app.command("show")
def memory_show():
    _, db = services()
    for row in db.list_memories():
        sources = db.get_memory_sources(row[0])
        source_text = ", ".join(f"{source[1]}:{source[0]} {source[2] or ''}" for source in sources)
        console.print(f"{row[0]} · {row[2]} [{row[3]} / {row[6]}] ({source_text})")
    db.close()


@memory_app.command("extract")
def memory_extract(
    document_id: str | None = typer.Option(None, "--document-id"),
    session_id: str | None = typer.Option(None, "--session-id"),
):
    """Extract source-grounded pending candidates from one imported document or session."""
    if bool(document_id) == bool(session_id):
        raise typer.BadParameter("Specify exactly one of --document-id or --session-id.")
    try:
        config, db = services()
        if not config.privacy.cloud_processing_allowed:
            db.close()
            raise typer.BadParameter("Cloud processing is disabled in configuration.")
        provider_registry = providers_for(config.llm)
        provider = provider_registry.for_operation("extraction")
    except (EncryptionError, ProviderError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    durable = DurableExtractor(
        provider,
        db,
        verification_provider=(
            provider_registry.for_operation("verification")
            if getattr(getattr(config, "verification", None), "enabled", False) else None
        ),
        verification_config=getattr(config, "verification", None),
        cloud_processing_allowed=config.privacy.cloud_processing_allowed,
    )
    try:
        if document_id:
            document = db.get_document(document_id)
            if document is None:
                raise typer.BadParameter("Document not found.")
            console.print("This sends the selected imported document to your configured LLM provider.")
            totals = asyncio.run(durable.process_source(
                "imported_document", document[0], document[2],
                cloud_processing_allowed=config.privacy.cloud_processing_allowed,
                require_source=True,
            ))
        else:
            if not db.session_exists(session_id):
                raise typer.BadParameter("Session not found.")
            messages = db.get_user_messages(session_id)
            if not messages:
                console.print("No user messages to extract.")
                return
            console.print("This sends the selected session's user messages to your configured LLM provider.")
            async def extract_messages():
                totals = {"added": 0, "linked": 0, "unchanged": 0, "rejected": 0,
                          "quarantined": 0, "partially_supported": 0,
                          "chunks_processed": 0, "chunks_failed": 0}
                for message_id, content in messages:
                    current = await durable.process_source(
                        "session_message", message_id, content,
                        cloud_processing_allowed=config.privacy.cloud_processing_allowed,
                        require_source=True,
                    )
                    for key in (
                        "added", "linked", "unchanged", "rejected",
                        "quarantined", "partially_supported",
                    ):
                        totals[key] += current.get(key, 0)
                    totals["chunks_processed"] += current.get("chunks_processed", 0)
                    totals["chunks_failed"] += current.get("chunks_failed", 0)
                return totals

            totals = asyncio.run(extract_messages())
        console.print(
            f"Extraction complete: {totals['added']} pending candidates added, "
            f"{totals['linked']} existing candidates linked to more evidence, "
            f"{totals['unchanged']} already-linked candidates unchanged, "
            f"{totals['rejected']} unsupported or indeterminate candidates quarantined, "
            f"{totals.get('partially_supported', 0)} partially supported candidates downgraded. "
            f"Chunks: {totals.get('chunks_processed', 0)} processed, "
            f"{totals.get('chunks_failed', 0)} failed."
        )
        console.print("Review pending items with `psyche memory review`; none were auto-approved.")
        console.print("Resume interrupted extraction by rerunning the same command; completed chunks are skipped.")
    except ProviderError as exc:
        console.print(f"[red]{exc}[/red] Any earlier chunks may already have created pending candidates; review them before retrying.")
    finally:
        try:
            _close_provider_clients_sync(provider_registry)
        finally:
            db.close()


@memory_app.command("search")
def memory_search(query: str):
    config, db = services()
    embedding_provider = None
    try:
        embedding_provider = embedding_provider_for(
            config.embeddings,
            cache_dir=config.data_dir / "models" / "embeddings",
        )
    except EmbeddingProviderError:
        embedding_provider = None
    kwargs = {}
    try:
        parameters = inspect.signature(db.search_memories).parameters if hasattr(db, "search_memories") else {}
    except (TypeError, ValueError, AttributeError):
        parameters = {}
    if "embedding_provider" in parameters:
        kwargs["embedding_provider"] = embedding_provider
    elif "provider" in parameters:
        kwargs["provider"] = embedding_provider
    rows = db.search_memories(query, **kwargs) if hasattr(db, "search_memories") else []
    for row in rows:
        console.print(f"{row[0]} · {row[2]} [{row[3]}]")
    db.close()


@memory_app.command("embed")
def memory_embed(force: bool = typer.Option(False, "--force", help="Regenerate existing vectors.")):
    """Generate local semantic vectors for pending and approved memories."""
    config, db = services()
    try:
        provider = embedding_provider_for(
            config.embeddings,
            cache_dir=config.data_dir / "models" / "embeddings",
        )
        generated, unchanged = MemoryEmbeddingService(db, provider).embed_active_memories(force=force)
    except EmbeddingProviderError as exc:
        raise typer.BadParameter(str(exc)) from exc
    finally:
        db.close()
    console.print(
        f"Local embedding complete: {generated} generated, {unchanged} already current. "
        "Vectors are stored in the encrypted database; retrieval can use them when semantic retrieval is enabled."
    )


@memory_app.command("review")
def memory_review():
    _, db = services()
    pending = db.list_memories("pending")
    console.print(f"Pending memory review: {db.count_memories('pending')}")
    if not pending:
        console.print("No memory candidates are pending review.")
        db.close()
        return
    grouped = {}
    for row in pending:
        grouped.setdefault(row[1], []).append(row)
    for category in sorted(grouped):
        console.print(f"[bold]{category}[/bold]")
        for row in grouped[category]:
            sources = db.get_memory_sources(row[0])
            console.print(f"  {row[0]} · {row[2]} [{row[3]}] (evidence: {sources})")
            choice = typer.prompt("Approve, reject, or skip", default="skip").strip().casefold()
            if choice in {"approve", "reject"}:
                if choice == "approve":
                    partial_audits = [
                        audit for audit in db.list_verification_audits(row[0])
                        if audit["verdict"] == "partially_supported"
                        and not audit["partial_reviewed"]
                    ]
                    if partial_audits:
                        console.print("Partially supported claim; review these unsupported or unresolved portions:")
                        for audit in partial_audits:
                            for reason in audit["reasons"]:
                                console.print(f"  - {reason}")
                        review_note = typer.prompt(
                            "Summarize your review of those portions before approval"
                        )
                        if not db.review_partial_verification(row[0], review_note):
                            console.print("Review note must be at least 8 characters; candidate remains pending.")
                            continue
                db.set_memory_status(row[0], "approved" if choice == "approve" else "rejected")
    db.close()


@memory_app.command("relate")
def memory_relate(
    memory_id: str,
    related_memory_id: str,
    relation_type: str = typer.Option("possible_contradiction", "--type"),
):
    """Flag two memories for human comparison; this does not change retrieval."""
    _, db = services()
    relation_id = db.propose_memory_relation(memory_id, related_memory_id, relation_type)
    db.close()
    if relation_id is None:
        raise typer.BadParameter("Could not relate these memories. Check their IDs, status, and relation type.")
    console.print(f"Pending relationship {relation_id}; both memories remain unchanged.")


@memory_app.command("consolidate")
def memory_consolidate(
    candidate_id: str = typer.Option(None, "--candidate-id"),
    all_pending: bool = typer.Option(False, "--all-pending"),
    candidate_limit: int = typer.Option(5, "--candidate-limit"),
):
    """Classify pending memory candidates against existing memories."""
    config, db = services()
    _require_cloud_processing(config, db)
    from psyche.memory.consolidation import SemanticConsolidator

    provider_registry = providers_for(config.llm)
    provider = provider_registry.for_operation("consolidation")
    consolidator = SemanticConsolidator(provider, db, candidate_limit=candidate_limit,
                                      cloud_processing_allowed=config.privacy.cloud_processing_allowed)
    if candidate_id:
        candidate_ids = [candidate_id]
    elif all_pending:
        candidate_ids = [row[0] for row in db.list_memories("pending")]
    else:
        raise typer.BadParameter("Provide --candidate-id or --all-pending.")
    try:
        proposals = asyncio.run(consolidator.classify_candidates(candidate_ids))
    finally:
        try:
            _close_provider_clients_sync(provider_registry)
        finally:
            db.close()
    console.print(f"Created or reused {len(proposals)} consolidation proposal(s).")


@memory_app.command("consolidate-candidate")
def memory_consolidate_candidate(candidate_id: str, candidate_limit: int = typer.Option(5, "--candidate-limit")):
    config, db = services()
    _require_cloud_processing(config, db)
    from psyche.memory.consolidation import SemanticConsolidator

    provider_registry = providers_for(config.llm)
    provider = provider_registry.for_operation("consolidation")
    consolidator = SemanticConsolidator(provider, db, candidate_limit=candidate_limit,
                                      cloud_processing_allowed=config.privacy.cloud_processing_allowed)
    try:
        proposals = asyncio.run(consolidator.classify_candidate(candidate_id))
    finally:
        try:
            _close_provider_clients_sync(provider_registry)
        finally:
            db.close()
    console.print(f"Created or reused {len(proposals)} consolidation proposal(s).")


@memory_app.command("review-consolidations")
def memory_review_consolidations():
    """Review semantic consolidation proposals."""
    _, db = services()
    proposals = db.list_consolidation_proposals("pending")
    for proposal in proposals:
        console.print(f"{proposal['id']} {proposal['classification']}")
        console.print(f"  candidate: {proposal['candidate_memory_id']}")
        console.print(f"  existing: {proposal['existing_memory_id']}")
        console.print(f"  rationale: {proposal['rationale']}")
        console.print(f"  relation: {proposal['proposed_relation_type']}")
        console.print(f"  classifier certainty: {proposal.get('classifier_certainty', 'clear')}")
        choice = typer.prompt("Action (accept/reject/skip)", default="skip")
        if choice == "accept":
            if db.review_consolidation_proposal(proposal["id"], True):
                db.apply_consolidation_proposal(proposal["id"])
        elif choice == "reject":
            db.review_consolidation_proposal(proposal["id"], False)
    db.close()


@memory_app.command("review-consolidation")
def memory_review_consolidation():
    memory_review_consolidations()


@memory_app.command("review-relations")
def memory_review_relations():
    """Review user-flagged possible contradictions or related memories."""
    _, db = services()
    for relation in db.list_memory_relations():
        (relation_id, memory_id, statement, related_id, related_statement,
         relation_type, _, _) = relation
        console.print(f"{relation_id} · {relation_type}")
        console.print(f"  {memory_id}: {statement}")
        console.print(f"  {related_id}: {related_statement}")
        choice = typer.prompt("Accept this relationship, dismiss it, or skip", default="skip").strip().casefold()
        if choice in {"accept", "dismiss"}:
            db.review_memory_relation(relation_id, choice == "accept")
    db.close()


@memory_app.command("evolve")
def memory_evolve(new_memory_id: str, old_memory_id: str):
    """Confirm that a newer sourced memory replaces an older approved memory."""
    _, db = services()
    try:
        new = next((row for row in db.list_memories() if row[0] == new_memory_id), None)
        old = next((row for row in db.list_memories() if row[0] == old_memory_id), None)
        if not new or not old:
            raise typer.BadParameter("Both memory IDs must exist.")
        console.print(f"New: {new[2]}\nOlder: {old[2]}")
        if not typer.confirm("Approve the new memory and mark the older memory superseded?", default=False):
            console.print("No memory statuses changed.")
            return
        if not db.supersede_memory(new_memory_id, old_memory_id):
            raise typer.BadParameter(
                "Evolution requires sourced memories in the same category, a pending/approved new item, "
                "and an approved older item."
            )
    finally:
        db.close()
    console.print("New memory approved; older memory retained in history as superseded.")


@memory_app.command("profile")
def memory_profile():
    """Generate and display a versioned profile from approved atomic memories."""
    _, db = services()
    try:
        profile = db.generate_memory_profile()
        console.print(f"Memory profile v{profile['version']} · {len(profile['memory_ids'])} source memories")
        console.print(profile["content"])
    finally:
        db.close()




@memory_app.command("correct")
def memory_correct(memory_id: str, statement: str = typer.Argument(...)):
    _, db = services()
    ok = db.correct_memory(memory_id, statement)
    db.close()
    if not ok:
        raise typer.BadParameter("Memory not found.")
    console.print(f"Correction stored as a new user-confirmed memory version: {ok}")


@memory_app.command("forget")
def memory_forget(memory_id: str, delete_source: bool = typer.Option(False, "--delete-source")):
    _, db = services()
    row = next((r for r in db.list_memories() if r[0] == memory_id), None)
    if not row:
        db.close()
        raise typer.BadParameter("Memory not found.")
    db.set_memory_status(memory_id, "deleted")
    if delete_source:
        for source_id, source_type, *_ in db.get_memory_sources(memory_id):
            if source_type in {"document", "imported_document", "session_message"}:
                db.delete_source(source_id, {source_type})
    db.close()
    notice = " Linked source content deleted." if delete_source else " Source history may retain this information; pass --delete-source to remove linked sources."
    console.print("Memory removed from active retrieval." + notice)


@app.command()
def export(file: Path = typer.Argument(...)):
    """Export local data to JSON (unencrypted; keep the destination private)."""
    _, db = services()
    sessions = db.list_sessions()
    payload = {"sessions": sessions, "transcripts": {s[0]: db.get_messages(s[0]) for s in sessions},
               "memories": db.list_memories(), "documents": db.documents()}
    db.close()
    file.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    console.print(f"Unencrypted export created: {file}")


@app.command("delete-local-data")
def delete_local_data(confirm: bool = typer.Option(False, "--confirm")):
    """Delete local database and wrapped key (does not guarantee physical erasure)."""
    config, db = services()
    db.close()
    if not confirm:
        raise typer.BadParameter("Irreversible. Repeat with --confirm.")
    for name in ("psyche.db", "psyche.db-wal", "psyche.db-shm", "psyche.db-journal", "database.dpapi"):
        path = config.data_dir / name
        if path.is_file():
            path.unlink()
    try:
        config.data_dir.rmdir()
    except OSError:
        pass
    console.print("Local data files deleted. This does not erase SSD remnants or provider-side copies.")


@memory_app.command("extract-status")
def memory_extract_status(job_id: str | None = typer.Option(None, "--job-id")):
    """Inspect durable extraction job progress and pending-review volume."""
    _, db = services()
    try:
        console.print(f"Pending memory review: {db.count_memories('pending')}")
        jobs = [db.get_extraction_job(job_id)] if job_id else db.list_extraction_jobs()
        jobs = [job for job in jobs if job is not None]
        if not jobs:
            console.print("No extraction jobs found.")
            return
        for job in jobs:
            console.print(
                f"{job['id']} · {job['source_type']}:{job['source_id']} · "
                f"{job['status']} · chunks {job['completed_chunks']}/{job['total_chunks']} · "
                f"attempts {job['attempt_count']}"
            )
            if job.get("last_error"):
                console.print(f"  last error: {job['last_error']}")
            for chunk in db.get_extraction_chunks(job["id"]):
                console.print(
                    f"  chunk {chunk['chunk_index']}: {chunk['status']} "
                    f"(attempts {chunk['attempt_count']}, chars {chunk['start_offset']}-{chunk['end_offset']})"
                )
    finally:
        db.close()


if __name__ == "__main__":
    app()
