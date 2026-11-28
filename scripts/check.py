#!/usr/bin/env python3
"""Canonical verification entry point for the psyche repository.

Use this instead of remembering pytest/compileall/git flags:

    python scripts/check.py                          # full local gate
    python scripts/check.py tests/unit/test_cli.py   # focused test + static gates
    python scripts/check.py --ci                     # what GitHub Actions runs

The script always uses the interpreter that launched it, prepends ``src`` to
``PYTHONPATH``, and stops at the first failing step.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run(label: str, args: list[str], env: dict[str, str]) -> None:
    print(f"\n== {label} ==", flush=True)
    result = subprocess.run(args, cwd=ROOT, env=env)
    if result.returncode != 0:
        print(f"\nFAILED: {label}", file=sys.stderr)
        raise SystemExit(result.returncode)


def _environment() -> dict[str, str]:
    env = os.environ.copy()
    src = str(ROOT / "src")
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = src if not existing else src + os.pathsep + existing
    env.setdefault("PYTHONUTF8", "1")
    return env


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the repository's canonical verification gates.",
    )
    parser.add_argument(
        "targets",
        nargs="*",
        help="pytest targets (files, directories, or path::test). "
        "Omit to run the full unit + integration suites.",
    )
    parser.add_argument(
        "--ci",
        action="store_true",
        help="CI mode: skip git whitespace checks (the checkout is already clean).",
    )
    args = parser.parse_args(argv)

    env = _environment()
    py = sys.executable

    if args.targets:
        _run("focused tests", [py, "-m", "pytest", *args.targets, "-q"], env)
    else:
        _run("unit tests", [py, "-m", "pytest", "tests/unit", "-q"], env)
        _run("integration tests", [py, "-m", "pytest", "tests/integration", "-q"], env)

    _run("compileall", [py, "-m", "compileall", "-q", "src", "evals"], env)

    if not args.ci:
        _run("git diff --check", ["git", "diff", "--check"], env)
        _run("git diff --cached --check", ["git", "diff", "--cached", "--check"], env)

    print("\nAll checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
