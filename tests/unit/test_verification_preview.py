from integrations.n8n.connectors import monitoring_local as local


def test_preview_matches_authorized_probe_count():
    for mode, count in (("deepseek-pilot", 1), ("deepseek-full", 3)):
        plan = local.preview_plan({"mode": mode, "authorized": True}, allow_live=True)
        assert len(plan["probes"]) == plan["max_logical_probes"] == count
