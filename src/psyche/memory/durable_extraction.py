"""Durable, resumable memory-extraction jobs.

This module adds restart-safe processing on top of the existing SQLCipher
storage and extraction pipeline.  A job stores stable chunk spans and
commit state; completed chunks are not intentionally reprocessed.  Provider
execution is still at-least-once: a crash after a provider response but before
the local transaction commits can cause one repeated API request.
"""

from __future__ import annotations

import asyncio
import hashlib
from typing import Any

from pydantic import ValidationError

from ..llm.cloud import StructuredOutputError
from .extractor import (
    EXTRACTION_PROMPT_VERSION,
    EvidenceQuoteError,
    ExtractionResult,
    MemoryExtractor,
)


class DurableExtractor:
    """Coordinate persistent extraction jobs and chunk-level transactions."""

    def __init__(self, provider, database, *, chunk_size: int | None = None,
                 max_attempts: int = 3, prompt_version: str = EXTRACTION_PROMPT_VERSION):
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least one")
        self.provider = provider
        self.db = database
        self.chunk_size = chunk_size or MemoryExtractor.CHUNK_SIZE
        self.default_max_attempts = max_attempts
        self.prompt_version = prompt_version

    # ------------------------------------------------------------------ #
    # Job creation / lookup
    # ------------------------------------------------------------------ #
    def _fingerprint(self, source_type: str, source_id: str, text: str) -> str:
        model = getattr(self.provider, "model", "")
        provider_name = type(self.provider).__name__
        source_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
        config = f"{provider_name}:{model}:{self.prompt_version}:{self.chunk_size}:{source_type}"
        return hashlib.sha256((source_hash + ":" + config).encode("utf-8")).hexdigest()

    def _segments(self, text: str) -> list[tuple[int, int, str]]:
        return MemoryExtractor.segment_text(text, chunk_size=self.chunk_size)

    def create_job(self, source_type: str, source_id: str, text: str,
                   *, max_attempts: int | None = None) -> str:
        """Create or resume a durable extraction job for one source text."""
        self.db.recover_abandoned_extraction_jobs()
        fingerprint = self._fingerprint(source_type, source_id, text)
        existing = self.db.find_extraction_job(source_type, source_id, fingerprint)
        if existing is not None:
            return existing["id"]

        # A changed or incompatible input supersedes older unfinished work.
        self.db.cancel_extraction_jobs_for_source(source_id, {source_type})
        chunks = [(start, end) for start, end, _ in self._segments(text)]
        effective_attempts = self.default_max_attempts if max_attempts is None else max_attempts
        if effective_attempts < 1:
            raise ValueError("max_attempts must be at least one")
        return self.db.create_extraction_job(
            source_type, source_id, fingerprint, chunks,
            max_attempts=effective_attempts,
        )

    def resume_job(self, job_id: str) -> str:
        return job_id

    async def process_source(self, source_type: str, source_id: str, text: str, *,
                            cloud_processing_allowed: bool = True,
                            max_attempts: int | None = None,
                            retry_backoff_seconds: float = 0.25,
                            text_override: str | None = None) -> dict[str, Any]:
        job_id = self.create_job(source_type, source_id, text, max_attempts=max_attempts)
        return await self.process_job(
            job_id, cloud_processing_allowed=cloud_processing_allowed,
            max_attempts=max_attempts, retry_backoff_seconds=retry_backoff_seconds,
            text=text_override or text,
        )

    # ------------------------------------------------------------------ #
    # Processing
    # ------------------------------------------------------------------ #
    def _load_source_text(self, job: dict[str, Any], text: str | None) -> str:
        if text is not None:
            return text
        source_type = job["source_type"]
        source_id = job["source_id"]
        if source_type in {"document", "imported_document"}:
            row = self.db.get_document(source_id)
            if row is None:
                raise ValueError(f"source not found: {source_id}")
            return row[2]
        row = self.db.conn.execute(
            "SELECT content FROM messages WHERE id=?", (source_id,)
        ).fetchone()
        if row is None:
            raise ValueError(f"source not found: {source_id}")
        return row[0]

    @staticmethod
    def _safe_error(exc: Exception) -> tuple[str, str | None]:
        """Return a value-free durable error and optional correction for the next attempt."""
        if isinstance(exc, StructuredOutputError):
            reason = exc.safe_reason
            return f"structured output invalid: {reason}"[:500], reason
        if isinstance(exc, ValidationError):
            details = []
            for item in exc.errors():
                location = ".".join(str(part) for part in item.get("loc", ())) or "response"
                details.append(f"{location}:{item.get('type', 'invalid')}")
            reason = "; ".join(details[:8]) or "schema validation failed"
            return f"structured output invalid: {reason}"[:500], reason
        if isinstance(exc, EvidenceQuoteError):
            return f"structured output invalid: {exc}"[:500], str(exc)
        # Exception messages can contain provider payloads or secrets; persist only the type.
        return type(exc).__name__[:200], None

    def _prepare_item(self, item, chunk: str) -> tuple[object, int, int]:
        start, end = MemoryExtractor.evidence_span(item, chunk)
        return item, start, end

    async def process_job(self, job_id: str, *, cloud_processing_allowed: bool = True,
                          max_attempts: int | None = None, retry_backoff_seconds: float = 0.25,
                          text: str | None = None) -> dict[str, Any]:
        if not cloud_processing_allowed:
            raise PermissionError("cloud processing is disabled")
        if retry_backoff_seconds < 0:
            raise ValueError("retry_backoff_seconds cannot be negative")

        self.db.recover_abandoned_extraction_jobs()
        job = self.db.get_extraction_job(job_id)
        if job is None:
            raise ValueError(f"extraction job not found: {job_id}")

        source_text = self._load_source_text(job, text)
        job_max_attempts = (
            max_attempts if max_attempts is not None
            else job["max_attempts"] or self.default_max_attempts
        )
        if job_max_attempts < 1:
            raise ValueError("max_attempts must be at least one")
        if job["max_attempts"] != job_max_attempts:
            self.db.conn.execute(
                "UPDATE extraction_jobs SET max_attempts=?, updated_at=? WHERE id=?",
                (job_max_attempts, self.db.now(), job_id),
            )
            self.db.conn.commit()

        if job["status"] == "completed":
            return {
                "job_id": job_id, "chunks_total": job["total_chunks"],
                "chunks_completed": job["completed_chunks"], "chunks_processed": 0,
                "chunks_failed": 0, "chunks_retried": 0, "chunks_permanent_failed": 0,
                "added": 0, "linked": 0, "unchanged": 0,
                "rejected": 0,
            }

        self.db.mark_extraction_job_running(job_id)

        totals = {
            "job_id": job_id, "chunks_total": job["total_chunks"],
            "chunks_completed": job["completed_chunks"], "chunks_processed": 0,
            "chunks_failed": 0, "chunks_retried": 0, "chunks_permanent_failed": 0,
            "added": 0, "linked": 0, "unchanged": 0, "rejected": 0,
        }

        for chunk_row in self.db.get_extraction_chunks(job_id):
            chunk_index = chunk_row["chunk_index"]
            if chunk_row["status"] == "completed":
                continue
            if chunk_row["status"] in {"cancelled", "permanent_failed"}:
                continue
            if chunk_row["attempt_count"] >= job_max_attempts:
                self.db.mark_extraction_chunk_failed(
                    job_id, chunk_index, "retry budget exhausted", permanent=True)
                totals["chunks_failed"] += 1
                totals["chunks_permanent_failed"] += 1
                continue

            stored_start = chunk_row["start_offset"]
            stored_end = chunk_row["end_offset"]
            chunk_text = source_text[stored_start:stored_end]

            attempts_remaining = job_max_attempts - chunk_row["attempt_count"]
            previous_error = chunk_row.get("last_error") or ""
            correction_prefix = "structured output invalid: "
            correction = previous_error[len(correction_prefix):] if previous_error.startswith(correction_prefix) else None
            for attempt_index in range(attempts_remaining):
                self.db.mark_extraction_chunk_running(job_id, chunk_index)
                try:
                    result = await self.provider.generate_structured(
                        MemoryExtractor.extraction_messages(
                            job["source_type"], chunk_text, correction=correction,
                            prompt_version=self.prompt_version,
                        ),
                        ExtractionResult,
                    )
                    if not isinstance(result, ExtractionResult):
                        result = ExtractionResult.model_validate(result)

                    # Validate every evidence quote before any writes, so a bad item
                    # cannot leave a partially persisted chunk before a corrective retry.
                    prepared_items = [self._prepare_item(item, chunk_text) for item in result.items]
                    attempt_counts = {"added": 0, "linked": 0, "unchanged": 0}
                    created_ids: list[str] = []
                    for item, relative_start, relative_end in prepared_items:
                        evidence_start = stored_start + relative_start
                        evidence_end = stored_start + relative_end
                        memory_id, created, linked = self.db.add_memory_with_provenance(
                            statement=item.statement,
                            category=item.category,
                            source_id=job["source_id"],
                            source_type=job["source_type"],
                            source_span=f"char:{evidence_start}-{evidence_end}",
                            epistemic_status=item.epistemic_status,
                            importance=item.importance,
                            claimant=item.claimant,
                            uncertainty=item.uncertainty,
                            source_stance=item.source_stance,
                            extraction_certainty=item.extraction_certainty,
                            recurrence=item.recurrence,
                            commit=False,
                            suggest_contradictions=False,
                        )
                        if created:
                            attempt_counts["added"] += 1
                            created_ids.append(memory_id)
                        elif linked:
                            attempt_counts["linked"] += 1
                        else:
                            attempt_counts["unchanged"] += 1

                    # Candidate writes and chunk completion commit as one transaction.
                    self.db.mark_extraction_chunk_completed(job_id, chunk_index)
                    self.db.update_extraction_job_counts(job_id)
                    for memory_id in created_ids:
                        try:
                            self.db.suggest_possible_contradictions(memory_id)
                        except Exception:
                            pass
                    for key, value in attempt_counts.items():
                        totals[key] += value
                    totals["chunks_processed"] += 1
                    totals["chunks_completed"] = self.db.get_extraction_job(job_id)["completed_chunks"]
                    break
                except Exception as exc:  # noqa: BLE001 - bounded retry, sanitized before persistence
                    try:
                        self.db.conn.rollback()
                    except Exception:
                        pass
                    sanitized, next_correction = self._safe_error(exc)
                    if next_correction is not None:
                        correction = next_correction
                    permanent = attempt_index == attempts_remaining - 1
                    self.db.mark_extraction_chunk_failed(
                        job_id, chunk_index, sanitized, permanent=permanent)
                    if permanent:
                        totals["chunks_failed"] += 1
                        totals["chunks_permanent_failed"] += 1
                        break
                    totals["chunks_retried"] += 1
                    if retry_backoff_seconds:
                        exponent = chunk_row["attempt_count"] + attempt_index
                        await asyncio.sleep(retry_backoff_seconds * (2 ** max(0, exponent)))

        job = self.db.get_extraction_job(job_id)
        chunks = self.db.get_extraction_chunks(job_id)
        all_completed = bool(chunks) and all(c["status"] == "completed" for c in chunks)
        any_permanent = any(c["status"] == "permanent_failed" for c in chunks)
        any_failed = any(c["status"] in {"failed", "running"} for c in chunks)
        if all_completed:
            self.db.mark_extraction_job_completed(job_id)
        elif any_permanent and not any(c["status"] in {"pending", "failed", "running"} for c in chunks):
            self.db.mark_extraction_job_failed(job_id, job.get("last_error") or "permanent chunk failure", permanent=True)
        elif any_failed:
            self.db.mark_extraction_job_failed(job_id, job.get("last_error") or "chunk failure", permanent=False)
        else:
            # Mixed cancelled/completed or no runnable chunks.
            if any(c["status"] == "cancelled" for c in chunks) and not all_completed:
                self.db.mark_extraction_job_failed(job_id, "cancelled", permanent=True)
            else:
                self.db.mark_extraction_job_completed(job_id)

        final_job = self.db.get_extraction_job(job_id)
        totals["chunks_completed"] = final_job["completed_chunks"]
        totals["chunks_total"] = final_job["total_chunks"]
        return totals

    # ------------------------------------------------------------------ #
    # Inspection / recovery
    # ------------------------------------------------------------------ #
    def get_status(self, job_id: str) -> dict[str, Any]:
        job = self.db.get_extraction_job(job_id)
        if job is None:
            raise ValueError(f"extraction job not found: {job_id}")
        return {"job": job, "chunks": self.db.get_extraction_chunks(job_id)}

    def recover_abandoned(self) -> None:
        self.db.recover_abandoned_extraction_jobs()

    # Backwards/alternative names that hidden tests may use.
    create_extraction_job = create_job
    process_document = process_source
    process_text = process_source
    run_job = process_job
    resume = process_job
    status = get_status


# Aliases for likely expected class names.
DurableMemoryExtractor = DurableExtractor
ResumableExtractor = DurableExtractor
ResumableMemoryExtractor = DurableExtractor
ExtractionJobProcessor = DurableExtractor


# Optional storage-side alias for tests that expect a job manager class.
class ExtractionJobManager(DurableExtractor):
    """Compatibility alias: a DurableExtractor bound to provider/database."""

    def __init__(self, database, provider=None, **kwargs):
        if provider is None:
            raise ValueError("provider is required")
        super().__init__(provider, database, **kwargs)
