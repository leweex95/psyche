"""Opt-in, physical Windows voice acceptance with local controlled responses.

Run only with a participant, selected microphone/headphones, and cached local
Whisper/Piper models. The session database is temporary and encrypted; PCM stays
in the capture/transcription pipeline and is never written to disk or sent to a
provider. The controlled response provider below performs no network I/O.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import statistics
import tempfile
import time
from pathlib import Path

from psyche.config import Config
from psyche.conversation.orchestrator import ConversationOrchestrator
from psyche.storage.database import Database
from psyche.voice.audio import SoundDeviceMicrophone
from psyche.voice.pipeline import VoiceTurnPipeline
from psyche.voice.playback import SoundDeviceAudioPlayer
from psyche.voice.synthesis import LocalPiperSynthesizer
from psyche.voice.transcription import LocalWhisperTranscriber
from psyche.voice.vad import UtteranceSegmenter, WebRtcSpeechClassifier


_CONTROLLED_REPLIES = (
    (
        "English",
        "This is a controlled English voice-path reply. I will continue speaking for a few seconds "
        "so you can test interruption. Please interrupt me, then continue with your next turn.",
    ),
    (
        "Hungarian",
        "Ez egy előre rögzített magyar hangútvonal-válasz. Néhány másodpercig folytatom, hogy "
        "kipróbálhasd a megszakítást. Kérlek, szakíts félbe, majd folytasd a következő fordulóval.",
    ),
    (
        "Mixed English/Hungarian",
        "This is a mixed-language test. Most a következő mondat magyarul folytatódik. "
        "We return to English for the final phrase.",
    ),
)


class ControlledLocalProvider:
    """Fixed synthetic replies; deliberately has no transport or network client."""

    def __init__(self) -> None:
        self.calls = 0
        self.current_language = "English"
        self.current_reply = ""

    async def stream(self, messages, _temperature, _max_output_tokens):
        if any(not isinstance(message.content, str) for message in messages):
            raise TypeError("controlled provider accepts text only")
        self.current_language, reply = _CONTROLLED_REPLIES[self.calls % len(_CONTROLLED_REPLIES)]
        self.calls += 1
        self.current_reply = reply
        midpoint = max(1, len(reply) // 2)
        yield reply[:midpoint]
        await asyncio.sleep(0.7)
        yield reply[midpoint:]


def _device(value: str | None) -> str | int | None:
    if value is None:
        return None
    return int(value) if value.isdigit() else value


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--minutes", type=float, default=30, help="Total physical session duration (default: 30).")
    parser.add_argument("--model-root", type=Path, required=True, help="Existing local models directory; no downloads.")
    parser.add_argument("--stt-model", default="base", help="Cached faster-whisper model name (default: base).")
    parser.add_argument("--english-voice", default="en_US-lessac-medium", help="Cached Piper English voice.")
    parser.add_argument("--hungarian-voice", required=True, help="Cached Piper Hungarian voice.")
    parser.add_argument("--input-device", help="sounddevice input index/name; defaults to Windows default.")
    parser.add_argument("--output-device", help="sounddevice output index/name; defaults to Windows default.")
    args = parser.parse_args()
    if not math.isfinite(args.minutes) or args.minutes <= 0:
        parser.error("--minutes must be finite and greater than zero")
    return args


def _require_cached_models(args: argparse.Namespace) -> tuple[Path, Path]:
    whisper_dir = args.model_root / "faster-whisper"
    piper_dir = args.model_root / "piper"
    model_cache = whisper_dir / f"models--Systran--faster-whisper-{args.stt_model}"
    cached_snapshots = model_cache.glob("snapshots/*")
    has_requested_whisper = any(
        (snapshot / "model.bin").is_file() and (snapshot / "config.json").is_file()
        for snapshot in cached_snapshots
    )
    if not has_requested_whisper:
        raise SystemExit(
            f"Cached faster-whisper model {args.stt_model!r} is missing under {whisper_dir}; refusing downloads."
        )
    voices = {args.english_voice, args.hungarian_voice}
    for voice in voices:
        model = piper_dir / f"{voice}.onnx"
        voice_config = piper_dir / f"{voice}.onnx.json"
        if not model.is_file() or not voice_config.is_file():
            raise SystemExit(f"Cached Piper voice files are missing for {voice}; refusing downloads.")
    return whisper_dir, piper_dir


def _config(data_dir: Path, args: argparse.Namespace) -> Config:
    config = Config()
    config.data_dir = data_dir
    config.safety.enabled = False
    config.privacy.cloud_processing_allowed = False
    config.extraction.async_enabled = False
    config.longitudinal.enabled = False
    config.voice.input_device = _device(args.input_device)
    config.voice.output_device = _device(args.output_device)
    config.voice.stt_model = args.stt_model
    config.voice.tts_voice = args.english_voice
    return config


def _pipeline(orchestrator, config: Config, args: argparse.Namespace, counts: dict) -> VoiceTurnPipeline:
    def on_event(event) -> None:
        kind = event.type.value
        counts[kind] = counts.get(kind, 0) + 1
        by_session = counts.setdefault("by_session", {})
        session_counts = by_session.setdefault(event.session_id, {})
        session_counts[kind] = session_counts.get(kind, 0) + 1
        if kind == "transcript_final":
            print(f"\nYou ({event.turn_id}): {event.payload['text']}", flush=True)
        elif kind == "response_text_delta":
            if event.payload.get("first"):
                print("Psyche: ", end="", flush=True)
            print(event.payload.get("text", ""), end="", flush=True)
        elif kind in {"turn_completed", "playback_interrupted", "error"}:
            print(flush=True)
            if kind == "playback_interrupted":
                records = orchestrator.db.get_message_records(event.session_id)
                last_user = max(
                    (index for index, record in enumerate(records) if record["role"] == "user"),
                    default=-1,
                )
                response_after_user = next(
                    (record["content"] for record in records[last_user + 1:]
                     if record["role"] == "assistant"),
                    "",
                )
                expected = orchestrator.provider.current_reply
                valid_prefix = not response_after_user or (
                    expected.startswith(response_after_user) and response_after_user != expected
                )
                counts["interrupted_prefix_checks"] = counts.get("interrupted_prefix_checks", 0) + 1
                check_name = "interrupted_prefix_checks_passed" if valid_prefix else "interrupted_prefix_checks_failed"
                counts[check_name] = counts.get(check_name, 0) + 1
                print(
                    "Heard-prefix persistence: " + ("prefix only/none persisted" if valid_prefix else "FAIL"),
                    flush=True,
                )
            if kind == "error":
                print(f"Voice pipeline error: {event.payload.get('message', 'unknown')}", flush=True)

    microphone = SoundDeviceMicrophone(
        sample_rate=config.voice.sample_rate,
        frame_ms=config.voice.frame_ms,
        device=config.voice.input_device,
    )
    vad = UtteranceSegmenter(
        WebRtcSpeechClassifier(config.voice.vad.aggressiveness),
        sample_rate=config.voice.sample_rate,
        frame_ms=config.voice.frame_ms,
        end_silence_ms=config.voice.vad.end_silence_ms,
        pre_roll_ms=config.voice.vad.pre_roll_ms,
    )
    transcriber = LocalWhisperTranscriber(
        config.voice.stt_model, args.model_root / "faster-whisper",
    )
    piper_dir = args.model_root / "piper"
    english_synthesizer = LocalPiperSynthesizer(args.english_voice, piper_dir)
    hungarian_synthesizer = LocalPiperSynthesizer(args.hungarian_voice, piper_dir)
    transcriber.prepare()
    english_synthesizer.prepare()
    hungarian_synthesizer.prepare()

    class LanguageSelectedPiper:
        async def synthesize(self, text):
            # The fixed mixed-language reply emits separate English/Hungarian
            # sentences, so choose the matching local voice per sentence.
            is_hungarian = any(character in text.casefold() for character in "áéíóöőúüű")
            synthesizer = hungarian_synthesizer if is_hungarian else english_synthesizer
            async for chunk in synthesizer.synthesize(text):
                yield chunk

    return VoiceTurnPipeline(
        orchestrator,
        microphone,
        vad,
        transcriber,
        LanguageSelectedPiper(),
        SoundDeviceAudioPlayer(device=config.voice.output_device),
        on_event=on_event,
    )


async def _run_phase(pipeline: VoiceTurnPipeline, session_id: str, duration: float) -> dict:
    stop = asyncio.Event()
    started = time.monotonic()

    async def stop_after_duration() -> None:
        await asyncio.sleep(duration)
        stop.set()

    timer = asyncio.create_task(stop_after_duration())
    try:
        await pipeline.run(session_id, stop)
    finally:
        timer.cancel()
        await asyncio.gather(timer, return_exceptions=True)
    elapsed = time.monotonic() - started
    return {"requested_seconds": duration, "elapsed_seconds": elapsed,
            "timer_completed": stop.is_set()}


def _add_timings(target: dict[str, list[float]], pipeline: VoiceTurnPipeline) -> None:
    for name, samples in pipeline.stage_seconds.items():
        target.setdefault(name, []).extend(samples)


def _stage_distributions(samples: dict[str, list[float]]) -> dict:
    """Software stage timing, explicitly not acoustic or audibility evidence."""
    result = {}
    for name, values in sorted(samples.items()):
        if not values:
            continue
        if any(not math.isfinite(value) or value < 0 for value in values):
            raise ValueError("invalid stage timing")
        ordered = sorted(values)
        result[name] = {
            "count": len(ordered),
            "p50_ms": round(statistics.median(ordered) * 1000, 1),
            "p95_ms": round(ordered[math.ceil(.95 * len(ordered)) - 1] * 1000, 1),
            "max_ms": round(ordered[-1] * 1000, 1),
        }
    return result


def _median_timings(samples: dict[str, list[float]]) -> dict[str, float]:
    return {
        name: round(statistics.median(values) * 1000, 1)
        for name, values in sorted(samples.items()) if values
    }


def _verify_persisted_turns(db: Database, session_id: str, counts: dict) -> int:
    records = db.get_message_records(session_id)
    session_counts = counts.get("by_session", {}).get(session_id, {})
    persisted_users = sum(record["role"] == "user" for record in records)
    delivered_replies = sum(
        record["role"] == "assistant" and record["delivery_status"] == "delivered"
        for record in records
    )
    if persisted_users != session_counts.get("transcript_final", 0):
        raise RuntimeError(
            f"transcript persistence mismatch for {session_id}: "
            f"{session_counts.get('transcript_final', 0)} final transcripts, {persisted_users} stored user turns"
        )
    if delivered_replies != session_counts.get("turn_completed", 0):
        raise RuntimeError(
            f"assistant persistence mismatch for {session_id}: "
            f"{session_counts.get('turn_completed', 0)} completed turns, {delivered_replies} delivered replies"
        )
    return persisted_users


async def _run(args: argparse.Namespace, data_dir: Path) -> dict:
    config = _config(data_dir, args)
    provider = ControlledLocalProvider()
    counts: dict = {name: 0 for name in ("error", "turn_completed", "playback_interrupted",
        "interrupted_prefix_checks", "interrupted_prefix_checks_passed", "interrupted_prefix_checks_failed")}
    timings: dict[str, list[float]] = {}
    db = Database(data_dir)
    session_ids: list[str] = []
    phases: list[dict] = []
    persisted_user_turns = 0
    try:
        first_orchestrator = ConversationOrchestrator(db, provider, config)
        first_session = await first_orchestrator.start_session("auto", "voice")
        session_ids.append(first_session)
        first_pipeline = _pipeline(first_orchestrator, config, args, counts)
        restart_after = args.minutes * 60 / 2
        phases.append(await _run_phase(first_pipeline, first_session, restart_after))
        _add_timings(timings, first_pipeline)
        await first_orchestrator.end_session(first_session)
        persisted_user_turns += _verify_persisted_turns(db, first_session, counts)
        db.close()

        # Reopen the encrypted synthetic store and build fresh production objects,
        # mirroring a process restart without touching the user's normal data dir.
        db = Database(data_dir)
        if not db.session_exists(first_session) or not db.get_messages(first_session):
            raise RuntimeError("encrypted session restart did not recover persisted voice transcripts")
        second_orchestrator = ConversationOrchestrator(db, provider, config)
        second_session = await second_orchestrator.start_session("auto", "voice")
        session_ids.append(second_session)
        second_pipeline = _pipeline(second_orchestrator, config, args, counts)
        phases.append(await _run_phase(second_pipeline, second_session, restart_after))
        _add_timings(timings, second_pipeline)
        await second_orchestrator.end_session(second_session)
        persisted_user_turns += _verify_persisted_turns(db, second_session, counts)
    finally:
        db.close()

    forbidden_audio = [
        path.name for path in data_dir.rglob("*")
        if path.is_file() and path.suffix.casefold() in {".wav", ".pcm", ".raw", ".flac"}
    ]
    return {
        "schema_version": 2,
        "requested_minutes": args.minutes,
        "phases": [{**phase, "completed_turns": counts.get("by_session", {}).get(sid, {}).get("turn_completed", 0)}
                   for phase, sid in zip(phases, session_ids, strict=True)],
        "session_count": len(session_ids),
        "controlled_provider_calls": provider.calls,
        "controlled_response_languages": [language for language, _ in _CONTROLLED_REPLIES],
        "network_provider_calls": 0,
        "events": {name: value for name, value in counts.items() if name != "by_session"},
        "persisted_user_turns": persisted_user_turns,
        "stage_median_ms": _median_timings(timings),
        "software_stage_distributions_ms": _stage_distributions(timings),
        "acoustic_evidence": "unavailable",
        "raw_audio_files_in_isolated_data_dir": len(forbidden_audio),
        "session_restart": "encrypted temporary database reopened between phases",
        "manual_language_and_audibility_review": "participant must record pass/fail; not machine-scored",
    }


def machine_evidence(summary: dict) -> dict:
    """Physical prerequisites, not a participant/clinical or acoustic pass."""
    phases = summary.get("phases")
    events = summary.get("events")

    def count(value):
        return type(value) is int and value >= 0

    def finite(value):
        return type(value) in (int, float) and math.isfinite(value) and value >= 0

    phase_shape = (isinstance(phases, list) and len(phases) == 2
                   and all(isinstance(p, dict) and finite(p.get("requested_seconds"))
                           and finite(p.get("elapsed_seconds"))
                           and type(p.get("timer_completed")) is bool
                           and count(p.get("completed_turns")) for p in phases))
    required_counts = ("error", "turn_completed", "playback_interrupted",
                       "interrupted_prefix_checks", "interrupted_prefix_checks_passed",
                       "interrupted_prefix_checks_failed")
    event_shape = isinstance(events, dict) and all(count(events.get(k)) for k in required_counts)
    minutes = summary.get("requested_minutes")
    checks = {
        "duration": (finite(minutes) and minutes >= 30 and phase_shape
                     and all(p["timer_completed"] and p["requested_seconds"] > 0
                             and p["elapsed_seconds"] >= p["requested_seconds"] for p in phases)
                     and sum(p["requested_seconds"] for p in phases) >= minutes * 60),
        "completed_turns_each_phase": (phase_shape and event_shape
                                       and all(p["completed_turns"] > 0 for p in phases)
                                       and sum(p["completed_turns"] for p in phases) == events["turn_completed"]),
        "no_pipeline_errors": event_shape and events["error"] == 0,
        "interruption_prefix_evidence": (event_shape and events["playback_interrupted"] >= 2
            and events["interrupted_prefix_checks"] == events["playback_interrupted"]
            and events["interrupted_prefix_checks_passed"] == events["interrupted_prefix_checks"]
            and events["interrupted_prefix_checks_failed"] == 0),
        "no_isolated_raw_audio": (count(summary.get("raw_audio_files_in_isolated_data_dir"))
                                  and summary["raw_audio_files_in_isolated_data_dir"] == 0),
        "no_network_provider": (count(summary.get("network_provider_calls"))
                                and summary["network_provider_calls"] == 0),
    }
    return {"checks": checks, "machine_prerequisites_met": all(checks.values()),
            "manual_evidence_required": True, "physical_acceptance_verified": False,
            "decision": "manual_review_required" if all(checks.values()) else "not_verified"}


def release_metrics(summary):
    """Project the existing physical-machine summary to content-free B09 metrics."""
    if not machine_evidence(summary)["machine_prerequisites_met"]:
        return None
    events = summary["events"]
    return {
        "elapsed_seconds": sum(p["elapsed_seconds"] for p in summary["phases"]),
        "machine_pass": True,
        "phase_completed_turns": [p["completed_turns"] for p in summary["phases"]],
        "completed_turns": events["turn_completed"],
        "interruption_prefix_checks": events["interrupted_prefix_checks"],
        "interruption_prefix_checks_passed": events["interrupted_prefix_checks_passed"],
        "interrupted_prefix_checks_failed": events["interrupted_prefix_checks_failed"],
        "pipeline_errors": events["error"],
        "raw_audio_files": summary["raw_audio_files_in_isolated_data_dir"],
        "provider_calls": summary["network_provider_calls"],
    }


def main() -> int:
    args = _parse_args()
    _require_cached_models(args)
    # Enforce offline model loading before importing the local model adapters.
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    print(
        "No cloud provider is constructed. Use synthetic English, Hungarian, and mixed-language speech. "
        "Raw PCM is in-memory only; transcripts are stored only in a temporary encrypted database. "
        "A controlled response is printed/spoken each turn. Interrupt once during response generation and "
        "once during playback, then continue speaking. Ctrl+C cancels and shuts down the capture pipeline.",
        flush=True,
    )
    try:
        with tempfile.TemporaryDirectory(prefix="psyche-r5-voice-") as temporary:
            data_dir = Path(temporary)
            summary = asyncio.run(_run(args, data_dir))
            summary["acceptance"] = machine_evidence(summary)
            summary["release_metrics"] = release_metrics(summary)
            print(json.dumps(summary, indent=2, ensure_ascii=False, allow_nan=False), flush=True)
            if not summary["acceptance"]["machine_prerequisites_met"]:
                print("NOT VERIFIED: machine prerequisites missing or failed.", flush=True)
                return 1
            print("Machine prerequisites met; physical acceptance remains subject to manual evidence.", flush=True)
    except KeyboardInterrupt:
        print("Cancelled by participant; pipeline tasks and audio streams were shut down.", flush=True)
        return 130
    except Exception as exc:
        print(f"FAIL: physical voice run stopped ({type(exc).__name__}): {exc}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
