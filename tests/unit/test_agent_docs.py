"""Keep the agent-facing docs accurate so future sessions do not chase stale paths."""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
ORIENTATION_DOCS = (
    ROOT / "AGENTS.md",
    ROOT / "CLAUDE.md",
    ROOT / ".github" / "copilot-instructions.md",
    ROOT / "docs" / "AGENT_MAP.md",
    ROOT / ".claude" / "skills" / "psyche-orientation" / "SKILL.md",
)
AGENT_DOCS = ORIENTATION_DOCS + (
    ROOT / "docs" / "AGENT_EFFICIENCY.md",
    ROOT / "README.md",
    ROOT / "docs" / "TESTING.md",
    ROOT / "docs" / "TEST_REPORT.md",
    ROOT / "docs" / "PROGRESS.md",
)
REFERENCE_ROOTS = ("src/", "tests/", "docs/", "config/", "evals/")
SKIP_TOKENS = ("*", " ", "::", "<", ">", "\\", "%")
SKIP_PATHS = {"evals/results/"}


def _references(text: str) -> set[str]:
    return {match.strip() for match in re.findall(r"`([^`\n]+)`", text)}


def _sparse_paths() -> set[str]:
    """Recognize indexed files intentionally omitted by a sparse checkout."""
    try:
        index = subprocess.check_output(["git", "ls-files", "-t", "-z"], cwd=ROOT, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.CalledProcessError):
        return set()
    return {os.fsdecode(entry[2:]) for entry in index.split(b"\0") if entry.startswith(b"S ")}


def test_agent_doc_paths_exist() -> None:
    sparse = _sparse_paths()
    missing: list[str] = []
    for doc in AGENT_DOCS:
        for reference in _references(doc.read_text(encoding="utf-8")):
            if not reference.startswith(REFERENCE_ROOTS):
                continue
            if any(token in reference for token in SKIP_TOKENS):
                continue
            if reference in SKIP_PATHS or reference.rstrip("/") + "/" in SKIP_PATHS:
                continue
            target = ROOT / reference.rstrip("/")
            if not target.exists() and reference.rstrip("/") not in sparse:
                missing.append(f"{doc.relative_to(ROOT)}: {reference}")
    assert not missing, "Stale paths in agent docs:\n" + "\n".join(sorted(missing))


def test_agent_map_covers_source_modules() -> None:
    text = (ROOT / "docs" / "AGENT_MAP.md").read_text(encoding="utf-8")
    modules = sorted(
        path.relative_to(ROOT).as_posix()
        for path in (ROOT / "src" / "psyche").rglob("*.py")
        if path.name != "__init__.py"
    )
    missing = [module for module in modules if f"`{module}`" not in text]
    assert not missing, "Add new modules to docs/AGENT_MAP.md:\n" + "\n".join(missing)


def test_agents_points_to_agent_map() -> None:
    text = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "docs/AGENT_MAP.md" in text


def test_tool_entrypoints_reference_agent_map() -> None:
    for path in (
        ROOT / "CLAUDE.md",
        ROOT / ".github" / "copilot-instructions.md",
        ROOT / ".claude" / "skills" / "psyche-orientation" / "SKILL.md",
    ):
        text = path.read_text(encoding="utf-8")
        assert "docs/AGENT_MAP.md" in text
        assert "AGENTS.md" in text


def test_orientation_stays_within_startup_budget() -> None:
    assert sum(path.stat().st_size for path in ORIENTATION_DOCS) <= 8_000


def test_opencode_uses_bounded_default_agent() -> None:
    config = json.loads((ROOT / "opencode.json").read_text(encoding="utf-8"))
    assert config["compaction"]["keep"]["tokens"] == 4000
    assert config["tool_output"] == {"max_lines": 120, "max_bytes": 8192}
    profile = (ROOT / ".opencode" / "agents" / (config["default_agent"] + ".md")).read_text(encoding="utf-8")
    _, frontmatter, _ = profile.split("---", 2)
    agent = yaml.safe_load(frontmatter)
    assert agent["mode"] == "primary"
    assert "steps" not in agent
    # The revised efficient-agent profile carries guidance in the body, not
    # extra frontmatter controls; bounded compaction/tool output above are the
    # configuration safeguards for this agent.
    assert set(agent) <= {"description", "mode"}
