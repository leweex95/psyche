"""Local text and audio ingestion commands."""
import asyncio
import hashlib
import re
from pathlib import Path

import typer

from ..storage.encryption import EncryptionError
from ..voice.transcription import LocalWhisperTranscriber, TranscriptionError
from .runtime import console, services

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
    try:
        result = _import_source(db, file.name, content, hashlib.sha256(content.encode("utf-8")).hexdigest())
        if result is None:
            console.print("Already imported: identical content hash.")
            return
        doc_id, added, linked, unchanged = result
    finally:
        db.close()
    console.print(
        f"Imported source {doc_id}; {added} new candidates pending review, "
        f"{linked} existing candidates linked, {unchanged} already-linked candidates unchanged."
    )


def _import_source(db, filename: str, content: str, digest: str,
                   audio_segments: list[dict] | None = None) -> tuple[str, int, int, int] | None:
    """Atomically persist an imported source and its local review projection."""
    with db.document_import_transaction():
        document_id = db.import_document(filename, content, digest)
        if document_id is None:
            return None
        if audio_segments:
            db.add_document_segments(document_id, audio_segments)
        added, linked, unchanged = _add_verbatim_candidates(db, document_id, content, audio_segments)
        return document_id, added, linked, unchanged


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
                raw_segments = asyncio.run(transcriber.transcribe_file_segments(file))
                audio_segments = [
                    {**segment, "text": segment["text"].strip()}
                    for segment in raw_segments if segment["text"].strip()
                ]
                transcript = " ".join(segment["text"] for segment in audio_segments)
            else:
                transcript = asyncio.run(transcriber.transcribe_file(file))
        except TranscriptionError as exc:
            console.print(f"[red]{exc}[/red]")
            raise typer.Exit(code=1) from exc
        if not transcript:
            raise typer.BadParameter("Local transcription returned no speech; no source was stored.")
        result = _import_source(db, f"{file.name} (transcript)", transcript, content_hash, audio_segments)
        if result is None:
            console.print("This audio file was already imported; no duplicate transcript was stored.")
            return
        document_id, added, linked, unchanged = result
        console.print(
            f"Local transcript stored as source {document_id}; raw audio was not retained or uploaded. "
            f"{added} candidates pending review, {linked} existing candidates linked, "
            f"{unchanged} already-linked candidates unchanged."
        )
        console.print(f"For opt-in semantic extraction, run `psyche memory extract --document-id {document_id}`.")
    finally:
        db.close()
