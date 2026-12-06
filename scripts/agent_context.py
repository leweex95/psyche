"""Generate bounded context packets and compare retrieval size for recurring tasks."""

from __future__ import annotations

import argparse
import json
import subprocess

from . import check, symbols

# Symbol ranges resolve against the current worktree. Each packet includes only
# relevant source/test symbols and one bounded canonical-document section.
TASKS = {
    "provider-config": (
        "Preserve environment precedence, operation overrides, and preflight limits.",
        "Provider contract tests use controlled transports. Live provider evaluation is a separate gate.",
        (
            ("src/psyche/config.py", "OperationLLMConfig"),
            ("src/psyche/llm/cloud.py", "provider_for"),
            ("src/psyche/llm/base.py", "assess_request_limits"),
            ("tests/unit/test_provider_config.py", "test_declared_provider_context_limit_blocks_all_openai_generation_paths"),
        ),
    ),
    "turn-cancellation": (
        "Clear process-local state on failure, preserve source checks, and keep sessions isolated.",
        "Use synthetic unit tests plus the applicable Windows/DPAPI lifecycle checks.",
        (
            ("src/psyche/conversation/orchestrator.py", "ConversationOrchestrator._process_turn"),
            ("src/psyche/conversation/orchestrator.py", "ConversationOrchestrator._clear_process_local_turn"),
            ("src/psyche/memory/extraction_worker.py", "AsyncExtractionWorker._run"),
            ("tests/integration/test_conversation_turn_lifecycle.py", "test_cancelled_turn_releases_process_local_request_and_pending_extraction_text"),
            ("tests/integration/test_conversation_turn_lifecycle.py", "test_cancelled_stream_turn_releases_process_local_request_and_pending_text"),
            ("tests/integration/test_conversation_turn_lifecycle.py", "test_shared_orchestrator_serializes_concurrent_cross_session_turns"),
        ),
    ),
    "longitudinal-correction": (
        "Require valid provenance and compatible targets, and prevent deleted sources from resurfacing.",
        "Verify production-path lifecycle with synthetic Windows/DPAPI integration where required.",
        (
            ("src/psyche/conversation/exploration_lifecycle.py", "ExplorationLifecycle._persist_longitudinal_items"),
            ("src/psyche/storage/longitudinal.py", "LongitudinalMixin.upsert_longitudinal_item"),
            ("src/psyche/storage/documents.py", "DocumentsMixin.delete_source"),
            ("tests/integration/test_longitudinal_memory_lifecycle.py", "test_production_multisession_longitudinal_answer_correction_and_deletion"),
        ),
    ),
    "voice-persistence": (
        "Persist only the played prefix on partial delivery and keep extraction ineligible.",
        "Use simulated audio and controlled providers. Physical voice acceptance remains separate.",
        (
            ("src/psyche/voice/pipeline.py", "VoiceTurnPipeline.process_utterance"),
            ("src/psyche/voice/pipeline.py", "VoiceTurnPipeline._persist_interrupted_prefix"),
            ("src/psyche/conversation/orchestrator.py", "ConversationOrchestrator.persist_partial_voice_response"),
            ("tests/unit/test_voice_primitives.py", "test_voice_failure_preserves_only_played_prefix_as_incomplete"),
            ("tests/unit/test_orchestrator.py", "test_interrupted_or_incomplete_voice_turn_never_extracts"),
        ),
    ),
    "eval-resume": (
        "Charge previous attempts to the resume budget and keep frozen datasets and manifests stable.",
        "Run the controlled offline quality gates. Preserve holdout and independent review boundaries.",
        (
            ("evals/unified.py", "main"),
            ("src/psyche/evaluation/runner.py", "run_evaluation"),
            ("tests/unit/test_unified_evaluation.py", "test_resume_budget_includes_prior_attempts_before_retry"),
        ),
    ),
    "eval-adapter": (
        "Choose one harness. Preserve native metric meaning, frozen dataset identity, and consent gates.",
        "Start with a synthetic offline adapter test. Use the evaluation inventory for coverage and gates.",
        (
            ("evals/unified.py", "_load_suite_context"),
            ("evals/adapters/conversation.py", "_execute_conversation"),
            ("src/psyche/evaluation/runner.py", "RunSpecification"),
            ("tests/unit/test_unified_evaluation.py", "test_unified_conversation_runner_reuses_existing_controlled_suite"),
        ),
    ),
}
PREVIEW_LINES = 24
DOC_SECTION_MAX_BYTES = 4_096
DOC_SECTIONS = {
    "provider-config": (("docs/PROVIDER_ARCHITECTURE.md", "Request contract and routing"),),
    "turn-cancellation": (("docs/ARCHITECTURE.md", "Ownership boundaries"),),
    "longitudinal-correction": (("docs/MEMORY.md", "Correction and deletion"),),
    "voice-persistence": (("docs/VOICE.md", "Physical acceptance (open)"),),
    "eval-resume": (("docs/EVALUATION_FRAMEWORK.md", "Runner and metrics"),),
    "eval-adapter": (("docs/EVALUATION_FRAMEWORK.md", "Evidence classes and comparison rules"),),
}


def _doc_section(path: str, heading: str) -> bytes:
    """Return one exact H2 section, bounded to keep task packets predictable."""
    doc = (symbols.ROOT / path).read_bytes()
    text = doc.decode("utf-8-sig")
    lines = text.splitlines()
    title = f"## {heading}"
    try:
        start = lines.index(title)
    except ValueError as exc:
        raise ValueError(f"{path}: missing section {title!r}") from exc
    end = next(
        (
            index
            for index in range(start + 1, len(lines))
            if lines[index].startswith("# ") or lines[index].startswith("## ")
        ),
        len(lines),
    )
    section = ("\n".join(lines[start:end]).rstrip() + "\n").encode("utf-8")
    if len(section) > DOC_SECTION_MAX_BYTES:
        raise ValueError(f"{path} {title}: {len(section)} bytes exceeds {DOC_SECTION_MAX_BYTES}-byte retrieval bound")
    return section


def _packet(task: str, *, preview: bool) -> tuple[str, dict[str, int]]:
    invariant, gate, anchors = TASKS[task]
    contents: dict[str, bytes] = {}
    locations: dict[str, list[tuple[str, int, int]]] = {}
    headings = [task, f"Invariant: {invariant}", f"Gate: {gate}", ""]
    excerpts = []
    tests = []
    for path, symbol in anchors:
        if path not in contents:
            contents[path] = symbols.source_path(path).read_bytes()
            locations[path] = symbols.definitions(contents[path], path)
        found = [entry for entry in locations[path] if entry[0] == symbol]
        if len(found) != 1:
            raise ValueError(f"{path}: expected one definition of {symbol}, found {len(found)}")
        _, first, last = found[0]
        headings.append(f"{path}:{first}-{last} {symbol}")
        if path.startswith("tests/"):
            tests.append(f"{path}::{symbol.replace('.', '::')}")
        if preview:
            window, stop = symbols.preview_window(contents[path].decode("utf-8-sig"), first, last, PREVIEW_LINES)
            excerpts.append(f"{path}:{first}-{stop} {symbol}")
            excerpts.extend(window)
            if stop < last:
                excerpts.append(f"Preview ends at {stop}; definition ends at {last}.")
    doc_sections = []
    doc_section_bytes = 0
    doc_file_bytes = 0
    for path, heading in DOC_SECTIONS[task]:
        raw = (symbols.ROOT / path).read_bytes()
        contents[path] = raw
        doc_file_bytes += len(raw)
        section_bytes = _doc_section(path, heading)
        doc_section_bytes += len(section_bytes)
        section = section_bytes.decode("utf-8")
        doc_sections.extend((f"{path} — {heading}", section.rstrip(), ""))
    headings.extend(("", "python scripts/check.py " + " ".join(tests)))
    output = "\n".join(headings + (["", *excerpts] if excerpts else []) + (["", *doc_sections] if doc_sections else [])) + "\n"
    return output, {
        "files": len(contents),
        "whole_file_bytes": sum(len(raw) for raw in contents.values()),
        "packet_bytes": len(output.encode("utf-8")),
        "doc_file_bytes": doc_file_bytes,
        "doc_section_bytes": doc_section_bytes,
    }


MAX_TASK_PATHS = 4
MAX_TASK_DEFINITIONS = 12
MAX_TASK_TARGETS = 12
MAX_TASK_BYTES = 8192


def _path_packet(paths: list[str]) -> str:
    """Discover current symbols and existing test routes without reading source into the agent context."""
    if not 1 <= len(paths) <= MAX_TASK_PATHS:
        raise ValueError(f"Choose one to {MAX_TASK_PATHS} exact task-owned Python files.")
    names = []
    sections = []
    for value in paths:
        path = symbols.source_path(value)
        name = path.relative_to(symbols.ROOT).as_posix()
        if name in names:
            continue
        names.append(name)
        if not path.is_file():
            raise ValueError(f"Missing task path: {name}")
        definitions = symbols.definitions(path.read_bytes(), name)
        sections.append(f"{name}: {len(definitions)} definitions")
        # Show shallow owners first; nested implementation details stay on demand.
        ordered = sorted(definitions, key=lambda item: (item[0].count("."), item[1]))
        for symbol, first, last in ordered[:MAX_TASK_DEFINITIONS]:
            sections.append(f"  {first}-{last} {symbol}")
        if len(ordered) > MAX_TASK_DEFINITIONS:
            sections.append(f"  {len(ordered) - MAX_TASK_DEFINITIONS} omitted; use symbols.py with an exact name.")
    plan = check._test_plan(names)
    sections.append("Iteration targets (not a delivery gate):")
    sections.extend(f"  {target}" for target in plan.iteration_targets[:MAX_TASK_TARGETS])
    if len(plan.iteration_targets) > MAX_TASK_TARGETS:
        sections.append("  Additional targets omitted; use check.py --changed --plan after editing.")
    if not plan.iteration_targets:
        sections.append("  No complete fast route; use canonical verification.")
    sections.append(f"Delivery: {len(plan.targets)} targets; {len(plan.unmapped)} unmapped, {len(plan.missing)} missing.")
    sections.append("Read only needed symbol windows; verify affected hunks and run canonical delivery checks.")
    output = "\n".join(sections) + "\n"
    if len(output.encode("utf-8")) > MAX_TASK_BYTES:
        raise ValueError("Task packet exceeds byte budget; narrow the paths.")
    return output


def _benchmark() -> dict:
    def git(*args: str) -> str:
        return subprocess.check_output(["git", *args], cwd=symbols.ROOT, text=True).strip()

    return {
        "head": git("rev-parse", "HEAD"),
        "dirty": bool(git("status", "--porcelain")),
        "active_document_bytes": sum(path.stat().st_size for path in (symbols.ROOT / "docs").glob("*.md")),
        "tasks": {task: _packet(task, preview=True)[1] for task in TASKS},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", nargs="?", choices=TASKS)
    parser.add_argument("--preview", action="store_true", help="Include up to 24 lines per definition.")
    parser.add_argument("--path", action="append", default=[], help="Route an exact Python file; repeat up to four times.")
    parser.add_argument("--benchmark", action="store_true", help="Print repository retrieval byte counts as JSON.")
    args = parser.parse_args(argv)
    if args.path and (args.task or args.preview or args.benchmark):
        parser.error("--path cannot be combined with a named task, preview, or benchmark")
    if args.benchmark and (args.task or args.preview):
        parser.error("--benchmark measures all tasks and includes their previews")
    if not args.benchmark and not args.task and not args.path:
        parser.error("Choose a task, --path, or --benchmark")
    try:
        if args.benchmark:
            print(json.dumps(_benchmark(), indent=2))
        elif args.path:
            print(_path_packet(args.path), end="")
        else:
            print(_packet(args.task, preview=args.preview)[0], end="")
    except (OSError, ValueError, SyntaxError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
