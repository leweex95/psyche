"""Scan explicitly selected synthetic fixture files, not user data or arbitrary secrets."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import zipfile

MAX_FILE = 32 * 1024 * 1024
MAX_TOTAL = 256 * 1024 * 1024
MAX_FILES = 2000


def patterns(markers):
    if not markers or len(markers) > 32 or any(not isinstance(m, str) or not 12 <= len(m) <= 256 for m in markers):
        raise ValueError("invalid_synthetic_markers")
    result = set()
    for marker in markers:
        raw = marker.encode()
        result.update((raw, marker.encode("utf-16-le"), marker.encode("utf-16-be"),
                       base64.b64encode(raw), base64.urlsafe_b64encode(raw).rstrip(b"="),
                       json.dumps(marker, ensure_ascii=True)[1:-1].encode()))
    return result


def scan(root, markers):
    root = Path(root)
    needles = patterns(markers)
    matches = []
    count = total = 0

    def inspect(name, data):
        nonlocal count, total
        count += 1
        total += len(data)
        if count > MAX_FILES or total > MAX_TOTAL or len(data) > MAX_FILE:
            raise ValueError("scan_limit_exceeded")
        if any(needle in data or needle in name.encode() for needle in needles):
            matches.append(hashlib.sha256(name.encode()).hexdigest())

    if not root.is_dir() or root.is_symlink():
        raise ValueError("invalid_scan_root")
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or getattr(path.lstat(), "st_file_attributes", 0) & 0x400:
            raise ValueError("unsafe_scan_entry")
        if path.is_dir():
            continue
        if not path.is_file() or path.stat().st_size > MAX_FILE:
            raise ValueError("unsafe_or_oversized_file")
        relative = path.relative_to(root).as_posix()
        with path.open("rb") as stream:
            inspect(relative, stream.read(MAX_FILE + 1))
        if path.suffix.casefold() == ".zip":
            with zipfile.ZipFile(path) as archive:
                if len(archive.infolist()) > MAX_FILES:
                    raise ValueError("archive_limit")
                for member in archive.infolist():
                    if member.is_dir():
                        continue
                    if member.file_size > MAX_FILE or total + member.file_size > MAX_TOTAL:
                        raise ValueError("archive_limit")
                    if Path(member.filename).suffix.casefold() == ".zip":
                        raise ValueError("nested_archive_unscanned")
                    with archive.open(member) as stream:
                        data = stream.read(MAX_FILE + 1)
                    inspect(relative + ":" + member.filename, data)
    return {"files_scanned": count, "bytes_scanned": total, "matching_file_hashes": matches,
            "passed": count > 0 and not matches, "scope": "exact_synthetic_markers_only"}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--synthetic-markers", type=Path, required=True)
    p.add_argument("--confirm-disposable-synthetic", action="store_true", required=True)
    a = p.parse_args()
    try:
        output = scan(a.root, json.loads(a.synthetic_markers.read_text(encoding="utf-8")))
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile):
        output = {"passed": False, "reason": "scan_incomplete"}
    print(json.dumps(output, sort_keys=True))
    return 0 if output["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
