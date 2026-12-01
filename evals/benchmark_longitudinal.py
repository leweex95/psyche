"""Deterministic offline benchmark for longitudinal storage operations.

Synthetic data only. Uses SQLite fallback (no SQLCipher) and a scripted
embedding provider. Writes a JSON report under evals/results/ by default.
"""

from __future__ import annotations

import argparse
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
        # Deterministic two-dimensional vectors based on simple buckets.
        bucket = hash(str(text)) % 97
        return [float(bucket) / 97.0, 1.0 - (float(bucket) / 97.0)]


def _database(path):
    database_module.sqlcipher_module = lambda: sqlite3
    database_module.load_or_create_key = lambda _path: b"B" * 32
    return Database(path)


def _run_scale(scale, tmp):
    db_path = Path(tmp) / f"bench_{scale}.db"
    # Remove if rerun.
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(db_path) + suffix)
        if p.exists():
            p.unlink()
    db = _database(db_path)
    session_ids = []
    source_ids = []
    # Create sessions and sources.
    start = time.perf_counter()
    for i in range(max(1, scale // 10)):
        sid = db.create_session()
        session_ids.append(sid)
        source_ids.append(db.add_message(sid, "user", f"Synthetic evidence {i}."))
    setup_time = time.perf_counter() - start

    item_ids = []
    start = time.perf_counter()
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
        if i % 5 == 0:
            db.store_longitudinal_embedding(
                item_id, provider="bench-provider", model="bench-v1",
                vector=[0.1, 0.9], content_hash=db._content_hash(f"Synthetic longitudinal item {i}", None),
            )
    upsert_time = time.perf_counter() - start

    provider = ScriptedEmbeddings()
    start = time.perf_counter()
    results = db.search_longitudinal_items("Synthetic longitudinal item 1", embedding_provider=provider, limit=8, min_similarity=0.0)
    search_time = time.perf_counter() - start

    start = time.perf_counter()
    db.delete_source(source_ids[0], {"session_message"})
    delete_time = time.perf_counter() - start

    # Reopen timing.
    db.close()
    start = time.perf_counter()
    reopened = _database(db_path)
    reopen_time = time.perf_counter() - start
    reopened.close()

    return {
        "scale": scale,
        "sessions": len(session_ids),
        "setup_seconds": round(setup_time, 4),
        "upsert_seconds": round(upsert_time, 4),
        "upsert_per_item_ms": round((upsert_time / scale) * 1000, 4),
        "search_seconds": round(search_time, 4),
        "search_result_count": len(results),
        "delete_source_seconds": round(delete_time, 4),
        "reopen_seconds": round(reopen_time, 4),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--scales", nargs="+", type=int, default=[100, 1000, 10000])
    parser.add_argument("--output", type=Path, default=Path("evals/results/longitudinal_benchmark.json"))
    args = parser.parse_args()

    with tempfile.TemporaryDirectory() as tmp:
        report = {"scales": [_run_scale(scale, tmp) for scale in args.scales]}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()