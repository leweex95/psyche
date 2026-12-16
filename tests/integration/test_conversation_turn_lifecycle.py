import asyncio
import json
import re
from types import SimpleNamespace

import pytest

from psyche.conversation.exploration_lifecycle import ExplorationLifecycle
from psyche.conversation.orchestrator import ConversationOrchestrator
from psyche.storage.database import Database
from tests.longitudinal_support import _config, _database


def test_production_turn_forms_source_linked_longitudinal_memory_without_preseeding(
    tmp_path, monkeypatch,
):
    db = _database(tmp_path, monkeypatch)
    config = _config(True)
    config.safety = SimpleNamespace(enabled=False)
    config.privacy = SimpleNamespace(cloud_processing_allowed=False)
    config.llm = SimpleNamespace(temperature=0.0, max_output_tokens=120)
    assert db.list_longitudinal_items() == []

    class ControlledProvider:
        async def generate(self, messages, _temperature, _max_output_tokens):
            message_id = next(
                match.group(1)
                for message in messages
                if (match := re.search(r"\[message_id=([^\]]+)\]", message.content))
            )
            metadata = {
                "selected": "supportive",
                "rationale": "Continue with the user's stated experience.",
                "confidence": 0.8,
                "needs_clarification": False,
                "exploration": {
                    "topic": "synthetic work meetings",
                    "unresolved_concerns": [{
                        "text": "I feel pressure before team meetings.",
                        "source_message_id": message_id,
                    }],
                },
            }
            return f"<methodology>{json.dumps(metadata)}</methodology>A brief supportive reply."

    provider = ControlledProvider()
    orchestrator = ConversationOrchestrator(db, provider, config)
    session_id = db.create_session()
    user_text = "I feel pressure before team meetings."
    assert asyncio.run(orchestrator.process_turn(session_id, user_text)) == "A brief supportive reply."

    items = db.list_longitudinal_items()
    assert len(items) == 1
    item = items[0]
    assert item["category"] == "unresolved_concern"
    assert item["content"] == "I feel pressure before team meetings."
    assert item["source_message_ids"] == [
        db.get_message_records(session_id)[0]["id"],
    ]
    db.close()

    db = Database(tmp_path)
    reopened = db.list_longitudinal_items()
    assert len(reopened) == 1
    assert reopened[0]["source_message_ids"] == item["source_message_ids"]
    db.close()



def test_inflight_turn_source_deletion_discards_response_and_process_local_content(
    tmp_path, monkeypatch,
):
    db = _database(tmp_path, monkeypatch)
    deleting_db = Database(tmp_path)
    config = _config(True)
    config.safety = SimpleNamespace(enabled=False)
    config.privacy = SimpleNamespace(cloud_processing_allowed=False)
    config.llm = SimpleNamespace(temperature=0.0, max_output_tokens=120)
    session_id = db.create_session()
    provider_started = asyncio.Event()
    release_provider = asyncio.Event()

    class BlockingProvider:
        async def generate(self, _messages, _temperature, _max_output_tokens):
            provider_started.set()
            await asyncio.wait_for(release_provider.wait(), timeout=15)
            return "Controlled reply after deletion."

    orchestrator = ConversationOrchestrator(db, BlockingProvider(), config)

    async def delete_while_provider_is_waiting():
        task = asyncio.create_task(orchestrator.process_turn(
            session_id, "Synthetic content deleted during the provider wait.",
        ))
        await asyncio.wait_for(provider_started.wait(), timeout=15)
        source_id = orchestrator._exploration_lifecycle._current_user_message_id
        assert deleting_db.delete_source(source_id, {"session_message"})
        release_provider.set()
        with pytest.raises(ValueError, match="deleted during response generation"):
            await asyncio.wait_for(task, timeout=15)

    asyncio.run(delete_while_provider_is_waiting())
    assert db.get_message_records(session_id) == []
    assert db.get_exploration_state(session_id) is None
    assert orchestrator.last_user_text is None
    assert orchestrator.last_request_messages == []
    assert orchestrator.last_exploration is None
    assert orchestrator._extraction._pending_extraction_turns == {}
    deleting_db.close()
    db.close()



@pytest.mark.parametrize("inspect_first", [False, True])
def test_deleted_source_blocks_delayed_voice_response_persistence(tmp_path, monkeypatch, inspect_first):
    db = _database(tmp_path, monkeypatch)
    deleting_db = Database(tmp_path)
    config = _config(False)
    config.safety = SimpleNamespace(enabled=False)
    config.privacy = SimpleNamespace(cloud_processing_allowed=False)
    config.llm = SimpleNamespace(temperature=0.0, max_output_tokens=120)
    session_id = db.create_session()

    class ControlledProvider:
        async def generate(self, _messages, _temperature, _max_output_tokens):
            return "Controlled synthetic voice reply."

    orchestrator = ConversationOrchestrator(db, ControlledProvider(), config)

    async def generate_stream():
        return [
            delta async for delta in orchestrator.stream_response_turn(
                session_id, "Synthetic message deleted before playback persistence.",
            )
        ]

    assert asyncio.run(generate_stream()) == ["Controlled synthetic voice reply."]
    user_message_id = orchestrator._extraction._pending_extraction_turns[session_id][0]
    assert deleting_db.delete_source(user_message_id, {"session_message"})
    if inspect_first:
        orchestrator.inspect_last_request_payload(session_id=session_id)
        assert orchestrator._extraction._pending_extraction_turns == {}
    with pytest.raises(ValueError, match="deleted before response persistence"):
        orchestrator.persist_voice_response(session_id, "Controlled synthetic voice reply.")

    assert db.get_message_records(session_id) == []
    assert orchestrator.last_user_text is None
    assert orchestrator.last_request_messages == []
    assert orchestrator._extraction._pending_extraction_turns == {}
    deleting_db.close()
    db.close()



def test_delayed_voice_persistence_uses_its_own_session_state(tmp_path, monkeypatch):
    db = _database(tmp_path, monkeypatch)
    config = _config(False)
    config.safety = SimpleNamespace(enabled=False)
    config.privacy = SimpleNamespace(cloud_processing_allowed=False)
    config.llm = SimpleNamespace(temperature=0.0, max_output_tokens=120)
    voice_session = db.create_session()
    other_session = db.create_session()

    class ControlledProvider:
        async def generate(self, _messages, _temperature, _max_output_tokens):
            return "Controlled synthetic reply."

    persisted_exploration = []

    def record_exploration(_lifecycle, session_id, exploration, *, source_message_id=None):
        persisted_exploration.append((session_id, exploration, source_message_id))

    monkeypatch.setattr(ExplorationLifecycle, "persist_exploration", record_exploration)
    orchestrator = ConversationOrchestrator(db, ControlledProvider(), config)

    def set_session_exploration(session_id, *_args, **_kwargs):
        orchestrator.last_exploration = f"state for {session_id}"

    monkeypatch.setattr(
        orchestrator._exploration_lifecycle, "apply_methodology", set_session_exploration,
    )

    async def collect_voice_response():
        return [
            delta async for delta in orchestrator.stream_response_turn(
                voice_session, "Synthetic voice-session message.",
            )
        ]

    voice_deltas = asyncio.run(collect_voice_response())
    assert voice_deltas == ["Controlled synthetic reply."]
    voice_source_id = orchestrator._extraction._pending_extraction_turns[voice_session][0]

    assert asyncio.run(orchestrator.process_turn(
        other_session, "Synthetic second-session message.",
    )) == "Controlled synthetic reply."
    orchestrator.persist_voice_response(voice_session, "Controlled synthetic reply.")

    assert persisted_exploration == [
        (voice_session, f"state for {voice_session}", voice_source_id),
    ]
    db.close()



def test_cancelled_turn_releases_process_local_request_and_pending_extraction_text(
    tmp_path, monkeypatch,
):
    db = _database(tmp_path, monkeypatch)
    config = _config(False)
    config.safety = SimpleNamespace(enabled=False)
    config.privacy = SimpleNamespace(cloud_processing_allowed=False)
    config.llm = SimpleNamespace(temperature=0.0, max_output_tokens=120)
    session_id = db.create_session()
    provider_started = asyncio.Event()

    class BlockingProvider:
        async def generate(self, _messages, _temperature, _max_output_tokens):
            provider_started.set()
            await asyncio.Event().wait()

    orchestrator = ConversationOrchestrator(db, BlockingProvider(), config)

    async def cancel_turn():
        task = asyncio.create_task(orchestrator.process_turn(
            session_id, "Synthetic content retained only as the persisted user message.",
        ))
        await asyncio.wait_for(provider_started.wait(), timeout=15)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=15)

    asyncio.run(cancel_turn())
    assert orchestrator.last_user_text is None
    assert orchestrator.last_request_messages == []
    assert orchestrator._extraction._pending_extraction_turns == {}
    assert orchestrator._extraction._extraction_ready_sessions == set()
    assert len(db.get_message_records(session_id)) == 1
    db.close()



def test_cancelled_stream_turn_releases_process_local_request_and_pending_text(
    tmp_path, monkeypatch,
):
    from psyche.llm.base import LLMStreamEvent, ProviderCapabilities

    db = _database(tmp_path, monkeypatch)
    config = _config(False)
    config.safety = SimpleNamespace(enabled=False)
    config.privacy = SimpleNamespace(cloud_processing_allowed=False)
    config.llm = SimpleNamespace(temperature=0.0, max_output_tokens=120)
    session_id = db.create_session()
    provider_started = asyncio.Event()

    class BlockingProvider:
        capabilities = ProviderCapabilities(
            streaming="incremental", structured_output="unsupported",
        )

        async def stream_request(self, request):
            provider_started.set()
            yield LLMStreamEvent(request_id=request.request_id, sequence=0, delta="Synthetic")
            await asyncio.Event().wait()

    orchestrator = ConversationOrchestrator(db, BlockingProvider(), config)

    async def cancel_stream():
        async def consume():
            async for _delta in orchestrator.stream_response_turn(
                session_id, "Synthetic content retained only as the persisted user message.",
            ):
                pass

        task = asyncio.create_task(consume())
        await asyncio.wait_for(provider_started.wait(), timeout=15)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=15)

    asyncio.run(cancel_stream())
    assert orchestrator.last_user_text is None
    assert orchestrator.last_request_messages == []
    assert orchestrator._extraction._pending_extraction_turns == {}
    assert orchestrator._extraction._extraction_ready_sessions == set()
    assert len(db.get_message_records(session_id)) == 1
    db.close()



def test_shared_orchestrator_serializes_concurrent_cross_session_turns(tmp_path, monkeypatch):
    db = _database(tmp_path, monkeypatch)
    config = _config(False)
    config.safety = SimpleNamespace(enabled=False)
    config.privacy = SimpleNamespace(cloud_processing_allowed=False)
    config.llm = SimpleNamespace(temperature=0.0, max_output_tokens=120)
    first_session = db.create_session()
    second_session = db.create_session()

    class ControlledProvider:
        def __init__(self):
            self.started = asyncio.Event()
            self.release = asyncio.Event()
            self.active = 0
            self.max_active = 0
            self.payloads = []

        async def generate(self, messages, _temperature, _max_output_tokens):
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            self.payloads.append("\n".join(message.content for message in messages))
            self.started.set()
            if len(self.payloads) == 1:
                await asyncio.wait_for(self.release.wait(), timeout=15)
            self.active -= 1
            return "Controlled concurrent-session reply."

    provider = ControlledProvider()
    orchestrator = ConversationOrchestrator(db, provider, config)

    async def run_concurrent_turns():
        first = asyncio.create_task(orchestrator.process_turn(
            first_session, "Synthetic first-session message.",
        ))
        await asyncio.wait_for(provider.started.wait(), timeout=15)
        second = asyncio.create_task(orchestrator.process_turn(
            second_session, "Synthetic second-session message.",
        ))
        await asyncio.sleep(0)
        assert len(provider.payloads) == 1
        provider.release.set()
        return await asyncio.wait_for(asyncio.gather(first, second), timeout=15)

    assert asyncio.run(run_concurrent_turns()) == [
        "Controlled concurrent-session reply.", "Controlled concurrent-session reply.",
    ]
    assert provider.max_active == 1
    assert "Synthetic second-session message." not in provider.payloads[0]
    assert "Synthetic first-session message." not in provider.payloads[1]
    db.close()


@pytest.fixture(autouse=True)
def _isolate_legacy_disabled_safety_fixture(monkeypatch):
    # These pre-existing tests isolate downstream, non-safety behavior.
    from tests.safety_fixture import isolate_disabled_safety_for_non_safety_test
    isolate_disabled_safety_for_non_safety_test(monkeypatch)



@pytest.mark.parametrize("external", [False, True])
def test_deleted_prior_message_invalidates_payload_without_deleting_current_turn(tmp_path, monkeypatch, external):
    db = _database(tmp_path, monkeypatch)
    writer = Database(tmp_path) if external else db
    config = _config(False)
    config.safety = SimpleNamespace(enabled=False)
    config.privacy = SimpleNamespace(cloud_processing_allowed=False)
    config.llm = SimpleNamespace(temperature=0.0, max_output_tokens=120)
    session_id = db.create_session("supportive")
    source_id = db.add_message(session_id, "user", "Synthetic retired source marker.")

    class ControlledProvider:
        async def generate(self, _messages, _temperature, _max_output_tokens):
            return "Controlled reply."

    orchestrator = ConversationOrchestrator(db, ControlledProvider(), config)
    asyncio.run(orchestrator.process_turn(session_id, "Synthetic current message."))
    assert "Synthetic retired source marker." in str(
        orchestrator.inspect_last_request_payload(include_content=True, session_id=session_id)
    )
    assert writer.delete_source(source_id, {"session_message"})
    assert orchestrator.inspect_last_request_payload(include_content=True, session_id=session_id)["messages"] == []
    assert orchestrator.last_request_messages == []
    assert any(row["content"] == "Synthetic current message." for row in db.get_message_records(session_id))
    if external:
        writer.close()
    db.close()


@pytest.mark.parametrize("operation", ["forget", "correct"])
def test_memory_mutation_invalidates_cached_prompt_diagnostics(tmp_path, monkeypatch, operation):
    db = _database(tmp_path, monkeypatch)
    config = _config(False)
    config.safety = SimpleNamespace(enabled=False)
    config.privacy = SimpleNamespace(cloud_processing_allowed=False, stored_context_allowed=True)
    config.llm = SimpleNamespace(temperature=0.0, max_output_tokens=120)
    session_id = db.create_session("supportive")
    document_id = db.import_document("synthetic.txt", "Synthetic gardening preference.", "garden-source")
    memory_id = db.add_memory("Synthetic gardening preference.", "preference", document_id,
                              source_type="imported_document", status="approved")

    class ControlledProvider:
        async def generate(self, _messages, _temperature, _max_output_tokens):
            return "Controlled reply."

    orchestrator = ConversationOrchestrator(db, ControlledProvider(), config)
    asyncio.run(orchestrator.process_turn(session_id, "gardening"))
    assert "Synthetic gardening preference." in str(orchestrator.inspect_last_request_payload(include_content=True))
    if operation == "forget":
        assert db.set_memory_status(memory_id, "deleted")
    else:
        assert db.correct_memory(memory_id, "Synthetic revised preference.")
    assert orchestrator.inspect_last_request_payload(include_content=True)["messages"] == []
    db.close()


def test_source_deletion_redacts_historical_active_context_before_value(tmp_path, monkeypatch):
    db = _database(tmp_path, monkeypatch)
    session_id = db.create_session()
    retired = db.add_message(session_id, "user", "Synthetic retired content.")
    replacement = db.add_message(session_id, "user", "Synthetic independent replacement.")
    context_id = db.create_active_context("goal", "Synthetic retired content.", retired)
    unrelated = db.create_active_context("goal", "Independent context.")
    assert db.update_active_context(unrelated, "Independent correction.")
    assert db.update_active_context(context_id, "Synthetic independent replacement.", replacement)
    assert db.delete_source(retired, {"session_message"})
    db.close()
    db = Database(tmp_path)
    items = {item["id"]: item for item in db.list_active_context()}
    assert items[context_id]["content"] == "Synthetic independent replacement."
    assert items[context_id]["sources"][0]["source_id"] == replacement
    events = db.conn.execute(
        "SELECT previous_content, proposed_content FROM active_context_events WHERE context_id=?",
        (context_id,),
    ).fetchall()
    assert events == [(None, "Synthetic independent replacement.")]
    independent_events = db.conn.execute(
        "SELECT previous_content FROM active_context_events WHERE context_id=? AND operation='UPDATE'",
        (unrelated,),
    ).fetchall()
    assert independent_events == [("Independent context.",)]
    db.close()


def test_late_voice_delivery_cannot_overwrite_other_session_extraction_diagnostics(tmp_path, monkeypatch):
    db = _database(tmp_path, monkeypatch)
    config = _config(False)
    config.safety = SimpleNamespace(enabled=False)
    config.privacy = SimpleNamespace(cloud_processing_allowed=False)
    config.llm = SimpleNamespace(temperature=0.0, max_output_tokens=120)
    first, second = db.create_session("supportive"), db.create_session("supportive")
    extracted = []

    def extract(source_id, text):
        extracted.append((source_id, text))
        return "candidate-" + source_id

    monkeypatch.setattr(db, "extract_explicit_user_candidate", extract)

    class ControlledProvider:
        async def generate(self, _messages, _temperature, _max_output_tokens):
            return "Controlled reply."

    orchestrator = ConversationOrchestrator(db, ControlledProvider(), config)
    asyncio.run(orchestrator.respond_turn(first, "Synthetic first voice input."))
    first_source = db.get_message_records(first)[0]["id"]
    asyncio.run(orchestrator.process_turn(second, "Synthetic second text input."))
    second_source = db.get_message_records(second)[0]["id"]
    assert orchestrator.last_memory_candidate_id == "candidate-" + second_source
    assert orchestrator.inspect_last_request_payload(include_content=True, session_id=first)["messages"] == []
    assert "Synthetic second text input." in str(
        orchestrator.inspect_last_request_payload(include_content=True, session_id=second)
    )
    orchestrator.persist_voice_response(first, "Controlled reply.")
    assert extracted == [(second_source, "Synthetic second text input."),
                         (first_source, "Synthetic first voice input.")]
    assert orchestrator.last_memory_candidate_id == "candidate-" + second_source
    assert orchestrator.last_user_text == "Synthetic second text input."
    db.close()
