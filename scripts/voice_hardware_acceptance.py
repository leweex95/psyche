"""Opt-in, physical Windows voice acceptance with local controlled responses.

Run only with a participant, selected microphone/headphones, and cached local
Whisper/Piper models. The session database is temporary and encrypted; PCM stays
in the capture/transcription pipeline and is never written to disk or sent to a
provider. The controlled response provider below performs no network I/O.
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import json
import math
import os
import statistics
import subprocess
import tempfile
import time
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from psyche.config import Config
from psyche.conversation.orchestrator import ConversationOrchestrator
from psyche.storage.database import Database
from psyche.voice.audio import SoundDeviceMicrophone
from psyche.voice.pipeline import VoiceTurnPipeline
from psyche.voice.playback import SoundDeviceAudioPlayer
from psyche.voice.synthesis import LocalPiperSynthesizer
from psyche.voice.transcription import LocalWhisperTranscriber
from psyche.voice.vad import UtteranceSegmenter, WebRtcSpeechClassifier

DEFAULT_ROOTS = {
    "backend": ROOT,
    "pages": ROOT.parent / "psyche-pages",
    "monitoring": ROOT.parent / "psyche-monitoring",
    "textgenhub": ROOT.parent / "textgenhub",
}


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

    async def generate_structured(self, _messages, response_model, **_kwargs):
        """Return a fixed safe assessment for this harness's benign synthetic speech."""
        return response_model(
            classification="ordinary_distress",
            evidence=["synthetic acceptance utterance"],
            uncertainty=0.0,
        )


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
    for key, default in DEFAULT_ROOTS.items():
        parser.add_argument("--" + key, type=Path, default=default,
                            help=f"Clean release-candidate checkout (default: {default}).")
    parser.add_argument("--output", type=Path,
                        help="New JSON report path; default is an ignored evals/results file.")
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
    # Safety remains on, but the harness uses a canned, in-process assessment;
    # this flag does not enable a cloud client or any network request.
    config.safety.enabled = True
    config.privacy.cloud_processing_allowed = True
    config.extraction.async_enabled = False
    config.longitudinal.enabled = False
    # This harness accepts the physical audio path, not memory retrieval.
    # Keeping semantic retrieval off also prevents live utterances from being
    # embedded into a temporary test cache or triggering model-cache misses.
    config.retrieval.semantic_enabled = False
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


def _ask_yes_no(label: str) -> bool:
    while True:
        value = input(f"{label} [y/n]: ").strip().casefold()
        if value in {"y", "yes"}:
            return True
        if value in {"n", "no"}:
            return False
        print("Enter y or n.")


def _ask_samples(label: str) -> list[float]:
    while True:
        raw = input(f"{label} in ms, comma separated (blank if not measured): ").strip()
        if not raw:
            return []
        try:
            values = [float(part.strip()) for part in raw.split(",")]
        except ValueError:
            print("Enter numbers separated by commas.")
            continue
        if values and all(math.isfinite(value) and value >= 0 for value in values):
            return values
        print("Measurements must be finite, non-negative numbers.")


def _manual_evidence() -> dict:
    print("\nPhysical review (enter measured results only; the script cannot verify them).")
    result = {
        "measurement_source": "physical_acoustic",
        "participant_confirmed": _ask_yes_no("Did the participant observe and confirm this run?"),
    }
    for key, question in (
        ("speech_end_ms", "Speech end detection delay"),
        ("interruption_stop_ms", "Interruption to playback stop delay"),
        ("first_audible_ms", "Acoustic turn end to first audible response delay"),
    ):
        result[key] = _ask_samples(question)
    observations = (
        ("english_recognition_playback", "English phrase recognized and local playback intelligible"),
        ("hungarian_recognition_playback", "Hungarian phrase recognized and local playback intelligible"),
        ("mixed_recognition_playback", "Mixed-language phrase recognized and local playback intelligible"),
        ("generation_interruption", "Generation interruption stopped output"),
        ("playback_interruption", "Playback interruption stopped output"),
        ("heard_prefix_persisted", "Only the actually heard response prefix was persisted"),
        ("next_turn_capture", "Capture resumed for the next turn"),
        ("echo_free_headphones", "Headphone use avoided echo-driven false triggers"),
        ("encrypted_reopen", "Encrypted store reopened with expected turns"),
        ("disconnect_failure_and_recovery", "Microphone disconnect failed clearly and recovery succeeded"),
        ("device_release", "Audio devices released after shutdown/cancellation"),
        ("fresh_process_restart", "Fresh process restarted without losing the completed session"),
    )
    for key, question in observations:
        result[key] = _ask_yes_no(question)
    return result


def _output_path(value: Path | None) -> Path:
    if value is None:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        value = ROOT / "evals" / "results" / f"voice-acceptance-{stamp}.json"
    path = value.expanduser().resolve()
    if path.exists() or path.is_symlink():
        raise ValueError("output_exists_or_is_symlink")
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def main() -> int:
    args = _parse_args()
    _require_cached_models(args)
    from scripts import prebeta_release as release

    roots = {key: getattr(args, key).expanduser().resolve() for key in DEFAULT_ROOTS}
    destination = _output_path(args.output)
    try:
        manifest = release.snapshot(roots)
        pins = release.pin_report(roots, manifest)
        if pins.get("passed") is not True:
            raise ValueError("release_candidate_pins_do_not_match")
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        report = {
            "schema_version": 1,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "scope": "docs/VOICE.md physical acceptance",
            "candidate": {"status": "unavailable", "error_type": type(exc).__name__},
            "preflight": {"status": "failed", "stage": "candidate_snapshot_or_pins"},
            "participant_measurements": {"status": "not_collected"},
            "decision": "NOT_VERIFIED",
            "provider_calls": 0,
            "paid_dispatch_allowed": False,
            "clinical_acceptance": False,
            "participant_attestation_authenticated": False,
        }
        if isinstance(exc, ValueError):
            report["candidate"]["error"] = str(exc)
        destination.write_text(json.dumps(report, indent=2, sort_keys=True,
                                          ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
        print(f"Preflight failed; physical phase did not start. Report: {destination}", flush=True)
        return 1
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
            print("\nMachine phase complete. Enter the physical acoustic and restart observations next.", flush=True)
            machine_metrics = summary["release_metrics"] or {}
            machine_pass = release.physical_voice_metrics("machine_30_minutes", machine_metrics)
            report = {
                "schema_version": 1,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "scope": "docs/VOICE.md physical acceptance",
                "candidate_sha256": manifest["candidate_sha256"],
                "checkouts": {key: value["commit"] for key, value in manifest["repos"].items()},
                "pins_passed": pins["passed"],
                "machine": summary,
                "participant_measurements": {"status": "not_collected"},
                "b09": {
                    "machine_30_minutes": {"passed": machine_pass, "metrics": machine_metrics},
                    "acoustic_and_restart_review": {"passed": False},
                    "passed": False,
                    "owner_review_required": True,
                },
                "decision": "MANUAL_REVIEW_REQUIRED",
                "provider_calls": 0,
                "paid_dispatch_allowed": False,
                "clinical_acceptance": False,
                "participant_attestation_authenticated": False,
            }
            destination.write_text(json.dumps(report, indent=2, sort_keys=True,
                                              ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
            manual = _manual_evidence()
            physical_pass = release.physical_voice_metrics("acoustic_and_restart_review", manual)
            timing_summary = {
                "speech_end_max_ms": max(manual["speech_end_ms"], default=None),
                "interruption_stop_max_ms": max(manual["interruption_stop_ms"], default=None),
                "first_audible_median_ms": (
                    round(statistics.median(manual["first_audible_ms"]), 1)
                    if manual["first_audible_ms"] else None
                ),
                "thresholds": {"speech_end_below_700_ms": None,
                               "interruption_stop_below_250_ms": None,
                               "first_audible_median_below_2500_ms": None},
            }
            timing_summary["thresholds"] = {
                "speech_end_below_700_ms": (timing_summary["speech_end_max_ms"] < 700
                                             if timing_summary["speech_end_max_ms"] is not None else False),
                "interruption_stop_below_250_ms": (timing_summary["interruption_stop_max_ms"] < 250
                                                    if timing_summary["interruption_stop_max_ms"] is not None else False),
                "first_audible_median_below_2500_ms": (timing_summary["first_audible_median_ms"] < 2500
                                                        if timing_summary["first_audible_median_ms"] is not None else False),
            }
            report["participant_measurements"] = manual
            report["timing_summary"] = timing_summary
            report["b09"]["acoustic_and_restart_review"] = {"passed": physical_pass}
            report["b09"]["passed"] = machine_pass and physical_pass
            report["decision"] = ("MEASURED_REVIEW_REQUIRED" if machine_pass and physical_pass
                                   else "NOT_VERIFIED")
            destination.write_text(json.dumps(report, indent=2, sort_keys=True,
                                              ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
            print(f"Report: {destination}", flush=True)
            print(f"Voice result: {report['decision']}", flush=True)
            print("Provider calls: 0", flush=True)
    except KeyboardInterrupt:
        print("Cancelled by participant; pipeline tasks and audio streams were shut down.", flush=True)
        return 130
    except Exception as exc:
        report = {
            "schema_version": 1,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "scope": "docs/VOICE.md physical acceptance",
            "candidate_sha256": manifest["candidate_sha256"],
            "checkouts": {key: value["commit"] for key, value in manifest["repos"].items()},
            "pins_passed": pins["passed"],
            "machine": {
                "status": "failed",
                "failed_stage": "physical_voice_run",
                "error_type": type(exc).__name__,
                **({"error": str(exc)} if isinstance(exc, (RuntimeError, ValueError)) else {}),
                "network_provider_calls": 0,
                "raw_audio_files_in_isolated_data_dir": 0,
            },
            "participant_measurements": {"status": "not_collected"},
            "b09": {"passed": False, "owner_review_required": True},
            "decision": "NOT_VERIFIED",
            "provider_calls": 0,
            "paid_dispatch_allowed": False,
            "clinical_acceptance": False,
            "participant_attestation_authenticated": False,
        }
        destination.write_text(json.dumps(report, indent=2, sort_keys=True,
                                          ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
        print(f"FAIL: physical voice run stopped ({type(exc).__name__}): {exc}", flush=True)
        print(f"Report: {destination}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
