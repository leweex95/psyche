import pytest

from integrations.n8n.connectors.monitoring_local import build_direct_plan

RUN_ID = "n8n-local-123456abcdef-1760000000000"


def test_dashboard_pilot_is_one_fixed_generation_call():
    plan = build_direct_plan({"mode": "deepseek-pilot", "authorized": True}, RUN_ID, allow_live=True)
    assert plan["profiles"] == [{"id": "deepseek-flash", "provider": "deepseek",
                                 "model": "deepseek-flash", "thinking": False}]
    assert plan["probes"] == ["generation"]
    assert plan["repetitions"] == plan["max_logical_probes"] == 1
    assert plan["max_output_tokens"] == 64


@pytest.mark.parametrize("body", [
    {"mode": "deepseek-pilot", "authorized": False},
    {"mode": "deepseek-pilot", "authorized": True, "repetitions": 2},
    {"mode": "live", "authorized": True},
])
def test_dashboard_pilot_rejects_overrides(body):
    with pytest.raises(ValueError):
        build_direct_plan(body, RUN_ID, allow_live=True)


def test_dashboard_pilot_requires_host_opt_in():
    with pytest.raises(ValueError):
        build_direct_plan({"mode": "deepseek-pilot", "authorized": True}, RUN_ID, allow_live=False)


def test_inventory_checks_published_definition_without_overwriting_draft():
    import copy
    from integrations.n8n.connectors import monitoring_direct as direct
    from integrations.n8n.connectors import monitoring_workflows as definitions

    published = definitions.make_workflow("eval-conversation-r1", "psyche-monitor-" + "a" * 64, False)
    digest = definitions.fingerprint(published)
    draft = copy.deepcopy(published)
    draft["nodes"][0]["name"] += " draft"
    draft.update(id="abc", active=True, activeVersion=published)

    class History:
        def registration(self):
            return {"eval-conversation-r1": {"id": "abc", "fingerprint": digest, "schedule": False}}

        def observe_versions(self, rows):
            pass

    monitor = direct.Monitor.__new__(direct.Monitor)
    monitor.history = History()
    assert monitor.inventory([draft])["abc"]["managed"] is False
    draft["activeVersion"] = copy.deepcopy(published)
    draft["activeVersion"]["nodes"][0]["name"] += " changed"
    assert monitor.inventory([draft])["abc"]["managed"] is False
