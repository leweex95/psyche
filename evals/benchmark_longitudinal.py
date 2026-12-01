"""Deterministic offline benchmark for longitudinal storage operations.

Synthetic data only. Uses SQLite fallback (no SQLCipher) unless an encryption
key is available, and a deterministic scripted embedding provider (stable hash,
no randomized Python hash). Writes a JSON report under evals/results/ by default.

Measures cold, partially populated, and warm embedding caches separately at
each requested scale.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import tempfile
import time
from pathlib import Path

from psyche.storage import database as database_module
from psyche.storage.database import Database


class ScriptedEmbeddings:
    provider_id = "bench-provider"
    model_id = "bench-v1"

    def embed(self, text):
        # Deterministic two-dimensional vectors based on a stable hash.
        digest = hashlib.sha256(str(text).encode("utf-8")).hexdigest()
        bucket = int(digest, 16) % 97
        return [float(bucket) / 97.0, 1.0 - (float(bucket) / 97.0)]


def _stable_hash(text):
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def _database(path):
    database_module.sqlcipher_module = lambda: sqlite3
    database_module.load_or_create_key = lambda _path: b"B" * 32
    return Database(path)


def _populate(db, scale, session_ids, source_ids):
    item_ids = []
    for i in range(scale):
        sid = session_ids[i % len(session_ids)]
        src = source_ids[i % len(source_ids)]
        item_id = f"item-{i}"
        item_ids.append(item_id)
        db.upsert_longitudinal_item(
            item_id=item_id,
            session_id=sid,
            category="disclosure" if i % 3 else "unresolved_question",
            content=f"Synthetic longitudinal item {i}",
            epistemic_status="user_reported",
            source_message_ids=[src],
            topic="synthetic",
        )
    return item_ids


def _store_embeddings(db, item_ids, fraction):
    count = int(len(item_ids) * fraction)
    for item_id in item_ids[:count]:
        db.store_longitudinal_embedding(
            item_id, provider="bench-provider", model="bench-v1",
            vector=[0.1, 0.9],
            content_hash=_stable_hash(f"Synthetic longitudinal item {item_id.split('-')[1]}"),
        )
    return count


def _run_scale(scale, tmp, cache_state):
    db_path = Path(tmp) / f"bench_{scale}_{cache_state}.db"
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(db_path) + suffix)
        if p.exists():
            p.unlink()
    db = _database(db_path)
    session_ids = []
    source_ids = []
    start = time.perf_counter()
    for i in range(max(1, scale // 10)):
        sid = db.create_session()
        session_ids.append(sid)
        source_ids.append(db.add_message(sid, "user", f"Synthetic evidence {i}."))
    setup_time = time.perf_counter() - start

    item_ids = []
    start = time.perf_counter()
    item_ids = _populate(db, scale, session_ids, source_ids)
    upsert_time = time.perf_counter() - start

    fraction = {"cold": 0.0, "partial": 0.2, "warm": 1.0}[cache_state]
    stored = _store_embeddings(db, item_ids, fraction)

    provider = ScriptedEmbeddings()
    start = time.perf_counter()
    results = db.search_longitudinal_items("Synthetic longitudinal item 1", embedding_provider=provider, limit=8, min_similarity=0.0)
    search_time = time.perf_counter() - start
    cache_coverage = db.longitudinal_embedding_cache_coverage(provider)

    start = time.perf_counter()
    db.delete_source(source_ids[0], {"session_message"})
    delete_time = time.perf_counter() - start

    db.close()
    start = time.perf_counter()
    reopened = _database(db_path)
    reopen_time = time.perf_counter() - start
    reopened.close()

    return {
        "scale": scale,
        "cache_state": cache_state,
        "cached_embeddings": stored,
        "sessions": len(session_ids),
        "setup_seconds": round(setup_time, 4),
        "upsert_seconds": round(upsert_time, 4),
        "upsert_per_item_ms": round((upsert_time / scale) * 1000, 4),
        "search_seconds": round(search_time, 4),
        "search_result_count": len(results),
        "cache_coverage_after_search": cache_coverage,
        "delete_source_seconds": round(delete_time, 4),
        "reopen_seconds": round(reopen_time, 4),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--scales", nargs="+", type=int, default=[100, 1000, 10000])
    parser.add_argument("--cache-states", nargs="+", default=["cold", "partial", "warm"])
    parser.add_argument("--output", type=Path, default=Path("evals/results/longitudinal_benchmark.json"))
    args = parser.parse_args()

    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        for scale in args.scales:
            for state in args.cache_states:
                rows.append(_run_scale(scale, tmp, state))
    report = {"scales": args.scales, "cache_states": args.cache_states, "results": rows}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()