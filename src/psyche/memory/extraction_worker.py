"""Bounded in-process worker for durable conversational extraction jobs.

The worker owns no provider or storage infrastructure. It schedules the existing
``DurableExtractor`` against jobs already persisted in the encrypted database,
so completed turns can resume after a process restart.
"""

from __future__ import annotations

import asyncio
import threading
import weakref
from collections.abc import Callable
from .extraction_ownership import ExtractionOwnership
from ..storage.contracts import ExtractionJobQueue


_OWNERS_LOCK = threading.Lock()
_OWNERS: weakref.WeakValueDictionary[str, "AsyncExtractionWorker"] = weakref.WeakValueDictionary()


class AsyncExtractionWorker:
    """Run durable extraction jobs with bounded concurrency in one event loop."""

    def __init__(self, extractor, *, max_concurrent_jobs: int = 2,
                 cloud_processing_allowed: Callable[[], bool] | None = None):
        if max_concurrent_jobs < 1:
            raise ValueError("max_concurrent_jobs must be at least one")
        self.extractor = extractor
        self.db: ExtractionJobQueue = extractor.db
        self.max_concurrent_jobs = max_concurrent_jobs
        self._cloud_processing_allowed = cloud_processing_allowed or (lambda: True)
        self._semaphore = asyncio.Semaphore(max_concurrent_jobs)
        self._tasks: dict[str, asyncio.Task] = {}
        self._started = False
        self._closed = False
        self._running_jobs = 0
        self._ownership = getattr(extractor, "ownership", None) or ExtractionOwnership(self.db)
        self._ownership_context = None

    def _ownership_key(self) -> str:
        path = getattr(self.db, "path", None)
        if path is not None:
            try:
                return str(path.resolve())
            except AttributeError:
                return str(path)
        return f"database-object:{id(self.db)}"

    def _release_ownership(self) -> None:
        if self._ownership_context is not None:
            context, self._ownership_context = self._ownership_context, None
            context.__exit__(None, None, None)
        key = self._ownership_key()
        with _OWNERS_LOCK:
            if _OWNERS.get(key) is self:
                _OWNERS.pop(key, None)

    @property
    def active_jobs(self) -> int:
        return self._running_jobs

    def start(self) -> None:
        """Recover abandoned work and submit pending/retryable session jobs."""
        if self._closed:
            raise RuntimeError("an extraction worker cannot be restarted after close")
        if not self._started:
            key = self._ownership_key()
            with _OWNERS_LOCK:
                owner = _OWNERS.get(key)
                if owner is not None and owner is not self:
                    raise RuntimeError(
                        "only one extraction worker may own a database in this process"
                    )
                _OWNERS[key] = self
            try:
                context = self._ownership.hold()
                context.__enter__()
                self._ownership_context = context
                self.extractor.recover_abandoned()
                self._started = True
            except BaseException:
                self._release_ownership()
                raise
        for status in ("pending", "failed"):
            for job in self.db.list_extraction_jobs(status):
                if job.get("source_type") == "session_message":
                    self.submit(job["id"])

    def submit(self, job_id: str) -> None:
        """Submit one job idempotently; durable enqueue remains the caller's job."""
        if self._closed or not self._started:
            raise RuntimeError("Extraction worker is not active")
        current = self._tasks.get(job_id)
        if current is not None and not current.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            # The durable pending row is sufficient for restart/resume when no
            # session event loop is active.
            return
        task = loop.create_task(self._run(job_id))
        self._tasks[job_id] = task
        task.add_done_callback(lambda completed: self._forget(job_id, completed))

    def _forget(self, job_id: str, task: asyncio.Task) -> None:
        if self._tasks.get(job_id) is task:
            self._tasks.pop(job_id, None)

    async def _run(self, job_id: str) -> None:
        async with self._semaphore:
            if not self._cloud_processing_allowed():
                return
            job = self.db.get_extraction_job(job_id)
            if job is None or job.get("status") not in {"pending", "failed", "running"}:
                return
            if job.get("source_type") != "session_message":
                return
            if not self.extractor.source_exists(job):
                self.db.cancel_extraction_jobs_for_source(job["source_id"], {"session_message"})
                return
            self._running_jobs += 1
            try:
                await self.extractor.process_job(
                    job_id,
                    cloud_processing_allowed=self._cloud_processing_allowed(),
                    recover_abandoned=False,
                )
            except asyncio.CancelledError:
                raise
            except PermissionError:
                # Privacy may have been disabled after scheduling. Leave the
                # durable job pending rather than misreporting a provider fault.
                return
            except Exception as exc:  # noqa: BLE001 - persist only the safe type
                current = self.db.get_extraction_job(job_id)
                if current is not None and current.get("status") in {"pending", "running", "failed"}:
                    self.db.mark_extraction_job_failed(
                        job_id, type(exc).__name__[:200], permanent=False,
                    )
            finally:
                self._running_jobs -= 1

    async def close(self) -> None:
        """Wait for scheduled jobs without cancelling retry or commit work."""
        self._closed = True
        tasks = [task for task in self._tasks.values() if not task.done()]
        try:
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            if all(task.done() for task in tasks):
                self._release_ownership()
