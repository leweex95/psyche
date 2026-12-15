from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from psyche import cli
from psyche.commands import sessions as session_commands, memory as memory_commands
from psyche.commands import doctor as doctor_commands, imports as import_commands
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
    assert config.llm.model == "deepseek-flash"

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
    monkeypatch.setattr(session_commands, "services", lambda: (config, database))

    def fail_provider(*_args):
        raise session_commands.ProviderError("safe provider failure")

    monkeypatch.setattr(session_commands, "providers_for", lambda _config: fail_provider())
    runner = CliRunner()

    start = runner.invoke(cli.app, ["session", "start"])
    assert start.exit_code == 2
    assert "safe provider failure" in start.output
    assert database.closed == 1

    resume = runner.invoke(cli.app, ["session", "resume", "existing-session"])
    assert resume.exit_code == 2
    assert "safe provider failure" in resume.output
    assert database.closed == 2


def test_doctor_does_not_run_provider_probes_without_explicit_flag(monkeypatch, capsys):
    config = SimpleNamespace(
        data_dir="synthetic-data",
        llm=SimpleNamespace(provider="deepseek"),
    )
    database = FakeDB()
    monkeypatch.setattr(doctor_commands, "services", lambda: (config, database))
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setattr(
        doctor_commands, "_doctor_provider",
        lambda _config: pytest.fail("live provider probe requires --provider"),
    )

    result = CliRunner().invoke(cli.app, ["doctor"])

    assert result.exit_code == 0, result.output
    assert "missing required settings for deepseek" in result.output
    assert database.closed == 1


def test_doctor_provider_probe_requires_explicit_flag(monkeypatch):
    config = SimpleNamespace(data_dir="synthetic-data", llm=SimpleNamespace(provider="deepseek"))
    database = FakeDB()
    probes = []
    monkeypatch.setattr(doctor_commands, "services", lambda: (config, database))
    monkeypatch.setattr(doctor_commands, "_doctor_provider", lambda selected: probes.append(selected))

    result = CliRunner().invoke(cli.app, ["doctor", "--provider"])

    assert result.exit_code == 0, result.output
    assert probes == [config]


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

    session_commands._run_chat(orchestrator, database, "session-background")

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
    monkeypatch.setattr(memory_commands, "services", lambda: (SimpleNamespace(), database))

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
    monkeypatch.setattr(memory_commands, "services", lambda: (SimpleNamespace(), database))
    monkeypatch.setattr(cli.typer, "prompt", lambda *_args, **_kwargs: pytest.fail("no review prompt expected"))

    result = CliRunner().invoke(cli.app, ["memory", "review"])

    assert result.exit_code == 0, result.output
    assert "Pending memory review: 0" in result.output
    assert database.closed == 1


def test_import_audio_uses_local_transcriber_without_cloud_provider(tmp_path, monkeypatch):
    audio_file = tmp_path / "speech.wav"
    audio_file.write_bytes(b"synthetic local audio")

    class FakeDB:
        def __init__(self):
            self.stored = None
            self.closed = False

        def has_document_hash(self, _digest):
            return False

        def document_import_transaction(self): return nullcontext()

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
    monkeypatch.setattr(import_commands, "services", lambda: (config, database))
    calls = []

    class FakeTranscriber:
        def __init__(self, model, model_dir):
            calls.append((model, model_dir))

        async def transcribe_file(self, path):
            assert path == audio_file
            return "A local transcript long enough for a candidate."

    monkeypatch.setattr(import_commands, "LocalWhisperTranscriber", FakeTranscriber)
    monkeypatch.setattr(session_commands, "providers_for", lambda *_args: pytest.fail("audio import must not initialize an LLM"))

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
        def document_import_transaction(self): return nullcontext()
        def import_document(self, *_args): return "doc-timed"
        def add_document_segments(self, _document_id, segments): self.segments = segments
        def add_memory_with_provenance(self, *args, **_kwargs):
            self.spans.append(args[4])
            return "memory", True, True
        def close(self): pass

    database = FakeDB()
    config = SimpleNamespace(data_dir=tmp_path / "data", voice=SimpleNamespace(stt_model="tiny"))
    monkeypatch.setattr(import_commands, "services", lambda: (config, database))

    class FakeTranscriber:
        def __init__(self, *_args): pass
        async def transcribe_file_segments(self, _path):
            return [{"start": 2.25, "end": 4.75,
                     "text": "I often feel anxious before important work meetings."}]

    monkeypatch.setattr(import_commands, "LocalWhisperTranscriber", FakeTranscriber)
    monkeypatch.setattr(session_commands, "providers_for", lambda *_args: pytest.fail("audio import must not initialize an LLM"))
    result = CliRunner().invoke(cli.app, ["import-audio", str(audio_file)], input="y\n")

    assert result.exit_code == 0, result.output
    assert database.segments[0]["start"] == 2.25
    assert database.spans[0].startswith("char:0-")
    assert ";time:2.25-4.75" in database.spans[0]


@pytest.mark.parametrize(
    ("served_model", "expected_identity"),
    [("deepseek-flash", "PASS"), ("deepseek-chat", "FAIL")],
)
def test_provider_doctor_uses_only_synthetic_capability_probes(
    monkeypatch, capsys, served_model, expected_identity,
):
    from psyche.config import LLMConfig
    from psyche.commands.doctor import _doctor_provider
    from psyche.llm.base import ProviderCapabilities

    class FakeProvider:
        model = "deepseek-flash"
        provider_name = "deepseek"
        request_timeout_seconds = 12
        max_retries = 1
        context_limit_tokens = None
        capabilities = ProviderCapabilities(
            streaming="incremental", structured_output="native_json",
        )

        def __init__(self):
            self.served_model = None

        @property
        def last_served_model(self):
            return self.served_model

        @last_served_model.setter
        def last_served_model(self, value):
            self.served_model = value

        def request_local_value(self, key):
            return self.served_model if key == "last_served_model" else None

        async def generate(self, messages, *_args):
            assert "Synthetic capability check" in messages[0].content
            self.last_served_model = served_model
            return "OK"

        async def stream(self, messages, *_args):
            assert "Synthetic capability check" in messages[0].content
            self.last_served_model = served_model
            yield "O"
            yield "K"

        async def generate_structured(self, messages, response_model):
            assert "Return JSON only" in messages[0].content
            self.last_served_model = served_model
            return response_model(ok=True)

    config = SimpleNamespace(
        privacy=SimpleNamespace(cloud_processing_allowed=True),
        llm=LLMConfig(),
    )
    monkeypatch.setattr(doctor_commands, "provider_for", lambda _config: FakeProvider())
    if expected_identity == "PASS":
        _doctor_provider(config)
    else:
        with pytest.raises(cli.typer.Exit) as exc_info:
            _doctor_provider(config)
        assert exc_info.value.exit_code == 1
    output = capsys.readouterr().out
    assert "Requested model: deepseek-flash" in output
    assert f"Served model (generation): {served_model}" in output
    assert f"Served model (stream): {served_model}" in output
    assert f"Served model (structured): {served_model}" in output
    assert f"Model identity verification: {expected_identity}" in output
    assert "Context window: unknown/not declared" in output
    assert "Request timeout: 12 seconds; SDK max retries: 1." in output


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
    session_commands._run_chat(orchestrator, db, "session-pause")

    assert orchestrator.ended == ["session-pause"]
    assert db.closed is True


@pytest.mark.parametrize("commands", [[], ["/pause"], ["/method"]])
def test_chat_prompt_abort_leaves_session_open(monkeypatch, capsys, commands):
    class Orchestrator:
        async def end_session(self, _sid):
            pytest.fail("aborted input must leave the session resumable")

    inputs = iter(commands)

    def prompt(*_args, **_kwargs):
        try:
            return next(inputs)
        except StopIteration:
            raise cli.typer.Abort() from None

    monkeypatch.setattr(cli.typer, "prompt", prompt)
    db = FakeDB()
    session_commands._run_chat(Orchestrator(), db, "synthetic-session")
    assert db.closed == 1
    assert "Session left open and saved" in capsys.readouterr().out
