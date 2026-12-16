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
import sys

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
    registered_ids = [r[0] for r in registrations.values()]
    unique_ids = len(set(registered_ids)) == len(registered_ids)
    for kind in defs.EXPORTS:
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
    return {"expected": len(defs.EXPORTS), "matched": sum(result.values()), "checks": result,
            "truncated": bool(limited),
            "passed": limited is False and unique_ids and len(registrations) == len(defs.EXPORTS) and all(result.values())}


def read_registrations(path):
    if not safe_file(path):
        raise ValueError("registration_store_missing")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
        db.execute("PRAGMA query_only=ON")
        rows = db.execute("SELECT kind,id,fingerprint,capability,schedule FROM managed LIMIT 100").fetchall()
        if len(rows) != len({r[0] for r in rows}):
            raise ValueError("duplicate_registration")
        return {r[0]: r[1:] for r in rows}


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
    return {"schema": 1, "checks": checks, "check_states": evidence_states(checks, target, ledgers),
            "inventory": target, "ledger": ledgers,
            "preflight_checks_passed": all(checks.values()),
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
    args = p.parse_args()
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
