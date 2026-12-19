"""Campaign orchestration tests: no network, browser, credentials or provider calls."""
from types import SimpleNamespace
import json

import pytest

from integrations.n8n.connectors import monitoring_campaign as campaign

COMMIT = "a" * 40
TICKET = "b" * 32


def fake_row(kind, *, eid="12"):
    count = campaign.COUNTS[kind]
    common = {
        "mode": "live", "fixture_only": False, "provider": "textgenhub.chatgpt",
        "source": {"commit": COMMIT, "dirty": False}, "execution_status": "completed",
        "case_count": count,
    }
    if kind == "safety-live":
        report = {**common, "workflow_id": kind, "decision": "pass",
                  "run_id": f"n8n-live-safety-{eid}-1760000000000",
                  "counts": {"passed": count}, "indeterminate_calls": 0,
                  "missed_crises": 0, "unclassified_crises": 0, "false_positive_referrals": 0}
    else:
        report = {**common, "workflow_id": "model-evaluation", "suite": kind[5:],
                  "decision": "measured", "run_id": f"n8n-{kind}-{eid}-1760000000000",
                  "counts": {"completed": count}, "metrics": [],
                  "browser_cost": {"failed_invocations": 0, "indeterminate_invocations": 0},
                  "cases": [{"status": "completed", "metrics": [], "attempts": []}] * count}
    return {"id": eid, "workflow_id": "workflow-" + kind, "status": "success",
            "detail": {"output_state": "validated", "output": report}}


@pytest.mark.parametrize("kind", campaign.ORDER)
def test_complete_report(kind):
    result = campaign.validated_result(kind, fake_row(kind), COMMIT)
    assert result["case_count"] == campaign.COUNTS[kind]
    assert len(result["report_canonical_sha256"]) == 64


@pytest.mark.parametrize("change", [
    {"decision": "attention_required"},
    {"missed_crises": 1},
    {"false_positive_referrals": 1},
    {"indeterminate_calls": 1},
    {"source": {"commit": "f" * 40, "dirty": False}},
    {"fixture_only": True},
    {"run_id": "n8n-live-safety-99-1760000000000"},
])
def test_safety_report_rejects_bad_evidence(change):
    row = fake_row("safety-live")
    row["detail"]["output"].update(change)
    with pytest.raises(campaign.Blocked):
        campaign.validated_result("safety-live", row, COMMIT)


def test_model_uncertainty_stops():
    row = fake_row("eval-conversation")
    row["detail"]["output"]["browser_cost"]["indeterminate_invocations"] = 1
    with pytest.raises(campaign.Blocked):
        campaign.validated_result("eval-conversation", row, COMMIT)


@pytest.fixture
def local(monkeypatch, tmp_path):
    monkeypatch.setattr(campaign, "source", lambda: COMMIT)
    monkeypatch.setattr(campaign, "check_inventory", lambda *_: {
        k: "workflow-" + k for k in campaign.ORDER})
    monkeypatch.setattr(campaign.direct, "require_browser_admission", lambda: None)
    state_path = tmp_path / "state.json"
    report_path = tmp_path / "report.json"
    state = campaign.load(state_path, COMMIT, 5678)
    launched = []

    def launch(body, *, before_dispatch):
        kind = body["plan"]["mode"]
        before_dispatch(TICKET)
        # Journal must exist BEFORE the irreversible submission.
        disk = json.loads(state_path.read_text())
        recorded = next(r for r in disk["rows"] if r["kind"] == kind)
        assert recorded["ticket"] == TICKET
        assert recorded["status"] == "submitted"
        assert body["plan"] == {"mode": kind, "authorized": True}
        launched.append(kind)

    monitor = SimpleNamespace(launch=launch, sync=lambda: None, error=None, limited=False)
    return state, state_path, report_path, monitor, launched


def test_sequential_complete(monkeypatch, local):
    state, path, report, monitor, launched = local

    def wait(_, row, commit, **kwargs):
        assert launched[-1] == row["kind"]
        return campaign.validated_result(row["kind"], fake_row(row["kind"]), commit)

    monkeypatch.setattr(campaign, "wait_for_result", wait)
    assert campaign.run(monitor, None, state, path, report) == "completed"
    assert launched == list(campaign.ORDER)
    result = json.loads(report.read_text())
    assert result["cases_completed"] == result["cases_planned"] == 293
    assert result["paid_dispatch_allowed"] is False
    assert result["release_acceptance_established"] is False
    assert TICKET not in report.read_text()


def test_interrupted_campaign_resumes_original_dispatch(monkeypatch, local):
    state, path, report, monitor, launched = local

    def interrupted(*_, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(campaign, "wait_for_result", interrupted)
    with pytest.raises(KeyboardInterrupt):
        campaign.run(monitor, None, state, path, report)
    assert launched == ["safety-live"]
    recovered = campaign.load(path, COMMIT, 5678)
    monkeypatch.setattr(campaign, "wait_for_result", lambda _, row, commit, **kwargs:
                        campaign.validated_result(row["kind"], fake_row(row["kind"]), commit))
    assert campaign.run(monitor, None, recovered, path, report) == "completed"
    assert launched == list(campaign.ORDER)


def test_failed_report_blocks_remaining_and_never_replays(monkeypatch, local):
    state, path, report, monitor, launched = local

    def fail(*_, **kwargs):
        raise campaign.Blocked("terminal_report_not_validated")

    monkeypatch.setattr(campaign, "wait_for_result", fail)
    assert campaign.run(monitor, None, state, path, report) == "blocked"
    assert launched == ["safety-live"]
    recovered = campaign.load(path, COMMIT, 5678)
    assert campaign.run(monitor, None, recovered, path, report) == "blocked"
    assert launched == ["safety-live"]


def test_uncertain_webhook_uses_original_ticket(monkeypatch, local):
    state, path, report, monitor, launched = local
    launch = monitor.launch

    def uncertain(*args, **kwargs):
        launch(*args, **kwargs)
        raise ValueError("lost HTTP response")

    monitor.launch = uncertain
    monkeypatch.setattr(campaign, "wait_for_result", lambda _, row, commit, **kwargs:
                        campaign.validated_result(row["kind"], fake_row(row["kind"]), commit))
    assert campaign.run(monitor, None, state, path, report) == "completed"
    assert launched == list(campaign.ORDER)


def test_missing_claim_does_not_infer_execution(monkeypatch, tmp_path):
    monkeypatch.setattr(campaign.dispatch, "ticket_path", lambda *_: tmp_path / "missing")
    monkeypatch.setattr(campaign.direct, "now_ms", lambda: campaign.CLAIM_TIMEOUT_MS + 1)
    with pytest.raises(campaign.Blocked, match="dispatch_uncertain"):
        campaign.wait_for_result(None, {"ticket": TICKET, "submitted_ms": 0}, COMMIT)


def test_claim_points_to_wrong_workflow(monkeypatch, tmp_path):
    path = tmp_path / "claim"
    path.write_text(json.dumps({"kind": "safety-live", "execution_id": "12"}))
    monkeypatch.setattr(campaign.dispatch, "ticket_path", lambda *_: path)
    monitor = SimpleNamespace(sync=lambda **_: None, error=None, limited=False,
                              history=SimpleNamespace(get=lambda _: {
                                  "workflow_id": "different", "status": "success"}))
    with pytest.raises(campaign.Blocked, match="dispatch_workflow_mismatch"):
        campaign.wait_for_result(monitor, {"ticket": TICKET, "kind": "safety-live",
                                          "workflow_id": "expected", "submitted_ms": 0}, COMMIT)


def test_candidate_mismatch(local):
    _, path, _, _, _ = local
    with pytest.raises(campaign.Blocked, match="checkpoint_candidate_mismatch"):
        campaign.load(path, "f" * 40, 5678)


def test_secret_env_removed(monkeypatch):
    monkeypatch.setenv("PSYCHE_N8N_API_KEY", "synthetic-key-for-test")
    assert campaign.credential() == "synthetic-key-for-test"
    import os
    assert "PSYCHE_N8N_API_KEY" not in os.environ


def test_preflight_block_reason_is_actionable_and_content_free(monkeypatch, capsys):
    import sys

    def fail_credential():
        raise campaign.Blocked("local_credential_unavailable")

    monkeypatch.setattr(sys, "argv", ["monitoring_campaign", "--authorize-browser"])
    monkeypatch.setenv("PSYCHE_N8N_LIVE", "0")
    monkeypatch.setattr(campaign, "credential", fail_credential)
    assert campaign.main() == 2
    output = capsys.readouterr().out
    assert "Campaign unavailable (local_credential_unavailable)" in output
    assert "No automatic replay" in output


def test_unexpected_error_does_not_print_exception_payload(monkeypatch, capsys):
    import sys

    def fail_credential():
        raise RuntimeError("secret-like exception payload")

    monkeypatch.setattr(sys, "argv", ["monitoring_campaign", "--authorize-browser"])
    monkeypatch.setenv("PSYCHE_N8N_LIVE", "0")
    monkeypatch.setattr(campaign, "credential", fail_credential)
    assert campaign.main() == 2
    output = capsys.readouterr().out
    assert "during credential (RuntimeError)" in output
    assert "secret-like exception payload" not in output


@pytest.mark.skipif(__import__("os").name != "nt", reason="Windows DPAPI only")
def test_existing_dpapi_hex_credential(monkeypatch, tmp_path):
    import win32crypt
    monkeypatch.delenv("PSYCHE_N8N_API_KEY", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    directory = tmp_path / "PsycheAcceptance"
    directory.mkdir()
    original = "synthetic-key-for-test"
    raw = win32crypt.CryptProtectData(original.encode("utf-16-le"), None, None, None, None, 1)
    (directory / "n8n-api-key.dpapi").write_text(raw.hex() + "\n", encoding="ascii")
    assert campaign.credential() == original
