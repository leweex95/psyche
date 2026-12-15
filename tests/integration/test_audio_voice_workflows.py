import asyncio
import sqlite3
from types import SimpleNamespace

import pytest

from typer.testing import CliRunner

from psyche import cli
from psyche.commands import sessions as session_commands
from psyche.commands import imports as import_commands
from psyche.conversation.orchestrator import ConversationOrchestrator
from psyche.storage import database as database_module
from psyche.storage.database import Database
from psyche.voice.pipeline import VoiceTurnPipeline


def _sqlite_database(path, monkeypatch):
    # Synthetic workflow integration; it does not establish SQLCipher/DPAPI.
    monkeypatch.setattr(database_module, "sqlcipher_module", lambda: sqlite3)
    monkeypatch.setattr(database_module, "load_or_create_key", lambda _path: b"k" * 32)
    return Database(path)


def test_audio_import_consent_transcript_segments_and_candidate_provenance(tmp_path, monkeypatch):
    data_dir = tmp_path / "audio-data"
    audio_file = tmp_path / "synthetic.wav"
    raw_audio_marker = b"SYNTHETIC_RAW_AUDIO_SENTINEL"
    audio_file.write_bytes(raw_audio_marker)
    config = SimpleNamespace(
        data_dir=data_dir, voice=SimpleNamespace(stt_model="synthetic-local"),
        privacy=SimpleNamespace(cloud_processing_allowed=False),
    )
    monkeypatch.setattr(
        import_commands, "services", lambda: (config, _sqlite_database(data_dir, monkeypatch)),
    )

    class FakeLocalTranscriber:
        def __init__(self, _model, _model_dir):
            pass

        async def transcribe_file_segments(self, file_path):
            assert file_path == audio_file
            return [{
                "start": 1.25, "end": 4.5,
                "text": "I often feel grounded after taking a quiet walk on difficult workdays.",
            }]

    monkeypatch.setattr(import_commands, "LocalWhisperTranscriber", FakeLocalTranscriber)
    monkeypatch.setattr(
        session_commands, "providers_for", lambda *_args: (_ for _ in ()).throw(
            AssertionError("audio import must not construct an LLM provider"),
        ),
    )
    runner = CliRunner()

    refused = runner.invoke(cli.app, ["import-audio", str(audio_file)], input="n\n")
    assert refused.exit_code == 0, refused.output
    db = _sqlite_database(data_dir, monkeypatch)
    assert db.documents() == []
    db.close()

    imported = runner.invoke(cli.app, ["import-audio", str(audio_file)], input="y\n")
    assert imported.exit_code == 0, imported.output
    db = _sqlite_database(data_dir, monkeypatch)
    documents = db.documents()
    assert len(documents) == 1
    document_id = documents[0][0]
    assert db.get_document(document_id)[2] == (
        "I often feel grounded after taking a quiet walk on difficult workdays."
    )
    assert db.get_document_segments(document_id) == [(
        0, 1.25, 4.5,
        "I often feel grounded after taking a quiet walk on difficult workdays.",
    )]
    pending = db.list_memories("pending")
    assert len(pending) == 1
    sources = db.get_memory_sources(pending[0][0])
    assert sources[0][0] == document_id
    assert sources[0][1] == "imported_document"
    assert ";time:1.25-4.50" in sources[0][2]
    db.close()
    assert raw_audio_marker not in (data_dir / "psyche.db").read_bytes()


def test_simulated_voice_turn_uses_shared_orchestrator_and_persists_after_playback(
    tmp_path, monkeypatch,
):
    db = _sqlite_database(tmp_path / "voice-data", monkeypatch)
    config = SimpleNamespace(
        safety=SimpleNamespace(enabled=False),
        privacy=SimpleNamespace(cloud_processing_allowed=False),
        llm=SimpleNamespace(temperature=0.5, max_output_tokens=100),
        retrieval=SimpleNamespace(weights=None, max_memories=4, semantic_enabled=False),
        context=SimpleNamespace(
            safety_instructions_tokens=1200, methodology_tokens=700,
            profile_tokens=500, retrieved_memories_tokens=500,
            active_context_tokens=300, exploration_tokens=300,
            recent_conversation_tokens=1000, max_recent_messages=10,
        ),
    )

    class FakeProvider:
        def __init__(self):
            self.payloads = []

        async def generate(self, messages, _temperature, _max_output_tokens):
            self.payloads.append([message.content for message in messages])
            return "A short synthetic response."

    class FakeTranscriber:
        async def transcribe(self, _frames):
            return "A synthetic voice transcript about a busy workday."

    class FakeSynthesizer:
        async def synthesize(self, text):
            assert text == "A short synthetic response."
            yield b"\x01\x00"

    class FakePlayer:
        async def play(self, chunks, _interrupted):
            self.played = [chunk async for chunk in chunks]

    provider = FakeProvider()
    orchestrator = ConversationOrchestrator(db, provider, config)
    session_id = db.create_session(modality="voice")
    player = FakePlayer()
    events = []
    pipeline = VoiceTurnPipeline(
        orchestrator, None, None, FakeTranscriber(), FakeSynthesizer(), player,
        on_event=events.append,
    )

    result = asyncio.run(pipeline.process_utterance(session_id, [b"synthetic-pcm-frame"]))

    assert result == "A short synthetic response."
    assert player.played == [b"\x01\x00"]
    assert db.get_messages(session_id) == [
        {"role": "user", "content": "A synthetic voice transcript about a busy workday."},
        {"role": "assistant", "content": "A short synthetic response."},
    ]
    payload_text = "\n".join(content for request in provider.payloads for content in request)
    assert "A synthetic voice transcript" in payload_text
    assert "synthetic-pcm-frame" not in payload_text
    assert "\x01\x00" not in payload_text
    event_names = [event.type.value for event in events]
    assert "transcript_final" in event_names
    assert "playback_started" in event_names
    assert event_names.index("playback_started") < event_names.index("turn_completed")
    db.close()


@pytest.fixture(autouse=True)
def _isolate_legacy_disabled_safety_fixture(monkeypatch):
    # These pre-existing tests isolate downstream, non-safety behavior.
    from tests.safety_fixture import isolate_disabled_safety_for_non_safety_test
    isolate_disabled_safety_for_non_safety_test(monkeypatch)
