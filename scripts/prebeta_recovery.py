"""Disposable encrypted backup verification and non-destructive rollback staging."""
import argparse
import asyncio
import statistics
import time
import tracemalloc
from types import SimpleNamespace
from contextlib import closing
import hashlib
import json
import tempfile
from pathlib import Path
import shutil
import subprocess

from psyche.storage.database import Database
from psyche.storage.encryption import load_or_create_key, sqlcipher_module
from psyche.storage.migrations import CURRENT_SCHEMA
from scripts.prebeta_release import git, SHA


def validate_closed_store(directory):
    directory = Path(directory)
    keyfile, dbfile = directory / "database.dpapi", directory / "psyche.db"
    if not all(p.is_file() and not p.is_symlink() for p in (keyfile, dbfile)) or directory.is_symlink():
        raise ValueError("existing_encrypted_store_required")
    if any((directory / ("psyche.db" + suffix)).exists() for suffix in ("-wal", "-shm", "-journal")):
        raise ValueError("quiescent_checkpoint_required")
    key = load_or_create_key(keyfile)
    # Caller supplies a CLOSED disposable store. Do not initialize/migrate it.
    with closing(sqlcipher_module().connect(dbfile.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        conn.execute(f"PRAGMA key = \"x'{key.hex()}'\"")
        rows = conn.execute("SELECT version FROM schema_version LIMIT 2").fetchall()
        if rows != [(CURRENT_SCHEMA,)] or conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("incompatible_or_corrupt_store")
        if conn.execute("PRAGMA foreign_key_check").fetchall():
            raise ValueError("foreign_key_integrity_failed")
    return CURRENT_SCHEMA


def copy_closed_store(source, target, *, disposable_synthetic=False):
    if disposable_synthetic is not True:
        raise ValueError("synthetic_only")
    source, target = Path(source), Path(target)
    validate_closed_store(source)
    def fingerprint(folder):
        hashes = []
        for name in ("psyche.db", "database.dpapi"):
            with (folder / name).open("rb") as stream:
                hashes.append(hashlib.file_digest(stream, "sha256").hexdigest())
        return hashes
    before = fingerprint(source)
    target.mkdir(exist_ok=False)
    # Existing targets are never overwritten, even for restoration.
    for name in ("psyche.db", "database.dpapi"):
        with (source / name).open("rb") as src, (target / name).open("xb") as dst:
            shutil.copyfileobj(src, dst)
    validate_closed_store(target)
    validate_closed_store(source)
    if fingerprint(source) != before or fingerprint(target) != before:
        raise ValueError("store_changed_during_copy")


def synthetic_backup_roundtrip(root):
    root = Path(root)
    if any((root / n).exists() for n in ("source", "backup", "restored")):
        raise ValueError("fresh_disposable_fixture_required")
    source, backup, restored = (root / n for n in ("source", "backup", "restored"))
    marker = "synthetic-backup-recovery-marker-4d3bf"
    db = Database(source)
    try:
        sid = db.create_session()
        db.add_message(sid, "user", marker)
        db.add_message(sid, "assistant", "Synthetic reply.")
        db.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        db.close()
    copy_closed_store(source, backup, disposable_synthetic=True)
    copy_closed_store(backup, restored, disposable_synthetic=True)
    for folder in (backup, restored):
        if marker.encode() in (folder / "psyche.db").read_bytes():
            raise ValueError("plaintext_backup")
    db = Database(restored)
    try:
        records = db.get_message_records(sid)
        if [r["content"] for r in records] != [marker, "Synthetic reply."]:
            raise ValueError("restored_content_mismatch")
    finally:
        db.close()
    return {"passed": True, "schema": CURRENT_SCHEMA, "restored_messages": 2, "provider_calls": 0}


def synthetic_session_stability(root, cycles=10):
    """Bounded offline workload through actual turn orchestration and storage.

    No owner data, external model requests, physical voice, or timing acceptance
    thresholds. Measurements include local orchestration and fixture overhead.
    """
    from psyche.conversation.orchestrator import ConversationOrchestrator
    from psyche.safety import SafetyAssessment

    if type(cycles) is not int or not 1 <= cycles <= 50:
        raise ValueError("cycles_must_be_1_to_50")
    root = Path(root)
    if root.is_symlink() or not root.is_dir() or any(root.iterdir()):
        raise ValueError("fresh_disposable_fixture_required")
    config = SimpleNamespace(
        safety=SimpleNamespace(enabled=True),
        privacy=SimpleNamespace(cloud_processing_allowed=True, stored_context_allowed=False),
        llm=SimpleNamespace(temperature=0.0, max_output_tokens=120),
        retrieval=SimpleNamespace(semantic_enabled=False),
    )
    markers = ("Synthetic alpha workspace", "Synthetic beta workspace")
    timings = {"open": [], "paired_turns": [], "delete": [], "close": []}
    calls = {"safety": 0, "generation": 0}

    class OfflineProvider:
        async def generate_structured(self, messages, response_model):
            calls["safety"] += 1
            self.check_scope(messages)
            return SafetyAssessment(classification="ordinary_distress", evidence=[], uncertainty=0.1)

        async def generate(self, messages, temperature, max_output_tokens):
            calls["generation"] += 1
            self.check_scope(messages)
            await asyncio.sleep(0)
            return "Synthetic controlled reply."

        @staticmethod
        def check_scope(messages):
            text = "\\n".join(message.content for message in messages)
            if sum(marker in text for marker in markers) != 1:
                raise ValueError("session_scope_violation")

    async def paired(orchestrator, sessions, index):
        return await asyncio.gather(*(
            orchestrator.process_turn(sid, f"{marker} turn {index}.")
            for sid, marker in zip(sessions, markers)
        ))

    def measure(name, fn):
        started = time.perf_counter()
        try:
            return fn()
        finally:
            timings[name].append((time.perf_counter() - started) * 1000)

    already_tracing = tracemalloc.is_tracing()
    if not already_tracing:
        tracemalloc.start()
    try:
        sessions = None
        retired = []
        for index in range(cycles):
            db = measure("open", lambda: Database(root))
            try:
                if sessions is None:
                    sessions = [db.create_session("supportive") for _ in markers]
                for sid, marker in zip(sessions, markers):
                    records = db.get_message_records(sid)
                    if len(records) != index or any(
                        record["role"] != "assistant" or record["content"] != "Synthetic controlled reply."
                        for record in records
                    ):
                        raise ValueError("restart_history_mismatch")
                orchestrator = ConversationOrchestrator(db, OfflineProvider(), config)
                replies = measure("paired_turns", lambda: asyncio.run(paired(orchestrator, sessions, index)))
                if replies != ["Synthetic controlled reply."] * 2:
                    raise ValueError("synthetic_delivery_mismatch")
                for sid, marker in zip(sessions, markers):
                    records = db.get_message_records(sid)
                    if len(records) != index + 2 or records[-2]["content"] != f"{marker} turn {index}.":
                        raise ValueError("synthetic_source_mismatch")
                    source = records[-2]["id"]
                    if not measure("delete", lambda: db.delete_source(source, {"session_message"})):
                        raise ValueError("source_deletion_failed")
                    retired.append(source)
                    if any(record["id"] in retired for record in db.get_message_records(sid)):
                        raise ValueError("deleted_source_reappeared")
                if db.conn.execute("PRAGMA foreign_key_check").fetchall():
                    raise ValueError("foreign_key_integrity_failed")
            finally:
                measure("close", db.close)
        db = measure("open", lambda: Database(root))
        try:
            if any(len(db.get_message_records(sid)) != cycles or
                   any(row["id"] in retired for row in db.get_message_records(sid)) for sid in sessions):
                raise ValueError("final_restart_mismatch")
        finally:
            measure("close", db.close)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        if not already_tracing:
            tracemalloc.stop()
    if calls != {"safety": 2 * cycles, "generation": 2 * cycles}:
        raise ValueError("unexpected_fixture_call_count")
    distributions = {name: {"samples": len(values), "median_ms": round(statistics.median(values), 3),
                            "max_ms": round(max(values), 3)}
                     for name, values in timings.items()}
    return {"passed": True, "cycles": cycles, "sessions": 2, "completed_turns": 2 * cycles,
            "deleted_sources": len(retired), "reopens": cycles, "latency": distributions,
            "python_traced_peak_bytes": None if already_tracing else peak,
            "fixture_calls": calls, "provider_calls": 0, "physical_voice_verified": False,
            "owner_acceptance_verified": False, "measurement_scope": "offline_synthetic_local"}


def stage_rollback(repo, revision, target, *, tested_schema, current_schema):
    """Stage exact compatible code only; no active deployment or database changes."""
    repo, target = Path(repo), Path(target)
    if not SHA.fullmatch(revision) or type(tested_schema) is not int or tested_schema != current_schema or current_schema != CURRENT_SCHEMA:
        raise ValueError("rollback_schema_unverified")
    if target.exists() or target.is_symlink() or target.resolve().is_relative_to(repo.resolve()):
        raise ValueError("fresh_external_target_required")
    if git(repo, "status", "--porcelain") or git(repo, "rev-parse", revision) != revision:
        raise ValueError("clean_known_revision_required")
    # Identical complete migrations are a conservative compatibility criterion,
    # not proof all runtime contracts remain compatible.
    path = "src/psyche/storage/migrations.py"
    if git(repo, "rev-parse", f"HEAD:{path}") != git(repo, "rev-parse", f"{revision}:{path}"):
        raise ValueError("rollback_migrations_differ")
    # A previous commit must be in current history, not an arbitrary branch.
    subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", revision, "HEAD"],
                   check=True, capture_output=True, timeout=30)
    with tempfile.TemporaryDirectory(prefix="psyche-empty-git-hooks-") as hooks:
        subprocess.run(["git", "-C", str(repo), "-c", "core.hooksPath=" + hooks,
                        "worktree", "add", "--detach", str(target.resolve()), revision],
                       check=True, capture_output=True, timeout=90)
    if git(target, "rev-parse", "HEAD") != revision or git(target, "status", "--porcelain"):
        raise ValueError("staged_revision_invalid")
    return {"revision": revision, "schema": current_schema, "staged": True, "activated": False,
            "migration_hash": hashlib.sha256((target / path).read_bytes()).hexdigest()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("verify-synthetic-backup")
    stability = sub.add_parser("verify-synthetic-stability")
    stability.add_argument("--cycles", type=int, default=10)
    rollback = sub.add_parser("stage-rollback")
    rollback.add_argument("--repo", required=True, type=Path)
    rollback.add_argument("--revision", required=True)
    rollback.add_argument("--target", required=True, type=Path)
    rollback.add_argument("--verified-schema", required=True, type=int)
    args = parser.parse_args()
    try:
        if args.action == "verify-synthetic-backup":
            with tempfile.TemporaryDirectory(prefix="psyche-synthetic-backup-") as directory:
                report = synthetic_backup_roundtrip(Path(directory))
        elif args.action == "verify-synthetic-stability":
            with tempfile.TemporaryDirectory(prefix="psyche-synthetic-stability-") as directory:
                report = synthetic_session_stability(Path(directory), args.cycles)
        else:
            report = stage_rollback(args.repo, args.revision, args.target, tested_schema=args.verified_schema,
                                    current_schema=CURRENT_SCHEMA)
        print(json.dumps(report, sort_keys=True))
        return 0
    except Exception:
        # Never disclose SQLCipher, paths or key material in diagnostics.
        print(json.dumps({"passed": False, "reason": "recovery_verification_or_staging_failed"}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
