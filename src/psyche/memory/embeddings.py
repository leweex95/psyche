"""Local text embeddings for encrypted memory records.

This module intentionally does not participate in retrieval. It provides a small
provider boundary and a local FastEmbed implementation that callers can opt into.
"""

from __future__ import annotations

from math import isfinite, sqrt
from typing import Protocol, Sequence
from ..storage.contracts import EmbeddingStore


class EmbeddingProvider(Protocol):
    """Provider contract for creating one vector from one memory statement."""

    @property
    def model_id(self) -> str: ...

    @property
    def provider_id(self) -> str: ...

    def embed(self, text: str) -> Sequence[float]: ...


class EmbeddingProviderError(RuntimeError):
    """Raised when local embedding configuration or generation fails."""


class FastEmbedLocalProvider:
    """CPU-capable multilingual sentence-transformer via FastEmbed/ONNX Runtime."""

    DEFAULT_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"

    def __init__(self, model_name: str = DEFAULT_MODEL, cache_dir=None, threads: int | None = None, *, local_model_path=None):
        try:
            from fastembed import TextEmbedding
        except ImportError as exc:
            raise EmbeddingProviderError(
                "Local embeddings require the optional 'embeddings' dependencies; "
                "install psyche-support[embeddings]."
            ) from exc
        self._model_name = model_name
        try:
            self._model = TextEmbedding(
                model_name=model_name,
                cache_dir=str(cache_dir) if cache_dir is not None else None,
                threads=threads,
                cuda=False,
                **({"local_files_only": True, "specific_model_path": str(local_model_path)}
                   if local_model_path is not None else {}),
            )
        except Exception as exc:
            raise EmbeddingProviderError(f"Could not initialize local embedding model {model_name!r}.") from exc

    @property
    def model_id(self) -> str:
        return self._model_name

    @property
    def provider_id(self) -> str:
        return "fastembed"

    def embed(self, text: str) -> list[float]:
        if not text or not text.strip():
            raise ValueError("Embedding input must contain non-whitespace text.")
        # E5 specifically expects the query prefix for symmetric similarity tasks.
        try:
            if self._model_name.casefold().startswith("intfloat/multilingual-e5-"):
                vector = next(self._model.query_embed([f"query: {text.strip()}"]))
            else:
                vector = next(self._model.embed([text.strip()]))
        except Exception as exc:
            raise EmbeddingProviderError("Local embedding generation failed.") from exc
        return normalize(vector)


def normalize(vector: Sequence[float]) -> list[float]:
    values = [float(value) for value in vector]
    if any(not isfinite(value) for value in values):
        raise ValueError("Embedding values must be finite.")
    magnitude = sqrt(sum(value * value for value in values))
    if not values or magnitude == 0:
        raise ValueError("Embedding vector must be non-empty and non-zero.")
    return [value / magnitude for value in values]


def cosine_similarity(first: Sequence[float], second: Sequence[float]) -> float:
    """Return cosine similarity, rejecting incompatible or zero vectors."""
    if len(first) != len(second) or not first:
        raise ValueError("Embedding vectors must have the same non-zero dimension.")
    if any(not isfinite(float(value)) for value in (*first, *second)):
        raise ValueError("Embedding values must be finite.")
    first_norm = sqrt(sum(float(value) ** 2 for value in first))
    second_norm = sqrt(sum(float(value) ** 2 for value in second))
    if first_norm == 0 or second_norm == 0:
        raise ValueError("Cosine similarity is undefined for a zero vector.")
    return sum(float(a) * float(b) for a, b in zip(first, second)) / (first_norm * second_norm)


class MemoryEmbeddingService:
    """Generate and persist vectors for active records using an injected provider."""

    ACTIVE_STATUSES = {"approved"}

    def __init__(self, database: EmbeddingStore, provider: EmbeddingProvider):
        self.database = database
        self.provider = provider

    def embed_memory(self, memory_id: str, force: bool = False) -> bool:
        record = next((row for row in self.database.list_memories() if row[0] == memory_id), None)
        if record is None or record[6] not in self.ACTIVE_STATUSES:
            return False
        previous = self.database.get_memory_embedding(memory_id)
        if (not force and previous is not None
                and previous["provider"] == self.provider.provider_id
                and previous["model"] == self.provider.model_id):
            return False
        vector = self.provider.embed(record[2])
        return self.database.store_memory_embedding(
            memory_id, provider=self.provider.provider_id, model=self.provider.model_id, vector=vector,
        )

    def embed_active_memories(self, force: bool = False) -> tuple[int, int]:
        """Return (generated, unchanged) counts for approved memories only."""
        generated = unchanged = 0
        for record in self.database.list_memories():
            if record[6] not in self.ACTIVE_STATUSES:
                continue
            if self.embed_memory(record[0], force=force):
                generated += 1
            else:
                unchanged += 1
        return generated, unchanged


def embedding_provider_for(config, cache_dir=None) -> EmbeddingProvider:
    """Construct a configured provider; cloud/remote inference is not supported."""
    provider_id = config.provider.casefold()
    if provider_id != "fastembed":
        raise EmbeddingProviderError(
            f"Unsupported embedding provider {config.provider!r}; only local 'fastembed' is available."
        )
    return FastEmbedLocalProvider(
        model_name=config.model,
        cache_dir=cache_dir,
        threads=config.threads,
    )
