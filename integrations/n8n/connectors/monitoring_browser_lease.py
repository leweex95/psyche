"""Shared browser admission, exclusive execution guard and explicit reconciliation."""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from contextlib import contextmanager

WAIT_SECONDS = 20 * 60 * 60
POLL_SECONDS = 5


def browser_session_lock():
    """Observe TextGenHub's own lock presence; never read session/lock contents."""
    try:
        # Match the supported TextGenHub CLI's default per-user session directory.
        if os.name == "nt":
            base = os.environ.get("LOCALAPPDATA")
            if not base:
                return "unavailable"
            directory = Path(base) / "textgenhub"
        else:
            base = os.environ.get("HOME")
            if not base:
                return "unavailable"
            directory = Path(base) / ".local/share/textgenhub"
        if directory.is_symlink() or not directory.is_dir():
            return "unavailable"
        sessions = directory / "sessions.json"
        if sessions.is_symlink() or not sessions.is_file():
            return "unavailable"
        with os.scandir(directory) as entries:
            if any(re.fullmatch(r"sessions\.json\.[0-9]+\.lock", entry.name) for entry in entries):
                return "present"
        return "none_observed"
    except (OSError, ValueError):
        return "unavailable"


def recovery_record(path: Path, run_id: str) -> Path:
    if not re.fullmatch(r"n8n-[a-z0-9-]+-[0-9]{1,20}-[0-9]{13}", run_id):
        raise ValueError("invalid_browser_run_identity")
    directory = path.parent / "reconciled"
    if directory.is_symlink() or path.parent.is_symlink():
        raise ValueError("invalid_browser_reconciliation_path")
    record = directory / (run_id + ".json")
    if record.is_symlink():
        raise ValueError("invalid_browser_reconciliation_record")
    return record


@contextmanager
def browser_gate(path: Path):
    """Cross-process mutex; the OS releases it on process termination.

    The durable claim is independent of this mutex and is never released by
    process death. Never delete the mutex file. A local session lock or remote
    in-flight request may outlive the guarded process.
    """
    gate = path.with_name(path.name + ".guard")
    if gate.is_symlink() or path.parent.is_symlink():
        raise ValueError("invalid_browser_guard_path")
    with gate.open("a+b") as handle:
        if os.fstat(handle.fileno()).st_size == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                raise FileExistsError("browser_execution_guard_busy") from None
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise FileExistsError("browser_execution_guard_busy") from None
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def claim_browser(path: Path, run_dir: Path, run_id: str) -> None:
    """Acquire one exclusive lease before any provider invocation.

    Only explicitly opted-in unattended hosts may wait for another run.
    Never remove an existing claim, even after timeout or interruption.
    """
    unattended = os.environ.get("PSYCHE_N8N_TEXTGENHUB_UNATTENDED") == "1"
    deadline = time.monotonic() + (WAIT_SECONDS if unattended else 0)
    waited = False
    while True:
        if waited and (time.monotonic() >= deadline
                       or os.environ.get("PSYCHE_N8N_TEXTGENHUB_UNATTENDED") != "1"):
            raise ValueError("browser_lease_wait_timeout_or_revoked")
        if os.environ.get("PSYCHE_N8N_TEXTGENHUB") != "1":
            raise ValueError("textgenhub_host_opt_in_required")
        if run_dir.exists() or run_dir.is_symlink() or recovery_record(path, run_id).exists():
            raise ValueError("browser_run_already_exists")
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError("invalid_browser_lease_path")
        try:
            # Treat an observed existing lease as busy, even if it is released
            # immediately afterward. Every new acquisition must first observe
            # unlocked session state; the exclusive create is still authoritative.
            with browser_gate(path):
                from integrations.n8n.connectors import monitoring_evaluation_controls as controls
                if controls.breaker_reason(path) is not None:
                    raise ValueError("evaluation_circuit_open")
                if recovery_record(path, run_id).exists():
                    raise ValueError("browser_run_already_exists")
                if path.exists():
                    raise FileExistsError("browser_lease_already_claimed")
                if browser_session_lock() != "none_observed":
                    raise ValueError("textgenhub_session_lock_present_or_unavailable")
                with path.open("x", encoding="utf-8") as file:
                    json.dump({"run_id": run_id}, file)
                    file.flush()
                    os.fsync(file.fileno())
                # A duplicate may have completed before this acquisition.
                # Only this newly created and unused claim can be released.
                if run_dir.exists() or run_dir.is_symlink():
                    path.unlink()
                    raise ValueError("browser_run_already_exists")
                return
        except FileExistsError:
            if not unattended or os.environ.get("PSYCHE_N8N_TEXTGENHUB_UNATTENDED") != "1":
                raise
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ValueError("browser_lease_wait_timeout") from None
            waited = True
            time.sleep(min(POLL_SECONDS, remaining))
            continue

