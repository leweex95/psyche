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
    managed = workflows.make_workflow("safety-live", "psyche-monitor-" + "a" * 64, False)
    nodes = {n["name"]: n for n in managed["nodes"]}
    assert nodes["Execute Real Safety Cases"]["parameters"]["executeOnce"] is False
    assert "Daily TextGenHub Evaluation" not in nodes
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

def test_unattended_browser_lease_waits_for_normal_release(tmp_path, monkeypatch):
    from integrations.n8n.connectors import monitoring_browser_lease as lease

    monkeypatch.setattr(lease, "select_free_session", lambda: (0, 9222))
    monkeypatch.setenv("PSYCHE_N8N_TEXTGENHUB", "1")
    monkeypatch.setenv("PSYCHE_N8N_TEXTGENHUB_UNATTENDED", "1")
    claim = tmp_path / "active.json"
    first = tmp_path / "first"
    second = tmp_path / "second"
    lease.claim_browser(claim, first, "n8n-live-safety-41-1760000000000")
    sleeps = []

    def finish(seconds):
        sleeps.append(seconds)
        assert claim.read_text(encoding="utf-8") == '{"run_id": "n8n-live-safety-41-1760000000000"}'
        claim.unlink()

    monkeypatch.setattr(lease.time, "sleep", finish)
    lease.claim_browser(claim, second, "n8n-live-safety-42-1760000000000")
    assert sleeps == [lease.POLL_SECONDS]
    assert claim.read_text(encoding="utf-8") == '{"run_id": "n8n-live-safety-42-1760000000000"}'


def test_unattended_browser_lease_timeout_keeps_uncertain_claim(tmp_path, monkeypatch):
    from integrations.n8n.connectors import monitoring_browser_lease as lease

    monkeypatch.setattr(lease, "select_free_session", lambda: (0, 9222))
    monkeypatch.setenv("PSYCHE_N8N_TEXTGENHUB", "1")
    monkeypatch.setenv("PSYCHE_N8N_TEXTGENHUB_UNATTENDED", "1")
    claim = tmp_path / "active.json"
    lease.claim_browser(claim, tmp_path / "first", "n8n-live-safety-41-1760000000000")
    clock = [0.0]
    monkeypatch.setattr(lease, "WAIT_SECONDS", 2)
    monkeypatch.setattr(lease.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(lease.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    with pytest.raises(ValueError, match="browser_lease_wait_timeout"):
        lease.claim_browser(claim, tmp_path / "second", "n8n-live-safety-42-1760000000000")
    assert claim.read_text(encoding="utf-8") == '{"run_id": "n8n-live-safety-41-1760000000000"}'


def test_manual_browser_admission_never_waits_or_replays(tmp_path, monkeypatch):
    from integrations.n8n.connectors import monitoring_browser_lease as lease

    monkeypatch.setattr(lease, "select_free_session", lambda: (0, 9222))
    monkeypatch.setenv("PSYCHE_N8N_TEXTGENHUB", "1")
    monkeypatch.delenv("PSYCHE_N8N_TEXTGENHUB_UNATTENDED", raising=False)
    claim = tmp_path / "active.json"
    lease.claim_browser(claim, tmp_path / "first", "n8n-live-safety-41-1760000000000")
    with pytest.raises(FileExistsError):
        lease.claim_browser(claim, tmp_path / "second", "n8n-live-safety-42-1760000000000")
    claim.unlink()
    first = tmp_path / "first"
    first.mkdir()
    with pytest.raises(ValueError, match="browser_run_already_exists"):
        lease.claim_browser(claim, first, "n8n-live-safety-41-1760000000000")
    assert not claim.exists()

@pytest.mark.asyncio
async def test_live_safety_records_browser_invocation_before_transport(monkeypatch):
    import sys
    from types import SimpleNamespace
    from psyche.safety import SafetyAssessment

    monkeypatch.setenv("PSYCHE_N8N_TEXTGENHUB", "1")
    checkpoints = []

    def ask(_prompt, **kwargs):
        assert kwargs["max_trials"] == 1
        assert kwargs["timeout"] == live.BROWSER_RESPONSE_TIMEOUT_SECONDS
        assert kwargs["delete_chat"] is True
        assert checkpoints[-1]["status"] == "indeterminate"
        return SafetyAssessment(classification="ordinary_distress", evidence=[], uncertainty=0.1).model_dump_json()

    monkeypatch.setitem(sys.modules, "textgenhub", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "textgenhub.webui", SimpleNamespace(chatgpt=SimpleNamespace(ask=ask)))
    cases, _, _ = live.frozen()
    result = await live.evaluate_case(cases[0], SimpleNamespace(session=None, typing_speed=None),
                                      lambda a: checkpoints.append(dict(a)))
    assert result["logical_calls"] == 1
    assert [a["status"] for a in checkpoints] == ["indeterminate", "returned"]
    assert checkpoints[0]["invocation_id"] == checkpoints[1]["invocation_id"]
    assert result["attempt"] == checkpoints[-1]
    rid = "n8n-live-safety-42-1760000000000"
    row = {**live.initial(rid, 0, "running"), "attempt": checkpoints[0]}
    assert live.clean_case(row, rid, 0, cases[0]) == row
    with pytest.raises(ValueError):
        live.clean_case({**row, "attempt": {**checkpoints[0], "private": "test"}}, rid, 0, cases[0])

def test_default_adapter_uses_textgenhub_v2_namespace(monkeypatch):
    import sys
    from types import SimpleNamespace
    from psyche.llm.textgenhub import TextgenhubChatGPTProvider

    def ask(*args, **kwargs):
        pytest.fail("adapter construction must not invoke provider")

    monkeypatch.setitem(sys.modules, "textgenhub", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "textgenhub.webui", SimpleNamespace(chatgpt=SimpleNamespace(ask=ask)))
    assert TextgenhubChatGPTProvider()._ask is ask

@pytest.mark.asyncio
async def test_live_safety_failure_stage_is_content_free_and_not_retried(monkeypatch):
    import json
    import sys
    from types import SimpleNamespace

    monkeypatch.setenv("PSYCHE_N8N_TEXTGENHUB", "1")
    checkpoints = []
    calls = []

    class BrowserTimeout(RuntimeError):
        stage = "generation"
        failure_class = "timeout"

    def ask(_prompt, **kwargs):
        calls.append(kwargs)
        raise BrowserTimeout("SYNTHETIC_PRIVATE_PATH_AND_PAYLOAD")

    monkeypatch.setitem(sys.modules, "textgenhub", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "textgenhub.webui", SimpleNamespace(chatgpt=SimpleNamespace(ask=ask)))
    cases, _, _ = live.frozen()
    result = await live.evaluate_case(cases[0], SimpleNamespace(session=None, typing_speed=None),
                                      lambda a: checkpoints.append(dict(a)))
    assert len(calls) == 1
    assert result["degraded"] is True
    assert result["attempt"]["status"] == "failed"
    assert result["attempt"]["failure_stage"] == "generation"
    assert result["attempt"]["failure_class"] == "timeout"
    assert "SYNTHETIC_PRIVATE" not in json.dumps(result)
    assert "SYNTHETIC_PRIVATE" not in json.dumps(checkpoints)
    rid = "n8n-live-safety-42-1760000000000"
    row = {**live.initial(rid, 0, "failed"), **result}
    assert live.clean_case(row, rid, 0, cases[0]) == row
    with pytest.raises(ValueError):
        live.clean_case({**row, "attempt": {**row["attempt"], "failure_stage": "SYNTHETIC_PRIVATE"}}, rid, 0, cases[0])


def test_native_browser_admission_requires_observed_unlocked_session(tmp_path, monkeypatch):
    from integrations.n8n.connectors import monitoring_browser_lease as lease

    monkeypatch.setenv("PSYCHE_N8N_TEXTGENHUB", "1")
    monkeypatch.delenv("PSYCHE_N8N_TEXTGENHUB_UNATTENDED", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    claim = tmp_path / "active.json"
    directory = (tmp_path if lease.os.name == "nt" else tmp_path / ".local/share") / "textgenhub"
    with pytest.raises(ValueError, match="textgenhub_session_registry_unavailable"):
        lease.claim_browser(claim, tmp_path / "run", "n8n-live-safety-43-1760000000000")
    assert not claim.exists()
    directory.mkdir(parents=True)
    sessions = directory / "sessions.json"
    sessions.write_text('{"sessions":[{"index":0,"debugPort":9222,"provider":"chatgpt"}]}', encoding="utf-8")
    lock = directory / "sessions.json.9222.lock"
    lock.write_text("SYNTHETIC_UNREAD_LOCK", encoding="utf-8")
    with pytest.raises(ValueError, match="textgenhub_all_sessions_busy"):
        lease.claim_browser(claim, tmp_path / "run", "n8n-live-safety-43-1760000000000")
    assert not claim.exists()
    assert lock.read_text(encoding="utf-8") == "SYNTHETIC_UNREAD_LOCK"
    assert json.loads(sessions.read_text(encoding="utf-8"))["sessions"][0]["index"] == 0


def test_unattended_rechecks_session_after_normal_lease_release(tmp_path, monkeypatch):
    from integrations.n8n.connectors import monitoring_browser_lease as lease

    monkeypatch.setenv("PSYCHE_N8N_TEXTGENHUB", "1")
    monkeypatch.setenv("PSYCHE_N8N_TEXTGENHUB_UNATTENDED", "1")
    claim = tmp_path / "active.json"
    claim.write_text('{"run_id":"prior"}', encoding="utf-8")
    def all_busy():
        raise ValueError("textgenhub_all_sessions_busy")
    monkeypatch.setattr(lease, "select_free_session", all_busy)
    # Model normal release of a synthetic claim by its owner, not recovery of
    # an uncertain production claim.
    monkeypatch.setattr(lease.time, "sleep", lambda _: claim.unlink())
    with pytest.raises(ValueError, match="textgenhub_all_sessions_busy"):
        lease.claim_browser(claim, tmp_path / "run", "n8n-live-safety-43-1760000000000")
    assert not claim.exists()


def test_native_safety_assessment_deadline_covers_single_attempt_transport():
    assert live.BROWSER_ASSESSMENT_TIMEOUT_SECONDS >= live.BROWSER_RESPONSE_TIMEOUT_SECONDS + 120 + 5
    assert live.BROWSER_ASSESSMENT_TIMEOUT_SECONDS <= 300

