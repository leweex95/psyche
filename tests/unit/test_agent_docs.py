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
    ROOT / "docs" / "AGENT_WORKFLOW.md",
    ROOT / ".claude" / "skills" / "psyche-orientation" / "SKILL.md",
)
AGENT_DOCS = ORIENTATION_DOCS + (
    ROOT / "README.md",
    ROOT / "docs" / "TESTING.md",
    ROOT / "docs" / "IMPLEMENTATION_STATUS.md",
    ROOT / "docs" / "ROADMAP.md",
    ROOT / "docs" / "MEMORY.md",
)
ACTIVE_DOCS = {
    "AGENT_WORKFLOW.md",
    "ARCHITECTURE.md",
    "BROWSER_RECOVERY.md",
    "MEMORY.md",
    "monitoring-finops.md",
    "PROVIDER_ARCHITECTURE.md",
    "PREBETA_PAID_ADMISSION.md",
    "PREBETA_SAFETY_REVIEW.md",
    "VOICE.md",
    "PRIVACY.md",
    "SAFETY.md",
    "TESTING.md",
    "EVALUATION_FRAMEWORK.md",
    "IMPLEMENTATION_STATUS.md",
    "ROADMAP.md",
}
REFERENCE_ROOTS = ("src/", "tests/", "docs/", "config/", "evals/", "integrations/")
SKIP_TOKENS = ("*", " ", "::", "<", ">", "\\", "%")
SKIP_PATHS = {"evals/results/", "docs/archive/"}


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


def test_agent_workflow_uses_bounded_dynamic_navigation() -> None:
    text = (ROOT / "docs" / "AGENT_WORKFLOW.md").read_text(encoding="utf-8")
    assert "scripts.agent_context" in text
    assert "scripts/symbols.py" in text
    assert "Graphify" in text
    assert "ARCHITECTURE.md" in text
    assert "bounded" in text


def test_documentation_set_is_canonical_and_bounded() -> None:
    assert {path.name for path in (ROOT / "docs").glob("*.md")} == ACTIVE_DOCS
    # 300,702 bytes at P3 baseline; target requires >=40% reduction.
    assert sum(path.stat().st_size for path in (ROOT / "docs").glob("*.md")) <= 180_421


def test_active_doc_links_resolve() -> None:
    missing: list[str] = []
    for source in (ROOT / "docs").glob("*.md"):
        text = source.read_text(encoding="utf-8")
        for link in re.findall(r"\[[^\]]+\]\(([^)]+)\)", text):
            target = link.split("#", 1)[0].strip()
            if not target or target.startswith(("http://", "https://", "mailto:")):
                continue
            if not (source.parent / target).exists():
                missing.append(f"{source.relative_to(ROOT)}: {link}")
    assert not missing, "Broken active-doc links:\n" + "\n".join(sorted(missing))


def test_agents_points_to_agent_workflow() -> None:
    text = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "docs/AGENT_WORKFLOW.md" in text


def test_tool_entrypoints_reference_agent_workflow() -> None:
    for path in (
        ROOT / "CLAUDE.md",
        ROOT / ".github" / "copilot-instructions.md",
        ROOT / ".claude" / "skills" / "psyche-orientation" / "SKILL.md",
    ):
        text = path.read_text(encoding="utf-8")
        assert "docs/AGENT_WORKFLOW.md" in text
        assert "AGENTS.md" in text


def test_orientation_stays_within_startup_budget() -> None:
    assert sum(path.stat().st_size for path in ORIENTATION_DOCS) <= 10_000


def test_historical_docs_are_excluded_from_graphify() -> None:
    text = (ROOT / ".graphifyignore").read_text(encoding="utf-8")
    assert "/docs/archive/" in text


def test_opencode_uses_bounded_default_agent() -> None:
    config = json.loads((ROOT / "opencode.json").read_text(encoding="utf-8"))
    assert "instructions" not in config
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
