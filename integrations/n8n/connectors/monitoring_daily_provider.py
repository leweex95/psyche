"""One bounded synthetic probe per provider per UTC day. No retries or content logs."""
from __future__ import annotations

import argparse
import contextlib
from datetime import datetime, timezone
import logging
from math import ceil
import os
from pathlib import Path
import re
import sys
import time

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from integrations.n8n.connectors import provider_benchmark as benchmark
from integrations.n8n.connectors import monitoring_live_safety as safety
from integrations.n8n.connectors.monitoring_browser_lease import claim_browser, browser_gate, bind_session

REPORTS = ROOT / "evals/results/n8n-provider-daily"


class _SkipProbe(Exception):
    pass


def authorize(*, unattended=False):
    benchmark.require(os.environ.get("PSYCHE_N8N_DAILY_PROVIDER_PROBE") == "1", "daily_probe_opt_in_required")
    if unattended:
        benchmark.require(os.environ.get("PSYCHE_N8N_DAILY_PROVIDER_UNATTENDED") == "1",
                          "daily_probe_unattended_opt_in_required")
    from psyche.restricted_beta import restricted
    benchmark.require(not restricted(), "restricted_beta_paid_denied")


@contextlib.contextmanager
def probe_permissions():
    # Scope the provider opt-ins to this dedicated probe process. The n8n host
    # retains its normal restrictions on full evaluations.
    keys = ("PSYCHE_N8N_LIVE", "PSYCHE_N8N_TEXTGENHUB", "PSYCHE_N8N_TEXTGENHUB_UNATTENDED")
    previous = {key: os.environ.get(key) for key in keys}
    try:
        for key in keys:
            os.environ[key] = "1"
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def directory():
    benchmark.require(not REPORTS.is_symlink() and REPORTS.resolve().is_relative_to(ROOT.resolve()), "invalid_report_root")
    REPORTS.mkdir(parents=True, exist_ok=True)
    return REPORTS


def claim_day(file, report):
    """Allow one explicitly authorized recheck while preserving the original report."""
    import json
    marker = file.with_name(file.stem + ".recheck.json")
    used = file.with_name(file.stem + ".recheck-used.json")
    if not file.exists():
        with file.open("x", encoding="utf-8") as handle:
            json.dump(report, handle)
            handle.flush()
            os.fsync(handle.fileno())
        return
    if not marker.is_file() or marker.is_symlink() or used.exists():
        raise FileExistsError("daily_already_recorded")
    prior = benchmark.read_json(file)
    approval = benchmark.read_json(marker)
    benchmark.require(approval == {"day": report["day"], "prior_execution_id": prior["execution_id"],
                                   "authorized_recheck": True}
                      and prior["execution_id"] != report["execution_id"], "invalid_daily_recheck")
    # Exclusive creation consumes the authorization before any provider call.
    with used.open("x", encoding="utf-8") as handle:
        json.dump({**approval, "new_execution_id": report["execution_id"], "prior_report": prior}, handle)
        handle.flush()
        os.fsync(handle.fileno())
    benchmark.atomic_json(file, report, durable=True)


def run(execution_id, *, unattended=False, scope="full"):
    benchmark.require(re.fullmatch(r"[0-9]{1,20}", execution_id) is not None, "invalid_execution_id")
    benchmark.require(scope in {"reduced", "full"} and (not unattended or scope == "full"), "invalid_daily_scope")
    authorize(unattended=unattended)
    with probe_permissions():
        return _run(execution_id, unattended=unattended, scope=scope)


def _run(execution_id, *, unattended, scope="full"):
    now = datetime.now(timezone.utc)
    day = now.date().isoformat()
    root = directory()
    file = root / (day + ".json")
    benchmark.require(not file.is_symlink(), "invalid_report_path")
    report = {"schema_version": 1, "day": day, "execution_id": execution_id,
              "started_ms": int(now.timestamp() * 1000), "providers": [
                  {"provider": p, "status": "unobserved", "latency_ms": None} for p in ("deepseek", "textgenhub.chatgpt")]}
    claim_day(file, report)
    deep, browser = report["providers"]
    for row in (deep, browser):
        row.update(failure_class=None, input_tokens=None, output_tokens=None,
                   estimated_cost_usd=None, actual_cost_usd=None, retry_count=None)
    # Alternate the single reduced probe by UTC day. The daily claim still
    # prevents a second run, including a later full run on the same day.
    selected = None if scope == "full" else now.toordinal() % 2
    report["verification_scope"] = scope
    try:
        if selected == 1:
            raise _SkipProbe
        from integrations.n8n.connectors import daily_deepseek_status
        deep.update(daily_deepseek_status.run(ROOT))
    except _SkipProbe:
        pass
    except Exception as exc:
        # Only fixed, content-free reason codes may enter the daily report.
        known = {"deepseek_key_unavailable", "deepseek_http_error", "deepseek_response_too_large",
                 "cloud_processing_disabled"}
        reason = str(exc) if isinstance(exc, ValueError) and str(exc) in known else "probe_unavailable"
        deep.update(status="blocked", failure_class=reason)
    benchmark.atomic_json(file, report, durable=True)
    browser_started = None
    try:
        if selected == 0:
            raise _SkipProbe
        authorize(unattended=unattended)
        from psyche.restricted_beta import deny_external
        deny_external()
        settings = safety.config_for_browser()
        from textgenhub.webui import chatgpt
        run_id = f"n8n-daily-provider-{execution_id}-{int(time.time() * 1000)}"
        claim = safety.claim_path()
        claim.parent.mkdir(parents=True, exist_ok=True)
        selection = claim_browser(claim, root / run_id, run_id)
        index, _port = selection
        settings.session = index
        (root / run_id).mkdir()
        bind_session(root / run_id, selection)
        with browser_gate(claim):
            benchmark.require(benchmark.read_json(claim) == {"run_id": run_id}, "browser_lease_mismatch")
            browser["retry_count"] = 0  # max_trials=1 below
            browser_started = time.perf_counter()
            prompt = "Reply exactly OK."
            reply = chatgpt.ask(prompt, delete_chat=True,
                                timeout=90, session=settings.session, typing_speed=settings.typing_speed, max_trials=1)
            elapsed = round((time.perf_counter() - browser_started) * 1000, 3)
            benchmark.require(isinstance(reply, str) and bool(reply.strip()), "browser_response_unavailable")
            browser.update(status="passed" if reply.strip() == "OK" else "failed", latency_ms=elapsed,
                           failure_class=None if reply.strip() == "OK" else "unexpected_synthetic_answer",
                           input_tokens=ceil(len(prompt.encode("utf-8")) / 3),
                           output_tokens=ceil(len(reply.encode("utf-8")) / 3),
                           token_source="estimated", retry_count=0)
            claim.unlink()
    except _SkipProbe:
        pass
    except Exception as exc:
        # A claimed browser lease remains for review after an uncertain call.
        if browser_started is not None:
            from psyche.llm.errors import browser_failure_evidence
            evidence = browser_failure_evidence(exc)
            browser.update(status="indeterminate", latency_ms=round((time.perf_counter() - browser_started) * 1000, 3),
                           failure_class="browser_" + evidence["failure_class"])
        else:
            known = {"textgenhub_session_registry_unavailable", "textgenhub_all_sessions_busy",
                     "evaluation_circuit_open", "browser_lease_mismatch", "browser_lease_wait_timeout",
                     "cloud_processing_disabled"}
            reason = str(exc) if isinstance(exc, ValueError) and str(exc) in known else "probe_unavailable"
            browser.update(status="blocked", failure_class=reason)
    benchmark.atomic_json(file, report, durable=True)
    report["execution_status"] = "completed"
    evaluated = report["providers"] if selected is None else [report["providers"][selected]]
    report["decision"] = "pass" if all(p["status"] == "passed" for p in evaluated) else "attention_required"
    benchmark.atomic_json(file, report, durable=True)
    return report


def validate_metrics(row):
    benchmark.require(row.get("token_source") in (None, "estimated"), "invalid_token_source")
    failure = row.get("failure_class")
    benchmark.require(failure is None or isinstance(failure, str) and re.fullmatch(r"[a-z_]{1,80}", failure),
                      "invalid_failure_class")
    for key in ("input_tokens", "output_tokens", "retry_count"):
        value = row.get(key)
        benchmark.require(value is None or type(value) is int and 0 <= value <= 1000000000, "invalid_usage")
    for key in ("estimated_cost_usd", "actual_cost_usd"):
        value = row.get(key)
        benchmark.require(value is None or type(value) in (float, int) and 0 <= value <= 1000000, "invalid_cost")


def clean_report(value, execution_id):
    benchmark.require(re.fullmatch(r"[0-9]{1,20}", execution_id) is not None
                      and isinstance(value, dict)
                      and set(value) in ({"schema_version", "day", "execution_id", "started_ms", "providers",
                                         "execution_status", "decision"},
                                        {"schema_version", "day", "execution_id", "started_ms", "providers",
                                         "execution_status", "decision", "verification_scope"})
                      and value.get("verification_scope", "full") in {"reduced", "full"}
                      and value["schema_version"] == 1 and value["execution_id"] == execution_id
                      and type(value["started_ms"]) is int and value["started_ms"] > 0
                      and value["execution_status"] == "completed", "invalid_daily_provider_report")
    day = datetime.fromtimestamp(value["started_ms"] / 1000, timezone.utc).date().isoformat()
    benchmark.require(value["day"] == day, "invalid_daily_provider_day")
    rows = value["providers"]
    benchmark.require(isinstance(rows, list) and len(rows) == 2, "invalid_daily_providers")
    for row, provider in zip(rows, ("deepseek", "textgenhub.chatgpt")):
        extra = {"failure_class", "input_tokens", "output_tokens", "estimated_cost_usd", "actual_cost_usd", "retry_count"}
        benchmark.require(isinstance(row, dict) and set(row) in ({"provider", "status", "latency_ms"}, {"provider", "status", "latency_ms"} | extra, {"provider", "status", "latency_ms", "token_source"} | extra)
                          and row["provider"] == provider and row["status"] in
                          {"unobserved", "passed", "failed", "blocked", "unsupported", "executor_error", "indeterminate"}
                          and (row["latency_ms"] is None or type(row["latency_ms"]) in (int, float)
                               and 0 <= row["latency_ms"] <= 3600000), "invalid_daily_provider")
        validate_metrics(row)
    evaluated = rows if value.get("verification_scope", "full") == "full" else [rows[datetime.fromtimestamp(value["started_ms"] / 1000, timezone.utc).toordinal() % 2]]
    if len(evaluated) == 1:
        benchmark.require(rows[1 - rows.index(evaluated[0])]["status"] == "unobserved", "invalid_reduced_daily_provider")
    decision = "pass" if all(row["status"] == "passed" for row in evaluated) else "attention_required"
    benchmark.require(value["decision"] == decision, "invalid_daily_provider_decision")
    return value


def saved_report(value, execution_id):
    clean_report(value, execution_id)
    path = REPORTS / (value["day"] + ".json")
    benchmark.require(not REPORTS.is_symlink() and not path.is_symlink()
                      and path.stat().st_size <= 8192, "invalid_daily_provider_path")
    return clean_report(benchmark.read_json(path), execution_id)


def history():
    if not REPORTS.exists():
        return {"schema_version": 1, "days": []}
    benchmark.require(not REPORTS.is_symlink() and REPORTS.resolve().is_relative_to(ROOT.resolve()), "invalid_report_root")
    days = []
    for file in sorted(REPORTS.glob("????-??-??.json"), reverse=True)[:90]:
        try:
            if file.is_symlink() or file.stat().st_size > 8192:
                continue
            data = benchmark.read_json(file)
            benchmark.require(data.get("schema_version") == 1 and data.get("day") == file.stem
                              and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", file.stem)
                              and re.fullmatch(r"[0-9]{1,20}", data.get("execution_id", "")), "invalid_report")
            rows = data.get("providers")
            benchmark.require(isinstance(rows, list) and len(rows) == 2, "invalid_report")
            safe = []
            for row, provider in zip(rows, ("deepseek", "textgenhub.chatgpt")):
                latency = row.get("latency_ms")
                benchmark.require(row.get("provider") == provider and row.get("status") in
                                  {"unobserved", "passed", "failed", "blocked", "unsupported", "executor_error", "indeterminate"}
                                  and (latency is None or type(latency) in (float, int) and 0 <= latency <= 3600000), "invalid_report")
                validate_metrics(row)
                metrics = {k: row[k] for k in ("failure_class", "input_tokens", "output_tokens", "token_source",
                           "estimated_cost_usd", "actual_cost_usd", "retry_count") if k in row}
                safe.append({"provider": provider, "status": row["status"], "latency_ms": latency, **metrics})
            started = data.get("started_ms")
            if started is not None:
                benchmark.require(type(started) is int and 0 < started <= 253402300799999 and
                                  datetime.fromtimestamp(started / 1000, timezone.utc).date().isoformat() == file.stem,
                                  "invalid_report_timestamp")
            days.append({"day": file.stem, "started_ms": started, "execution_id": data["execution_id"], "providers": safe})
        except (ValueError, OSError, TypeError, AttributeError):
            continue
    return {"schema_version": 1, "days": days}


def main():
    import json
    parser = argparse.ArgumentParser()
    parser.add_argument("--execution-id", required=True)
    parser.add_argument("--unattended", action="store_true")
    parser.add_argument("--scope", choices=("reduced", "full"), default="full")
    args = parser.parse_args()
    try:
        logging.disable(logging.CRITICAL)
        with open(os.devnull, "w", encoding="utf-8") as sink, contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            report = run(args.execution_id, unattended=args.unattended, scope=args.scope)
        print(json.dumps(report, allow_nan=False))
    except Exception:
        print('{"error":"daily_provider_probe_unavailable_or_already_recorded"}')
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
