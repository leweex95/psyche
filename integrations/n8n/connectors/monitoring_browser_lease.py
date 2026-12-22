"""Shared browser admission, exclusive execution guard and explicit reconciliation."""
from __future__ import annotations

import json
import os
import re
import time
from collections import Counter
from pathlib import Path
from contextlib import contextmanager

WAIT_SECONDS = 20 * 60 * 60
POLL_SECONDS = 5


def session_directory():
    base = os.environ.get("LOCALAPPDATA" if os.name == "nt" else "HOME")
    if not base:
        raise ValueError("textgenhub_session_registry_unavailable")
    directory = Path(base) / ("textgenhub" if os.name == "nt" else ".local/share/textgenhub")
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("textgenhub_session_registry_unavailable")
    return directory


def configured_sessions():
    """Read only index/port metadata from the local TextGenHub registry."""
    try:
        directory = session_directory()
        registry = directory / "sessions.json"
        if registry.is_symlink() or not registry.is_file() or registry.stat().st_size > 1_000_000:
            raise ValueError
        data = json.loads(registry.read_text(encoding="utf-8-sig"))
        entries = data["sessions"]
        if not isinstance(entries, list) or not 1 <= len(entries) <= 256:
            raise ValueError
        candidates = []
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError
            index, port = entry.get("index"), entry.get("debugPort")
            candidates.append((index, port, entry.get("provider")))
        indices = Counter(i for i, _, _ in candidates if type(i) is int and i >= 0)
        ports = Counter(p for _, p, _ in candidates if type(p) is int and 1 <= p <= 65535)
        # Older registry entries can lack an index or share a debug port.
        # Exclude ambiguous entries while retaining independently usable sessions.
        result = {i: p for i, p, provider in candidates
                  if type(i) is int and i >= 0 and type(p) is int and 1 <= p <= 65535
                  and indices[i] == 1 and ports[p] == 1 and provider == "chatgpt"}
        if not result:
            raise ValueError
        return result
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise ValueError("textgenhub_session_registry_unavailable") from None


def select_free_session():
    """Select a configured session without a TextGenHub lock. Never remove locks."""
    directory = session_directory()
    sessions = configured_sessions()
    preferred = os.environ.get("PSYCHE_TEXTGENHUB_SESSION")
    if preferred is not None:
        if not re.fullmatch(r"[0-9]{1,6}", preferred):
            raise ValueError("textgenhub_session_registry_unavailable")
        preferred = int(preferred)
    for index, port in sorted(sessions.items(), key=lambda item: (item[0] != preferred, item[0])):
        lock = directory / f"sessions.json.{port}.lock"
        try:
            lock.lstat()
        except FileNotFoundError:
            return index, port
        except OSError:
            raise ValueError("textgenhub_session_registry_unavailable") from None
    raise ValueError("textgenhub_all_sessions_busy")


def available_sessions_state():
    try:
        select_free_session()
        return "none_observed"
    except ValueError as exc:
        return "present" if str(exc) == "textgenhub_all_sessions_busy" else "unavailable"


def bind_session(run_dir, selection):
    """Pin the selection for the entire run before any provider call."""
    index, port = selection
    with (run_dir / "browser-session.json").open("x", encoding="utf-8") as handle:
        json.dump({"index": index, "port": port}, handle)
        handle.flush()
        os.fsync(handle.fileno())


def run_session(run_dir):
    file = run_dir / "browser-session.json"
    if file.is_symlink() or not file.is_file() or file.stat().st_size > 256:
        raise ValueError("textgenhub_session_binding_unavailable")
    try:
        binding = json.loads(file.read_text(encoding="utf-8"))
        index, port = binding["index"], binding["port"]
        if type(index) is not int or configured_sessions().get(index) != port:
            raise ValueError
        return index
    except (OSError, ValueError, KeyError, TypeError):
        raise ValueError("textgenhub_session_binding_unavailable") from None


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


def claim_browser(path: Path, run_dir: Path, run_id: str) -> tuple[int, int]:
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
            # available session state; TextGenHub's own lock remains authoritative.
            with browser_gate(path):
                from integrations.n8n.connectors import monitoring_evaluation_controls as controls
                if controls.breaker_reason(path) is not None:
                    raise ValueError("evaluation_circuit_open")
                if recovery_record(path, run_id).exists():
                    raise ValueError("browser_run_already_exists")
                if path.exists():
                    raise FileExistsError("browser_lease_already_claimed")
                selection = select_free_session()
                with path.open("x", encoding="utf-8") as file:
                    json.dump({"run_id": run_id}, file)
                    file.flush()
                    os.fsync(file.fileno())
                # A duplicate may have completed before this acquisition.
                # Only this newly created and unused claim can be released.
                if run_dir.exists() or run_dir.is_symlink():
                    path.unlink()
                    raise ValueError("browser_run_already_exists")
                return selection
        except FileExistsError:
            if not unattended or os.environ.get("PSYCHE_N8N_TEXTGENHUB_UNATTENDED") != "1":
                raise
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ValueError("browser_lease_wait_timeout") from None
            waited = True
            time.sleep(min(POLL_SECONDS, remaining))
            continue

