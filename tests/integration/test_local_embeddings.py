import asyncio
import ctypes
import json
import os
import statistics
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from psyche.memory.embeddings import FastEmbedLocalProvider, cosine_similarity
from psyche.memory.embeddings import MemoryEmbeddingService
from psyche.conversation.orchestrator import ConversationOrchestrator
from psyche.storage.database import Database


@pytest.mark.skipif(
    sys.platform != "win32",
    reason="Encrypted storage requires Windows DPAPI",
)
@pytest.mark.skipif(
    os.environ.get("PSYCHE_RUN_LOCAL_EMBEDDING_TESTS") != "1",
    reason="Runs the local multilingual model only when explicitly enabled",
)
def test_real_local_embeddings_cover_synthetic_sqlcipher_lifecycle(tmp_path):
    configured_cache = os.environ.get("PSYCHE_EMBEDDING_CACHE_DIR")
    cache = Path(configured_cache) if configured_cache else tmp_path / "model-cache"
    provider = FastEmbedLocalProvider(cache_dir=cache, threads=2)
    english = provider.embed("I feel anxious before work meetings.")
    hungarian = provider.embed("Szorongok a munkahelyi megbeszélések előtt.")
    unrelated = provider.embed("I enjoy baking sourdough bread on weekends.")

    cross_language = cosine_similarity(english, hungarian)
    unrelated_score = cosine_similarity(english, unrelated)
    assert len(english) == 384
    assert cross_language > 0.45
    assert cross_language > unrelated_score + 0.15

    # Actual local model vectors are persisted only in an isolated synthetic
    # SQLCipher database; no user database or provider call is involved.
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


def _process_working_set_bytes():
    class ProcessMemoryCounters(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong),
            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    counters = ProcessMemoryCounters()
    counters.cb = ctypes.sizeof(counters)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    psapi.GetProcessMemoryInfo.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(ProcessMemoryCounters), ctypes.c_ulong,
    ]
    psapi.GetProcessMemoryInfo.restype = ctypes.c_int
    if not psapi.GetProcessMemoryInfo(
        kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb,
    ):
        raise OSError("Could not read the current process working set.")
    return int(counters.WorkingSetSize)


def _directory_size(path):
    return sum(file.stat().st_size for file in path.rglob("*") if file.is_file())


@pytest.mark.skipif(
    sys.platform != "win32",
    reason="Encrypted storage and working-set measurements require Windows",
)
@pytest.mark.skipif(
    os.environ.get("PSYCHE_RUN_LOCAL_EMBEDDING_TESTS") != "1",
    reason="Runs the local multilingual model only when explicitly enabled",
)
def test_real_local_embedding_growth_and_payload_benchmark(tmp_path):
    """Measure synthetic SQLCipher growth and actual-model retrieval/payload cost."""
    configured_cache = os.environ.get("PSYCHE_EMBEDDING_CACHE_DIR")
    cache = Path(configured_cache) if configured_cache else tmp_path / "model-cache"
    provider = FastEmbedLocalProvider(cache_dir=cache, threads=2)
    data_dir = tmp_path / "data"
    db = Database(data_dir)
    db.embedding_provider = provider
    service = MemoryEmbeddingService(db, provider)
    memory_count = 100
    process_before_model = _process_working_set_bytes()
    cold_embed_started = time.perf_counter()
    provider.embed("synthetic cold-start embedding benchmark query")
    first_embed_ms = (time.perf_counter() - cold_embed_started) * 1000
    process_after_model = _process_working_set_bytes()
    size_before = _directory_size(data_dir)

    target_text = "A quiet walk before work helps me feel prepared for a demanding day."
    for index in range(memory_count):
        session_id = db.create_session()
        text = target_text if index == 0 else (
            f"Synthetic unrelated reference {index:03d} concerns a hobby topic "
            f"with distinguishing marker record-{index:03d}."
        )
        source_id = db.add_message(session_id, "user", f"Synthetic source {index:03d}: {text}")
        memory_id = db.add_memory(
            text, "preference", source_id, status="approved", source_type="session_message",
        )
        assert service.embed_memory(memory_id)
    query = "What helps me get ready before a demanding workday?"
    first_retrieval_started = time.perf_counter()
    first_results = db.search_memories(
        query, embedding_provider=provider, semantic=True,
        generate_missing_embeddings=False, lexical_weight=0.25,
        semantic_weight=0.75, limit=8,
    )
    cold_retrieval_ms = (time.perf_counter() - first_retrieval_started) * 1000
    assert first_results
    assert any(row[2] == target_text for row in first_results)
    warm_latencies = []
    for _ in range(20):
        started = time.perf_counter()
        results = db.search_memories(
            query, embedding_provider=provider, semantic=True,
            generate_missing_embeddings=False, lexical_weight=0.25,
            semantic_weight=0.75, limit=8,
        )
        warm_latencies.append((time.perf_counter() - started) * 1000)
        assert any(row[2] == target_text for row in results)

    class PayloadProvider:
        def __init__(self):
            self.payload = ""

        async def generate(self, messages, _temperature, _max_output_tokens):
            self.payload = "\n".join(message.content for message in messages)
            metadata = {
                "selected": "supportive", "rationale": "Controlled synthetic benchmark.",
                "confidence": 0.8, "needs_clarification": False, "exploration": None,
            }
            return f"<methodology>{json.dumps(metadata)}</methodology>Controlled reply."

    config = SimpleNamespace(
        data_dir=data_dir,
        safety=SimpleNamespace(enabled=False),
        privacy=SimpleNamespace(cloud_processing_allowed=False),
        llm=SimpleNamespace(temperature=0.0, max_output_tokens=96),
        retrieval=SimpleNamespace(
            max_memories=8, semantic_enabled=True, lexical_weight=0.25,
            semantic_weight=0.75, weights=None, graph_neighbors=0,
        ),
        longitudinal=SimpleNamespace(enabled=False),
        context=SimpleNamespace(
            safety_instructions_tokens=1200, methodology_tokens=2000,
            profile_tokens=0, retrieved_memories_tokens=1000,
            active_context_tokens=0, exploration_tokens=0,
            recent_conversation_tokens=300, max_recent_messages=6,
        ),
    )
    session_id = db.create_session()
    controlled = PayloadProvider()
    orchestrator = ConversationOrchestrator(db, controlled, config)
    asyncio.run(orchestrator.process_turn(session_id, query))
    payload_view = orchestrator.inspect_last_request_payload(include_content=True)
    assert target_text in controlled.payload
    assert payload_view["persisted"] is False
    assert len(controlled.payload.encode("utf-8")) < 128 * 1024
    process_after_workflow = _process_working_set_bytes()
    db.close()

    storage_growth = _directory_size(data_dir) - size_before
    warm_p95_ms = statistics.quantiles(warm_latencies, n=20)[18]
    report = {
        "model": provider.model_id,
        "synthetic_approved_memories": memory_count,
        "first_embedding_call_ms": round(first_embed_ms, 3),
        "first_retrieval_ms": round(cold_retrieval_ms, 3),
        "warm_retrieval_p95_ms": round(warm_p95_ms, 3),
        "working_set_before_model_bytes": process_before_model,
        "working_set_after_model_bytes": process_after_model,
        "working_set_after_workflow_bytes": process_after_workflow,
        "sqlcipher_storage_growth_bytes": storage_growth,
        "provider_payload_utf8_bytes": len(controlled.payload.encode("utf-8")),
        "provider_payload_limit_status": payload_view["limit_status"],
    }
    print(json.dumps(report, sort_keys=True))
