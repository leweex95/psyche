"""Opt-in CI instrumentation: timing only, never database contents, paths or keys."""
from collections import Counter
from functools import wraps
from threading import Lock
from time import perf_counter

import pytest


class StorageTimings:
    def __init__(self):
        self.lock = Lock()
        self.counts = Counter()
        self.seconds = Counter()
        self.tests = Counter()
        self.current_test = None

    def wrap(self, name, function, *, classify=None):
        @wraps(function)
        def timed(*args, **kwargs):
            phase = classify(*args, **kwargs) if classify else name
            start = perf_counter()
            try:
                return function(*args, **kwargs)
            finally:
                elapsed = perf_counter() - start
                with self.lock:
                    self.counts[phase] += 1
                    self.seconds[phase] += elapsed
                    if phase.startswith("init/") and self.current_test:
                        self.tests[self.current_test] += elapsed
        return timed


_timings = StorageTimings()
_patch = None


def pytest_configure(config):
    global _patch, _timings
    from psyche.storage import database

    _timings = StorageTimings()
    _patch = pytest.MonkeyPatch()
    _patch.setattr(database, "load_or_create_key",
                   _timings.wrap("dpapi", database.load_or_create_key))
    _patch.setattr(database.Database, "_migrate",
                   _timings.wrap("migration", database.Database._migrate))
    _patch.setattr(
        database.Database, "__init__",
        _timings.wrap("init", database.Database.__init__,
                      classify=lambda self, data_dir: (
                          "init/reopen" if (data_dir / "psyche.db").exists() else "init/fresh"
                      )),
    )


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items):
    # Full evaluation and scale checks legitimately take longer than normal tests.
    # A finite ceiling still catches a hung acceptance test.
    for item in items:
        if item.get_closest_marker("acceptance") and not item.get_closest_marker("timeout"):
            item.add_marker(pytest.mark.timeout(300))


def pytest_runtest_logstart(nodeid, location):
    _timings.current_test = nodeid


def pytest_runtest_logfinish(nodeid, location):
    _timings.current_test = None


def pytest_terminal_summary(terminalreporter):
    terminalreporter.section("SQLCipher initialization profile (nested phases, not additive)")
    for phase in ("init/fresh", "init/reopen", "dpapi", "migration"):
        count = _timings.counts[phase]
        total = _timings.seconds[phase]
        mean = total / count if count else 0
        terminalreporter.write_line(
            f"{phase}: count={count} total_s={total:.3f} mean_ms={mean * 1000:.2f}"
        )
    for nodeid, seconds in _timings.tests.most_common(10):
        terminalreporter.write_line(f"storage_init_s={seconds:.3f} {nodeid}")


def pytest_unconfigure(config):
    global _patch
    if _patch is not None:
        _patch.undo()
        _patch = None
