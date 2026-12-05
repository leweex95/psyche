"""Interactive text and voice session lifecycle."""
import asyncio
import statistics
from importlib.util import find_spec

import typer
from rich.table import Table

from ..storage.encryption import EncryptionError
from ..llm.cloud import ProviderError, providers_for
from ..conversation.orchestrator import ConversationOrchestrator
from ..voice.audio import SoundDeviceMicrophone
from ..voice.diagnostics import write_voice_report
from ..voice.playback import SoundDeviceAudioPlayer
from ..voice.pipeline import VoiceTurnPipeline
from ..voice.synthesis import LocalPiperSynthesizer, SynthesisError
from ..voice.transcription import LocalWhisperTranscriber, TranscriptionError
from ..voice.vad import UtteranceSegmenter, WebRtcSpeechClassifier
from .runtime import console, services, _close_provider_clients_sync, _require_cloud_processing

session_app = typer.Typer(help="Manage conversation sessions")
sessions_app = typer.Typer(help="Inspect stored sessions")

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
    except (EOFError, KeyboardInterrupt, typer.Abort):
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
