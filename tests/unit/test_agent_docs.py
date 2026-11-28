"""Keep the agent-facing docs accurate so future sessions do not chase stale paths."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AGENT_DOCS = (
    ROOT / "AGENTS.md",
    ROOT / "CLAUDE.md",
    ROOT / ".github" / "copilot-instructions.md",
    ROOT / "docs" / "AGENT_MAP.md",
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


def test_agent_doc_paths_exist() -> None:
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
            if not target.exists():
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
    for path in (ROOT / "CLAUDE.md", ROOT / ".github" / "copilot-instructions.md"):
        text = path.read_text(encoding="utf-8")
        assert "docs/AGENT_MAP.md" in text or "docs/AGENT_MAP.md" in text
        assert "AGENTS.md" in text