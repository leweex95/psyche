import pytest


@pytest.fixture(autouse=True)
def isolated_daily_claims(request, monkeypatch, tmp_path):
    """Keep admission checks real and isolate test claims from the local ledger."""
    if request.node.path.name not in {
        "test_monitoring_model_selection.py", "test_n8n_verification_scope.py",
        "test_n8n_workflow.py", "test_n8n_model_evaluation.py",
        "test_n8n_live_safety.py", "test_n8n_daily_provider.py",
    }:
        return
    from integrations.n8n.connectors import monitoring_daily_claim as claims

    path = tmp_path / "daily-claims.sqlite3"
    claims.initialize([], path=path)
    monkeypatch.setattr(claims, "DB", path)
