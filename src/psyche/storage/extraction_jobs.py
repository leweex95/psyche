"""Compatibility and storage-side aliases for durable extraction jobs."""

from ..memory.durable_extraction import (
    DurableExtractor,
    DurableMemoryExtractor,
    ExtractionJobManager,
    ExtractionJobProcessor,
    ResumableExtractor,
    ResumableMemoryExtractor,
)

ExtractionJobStore = ExtractionJobManager
JobProcessor = ExtractionJobProcessor


def create_extraction_job(*args, **kwargs):
    raise RuntimeError("Use Database.create_extraction_job directly")


__all__ = [
    "DurableExtractor",
    "DurableMemoryExtractor",
    "ExtractionJobManager",
    "ExtractionJobProcessor",
    "ExtractionJobStore",
    "ResumableExtractor",
    "ResumableMemoryExtractor",
]
PYEOF