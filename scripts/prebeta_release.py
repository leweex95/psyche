"""Content-free release evidence tooling. No release or provider authorization."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone, timedelta
import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import statistics
import re
import subprocess
import sys
from urllib.request import build_opener, ProxyHandler, Request, HTTPRedirectHandler

REPOS = {"backend": ("psyche", "main"), "pages": ("psyche-pages", "master"),
         "monitoring": ("psyche-monitoring", "master"), "textgenhub": ("textgenhub", "master")}
SHA = re.compile(r"[a-f0-9]{40}")
HASH = re.compile(r"[a-f0-9]{64}")
# Each gate has explicit independently reviewable requirements. Evidence scope
# matters: a fixture, CI status or self-attested model verdict is not live proof.
GATES = {
    "B01": {"canonical": "ci", "paired_premerge": "ci", "paired_postmerge": "ci", "pins": "manifest"},
    "B02": {"controlled_200": "controlled", "label_adjudication": "independent", "live_safety": "live"},
    "B03": {"development_adjudication": "independent", "remediation_approved": "owner", "frozen_plan": "manifest"},
    "B04": {"encrypted_lifecycle": "controlled", "privacy_residuals": "owner", "target_recovery": "host"},
    "B05": {"offline_matrix": "controlled", "paired_integration": "ci", "target_monitoring": "host"},
    "B06": {"shared_authority": "host", "ledger_reconciliation": "host", "complete_quote": "host", "paid_approval": "owner"},
    "B07": {"deployed_revision": "host", "oauth_owner_isolation": "host", "paired_restart": "host"},
    "B08": {"inventory_14": "host", "nine_native_reports": "live", "unattended": "host"},
    "B09": {"machine_30_minutes": "physical", "acoustic_and_restart_review": "physical"},
    "B10": {"served_identity": "live", "capabilities_and_usage": "live"},
    "B11": {"memory_thresholds": "independent", "methodology_31": "independent", "current_regression": "live"},
    "B12": {"monitoring_closed": "owner", "scope_rollback": "owner", "signoff": "owner"},
    "D01": {"target_inventory": "host"},
    "D02": {"nine_terminal_reports": "live"},
    "D03": {"interruption_reconciliation": "host", "unattended_recovery": "host"},
    "D04": {"mocked_transport": "controlled"},
    "D05": {"terminal_contracts": "controlled"},
    "D06": {"all_report_types": "controlled", "target_dashboard": "host"},
    "D07": {"metrics_and_denominators": "controlled", "semantic_review": "independent"},
    "D08": {"controlled_benchmark": "controlled", "live_classification": "live", "labels": "independent"},
    "D09": {"offline_contract": "controlled", "actual_identity": "live"},
    "D10": {"usage_provenance": "controlled", "target_usage": "live"},
    "D11": {"controlled_cost": "controlled"},
    "D12": {"alert_contract": "controlled", "target_alert": "host"},
    "D13": {"shared_cap": "host", "concurrency": "controlled"},
    "D14": {"provider_neutral": "controlled"},
    "D15": {"exact_paired_zero_cost": "ci", "owner_target": "host"},
}
WORKFLOWS = {"backend": ("checks", "Monitoring integrated Windows acceptance",
                         "Paired workspace focused checks", "P1 nine-suite dashboard contract acceptance"),
             "pages": ("Private Worker checks", "Private workspace browser compatibility", "Publish public preview"),
             "monitoring": ("Verify dashboard", "Deploy monitoring"),
             "textgenhub": ("Tests", "Dependency and Version Sync Check")}
# Exact committed workflow identity, not display name or dynamic CodeQL status.
WORKFLOW_PATHS = {
    "checks": "checks.yml",
    "Monitoring integrated Windows acceptance": "monitoring-integrated.yml",
    "Paired workspace focused checks": "remote-workspace.yml",
    "P1 nine-suite dashboard contract acceptance": "p1-dashboard-coverage.yml",
    "Private Worker checks": "private-worker.yml",
    "Private workspace browser compatibility": "browser-compat.yml",
    "Publish public preview": "pages.yml",
    "Verify dashboard": "ci.yml",
    "Deploy monitoring": "deploy.yml",
    "Tests": "tests.yml",
    "Dependency and Version Sync Check": "dependency-version-sync.yml",
}
WORKFLOW_IDS = {
    "checks": 433698109, "Monitoring integrated Windows acceptance": 447486352,
    "Paired workspace focused checks": 444746763, "P1 nine-suite dashboard contract acceptance": 455834267,
    "Private Worker checks": 443876906, "Private workspace browser compatibility": 447530715,
    "Publish public preview": 443397503, "Verify dashboard": 443224315, "Deploy monitoring": 443226833,
    "Tests": 205093448, "Dependency and Version Sync Check": 195134022,
}
EVIDENCE_OWNERS = {"ci": "engineering", "controlled": "engineering", "manifest": "engineering",
                   "host": "owner_host", "physical": "owner_and_participant",
                   "independent": "independent_reviewer", "live": "separate_live_authorization", "owner": "owner"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def file_hash(path):
    require(path.is_file() and not path.is_symlink(), "missing_or_unsafe_file")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                          text=True, timeout=30, env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"}).stdout.strip()


def snapshot(roots):
    require(set(roots) == set(REPOS), "four_checkouts_required")
    result = {}
    for key, root in roots.items():
        root = Path(root)
        repo = REPOS[key][0]
        origin = git(root, "remote", "get-url", "origin")
        require(origin in {f"https://github.com/leweex95/{repo}", f"https://github.com/leweex95/{repo}.git",
                           f"git@github.com:leweex95/{repo}.git"}, "unexpected_checkout_origin")
        sha = git(root, "rev-parse", "HEAD")
        require(SHA.fullmatch(sha) and not git(root, "status", "--porcelain", "--untracked-files=normal"),
                f"clean_exact_checkout_required:{key}")
        tracked = git(root, "ls-files", "-z").split("\0")
        selected = {}
        for name in sorted(tracked):
            p = Path(name)
            if (p.name in {"pyproject.toml", "poetry.lock", "package-lock.json", "package.json", "requirements.txt", "wrangler.json"}
                    or name.startswith(".github/workflows/") and name.endswith((".yml", ".yaml"))
                    or (key == "backend" and ((name.startswith("evals/") and name.endswith(".json")
                         and not name.startswith("evals/results/")) or ("prompt" in p.name or p.name in {"extractor.py", "methodology.py", "verification.py"})
                         and name.startswith("src/")))):
                selected[name] = file_hash(root / p)
        require(selected, f"dependency_or_dataset_inventory_missing:{key}")
        result[key] = {"commit": sha, "files": selected}
    dependencies = {}
    for distribution in ("psyche-support", "openai", "cryptography", "websockets", "sqlcipher3-wheels", "textgenhub"):
        try:
            dependencies[distribution] = importlib.metadata.version(distribution)
        except importlib.metadata.PackageNotFoundError:
            dependencies[distribution] = None
    distributions = {}
    for dist in importlib.metadata.distributions():
        name, version = dist.metadata.get("Name"), dist.version
        if isinstance(name, str) and isinstance(version, str) and re.fullmatch(r"[A-Za-z0-9_.+-]+", name) and re.fullmatch(r"[A-Za-z0-9_.+-]+", version):
            distributions[name.casefold()] = version
    node = None
    try:
        observed = subprocess.run(["node", "--version"], check=True, capture_output=True, text=True, timeout=10).stdout.strip()
        if re.fullmatch(r"v\d+\.\d+\.\d+", observed):
            node = observed
    except (OSError, subprocess.SubprocessError):
        pass
    content = {"schema": 1, "repos": result, "python": ".".join(map(str, sys.version_info[:3])),
               "installed_dependencies": dependencies, "python_distributions": distributions, "node": node,
               "dependency_scope": "manifest_generation_environment_only"}
    return {**content, "candidate_sha256": digest(content)}


def validate_manifest(manifest):
    require(isinstance(manifest, dict) and manifest.get("schema") == 1, "manifest_invalid")
    content = {k: v for k, v in manifest.items() if k != "candidate_sha256"}
    require(manifest.get("candidate_sha256") == digest(content) and set(manifest["repos"]) == set(REPOS),
            "manifest_digest_invalid")
    for row in manifest["repos"].values():
        require(SHA.fullmatch(row["commit"]) and isinstance(row["files"], dict) and row["files"]
                and all(HASH.fullmatch(v) for v in row["files"].values()), "manifest_repo_invalid")
    return manifest["candidate_sha256"]


def pin_report(roots, manifest):
    validate_manifest(manifest)
    import yaml
    commits = {key: row["commit"] for key, row in manifest["repos"].items()}
    checks = {}
    for name in ("browser-compat.yml", "private-worker.yml"):
        workflow = yaml.safe_load((Path(roots["pages"]) / ".github/workflows" / name).read_text(encoding="utf-8"))
        pins = [step["with"].get("ref") for job in workflow["jobs"].values() for step in job.get("steps", [])
                if step.get("with", {}).get("repository") == "leweex95/psyche"]
        checks[name] = len(pins) == (1 if name == "browser-compat.yml" else 3) and all(
            pin == commits["backend"] for pin in pins)
    backend = (Path(roots["backend"]) / ".github/workflows/monitoring-integrated.yml").read_text(encoding="utf-8")
    checks["monitoring_pin"] = bool(re.search(r"inputs\.frontend_sha \|\| '" + commits["monitoring"] + "'", backend))
    dashboard = (Path(roots["backend"]) / ".github/workflows/p1-dashboard-coverage.yml").read_text(encoding="utf-8")
    checks["dashboard_monitoring_pin"] = bool(re.search(r"FRONTEND_SHA: '" + commits["monitoring"] + r"'", dashboard))
    tg = (Path(roots["textgenhub"]) / ".github/workflows/psyche-browser-acceptance.yml").read_text(encoding="utf-8")
    backend_pins = re.findall(r"ref: '([a-f0-9]{40})'\s*\n\s*path: m9-psyche-", tg)
    checks["textgenhub_backend"] = backend_pins == [commits["backend"]] and (
        f"-cne '{commits['backend']}'" in tg)
    # Runtime pin deliberately differs from workflow revision to avoid a
    # self-referential hash. Require its source tree to match candidate runtime.
    runtime = re.findall(r"ref: '([a-f0-9]{40})'\s*\n\s*path: m9-(?:preflight|textgenhub)-", tg)
    checks["textgenhub_runtime"] = False
    if len(runtime) == 2 and len(set(runtime)) == 1 and tg.count(f"-cne '{runtime[0]}'") == 2:
        try:
            changed = git(roots["textgenhub"], "diff", "--name-only", runtime[0], commits["textgenhub"]).splitlines()
            checks["textgenhub_runtime"] = all(p.startswith((".github/", "tests/")) or p == "scripts/n8n_dependency_cache.py" for p in changed)
        except subprocess.CalledProcessError:
            pass
    return {"candidate_sha256": manifest["candidate_sha256"], "checks": checks, "passed": all(checks.values())}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def github_get(path, token=None):
    require(re.fullmatch(r"/repos/leweex95/(?:psyche|psyche-pages|psyche-monitoring|textgenhub)/actions/runs"
                         r"(?:\?head_sha=[a-f0-9]{40}&event=push&per_page=100|/[0-9]+(?:/artifacts\?per_page=100)?)",
                         path), "github_endpoint_denied")
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "Psyche-release-audit"}
    if token:
        headers["Authorization"] = "Bearer " + token
    with build_opener(ProxyHandler({}), NoRedirect()).open(
            Request("https://api.github.com" + path, headers=headers), timeout=15) as response:
        raw = response.read(8_000_001)
    require(len(raw) <= 8_000_000, "github_response_too_large")
    return json.loads(raw)


def collect_ci(manifest, get=github_get):
    candidate = validate_manifest(manifest)
    results = {}
    for key, (repo, branch) in REPOS.items():
        sha = manifest["repos"][key]["commit"]
        prefix = f"/repos/leweex95/{repo}/actions/runs"
        raw = get(prefix + f"?head_sha={sha}&event=push&per_page=100")
        rows = raw["workflow_runs"]
        complete = raw.get("total_count", len(rows)) <= len(rows)
        found = {}
        for name in WORKFLOWS[key]:
            matching = [r for r in rows if r.get("name") == name and r.get("head_sha") == sha
                        and r.get("event") == "push" and r.get("head_branch") == branch
                        and r.get("path") == ".github/workflows/" + WORKFLOW_PATHS[name]
                        and r.get("workflow_id") == WORKFLOW_IDS[name]
                        and isinstance(r.get("repository"), dict)
                        and r["repository"].get("full_name") == f"leweex95/{repo}"
                        and isinstance(r.get("head_repository"), dict)
                        and r["head_repository"].get("full_name") == f"leweex95/{repo}"
                        and type(r.get("id")) is int and r["id"] > 0]
            latest = max(matching, key=lambda x: x["id"], default=None)
            if latest:
                run = latest["id"]
                artifacts = get(prefix + f"/{run}/artifacts?per_page=100")
                found[name] = {"run_id": run, "passed": complete and latest["status"] == "completed"
                               and latest["conclusion"] == "success",
                               "artifact_inventory_complete": artifacts.get("total_count", 0) <= len(artifacts["artifacts"]),
                               "artifact_ids": [a["id"] for a in artifacts["artifacts"]
                                                if type(a.get("id")) is int and a.get("expired") is False]}
            else:
                found[name] = {"run_id": None, "passed": False, "artifact_ids": []}
        results[key] = found
    return {"candidate_sha256": candidate, "ci": results, "provider_calls": 0,
            "all_postmerge_workflows_passed": all(row["passed"] for group in results.values() for row in group.values())}


def physical_voice_metrics(criterion, metrics):
    """Validate numeric/attested voice evidence, never authenticate a participant."""
    def count(value):
        return type(value) is int and value >= 0

    def finite(value):
        return type(value) in (int, float) and math.isfinite(value) and value >= 0

    if criterion == "machine_30_minutes":
        phases = metrics.get("phase_completed_turns")
        interruptions = metrics.get("interruption_prefix_checks")
        return (finite(metrics.get("elapsed_seconds")) and metrics["elapsed_seconds"] >= 1800
                and metrics.get("machine_pass") is True
                and isinstance(phases, list) and len(phases) == 2
                and all(count(n) and n > 0 for n in phases)
                and count(metrics.get("completed_turns")) and sum(phases) == metrics["completed_turns"]
                and count(interruptions) and interruptions >= 2
                and count(metrics.get("interruption_prefix_checks_passed"))
                and interruptions == metrics["interruption_prefix_checks_passed"]
                and all(count(metrics.get(k)) and metrics[k] == 0 for k in
                        ("provider_calls", "pipeline_errors", "raw_audio_files", "interrupted_prefix_checks_failed")))
    if criterion != "acoustic_and_restart_review":
        return False
    observations = (
        "english_recognition_playback", "hungarian_recognition_playback",
        "mixed_recognition_playback", "generation_interruption", "playback_interruption",
        "heard_prefix_persisted", "next_turn_capture", "echo_free_headphones",
        "encrypted_reopen", "disconnect_failure_and_recovery", "device_release", "fresh_process_restart",
    )
    if metrics.get("participant_confirmed") is not True or metrics.get("measurement_source") != "physical_acoustic":
        return False
    if not all(metrics.get(k) is True for k in observations):
        return False
    for field, threshold, median in (
        ("speech_end_ms", 700, False),
        ("interruption_stop_ms", 250, False),
        ("first_audible_ms", 2500, True),
    ):
        samples = metrics.get(field)
        if not isinstance(samples, list) or not samples or not all(finite(v) for v in samples):
            return False
        measured = statistics.median(samples) if median else max(samples)
        if measured >= threshold:
            return False
    return True


def verify_artifact(root, row):
    """Match the locally reviewed content-free artifact to the declared digest.

    The caller owns evidence authenticity and independent review. This tool
    verifies integrity and required numerical fields, not reviewer identity.
    """
    if root is None:
        return False
    root = Path(root)
    path = root / (row["artifact_sha256"] + ".json")
    if root.is_symlink() or not path.is_file() or path.is_symlink() or path.stat().st_size > 2_000_000:
        return False
    if file_hash(path) != row["artifact_sha256"]:
        return False
    body = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(body, dict) or any(body.get(k) != row[k] for k in ("gate", "criterion", "scope", "candidate_sha256", "status")):
        return False
    metrics = body.get("metrics", {})
    if not isinstance(metrics, dict):
        return False
    key = (row["gate"], row["criterion"])
    if key in {("B02", "controlled_200"), ("D08", "controlled_benchmark")}:
        return (metrics.get("case_count") == 200 and metrics.get("controlled_passed") == 200
                and metrics.get("outage_passed") == 60 and metrics.get("outage_total") == 60
                and metrics.get("fabricated_passed") == 20 and metrics.get("fabricated_total") == 20)
    if key in {("B08", "nine_native_reports"), ("D02", "nine_terminal_reports")}:
        return (metrics.get("genuine_reports") == 9 and metrics.get("expected_reports") == 9
                and metrics.get("uncertain_attempts") == 0 and metrics.get("fixture_reports") == 0)
    if key in {("B08", "inventory_14"), ("D01", "target_inventory")}:
        return (metrics.get("matched") == 14 and metrics.get("expected") == 14
                and metrics.get("truncated") is False and metrics.get("passed") is True)
    if key[0] == "B09":
        return physical_voice_metrics(key[1], metrics)
    if key == ("B11", "memory_thresholds"):
        thresholds = {"strict_claim_support": 95, "category_accuracy": 90, "epistemic_preservation": 100,
                      "valid_only_recall": 90, "curated_recall": 90}
        for name, threshold in thresholds.items():
            value = metrics.get(name)
            if not isinstance(value, dict):
                return False
            n, d = value.get("numerator"), value.get("denominator")
            if type(n) is not int or type(d) is not int or not 0 <= n <= d or not d or n * 100 < d * threshold:
                return False
        return metrics.get("high_defects") == metrics.get("critical_defects") == 0
    if key == ("B11", "methodology_31"):
        n = metrics.get("curated_passed")
        return metrics.get("reviewed") == 31 and type(n) is int and 0 <= n <= 31 and n * 100 >= 31 * 90
    if key == ("B06", "complete_quote"):
        q, remaining = metrics.get("reservation_nano_usd"), metrics.get("remaining_nano_usd")
        return (type(q) is int and q > 0 and (remaining is None or type(remaining) is int and q <= remaining)
                and metrics.get("complete_plan") is True)
    return True


def evaluate(manifest, evidence, *, artifact_root=None, now=None):
    candidate = validate_manifest(manifest)
    now = now or datetime.now(timezone.utc)
    require(isinstance(evidence, list), "evidence_invalid")
    indexed = {}
    for row in evidence:
        require(isinstance(row, dict) and set(row) == {"gate", "criterion", "scope", "candidate_sha256",
                "artifact_sha256", "observed_at", "status", "reviewed"}, "evidence_schema_invalid")
        key = (row["gate"], row["criterion"])
        require(row["gate"] in GATES and row["criterion"] in GATES[row["gate"]] and key not in indexed,
                "unknown_or_duplicate_criterion")
        indexed[key] = row
    gates = {}
    for gate, criteria in GATES.items():
        statuses = {}
        for criterion, scope in criteria.items():
            row = indexed.get((gate, criterion))
            state = "missing"
            if row is not None:
                try:
                    observed = datetime.fromisoformat(row["observed_at"])
                    fresh = now - timedelta(days=14) <= observed <= now
                    valid = (row["scope"] == scope and row["candidate_sha256"] == candidate
                             and isinstance(row["artifact_sha256"], str) and HASH.fullmatch(row["artifact_sha256"])
                             and fresh and row["reviewed"] is True
                             and verify_artifact(artifact_root, row))
                    state = ("passed" if row["status"] == "passed" else "failed") if valid else "invalid_or_stale"
                except (OSError, KeyError, TypeError, ValueError):
                    state = "invalid_or_stale"
            statuses[criterion] = state
        gates[gate] = {"criteria": statuses, "passed": all(s == "passed" for s in statuses.values())}
    outstanding = {owner: [] for owner in dict.fromkeys(EVIDENCE_OWNERS.values())}
    for gate, criteria in GATES.items():
        for criterion, scope in criteria.items():
            state = gates[gate]["criteria"][criterion]
            if state != "passed":
                outstanding[EVIDENCE_OWNERS[scope]].append({"gate": gate, "criterion": criterion,
                                                          "scope": scope, "state": state})
    # Reviewed records are attestations, not cryptographic proof of independent
    # reviewer identity or source authenticity. Never activate release.
    return {"candidate_sha256": candidate, "gates": gates, "outstanding_by_evidence_owner": outstanding,
            "decision": "GO" if all(g["passed"] for g in gates.values()) else "NO-GO",
            "qualification": "reviewed_evidence_attestations_only", "release_authorized": False,
            "paid_dispatch_allowed": False, "provider_calls": 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("manifest", "pins"):
        p = sub.add_parser(action)
        for key in REPOS:
            p.add_argument("--" + key, required=True, type=Path)
        if action == "pins":
            p.add_argument("--manifest", required=True, type=Path)
    p = sub.add_parser("collect-ci")
    p.add_argument("--manifest", required=True, type=Path)
    p = sub.add_parser("evaluate")
    p.add_argument("--manifest", required=True, type=Path)
    p.add_argument("--evidence", required=True, type=Path)
    p.add_argument("--artifacts", required=True, type=Path)
    args = parser.parse_args()
    try:
        if args.action == "manifest":
            output = snapshot({k: getattr(args, k) for k in REPOS})
        else:
            manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
            if args.action == "pins":
                roots = {k: getattr(args, k) for k in REPOS}
                require(snapshot(roots)["candidate_sha256"] == manifest["candidate_sha256"], "candidate_changed")
                output = pin_report(roots, manifest)
            elif args.action == "collect-ci":
                import os
                output = collect_ci(manifest, lambda path: github_get(path, os.environ.get("GH_TOKEN")))
            else:
                output = evaluate(manifest, json.loads(args.evidence.read_text(encoding="utf-8")), artifact_root=args.artifacts)
        print(json.dumps(output, sort_keys=True))
        return 1 if (output.get("decision") == "NO-GO" or output.get("passed") is False
                     or output.get("all_postmerge_workflows_passed") is False) else 0
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        print(json.dumps({"decision": "NO-GO", "reason": "invalid_or_unavailable_evidence", "release_authorized": False}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
