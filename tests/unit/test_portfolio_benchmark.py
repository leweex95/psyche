import json
import pytest
from integrations.n8n.connectors import monitoring_workflows as workflows


def test_portfolio_install_is_canonical_inactive_and_unscheduled():
    workflow = workflows.make_workflow("portfolio-benchmark", "psyche-monitor-" + "a" * 64, False)
    assert workflows.classify(workflow) == "portfolio-benchmark"
    assert not any(n["type"].endswith(("webhook", "scheduleTrigger", "executeCommand")) for n in workflow["nodes"])
    assert workflows.fingerprint(workflow) == workflows.fingerprint(workflows.original("portfolio-benchmark"))
    with pytest.raises(ValueError):
        workflows.make_workflow("portfolio-benchmark", "psyche-monitor-" + "a" * 64, True)


def test_portfolio_modified_graph_is_not_trusted():
    workflow = workflows.original("portfolio-benchmark")
    workflow["nodes"][0]["parameters"]["unexpected"] = True
    assert workflows.classify(workflow) is None
