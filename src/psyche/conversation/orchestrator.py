from collections.abc import AsyncIterator
import asyncio
import uuid

from .context_assembly import (
    ConversationContextMixin,
    _estimate_tokens as _estimate_tokens,
    _fit_blocks as _fit_blocks,
    _fit_lines as _fit_lines,
    _fit_text as _fit_text,
)
from .methodology import (
    DEFAULT_METHOD,
    METADATA_CLOSE,
    METADATA_OPEN,
    SUPPORTED_METHODOLOGIES,
    MethodRecommendation,
    MethodologyStreamFilter,
    default_recommendation,
    recommendation_from_state,
    split_metadata,
    strip_message_id_markers,
)
from .exploration import ExplorationState
from ..memory.durable_extraction import DurableExtractor
from ..memory.extraction_worker import AsyncExtractionWorker
from ..llm.base import (
    LLMMessage, ProviderCapabilities, RequestLimitReport, assess_request_limits,
    build_request, request_provider, stream_provider,
)
from ..llm.observability import workflow_trace
from ..safety import (
    ELEVATED_NOTE,
    assess_safety,
    safety_response_text,
)


_VISIBLE_REPLY_FALLBACK = (
    "I want to make sure I respond helpfully. Could you say a little more about "
    "what you're experiencing?"
)
_RETRY_VISIBLE_TOKEN_BUDGET = 128


class ConversationOrchestrator(ConversationContextMixin):
    def __init__(self, database, provider, config):
        self.db, self.config = database, config
        self._provider_bundle = provider if hasattr(provider, "for_operation") else None
        self.provider = (
            provider.for_operation("conversation")
            if self._provider_bundle is not None else provider
        )
        self.safety_provider = (
            provider.for_operation("safety")
            if self._provider_bundle is not None else provider
        )
        llm_config = getattr(config, "llm", None)
        self._operation_overrides = getattr(llm_config, "operations", {}) or {}
        self.last_request_messages: list[LLMMessage] = []
        self.last_request_limit_report: RequestLimitReport | None = None
        self.last_memory_candidate_id: str | None = None
        self.last_extraction_job_id: str | None = None
        self._extractor: DurableExtractor | None = None
        self._extraction_worker: AsyncExtractionWorker | None = None
        self.last_methodology: MethodRecommendation | None = None
        self.last_exploration: ExplorationState | None = None
        self.last_user_text: str | None = None
        self._current_user_message_id: str | None = None
        self.last_topic_relation: str | None = None
        self.last_exploration_updates: dict[str, list] = {}
        self._retrieved_longitudinal_items: list[dict] = []
        self._retrieved_inactive_longitudinal_items: list[dict] = []
        # Records omitted from the last assembled prompt, with the reason, so
        # context budgeting is observable instead of silently truncated.
        self.last_context_omissions: list[dict] = []
        # Extraction is tied to the user message but deferred until the
        # corresponding assistant response is actually delivered.
        self._pending_extraction_turns: dict[str, tuple[str, str]] = {}
        self._extraction_ready_sessions: set[str] = set()
        self._pending_voice_states: dict[str, tuple[object, str | None]] = {}
        # Turn fields and payload inspection are instance-scoped, so serialize
        # provider workflows across sessions on a shared orchestrator instance.
        self._turn_lock = asyncio.Lock()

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
    async def stream_response_turn(self, session_id: str, user_text: str) -> AsyncIterator[str]:
        """Persist user input and yield response deltas without persisting a reply.

        Voice callers persist the assembled assistant message only after the
        corresponding audio has completed playback.
        """
        async with self._session_turn_lock(session_id):
            try:
                async for delta in self._stream_response_turn_impl(session_id, user_text):
                    yield delta
            except BaseException:
                self._clear_process_local_turn(session_id)
                raise

    async def _stream_response_turn_impl(self, session_id: str, user_text: str) -> AsyncIterator[str]:
        if not self.db.session_exists(session_id):
            raise ValueError("Session not found")
        self.last_memory_candidate_id = None
        self.last_extraction_job_id = None
        self.last_methodology = None
        self.last_exploration = None
        self.last_user_text = user_text
        self.last_topic_relation = None
        self.last_exploration_updates = {}
        self._retrieved_longitudinal_items = []
        self._retrieved_inactive_longitudinal_items = []
        self._current_session_id = session_id
        user_message_id = self.db.add_message(session_id, "user", user_text)
        self._current_user_message_id = str(user_message_id) if user_message_id else None
        self._pending_extraction_turns[session_id] = (user_message_id, user_text)
        self._extraction_ready_sessions.discard(session_id)
        assessment = None
        if self.config.safety.enabled:
            recent = self._recent_messages(session_id)
            assessment = await assess_safety(
                self.safety_provider, user_text, recent_messages=recent,
                timeout=self._operation_value("safety", "request_timeout_seconds"),
                max_output_tokens=self._operation_value("safety", "max_output_tokens"),
                privacy_allowed=getattr(getattr(self.config, "privacy", None), "cloud_processing_allowed", True),
            )
        response = safety_response_text(assessment) if assessment is not None else None
        if response is not None:
            yield response
            return

        methodology = self._methodology_context(session_id)
        if assessment is not None and assessment.routing_category == "elevated_support":
            methodology["auto"] = False
            methodology["method"] = "supportive"
        safety_note = ELEVATED_NOTE if assessment is not None and assessment.routing_category == "elevated_support" else None
        messages = self._conversation_messages(
            session_id, user_text, method_override=methodology["method"],
            needs_clarification=methodology["needs_clarification"],
            auto_selection=methodology["auto"],
            previous_method=methodology["previous_method"],
            previous_objective=methodology["previous_objective"],
            previous_needs_clarification=methodology["previous_needs_clarification"],
            previous_exploration=methodology.get("previous_exploration"),
            current_message_id=user_message_id,
            safety_note=safety_note,
        )
        self.last_request_messages = messages
        max_output_tokens = self._operation_value("conversation", "max_output_tokens")
        self._preflight_provider_request(messages, max_output_tokens)
        if not (
            callable(getattr(self.provider, "stream_request", None))
            or callable(getattr(self.provider, "stream", None))
        ):
            response, selection, visible, succeeded = await self._generate_visible_response(
                messages, self._operation_value("conversation", "temperature"), max_output_tokens, user_text,
            )
            if not self._active_message_exists(session_id, user_message_id):
                self._clear_process_local_turn(session_id)
                raise ValueError("The active user message was deleted during response generation.")
            self._apply_methodology(
                session_id, user_text,
                selection if visible != _VISIBLE_REPLY_FALLBACK else None,
                methodology, persist_exploration=False,
            )
            self._pending_voice_states[session_id] = (self.last_exploration, user_message_id)
            if succeeded:
                self._extraction_ready_sessions.add(session_id)
            if visible:
                yield visible
            return
        stream_filter = MethodologyStreamFilter()
        full_response = ""
        yielded_visible = False
        stream_request = build_request(
            self.provider, messages,
            temperature=self._operation_value("conversation", "temperature"),
            max_output_tokens=max_output_tokens,
            timeout_seconds=self._operation_value("conversation", "request_timeout_seconds"),
            prompt_version="conversation-methodology-current",
        )
        async for event in stream_provider(self.provider, stream_request):
            if not self._active_message_exists(session_id, user_message_id):
                self._clear_process_local_turn(session_id)
                raise ValueError("The active user message was deleted during response generation.")
            delta = event.delta
            if not delta:
                continue
            full_response += delta
            visible_delta = stream_filter.feed(delta)
            if visible_delta:
                yielded_visible = True
                yield visible_delta
        tail = stream_filter.finish()
        if tail:
            yielded_visible = True
            yield tail
        full_response += tail
        selection = stream_filter.selection
        visible = split_metadata(full_response)[1].strip()
        if not visible:
            visible = ""
        response_failed = self._visible_response_failed(
            full_response, visible, self.provider, max_output_tokens,
        )
        succeeded = not response_failed
        if response_failed and not yielded_visible:
            retry_response, retry_selection, retry_visible, succeeded = await self._retry_visible_response(
                messages, self._operation_value("conversation", "temperature"), max_output_tokens, user_text,
            )
            if retry_visible:
                yield retry_visible
                selection = retry_selection if retry_visible != _VISIBLE_REPLY_FALLBACK else None
                visible = retry_visible
                full_response = retry_response if retry_response is not None else full_response
        if not self._active_message_exists(session_id, user_message_id):
            self._clear_process_local_turn(session_id)
            raise ValueError("The active user message was deleted during response generation.")
        self._apply_methodology(
            session_id, user_text,
            selection if visible and visible != _VISIBLE_REPLY_FALLBACK else None,
            methodology, persist_exploration=False,
        )
        self._pending_voice_states[session_id] = (self.last_exploration, user_message_id)
        if succeeded:
            self._extraction_ready_sessions.add(session_id)

    def _complete_delivered_turn(self, session_id: str) -> None:
        pending = self._pending_extraction_turns.pop(session_id, None)
        ready = session_id in self._extraction_ready_sessions
        self._extraction_ready_sessions.discard(session_id)
        if pending is None or not ready:
            return
        message_id, user_text = pending
        self._extract_completed_candidate(message_id, user_text)

    def _discard_pending_extraction(self, session_id: str) -> None:
        self._pending_extraction_turns.pop(session_id, None)
        self._extraction_ready_sessions.discard(session_id)

    def _ensure_pending_source_active(self, session_id: str) -> None:
        pending = self._pending_extraction_turns.get(session_id)
        if pending is not None and not self._active_message_exists(session_id, pending[0]):
            self._clear_process_local_turn(session_id)
            raise ValueError("The active user message was deleted before response persistence.")

    def _async_extraction_enabled(self) -> bool:
        return bool(getattr(getattr(self.config, "extraction", None), "async_enabled", False))

    def _cloud_processing_allowed(self) -> bool:
        return bool(getattr(getattr(self.config, "privacy", None), "cloud_processing_allowed", True))

    def _ensure_extraction_worker(self) -> AsyncExtractionWorker:
        if self._extraction_worker is None:
            self._extractor = DurableExtractor(
                self._operation_provider("extraction"),
                self.db,
                verification_provider=self._operation_provider("verification"),
                verification_config=getattr(self.config, "verification", None),
                cloud_processing_allowed=self._cloud_processing_allowed(),
            )
            extraction_config = getattr(self.config, "extraction", None)
            max_concurrent = getattr(extraction_config, "max_concurrent_jobs", 2)
            self._extraction_worker = AsyncExtractionWorker(
                self._extractor,
                max_concurrent_jobs=max_concurrent,
                cloud_processing_allowed=self._cloud_processing_allowed,
            )
        return self._extraction_worker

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

    async def start_extraction_worker(self) -> None:
        """Resume durable session jobs when an opted-in session starts."""
        if self._async_extraction_enabled() and self._cloud_processing_allowed():
            self._ensure_extraction_worker().start()

    async def close_extraction_worker(self) -> None:
        """Finish scheduled extraction before the session database is closed."""
        if self._extraction_worker is not None:
            await self._extraction_worker.close()

    def _extract_completed_candidate(self, message_id, user_text) -> None:
        if self._async_extraction_enabled():
            if not self._cloud_processing_allowed():
                return
            worker = self._ensure_extraction_worker()
            worker.start()
            job_id = self._extractor.create_job(
                "session_message", message_id, user_text, recover_abandoned=False,
            )
            self.last_extraction_job_id = job_id
            worker.submit(job_id)
            return
        # Explicitly labeled legacy fallback: deterministic candidate matching,
        # not semantic classification. It is bypassed whenever semantic mode is on.
        extract = getattr(self.db, "extract_explicit_user_candidate", None)
        if extract is not None and message_id:
            self.last_memory_candidate_id = extract(message_id, user_text)

    def _session_methodology(self, session_id: str) -> str:
        sessions = self.db.list_sessions() if hasattr(self.db, "list_sessions") else []
        session = next((item for item in sessions if item[0] == session_id), None)
        return session[1] if session else "auto"

    def _previous_methodology(self, session_id: str) -> MethodRecommendation | None:
        get_state = getattr(self.db, "get_methodology_state", None)
        state = get_state(session_id) if get_state is not None else None
        return recommendation_from_state(state)

    def _previous_exploration(self, session_id: str) -> ExplorationState | None:
        get_state = getattr(self.db, "get_exploration_state", None)
        state = get_state(session_id) if get_state is not None else None
        if isinstance(state, dict):
            return ExplorationState.from_value(state)
        if state is not None and hasattr(state, "model_dump"):
            return ExplorationState.from_value(state.model_dump())
        return None

    def _methodology_context(self, session_id: str) -> dict:
        selected = self._session_methodology(session_id)
        previous = self._previous_methodology(session_id)
        if selected in SUPPORTED_METHODOLOGIES:
            return {
                "auto": False,
                "method": selected,
                "needs_clarification": False,
                "previous_method": None,
                "previous_objective": None,
                "previous_needs_clarification": False,
                "previous": previous,
                "previous_exploration": self._previous_exploration(session_id),
            }
        if selected != "auto":
            # Unknown persisted method: keep a safe explicit fallback rather
            # than letting malformed state trigger a new selection path.
            return {
                "auto": False,
                "method": DEFAULT_METHOD,
                "needs_clarification": False,
                "previous_method": None,
                "previous_objective": None,
                "previous_needs_clarification": False,
                "previous": previous,
                "previous_exploration": self._previous_exploration(session_id),
            }
        return {
            "auto": True,
            "method": previous.selected if previous else DEFAULT_METHOD,
            "needs_clarification": previous.needs_clarification if previous else False,
            "previous_method": previous.selected if previous else None,
            "previous_objective": previous.objective if previous else None,
            "previous_needs_clarification": previous.needs_clarification if previous else False,
            "previous": previous,
            "previous_exploration": self._previous_exploration(session_id),
        }

    def _apply_methodology(self, session_id: str, user_text: str,
                           recommendation: MethodRecommendation | None,
                           context: dict, persist_exploration: bool = True) -> None:
        previous_exploration = context.get("previous_exploration")
        self.last_topic_relation = None
        self.last_exploration_updates = {}
        # Sync a selected conversational move from metadata onto exploration.
        def _sync_move(exploration, rec):
            if exploration is None or rec is None:
                return exploration
            move = getattr(rec, "conversational_move", None)
            if move is not None:
                exploration.conversational_move = move
            return exploration
        if not context["auto"]:
            # Explicit methodology overrides are preserved; exploration state may
            # still be updated from validated metadata.
            exploration = None
            if recommendation is not None:
                exploration = getattr(recommendation, "exploration", None)
                if exploration is None:
                    move = getattr(recommendation, "conversational_move", None)
                    if move is not None:
                        from .exploration import ExplorationState
                        exploration = ExplorationState(
                            conversational_move=move,
                            objective=getattr(recommendation, "objective", None),
                            provided_fields={"conversational_move", "objective"},
                        )
                exploration = self._validate_exploration_updates(exploration, previous_exploration)
                self._capture_exploration_updates(exploration)
                exploration = _sync_move(exploration, recommendation)
            if exploration is not None:
                exploration = self._prepare_exploration(exploration, previous_exploration)
                exploration = self._sanitize_exploration(session_id, exploration)
                self.last_exploration = exploration
                if persist_exploration:
                    self._persist_exploration(session_id, exploration)
            else:
                self.last_exploration = previous_exploration
            return
        if recommendation is not None:
            self.last_methodology = recommendation
            exploration = getattr(recommendation, "exploration", None)
            if exploration is None:
                move = getattr(recommendation, "conversational_move", None)
                if move is not None:
                    from .exploration import ExplorationState
                    exploration = ExplorationState(
                        conversational_move=move,
                        objective=getattr(recommendation, "objective", None),
                        provided_fields={"conversational_move", "objective"},
                    )
            exploration = self._validate_exploration_updates(exploration, previous_exploration)
            self._capture_exploration_updates(exploration)
            exploration = _sync_move(exploration, recommendation)
            exploration = self._prepare_exploration(exploration, previous_exploration)
            exploration = self._sanitize_exploration(session_id, exploration) if exploration is not None else None
            self.last_exploration = exploration if exploration is not None else previous_exploration
            self._persist_methodology(session_id, user_text, recommendation, persist_exploration=persist_exploration)
            if exploration is not None and persist_exploration:
                self._persist_exploration(session_id, exploration)
            return
        previous = context.get("previous")
        if previous is not None:
            # Missing or invalid metadata retains the previous valid method/state.
            self.last_methodology = previous
            self.last_exploration = previous_exploration
            return
        fallback = default_recommendation(user_text)
        self.last_methodology = fallback
        self.last_exploration = previous_exploration
        self._persist_methodology(session_id, user_text, fallback, persist_exploration=persist_exploration)

    def _capture_exploration_updates(self, exploration) -> None:
        state = ExplorationState.from_value(exploration)
        if state is None:
            return
        self.last_topic_relation = state.topic_relation
        self.last_exploration_updates = {
            "disclosure_removals": list(state.disclosure_removals),
            "disclosure_corrections": list(state.disclosure_corrections),
            "hypothesis_removals": list(state.hypothesis_removals),
            "disclosure_removal_evidence": list(state.disclosure_removal_evidence),
            "hypothesis_removal_evidence": list(state.hypothesis_removal_evidence),
            "question_updates": list(state.question_updates),
            "item_updates": list(state.item_updates),
        }

    def _validate_exploration_updates(self, value, previous):
        state = ExplorationState.from_value(value)
        if state is None:
            return value
        prior = ExplorationState.from_value(previous)
        current_id = self._current_user_message_id
        if (state.topic_relation is not None
                and (not current_id or state.topic_relation_source_message_id != current_id)):
            state.topic_relation = None
        state.topic_changed = state.topic_relation == "transition"
        known_question_ids = {item["id"] for item in (prior.question_items if prior else [])}
        if prior is not None:
            known_question_ids.update(
                str(uuid.uuid5(uuid.NAMESPACE_URL, f"psyche-question:{prior.topic or ''}:{text}"))
                for text in prior.unresolved_questions
            )
        known_question_ids.update(
            item.get("id") for item in self._retrieved_longitudinal_items
            if item.get("category") in {"unresolved_question", "answered_question"}
        )
        state.question_updates = [
            update for update in state.question_updates
            if current_id and update.get("source_message_id") == current_id
            and update.get("id") in known_question_ids
        ]
        retrieved_ids = {item.get("id") for item in self._retrieved_longitudinal_items}
        retrieved_ids.update(item.get("id") for item in getattr(self, "_retrieved_inactive_longitudinal_items", []))
        state.item_updates = [
            update for update in state.item_updates
            if current_id and update.get("source_message_id") == current_id
            and update.get("id") in retrieved_ids
        ]
        known_sources = set(self._available_message_ids_for_session_state(previous))
        if hasattr(self.db, "list_longitudinal_items"):
            try:
                known_sources.update(
                    source for item in self.db.list_longitudinal_items(include_inactive=True)
                    for source in item.get("source_message_ids", [])
                )
            except Exception:
                pass
        removal_evidence = [
            item for item in state.disclosure_removal_evidence
            if current_id and item["evidence_message_id"] == current_id
            and item["target_source_message_id"] in known_sources
        ]
        state.disclosure_removal_evidence = removal_evidence
        state.disclosure_removals = list(dict.fromkeys(
            item["target_source_message_id"] for item in removal_evidence
        ))
        known_disclosure_sources = {
            str(item.get("source_message_id") or item.get("source_id"))
            for item in (prior.disclosures if prior else []) if isinstance(item, dict)
        }
        if hasattr(self.db, "list_longitudinal_items"):
            known_disclosure_sources.update(
                source for item in self.db.list_longitudinal_items(include_inactive=True)
                if item.get("category") in {"disclosure", "unresolved_concern"}
                for source in item.get("source_message_ids", [])
            )
        state.disclosure_corrections = [
            item for item in state.disclosure_corrections
            if current_id and item.get("source_message_id") == current_id
            and item.get("replaces_message_id") in known_disclosure_sources
        ]
        known_hypotheses = {
            str(item.get("text") or item.get("hypothesis") or item.get("statement"))
            for item in (prior.hypotheses if prior else []) if isinstance(item, dict)
        }
        known_hypotheses.update(
            item.get("content") for item in self._retrieved_longitudinal_items
            if item.get("category") == "hypothesis"
        )
        hypothesis_evidence = [
            item for item in state.hypothesis_removal_evidence
            if current_id and item["evidence_message_id"] == current_id
            and item["statement"] in known_hypotheses
        ]
        state.hypothesis_removal_evidence = hypothesis_evidence
        state.hypothesis_removals = list(dict.fromkeys(
            item["statement"] for item in hypothesis_evidence
        ))
        already_answered = {
            item.get("content") for item in self._retrieved_longitudinal_items
            if item.get("category") == "answered_question"
        }
        state.unresolved_questions = [
            text for text in state.unresolved_questions if text not in already_answered
        ]
        state.question_items = [
            item for item in state.question_items
            if not (item.get("status") == "unresolved" and item.get("text") in already_answered)
        ]
        return state

    def _available_message_ids_for_session_state(self, previous) -> set[str]:
        prior = ExplorationState.from_value(previous)
        ids = set(self._available_message_ids(self._current_session_id) or []) if getattr(
            self, "_current_session_id", None
        ) else set()
        if prior is not None:
            ids.update(
                str(source) for item in prior.disclosures if isinstance(item, dict)
                for source in [item.get("source_message_id") or item.get("source_id")] if source
            )
        return ids

    def _persist_methodology(self, session_id: str, user_text: str,
                              recommendation: MethodRecommendation,
                              persist_exploration: bool = True) -> None:
        set_state = getattr(self.db, "set_methodology_state", None)
        if set_state is not None:
            to_save = recommendation
            if not persist_exploration:
                to_save = recommendation.model_copy(update={
                    "exploration": None, "exploration_state": None,
                    "exploration_record": None,
                })
            set_state(session_id, to_save.objective or user_text, to_save)

    def _prepare_exploration(self, exploration, previous):
        if exploration is None:
            return None
        if isinstance(exploration, ExplorationState):
            exploration = ExplorationState.from_value(exploration)
        else:
            exploration = ExplorationState.from_value(exploration)
        if exploration is None:
            return None
        from .exploration import invalidate_for_topic_change, merge_exploration_state

        previous_state = None
        if isinstance(previous, ExplorationState):
            previous_state = previous
        elif isinstance(previous, dict):
            previous_state = ExplorationState.from_value(previous)
        relation = getattr(exploration, "topic_relation", None)
        # Relation comes from this turn's existing structured response. No text
        # similarity, containment, or additional provider request is used.
        topic_changed = relation == "transition"
        if topic_changed:
            # Preserve applicable boundaries from the prior topic when omitted.
            result = invalidate_for_topic_change(previous_state, exploration, True)
        else:
            # Retain fields omitted by the model's update.
            merged = merge_exploration_state(previous_state, exploration)
            result = merged if merged is not None else exploration
        return result

    def _available_message_ids(self, session_id: str) -> list[str] | None:
        getter = getattr(self.db, "get_message_records", None)
        if not callable(getter):
            return None
        try:
            records = getter(session_id)
        except Exception:
            return None
        if not isinstance(records, list):
            return None
        return [str(record.get("id")) for record in records if record.get("id") is not None]

    def _active_message_exists(self, session_id: str, message_id: str | None) -> bool:
        if message_id is None:
            return True
        available_ids = self._available_message_ids(session_id)
        return available_ids is None or str(message_id) in available_ids

    def _clear_process_local_turn(self, session_id: str) -> None:
        """Drop content-bearing turn state after cancellation or source deletion."""
        self._pending_extraction_turns.pop(session_id, None)
        self._extraction_ready_sessions.discard(session_id)
        self._pending_voice_states.pop(session_id, None)
        if getattr(self, "_current_session_id", None) == session_id:
            self.last_user_text = None
            self.last_request_messages = []
            self.last_exploration = None
            self.last_methodology = None
            self.last_exploration_updates = {}
            self.last_topic_relation = None
            self.last_context_omissions = []
            self.last_request_limit_report = None
            self.last_memory_candidate_id = None
            self.last_extraction_job_id = None
            self._current_user_message_id = None
            self._retrieved_longitudinal_items = []
            self._retrieved_inactive_longitudinal_items = []

    def _recent_messages(self, session_id: str) -> list[dict]:
        if hasattr(self.db, "get_message_records"):
            try:
                records = self.db.get_message_records(session_id)
            except Exception:
                records = None
            if isinstance(records, list):
                return [
                    {"role": record.get("role"), "content": record.get("content")}
                    for record in records
                ]
        if hasattr(self.db, "get_messages"):
            try:
                return [
                    {"role": item.get("role"), "content": item.get("content")}
                    for item in self.db.get_messages(session_id)
                ]
            except Exception:
                return []
        return []

    def _sanitize_exploration(self, session_id: str, exploration):
        if exploration is None:
            return None
        from .exploration import sanitize_exploration_evidence

        available_ids = self._available_message_ids(session_id)
        if available_ids is None:
            return exploration
        return sanitize_exploration_evidence(exploration, available_ids)

    def _persist_exploration(self, session_id: str, exploration, *,
                             source_message_id: str | None = None) -> None:
        if exploration is None:
            return
        exploration = self._sanitize_exploration(session_id, exploration)
        if exploration is None:
            return
        state = exploration
        if hasattr(state, "model_dump"):
            state = state.model_dump()
        set_state = getattr(self.db, "set_exploration_state", None)
        if set_state is not None:
            set_state(session_id, state)
        if self._longitudinal_enabled():
            current_session = getattr(self, "_current_session_id", None)
            if source_message_id is None and current_session in {None, session_id}:
                source_message_id = self._current_user_message_id
            self._persist_longitudinal_items(
                session_id, exploration, source_message_id=source_message_id,
            )

    def _longitudinal_enabled(self) -> bool:
        return bool(getattr(getattr(self.config, "longitudinal", None), "enabled", False))
    def _detect_reopen_intent(self, user_text: str, previous_exploration=None) -> bool:
        """Deterministic, non-psychological reopen-intent signal.

        Semantic similarity to a stored concern is intentionally not enough.
        This only recognizes explicit user requests to revisit/return/resume a
        prior concern, or a prior structured reopening move.
        """
        if previous_exploration is not None:
            move = getattr(previous_exploration, "conversational_move", None)
            if isinstance(previous_exploration, dict):
                move = previous_exploration.get("conversational_move", move)
            if str(move or "").casefold() == "reopening":
                return True
        text = str(user_text or "").casefold()
        explicit_markers = (
            "reopen", "revisit", "return to", "back to", "resume", "continue with",
            "that concern", "previous concern", "earlier concern", "still worried",
            "again about", "returning to",
            "újra", "vissza", "folytat", "korábbi", "ismét",
        )
        return any(marker in text for marker in explicit_markers)


    @staticmethod
    def _longitudinal_id(category: str, content: str, source_ids: list[str], stable_key: str | None = None) -> str:
        identity = stable_key or f"{category}:{content}:{'|'.join(sorted(source_ids))}"
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"psyche-longitudinal-v1:{identity}"))

    def _persist_longitudinal_items(self, session_id: str, value, *,
                                    source_message_id: str | None = None) -> None:
        if not hasattr(self.db, "upsert_longitudinal_item"):
            return
        state = ExplorationState.from_value(value)
        if state is None:
            return
        source_id = source_message_id
        topic = state.topic

        def persist(category, content, epistemic, source_ids, *, uncertainty=None,
                    status="active", stable_key=None, explicit_id=None, answer=None,
                    answer_source_message_ids=None, source_roles=None):
            clean_sources = list(dict.fromkeys(str(item) for item in source_ids if item))
            clean_answer_sources = list(dict.fromkeys(str(item) for item in (answer_source_message_ids or []) if item))
            if not clean_sources and not clean_answer_sources:
                return None
            if not content:
                return None
            if not clean_sources:
                clean_sources = list(clean_answer_sources)
            item_id = explicit_id or self._longitudinal_id(category, content, clean_sources, stable_key)
            self.db.upsert_longitudinal_item(
                item_id=item_id, session_id=session_id, category=category, content=content,
                epistemic_status=epistemic, source_message_ids=clean_sources,
                topic=topic, uncertainty=uncertainty, lifecycle_status=status,
                answer=answer, answer_source_message_ids=clean_answer_sources,
                source_roles=source_roles,
            )
            return item_id

        # Explicit source-linked correction/removal/rejection operations alter
        # lifecycle only; generated-list absence is never treated as an event.
        updates = self.last_exploration_updates
        if source_id:
            for old_source in updates.get("disclosure_removals", []):
                matches = [
                    item for item in self.db.list_longitudinal_items(include_inactive=True)
                    if old_source in item["source_message_ids"]
                    and item["category"] in {"disclosure", "unresolved_concern"}
                ]
                if len(matches) == 1:
                    self.db.set_longitudinal_item_status(matches[0]["id"], "removed", source_id)
            for correction in updates.get("disclosure_corrections", []):
                old_source = correction.get("replaces_message_id")
                matches = [
                    item for item in self.db.list_longitudinal_items(include_inactive=True)
                    if old_source in item["source_message_ids"]
                    and item["category"] in {"disclosure", "unresolved_concern"}
                ]
                if len(matches) == 1:
                    self.db.set_longitudinal_item_status(matches[0]["id"], "superseded", source_id)
            for hypothesis_text in updates.get("hypothesis_removals", []):
                matches = [
                    item for item in self.db.list_longitudinal_items(include_inactive=True)
                    if item["category"] == "hypothesis" and item["content"] == hypothesis_text
                ]
                if len(matches) == 1:
                    self.db.set_longitudinal_item_status(matches[0]["id"], "rejected", source_id)
            retrieved_ids = {item["id"] for item in self._retrieved_longitudinal_items}
            for update in updates.get("item_updates", []):
                if (update.get("id") in retrieved_ids
                        and update.get("source_message_id") == source_id):
                    self.db.set_longitudinal_item_status(
                        update["id"], update["status"], source_id,
                    )

        for item in state.disclosures:
            if not isinstance(item, dict):
                continue
            text = item.get("text") or item.get("content")
            source = item.get("source_message_id") or item.get("source_id")
            persist("disclosure", text, "user_reported", [source] if source else [])
        for item in state.unresolved_concerns:
            if isinstance(item, dict):
                text = item.get("text") or item.get("content")
                source = item.get("source_message_id") or item.get("source_id")
            else:
                text, source = str(item), None
            persist("unresolved_concern", text, "user_reported", [source] if source else [])
        for item in state.hypotheses:
            if not isinstance(item, dict):
                continue
            evidence = item.get("supporting_ids") or item.get("supporting_message_ids") or item.get("evidence_ids") or []
            text = item.get("text") or item.get("hypothesis")
            persist("hypothesis", text, "model_hypothesis", evidence,
                    uncertainty=item.get("uncertainty"),
                    stable_key=f"hypothesis:{text}:{'|'.join(sorted(str(i) for i in evidence))}")
        for item in state.rejected_hypotheses:
            if not isinstance(item, dict):
                continue
            evidence = item.get("supporting_ids") or item.get("supporting_message_ids") or []
            persist("hypothesis", item.get("text"), "model_hypothesis", evidence,
                    uncertainty=item.get("uncertainty"), status="rejected",
                    stable_key=f"hypothesis:{item.get('text')}:{'|'.join(sorted(str(i) for i in evidence))}")
        for item in state.question_items:
            item_sources = [item.get("source_message_id")]
            answer = (item.get("answer") or item.get("answer_text")
                      or item.get("answer_content") or item.get("resolved_answer"))
            answer_sources = []
            for key in ("answer_source_message_ids", "answer_message_ids", "answer_sources",
                        "answer_evidence", "answer_evidence_ids"):
                value = item.get(key)
                if isinstance(value, (list, tuple, set)):
                    answer_sources.extend(str(x) for x in value if x is not None)
                elif isinstance(value, str):
                    answer_sources.append(value)
            for key in ("answer_source_message_id", "answer_message_id", "answer_source_id",
                        "answer_source"):
                value = item.get(key)
                if value is not None:
                    answer_sources.append(str(value))
            answer_sources = list(dict.fromkeys(answer_sources))
            has_answer = bool(answer) or bool(answer_sources)
            category = "answered_question" if (item["status"] == "answered" and has_answer) else "unresolved_question"
            if item["status"] == "answered" and not has_answer:
                answer = None
                answer_sources = []
            persist(category, item["text"], "model_derived", item_sources,
                    explicit_id=item["id"], answer=answer,
                    answer_source_message_ids=answer_sources,
                    source_roles={"question_context"} if item.get("source_message_id") else None)
        for item in state.boundary_items:
            text = item.get("text") or item.get("content")
            source = item.get("source_message_id") or item.get("source_id")
            persist("boundary", text, "user_reported", [source] if source else [])
        for item in state.exercises:
            if isinstance(item, dict):
                text = item.get("text") or item.get("content")
                source = item.get("source_message_id") or item.get("source_id")
            else:
                text, source = str(item), None
            persist("exercise", text, "user_reported", [source] if source else [])
        if source_id and hasattr(self.db, "set_longitudinal_question_status"):
            for update in updates.get("question_updates", []):
                if update.get("source_message_id") == source_id:
                    self.db.set_longitudinal_question_status(
                        update["id"], update["status"], source_id,
                        answer=update.get("answer"),
                        answer_source_message_id=update.get("answer_source_message_id"),
                    )

    def persist_voice_response(self, session_id: str, response: str) -> None:
        self._ensure_pending_source_active(session_id)
        pending_voice = self._pending_voice_states.pop(session_id, None)
        if pending_voice is not None:
            exploration, source_message_id = pending_voice
        else:
            same_turn = getattr(self, "_current_session_id", None) == session_id
            exploration = self.last_exploration if same_turn else None
            source_message_id = self._current_user_message_id if same_turn else None
        response = strip_message_id_markers(response).strip()
        self.db.add_message(session_id, "assistant", response, delivery_status="delivered")
        if exploration is not None:
            self._persist_exploration(
                session_id, exploration, source_message_id=source_message_id,
            )
        if response:
            self._complete_delivered_turn(session_id)
        else:
            self._discard_pending_extraction(session_id)

    def persist_interrupted_voice_response(self, session_id: str, response_prefix: str) -> None:
        """Persist only complete response sentences confirmed as played before barge-in."""
        self.persist_partial_voice_response(session_id, response_prefix, "interrupted")

    def persist_partial_voice_response(self, session_id: str, response_prefix: str,
                                       delivery_status: str = "incomplete") -> None:
        if delivery_status not in {"interrupted", "incomplete"}:
            raise ValueError("Partial voice delivery status must be interrupted or incomplete")
        self._ensure_pending_source_active(session_id)
        pending_voice = self._pending_voice_states.pop(session_id, None)
        if pending_voice is not None:
            exploration, source_message_id = pending_voice
        else:
            same_turn = getattr(self, "_current_session_id", None) == session_id
            exploration = self.last_exploration if same_turn else None
            source_message_id = self._current_user_message_id if same_turn else None
        response_prefix = strip_message_id_markers(response_prefix).strip()
        if response_prefix:
            self.db.add_message(session_id, "assistant", response_prefix, delivery_status=delivery_status)
            if exploration is not None:
                self._persist_exploration(
                    session_id, exploration, source_message_id=source_message_id,
                )
        self._discard_pending_extraction(session_id)

    def _provider_output_exhausted(self, provider, max_output_tokens: int) -> bool:
        usage = getattr(provider, "last_usage", None)
        if usage is not None:
            completion_tokens = None
            for attr in ("completion_tokens", "output_tokens", "completionTokens"):
                value = getattr(usage, attr, None)
                if value is not None:
                    completion_tokens = value
                    break
            if isinstance(usage, dict):
                for key in ("completion_tokens", "output_tokens", "completionTokens"):
                    if key in usage and usage.get(key) is not None:
                        completion_tokens = usage.get(key)
                        break
            try:
                if completion_tokens is not None and int(completion_tokens) >= int(max_output_tokens):
                    return True
            except (TypeError, ValueError):
                pass
        finish_reason = getattr(provider, "last_finish_reason", None)
        if isinstance(finish_reason, str) and finish_reason.lower() in {"length", "max_tokens", "max_output_tokens"}:
            return True
        return False

    def _visible_response_failed(self, response: str, visible: str, provider, max_output_tokens: int) -> bool:
        if not (visible or "").strip():
            return True
        if METADATA_OPEN in (response or "") and METADATA_CLOSE not in (response or ""):
            return True
        if self._provider_output_exhausted(provider, max_output_tokens):
            return True
        return False

    def _retry_messages(self, messages, user_text: str):
        return list(messages) + [
            LLMMessage(
                role="system",
                content=(
                    "Your previous reply did not produce a usable visible response. "
                    "Reply now with 1-3 concise sentences in the user's language. "
                    "Do not include <methodology> metadata or any other machine-readable block."
                ),
            )
        ]

    async def _retry_visible_response(self, messages, temperature, max_output_tokens, user_text) -> tuple[str | None, MethodRecommendation | None, str, bool]:
        retry_tokens = min(max_output_tokens or _RETRY_VISIBLE_TOKEN_BUDGET, _RETRY_VISIBLE_TOKEN_BUDGET)
        if retry_tokens < 1:
            retry_tokens = _RETRY_VISIBLE_TOKEN_BUDGET
        retry_messages = self._retry_messages(messages, user_text)
        self._preflight_provider_request(retry_messages, retry_tokens)
        try:
            request = build_request(
                self.provider, retry_messages, temperature=temperature,
                max_output_tokens=retry_tokens,
                timeout_seconds=self._operation_value("conversation", "request_timeout_seconds"),
                prompt_version="conversation-methodology-current",
            )
            retry_result = await request_provider(self.provider, request)
            retry_response = retry_result.text or ""
        except Exception:
            return None, None, _VISIBLE_REPLY_FALLBACK, False
        retry_selection, retry_visible = split_metadata(retry_response)
        if (retry_visible or "").strip():
            succeeded = not self._visible_response_failed(
                retry_response, retry_visible, self.provider, retry_tokens,
            )
            return retry_response, retry_selection, retry_visible.strip(), succeeded
        return retry_response, None, _VISIBLE_REPLY_FALLBACK, False

    async def _generate_visible_response(self, messages, temperature, max_output_tokens, user_text) -> tuple[str, MethodRecommendation | None, str, bool]:
        self._preflight_provider_request(messages, max_output_tokens)
        request = build_request(
            self.provider, messages, temperature=temperature,
            max_output_tokens=max_output_tokens,
            timeout_seconds=self._operation_value("conversation", "request_timeout_seconds"),
            prompt_version="conversation-methodology-current",
        )
        result = await request_provider(self.provider, request)
        response = result.text or ""
        selection, visible = split_metadata(response)
        visible = (visible or "").strip()
        if not self._visible_response_failed(response, visible, self.provider, max_output_tokens):
            return response, selection, visible, True
        retry_response, retry_selection, retry_visible, succeeded = await self._retry_visible_response(
            messages, temperature, max_output_tokens, user_text,
        )
        if retry_visible and retry_visible != _VISIBLE_REPLY_FALLBACK:
            return retry_response, retry_selection, retry_visible, succeeded
        return response, None, _VISIBLE_REPLY_FALLBACK, False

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

    def inspect_last_request_payload(self, *, include_content: bool = False) -> dict:
        """Return an ephemeral, non-persisting view of the last assembled request.

        Content is omitted by default. Explicit content inspection redacts common
        credential forms; credential redaction is not personal-data anonymization
        and does not redact conversation text. Callers must keep inspected content
        local and avoid logging or transmitting it.
        """
        import re

        current_id = getattr(self, "_current_user_message_id", None)
        current_session = getattr(self, "_current_session_id", None)
        if current_session and current_id and not self._active_message_exists(current_session, current_id):
            self._clear_process_local_turn(current_session)
        messages = []
        for message in self.last_request_messages:
            content = None
            if include_content:
                content = message.content
                content = re.sub(
                    r"(?i)\b(api[_-]?key|authorization|bearer)\b\s*[:=]\s*"
                    r"(?:bearer\s+)?[A-Za-z0-9._~+/-]{8,}",
                    r"\1=[REDACTED]", content,
                )
                content = re.sub(r"\bsk-[A-Za-z0-9_-]{16,}\b", "[REDACTED]", content)
            messages.append({
                "role": message.role,
                "content": content,
                "estimated_tokens": (len(message.content.encode("utf-8")) + 2) // 3 + 4,
            })
        report = self.last_request_limit_report
        return {
            "messages": messages,
            "limit_status": report.status if report else "unknown",
            "estimated_input_tokens": report.estimated_input_tokens if report else None,
            "requested_output_tokens": report.requested_output_tokens if report else None,
            "estimator": report.estimator if report else "utf8_bytes_div_3_approx",
            "persisted": False,
        }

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
        self._retrieved_longitudinal_items = []
        self._retrieved_inactive_longitudinal_items = []
        self._current_session_id = session_id
        user_message_id = self.db.add_message(session_id, "user", user_text)
        self._current_user_message_id = str(user_message_id) if user_message_id else None
        self._pending_extraction_turns[session_id] = (user_message_id, user_text)
        self._extraction_ready_sessions.discard(session_id)
        assessment = None
        if self.config.safety.enabled:
            recent = self._recent_messages(session_id)
            assessment = await assess_safety(
                self.safety_provider, user_text, recent_messages=recent,
                timeout=self._operation_value("safety", "request_timeout_seconds"),
                max_output_tokens=self._operation_value("safety", "max_output_tokens"),
                privacy_allowed=getattr(getattr(self.config, "privacy", None), "cloud_processing_allowed", True),
            )
        response = safety_response_text(assessment) if assessment is not None else None
        if response is None:
            methodology = self._methodology_context(session_id)
            if assessment is not None and assessment.routing_category == "elevated_support":
                methodology["auto"] = False
                methodology["method"] = "supportive"
            safety_note = ELEVATED_NOTE if assessment is not None and assessment.routing_category == "elevated_support" else None
            messages = self._conversation_messages(
                session_id, user_text, method_override=methodology["method"],
                needs_clarification=methodology["needs_clarification"],
                auto_selection=methodology["auto"],
                previous_method=methodology["previous_method"],
                previous_objective=methodology["previous_objective"],
                previous_needs_clarification=methodology["previous_needs_clarification"],
                previous_exploration=methodology.get("previous_exploration"),
                current_message_id=user_message_id,
                safety_note=safety_note,
            )
            self.last_request_messages = messages
            max_output_tokens = self._operation_value("conversation", "max_output_tokens")
            response, selection, visible, succeeded = await self._generate_visible_response(
                messages, self._operation_value("conversation", "temperature"), max_output_tokens, user_text,
            )
            if not self._active_message_exists(session_id, user_message_id):
                self._clear_process_local_turn(session_id)
                raise ValueError("The active user message was deleted during response generation.")
            apply_selection = selection if visible != _VISIBLE_REPLY_FALLBACK else None
            self._apply_methodology(session_id, user_text, apply_selection, methodology)
            response = visible
            if succeeded:
                self._extraction_ready_sessions.add(session_id)
        if not self._active_message_exists(session_id, user_message_id):
            self._clear_process_local_turn(session_id)
            raise ValueError("The active user message was deleted during response generation.")
        if persist_response:
            self.db.add_message(session_id, "assistant", response)
            if response.strip():
                self._complete_delivered_turn(session_id)
            else:
                self._discard_pending_extraction(session_id)
        return response

    async def end_session(self, session_id: str):
        self.db.end_session(session_id)
