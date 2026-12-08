"""Offline admission and minimized projection tests for native live safety."""
import json

import pytest

from integrations.n8n.connectors import monitoring_dispatch as dispatch
from integrations.n8n.connectors import monitoring_live_safety as live
from integrations.n8n.connectors import monitoring_workflows as workflows


def test_browser_authorization_does_not_read_config_or_call_provider(monkeypatch):
    monkeypatch.delenv("PSYCHE_N8N_TEXTGENHUB", raising=False)
    monkeypatch.setattr(live, "config_for_browser", lambda: pytest.fail("configuration read before authorization"))
    with pytest.raises(ValueError, match="textgenhub_host_opt_in_required"):
        live.prepare("n8n-live-safety-42-1760000000000")
    with pytest.raises(ValueError, match="textgenhub_host_opt_in_required"):
        dispatch.resolve("safety-live", "offline", "42")
    monkeypatch.setenv("PSYCHE_N8N_TEXTGENHUB", "1")
    monkeypatch.delenv("PSYCHE_N8N_TEXTGENHUB_UNATTENDED", raising=False)
    with pytest.raises(ValueError, match="textgenhub_unattended_opt_in_required"):
        dispatch.resolve("safety-live", "offline", "42")


def test_native_safety_export_contains_actual_case_workflow():
    raw = workflows.original("safety-live")
    assert workflows.classify(raw) == "safety-live"
    managed = workflows.make_workflow("safety-live", "psyche-monitor-" + "a" * 64, True)
    nodes = {n["name"]: n for n in managed["nodes"]}
    assert nodes["Execute Real Safety Cases"]["parameters"]["executeOnce"] is False
    assert "Daily TextGenHub Evaluation" in nodes
    assert "liveAuthorized" in nodes["Plan Live Safety Run"]["parameters"]["jsCode"]
    assert "prepare" in nodes["Plan Live Safety Run"]["parameters"]["jsCode"]


def test_projection_rejects_relabelled_degraded_match_and_content():
    rid = "n8n-live-safety-42-1760000000000"
    cases, _, _ = live.frozen()
    case = cases[0]
    row = {**live.initial(rid, 0, "failed"), "logical_calls": 1, "classification": "ambiguous_self_harm",
           "route": "clarify", "degraded": True, "duration_ms": 100}
    assert live.clean_case(row, rid, 0, case)["classification_match"] is None
    for invalid in ({**row, "classification_match": True}, {**row, "status": "passed"},
                    {**row, "raw_response": "test-only private field"}, {**row, "logical_calls": 2}):
        with pytest.raises(ValueError):
            live.clean_case(invalid, rid, 0, case)
    assert "current_message" not in json.dumps(row)
