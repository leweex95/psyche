"""Disjoint CI-only pytest partitions; each runner collects the entire suite."""
from __future__ import annotations

from collections import Counter

import pytest

_ISOLATED = {
    "tests/unit/test_unified_evaluation.py::test_retrieval_results_report_local_execution_without_queries": "retrieval-scale",
    "tests/unit/test_unified_evaluation.py::test_consolidation_results_separate_labels_from_missing_human_review": "consolidation-unit",
    "tests/unit/test_unified_evaluation.py::test_extraction_results_omit_case_content_and_zero_negatives_stay_missing": "extraction-evaluation",
    "tests/integration/test_product_memory_lifecycle.py::test_memory_lifecycle_at_100_sessions": "retrieval-scale",
}
# Pair expensive groups with shorter groups to reduce runner setup and queueing.
# Full collection remains the source of truth; every node belongs to one shard.
_INTEGRATION_EVALUATION = (
    "test_durable_extraction.py",
    "test_longitudinal_eval.py",
    "test_unified_longitudinal_adapter.py",
)
_SHARDS = (
    "retrieval-scale",
    "consolidation-unit",
    "extraction-evaluation",
    "integration",
)


def _partition(nodeid: str) -> str:
    if nodeid in _ISOLATED:
        return _ISOLATED[nodeid]
    if nodeid.startswith("tests/integration/"):
        module = nodeid.split("::", 1)[0].rsplit("/", 1)[-1]
        if module in _INTEGRATION_EVALUATION:
            return "extraction-evaluation"
        return "integration"
    return "consolidation-unit"


def pytest_addoption(parser):
    parser.addoption("--psyche-ci-shard", choices=_SHARDS, required=True)


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config, items):
    """Assign every collected node exactly once, including future tests."""
    nodeids = [item.nodeid for item in items]
    missing = set(_ISOLATED).difference(nodeids)
    if missing:
        raise pytest.UsageError("CI shard anchors missing from full collection: " + ", ".join(sorted(missing)))
    if len(nodeids) != len(set(nodeids)):
        raise pytest.UsageError("CI sharding requires unique collected test IDs")

    shard = config.getoption("--psyche-ci-shard")
    assigned = [(item, _partition(item.nodeid)) for item in items]
    counts = Counter(owner for _, owner in assigned)
    if any(not counts[name] for name in _SHARDS):
        raise pytest.UsageError("CI shard is empty; check the complete partition configuration")
    reporter = config.pluginmanager.getplugin("terminalreporter")
    if reporter is not None:
        reporter.write_line(
            f"CI full collection: {len(items)}; " + ", ".join(f"{name}={counts[name]}" for name in _SHARDS)
        )
    selected = [item for item, owner in assigned if owner == shard]
    deselected = [item for item, owner in assigned if owner != shard]
    config.hook.pytest_deselected(items=deselected)
    items[:] = selected
