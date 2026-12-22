"""Read-only health audit for the local Psyche monitoring API.

This checks control-plane state and existing evidence. It never launches a
workflow or calls a model. A healthy audit does not prove a fresh end-to-end run.
"""
from __future__ import annotations

import argparse
import json
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8765"
EXPECTED = frozenset({
    "safety", "safety-live", "retrieval", "provider", "eval-conversation",
    "eval-conversation-r1", "eval-conversation-moves", "eval-extraction-4vd",
    "eval-extraction-4vr", "eval-verification-r3", "eval-consolidation",
    "eval-longitudinal", "eval-longitudinal-r4", "eval-memory-review-4vr",
})


def get_json(path: str, token: str | None = None) -> dict:
    headers = {"Origin": BASE}
    if token:
        headers["Authorization"] = "Bearer " + token
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(urllib.request.Request(BASE + path, headers=headers), timeout=30) as response:
        return json.load(response)


def audit(snapshot: dict, now_ms: int, max_age_days: int) -> dict:
    connected = snapshot.get("connected") is True
    sync = snapshot.get("last_sync_ms")
    fresh_sync = type(sync) is int and 0 <= now_ms - sync <= 120_000
    complete = snapshot.get("limited") is False
    rows = []
    for kind in sorted(EXPECTED):
        matches = [w for w in snapshot.get("workflows", [])
                   if w.get("kind") == kind and w.get("managed") is True]
        row = {"kind": kind, "state": "unavailable", "execution_id": None,
               "last_run_ms": None, "scheduled": None}
        if not (connected and fresh_sync and complete):
            row["state"] = "inventory_unavailable"
        elif len(matches) != 1:
            row["state"] = "missing_or_duplicate"
        else:
            workflow = matches[0]
            row["scheduled"] = workflow.get("schedule")
            latest = workflow.get("latest") or {}
            row["execution_id"] = latest.get("id")
            row["last_run_ms"] = latest.get("stopped_ms")
            if workflow.get("active") is not True:
                row["state"] = "inactive"
            elif latest.get("status") in {"error", "crashed", "canceled"}:
                row["state"] = "failed"
            elif latest.get("status") in {"new", "running", "waiting"}:
                row["state"] = "running"
            elif (latest.get("status") != "success" or latest.get("output_available") is not True
                  or latest.get("decision") not in {"pass", "measured", "attention_required"}
                  or not workflow.get("fingerprint")
                  or latest.get("workflow_fingerprint") != workflow.get("fingerprint")):
                row["state"] = "unverified"
            elif latest.get("decision") == "attention_required":
                row["state"] = "attention_required"
            elif (type(row["last_run_ms"]) is not int or row["last_run_ms"] > now_ms
                  or now_ms - row["last_run_ms"] > max_age_days * 86_400_000):
                row["state"] = "stale"
            else:
                row["state"] = "recent_execution_evidence"
        rows.append(row)
    return {"schema_version": 1, "checked_ms": now_ms, "connected": connected,
            "inventory_complete": complete and fresh_sync and connected,
            "provider_calls": 0, "workflows": rows}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-age-days", type=int, default=7)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--execution-id")
    args = parser.parse_args()
    if args.max_age_days < 1:
        parser.error("--max-age-days must be positive")
    if args.execution_id is not None and not re.fullmatch(r"[0-9]{1,20}", args.execution_id):
        parser.error("invalid execution id")
    now = int(time.time() * 1000)
    report = None
    for attempt in range(3):
        try:
            token = get_json("/api/session")["token"]
            report = audit(get_json("/api/direct/state", token), now, args.max_age_days)
            break
        except (OSError, ValueError, KeyError, urllib.error.URLError):
            if attempt < 2:
                time.sleep(2)
    if report is None:
        report = audit({}, now, args.max_age_days)
    if args.execution_id is not None:
        report.update(execution_id=args.execution_id, model_calls=0)
        print(json.dumps(report))
        return 0
    content = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        temporary = args.output.with_suffix(args.output.suffix + ".tmp")
        temporary.write_text(content, encoding="utf-8")
        temporary.replace(args.output)
    else:
        print(content, end="")
    return 0 if all(w["state"] == "recent_execution_evidence" for w in report["workflows"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
