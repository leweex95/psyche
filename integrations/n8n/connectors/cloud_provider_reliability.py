"""Hosted daily provider probe. Browser sessions are never copied to runners."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def run(run_id, *, probe=None, now=None):
    if not run_id.isascii() or not run_id.isdigit() or len(run_id) > 20:
        raise ValueError("invalid_run_id")
    if os.environ.get("PSYCHE_CLOUD_PROVIDER_AUTHORIZED") != "1":
        raise ValueError("cloud_probe_not_authorized")
    from psyche.restricted_beta import deny_external
    deny_external()
    now = now or datetime.now(timezone.utc)
    if probe is None:
        from integrations.n8n.connectors.daily_deepseek_status import run as probe
    try:
        deep = {"provider": "deepseek", **probe(ROOT)}
    except Exception:
        # Exceptions can contain credentials or response bodies.
        deep = {"provider": "deepseek", "status": "blocked", "latency_ms": None,
                "failure_class": "probe_unavailable"}
    return {"schema_version": 1, "day": now.astimezone(timezone.utc).date().isoformat(),
            "execution_id": run_id, "source": "github_actions",
            "providers": [deep, {"provider": "textgenhub.chatgpt", "status": "unsupported",
                                 "latency_ms": None, "failure_class": "hosted_browser_session_unavailable"}]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = run(args.run_id)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0 if report["providers"][0]["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
