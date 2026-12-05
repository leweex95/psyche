"""Summarize paired ADE trials from a sanitized JSON array on standard input."""

from __future__ import annotations

import argparse
import json
import math
import re
import statistics
import sys

from .agent_context import TASKS

ARMS = ("baseline", "candidate")
CUSTOM_TASK = re.compile(r"custom-[0-9]{1,6}")
COUNTS = (
    "input_tokens", "cached_input_tokens", "output_tokens", "reasoning_tokens",
    "tool_calls", "duplicate_retrieval_bytes", "patch_failures", "test_runs",
)
NUMBERS = ("cost_usd", "elapsed_seconds", *COUNTS)
REQUIRED = {"task", "pair", "arm", "accepted", "elapsed_seconds"}
MAX_BYTES = 1_000_000


def _validate(rows: object) -> list[dict]:
    if not isinstance(rows, list) or not rows:
        raise ValueError("Provide a nonempty JSON array of trials.")
    seen = set()
    for number, row in enumerate(rows, 1):
        try:
            if not isinstance(row, dict) or not REQUIRED <= row.keys() <= REQUIRED | set(NUMBERS):
                raise ValueError
            if (not isinstance(row["task"], str)
                    or (row["task"] not in TASKS and not CUSTOM_TASK.fullmatch(row["task"]))
                    or row["arm"] not in ARMS):
                raise ValueError
            if type(row["pair"]) is not int or row["pair"] < 1 or type(row["accepted"]) is not bool:
                raise ValueError
            for field in NUMBERS:
                value = row.get(field)
                if value is None and field not in REQUIRED:
                    continue
                types = (int,) if field in COUNTS else (int, float)
                if type(value) not in types or not math.isfinite(value) or value < 0:
                    raise ValueError
            if row.get("cached_input_tokens") is not None and row.get("input_tokens") is not None:
                if row["cached_input_tokens"] > row["input_tokens"]:
                    raise ValueError
            key = row["task"], row["pair"], row["arm"]
            if key in seen:
                raise ValueError
            seen.add(key)
        except (ValueError, TypeError, OverflowError):
            raise ValueError(f"Trial {number} has invalid, unexpected, or duplicate metadata.") from None
    return rows


def _arm(rows: list[dict]) -> dict:
    accepted = sum(row["accepted"] for row in rows)
    totals = {
        field: sum(row[field] for row in rows) if rows and all(row.get(field) is not None for row in rows) else None
        for field in NUMBERS
    }
    cost = totals["cost_usd"]
    return {
        "trials": len(rows),
        "accepted": accepted,
        "totals": totals,
        "cost_per_accepted_task_usd": cost / accepted if cost is not None and accepted else None,
    }


def summarize(rows: object) -> dict:
    trials = _validate(rows)
    by_task = {}
    deltas = []
    token_deltas = []
    for task in (*TASKS, *sorted({row["task"] for row in trials} - TASKS.keys())):
        pairs = {}
        for trial in trials:
            if trial["task"] == task:
                pairs.setdefault(trial["pair"], {})[trial["arm"]] = trial
        comparable = []
        token_comparable = []
        complete_pairs = sum(len(pair) == 2 for pair in pairs.values())
        for pair in pairs.values():
            if len(pair) != 2 or not all(row["accepted"] for row in pair.values()):
                continue
            baseline, candidate = (pair[arm] for arm in ARMS)
            if baseline.get("cost_usd") and candidate.get("cost_usd") is not None:
                comparable.append(1 - candidate["cost_usd"] / baseline["cost_usd"])
            # Report input/output totals without double-counting cache or reasoning subsets.
            if all(row.get(field) is not None for row in pair.values()
                   for field in ("input_tokens", "output_tokens")):
                before = baseline["input_tokens"] + baseline["output_tokens"]
                after = candidate["input_tokens"] + candidate["output_tokens"]
                if before:
                    token_comparable.append(1 - after / before)
        deltas.extend(comparable)
        token_deltas.extend(token_comparable)
        by_task[task] = {
            "complete_pairs": complete_pairs,
            "unpaired_trials": len(pairs) - complete_pairs,
            "accepted_billable_pairs": len(comparable),
            "accepted_token_pairs": len(token_comparable),
            "median_paired_token_reduction": statistics.median(token_comparable) if token_comparable else None,
            "median_paired_cost_reduction": statistics.median(comparable) if comparable else None,
            **{arm: _arm([pair[arm] for pair in pairs.values() if arm in pair]) for arm in ARMS},
        }
    return {
        "accepted_billable_pairs": len(deltas),
        "accepted_token_pairs": len(token_deltas),
        "median_paired_token_reduction": statistics.median(token_deltas) if token_deltas else None,
        "median_paired_cost_reduction": statistics.median(deltas) if deltas else None,
        **{arm: _arm([row for row in trials if row["arm"] == arm]) for arm in ARMS},
        "tasks": by_task,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    try:
        data = sys.stdin.buffer.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError("Keep the sanitized trial input under 1 MB.")
        print(json.dumps(summarize(json.loads(data)), indent=2))
    except (ValueError, UnicodeError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
