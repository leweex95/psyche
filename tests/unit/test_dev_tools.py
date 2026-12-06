"""Regression coverage for test routing and byte-safe symbol navigation."""

from __future__ import annotations

import ast
import json
import subprocess
from pathlib import Path

import pytest

from scripts import agent_context, agent_costs, agent_review, check, symbols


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


def test_symbol_preview_paginates_without_skipping_lines(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(symbols, "ROOT", tmp_path)
    path = tmp_path / "evals/example.py"
    path.parent.mkdir()
    path.write_text("def example():\n" + ("    pass  # " + "é" * 350 + "\n") * 60, encoding="utf-8")

    assert symbols.main(["evals/example.py", "example", "--show"]) == 0
    _, *excerpt, continuation = capsys.readouterr().out.splitlines()
    assert sum(len(line.encode("utf-8")) + 1 for line in excerpt) <= symbols.MAX_PREVIEW_BYTES
    assert len(excerpt) < symbols.MAX_PREVIEW_LINES
    next_line = len(excerpt) + 1
    assert continuation.endswith(f"--from-line {next_line}")

    assert symbols.main(["evals/example.py", "example", "--show", "--from-line", str(next_line)]) == 0
    assert int(capsys.readouterr().out.splitlines()[1].split()[0]) == next_line


def test_iteration_runs_only_selected_pytest(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(check, "_run", lambda label, args, env: calls.append((label, args[1:])))
    target = "tests/unit/test_dev_tools.py::test_iteration_runs_only_selected_pytest"
    assert check.main(["--iterate", target]) == 0
    assert calls == [("iteration tests", ["-m", "pytest", target, "-q", "--tb=short"])]
    assert "Use canonical checks for delivery" in capsys.readouterr().out


def test_iteration_refuses_unknown_test_route(monkeypatch, capsys):
    monkeypatch.setattr(check, "_changed_files", lambda base: ["tests/conftest.py"])
    with pytest.raises(SystemExit, match="2"):
        check.main(["--iterate", "--changed"])
    assert "complete, nonempty test routing" in capsys.readouterr().err


def test_tracked_search_covers_definitions_and_lexical_callers(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(symbols, "ROOT", tmp_path)
    _git(tmp_path, "init", "-q")
    source = tmp_path / "src/psyche"
    source.mkdir(parents=True)
    (source / "example.py").write_text(
        "def send():\n    pass\n\nsend()\ngetattr(other, 'send')()\n", encoding="utf-8"
    )
    (source / "draft.py").write_text("def send():\n    pass\n", encoding="utf-8")
    _git(tmp_path, "add", "src/psyche/example.py")

    assert symbols.main(["--find", "send"]) == 0
    assert capsys.readouterr().out == "src/psyche/example.py:1-2 send\n"
    assert symbols.main(["--find", "send", "--callers"]) == 0
    output = capsys.readouterr().out
    assert "src/psyche/example.py:4 send" in output
    assert "src/psyche/example.py:5 getattr(send)" in output
    assert "draft.py" not in output


def test_all_context_packets_resolve_and_are_bounded():
    for task in agent_context.TASKS:
        packet, sizes = agent_context._packet(task, preview=True)
        assert f"{task}\nInvariant:" in packet
        assert "python scripts/check.py tests/" in packet
        assert all(path in packet and heading in packet for path, heading in agent_context.DOC_SECTIONS[task])
        assert sizes["packet_bytes"] == len(packet.encode("utf-8"))
        assert sizes["doc_section_bytes"] <= agent_context.DOC_SECTION_MAX_BYTES
        assert sizes["packet_bytes"] < sizes["whole_file_bytes"]


def test_cost_comparison_keeps_failures_and_missing_billing_visible():
    common = {"task": "eval-resume", "pair": 1, "elapsed_seconds": 10}
    rows = [
        {**common, "arm": "baseline", "accepted": True, "cost_usd": 2.0},
        {**common, "arm": "candidate", "accepted": True, "cost_usd": 0.9},
        {**common, "pair": 2, "arm": "baseline", "accepted": False, "cost_usd": 1.0},
        {**common, "pair": 2, "arm": "candidate", "accepted": False},
    ]
    report = agent_costs.summarize(rows)
    assert report["baseline"]["cost_per_accepted_task_usd"] == 3.0
    assert report["candidate"]["cost_per_accepted_task_usd"] is None
    assert report["median_paired_cost_reduction"] == pytest.approx(0.55)
    assert report["accepted_billable_pairs"] == 1
    with pytest.raises(ValueError, match="invalid, unexpected, or duplicate metadata"):
        agent_costs.summarize([dict(rows[0], prompt="synthetic")])


def test_review_distinguishes_staged_and_working_symbols(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(check, "ROOT", tmp_path)
    monkeypatch.setattr(symbols, "ROOT", tmp_path)
    _git(tmp_path, "init", "-q")
    path = tmp_path / "src/psyche/example.py"
    path.parent.mkdir(parents=True)
    path.write_text("class Example:\n    def run(self):\n        return 1\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "base")
    path.write_text("class Example:\n    def run(self):\n        return 2\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    path.write_text("class Example:\n    def run(self):\n        return 1\n", encoding="utf-8")
    (path.parent / "untracked.py").write_text("print('synthetic')\n", encoding="utf-8")

    assert agent_review.main(["--staged"]) == 0
    staged = capsys.readouterr().out
    assert "Example.run  prior 2  current 2" in staged
    assert "return 2" not in staged
    assert agent_review.main(["--handoff"]) == 0
    working = capsys.readouterr().out
    assert "no line-content delta in this view" in working
    assert "1 untracked" in working and "untracked.py" not in working
    assert "Checkpoint at" in working
    assert "Task and acceptance criterion:" in working
    assert "Next action (path and symbol, or test node):" in working


def test_review_maps_shifted_and_deleted_definitions():
    before = b"def alpha():\n    return 'a'\n\ndef gone():\n    return 'b'\n"
    after = b"# module comment\n\ndef alpha():\n    return 'new'\n"
    old, new = agent_review._changed_symbols("example.py", before, after)
    assert old["alpha"] == {1}
    assert new["alpha"] == {3}
    assert old["gone"] == {4}
    assert "gone" not in new and new["<module>"] == {1}


def test_changed_iteration_separates_acceptance_and_recognizes_docs_and_evidence(monkeypatch, capsys):
    paths = [
        "src/psyche/conversation/context_assembly.py",
        "docs/ROADMAP.md",
        "evals/r3_1_live_20261202.json",
    ]
    monkeypatch.setattr(check, "_changed_files", lambda base: paths)
    calls = []
    monkeypatch.setattr(check, "_run", lambda label, args, env: calls.append((label, args[1:])))

    assert check.main(["--changed", "--plan", "--json"]) == 0
    plan = json.loads(capsys.readouterr().out)
    acceptance = "tests/integration/test_product_memory_lifecycle.py"
    assert acceptance in plan["targets"] and acceptance in plan["integration_targets"]
    assert acceptance not in plan["iteration_targets"]
    assert "tests/unit/test_agent_docs.py" in plan["iteration_targets"]
    assert plan["evidence"] == [paths[2]] and plan["unmapped"] == []

    assert check.main(["--iterate", "--changed"]) == 0
    assert calls == [("iteration tests", [
        "-m", "pytest", *plan["iteration_targets"], "-m", "not acceptance", "-q", "--tb=short",
    ])]


def test_unknown_eval_dataset_still_selects_full_suite():
    plan = check._test_plan(["evals/unrecognized_dataset.json"])
    assert plan.targets == ["tests"]
    assert plan.iteration_targets == []


def test_path_scoped_iteration_preserves_unscoped_delivery_fallback(monkeypatch, capsys):
    monkeypatch.setattr(check, "_changed_files", lambda base: [
        "pyproject.toml", "src/psyche/cli.py", "docs/ROADMAP.md",
    ])
    calls = []
    monkeypatch.setattr(check, "_run", lambda label, args, env: calls.append((label, args[1:])))
    scope = ["--changed", "--path", "src/psyche/cli.py"]
    assert check.main([*scope, "--plan", "--json"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["mapped"] == ["src/psyche/cli.py"]
    assert plan["excluded_path_count"] == 2
    assert plan["targets"] == ["tests"]
    assert plan["delivery_unmapped"] == ["pyproject.toml"]

    assert check.main([*scope, "--iterate"]) == 0
    assert calls == [("iteration tests", [
        "-m", "pytest", *plan["iteration_targets"], "-m", "not acceptance", "-q", "--tb=short",
    ])]


def test_path_scope_respects_directory_boundaries_and_detects_no_match():
    assert check._scope_paths(["src/psyche/cli.py", "src/psyche_ext/example.py"], ["src/psyche/"]) == (
        ["src/psyche"], ["src/psyche/cli.py"],
    )
    with pytest.raises(ValueError, match="No changed paths"):
        check._scope_paths(["pyproject.toml"], ["src/psyche"])


def test_path_cannot_narrow_canonical_delivery(capsys):
    with pytest.raises(SystemExit, match="2"):
        check.main(["--changed", "--path", "src"])
    assert "Delivery covers the unscoped changes" in capsys.readouterr().err


def test_dynamic_task_packet_routes_current_symbols_without_source(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(symbols, "ROOT", tmp_path)
    monkeypatch.setattr(check, "ROOT", tmp_path)
    source = tmp_path / "src/psyche/example.py"
    source.parent.mkdir(parents=True)
    source.write_text("def example():\n    return 'never print body'\n", encoding="utf-8")
    target = tmp_path / "tests/unit/test_example.py"
    target.parent.mkdir(parents=True)
    target.write_text("def test_example():\n    pass\n", encoding="utf-8")
    monkeypatch.setitem(check._CHANGED_TEST_MAP, "src/psyche/example.py", ["tests/unit/test_example.py"])
    assert agent_context.main(["--path", "src/psyche/example.py"]) == 0
    output = capsys.readouterr().out
    assert "1-2 example" in output
    assert "tests/unit/test_example.py" in output
    assert "never print body" not in output
    assert len(output.encode("utf-8")) <= agent_context.MAX_TASK_BYTES


def test_dynamic_task_packet_rejects_out_of_scope_and_overwide_requests():
    with pytest.raises(ValueError, match="exact task-owned"):
        agent_context._path_packet(["src/psyche/cli.py"] * 5)
    with pytest.raises(ValueError, match="Choose a Python file"):
        agent_context._path_packet([".env"])


def test_compact_iteration_preserves_selected_tests_and_delivery(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(check, "_run_bounded_iteration", lambda args, env: calls.append(args[1:]))
    target = "tests/unit/test_dev_tools.py::test_compact_iteration_preserves_selected_tests_and_delivery"
    assert check.main(["--iterate", "--compact", target]) == 0
    assert calls == [["-m", "pytest", target, "-q", "--tb=short"]]
    with pytest.raises(SystemExit, match="2"):
        check.main(["--compact", target])
    assert "--compact requires --iterate" in capsys.readouterr().err


@pytest.mark.parametrize("exit_code", [0, 7])
def test_bounded_iteration_retains_tail_and_exit_code(monkeypatch, capsys, exit_code):
    def run(args, cwd, env, stdout, stderr):
        stdout.write(b"discarded" * 1000 + b"\nFAILED NODE OR SUMMARY\n")
        return subprocess.CompletedProcess(args, exit_code)

    monkeypatch.setattr(check.subprocess, "run", run)
    if exit_code:
        with pytest.raises(SystemExit, match=str(exit_code)):
            check._run_bounded_iteration(["pytest"], {})
    else:
        check._run_bounded_iteration(["pytest"], {})
    output = capsys.readouterr()
    assert "earlier output bytes omitted" in output.out
    assert "FAILED NODE OR SUMMARY" in output.out
    assert len(output.out.encode("utf-8")) < check.ITERATION_OUTPUT_BYTES + 300
    assert bool(output.err) is bool(exit_code)


def test_cost_comparison_supports_custom_tasks_and_usage_without_billing():
    common = {"task": "custom-1", "pair": 1, "elapsed_seconds": 1, "accepted": True}
    rows = [
        {**common, "arm": "baseline", "input_tokens": 900, "output_tokens": 100,
         "cached_input_tokens": 500, "reasoning_tokens": 50},
        {**common, "arm": "candidate", "input_tokens": 450, "output_tokens": 50},
    ]
    report = agent_costs.summarize(rows)
    assert report["accepted_token_pairs"] == 1
    assert report["median_paired_token_reduction"] == pytest.approx(0.5)
    assert report["median_paired_cost_reduction"] is None
    assert report["tasks"]["custom-1"]["accepted_token_pairs"] == 1
    with pytest.raises(ValueError):
        agent_costs.summarize([dict(rows[0], task="arbitrary sensitive text")])


def test_tool_navigation_includes_only_active_evaluation_adapters(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(symbols, "ROOT", tmp_path)
    monkeypatch.setattr(check, "ROOT", tmp_path)
    _git(tmp_path, "init", "-q")
    for folder in ("evals/adapters", "evals/historical", "evals/results"):
        path = tmp_path / folder / "example.py"
        path.parent.mkdir(parents=True)
        path.write_text("def example():\n    return 42\n", encoding="utf-8")
        _git(tmp_path, "add", f"{folder}/example.py")
    assert symbols.main(["--find", "example", "--area", "tools"]) == 0
    assert capsys.readouterr().out == "evals/adapters/example.py:1-2 example\n"
    assert symbols.main(["evals/adapters/example.py", "example", "--show"]) == 0
    assert "return 42" in capsys.readouterr().out
    for folder in ("evals/historical", "evals/results"):
        with pytest.raises(ValueError):
            symbols.source_path(f"{folder}/example.py")
    target = tmp_path / "tests/unit/test_example.py"
    target.parent.mkdir(parents=True)
    target.write_text("def test_example():\n    pass\n", encoding="utf-8")
    monkeypatch.setitem(check._CHANGED_TEST_MAP, "evals/adapters/example.py", ["tests/unit/test_example.py"])
    assert agent_context.main(["--path", "evals/adapters/example.py"]) == 0
    assert "tests/unit/test_example.py" in capsys.readouterr().out


def test_evaluation_adapter_modules_have_test_routes():
    root = check.ROOT
    paths = [path.relative_to(root).as_posix() for path in (root / "evals/adapters").glob("*.py")]
    assert len(paths) == 6
    plan = check._test_plan(paths)
    assert not plan.unmapped
    assert not plan.missing


def test_n8n_connector_navigation_and_routes(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(symbols, "ROOT", tmp_path)
    _git(tmp_path, "init", "-q")
    path = "integrations/n8n/connectors/example.py"
    source = tmp_path / path
    source.parent.mkdir(parents=True)
    source.write_text("def example():\n    return 42\n", encoding="utf-8")
    _git(tmp_path, "add", path)
    assert symbols.main(["--find", "example", "--area", "tools"]) == 0
    assert capsys.readouterr().out == f"{path}:1-2 example\n"
    assert symbols.main([path, "example", "--show"]) == 0
    assert "return 42" in capsys.readouterr().out
    with pytest.raises(ValueError):
        symbols.source_path("integrations/n8n/results/example.py")
    paths = [
        "integrations/n8n/start.ps1",
        "integrations/n8n/connectors/provider_benchmark.py",
        "integrations/n8n/workflows/provider_reliability.json",
        "tests/integration/test_n8n_workflow.js",
    ]
    plan = check._test_plan(paths)
    assert plan.iteration_targets == ["tests/integration/test_n8n_workflow.py"]
    assert not plan.unmapped
    assert not plan.missing
