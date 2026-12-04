import sqlite3
from types import SimpleNamespace


from psyche.storage import database as database_module
from psyche.storage.database import Database


def _database(tmp_path, monkeypatch):
    monkeypatch.setattr(database_module, "sqlcipher_module", lambda: sqlite3)
    monkeypatch.setattr(database_module, "load_or_create_key", lambda _path: b"L" * 32)
    return Database(tmp_path)



class ScriptedEmbeddings:
    provider_id = "scripted-local"
    model_id = "synthetic-v1"

    def embed(self, text):
        return {
            "query about a recurring fear": [1.0, 0.0],
            "A recurring worry that people will leave": [0.98, 0.02],
            "A stale synthetic belief": [1.0, 0.0],
            "A different topic about gardening": [0.0, 1.0],
        }.get(text, [0.0, 1.0])



def _config(enabled):
    return SimpleNamespace(
        context=SimpleNamespace(
            max_recent_messages=10, recent_conversation_tokens=500,
            profile_tokens=0, retrieved_memories_tokens=500,
            active_context_tokens=200, exploration_tokens=500,
            safety_instructions_tokens=1200, methodology_tokens=2000,
        ),
        retrieval=SimpleNamespace(
            weights=None, max_memories=8, semantic_enabled=False,
            lexical_weight=1.0, semantic_weight=0.0,
        ),
        embeddings=None,
        longitudinal=SimpleNamespace(enabled=enabled),
    )
