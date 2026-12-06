#!/usr/bin/env python3
"""Find current Python definitions and candidate callers."""

from __future__ import annotations

import argparse
import ast
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFINITIONS = (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
SAFE_ROOTS = ("src/psyche", "tests/unit", "tests/integration")
SEARCH_AREAS = {"product": (SAFE_ROOTS[0],), "tests": SAFE_ROOTS[1:], "tools": ("evals", "scripts", "integrations/n8n/connectors")}
MAX_DEFINITIONS = 40
MAX_PREVIEW_LINES = 40
MAX_PREVIEW_COLUMNS = 400
MAX_PREVIEW_BYTES = 4096


def source_path(value: str) -> Path:
    path = (ROOT / value).resolve()
    for directory in SAFE_ROOTS:
        if path.suffix == ".py" and path.is_relative_to(ROOT / directory):
            return path
    if path.suffix == ".py" and path.parent in (ROOT / "evals", ROOT / "evals" / "adapters", ROOT / "scripts", ROOT / "integrations" / "n8n" / "connectors"):
        return path
    raise ValueError("Choose a Python file under src/psyche, tests/unit, tests/integration, evals, scripts, or integrations/n8n/connectors.")


def _definitions(node: ast.AST, prefix: str = ""):
    for child in ast.iter_child_nodes(node):
        if isinstance(child, DEFINITIONS):
            name = prefix + child.name
            start = min((decorator.lineno for decorator in child.decorator_list), default=child.lineno)
            yield name, start, child.end_lineno or child.lineno
            yield from _definitions(child, name + ".")
        else:
            yield from _definitions(child, prefix)


def definitions(raw: bytes, path: str) -> list[tuple[str, int, int]]:
    return sorted(_definitions(ast.parse(raw, filename=path)), key=lambda entry: entry[1])


def matches(qualified: str, query: str) -> bool:
    return query in (qualified, qualified.rsplit(".", 1)[-1])


def _candidates(query: str, area: str, callers: bool):
    tracked = subprocess.check_output(
        ["git", "ls-files", "-z", "--", *SEARCH_AREAS[area]], cwd=ROOT, stderr=subprocess.PIPE
    )
    for entry in dict.fromkeys(tracked.split(b"\0")):
        name = os.fsdecode(entry)
        if not name.endswith(".py"):
            continue
        if area == "tools" and not (name.count("/") == 1 or (name.startswith("evals/adapters/") and name.count("/") == 2) or (name.startswith("integrations/n8n/connectors/") and name.count("/") == 3)):
            continue
        path = source_path(name)
        if not path.is_file():
            continue
        tree = ast.parse(path.read_bytes(), filename=name)
        if callers:
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                target = node.func
                if isinstance(target, ast.Name) and target.id == query:
                    yield f"{name}:{node.lineno} {query}"
                elif isinstance(target, ast.Attribute) and target.attr == query:
                    yield f"{name}:{node.lineno} {query}"
                elif (
                    isinstance(target, ast.Name) and target.id == "getattr"
                    and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant)
                    and node.args[1].value == query
                ):
                    yield f"{name}:{node.lineno} getattr({query})"
        else:
            for qualified, start, end in _definitions(tree):
                if matches(qualified, query):
                    yield f"{name}:{start}-{end} {qualified}"


def _find(query: str, area: str, callers: bool) -> int:
    if callers:
        print("Candidate call sites by short name. Confirm the receiver at the call site.")
    results = sorted(set(_candidates(query, area, callers)))
    for result in results[:MAX_DEFINITIONS]:
        print(result)
    if len(results) > MAX_DEFINITIONS:
        print(f"Showing {MAX_DEFINITIONS} of {len(results)} matches.")
    if not results:
        print(f"No matches in tracked {area} files present in this checkout.")
    return 0 if results else 1


def numbered_preview(text: str, first: int, last: int):
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    for number, line in enumerate(lines[first - 1 : last], first):
        preview = line if len(line) <= MAX_PREVIEW_COLUMNS else line[:MAX_PREVIEW_COLUMNS] + " [line clipped]"
        yield f"{number:5} {preview}"


def preview_window(text: str, first: int, last: int, lines: int) -> tuple[list[str], int]:
    """Return one contiguous window within both the line and UTF-8 byte budgets."""
    result = []
    remaining = MAX_PREVIEW_BYTES
    for line in numbered_preview(text, first, min(last, first + lines - 1)):
        size = len(line.encode("utf-8")) + 1
        if size > remaining:
            break
        result.append(line)
        remaining -= size
    return result, first + len(result) - 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", nargs="?", help="Repository-relative Python file.")
    parser.add_argument("symbol", nargs="?", help="Exact name or qualified name, such as Database.search_memories.")
    parser.add_argument("--show", action="store_true", help="Preview one symbol in a bounded window.")
    parser.add_argument("--from-line", type=int, help="Start a preview at this absolute line within the symbol.")
    parser.add_argument("--find", metavar="SYMBOL", help="Search tracked working-tree Python files in an area.")
    parser.add_argument("--area", choices=SEARCH_AREAS, help="Search area for --find (default: product).")
    parser.add_argument("--callers", action="store_true", help="Find lexical call-site candidates by short name.")
    args = parser.parse_args(argv)
    if args.from_line is not None and not args.show:
        parser.error("--from-line requires --show")
    if args.find:
        if args.path or args.symbol or args.show or (args.callers and not args.find.isidentifier()):
            parser.error("--find takes no path or --show. --callers needs a short name.")
        try:
            return _find(args.find, args.area or "product", args.callers)
        except (OSError, SyntaxError, ValueError, subprocess.CalledProcessError) as exc:
            parser.error(str(exc))
    if args.path is None or args.callers or args.area:
        parser.error("Choose a path or use --find. --area and --callers require --find.")
    if args.show and not args.symbol:
        parser.error("--show requires a symbol")

    try:
        path = source_path(args.path)
        raw = path.read_bytes()
        found = definitions(raw, args.path)
        text = raw.decode("utf-8-sig") if args.show else ""
    except (OSError, SyntaxError, ValueError) as exc:
        parser.error(str(exc))

    if args.symbol:
        found = [entry for entry in found if matches(entry[0], args.symbol)]
        if not found:
            parser.error(f"Symbol {args.symbol!r} was not found in {args.path}")

    if args.show:
        if len(found) != 1:
            parser.error("--show needs exactly one match. Supply a qualified name.")
        _, start, end = found[0]
        first = start if args.from_line is None else args.from_line
        if not start <= first <= end:
            parser.error(f"--from-line must be within {start}-{end}")

    for name, start, end in found[:MAX_DEFINITIONS]:
        print(f"{path.relative_to(ROOT).as_posix()}:{start}-{end} {name}")
    if len(found) > MAX_DEFINITIONS:
        print(f"Showing {MAX_DEFINITIONS} of {len(found)} definitions. Supply a symbol to narrow.")

    if args.show:
        window, stop = preview_window(text, first, end, MAX_PREVIEW_LINES)
        print(*window, sep="\n")
        if stop < end:
            print(f"Continue only if needed: --show --from-line {stop + 1}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
