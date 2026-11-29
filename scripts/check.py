#!/usr/bin/env python3
"""Canonical verification entry point for the psyche repository.

Use this instead of remembering pytest/compileall/git flags:

    python scripts/check.py                          # full local gate
    python scripts/check.py tests/unit/test_x.py   # focused test + static gates
    python scripts/check.py --changed               # tests affected by working-tree changes
    python scripts/check.py --ci                    # what GitHub Actions runs

The script always uses the interpreter that launched it, prepends ``src`` to
``PYTHONPATH``, and stops at the first failing step. Static gates (ruff,
compileall, whitespace) run for focused and changed-test invocations too.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Maps changed source/test files to the focused tests that cover them.
# Derived from docs/AGENT_MAP.md test routing; keep in sync when adding modules.
_CHANGED_TEST_MAP: dict[str, list[str]] = {
    "src/psyche/cli.py": ["tests/unit/test_cli.py", "tests/integration/test_cli_sessions.py", "tests/integration/test_text_e2e_workflow.py"],
    "src/psyche/commands/memory_context.py": ["tests/unit/test_cli.py", "tests/integration/test_cli_sessions.py"],
    "src/psyche/config.py": ["tests/unit/test_config.py", "tests/unit/test_provider_config.py"],
    "src/psyche/safety.py": ["tests/unit/test_safety.py", "tests/unit/test_methodology.py"],
    "src/psyche/conversation/orchestrator.py": ["tests/unit/test_orchestrator.py", "tests/unit/test_methodology.py", "tests/unit/test_active_context.py"],
    "src/psyche/conversation/methodology.py": ["tests/unit/test_methodology.py", "tests/unit/test_orchestrator.py"],
    "src/psyche/llm/base.py": ["tests/unit/test_provider_config.py"],
    "src/psyche/llm/cloud.py": ["tests/unit/test_provider_config.py"],
    "src/psyche/memory/extractor.py": ["tests/unit/test_extraction_contract.py", "tests/unit/test_heldout_4vr.py", "tests/unit/test_memory_retriever.py", "tests/integration/test_text_e2e_workflow.py"],
    "src/psyche/memory/retriever.py": ["tests/unit/test_memory_retriever.py", "tests/integration/test_text_e2e_workflow.py"],
    "src/psyche/memory/durable_extraction.py": ["tests/integration/test_durable_extraction.py"],
    "src/psyche/memory/consolidation.py": ["tests/integration/test_consolidation_4b.py"],
    "src/psyche/memory/embeddings.py": ["tests/unit/test_embeddings.py", "tests/integration/test_memory_embedding_storage.py"],
    "src/psyche/storage/database.py": ["tests/unit/test_storage_security.py", "tests/integration/test_memory_lifecycle.py", "tests/integration/test_encrypted_storage_plaintext.py", "tests/unit/test_active_context.py", "tests/unit/test_session_summaries.py"],
    "src/psyche/storage/active_context.py": ["tests/unit/test_active_context.py", "tests/unit/test_orchestrator.py"],
    "src/psyche/storage/sessions.py": ["tests/unit/test_active_context.py", "tests/unit/test_session_summaries.py", "tests/integration/test_memory_lifecycle.py"],
    "src/psyche/storage/session_summaries.py": ["tests/unit/test_session_summaries.py", "tests/integration/test_memory_lifecycle.py"],
    "src/psyche/storage/encryption.py": ["tests/unit/test_storage_security.py", "tests/integration/test_encrypted_storage_plaintext.py"],
    "src/psyche/storage/extraction_jobs.py": ["tests/integration/test_durable_extraction.py"],
    "src/psyche/storage/extraction_jobs_mixin.py": ["tests/integration/test_durable_extraction.py"],
    "src/psyche/storage/documents.py": ["tests/integration/test_memory_lifecycle.py", "tests/integration/test_text_e2e_workflow.py"],
    "src/psyche/storage/migrations.py": ["tests/unit/test_storage_security.py", "tests/integration/test_memory_lifecycle.py", "tests/integration/test_encrypted_storage_plaintext.py", "tests/unit/test_active_context.py", "tests/unit/test_session_summaries.py"],
    "src/psyche/voice/audio.py": ["tests/unit/test_voice_primitives.py", "tests/unit/test_voice_diagnostics.py"],
    "src/psyche/voice/vad.py": ["tests/unit/test_voice_primitives.py"],
    "src/psyche/voice/transcription.py": ["tests/unit/test_voice_primitives.py"],
    "src/psyche/voice/synthesis.py": ["tests/unit/test_voice_primitives.py"],
    "src/psyche/voice/playback.py": ["tests/unit/test_voice_primitives.py"],
    "src/psyche/voice/queues.py": ["tests/unit/test_voice_primitives.py"],
    "src/psyche/voice/pipeline.py": ["tests/unit/test_voice_primitives.py", "tests/unit/test_voice_diagnostics.py"],
    "src/psyche/voice/events.py": ["tests/unit/test_voice_primitives.py"],
    "src/psyche/voice/contracts.py": ["tests/unit/test_voice_primitives.py"],
    "src/psyche/voice/diagnostics.py": ["tests/unit/test_voice_diagnostics.py", "tests/unit/test_cli.py"],
    "evals/runner.py": ["tests/unit/test_eval_runner.py"],
    "evals/run_conversations.py": ["tests/unit/test_eval_runner.py"],
    "evals/longitudinal_eval.py": ["tests/integration/test_longitudinal_eval.py"],
    "evals/live_extraction_4vd_resume.py": ["tests/unit/test_live_extraction_4vd_resume.py"],
    "evals/heldout_4vr.py": ["tests/unit/test_heldout_4vr.py"],
    "evals/extraction_heldout_4vr.json": ["tests/unit/test_heldout_4vr.py"],
    "evals/datasets_4vr_manifest.json": ["tests/unit/test_heldout_4vr.py"],
    "evals/live_extraction_4vr.py": ["tests/unit/test_live_extraction_4vr.py"],
}

# Docs that describe agent behavior; changing one only needs the docs contract test.
_AGENT_DOC_PATHS = {
    "AGENTS.md",
    "CLAUDE.md",
    ".github/copilot-instructions.md",
    ".claude/skills/psyche-orientation/SKILL.md",
    "README.md",
    "docs/AGENT_MAP.md",
    "docs/TESTING.md",
    "docs/TEST_REPORT.md",
    "docs/PROGRESS.md",
}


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


def _changed_files() -> list[str]:
    """Return changed (staged, unstaged, untracked) paths relative to ROOT."""
    files: set[str] = set()
    for cmd in (["git", "diff", "--name-only"], ["git", "diff", "--cached", "--name-only"], ["git", "ls-files", "--others", "--exclude-standard"]):
        result = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
        if result.returncode == 0:
            for line in result.stdout.splitlines():
                line = line.strip()
                if line:
                    files.add(line.replace("\\", "/"))
    return sorted(files)


def _changed_tests() -> list[str]:
    tests: set[str] = set()
    for path in _changed_files():
        if path.startswith("tests/") and path.endswith(".py"):
            tests.add(path)
        if path in _AGENT_DOC_PATHS:
            tests.add("tests/unit/test_agent_docs.py")
        mapped = _CHANGED_TEST_MAP.get(path)
        if mapped:
            tests.update(mapped)
    # Only include tests that actually exist.
    return sorted(t for t in tests if (ROOT / t).exists())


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
        "--changed",
        action="store_true",
        help="Run only tests affected by working-tree changes (staged, unstaged, untracked).",
    )
    parser.add_argument(
        "--ci",
        action="store_true",
        help="CI mode: skip git whitespace checks (the checkout is already clean).",
    )
    args = parser.parse_args(argv)

    env = _environment()
    py = sys.executable

    _run("ruff", [py, "-m", "ruff", "check", "src", "tests", "evals", "scripts"], env)

    if args.changed:
        tests = _changed_tests()
        if tests:
            print(f"Changed-test selection: {len(tests)} test file(s)")
            _run("changed tests", [py, "-m", "pytest", *tests, "-q"], env)
        else:
            print("No mapped tests for changed files; running full unit suite.")
            _run("unit tests", [py, "-m", "pytest", "tests/unit", "-q"], env)
    elif args.targets:
        _run("focused tests", [py, "-m", "pytest", *args.targets, "-q"], env)
    else:
        _run("full test suite", [py, "-m", "pytest", "tests", "-q"], env)

    _run("compileall", [py, "-m", "compileall", "-q", "src", "tests", "evals", "scripts"], env)

    if not args.ci:
        _run("git diff --check", ["git", "diff", "--check"], env)
        _run("git diff --cached --check", ["git", "diff", "--cached", "--check"], env)

    print("\nAll checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
