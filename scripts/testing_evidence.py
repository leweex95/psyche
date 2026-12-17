#!/usr/bin/env python3
"""One-command, zero-provider measurement report for docs/TESTING.md.

Runs the canonical local verification gate, checks all four clean checkout pins,
collects exact post-merge GitHub Actions status when available, and summarizes
release evidence gaps by owner. It never launches n8n, a browser campaign, or a
provider request. Human, live, physical, and owner-host results remain explicit
until supplied as separately reviewed evidence.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import getpass
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ROOTS = {
    "backend": ROOT,
    "pages": ROOT.parent / "psyche-pages",
    "monitoring": ROOT.parent / "psyche-monitoring",
    "textgenhub": ROOT.parent / "textgenhub",
}


def _pytest_counts(output: str) -> dict[str, int]:
    """Extract only aggregate pytest counts; never persist test output."""
    lines = [line for line in output.splitlines() if re.search(r"=+.*\bin\s+[\d.]+s\s*=+", line)]
    if not lines:
        return {}
    counts: dict[str, int] = {}
    for number, name in re.findall(r"\b(\d+)\s+(passed|failed|skipped|xfailed|xpassed|error|errors)\b", lines[-1]):
        normalized = "errors" if name in {"error", "errors"} else name
        counts[normalized] = counts.get(normalized, 0) + int(number)
    return counts


def _run(command: list[str], cwd: Path, *, timeout: int = 3600) -> dict:
    started = time.monotonic()
    try:
        result = subprocess.run(command, cwd=cwd, capture_output=True, text=True,
                                encoding="utf-8", errors="replace",
                                timeout=timeout, check=False)
        output = result.stdout + "\n" + result.stderr
        failed_tests = []
        for line in output.splitlines():
            match = re.match(r"(?:FAILED|ERROR)\s+([^\s]+)", line)
            if match:
                failed_tests.append(match.group(1))
        return {"status": "passed" if result.returncode == 0 else "failed",
                "exit_code": result.returncode,
                "elapsed_seconds": round(time.monotonic() - started, 2),
                "pytest_counts": _pytest_counts(output),
                "failed_test_ids": failed_tests[:100],
                "output_bytes": len(output.encode("utf-8", errors="replace"))}
    except subprocess.TimeoutExpired:
        return {"status": "timed_out", "exit_code": None,
                "elapsed_seconds": round(time.monotonic() - started, 2), "pytest_counts": {},
                "failed_test_ids": []}
    except OSError as exc:
        return {"status": "unavailable", "exit_code": None,
                "error_type": type(exc).__name__,
                "elapsed_seconds": round(time.monotonic() - started, 2), "pytest_counts": {},
                "failed_test_ids": []}


def _result_path(value: str | None) -> Path:
    if value:
        path = Path(value).expanduser().resolve()
    else:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        path = ROOT / "evals" / "results" / f"testing-evidence-{stamp}.json"
    if path.exists() or path.is_symlink():
        raise ValueError("output_exists_or_is_symlink")
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    for key, default in DEFAULT_ROOTS.items():
        parser.add_argument("--" + key, type=Path, default=default)
    parser.add_argument("--output", help="New JSON report path; default is an ignored evals/results file.")
    parser.add_argument("--skip-local-checks", action="store_true",
                        help="Only collect candidate, pin, CI, and supplied release-evidence status.")
    parser.add_argument("--owner-host", action="store_true",
                        help="Also run the read-only local owner-host preflight; prompts for local paths.")
    parser.add_argument("--evidence", type=Path, help="Existing reviewed evidence JSON for release-gate scoring.")
    parser.add_argument("--artifacts", type=Path, help="Directory holding the referenced, hash-named artifacts.")
    args = parser.parse_args()
    if (args.evidence is None) != (args.artifacts is None):
        parser.error("--evidence and --artifacts must be supplied together")
    return args


def _owner_host_report(manifest: dict, roots: dict[str, Path]) -> dict:
    """Run the existing read-only host probe; never starts workflows or providers."""
    if os.name != "nt":
        return {"status": "unavailable", "reason": "owner_host_probe_requires_windows",
                "provider_calls": 0, "paid_dispatch_allowed": False}

    def path_prompt(label: str, *, optional: bool = False) -> Path | None:
        suffix = " (blank to skip)" if optional else ""
        while True:
            value = input(f"Path to {label}{suffix}: ").strip()
            if value:
                return Path(value).expanduser().resolve()
            if optional:
                return None
            print("A path is required for this read-only preflight.")

    print("Owner-host preflight reads local inventory and ledgers only; it never starts workflows.")
    paths = {
        "n8n_cli": path_prompt("n8n CLI"),
        "storage": path_prompt("Psyche storage directory"),
        "browser_dir": path_prompt("TextGenHub browser session directory"),
        "pilot_ledger": path_prompt("existing pilot ledger"),
        "monitoring_ledger": path_prompt("existing monitoring ledger"),
        "registration_store": path_prompt("existing n8n registration store"),
    }
    authority_ledger = path_prompt("existing shared authority ledger", optional=True)
    authority_binding = path_prompt("existing protected authority binding") if authority_ledger else None
    speech_files: list[Path] = []
    speech_hashes: list[str] = []
    retrieval_files: list[Path] = []
    retrieval_hashes: list[str] = []
    if input("Check pinned speech and retrieval assets? [y/n]: ").strip().casefold() in {"y", "yes"}:
        for label, count, files, hashes in (
            ("speech", 3, speech_files, speech_hashes),
            ("retrieval", 2, retrieval_files, retrieval_hashes),
        ):
            for index in range(count):
                path = path_prompt(f"approved {label} asset {index + 1}")
                digest = input("Approved SHA-256 from the release inventory: ").strip().casefold()
                files.append(path)
                hashes.append(digest)
    inventory = input("Run read-only GET inventory against local n8n? [y/n]: ").strip().casefold() in {"y", "yes"}
    client = None
    if inventory:
        from integrations.n8n.connectors.monitoring_direct import N8n
        key = os.environ.get("PSYCHE_N8N_API_KEY") or getpass.getpass("Local read-only n8n key: ")
        client = N8n(5678, key)

    from scripts import prebeta_host
    from types import SimpleNamespace
    import tempfile

    with tempfile.TemporaryDirectory(prefix="psyche-testing-evidence-") as temporary:
        manifest_path = Path(temporary) / "candidate-manifest.json"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        args = SimpleNamespace(
            **paths,
            speech_file=speech_files, speech_sha256=speech_hashes,
            retrieval_file=retrieval_files, retrieval_sha256=retrieval_hashes,
            port=5678, inventory=inventory, synthetic_recovery=True,
            manifest=manifest_path,
            backend=roots["backend"], pages=roots["pages"],
            monitoring=roots["monitoring"], textgenhub=roots["textgenhub"],
            authority_ledger=authority_ledger, authority_binding=authority_binding,
        )
        result = prebeta_host.report(args, client=client)
    return {"status": "collected", **result}


def main() -> int:
    args = _parse_args()
    sys.path.insert(0, str(ROOT))
    from scripts import prebeta_release as release

    roots = {key: getattr(args, key).expanduser().resolve() for key in DEFAULT_ROOTS}
    report: dict = {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "scope": "docs/TESTING.md; local/offline measurement only",
        "provider_calls": 0,
        "paid_dispatch_allowed": False,
        "live_campaign_started": False,
        "physical_acceptance_started": False,
    }
    manifest = None
    try:
        manifest = release.snapshot(roots)
        report["candidate"] = {
            "status": "passed",
            "candidate_sha256": manifest["candidate_sha256"],
            "checkouts": {key: value["commit"] for key, value in manifest["repos"].items()},
        }
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        manifest = None
        report["candidate"] = {"status": "unavailable", "error_type": type(exc).__name__}
        if isinstance(exc, ValueError):
            report["candidate"]["error"] = str(exc)
        report["pins"] = {"passed": False, "status": "unavailable"}
        report["postmerge_ci"] = {"status": "unavailable"}
    if manifest is not None:
        try:
            report["pins"] = release.pin_report(roots, manifest)
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
            report["pins"] = {"passed": False, "status": "unavailable", "error_type": type(exc).__name__}
        try:
            report["postmerge_ci"] = release.collect_ci(
                manifest, lambda path: release.github_get(path, os.environ.get("GH_TOKEN")))
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
            report["postmerge_ci"] = {"status": "unavailable", "error_type": type(exc).__name__}

    if args.skip_local_checks:
        report["local_checks"] = {"status": "not_run"}
    else:
        report["local_checks"] = {
            "canonical_gate": _run([sys.executable, str(ROOT / "scripts" / "check.py")], ROOT),
            "dependency_health": _run([sys.executable, "-m", "pip", "check"], ROOT, timeout=120),
        }

    if args.owner_host and manifest is not None:
        try:
            report["owner_host"] = _owner_host_report(manifest, roots)
        except Exception as exc:
            report["owner_host"] = {"status": "unavailable", "error_type": type(exc).__name__,
                                    "provider_calls": 0, "paid_dispatch_allowed": False}
    else:
        report["owner_host"] = {"status": "not_run", "provider_calls": 0, "paid_dispatch_allowed": False}

    if manifest is None:
        report["release_evaluation"] = {"decision": "NO-GO", "reason": "candidate_unavailable",
                                        "release_authorized": False, "paid_dispatch_allowed": False}
    else:
        try:
            evidence = json.loads(args.evidence.read_text(encoding="utf-8")) if args.evidence else []
            evaluation = release.evaluate(manifest, evidence, artifact_root=args.artifacts)
            states: dict[str, int] = {}
            for gate in evaluation["gates"].values():
                for state in gate["criteria"].values():
                    states[state] = states.get(state, 0) + 1
            evaluation["criterion_counts"] = states
            report["release_evaluation"] = evaluation
        except (OSError, ValueError, KeyError, TypeError) as exc:
            report["release_evaluation"] = {"decision": "NO-GO", "reason": "evidence_invalid_or_unavailable",
                                            "error_type": type(exc).__name__,
                                            "release_authorized": False, "paid_dispatch_allowed": False}

    report["limits"] = [
        "Automated checks and pin/CI status do not replace owner-host inventory, independent review, "
        "participant voice evidence, or explicit approvals.",
        "Live, paid, browser-provider, clinical, and physical acceptance are not run by this script.",
        "A passing report is evidence for review; it never authorizes release or dispatch.",
    ]
    destination = _result_path(args.output)
    destination.write_text(json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    print(f"Report: {destination}")
    print(f"Decision: {report['release_evaluation']['decision']}")
    print("Provider calls: 0")
    # A complete NO-GO report is a successful measurement run. Gate status is
    # kept in the JSON so automation does not confuse missing evidence with a
    # script crash.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
