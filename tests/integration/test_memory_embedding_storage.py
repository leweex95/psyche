import sys

import pytest

from psyche.memory.embeddings import MemoryEmbeddingService
from psyche.storage.database import Database


class SyntheticEmbeddingProvider:
    provider_id = "synthetic-local"
    model_id = "synthetic-v1"

    def embed(self, text):
        # Deterministic test-only representation; never used as semantic evidence.
        return [float(len(text)), 2.0, 1.0]


@pytest.mark.skipif(sys.platform != "win32", reason="Encrypted storage requires Windows DPAPI")
def test_embeddings_persist_in_encrypted_database_and_invalidate_on_correction_and_deletion(tmp_path):
    db = Database(tmp_path)
    old_id = db.add_memory(
        "Synthetic English memory about coping with work stress.", "coping_behavior",
        "synthetic-source", status="approved",
    )
    service = MemoryEmbeddingService(db, SyntheticEmbeddingProvider())

    assert service.embed_memory(old_id)
    stored = db.get_memory_embedding(old_id)
    assert stored["provider"] == "synthetic-local"
    assert stored["model"] == "synthetic-v1"
    assert len(stored["vector"]) == 3
    db.close()

    # A fresh Database instance reads the same vector from the SQLCipher store.
    db = Database(tmp_path)
    assert db.get_memory_embedding(old_id)["vector"] == pytest.approx(stored["vector"])
    corrected_id = db.correct_memory(old_id, "Synthetic corrected memory about work stress.")
    assert corrected_id
    assert db.get_memory_embedding(old_id) is None

    service = MemoryEmbeddingService(db, SyntheticEmbeddingProvider())
    assert service.embed_memory(corrected_id)
    assert db.get_memory_embedding(corrected_id) is not None
    assert db.set_memory_status(corrected_id, "deleted")
    assert db.get_memory_embedding(corrected_id) is None
    db.close()
