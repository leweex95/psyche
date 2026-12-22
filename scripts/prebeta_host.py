"""Read-only Windows target preflight; never invokes providers or writes owner data."""
from __future__ import annotations

import argparse
from contextlib import closing
import getpass
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile

from evals.prebeta_ledger_audit import audit


def safe_file(path):
    return path.is_file() and not path.is_symlink() and not path.parent.is_symlink()


def verify_assets(files, expected):
    if len(files) != len(expected) or not files:
        return False
    try:
        for path, digest in zip(files, expected):
            if not safe_file(path) or not isinstance(digest, str) or len(digest) != 64:
                return False
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                    return False
        return True
    except OSError:
        return False


def n8n_version(cli):
    try:
        package = cli.parent.parent / "package.json"
        if not safe_file(cli) or not safe_file(package) or package.stat().st_size > 1_000_000:
            return False
        value = json.loads(package.read_text(encoding="utf-8"))
        return value.get("name") == "n8n" and value.get("version") == "2.8.4"
    except (OSError, ValueError, AttributeError):
        return False


def port_listening(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def inventory(rows, registrations, limited):
    """Match observed active/draft graphs against current managed templates.

    Registration ID and fingerprints alone cannot prove current template
    compatibility. Generated node IDs are deliberately nondeterministic.
    """
    from integrations.n8n.connectors import monitoring_workflows as defs
    from integrations.n8n.connectors.monitoring_direct import active_graph

    result = {}
    # Daily operational checks are optional and do not replace the release suite.
    required = set(defs.EXPORTS) - {"provider-daily", "health-daily"}
    registered_ids = [r[0] for r in registrations.values()]
    unique_ids = len(set(registered_ids)) == len(registered_ids)
    for kind in sorted(required):
        try:
            wid, fingerprint, capability, schedule = registrations[kind]
            matches = [r for r in rows if r.get("id") == wid]
            if len(matches) != 1 or type(schedule) is not int or schedule not in (0, 1):
                raise ValueError("inventory")
            raw = matches[0]
            actual = active_graph(raw)
            expected = defs.make_workflow(kind, capability, bool(schedule))
            original_names = {n["name"] for n in defs.original(kind)["nodes"]}
            by_name = {n["name"]: n for n in actual["nodes"]}
            for node in expected["nodes"]:
                if node["name"] not in original_names:
                    observed = by_name[node["name"]]
                    node["id"] = observed["id"]
                    if "webhookId" in node:
                        node["webhookId"] = observed["webhookId"]
            result[kind] = (raw.get("active") is True and defs.fingerprint(expected) == fingerprint
                            and defs.fingerprint(actual) == fingerprint and defs.fingerprint(raw) == fingerprint
                            and all(raw.get("settings", {}).get(k) == v for k, v in expected["settings"].items())
                            and (kind != "eval-memory-review-4vr" or not schedule))
        except (ValueError, KeyError, TypeError, AttributeError, StopIteration):
            result[kind] = False
    return {"expected": len(required), "matched": sum(result.values()), "checks": result,
            "truncated": bool(limited),
            "passed": limited is False and unique_ids and required <= set(registrations) <= set(defs.EXPORTS)
            and all(result.values())}


def read_registrations(path):
    if not safe_file(path):
        raise ValueError("registration_store_missing")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
        db.execute("PRAGMA query_only=ON")
        rows = db.execute("SELECT kind,id,fingerprint,capability,schedule FROM managed LIMIT 100").fetchall()
        if len(rows) != len({r[0] for r in rows}):
            raise ValueError("duplicate_registration")
        return {r[0]: r[1:] for r in rows}


def candidate_observation(manifest_path, roots):
    """Reuse the release snapshot and pin validator, with no checkout mutation."""
    from scripts import prebeta_release as release

    if manifest_path is None:
        return {"status": "unavailable"}
    try:
        if not safe_file(manifest_path) or manifest_path.stat().st_size > 2_000_000:
            return {"status": "unavailable"}
        expected = json.loads(manifest_path.read_text(encoding="utf-8"))
        candidate = release.validate_manifest(expected)
        observed = release.snapshot(roots)
        revisions_match = observed["repos"] == expected["repos"]
        pins_match = revisions_match and release.pin_report(roots, expected)["passed"] is True
        dependency_fields = ("python", "node", "installed_dependencies", "python_distributions")
        dependencies_match = all(field in expected and field in observed
                                 and expected[field] == observed[field] for field in dependency_fields)
        required = expected.get("installed_dependencies", {})
        dependencies_match = dependencies_match and all(required.get(name) is not None for name in
            ("psyche-support", "openai", "cryptography", "websockets", "sqlcipher3-wheels", "textgenhub"))
        return {"status": "passed" if revisions_match and pins_match and dependencies_match else "failed",
                "candidate_sha256": candidate, "revisions_and_file_hashes_match": revisions_match,
                "pins_match": pins_match, "manifest_environment_dependencies_match": dependencies_match}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
        return {"status": "unavailable"}


def authority_observation(ledger_path, binding_path, legacy):
    """Inspect an existing protected binding and immutable in-memory ledger snapshot."""
    from psyche.llm.shared_admission import Authority, AdmissionDenied
    from psyche.remote_crypto import read_protected

    if ledger_path is None or binding_path is None or not safe_file(binding_path):
        return {"status": "unavailable", "dispatch_authorized": False}
    try:
        binding = read_protected(binding_path)
        if not isinstance(binding, dict) or binding.get("schema") != 1:
            return {"status": "unavailable", "dispatch_authorized": False}
        observation = Authority(ledger_path, binding["identity"]).observe_readonly(binding["receipt"])
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, AdmissionDenied):
        return {"status": "unavailable", "dispatch_authorized": False}
    opening_matches = (legacy.get("audit_complete") is True
                       and observation["opening_nano_usd"] == legacy.get("observed_total_reserved_nano_usd"))
    return {**observation, "status": "passed" if opening_matches else
            ("failed" if legacy.get("audit_complete") else "unavailable"),
            "legacy_opening_matches": opening_matches, "dispatch_authorized": False}


def evidence_states(checks, target, ledgers):
    """Separate an observed mismatch from an unavailable prerequisite."""
    states = {name: "passed" if value is True else "failed" for name, value in checks.items()}
    if target is None:
        states["managed_inventory"] = "unavailable"
    if not ledgers.get("audit_complete"):
        states["legacy_ledgers_observed"] = "unavailable"
    # This read-only script does not authenticate, deploy, restore or exercise hardware.
    for name in ("worker_revision", "oauth_owner_isolation", "bridge_readiness",
                 "encrypted_workspace_recovery", "unified_authority", "physical_hardware"):
        states[name] = "unavailable"
    return states


def synthetic_recovery_observation(requested, *, runner=None):
    """Run only in a fresh temporary directory, never on an owner workspace."""
    if not requested or sys.platform != "win32":
        return {"status": "unavailable", "provider_calls": 0}
    try:
        if runner is None:
            from scripts.prebeta_recovery import synthetic_backup_roundtrip
            runner = synthetic_backup_roundtrip
        with tempfile.TemporaryDirectory(prefix="psyche-host-synthetic-recovery-") as directory:
            result = runner(Path(directory))
        passed = (result.get("passed") is True and result.get("restored_messages") == 2
                  and result.get("provider_calls") == 0)
        return {"status": "passed" if passed else "failed",
                "restored_messages": 2 if passed else None, "provider_calls": 0}
    except Exception:
        return {"status": "failed", "provider_calls": 0}


def report(args, *, client=None):
    checks = {"windows": sys.platform == "win32",
              "git": shutil.which("git") is not None, "node": shutil.which("node") is not None}
    for mod in ("win32crypt", "sqlcipher3", "sounddevice", "faster_whisper", "piper", "fastembed", "textgenhub"):
        try:
            checks["module_" + mod] = importlib.util.find_spec(mod) is not None
        except (ImportError, ValueError):
            checks["module_" + mod] = False
    checks["n8n_cli_version"] = n8n_version(args.n8n_cli)
    checks["speech_assets"] = len(args.speech_file) >= 3 and verify_assets(args.speech_file, args.speech_sha256)
    checks["retrieval_assets"] = len(args.retrieval_file) >= 2 and verify_assets(args.retrieval_file, args.retrieval_sha256)
    checks["storage_permissions_advisory"] = args.storage.is_dir() and not args.storage.is_symlink() and os.access(args.storage, os.R_OK | os.W_OK)
    session = args.browser_dir / "sessions.json"
    checks["browser_session_present"] = safe_file(session)
    checks["browser_locks_absent"] = args.browser_dir.is_dir() and not args.browser_dir.is_symlink() and not any(
        p for p in args.browser_dir.glob("sessions.json.*.lock*") if ".abandoned-journal." not in p.name)
    checks["n8n_listening"] = port_listening(args.port)
    ledgers = audit(args.pilot_ledger, args.monitoring_ledger)
    checks["legacy_ledgers_observed"] = ledgers["audit_complete"] and ledgers["observed_total_exceeds_ceiling"] is False
    target = None
    if client is not None:
        try:
            rows, limited = client.workflows()  # GET only, no Monitor/history initialization
            target = inventory(rows, read_registrations(args.registration_store), limited)
        except (OSError, ValueError, sqlite3.Error):
            pass
    checks["managed_inventory"] = bool(target and target["passed"])
    states = evidence_states(checks, target, ledgers)
    candidate = candidate_observation(getattr(args, "manifest", None),
        {key: getattr(args, key, None) for key in ("backend", "pages", "monitoring", "textgenhub")})
    authority = authority_observation(getattr(args, "authority_ledger", None),
        getattr(args, "authority_binding", None), ledgers)
    states["exact_candidate"] = candidate["status"]
    states["unified_authority"] = authority["status"]
    recovery = synthetic_recovery_observation(getattr(args, "synthetic_recovery", False))
    states["synthetic_encrypted_workspace_recovery"] = recovery["status"]
    return {"schema": 1, "checks": checks, "check_states": states,
            "synthetic_recovery": recovery,
            "candidate_observation": candidate, "authority_observation": authority,
            "inventory": target, "ledger": ledgers,
            "preflight_checks_passed": all(checks.values()) and all(
                observation["status"] == "passed" for observation, requested in
                ((candidate, getattr(args, "manifest", None)), (authority, getattr(args, "authority_ledger", None)))
                if requested is not None) and (
                    not getattr(args, "synthetic_recovery", False) or recovery["status"] == "passed"),
            "exact_preflight_verified": all(checks.values()) and candidate["status"] == authority["status"] == "passed" and (
                    not getattr(args, "synthetic_recovery", False) or recovery["status"] == "passed"),
            "browser_signin_verified": False, "storage_write_verified": False,
            "hardware_verified": False, "owner_acceptance_verified": False,
            "paid_dispatch_allowed": False, "provider_calls": 0}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("n8n-cli", "storage", "browser-dir", "pilot-ledger", "monitoring-ledger", "registration-store"):
        p.add_argument("--" + name, type=Path, required=True)
    p.add_argument("--speech-file", type=Path, action="append", default=[])
    p.add_argument("--retrieval-file", type=Path, action="append", default=[])
    p.add_argument("--speech-sha256", action="append", default=[], help="Approved hash, in speech-file order")
    p.add_argument("--retrieval-sha256", action="append", default=[], help="Approved hash, in retrieval-file order")
    p.add_argument("--port", type=int, default=5678)
    p.add_argument("--inventory", action="store_true", help="Explicit read-only n8n API inventory")
    p.add_argument("--synthetic-recovery", action="store_true",
                   help="Verify disposable encrypted backup recovery on this Windows host; never owner data")
    p.add_argument("--manifest", type=Path, help="Approved exact candidate manifest (target environment)")
    for key in ("backend", "pages", "monitoring", "textgenhub"):
        p.add_argument("--" + key, type=Path)
    p.add_argument("--authority-ledger", type=Path, help="Existing shared authority; never initializes")
    p.add_argument("--authority-binding", type=Path, help="Existing protected local authority binding")
    args = p.parse_args()
    roots = [args.backend, args.pages, args.monitoring, args.textgenhub]
    if (args.manifest is not None and not all(roots)) or (args.manifest is None and any(roots)):
        p.error("candidate manifest and all four checkout roots must be supplied together")
    if (args.authority_ledger is None) != (args.authority_binding is None):
        p.error("existing authority ledger and binding must be supplied together")
    if not 1 <= args.port <= 65535:
        p.error("invalid loopback port")
    client = None
    try:
        if args.inventory:
            from integrations.n8n.connectors.monitoring_direct import N8n
            client = N8n(args.port, os.environ.get("PSYCHE_N8N_API_KEY") or getpass.getpass("Local read-only n8n key: "))
        output = report(args, client=client)
    except (OSError, ValueError, sqlite3.Error):
        output = {"preflight_checks_passed": False, "reason": "missing_or_invalid_preflight_evidence",
                  "provider_calls": 0, "paid_dispatch_allowed": False}
    print(json.dumps(output, sort_keys=True))
    return 0 if output["preflight_checks_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
