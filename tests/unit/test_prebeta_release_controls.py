"""Offline release control regressions. All data and ledger values are fixtures."""
from datetime import datetime, timezone, timedelta
import hashlib
import json
import subprocess
import zipfile

import pytest

from psyche.llm.errors import ProviderError
from scripts import prebeta_release as release, prebeta_host as host, prebeta_leak_scan as leak
from scripts import prebeta_recovery as recovery

IDENT = "a" * 64
PLAN = "b" * 64
RECEIPT = "c" * 64












def manifest():
    content = {"schema": 1, "repos": {k: {"commit": "a" * 40, "files": {"test": IDENT}} for k in release.REPOS},
               "python": "3.12.0", "installed_dependencies": {}}
    return {**content, "candidate_sha256": release.digest(content)}


def record(root, candidate, gate, criterion, scope, now, metrics=None):
    item = {"gate": gate, "criterion": criterion, "scope": scope, "candidate_sha256": candidate,
            "status": "passed"}
    body = json.dumps({**item, "metrics": metrics or {}}).encode()
    digest = hashlib.sha256(body).hexdigest()
    (root / (digest + ".json")).write_bytes(body)
    return {**item, "artifact_sha256": digest, "observed_at": now.isoformat(), "reviewed": True}


def test_readiness_requires_every_gate_current_hash_scope_and_local_artifact(tmp_path):
    m = manifest()
    now = datetime.now(timezone.utc)
    result = release.evaluate(m, [], artifact_root=tmp_path, now=now)
    assert result["decision"] == "NO-GO" and len(result["gates"]) == 27
    assert result["release_authorized"] is False
    row = record(tmp_path, m["candidate_sha256"], "D04", "mocked_transport", "controlled", now)
    assert release.evaluate(m, [row], artifact_root=tmp_path, now=now)["gates"]["D04"]["passed"]
    assert not release.evaluate(m, [row], now=now)["gates"]["D04"]["passed"]
    for change in ({"scope": "live"}, {"candidate_sha256": "f" * 64},
                   {"observed_at": (now - timedelta(days=15)).isoformat()}, {"reviewed": False}):
        assert not release.evaluate(m, [{**row, **change}], artifact_root=tmp_path, now=now)["gates"]["D04"]["passed"]
    with pytest.raises(ValueError):
        release.evaluate(m, [row, row], artifact_root=tmp_path, now=now)
    (tmp_path / (row["artifact_sha256"] + ".json")).write_text("tampered")
    assert not release.evaluate(m, [row], artifact_root=tmp_path, now=now)["gates"]["D04"]["passed"]


def test_fixture_reports_and_missing_paid_approval_cannot_pass(tmp_path):
    m = manifest()
    now = datetime.now(timezone.utc)
    rows = [record(tmp_path, m["candidate_sha256"], "D02", "nine_terminal_reports", "live", now,
                   {"genuine_reports": 8, "expected_reports": 9, "fixture_reports": 1, "uncertain_attempts": 0})]
    result = release.evaluate(m, rows, artifact_root=tmp_path, now=now)
    assert not result["gates"]["D02"]["passed"]
    assert result["gates"]["B06"]["criteria"]["paid_approval"] != "passed"


def test_ci_collector_uses_latest_exact_push_and_no_false_green():
    m = manifest()
    def get(path):
        if "/artifacts?" in path:
            return {"total_count": 1, "artifacts": [{"id": 12, "expired": False}]}
        repo = path.split("/")[3]
        key = next(k for k, (n, _) in release.REPOS.items() if n == repo)
        branch = release.REPOS[key][1]
        rows = [{"id": i + 1, "name": name, "head_sha": "a" * 40, "head_branch": branch, "event": "push",
                 "path": ".github/workflows/" + release.WORKFLOW_PATHS[name],
                 "workflow_id": release.WORKFLOW_IDS[name], "repository": {"full_name": "leweex95/" + repo},
                 "head_repository": {"full_name": "leweex95/" + repo},
                 "status": "completed", "conclusion": "success"} for i, name in enumerate(release.WORKFLOWS[key])]
        if key == "backend":
            rows += [{**rows[0], "id": 99, "conclusion": "failure"}, {**rows[0], "id": 100, "head_sha": "b" * 40}]
        return {"total_count": len(rows), "workflow_runs": rows}
    result = release.collect_ci(m, get)
    assert result["ci"]["backend"]["checks"]["run_id"] == 99
    assert not result["all_postmerge_workflows_passed"]
    assert result["provider_calls"] == 0


def test_pin_audit_reports_stale_cross_repo_versions(tmp_path, monkeypatch):
    roots = {k: tmp_path / k for k in release.REPOS}
    for path in roots.values():
        (path / ".github/workflows").mkdir(parents=True)
    commit = "a" * 40
    for name, count in (("browser-compat.yml", 1), ("private-worker.yml", 3)):
        import yaml
        (roots["pages"] / ".github/workflows" / name).write_text(yaml.safe_dump({"jobs": {
            str(i): {"steps": [{"with": {"repository": "leweex95/psyche", "ref": commit}}]} for i in range(count)}}))
    (roots["backend"] / ".github/workflows/monitoring-integrated.yml").write_text("inputs.frontend_sha || '" + commit + "'")
    (roots["backend"] / ".github/workflows/p1-dashboard-coverage.yml").write_text(f"FRONTEND_SHA: '{commit}'")
    runtime = "b" * 40
    (roots["textgenhub"] / ".github/workflows/psyche-browser-acceptance.yml").write_text(
        f"ref: '{runtime}'\npath: m9-preflight-x\nref: '{runtime}'\npath: m9-textgenhub-x\n"
        f"-cne '{runtime}'\n-cne '{runtime}'\nref: '{commit}'\npath: m9-psyche-x\n-cne '{commit}'")
    monkeypatch.setattr(release, "git", lambda *_: ".github/workflows/example.yml")
    assert release.pin_report(roots, manifest())["passed"]
    dashboard = roots["backend"] / ".github/workflows/p1-dashboard-coverage.yml"
    dashboard.write_text("FRONTEND_SHA: '" + "c" * 40 + "'")
    assert not release.pin_report(roots, manifest())["checks"]["dashboard_monitoring_pin"]
    dashboard.write_text(f"FRONTEND_SHA: '{commit}'")
    (roots["pages"] / ".github/workflows/browser-compat.yml").write_text("jobs: {}")
    assert not release.pin_report(roots, manifest())["passed"]


def test_inventory_current_managed_graphs_and_stale_template():
    from integrations.n8n.connectors import monitoring_workflows as defs
    rows = []
    regs = {}
    for kind in set(defs.EXPORTS) - {"provider-daily", "health-daily"}:
        capability = "psyche-monitor-" + IDENT
        graph = defs.make_workflow(kind, capability, kind in {"provider-daily", "health-daily"})
        graph.update(id=kind, active=True)
        rows.append(graph)
        regs[kind] = (kind, defs.fingerprint(graph), capability, 0)
    assert host.inventory(rows, regs, False)["matched"] == 16
    assert host.inventory(rows, regs, False)["passed"]
    assert host.inventory(rows, regs, True)["truncated"] is True
    assert not host.inventory(rows, regs, True)["passed"]
    assert host.inventory(rows, regs, False)["truncated"] is False
    rows[0]["nodes"][0]["parameters"]["unexpected"] = True
    regs[rows[0]["id"]] = (rows[0]["id"], defs.fingerprint(rows[0]), "psyche-monitor-" + IDENT, 0)
    assert not host.inventory(rows, regs, False)["passed"]


def test_synthetic_leak_scan_positive_and_negative_controls(tmp_path):
    marker = "synthetic-credential-marker-123"
    (tmp_path / "clean.log").write_text("safe")
    assert leak.scan(tmp_path, [marker])["passed"]
    with zipfile.ZipFile(tmp_path / "artifact.zip", "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("diagnostic.txt", marker.encode("utf-16-le"))
    result = leak.scan(tmp_path, [marker])
    assert not result["passed"] and result["matching_file_hashes"]
    assert marker not in json.dumps(result)


def test_restricted_adapters_and_monitoring_deny_before_dispatch(monkeypatch):
    from psyche.llm.cloud import OpenAICompatibleProvider
    from psyche.llm.textgenhub import TextgenhubChatGPTProvider
    monkeypatch.setenv("PSYCHE_RESTRICTED_BETA", "1")
    cloud = object.__new__(OpenAICompatibleProvider)
    with pytest.raises(ProviderError, match="Restricted"):
        cloud._check_external()
    text = object.__new__(TextgenhubChatGPTProvider)
    text._ask = lambda *_a, **_kw: pytest.fail("browser dispatched")
    with pytest.raises(ProviderError, match="Restricted"):
        text._call("synthetic")


def test_rollback_stages_prior_code_only_and_refuses_schema_change(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    def git(*args):
        return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()
    git("init")
    git("config", "user.email", "synthetic@example.invalid")
    git("config", "user.name", "Synthetic")
    migrations = repo / "src/psyche/storage/migrations.py"
    migrations.parent.mkdir(parents=True)
    migrations.write_text("same schema")
    (repo / "app.txt").write_text("previous")
    git("add", ".")
    git("commit", "-m", "previous")
    prior = git("rev-parse", "HEAD")
    (repo / "app.txt").write_text("current")
    git("add", ".")
    git("commit", "-m", "current")
    current = git("rev-parse", "HEAD")
    target = tmp_path / "staged"
    assert recovery.stage_rollback(repo, prior, target, tested_schema=15, current_schema=15)["staged"]
    assert (target / "app.txt").read_text() == "previous"
    assert git("rev-parse", "HEAD") == current
    migrations.write_text("changed schema")
    git("add", ".")
    git("commit", "-m", "schema change")
    with pytest.raises(ValueError, match="migrations_differ"):
        recovery.stage_rollback(repo, prior, tmp_path / "blocked", tested_schema=15, current_schema=15)


def test_live_monitor_prepares_without_monetary_authority(tmp_path, monkeypatch):
    from integrations.n8n.connectors import provider_benchmark as benchmark
    monkeypatch.delenv("PSYCHE_RESTRICTED_BETA", raising=False)
    monkeypatch.setenv("PSYCHE_N8N_LIVE", "1")
    monkeypatch.setattr(benchmark, "ROOT", tmp_path)
    monkeypatch.setattr(benchmark, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(benchmark, "git_metadata", lambda: {"commit": "a" * 40, "dirty": False})
    plan = {"run_id": "n8n-42-1760000000000", "mode": "live",
            "profiles": [{"id": "flash", "provider": "deepseek", "model": "deepseek-flash", "thinking": False}],
            "probes": ["generation"], "repetitions": 1, "max_logical_probes": 1, "max_output_tokens": 64,
            "timeout_seconds": 5, "baseline_run_id": None, "minimum_success_rate": 1, "max_p95_increase_percent": 30}
    assert benchmark.prepare(json.dumps(plan).encode().hex())["status"] == "prepared"
    monkeypatch.delenv("PSYCHE_N8N_LIVE")
    with pytest.raises(ValueError, match="live_environment_not_authorized"):
        benchmark.authorize_live()


def test_host_asset_hash_and_n8n_package_version(tmp_path):
    p = tmp_path / "model"
    p.write_bytes(b"synthetic asset")
    expected = hashlib.sha256(p.read_bytes()).hexdigest()
    assert host.verify_assets([p], [expected])
    assert not host.verify_assets([p], [])
    assert not host.verify_assets([p], ["f" * 64])
    cli = tmp_path / "n8n/bin/n8n"
    cli.parent.mkdir(parents=True)
    cli.write_text("synthetic CLI")
    package = cli.parent.parent / "package.json"
    package.write_text(json.dumps({"name": "n8n", "version": "2.8.4"}))
    assert host.n8n_version(cli)
    package.write_text(json.dumps({"name": "n8n", "version": "2.8.5"}))
    assert not host.n8n_version(cli)




def test_exact_candidate_ci_requires_paired_and_dashboard_evidence():
    m = manifest()
    omitted = {"Paired workspace focused checks", "P1 nine-suite dashboard contract acceptance"}

    def get(path):
        if "/artifacts?" in path:
            return {"total_count": 0, "artifacts": []}
        repo = path.split("/")[3]
        key = next(k for k, (name, _) in release.REPOS.items() if name == repo)
        rows = [{"id": i + 1, "name": name, "head_sha": "a" * 40,
                 "head_branch": release.REPOS[key][1], "event": "push",
                 "path": ".github/workflows/" + release.WORKFLOW_PATHS[name],
                 "workflow_id": release.WORKFLOW_IDS[name], "repository": {"full_name": "leweex95/" + repo},
                 "head_repository": {"full_name": "leweex95/" + repo},
                 "status": "completed", "conclusion": "success"}
                for i, name in enumerate(release.WORKFLOWS[key]) if name not in omitted]
        return {"total_count": len(rows), "workflow_runs": rows}

    result = release.collect_ci(m, get)
    assert not result["all_postmerge_workflows_passed"]
    for name in omitted:
        assert not result["ci"]["backend"][name]["passed"]


def test_collector_rejects_dynamic_codeql_and_wrong_workflow_identity():
    m = manifest()
    def get(path):
        if "/artifacts?" in path:
            return {"total_count": 0, "artifacts": []}
        repo = path.split("/")[3]
        key = next(k for k, (name, _) in release.REPOS.items() if name == repo)
        rows = [{"id": i + 1, "name": name, "head_sha": "a" * 40,
                 "head_branch": release.REPOS[key][1], "event": "push",
                 "path": ".github/workflows/" + release.WORKFLOW_PATHS[name],
                 "workflow_id": release.WORKFLOW_IDS[name], "repository": {"full_name": "leweex95/" + repo},
                 "head_repository": {"full_name": "leweex95/" + repo},
                 "status": "completed", "conclusion": "success"}
                for i, name in enumerate(release.WORKFLOWS[key]) if name != "Tests"]
        if key == "textgenhub":
            fake = {**rows[0], "name": "Tests", "id": 99,
                    "path": "dynamic/github-code-scanning/codeql", "event": "dynamic",
                    "workflow_id": 205090859}
            rows += [fake, {**fake, "id": 100, "event": "push"},
                     {**fake, "id": 101, "event": "push", "path": ".github/workflows/tests.yml"},
                     {**fake, "id": 102, "event": "push", "path": ".github/workflows/tests.yml",
                      "workflow_id": release.WORKFLOW_IDS["Tests"], "head_repository": {"full_name": "fork/textgenhub"}}]
        return {"total_count": len(rows), "workflow_runs": rows}
    result = release.collect_ci(m, get)
    assert not result["ci"]["textgenhub"]["Tests"]["passed"]
    assert result["ci"]["textgenhub"]["Tests"]["run_id"] is None
    assert not result["all_postmerge_workflows_passed"]


def test_acceptance_queue_separates_external_evidence_from_engineering(tmp_path):
    m = manifest()
    now = datetime.now(timezone.utc)
    rows = [record(tmp_path, m["candidate_sha256"], "D04", "mocked_transport", "controlled", now)]
    result = release.evaluate(m, rows, artifact_root=tmp_path, now=now)
    queue = result["outstanding_by_evidence_owner"]
    assert {"gate": "B09", "criterion": "machine_30_minutes", "scope": "physical", "state": "missing"} in queue["owner_and_participant"]
    assert {"gate": "B11", "criterion": "memory_thresholds", "scope": "independent", "state": "missing"} in queue["independent_reviewer"]
    assert not any(row["gate"] == "D04" for group in queue.values() for row in group)
    assert result["release_authorized"] is False
    assert result["paid_dispatch_allowed"] is False


def test_inventory_gate_requires_complete_pass_not_just_matched_count(tmp_path):
    m = manifest()
    now = datetime.now(timezone.utc)
    for metrics in ({"matched": 16, "expected": 16, "truncated": False, "passed": False},
                    {"matched": 16, "expected": 16, "truncated": True, "passed": True}):
        rows = [record(tmp_path, m["candidate_sha256"], "D01", "target_inventory", "host", now, metrics)]
        assert not release.evaluate(m, rows, artifact_root=tmp_path, now=now)["gates"]["D01"]["passed"]
    rows = [record(tmp_path, m["candidate_sha256"], "D01", "target_inventory", "host", now,
                   {"matched": 16, "expected": 16, "truncated": False, "passed": True})]
    assert release.evaluate(m, rows, artifact_root=tmp_path, now=now)["gates"]["D01"]["passed"]


def test_read_only_host_distinguishes_unavailable_and_failed():
    checks = {"managed_inventory": False, "legacy_ledgers_observed": False, "windows": True}
    states = host.evidence_states(checks, None, {"audit_complete": False})
    assert states["managed_inventory"] == states["legacy_ledgers_observed"] == "unavailable"
    assert states["windows"] == "passed"
    assert states["worker_revision"] == states["encrypted_workspace_recovery"] == "unavailable"
    observed = host.evidence_states(checks, {"passed": False}, {"audit_complete": True})
    assert observed["managed_inventory"] == observed["legacy_ledgers_observed"] == "failed"


def test_b09_requires_complete_physical_metrics_not_boolean_attestations():
    machine = {"elapsed_seconds": 1800, "machine_pass": True, "provider_calls": 0}
    assert not release.physical_voice_metrics("machine_30_minutes", machine)
    machine.update(phase_completed_turns=[2, 2], completed_turns=4, interruption_prefix_checks=2,
                   interruption_prefix_checks_passed=2, interrupted_prefix_checks_failed=0,
                   pipeline_errors=0, raw_audio_files=0)
    assert release.physical_voice_metrics("machine_30_minutes", machine)
    assert not release.physical_voice_metrics("machine_30_minutes", {**machine, "elapsed_seconds": float("inf")})
    assert not release.physical_voice_metrics("machine_30_minutes", {**machine, "completed_turns": 5})
    acoustic = {key: True for key in ("participant_confirmed", "english_recognition_playback",
                "hungarian_recognition_playback", "mixed_recognition_playback", "generation_interruption",
                "playback_interruption", "heard_prefix_persisted", "next_turn_capture", "echo_free_headphones",
                "encrypted_reopen", "disconnect_failure_and_recovery", "device_release", "fresh_process_restart")}
    acoustic.update(measurement_source="physical_acoustic", speech_end_ms=[500, 699],
                    interruption_stop_ms=[120, 249], first_audible_ms=[2000, 2100, 2600])
    assert release.physical_voice_metrics("acoustic_and_restart_review", acoustic)
    for change in ({"speech_end_ms": [700]}, {"interruption_stop_ms": []}, {"first_audible_ms": [2500]},
                   {"device_release": False}, {"measurement_source": "software"}, {"first_audible_ms": [True]}):
        assert not release.physical_voice_metrics("acoustic_and_restart_review", {**acoustic, **change})
    assert not release.physical_voice_metrics("acoustic_and_restart_review", {})




def test_candidate_observation_reuses_exact_manifest_and_distinguishes_drift(tmp_path, monkeypatch):
    candidate = manifest()
    candidate.pop("candidate_sha256")
    candidate.update(node="v22.1.0", python_distributions={"example": "1.0"},
                     installed_dependencies={key: "1.0" for key in
                         ("psyche-support", "openai", "cryptography", "websockets", "sqlcipher3-wheels", "textgenhub")})
    candidate["candidate_sha256"] = release.digest(candidate)
    path = tmp_path / "candidate.json"
    path.write_text(json.dumps(candidate))
    monkeypatch.setattr(release, "snapshot", lambda _: candidate)
    monkeypatch.setattr(release, "pin_report", lambda *_: {"passed": True})
    assert host.candidate_observation(path, {})["status"] == "passed"
    monkeypatch.setattr(release, "snapshot", lambda _: {**candidate, "python": "3.13.0"})
    assert host.candidate_observation(path, {})["status"] == "failed"
    assert host.candidate_observation(None, {})["status"] == "unavailable"



def test_host_synthetic_recovery_separates_unavailable_failure_and_success(monkeypatch):
    monkeypatch.setattr(host.sys, "platform", "win32")
    calls = []

    def fixture(root):
        assert root.is_dir() and not list(root.iterdir())
        calls.append(root)
        return {"passed": True, "restored_messages": 2, "provider_calls": 0}

    assert host.synthetic_recovery_observation(False, runner=fixture)["status"] == "unavailable"
    assert not calls
    assert host.synthetic_recovery_observation(True, runner=fixture)["status"] == "passed"
    assert not calls[0].exists()
    assert host.synthetic_recovery_observation(True, runner=lambda _: {})["status"] == "failed"
