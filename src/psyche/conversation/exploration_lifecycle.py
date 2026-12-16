"""Methodology and exploration state lifecycle for conversation turns.

Owns validated methodology/exploration transitions and source-linked persistence;
turn state is scoped to the orchestrator's serialized generation workflow.
"""

import uuid

from ..storage.contracts import ExplorationStore

from .methodology import (
    DEFAULT_METHOD, SUPPORTED_METHODOLOGIES, MethodRecommendation,
    default_recommendation, recommendation_from_state,
)
from .exploration_state import ExplorationState
from .exploration_transitions import prepare_exploration, sanitize_exploration_evidence


class ExplorationLifecycle:
    def __init__(self, database: ExplorationStore, config):
        self.db = database
        self.config = config
        self.last_methodology = None
        self.last_exploration = None
        self.last_topic_relation = None
        self.last_exploration_updates = {}
        self._current_session_id = None
        self._current_user_message_id = None
        self._retrieved_longitudinal_items = []
        self._retrieved_inactive_longitudinal_items = []

    def begin_turn(self, session_id: str) -> None:
        self.record_retrieved_items([], [])
        self._current_session_id = session_id
        self._current_user_message_id = None

    def owns_turn(self, session_id: str) -> bool:
        return self._current_session_id == session_id

    def record_user_message(self, message_id: str | None) -> None:
        self._current_user_message_id = str(message_id) if message_id else None

    def record_retrieved_items(self, active: list[dict], inactive: list[dict]) -> None:
        self._retrieved_longitudinal_items = active
        self._retrieved_inactive_longitudinal_items = inactive

    def clear_turn_sources(self, session_id: str) -> bool:
        if self._current_session_id != session_id:
            return False
        self.record_user_message(None)
        self.record_retrieved_items([], [])
        return True

    def deleted_turn_session(self) -> str | None:
        session_id = self._current_session_id
        message_id = self._current_user_message_id
        if session_id and message_id and not self.active_message_exists(session_id, message_id):
            return session_id
        return None

    def voice_state(self, session_id: str) -> tuple[ExplorationState | None, str | None]:
        if self._current_session_id != session_id:
            return None, None
        return self.last_exploration, self._current_user_message_id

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

    def methodology_context(self, session_id: str) -> dict:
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

    def apply_methodology(self, session_id: str, user_text: str,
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
                        from .exploration_state import ExplorationState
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
                    self.persist_exploration(session_id, exploration)
            else:
                self.last_exploration = previous_exploration
            return
        if recommendation is not None:
            self.last_methodology = recommendation
            exploration = getattr(recommendation, "exploration", None)
            if exploration is None:
                move = getattr(recommendation, "conversational_move", None)
                if move is not None:
                    from .exploration_state import ExplorationState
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
                self.persist_exploration(session_id, exploration)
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
        return prepare_exploration(exploration, previous)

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

    def active_message_exists(self, session_id: str, message_id: str | None) -> bool:
        if message_id is None:
            return True
        available_ids = self._available_message_ids(session_id)
        return available_ids is None or str(message_id) in available_ids

    def _sanitize_exploration(self, session_id: str, exploration):
        if exploration is None:
            return None
        available_ids = self._available_message_ids(session_id)
        if available_ids is None:
            return exploration
        return sanitize_exploration_evidence(exploration, available_ids)

    def persist_exploration(self, session_id: str, exploration, *,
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
