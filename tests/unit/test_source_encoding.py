"""Guard source files against non-UTF-8 writes (PowerShell redirection uses UTF-16)."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE_ROOTS = ("src", "tests", "evals", "scripts")
SKIP_DIRS = {"__pycache__", ".pytest_cache"}
SKIP_PATHS = {ROOT / "evals" / "results"}


def _source_files() -> list[Path]:
    files: list[Path] = []
    for root in SOURCE_ROOTS:
        for path in (ROOT / root).rglob("*.py"):
            if any(part in SKIP_DIRS for part in path.parts):
                continue
            if SKIP_PATHS & set(path.parents):
                continue
            files.append(path)
    return files


def test_python_sources_are_utf8() -> None:
    bad: list[str] = []
    for path in _source_files():
        data = path.read_bytes()
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            bad.append(f"{path.relative_to(ROOT)}: UTF-16 BOM")
            continue
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            bad.append(f"{path.relative_to(ROOT)}: not UTF-8")
    assert not bad, "Non-UTF-8 source files (rewrite with encoding='utf-8'):\n" + "\n".join(sorted(bad))
