"""Regression coverage for test routing and byte-safe symbol navigation."""

from __future__ import annotations

import ast
import json
import subprocess
from pathlib import Path

import pytest

from scripts import check, symbols


def _git(root: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-c", "user.name=Psyche Tests", "-c", "user.email=tests@example.invalid", *args],
        cwd=root,
        text=True,
    ).strip()


def test_changed_paths_include_both_sides_of_rename_and_all_worktree_layers(tmp_path, monkeypatch):
    monkeypatch.setattr(check, "ROOT", tmp_path)
    _git(tmp_path, "init", "-q")
    before = tmp_path / "before rename.py"
    before.write_text("pass\n", encoding="utf-8")
    (tmp_path / "unstaged.py").write_text("pass\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "base")
    base = _git(tmp_path, "rev-parse", "HEAD")

    _git(tmp_path, "mv", "before rename.py", "after rename.py")
    _git(tmp_path, "commit", "-qm", "rename")
    (tmp_path / "staged.py").write_text("pass\n", encoding="utf-8")
    _git(tmp_path, "add", "staged.py")
    (tmp_path / "unstaged.py").write_text("raise RuntimeError\n", encoding="utf-8")
    (tmp_path / "untracked café.py").write_text("pass\n", encoding="utf-8")

    assert check._changed_files(base) == [
        "after rename.py",
        "before rename.py",
        "staged.py",
        "unstaged.py",
        "untracked café.py",
    ]


def test_mixed_mapped_and_unmapped_paths_select_full_suite(monkeypatch, capsys):
    monkeypatch.setattr(check, "_changed_files", lambda base: ["src/psyche/config.py", "tests/conftest.py"])
    assert check.main(["--changed", "--plan", "--json"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["mapped"] == ["src/psyche/config.py"]
    assert plan["unmapped"] == ["tests/conftest.py"]
    assert plan["targets"] == ["tests"]


def test_missing_test_file_never_silently_disappears(tmp_path, monkeypatch):
    monkeypatch.setattr(check, "ROOT", tmp_path)
    plan = check._test_plan(["tests/unit/test_deleted.py"])
    assert plan.missing == ["tests/unit/test_deleted.py"]
    assert plan.targets == ["tests"]


def test_all_production_modules_and_config_have_live_test_routes():
    root = check.ROOT
    paths = [
        path.relative_to(root).as_posix()
        for path in (root / "src" / "psyche").rglob("*.py")
        if path.name != "__init__.py"
    ]
    plan = check._test_plan([*paths, "config/default.yaml"])
    assert plan.unmapped == []
    assert plan.missing == []
    for targets in check._CHANGED_TEST_MAP.values():
        for target in targets:
            path, separator, name = target.partition("::")
            test_file = root / path
            assert test_file.is_file(), target
            if separator:
                tree = ast.parse(test_file.read_bytes(), filename=path)
                assert any(
                    isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
                    for node in tree.body
                ), target


def test_symbol_preview_uses_current_mixed_eol_file_without_rewriting(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(symbols, "ROOT", tmp_path)
    path = tmp_path / "src/psyche/example.py"
    path.parent.mkdir(parents=True)
    raw = b"\xef\xbb\xbfclass Example:\r\n    @staticmethod\n    async def work():\r\n        return 42\n"
    path.write_bytes(raw)

    assert symbols.main(["src/psyche/example.py", "Example.work", "--show"]) == 0
    output = capsys.readouterr().out
    assert "src/psyche/example.py:2-4 Example.work" in output
    assert "    4         return 42" in output
    assert path.read_bytes() == raw


def test_symbol_lookup_rejects_non_source_paths(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(symbols, "ROOT", tmp_path)
    with pytest.raises(SystemExit, match="2"):
        symbols.main(["evals/historical/example.py"])
    assert "Choose a Python file" in capsys.readouterr().err
