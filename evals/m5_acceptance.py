"""M5 local-only synthetic smoke launcher; no personal database access."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from . import unified
from psyche.config import Config
from psyche.evaluation.runner import EvaluationError
from psyche.remote_workspace import RemoteApplication, probe_all

def _forbid_database(*_args, **_kwargs):
    raise EvaluationError("M5 must never access the personal workspace database.")


def run_profile(provider, base, run_dir, *, live, allow_paid=False):
    if live and provider == "deepseek" and not allow_paid:
        raise EvaluationError("DeepSeek requires explicit on-demand paid authorization.")
    model = unified.M5_MODELS[provider] if live else None
    profile = unified.m5_config(base, provider) if live else Config()
    probe = None
    if live:
        probe = asyncio.run(probe_all(profile))
    results = {"mode": "live" if live else "controlled", "provider": provider,
               "model": model, "capability_probe": probe, "suites": {}}
    if live and not probe.get("ready"):
        results["status"] = "provider_probe_failed"
        return results
    for suite in unified.M5_CASE_IDS:
        path = run_dir / suite
        args = ["--m5-smoke", "--suite", suite, "--run-dir", str(path),
                "--max-requests", str(unified.M5_REQUEST_LIMITS[suite]),
                "--generation-parameters", json.dumps({
                    "temperature": 0.0, "max_output_tokens": unified.M5_OUTPUT_TARGETS[suite],
                })]
        if live:
            args += ["--live-provider", "--provider", provider, "--model", model]
            if provider == "deepseek":
                args.append("--allow-paid")
        status = unified.main(args, config_override=profile)
        result_path = path / "results.json"
        report = json.loads(result_path.read_text(encoding="utf-8")) if result_path.exists() else {}
        results["suites"][suite] = {
            "exit_code": status, "run_status": report.get("run_status", "not_completed"),
            "completed_cases": report.get("completed_cases", 0), "failed_cases": report.get("failed_cases", 0),
            "missing_case_ids": report.get("missing_case_ids"),
            "metrics": report.get("aggregate_metrics", []),
            "model_identities": report.get("model_identities"),
        }
        # Do not silently retry or proceed after a failed/ambiguous operation.
        if status != 0:
            results["status"] = "incomplete"
            return results
    results["status"] = "smoke_completed"
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Explicit consent to send only frozen synthetic examples.")
    parser.add_argument("--provider", choices=tuple(unified.M5_MODELS), default="textgenhub.chatgpt")
    parser.add_argument("--output-dir", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--allow-paid", action="store_true", help="Authorize this manually requested DeepSeek run only.")
    args = parser.parse_args(argv)
    if args.allow_paid != (args.live and args.provider == "deepseek"):
        parser.error("Paid testing requires --live --provider deepseek --allow-paid; default live testing uses TextGenHub.")
    run_dir = args.output_dir or unified.EVALS_ROOT / "results" / ("m5-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"))
    run_dir.mkdir(parents=True, exist_ok=False)
    summary = {"mode": "live" if args.live else "controlled", "profiles": {},
               "qualification": "Bounded smoke sample, not independent clinical or semantic acceptance."}
    app = None
    old_opt_in = os.environ.get("PSYCHE_EVAL_LIVE")
    try:
        if args.live:
            # Reuse the same local credential loader as the paired runtime.
            # The personal database factory is replaced with a fail-closed guard.
            app = RemoteApplication(database=_forbid_database)
            base = app.base_config()
            os.environ["PSYCHE_EVAL_LIVE"] = "1"
            providers = [args.provider]
        else:
            base = Config()
            providers = ["controlled"]
        for provider in providers:
            try:
                summary["profiles"][provider] = run_profile(provider, base, run_dir / provider, live=args.live, allow_paid=args.allow_paid)
            except Exception as exc:
                summary["profiles"][provider] = {"status": "incomplete", "error_type": type(exc).__name__}
            (run_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    except Exception as exc:
        summary["profiles"]["setup"] = {"status": "incomplete", "error_type": type(exc).__name__}
        (run_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    finally:
        if app is not None:
            app.close()
        if old_opt_in is None:
            os.environ.pop("PSYCHE_EVAL_LIVE", None)
        else:
            os.environ["PSYCHE_EVAL_LIVE"] = old_opt_in
    print("M5 summary:", run_dir / "summary.json")
    return 0 if summary["profiles"] and all(value["status"] == "smoke_completed" for value in summary["profiles"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
