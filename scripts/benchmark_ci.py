"""Paired Windows benchmark: identical frozen tests and fresh encrypted stores.

Run against separately checked-out baseline/candidate trees on the same host.
No live providers, private user content, or production storage are used.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET


TESTS = {
    "retrieval": (
        "test_retrieval_results_report_local_execution_without_queries",
        "retrieval-safe", 30,
    ),
    "consolidation": (
        "test_consolidation_results_separate_labels_from_missing_human_review",
        "consolidation-safe", 70,
    ),
    "extraction": (
        "test_extraction_results_omit_case_content_and_zero_negatives_stay_missing",
        "extraction-safe", 60,
    ),
}

MICROBENCH = r"""
import hashlib
import json
from pathlib import Path
import statistics
import sys
import tempfile
from time import perf_counter
from psyche.storage.database import Database

times = []
signature = None
with tempfile.TemporaryDirectory() as root:
    for index in range(10):
        start = perf_counter()
        db = Database(Path(root) / str(index))
        times.append(perf_counter() - start)
        try:
            assert db.conn.execute("SELECT version FROM schema_version").fetchall() == [(15,)]
            assert db.conn.execute("PRAGMA foreign_keys").fetchone() == (1,)
            assert db.conn.execute("PRAGMA cipher_version").fetchone()
            assert db.conn.execute("PRAGMA foreign_key_check").fetchall() == []
            if signature is None:
                rows = db.conn.execute(
                    "SELECT name, type, tbl_name FROM sqlite_master ORDER BY name"
                ).fetchall()
                schema = []
                for name, kind, table in rows:
                    if kind != "table":
                        continue
                    ident = '"' + name.replace('"', '""') + '"'
                    columns = db.conn.execute("PRAGMA table_info(" + ident + ")").fetchall()
                    foreign = db.conn.execute("PRAGMA foreign_key_list(" + ident + ")").fetchall()
                    indexes = db.conn.execute("PRAGMA index_list(" + ident + ")").fetchall()
                    index_details = []
                    for row in indexes:
                        index_name = '"' + row[1].replace('"', '""') + '"'
                        detail = db.conn.execute("PRAGMA index_xinfo(" + index_name + ")").fetchall()
                        index_details.append((row[1:], detail))
                    schema.append((name, columns, foreign, sorted(index_details)))
                signature = hashlib.sha256(json.dumps(schema, sort_keys=True).encode()).hexdigest()
        finally:
            db.close()
print(json.dumps({"count": len(times), "median_s": statistics.median(times),
                  "mean_s": statistics.mean(times), "schema_signature": signature}))
"""


def environment(root: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join((str(root / "src"), str(root)))
    env["PYTHONUTF8"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    return env


def run_tree(label: str, root: Path, output: Path) -> dict:
    env = environment(root)
    micro = subprocess.run(
        [sys.executable, "-c", MICROBENCH],
        cwd=root, env=env, text=True, capture_output=True, check=True, timeout=180,
    )
    storage = json.loads(micro.stdout.strip().splitlines()[-1])
    print(f"{label} fresh SQLCipher: {json.dumps(storage)}", flush=True)
    test_root = output / label
    report = output / f"{label}.xml"
    nodes = [f"tests/unit/test_unified_evaluation.py::{entry[0]}" for entry in TESTS.values()]
    start = time.perf_counter()
    subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "--durations=10",
         "-p", "scripts.ci_diagnostics", "--timeout=90", "--timeout-method=thread",
         "--basetemp", str(test_root), "--junitxml", str(report), *nodes],
        cwd=root, env=env, check=True, timeout=600,
    )
    total = time.perf_counter() - start
    cases = ET.parse(report).findall(".//testcase")
    durations = {}
    counts = {}
    for key, (node, directory, expected) in TESTS.items():
        matches = [case for case in cases if case.attrib.get("name") == node]
        assert len(matches) == 1
        assert not any(matches[0].find(kind) is not None for kind in ("failure", "error", "skipped")), (
            f"{label} {key} did not pass"
        )
        durations[key] = float(matches[0].attrib["time"])
        reports = list(test_root.glob(f"*/{directory}/results.json"))
        assert reports, f"Missing {label} {key} evaluation report"
        result = json.loads(reports[0].read_text(encoding="utf-8"))
        assert result["completed_cases"] == expected
        assert result["failed_cases"] == result["cancelled_cases"] == 0
        counts[key] = expected
    return {"storage": storage, "test_seconds": durations, "case_counts": counts,
            "pytest_wall_s": total}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--candidate-first", action="store_true")
    args = parser.parse_args()
    roots = {"baseline": args.baseline.resolve(), "candidate": args.candidate.resolve()}
    order = ("candidate", "baseline") if args.candidate_first else ("baseline", "candidate")
    with tempfile.TemporaryDirectory() as output:
        results = {label: run_tree(label, roots[label], Path(output)) for label in order}
    before, after = results["baseline"], results["candidate"]
    assert before["storage"]["schema_signature"] == after["storage"]["schema_signature"], (
        "Fresh schema metadata changed"
    )
    assert before["case_counts"] == after["case_counts"]
    comparison = {
        "fresh_database_median_s": (
            before["storage"]["median_s"], after["storage"]["median_s"]),
        "pytest_wall_s": (before["pytest_wall_s"], after["pytest_wall_s"]),
        **{key: (before["test_seconds"][key], after["test_seconds"][key]) for key in TESTS},
    }
    print("PAIRED_BENCHMARK_JSON=" + json.dumps({"results": results, "comparison": comparison}),
          flush=True)
    lines = ["| Workload | Baseline (s) | Candidate (s) | Reduction |",
             "|---|---:|---:|---:|"]
    for key, (old, new) in comparison.items():
        reduction = (1 - new / old) * 100 if old else 0
        lines.append(f"| {key} | {old:.3f} | {new:.3f} | {reduction:.1f}% |")
    lines.append("\nAll 160 frozen cases completed on both revisions; schema metadata matched.")
    summary = "\n".join(lines)
    print(summary, flush=True)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as handle:
            handle.write(summary + "\n")


if __name__ == "__main__":
    main()
