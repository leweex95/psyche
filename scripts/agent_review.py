"""Summarize changed Python symbols, Git state, and test routes without printing source."""

from __future__ import annotations

import argparse
import difflib
import os
import subprocess
from collections import defaultdict

from . import check, symbols

MAX_FILES = 16
MAX_SYMBOLS = 8
MAX_BYTES = 512_000
BLOB_MODES = {b"100644", b"100755"}


def _git_paths(*args: str) -> list[str]:
    return [os.fsdecode(path) for path in check._git(*args).split(b"\0") if path]


def _blob(metadata: bytes, *, tree: bool) -> bytes:
    fields = metadata.split()
    if fields[0] not in BLOB_MODES:
        raise ValueError("nonregular file")
    oid = fields[2] if tree else fields[1]
    if tree and int(fields[3]) > MAX_BYTES:
        raise ValueError("source exceeds review size limit")
    if not tree and int(check._git("cat-file", "-s", oid.decode("ascii"))) > MAX_BYTES:
        raise ValueError("source exceeds review size limit")
    return check._git("cat-file", "blob", oid.decode("ascii"))


def _old_source(base: str, name: str) -> bytes:
    entry = check._git("--literal-pathspecs", "ls-tree", "-l", "-z", base, "--", name)
    return _blob(entry.partition(b"\t")[0], tree=True) if entry else b""


def _new_source(name: str, tracked: set[str], sparse: set[str], *, staged: bool) -> bytes:
    if staged:
        entries = _git_paths("--literal-pathspecs", "ls-files", "--stage", "-z", "--", name)
        if not entries:
            return b""
        if len(entries) != 1 or entries[0].partition("\t")[0].split()[2] != "0":
            raise ValueError("unmerged index entries")
        return _blob(os.fsencode(entries[0].partition("\t")[0]), tree=False)

    path = check.ROOT / name
    if name in sparse and not path.exists():
        raise ValueError("file is outside sparse checkout")
    if not path.exists() and not path.is_symlink():
        return b""
    if name not in tracked or not path.is_file() or path.resolve() != path:
        raise ValueError("untracked or nonregular path")
    if path.stat().st_size > MAX_BYTES:
        raise ValueError("source exceeds review size limit")
    return path.read_bytes()


def _scope_by_line(raw: bytes, name: str, line_count: int) -> list[tuple[str, int]]:
    scopes = [("<module>", 1)] * line_count
    # Assign enclosing scopes first so the narrowest definition owns each line.
    definitions = sorted(symbols.definitions(raw, name), key=lambda symbol: symbol[2] - symbol[1], reverse=True)
    for symbol, first, last in definitions:
        scopes[first - 1 : last] = [(symbol, first)] * (last - first + 1)
    return scopes


def _text_lines(raw: bytes) -> list[str]:
    text = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    return text.removesuffix("\n").split("\n") if text else []


def _changed_symbols(name: str, before: bytes, after: bytes) -> tuple[dict[str, set[int]], dict[str, set[int]]]:
    old_lines, new_lines = _text_lines(before), _text_lines(after)
    if old_lines == new_lines:
        return {}, {}
    old_scopes = _scope_by_line(before, name, len(old_lines))
    new_scopes = _scope_by_line(after, name, len(new_lines))
    old: dict[str, set[int]] = defaultdict(set)
    new: dict[str, set[int]] = defaultdict(set)
    for operation, first, last, start, stop in difflib.SequenceMatcher(None, old_lines, new_lines).get_opcodes():
        if operation != "equal":
            for symbol, line in old_scopes[first:last]:
                old[symbol].add(line)
            for symbol, line in new_scopes[start:stop]:
                new[symbol].add(line)
    return old, new


def _review(base: str, paths: list[str], *, staged: bool) -> None:
    entries = _git_paths("ls-files", "--cached", "-t", "-z")
    tracked = {entry[2:] for entry in entries}
    sparse = {entry[2:] for entry in entries if entry.startswith("S ")}
    candidates = []
    untracked = 0
    for name in paths:
        if not staged and name not in tracked and (check.ROOT / name).exists():
            untracked += 1
            continue
        try:
            symbols.source_path(name)
        except ValueError:
            continue
        candidates.append(name)

    print(f"{len(paths)} changed paths. {len(candidates)} Python paths eligible for symbol review. {untracked} untracked.")
    for name in candidates[:MAX_FILES]:
        try:
            before = _old_source(base, name)
            after = _new_source(name, tracked, sparse, staged=staged)
            old, new = _changed_symbols(name, before, after)
        except SyntaxError:
            print(f"{name}: symbol lookup unavailable for invalid Python")
            continue
        except UnicodeError:
            print(f"{name}: symbol lookup requires UTF-8")
            continue
        except (OSError, ValueError, subprocess.CalledProcessError) as exc:
            reason = str(exc) if type(exc) is ValueError else "source unavailable"
            print(f"{name}: {reason}")
            continue
        symbols_changed = sorted(old.keys() | new.keys(), key=lambda key: (min(new.get(key) or old[key]), key))
        print(f"{name}: {len(symbols_changed)} affected scopes")
        if not symbols_changed:
            print("  no line-content delta in this view")
        for symbol in symbols_changed[:MAX_SYMBOLS]:
            before_lines = ",".join(map(str, sorted(old.get(symbol, ()))))
            after_lines = ",".join(map(str, sorted(new.get(symbol, ()))))
            print(f"  {symbol}  prior {before_lines or '-'}  current {after_lines or '-'}")
        if len(symbols_changed) > MAX_SYMBOLS:
            print(f"  {len(symbols_changed) - MAX_SYMBOLS} additional scopes. Inspect relevant hunks.")
    if len(candidates) > MAX_FILES:
        print(f"{len(candidates) - MAX_FILES} additional Python paths. Use --path to narrow.")

    plan = check._test_plan(paths)
    if plan.unmapped or plan.missing:
        print(f"Verification: full offline fallback ({len(plan.unmapped)} unmapped, {len(plan.missing)} missing test targets).")
    elif plan.targets:
        print(f"Verification for reviewed paths: {len(plan.targets)} focused targets")
        for target in plan.targets[:MAX_SYMBOLS]:
            print(f"  {target}")
        if len(plan.targets) > MAX_SYMBOLS:
            print("  Additional targets omitted. Use scripts/check.py --changed --plan with the relevant base.")
    else:
        print("Verification: no changed test routes.")


def _handoff() -> None:
    head = check._git("rev-parse", "HEAD").decode("ascii").strip()
    branch = check._git("rev-parse", "--abbrev-ref", "HEAD").decode("utf-8", errors="replace").strip()
    status = _git_paths("status", "--porcelain=v1", "--no-renames", "-z")
    tracked = [entry[:2] for entry in status if not entry.startswith(("??", "!!"))]
    staged = sum(entry[0] != " " for entry in tracked)
    unstaged = sum(entry[1] != " " for entry in tracked)
    untracked = sum(entry.startswith("??") for entry in status)
    print(f"\nCheckpoint at {head} ({branch})")
    print(f"Repository status: {staged} staged, {unstaged} unstaged tracked, {untracked} untracked entries")
    print(
        "Task and acceptance criterion:\n"
        "Completed work and changed symbols:\n"
        "Invariants and open gates:\n"
        "Verification and code state:\n"
        "Blocker:\n"
        "Next action (path and symbol, or test node):"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--base", help="Compare the working tree with this ref's merge base.")
    mode.add_argument("--staged", action="store_true", help="Compare the index with HEAD.")
    parser.add_argument("--path", action="append", help="Limit review and test routing to this exact repo-relative path.")
    parser.add_argument("--handoff", action="store_true", help="Append fields for a local handoff checkpoint.")
    args = parser.parse_args(argv)
    try:
        base = check._git("rev-parse", "HEAD").decode("ascii").strip()
        if args.base:
            ref = check._git("rev-parse", "--verify", "--end-of-options", args.base + "^{commit}").decode("ascii").strip()
            base = check._git("merge-base", "HEAD", ref).decode("ascii").strip()
        if args.staged:
            paths = _git_paths("diff", "--cached", "--no-renames", "--name-only", "-z", "--")
        else:
            paths = check._changed_files(args.base)
        if args.path:
            paths = [path for path in paths if path in args.path]
        print(f"{'Index' if args.staged else 'Working tree'} against {base}")
        _review(base, paths, staged=args.staged)
        if args.handoff:
            _handoff()
        return 0
    except subprocess.CalledProcessError:
        parser.error("Git could not resolve the requested review. Check the checkout and base ref.")


if __name__ == "__main__":
    raise SystemExit(main())
