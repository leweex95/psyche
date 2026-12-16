"""Coordinate durable and legacy extraction after delivered turns.

This component owns worker/job lifecycle and the delivery-gated extraction queue;
turn generation and voice delivery remain owned by the conversation coordinator.
"""

from collections.abc import Callable

from ..memory.durable_extraction import DurableExtractor
from ..memory.extraction_worker import AsyncExtractionWorker
from ..storage.contracts import ConversationExtractionStore


class ExtractionCoordinator:
    def __init__(self, database: ConversationExtractionStore, config, provider_for_operation: Callable[[str], object]):
        self.db = database
        self.config = config
        self.provider_for_operation = provider_for_operation
        self.last_memory_candidate_id = None
        self.last_extraction_job_id = None
        self._extractor: DurableExtractor | None = None
        self._extraction_worker: AsyncExtractionWorker | None = None
        self._pending_extraction_turns: dict[str, tuple[str, str]] = {}
        self._extraction_ready_sessions: set[str] = set()
        self._latest_session_id: str | None = None

    def begin_turn(self, session_id: str, message_id: str, user_text: str) -> None:
        self._latest_session_id = session_id
        self._pending_extraction_turns[session_id] = (message_id, user_text)
        self._extraction_ready_sessions.discard(session_id)

    def mark_response_ready(self, session_id: str) -> None:
        self._extraction_ready_sessions.add(session_id)

    def pending_turn(self, session_id: str):
        return self._pending_extraction_turns.get(session_id)

    def complete_delivered_turn(self, session_id: str) -> None:
        pending = self._pending_extraction_turns.pop(session_id, None)
        ready = session_id in self._extraction_ready_sessions
        self._extraction_ready_sessions.discard(session_id)
        if pending is None or not ready:
            return
        message_id, user_text = pending
        self.extract_completed_candidate(
            message_id, user_text, record_diagnostics=session_id == self._latest_session_id,
        )

    def discard_pending_extraction(self, session_id: str) -> None:
        self._pending_extraction_turns.pop(session_id, None)
        self._extraction_ready_sessions.discard(session_id)

    def async_extraction_enabled(self) -> bool:
        return bool(getattr(getattr(self.config, "extraction", None), "async_enabled", False))

    def cloud_processing_allowed(self) -> bool:
        return bool(getattr(getattr(self.config, "privacy", None), "cloud_processing_allowed", True))

    def ensure_extraction_worker(self) -> AsyncExtractionWorker:
        if self._extraction_worker is None:
            self._extractor = DurableExtractor(
                self._operation_provider("extraction"),
                self.db,
                verification_provider=self._operation_provider("verification"),
                verification_config=getattr(self.config, "verification", None),
                cloud_processing_allowed=self.cloud_processing_allowed(),
            )
            extraction_config = getattr(self.config, "extraction", None)
            max_concurrent = getattr(extraction_config, "max_concurrent_jobs", 2)
            self._extraction_worker = AsyncExtractionWorker(
                self._extractor,
                max_concurrent_jobs=max_concurrent,
                cloud_processing_allowed=self.cloud_processing_allowed,
            )
        return self._extraction_worker

    def _operation_provider(self, operation: str):
        return self.provider_for_operation(operation)

    async def start_extraction_worker(self) -> None:
        """Resume durable session jobs when an opted-in session starts."""
        if self.async_extraction_enabled() and self.cloud_processing_allowed():
            self.ensure_extraction_worker().start()

    async def close_extraction_worker(self) -> None:
        """Finish scheduled extraction before the session database is closed."""
        if self._extraction_worker is not None:
            await self._extraction_worker.close()

    def extract_completed_candidate(self, message_id, user_text, *, record_diagnostics=True) -> None:
        if self.async_extraction_enabled():
            if not self.cloud_processing_allowed():
                return
            worker = self.ensure_extraction_worker()
            worker.start()
            job_id = self._extractor.create_job(
                "session_message", message_id, user_text, recover_abandoned=False,
            )
            if record_diagnostics:
                self.last_extraction_job_id = job_id
            worker.submit(job_id)
            return
        # Explicitly labeled legacy fallback: deterministic candidate matching,
        # not semantic classification. It is bypassed whenever semantic mode is on.
        extract = getattr(self.db, "extract_explicit_user_candidate", None)
        if extract is not None and message_id:
            candidate_id = extract(message_id, user_text)
            if record_diagnostics:
                self.last_memory_candidate_id = candidate_id
