"""Regression checks for CI timing instrumentation and shard routing."""
import pytest

from scripts import ci_diagnostics, ci_shards


def test_storage_timing_wrapper_preserves_return_and_exception(monkeypatch):
    clock = iter([1.0, 1.25, 2.0, 2.5])
    monkeypatch.setattr(ci_diagnostics, "perf_counter", lambda: next(clock))
    timings = ci_diagnostics.StorageTimings()
    timings.current_test = "test_synthetic"

    def operation(*, fail=False):
        if fail:
            raise ValueError("synthetic")
        return 42

    wrapped = timings.wrap("init/fresh", operation)
    assert wrapped() == 42
    with pytest.raises(ValueError, match="synthetic"):
        wrapped(fail=True)
    assert timings.counts == {"init/fresh": 2}
    assert timings.seconds == {"init/fresh": 0.75}
    assert timings.tests == {"test_synthetic": 0.75}


def test_ci_shards_preserve_full_acceptance_and_route_new_tests():
    assert len(set(ci_shards._SHARDS)) == 2
    for nodeid, owner in ci_shards._ISOLATED.items():
        assert owner in ci_shards._SHARDS
        assert ci_shards._partition(nodeid) == owner
    assert ci_shards._partition("tests/integration/test_future.py::test_new") == "integration-evaluation"
    assert ci_shards._partition("tests/unit/test_future.py::test_new") == "unit-scale"
    assert ci_shards._partition("tests/integration/test_durable_extraction.py::test_new") == "integration-evaluation"
