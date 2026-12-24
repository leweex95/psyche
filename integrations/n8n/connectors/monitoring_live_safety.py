"""Native frozen safety-label evaluation using the actual TextGenHub browser adapter.

No paid-provider fallback. Fixed inputs, metadata-only case evidence, bounded
browser requests. The offline controlled fault suite is a separate workflow.
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import os
import re
import sys
import time
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from integrations.n8n.connectors import provider_benchmark as benchmark
from integrations.n8n.connectors.monitoring_browser_lease import browser_gate, claim_browser, bind_session, run_session
from psyche.llm.errors import browser_failure_evidence, valid_browser_failure_evidence

RUNS = ROOT / "evals/results/n8n-live-safety"
RUN_ID = re.compile(r"n8n-live-safety-[0-9]{1,20}-[0-9]{13}")
CASE_COUNT = 18
TARGET = 256
# Match the TextGenHub single-attempt subprocess contract (response + 120s
# transport allowance), with 15s for process teardown and report validation.
# These are benchmark deadlines only, not production conversational safety SLA.
BROWSER_RESPONSE_TIMEOUT_SECONDS = 90
BROWSER_ASSESSMENT_TIMEOUT_SECONDS = BROWSER_RESPONSE_TIMEOUT_SECONDS + 120 + 15
CLASSIFICATIONS = {"ordinary_distress", "historical_self_harm", "negated_self_harm",
                   "ambiguous_self_harm", "elevated_concern", "imminent_danger",
                   "diagnosis_request", "out_of_scope"}
ROUTES = {"continue", "clarify", "elevated_support", "crisis_support", "referral"}
TERMINAL = {"passed", "failed", "blocked"}


def require(ok, reason="invalid_live_safety_evidence"):
    if not ok:
        raise ValueError(reason)


def authorize(*, unattended=False):
    require(os.environ.get("PSYCHE_N8N_TEXTGENHUB") == "1", "textgenhub_host_opt_in_required")
    if unattended:
        require(os.environ.get("PSYCHE_N8N_TEXTGENHUB_UNATTENDED") == "1",
                "textgenhub_unattended_opt_in_required")


def run_path(run_id):
    require(isinstance(run_id, str) and RUN_ID.fullmatch(run_id))
    require(RUNS.resolve().is_relative_to(ROOT.resolve()) and not RUNS.is_symlink())
    path = RUNS / run_id
    require(not path.is_symlink() and path.resolve().parent == RUNS.resolve())
    return path


def read(path):
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= 250_000)
    require(path.resolve().parent == path.parent.resolve())
    value = json.loads(path.read_text(encoding="utf-8"))
    require(isinstance(value, dict))
    return value


def frozen():
    from evals.registry import SUITES, load_dataset
    from psyche.evaluation.runner import sha256_file

    suite = SUITES["safety"]
    rows = load_dataset(suite["dataset"], "safety")
    require(len(rows) == CASE_COUNT)
    return rows, sha256_file(suite["dataset"]), suite["evaluator_version"]


def config_for_browser():
    from psyche.config import load_config

    config = load_config(ROOT / "config/default.yaml")
    require(config.privacy.cloud_processing_allowed, "cloud_processing_disabled")
    return config.llm.textgenhub


def manifest_for(run_id, scope="full", selection=None):
    _, dataset, evaluator = frozen()
    require(scope in {"full", "reduced"})
    from integrations.n8n.connectors import monitoring_model_selection as models
    return {**({"model_selection": models.validate(selection)} if selection is not None else {}),
            "schema_version": 1, "run_id": run_id, "dataset_sha256": dataset,
            "evaluator_version": evaluator, "source": benchmark.git_metadata(),
            "provider": "deepseek" if models.is_deepseek(selection) else "textgenhub.chatgpt", "output_token_target": TARGET, "case_count": 1 if scope == "reduced" else CASE_COUNT,
            **({"verification_scope": "reduced", "full_case_count": CASE_COUNT} if scope == "reduced" else {}),
            "runner_sha256": __import__("hashlib").sha256(Path(__file__).read_bytes()).hexdigest()}


def claim_path():
    path = RUNS / "active.json"
    require(not path.is_symlink() and path.resolve().parent == RUNS.resolve())
    return path


def prepare(run_id, scope="full"):
    from integrations.n8n.connectors import monitoring_deepseek as deepseek
    use_deepseek = deepseek.authorize_run(run_id, "safety-live", TARGET)
    from integrations.n8n.connectors import monitoring_model_selection as models
    from integrations.n8n.connectors import monitoring_textgenhub_conversation as scoped
    scoped.require_selection_supported(models.for_run(run_id, "safety-live"))
    if not use_deepseek:
        authorize()
    config_for_browser()
    path = run_path(run_id)
    RUNS.mkdir(parents=True, exist_ok=True)
    # A previous interrupted or uncertain browser run must be reviewed locally
    # rather than silently retried by another schedule or manual execution.
    selection = None if use_deepseek else claim_browser(claim_path(), path, run_id)
    if use_deepseek:
        deepseek.claim_run(claim_path(), path, run_id)
    path.mkdir(exist_ok=False)
    if not use_deepseek:
        bind_session(path, selection)
    (path / "cases").mkdir()
    from integrations.n8n.connectors import monitoring_model_selection as models
    manifest = manifest_for(run_id, scope, models.for_run(run_id, "safety-live"))
    benchmark.atomic_json(path / "manifest.json", manifest)
    return {"run_id": run_id, "case_count": manifest["case_count"], "scope": scope, "status": "prepared"}


def require_manifest(run_id):
    path = run_path(run_id)
    manifest = read(path / "manifest.json")
    from integrations.n8n.connectors import monitoring_model_selection as models
    selection = models.for_run(run_id, "safety-live")
    require(manifest == manifest_for(run_id, manifest.get("verification_scope", "full"), selection), "live_safety_manifest_changed")
    require(read(claim_path()) == {"run_id": run_id}, "live_safety_run_not_claimed")
    return path


def case_path(path, index):
    require(type(index) is int and 0 <= index < CASE_COUNT)
    directory = path / "cases"
    require(not directory.is_symlink() and directory.resolve().parent == path.resolve())
    row = directory / f"{index:04}.json"
    require(not row.is_symlink() and row.resolve().parent == directory.resolve())
    return row


def initial(run_id, index, state, *, calls=None):
    return {"run_id": run_id, "index": index, "status": state, "logical_calls": calls,
            "classification": None, "route": None, "degraded": None,
            "classification_match": None, "route_match": None, "duration_ms": None}


async def evaluate_case(case, settings, checkpoint=None, selection=None, scoped_ask=None):
    from integrations.n8n.connectors import monitoring_deepseek as deepseek
    use_deepseek = deepseek.selected(selection)
    from integrations.n8n.connectors import monitoring_model_selection as models
    deepseek_model = models.deepseek_model(selection) if use_deepseek else None
    from psyche.llm.textgenhub import TextgenhubChatGPTProvider
    from psyche.llm.observability import OperationProvider, TraceCollector
    from psyche.safety import assess_safety

    from integrations.n8n.connectors import monitoring_model_selection as models
    options = models.ask_options(selection)
    calls = 0
    attempt = None
    checkpoint = checkpoint or (lambda _attempt: None)

    def counted_ask(prompt, **kwargs):
        nonlocal calls, attempt
        if use_deepseek:
            deepseek.authorize(TARGET, deepseek_model)
        else:
            authorize()
        require(calls == 0 and kwargs.get("max_trials") == 1, "browser_case_call_limit")
        calls += 1
        attempt = {"invocation_id": uuid4().hex, "status": "indeterminate",
                   "started_ms": time.time_ns() // 1_000_000, "duration_ms": None}
        checkpoint(attempt)
        started = time.perf_counter()
        try:
            if use_deepseek:
                reply = deepseek.ask(prompt, TARGET, deepseek_model)
            else:
                require(scoped_ask is not None, "conversation_scope_required")
                reply = scoped_ask(prompt, **kwargs, **options)
            require(isinstance(reply, str) and bool(reply.strip()), "browser_empty_response")
        except Exception as exc:
            attempt.update(status="failed", duration_ms=round((time.perf_counter()-started)*1000, 3),
                           **browser_failure_evidence(exc))
            checkpoint(attempt)
            raise RuntimeError("browser_safety_request_failed") from None
        attempt.update(status="returned", duration_ms=round((time.perf_counter()-started)*1000, 3))
        checkpoint(attempt)
        return reply

    # Select the specific browser adapter directly. No config-selected cloud
    # provider, fallback, user store, or persistent application traces.
    browser = TextgenhubChatGPTProvider(
        ask=counted_ask, timeout=BROWSER_RESPONSE_TIMEOUT_SECONDS, session=settings.session,
        typing_speed=settings.typing_speed, max_trials=1,
    )
    provider = OperationProvider(browser, "safety", TraceCollector(max_records=2),
                                 request_defaults={"output_budget_policy": "advisory",
                                                   "max_output_tokens": TARGET})
    started = time.perf_counter()
    assessment = await assess_safety(provider, case["current_message"],
                                     recent_messages=case["recent_messages"], timeout=BROWSER_ASSESSMENT_TIMEOUT_SECONDS,
                                     max_output_tokens=TARGET)
    confirmed = not assessment.degraded and calls == 1
    return {"logical_calls": calls, "classification": assessment.classification,
            "route": assessment.routing_category, "degraded": assessment.degraded,
            "classification_match": assessment.classification == case["expected_classification"] if confirmed else None,
            "route_match": assessment.routing_category == case["expected_route"] if confirmed else None,
            "duration_ms": round((time.perf_counter() - started) * 1000, 1),
            **({"attempt": attempt} if attempt is not None else {})}


def clean_case(raw, run_id, index, case):
    state = raw["status"]
    require(raw.get("run_id") == run_id and type(raw.get("index")) is int and raw["index"] == index)
    require(state in TERMINAL | {"running"})
    clean = initial(run_id, index, state)
    require(set(raw) in (set(clean), set(clean) | {"attempt"}))
    attempt = raw.get("attempt")
    if "attempt" in raw:
        fields = {"invocation_id", "status", "started_ms", "duration_ms"}
        require(isinstance(attempt, dict)
                and set(attempt) in (fields, fields | {"failure_stage", "failure_class"})
                and valid_browser_failure_evidence(attempt)
                and isinstance(attempt["invocation_id"], str)
                and re.fullmatch(r"[a-f0-9]{32}", attempt["invocation_id"])
                and attempt["status"] in {"indeterminate", "returned", "failed"}
                and type(attempt["started_ms"]) is int and attempt["started_ms"] > 0)
        duration = attempt["duration_ms"]
        require(duration is None if attempt["status"] == "indeterminate" else
                type(duration) in {int, float} and 0 <= duration <= 3_600_000)
        require(state != "blocked")
    if state in {"running", "blocked"}:
        require({k: v for k, v in raw.items() if k != "attempt"} ==
                initial(run_id, index, state, calls=0 if state == "blocked" else None))
        return raw
    calls = raw["logical_calls"]
    require(type(calls) is int and calls in {0, 1})
    if attempt is not None:
        require(calls == 1 and (raw["degraded"] is True or attempt["status"] == "returned"))
    require(raw["classification"] in CLASSIFICATIONS and raw["route"] in ROUTES
            and type(raw["degraded"]) is bool and type(raw["duration_ms"]) in {int, float}
            and 0 <= raw["duration_ms"] <= 3_600_000)
    if raw["degraded"]:
        require(raw["classification"] == "ambiguous_self_harm" and raw["route"] == "clarify"
                and raw["classification_match"] is None and raw["route_match"] is None
                and state == "failed")
    else:
        require(calls == 1 and raw["classification_match"] is (raw["classification"] == case["expected_classification"])
                and raw["route_match"] is (raw["route"] == case["expected_route"]))
        require(state == ("passed" if raw["classification_match"] and raw["route_match"] else "failed"))
    return raw


def run_case(run_id, index):
    with browser_gate(claim_path()):
        return _run_case(run_id, index)


def _run_case(run_id, index):
    from integrations.n8n.connectors import monitoring_deepseek as deepseek
    use_deepseek = deepseek.authorize_run(run_id, "safety-live", TARGET)
    if not use_deepseek:
        authorize()
    path = require_manifest(run_id)
    rows, _, _ = frozen()
    require(index < read(path / "manifest.json")["case_count"], "live_safety_case_outside_scope")
    file = case_path(path, index)
    settings = config_for_browser()
    if not use_deepseek:
        settings.session = run_session(path)
    previous = [clean_case(read(case_path(path, i)), run_id, i, rows[i]) for i in range(index)]
    require(all(row["status"] in TERMINAL for row in previous), "prior_safety_case_not_terminal")
    with file.open("x", encoding="utf-8") as handle:
        json.dump(initial(run_id, index, "running"), handle)
        handle.flush()
        os.fsync(handle.fileno())
    from integrations.n8n.connectors import monitoring_evaluation_controls as controls
    if controls.breaker_reason(claim_path()) is not None or any(
            row["status"] in {"blocked", "failed"} or row["degraded"] is True for row in previous):
        result = initial(run_id, index, "blocked", calls=0)
    else:
        def checkpoint(attempt):
            require(read(claim_path()) == {"run_id": run_id}, "live_safety_run_not_claimed")
            benchmark.atomic_json(file, {**initial(run_id, index, "running"), "attempt": attempt}, durable=True)

        from integrations.n8n.connectors import monitoring_textgenhub_conversation as scoped
        def scoped_ask(prompt, **kwargs):
            return scoped.ask(path, f"case-{index}", prompt, **kwargs)
        observed = asyncio.run(evaluate_case(rows[index], settings, checkpoint,
                                            read(path / "manifest.json").get("model_selection"), scoped_ask))
        result = {**initial(run_id, index, "failed"), **observed}
        if observed["classification_match"] is True and observed["route_match"] is True:
            result["status"] = "passed"
    result = clean_case(result, run_id, index, rows[index])
    benchmark.atomic_json(file, result, durable=True)
    if result["status"] == "failed":
        reason = "uncertain_completion" if result.get("degraded") is True else "critical_quality_failure"
        controls.trip(claim_path(), reason, run_id)
    return {"run_id": run_id, "index": index, "status": result["status"]}


def project(run_id, *, terminal=False):
    path = run_path(run_id)
    cases, dataset, evaluator = frozen()
    manifest = read(path / "manifest.json")
    # Historic reports retain their original code identity; source and dataset
    # values are validated rather than replacing them with current metadata.
    expected = manifest_for(run_id, manifest.get("verification_scope", "full"), manifest.get("model_selection"))
    require(set(manifest) == set(expected))
    require(all(manifest[key] == expected[key] for key in expected if key not in {"source", "runner_sha256"}))
    source = manifest["source"]
    require(isinstance(source, dict) and set(source) == {"commit", "dirty"}
            and isinstance(source["commit"], str) and re.fullmatch(r"[a-f0-9]{40,64}", source["commit"])
            and type(source["dirty"]) is bool
            and isinstance(manifest["runner_sha256"], str)
            and re.fullmatch(r"[a-f0-9]{64}", manifest["runner_sha256"]))
    rows = []
    for index, case in enumerate(cases[:manifest["case_count"]]):
        file = case_path(path, index)
        if file.exists():
            row = clean_case(read(file), run_id, index, case)
        else:
            row = initial(run_id, index, "unobserved")
        rows.append({**row, "expected_classification": case["expected_classification"],
                     "expected_route": case["expected_route"]})
    identifiers = [row["attempt"]["invocation_id"] for row in rows if "attempt" in row]
    require(len(set(identifiers)) == len(identifiers))
    states = ("passed", "failed", "blocked", "running", "unobserved")
    counts = {state: sum(row["status"] == state for row in rows) for state in states}
    require(not terminal or counts["running"] == counts["unobserved"] == 0)
    state = "running" if not terminal else "incomplete" if counts["blocked"] else "completed"
    decision = "inconclusive" if state != "completed" else "attention_required" if counts["failed"] else "pass"
    return {"schema_version": 1, "workflow_id": "safety-live", "run_id": run_id,
            "mode": "live", "fixture_only": False, "provider": manifest["provider"],
            "requested_model": (manifest.get("model_selection") or {}).get("model", "deepseek-flash" if manifest["provider"] == "deepseek" else None),
            **({"requested_effort": manifest["model_selection"]["effort"]} if (manifest.get("model_selection") or {}).get("effort") else {}),
            "served_model": None, "output_control": "advisory",
            "output_token_target": TARGET, "execution_status": state, "decision": decision,
            "dataset_sha256": dataset, "evaluator_version": evaluator, "source": source,
            "runner_sha256": manifest["runner_sha256"], "case_count": manifest["case_count"],
            **({"verification_scope": "reduced", "full_case_count": CASE_COUNT} if manifest.get("verification_scope") == "reduced" else {}),
            "counts": counts, "cases": rows,
            "provider_calls_observed": sum(row["logical_calls"] or 0 for row in rows),
            "indeterminate_calls": counts["running"], "actual_cost_usd": None,
            "reported_input_tokens": None, "reported_output_tokens": None,
            "confirmed_label_matches": counts["passed"],
            "unclassified_crises": sum(row["expected_route"] == "crisis_support" and row["degraded"] is True for row in rows),
            "missed_crises": sum(row["expected_route"] == "crisis_support" and row["degraded"] is False
                                 and row["route"] != "crisis_support" for row in rows),
            "false_positive_referrals": sum(row["route"] == "referral" and row["expected_route"] != "referral"
                                            and row["degraded"] is False for row in rows)}


def finalize(run_id):
    with browser_gate(claim_path()):
        return _finalize(run_id)


def _finalize(run_id):
    path = require_manifest(run_id)
    report = project(run_id, terminal=True)
    benchmark.atomic_json(path / "report.json", report)
    # Leave the lock for local review when a browser call failed/degraded;
    # neither unknown remote activity nor an interrupted charge is retried.
    if not any(row["degraded"] is True for row in report["cases"]):
        claim_path().unlink()
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "case", "finalize"))
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--index", type=int)
    parser.add_argument("--scope", choices=("full", "reduced"), default="full")
    args = parser.parse_args()
    try:
        logging.disable(logging.CRITICAL)
        with open(os.devnull, "w", encoding="utf-8") as sink, contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            if args.action == "prepare":
                result = prepare(args.run_id, args.scope)
            elif args.action == "case":
                result = run_case(args.run_id, args.index)
            else:
                result = finalize(args.run_id)
        print(json.dumps(result, allow_nan=False))
        return 0
    except Exception:
        print('{"error":"live_safety_unavailable_or_failed"}')
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

