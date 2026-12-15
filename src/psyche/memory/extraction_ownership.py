"""Content-free OS advisory ownership for the supported extraction entry points.

The stable sidecar is never deleted. The OS releases its lock when the last
owning handle closes, including process exit. This is not a provider receipt
or an exactly-once guarantee.
"""
from contextlib import contextmanager
from functools import wraps
from pathlib import Path
import os
import threading


class ExtractionOwnership:
    def __init__(self, database):
        path = getattr(database, "path", None)
        resolved = Path(path).resolve() if path else None
        self.path = resolved.with_name(resolved.name + ".extraction.lock") if resolved else None
        self._guard = threading.Lock()
        self._handle = None
        self._depth = 0

    @contextmanager
    def hold(self):
        if self.path is None:
            # Protocol-only in-memory fixtures have no shared persistent DB.
            yield
            return
        with self._guard:
            if not self._depth:
                handle = os.fdopen(os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600), "r+b")
                try:
                    if os.name == "nt":
                        import msvcrt
                        handle.seek(0)
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError as exc:
                    handle.close()
                    raise RuntimeError("Extraction database already owned or lock unavailable") from exc
                self._handle = handle
            self._depth += 1
        try:
            yield
        finally:
            with self._guard:
                self._depth -= 1
                if not self._depth:
                    handle, self._handle = self._handle, None
                    handle.close()


def owned_sync(method):
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        with self.ownership.hold():
            return method(self, *args, **kwargs)
    return wrapped


def owned_async(method):
    @wraps(method)
    async def wrapped(self, *args, **kwargs):
        with self.ownership.hold():
            return await method(self, *args, **kwargs)
    return wrapped
