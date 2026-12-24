"""Reuse the daily provider probe for the legacy benchmark without new requests."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from integrations.n8n.connectors import monitoring_daily_provider as daily
from integrations.n8n.connectors import provider_benchmark as benchmark


def report():
    day = datetime.now(timezone.utc).date().isoformat()
    path = daily.REPORTS / (day + ".json")
    benchmark.require(path.is_file() and not path.is_symlink() and path.stat().st_size <= 8192,
                      "daily_evidence_unavailable")
    raw = benchmark.read_json(path)
    value = daily.clean_report(raw, raw.get("execution_id", ""))
    benchmark.require(value.get("execution_status") == "completed" and value["day"] == day
                      and value.get("verification_scope", "full") == "full", "daily_evidence_incomplete")
    return {"schema_version": 1, "source": "daily-provider", "day": day,
            "source_execution_id": value["execution_id"], "providers": value["providers"],
            "decision": value["decision"]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--execution-id", required=True)
    args = parser.parse_args()
    benchmark.require(args.execution_id.isdigit(), "invalid_execution_id")
    print(json.dumps({**report(), "execution_id": args.execution_id}, allow_nan=False))


if __name__ == "__main__":
    main()
