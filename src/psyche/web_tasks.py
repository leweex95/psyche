"""Single local operation worker. Content is never included in the status record."""
import copy
import threading
import uuid


def extraction_config(config, enabled):
    """Apply the explicit browser-session choice without rewriting local config."""
    effective = copy.copy(config)
    effective.extraction = copy.copy(config.extraction)
    effective.extraction.async_enabled = enabled
    return effective


class LocalTaskController:
    def __init__(self):
        self._lock = threading.Lock()
        self._thread = None
        self._state = {"id": None, "kind": None, "state": "idle", "progress": None, "result": None}

    @property
    def active(self):
        with self._lock:
            return self._state["state"] == "running"

    def snapshot(self):
        with self._lock:
            return copy.deepcopy(self._state)

    def progress(self, completed, total):
        with self._lock:
            if self._state["state"] == "running":
                self._state["progress"] = {"completed": completed, "total": total}

    def start(self, kind, work):
        with self._lock:
            if self._state["state"] == "running":
                raise RuntimeError("Another operation is active.")
            self._state = {"id": uuid.uuid4().hex, "kind": kind, "state": "running",
                           "progress": None, "result": None}
            self._thread = threading.Thread(target=self._run, args=(work,), name="psyche-web-task")
            self._thread.start()
        return self.snapshot()

    def _run(self, work):
        try:
            result = work()
            # Status contains only explicitly selected numeric counters. The
            # browser retrieves message text from the existing history route.
            safe = {key: value for key, value in (result or {}).items()
                    if key in {"added", "linked", "unchanged", "chunks_failed", "chunks_completed",
                               "chunks_total", "chunks_processed", "chunks_permanent_failed", "quarantined", "count", "processed", "total",
                               "next_offset", "ready", "generation", "streaming", "structured", "model_match", "safety"} and type(value) in {int, bool, type(None)}}
        except Exception:
            with self._lock:
                self._state.update(state="failed", result=None)
        else:
            with self._lock:
                self._state.update(state="completed", result=safe)

    def join(self):
        if self._thread is not None:
            self._thread.join()
