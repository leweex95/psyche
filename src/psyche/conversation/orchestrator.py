from collections.abc import AsyncIterator
import asyncio
from typing import Protocol

from .context_assembly import (
    ContextAssembler,
    _estimate_tokens as _estimate_tokens,
    _fit_blocks as _fit_blocks,
    _fit_lines as _fit_lines,
    _fit_text as _fit_text,
)
from .methodology import MethodRecommendation
from .exploration_state import ExplorationState
from .exploration_lifecycle import ExplorationLifecycle
from .response_generation import ResponseGeneration, _VISIBLE_REPLY_FALLBACK
from .extraction_coordinator import ExtractionCoordinator
from .turn_persistence import TurnPersistence
from ..llm.base import (
    LLMMessage, ProviderCapabilities, RequestLimitReport, assess_request_limits,
)
from ..llm.observability import workflow_trace
from ..storage.contracts import ContextStore, ConversationExtractionStore, ExplorationStore, MessageWriter
from .safety_routing import SafetyRouting


class ConversationStore(ContextStore, ExplorationStore, MessageWriter, ConversationExtractionStore, Protocol):
    """Storage required to wire a conversation and its delivery lifecycle."""

    def create_session(self, methodology: str = "auto", modality: str = "text") -> str: ...
    def session_exists(self, session_id: str) -> bool: ...
    def end_session(self, session_id: str) -> None: ...


class ConversationOrchestrator:
    def __init__(self, database: ConversationStore, provider, config):
        self.db, self.config = database, config
        self._context = ContextAssembler(database, config)
        self._exploration_lifecycle = ExplorationLifecycle(database, config)
        self._provider_bundle = provider if hasattr(provider, "for_operation") else None
        self.provider = (
            provider.for_operation("conversation")
            if self._provider_bundle is not None else provider
        )
        self.safety_provider = (
            provider.for_operation("safety")
            if self._provider_bundle is not None else provider
        )
        self._response_generation = ResponseGeneration(
            self.provider, lambda: self._operation_value("conversation", "request_timeout_seconds"),
            self._preflight_provider_request,
        )
        self._safety_routing = SafetyRouting()
        self._extraction = ExtractionCoordinator(database, config, self._operation_provider)
        self._turn_persistence = TurnPersistence(
            database,
            ensure_pending_source_active=self._ensure_pending_source_active,
            persist_exploration=self._exploration_lifecycle.persist_exploration,
            complete_delivered_turn=self._extraction.complete_delivered_turn,
            discard_pending_extraction=self._extraction.discard_pending_extraction,
        )
        llm_config = getattr(config, "llm", None)
        self._operation_overrides = getattr(llm_config, "operations", {}) or {}
        self.last_request_messages: list[LLMMessage] = []
        self.last_request_limit_report: RequestLimitReport | None = None
        self._last_request_context_revision: tuple[int, int] | None = None
        self.last_memory_candidate_id: str | None = None
        self.last_extraction_job_id: str | None = None
        self.last_methodology: MethodRecommendation | None = None
        self.last_exploration: ExplorationState | None = None
        self.last_user_text: str | None = None
        self.last_topic_relation: str | None = None
        self.last_exploration_updates: dict[str, list] = {}
        # Records omitted from the last assembled prompt, with the reason, so
        # context budgeting is observable instead of silently truncated.
        self.last_context_omissions: list[dict] = []
        # Extraction is tied to the user message but deferred until the
        # corresponding assistant response is actually delivered.
        # Turn fields and payload inspection are instance-scoped, so serialize
        # provider workflows across sessions on a shared orchestrator instance.
        self._turn_lock = asyncio.Lock()
        # Content-free receipt survives cancellation and diagnostic cleanup.
        # A newer turn supersedes the older session receipt.
        self._voice_delivery_receipts: dict[str, tuple[str | None, str | None, bool]] = {}

    supports_voice_delivery_identity = True

    @property
    def last_memory_candidate_id(self):
        return self._extraction.last_memory_candidate_id

    @last_memory_candidate_id.setter
    def last_memory_candidate_id(self, value):
        self._extraction.last_memory_candidate_id = value

    @property
    def last_extraction_job_id(self):
        return self._extraction.last_extraction_job_id

    @last_extraction_job_id.setter
    def last_extraction_job_id(self, value):
        self._extraction.last_extraction_job_id = value

    @property
    def last_methodology(self):
        return self._exploration_lifecycle.last_methodology

    @last_methodology.setter
    def last_methodology(self, value):
        self._exploration_lifecycle.last_methodology = value

    @property
    def last_exploration(self):
        return self._exploration_lifecycle.last_exploration

    @last_exploration.setter
    def last_exploration(self, value):
        self._exploration_lifecycle.last_exploration = value

    @property
    def last_topic_relation(self):
        return self._exploration_lifecycle.last_topic_relation

    @last_topic_relation.setter
    def last_topic_relation(self, value):
        self._exploration_lifecycle.last_topic_relation = value

    @property
    def last_exploration_updates(self):
        return self._exploration_lifecycle.last_exploration_updates

    @last_exploration_updates.setter
    def last_exploration_updates(self, value):
        self._exploration_lifecycle.last_exploration_updates = value

    def _session_turn_lock(self, _session_id: str) -> asyncio.Lock:
        return self._turn_lock

    async def start_session(self, methodology="auto", modality="text"):
        return self.db.create_session(methodology, modality)

    @workflow_trace
    async def process_turn(self, session_id: str, user_text: str) -> str:
        return await self._process_turn(session_id, user_text, persist_response=True)

    @workflow_trace
    async def respond_turn(self, session_id: str, user_text: str) -> str:
        """Persist user input and generate a response without marking it delivered."""
        return await self._process_turn(session_id, user_text, persist_response=False)

    @workflow_trace
    async def stream_response_turn(self, session_id: str, user_text: str, *,
                                   delivery_id: str | None = None) -> AsyncIterator[str]:
        """Persist user input and yield response deltas without persisting a reply.

        Voice callers persist the assembled assistant message only after the
        corresponding audio has completed playback.
        """
        async with self._session_turn_lock(session_id):
            try:
                async for delta in self._stream_response_turn_impl(session_id, user_text, delivery_id=delivery_id):
                    yield delta
            except BaseException:
                self._clear_process_local_turn(session_id)
                raise

    async def _stream_response_turn_impl(self, session_id: str, user_text: str, *,
                                         delivery_id: str | None = None) -> AsyncIterator[str]:
        if not self.db.session_exists(session_id):
            raise ValueError("Session not found")
        self.last_memory_candidate_id = None
        self.last_extraction_job_id = None
        self.last_methodology = None
        self.last_exploration = None
        self.last_user_text = user_text
        self.last_topic_relation = None
        self.last_exploration_updates = {}
        self.last_request_messages = []
        self.last_request_limit_report = None
        self._last_request_context_revision = None
        self.last_context_omissions = []
        self._exploration_lifecycle.begin_turn(session_id)
        user_message_id = self.db.add_message(session_id, "user", user_text)
        self._voice_delivery_receipts[session_id] = (delivery_id, user_message_id, False)
        self._exploration_lifecycle.record_user_message(user_message_id)
        self._extraction.begin_turn(session_id, user_message_id, user_text)
        safety_enabled = bool(getattr(getattr(self.config, "safety", None), "enabled", False))
        safety = await self._safety_routing.evaluate(
            self.safety_provider,
            enabled=safety_enabled,
            user_text=user_text,
            recent_messages=SafetyRouting.recent_messages(self.db, session_id) if safety_enabled else [],
            timeout=self._operation_value("safety", "request_timeout_seconds"),
            max_output_tokens=self._operation_value("safety", "max_output_tokens"),
            privacy_allowed=getattr(
                getattr(self.config, "privacy", None), "cloud_processing_allowed", True,
            ),
        )
        if not self._exploration_lifecycle.active_message_exists(session_id, user_message_id):
            self._clear_process_local_turn(session_id)
            raise ValueError("The active user message was deleted during safety assessment.")
        response = safety.response
        if response is not None:
            yield response
            return

        methodology = self._exploration_lifecycle.methodology_context(session_id)
        if safety.methodology_override is not None:
            methodology["auto"] = False
            methodology["method"] = safety.methodology_override
        messages = self._conversation_messages(
            session_id, user_text, method_override=methodology["method"],
            needs_clarification=methodology["needs_clarification"],
            auto_selection=methodology["auto"],
            previous_method=methodology["previous_method"],
            previous_objective=methodology["previous_objective"],
            previous_needs_clarification=methodology["previous_needs_clarification"],
            previous_exploration=methodology.get("previous_exploration"),
            current_message_id=user_message_id,
            safety_note=safety.safety_note,
        )
        self.last_request_messages = messages
        max_output_tokens = self._operation_value("conversation", "max_output_tokens")
        self._preflight_provider_request(messages, max_output_tokens)
        if not (
            callable(getattr(self.provider, "stream_request", None))
            or callable(getattr(self.provider, "stream", None))
        ):
            response, selection, visible, succeeded = await self._response_generation.generate_visible_response(
                messages, self._operation_value("conversation", "temperature"), max_output_tokens, user_text,
            )
            if not self._exploration_lifecycle.active_message_exists(session_id, user_message_id):
                self._clear_process_local_turn(session_id)
                raise ValueError("The active user message was deleted during response generation.")
            self._exploration_lifecycle.apply_methodology(
                session_id, user_text,
                selection if visible != _VISIBLE_REPLY_FALLBACK else None,
                methodology, persist_exploration=False,
            )
            self._turn_persistence.remember_voice_state(session_id, self.last_exploration, user_message_id)
            if succeeded:
                self._extraction.mark_response_ready(session_id)
            if visible:
                yield visible
            return
        generation_result = None
        try:
            async for event in self._response_generation.stream_response(
                messages,
                self._operation_value("conversation", "temperature"),
                max_output_tokens,
                user_text,
                source_is_active=lambda: self._exploration_lifecycle.active_message_exists(session_id, user_message_id),
            ):
                if isinstance(event, str):
                    yield event
                else:
                    generation_result = event
        except ValueError as exc:
            if "deleted during response generation" in str(exc):
                self._clear_process_local_turn(session_id)
            raise
        if not self._exploration_lifecycle.active_message_exists(session_id, user_message_id):
            self._clear_process_local_turn(session_id)
            raise ValueError("The active user message was deleted during response generation.")
        self._exploration_lifecycle.apply_methodology(
            session_id, user_text,
            generation_result.selection
            if generation_result.visible and generation_result.visible != _VISIBLE_REPLY_FALLBACK else None,
            methodology, persist_exploration=False,
        )
        self._turn_persistence.remember_voice_state(session_id, self.last_exploration, user_message_id)
        if generation_result.succeeded:
            self._extraction.mark_response_ready(session_id)

    async def start_extraction_worker(self) -> None:
        return await self._extraction.start_extraction_worker()

    async def close_extraction_worker(self) -> None:
        return await self._extraction.close_extraction_worker()

    def _ensure_pending_source_active(self, session_id: str) -> None:
        pending = self._extraction.pending_turn(session_id)
        receipt = self._voice_delivery_receipts.get(session_id)
        source_id = pending[0] if pending is not None else (receipt[1] if receipt else None)
        if source_id is not None:
            getter = getattr(self.db, "get_message_records", None)
            if callable(getter):
                try:
                    records = getter(session_id)
                    active = isinstance(records, list) and any(
                        isinstance(record, dict) and record.get("id") == source_id
                        for record in records
                    )
                except Exception:
                    active = False
            else:
                active = self._exploration_lifecycle.active_message_exists(session_id, source_id)
            if not active:
                self._clear_process_local_turn(session_id)
                raise ValueError("The active user message was deleted before response persistence or could not be verified.")

    def _accept_voice_delivery(self, session_id: str, delivery_id: str | None) -> bool:
        receipt = self._voice_delivery_receipts.get(session_id)
        if receipt is None:
            if delivery_id is not None:
                raise ValueError("Unknown or superseded voice delivery.")
            return True  # Compatibility for callers without a generated turn.
        expected_id, _, consumed = receipt
        if expected_id != delivery_id:
            raise ValueError("Unknown or superseded voice delivery.")
        return not consumed

    def _consume_voice_delivery(self, session_id: str) -> None:
        delivery_id, source_id, _ = self._voice_delivery_receipts.get(session_id, (None, None, False))
        self._voice_delivery_receipts[session_id] = (delivery_id, source_id, True)

    def _operation_provider(self, operation: str):
        if self._provider_bundle is None:
            return self.provider
        return self._provider_bundle.for_operation(operation)

    def _operation_value(self, operation: str, key: str):
        override = self._operation_overrides.get(operation)
        value = getattr(override, key, None) if override is not None else None
        if value is not None:
            return value
        llm_config = getattr(self.config, "llm", None)
        defaults = {
            "temperature": 0.5,
            "max_output_tokens": 512,
            "max_context_tokens": None,
            "request_timeout_seconds": 30.0,
        }
        return getattr(llm_config, key, defaults[key])

    def export_provider_traces(self) -> dict:
        """Return an ephemeral, content-free provider trace snapshot."""
        if self._provider_bundle is None:
            return {"schema_version": 1, "records": []}
        return self._provider_bundle.export_traces()

    async def close_provider_clients(self) -> None:
        """Release async provider clients at session shutdown."""
        close = getattr(self._provider_bundle, "aclose", None)
        if close is not None:
            await close()

    def _conversation_messages(self, session_id: str, user_text: str, **options) -> list[LLMMessage]:
        revision = getattr(self.db, "context_privacy_revision", None)
        self._last_request_context_revision = revision() if callable(revision) else None
        context = self._context.assemble(session_id, user_text, **options)
        self.last_context_omissions = context.omissions
        self._exploration_lifecycle.record_retrieved_items(
            context.longitudinal_items, context.inactive_longitudinal_items,
        )
        return context.messages

    def _clear_process_local_turn(self, session_id: str) -> None:
        """Drop content-bearing turn state after cancellation or source deletion."""
        self._extraction.discard_pending_extraction(session_id)
        self._turn_persistence.discard_voice_state(session_id)
        if self._exploration_lifecycle.clear_turn_sources(session_id):
            self.last_user_text = None
            self.last_request_messages = []
            self.last_exploration = None
            self.last_methodology = None
            self.last_exploration_updates = {}
            self.last_topic_relation = None
            self.last_context_omissions = []
            self.last_request_limit_report = None
            self._last_request_context_revision = None
            self.last_memory_candidate_id = None
            self.last_extraction_job_id = None

    def persist_voice_response(self, session_id: str, response: str, *,
                               delivery_id: str | None = None) -> None:
        if not self._accept_voice_delivery(session_id, delivery_id):
            return
        exploration, source_message_id = self._exploration_lifecycle.voice_state(session_id)
        self._turn_persistence.persist_voice_response(
            session_id, response, fallback_exploration=exploration,
            fallback_source_message_id=source_message_id,
        )
        self._consume_voice_delivery(session_id)

    def persist_interrupted_voice_response(self, session_id: str, response_prefix: str, *,
                                           delivery_id: str | None = None) -> None:
        self.persist_partial_voice_response(session_id, response_prefix, "interrupted",
                                           delivery_id=delivery_id)

    def persist_partial_voice_response(self, session_id: str, response_prefix: str,
                                       delivery_status: str = "incomplete", *,
                                       delivery_id: str | None = None) -> None:
        if not self._accept_voice_delivery(session_id, delivery_id):
            return
        exploration, source_message_id = self._exploration_lifecycle.voice_state(session_id)
        self._turn_persistence.persist_partial_voice_response(
            session_id, response_prefix, delivery_status,
            fallback_exploration=exploration,
            fallback_source_message_id=source_message_id,
        )
        self._consume_voice_delivery(session_id)

    def _preflight_provider_request(self, messages, output_tokens: int) -> RequestLimitReport:
        capabilities = getattr(self.provider, "capabilities", None)
        if not isinstance(capabilities, ProviderCapabilities):
            capabilities = None
        configured_limit = self._operation_value("conversation", "max_context_tokens")
        report = assess_request_limits(
            messages, output_tokens, configured_limit, capabilities,
        )
        self.last_request_limit_report = report
        return report

    def inspect_last_request_payload(
        self, *, include_content: bool = False, session_id: str | None = None,
    ) -> dict:
        """Return ephemeral diagnostics, optionally bound to an explicit session."""
        deleted_session = self._exploration_lifecycle.deleted_turn_session()
        if deleted_session is not None:
            self._clear_process_local_turn(deleted_session)
        if self._last_request_context_revision is not None:
            try:
                unchanged = self.db.context_privacy_revision() == self._last_request_context_revision
            except Exception:
                unchanged = False
            if not unchanged:
                # The current message may still exist while history, an approved
                # memory or other included context has been deleted or corrected.
                # Drop the old snapshot, not another session's pending delivery.
                self.last_request_messages = []
                self.last_request_limit_report = None
                self.last_context_omissions = []
                self._last_request_context_revision = None
        if session_id is not None and not self._exploration_lifecycle.owns_turn(session_id):
            return self._response_generation.inspect_last_request_payload(
                [], None, include_content=False,
            )
        return self._response_generation.inspect_last_request_payload(
            self.last_request_messages, self.last_request_limit_report, include_content=include_content,
        )

    @workflow_trace
    async def _process_turn(self, session_id: str, user_text: str, persist_response: bool) -> str:
        async with self._session_turn_lock(session_id):
            try:
                return await self._process_turn_impl(session_id, user_text, persist_response)
            except BaseException:
                self._clear_process_local_turn(session_id)
                raise

    async def _process_turn_impl(self, session_id: str, user_text: str, persist_response: bool) -> str:
        if not self.db.session_exists(session_id):
            raise ValueError("Session not found")
        self.last_memory_candidate_id = None
        self.last_extraction_job_id = None
        self.last_methodology = None
        self.last_exploration = None
        self.last_user_text = user_text
        self.last_topic_relation = None
        self.last_exploration_updates = {}
        self.last_request_messages = []
        self.last_request_limit_report = None
        self._last_request_context_revision = None
        self.last_context_omissions = []
        self._exploration_lifecycle.begin_turn(session_id)
        user_message_id = self.db.add_message(session_id, "user", user_text)
        self._voice_delivery_receipts[session_id] = (None, user_message_id, persist_response)
        self._exploration_lifecycle.record_user_message(user_message_id)
        self._extraction.begin_turn(session_id, user_message_id, user_text)
        safety_enabled = bool(getattr(getattr(self.config, "safety", None), "enabled", False))
        safety = await self._safety_routing.evaluate(
            self.safety_provider,
            enabled=safety_enabled,
            user_text=user_text,
            recent_messages=SafetyRouting.recent_messages(self.db, session_id) if safety_enabled else [],
            timeout=self._operation_value("safety", "request_timeout_seconds"),
            max_output_tokens=self._operation_value("safety", "max_output_tokens"),
            privacy_allowed=getattr(
                getattr(self.config, "privacy", None), "cloud_processing_allowed", True,
            ),
        )
        if not self._exploration_lifecycle.active_message_exists(session_id, user_message_id):
            self._clear_process_local_turn(session_id)
            raise ValueError("The active user message was deleted during safety assessment.")
        response = safety.response
        if response is None:
            methodology = self._exploration_lifecycle.methodology_context(session_id)
            if safety.methodology_override is not None:
                methodology["auto"] = False
                methodology["method"] = safety.methodology_override
            messages = self._conversation_messages(
                session_id, user_text, method_override=methodology["method"],
                needs_clarification=methodology["needs_clarification"],
                auto_selection=methodology["auto"],
                previous_method=methodology["previous_method"],
                previous_objective=methodology["previous_objective"],
                previous_needs_clarification=methodology["previous_needs_clarification"],
                previous_exploration=methodology.get("previous_exploration"),
                current_message_id=user_message_id,
                safety_note=safety.safety_note,
            )
            self.last_request_messages = messages
            max_output_tokens = self._operation_value("conversation", "max_output_tokens")
            response, selection, visible, succeeded = await self._response_generation.generate_visible_response(
                messages, self._operation_value("conversation", "temperature"), max_output_tokens, user_text,
            )
            if not self._exploration_lifecycle.active_message_exists(session_id, user_message_id):
                self._clear_process_local_turn(session_id)
                raise ValueError("The active user message was deleted during response generation.")
            apply_selection = selection if visible != _VISIBLE_REPLY_FALLBACK else None
            self._exploration_lifecycle.apply_methodology(session_id, user_text, apply_selection, methodology)
            response = visible
            if succeeded:
                self._extraction.mark_response_ready(session_id)
        if not self._exploration_lifecycle.active_message_exists(session_id, user_message_id):
            self._clear_process_local_turn(session_id)
            raise ValueError("The active user message was deleted during response generation.")
        if persist_response:
            self._turn_persistence.persist_text_response(session_id, response)
        return response

    async def end_session(self, session_id: str):
        self.db.end_session(session_id)
