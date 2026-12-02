import os
import sqlite3
from pathlib import Path

import pytest

from psyche.memory.embeddings import FastEmbedLocalProvider, cosine_similarity
from psyche.memory.embeddings import MemoryEmbeddingService
from psyche.storage import database as database_module
from psyche.storage.database import Database


@pytest.mark.skipif(
    os.environ.get("PSYCHE_RUN_LOCAL_EMBEDDING_TESTS") != "1",
    reason="Downloads/runs the local multilingual model only when explicitly enabled",
)
def test_real_local_embeddings_cover_synthetic_memory_lifecycle(tmp_path, monkeypatch):
    cache = Path(os.environ.get("PSYCHE_EMBEDDING_CACHE_DIR", tmp_path / "model-cache"))
    provider = FastEmbedLocalProvider(cache_dir=cache, threads=2)
    english = provider.embed("I feel anxious before work meetings.")
    hungarian = provider.embed("Szorongok a munkahelyi megbeszélések előtt.")
    unrelated = provider.embed("I enjoy baking sourdough bread on weekends.")

    cross_language = cosine_similarity(english, hungarian)
    unrelated_score = cosine_similarity(english, unrelated)
    assert len(english) == 384
    assert cross_language > 0.45
    assert cross_language > unrelated_score + 0.15

    # Use isolated synthetic SQLite storage here: this test establishes actual
    # local model execution and embedding lifecycle, not SQLCipher/DPAPI behavior.
    monkeypatch.setattr(database_module, "sqlcipher_module", lambda: sqlite3)
    monkeypatch.setattr(database_module, "load_or_create_key", lambda _path: b"k" * 32)
    db_path = tmp_path / "data"
    db = Database(db_path)
    source_id = db.import_document(
        "synthetic.md", "Synthetic local embedding lifecycle source.", "local-embedding-source",
    )
    memory_id = db.add_memory(
        "A short walk helps me feel grounded after difficult workdays.",
        "coping_strategy", source_id, status="approved",
    )
    service = MemoryEmbeddingService(db, provider)
    assert service.embed_memory(memory_id)
    initial_embedding = db.get_memory_embedding(memory_id)
    assert initial_embedding is not None
    assert initial_embedding["provider"] == provider.provider_id
    assert initial_embedding["model"] == provider.model_id
    retrieved = db.search_memories(
        "walking restores steadiness after stressful work", embedding_provider=provider,
        semantic=True, generate_missing_embeddings=False, limit=4,
    )
    assert memory_id in {row[0] for row in retrieved}

    corrected_id = db.correct_memory(
        memory_id, "A short walk helps me feel settled after demanding workdays.",
    )
    assert corrected_id
    assert db.get_memory_embedding(memory_id) is None
    assert service.embed_memory(corrected_id)
    corrected_embedding = db.get_memory_embedding(corrected_id)
    assert corrected_embedding is not None
    assert corrected_embedding["vector"]
    db.close()

    db = Database(db_path)
    assert db.get_memory_embedding(corrected_id)["vector"] == pytest.approx(
        corrected_embedding["vector"], abs=1e-6,
    )
    assert db.set_memory_status(corrected_id, "deleted")
    assert db.get_memory_embedding(corrected_id) is None
    assert corrected_id not in {
        row[0] for row in db.search_memories(
            "walking settled demanding workdays", embedding_provider=provider,
            semantic=True, generate_missing_embeddings=False, limit=10,
        )
    }
    db.close()

    db = Database(db_path)
    assert db.get_memory_embedding(corrected_id) is None
    assert db.get_memory(corrected_id)["status"] == "deleted"
    db.close()
