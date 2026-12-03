#!/usr/bin/env python3
"""Find current Python definition ranges in one repository source or test file."""

from __future__ import annotations

import argparse
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFINITIONS = (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
SAFE_ROOTS = ("src/psyche", "tests/unit", "tests/integration")
MAX_DEFINITIONS = 40
MAX_PREVIEW_LINES = 120
MAX_PREVIEW_COLUMNS = 400


def _source_path(value: str) -> Path:
    path = (ROOT / value).resolve()
    for directory in SAFE_ROOTS:
        if path.suffix == ".py" and path.is_relative_to(ROOT / directory):
            return path
    if path.suffix == ".py" and path.parent in (ROOT / "evals", ROOT / "scripts"):
        return path
    raise ValueError("Choose a Python file under src/psyche, tests/unit, tests/integration, evals, or scripts.")


def _definitions(node: ast.AST, prefix: str = ""):
    for child in ast.iter_child_nodes(node):
        if isinstance(child, DEFINITIONS):
            name = prefix + child.name
            start = min((decorator.lineno for decorator in child.decorator_list), default=child.lineno)
            yield name, start, child.end_lineno or child.lineno
            yield from _definitions(child, name + ".")
        else:
            yield from _definitions(child, prefix)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", help="Repository-relative Python file.")
    parser.add_argument("symbol", nargs="?", help="Exact name or qualified name, such as Database.search_memories.")
    parser.add_argument("--show", action="store_true", help="Preview up to 120 lines of one matching symbol.")
    args = parser.parse_args(argv)
    if args.show and not args.symbol:
        parser.error("--show requires a symbol")

    try:
        path = _source_path(args.path)
        raw = path.read_bytes()
        definitions = sorted(_definitions(ast.parse(raw, filename=args.path)), key=lambda entry: entry[1])
        text = raw.decode("utf-8-sig") if args.show else ""
    except (OSError, SyntaxError, ValueError) as exc:
        parser.error(str(exc))

    if args.symbol:
        definitions = [
            entry for entry in definitions if args.symbol in (entry[0], entry[0].rsplit(".", 1)[-1])
        ]
        if not definitions:
            parser.error(f"Symbol {args.symbol!r} was not found in {args.path}")

    for name, start, end in definitions[:MAX_DEFINITIONS]:
        print(f"{path.relative_to(ROOT).as_posix()}:{start}-{end} {name}")
    if len(definitions) > MAX_DEFINITIONS:
        print(f"Showing {MAX_DEFINITIONS} of {len(definitions)} definitions. Supply a symbol to narrow.")

    if args.show:
        if len(definitions) != 1:
            parser.error("--show needs exactly one match. Supply a qualified name.")
        _, start, end = definitions[0]
        lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        stop = min(end, start + MAX_PREVIEW_LINES - 1)
        for number, line in enumerate(lines[start - 1 : stop], start):
            preview = line if len(line) <= MAX_PREVIEW_COLUMNS else line[:MAX_PREVIEW_COLUMNS] + " [line clipped]"
            print(f"{number:5} {preview}")
        if stop < end:
            print(f"Preview ends at line {stop}. Read the remaining range only if needed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
