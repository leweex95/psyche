"""Synthetic-only n8n benchmark adapter for Psyche; no database or conversation access."""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import hashlib
import inspect
import json
import logging
import math
import os
import re
import subprocess
import time
from collections import Counter
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
PROBE_VERSION = "n8n-provider-synthetic-v1"
TRIAGE_SUITE = "support-triage-v1"
PROBES = ("generation", "streaming", "structured")
PROVIDERS = {"deepseek", "openai", "vio", "textgenhub.chatgpt"}
SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}\Z")
SAFE_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}\Z")
MAX_JOBS = 120
MAX_TOTAL_OUTPUT = 30_720
ROOT = Path(__file__).resolve().parents[3]
RUNS = ROOT / "evals" / "results" / "n8n-provider"


class Blocked(ValueError):
    """Only fixed safe reason codes are supplied to this error."""


def require(condition: bool, code: str) -> None:
    if not condition:
        raise Blocked(code)


def bounded_int(value: Any, minimum: int, maximum: int, code: str) -> int:
    require(type(value) is int and minimum <= value <= maximum, code)
    return value


def valid_id(value: Any) -> bool:
    return isinstance(value, str) and SAFE_ID.fullmatch(value) is not None and value not in {".", ".."}


def run_path(run_id: str) -> Path:
    require(valid_id(run_id) and run_id.startswith("n8n-"), "invalid_run_id")
    path = RUNS / run_id
    require(path.resolve().parent == RUNS.resolve(), "invalid_run_path")
    require(RUNS.resolve().is_relative_to(ROOT.resolve()), "invalid_artifact_root")
    return path


def read_json(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    require(isinstance(data, dict), "invalid_artifact")
    return data


def atomic_json(path: Path, data: dict, *, durable=False) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    with temp.open("w", encoding="utf-8", newline="\n") as file:
        json.dump(data, file, indent=2, allow_nan=False)
        file.write("\n")
        if durable:
            file.flush()
            os.fsync(file.fileno())
    os.replace(temp, path)


def git_metadata() -> dict:
    try:
        def git(*args: str) -> str:
            return subprocess.check_output(["git", *args], cwd=ROOT, stderr=subprocess.DEVNULL, timeout=10).decode("utf-8", errors="replace").strip()
        sha = git("rev-parse", "HEAD")
        return {"commit": sha if re.fullmatch(r"[0-9a-f]{40,64}", sha) else None,
                "dirty": bool(git("status", "--porcelain", "--untracked-files=no"))}
    except (OSError, subprocess.SubprocessError):
        return {"commit": None, "dirty": None}


def normalize_plan(raw: dict) -> dict:
    allowed = {"run_id", "mode", "profiles", "probes", "repetitions", "max_logical_probes", "max_output_tokens", "timeout_seconds", "baseline_run_id", "minimum_success_rate", "max_p95_increase_percent"}
    require(isinstance(raw, dict) and set(raw) in (allowed, allowed | {"suite"}, allowed | {"suite", "minimum_quality"}), "invalid_plan_fields")
    require("suite" not in raw or raw["suite"] == TRIAGE_SUITE, "invalid_suite")
    require("minimum_quality" not in raw or "suite" in raw and type(raw["minimum_quality"]) in (int, float)
            and math.isfinite(raw["minimum_quality"]) and 0 <= raw["minimum_quality"] <= 1, "invalid_quality_threshold")
    run_path(raw["run_id"])
    mode = raw["mode"]
    require(mode in ("fixture", "live"), "invalid_mode")
    profiles = raw["profiles"]
    require(isinstance(profiles, list) and 1 <= len(profiles) <= 8, "invalid_profile_count")
    ids = set()
    for profile in profiles:
        require(isinstance(profile, dict) and set(profile) == {"id", "provider", "model", "thinking"}, "invalid_profile_fields")
        require(valid_id(profile["id"]) and profile["id"] not in ids, "invalid_profile_id")
        ids.add(profile["id"])
        provider, model, thinking = profile["provider"], profile["model"], profile["thinking"]
        require(type(thinking) is bool, "invalid_thinking")
        if mode == "fixture":
            require(provider == "fixture" and model in ("fixture-ok", "fixture-mixed") and not thinking, "invalid_fixture_profile")
        else:
            require(isinstance(provider, str) and provider in PROVIDERS, "provider_not_allowlisted")
            if provider in {"vio", "textgenhub.chatgpt"}:
                require(model is None, "configured_model_required")
            else:
                require(isinstance(model, str) and SAFE_MODEL.fullmatch(model) is not None and not model.startswith("REPLACE_"), "invalid_model")
            require(not thinking or provider == "deepseek", "thinking_not_supported")
    probes = raw["probes"]
    require(isinstance(probes, list) and 1 <= len(probes) <= len(PROBES) and all(p in PROBES for p in probes) and len(set(probes)) == len(probes), "invalid_probes")
    repetitions = bounded_int(raw["repetitions"], 1, 40, "invalid_repetitions")
    budget = bounded_int(raw["max_logical_probes"], 1, MAX_JOBS, "invalid_request_budget")
    output = bounded_int(raw["max_output_tokens"], 1, 256, "invalid_output_budget")
    bounded_int(raw["timeout_seconds"], 1, 120, "invalid_timeout")
    total = len(profiles) * len(probes) * repetitions
    require(total <= budget and total * output <= MAX_TOTAL_OUTPUT, "matrix_exceeds_budget")
    baseline = raw["baseline_run_id"]
    if baseline is not None:
        run_path(baseline)
        require(baseline != raw["run_id"], "baseline_is_current_run")
    for name, lo, hi in (("minimum_success_rate", 0, 1), ("max_p95_increase_percent", 0, 1000)):
        value = raw[name]
        require(type(value) in (int, float) and math.isfinite(value) and lo <= value <= hi, "invalid_threshold")
    return raw


def jobs_for(plan: dict) -> list[dict]:
    jobs = []
    for profile in plan["profiles"]:
        for probe in plan["probes"]:
            for rep in range(1, plan["repetitions"] + 1):
                jobs.append({"index": len(jobs), "profile": profile, "probe": probe, "repetition": rep})
    return jobs


def contract(plan: dict) -> dict:
    # No comparison across different workload shapes or execution modes.
    return {"probe_version": PROBE_VERSION, **{key: plan[key] for key in (
        "mode", "profiles", "probes", "repetitions", "timeout_seconds", "max_output_tokens"
    )}, **({"suite": plan["suite"]} if "suite" in plan else {})}


def authorize_live() -> None:
    from psyche.restricted_beta import restricted
    require(not restricted(), "restricted_beta_paid_denied")
    require(os.environ.get("PSYCHE_N8N_LIVE") == "1", "live_environment_not_authorized")


def runner_hash() -> str:
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def authorize_fixture():
    require(os.environ.get("PSYCHE_N8N_CI_FIXTURES") == "1", "fixture_execution_test_only")


def prepare(plan_hex: str) -> dict:
    require(len(plan_hex) <= 6000 and len(plan_hex) % 2 == 0 and re.fullmatch(r"[0-9a-f]+", plan_hex) is not None, "invalid_plan_encoding")
    plan = normalize_plan(json.loads(bytes.fromhex(plan_hex).decode("utf-8")))
    if plan["mode"] == "live":
        authorize_live()
    else:
        authorize_fixture()
    if plan["baseline_run_id"] is not None:
        baseline = read_json(run_path(plan["baseline_run_id"]) / "report.json")
        require(baseline.get("contract") == contract(plan) and baseline.get("runner_sha256") == runner_hash(), "baseline_contract_mismatch")
        require(baseline.get("execution_status") == "completed", "baseline_incomplete")
    path = run_path(plan["run_id"])
    path.mkdir(parents=True, exist_ok=False)
    (path / "probes").mkdir()
    manifest = {"schema_version": SCHEMA_VERSION, "contract": contract(plan), "plan": plan,
                "source": git_metadata(), "runner_sha256": runner_hash()}
    if plan["mode"] == "live":
        from integrations.n8n.connectors import monitoring_finops
        from integrations.n8n.connectors import monitoring_budget
        from psyche.llm.shared_admission import AdmissionDenied, reserve_native_transport
        try:
            reserve_native_transport(plan)
        except AdmissionDenied:
            raise Blocked("shared_authority_denied") from None
        manifest["pricing_snapshot"] = monitoring_finops.snapshot(ROOT)
        manifest["budget_reservation"] = monitoring_budget.reserve(plan, manifest["pricing_snapshot"])
    atomic_json(path / "manifest.json", manifest)
    return {"status": "prepared", "run_id": plan["run_id"], "mode": plan["mode"],
            "planned_probes": len(jobs_for(plan)), "max_logical_probes": plan["max_logical_probes"],
            "max_output_tokens_across_probes": len(jobs_for(plan)) * plan["max_output_tokens"]}


def result_record(plan: dict, job: dict) -> dict:
    return {"schema_version": SCHEMA_VERSION, "run_id": plan["run_id"], "mode": plan["mode"],
            "index": job["index"], "profile_id": job["profile"]["id"], "provider": job["profile"]["provider"],
            "requested_model": job["profile"]["model"], "thinking": job["profile"]["thinking"],
            "probe": job["probe"], "repetition": job["repetition"], "status": "running",
            "failure_class": None, "latency_ms": None, "ttft_ms": None, "served_model": None,
            "identity": "unknown", "input_tokens": None, "output_tokens": None,
            "cached_input_tokens": None, "uncached_input_tokens": None, "reasoning_output_tokens": None,
            "retry_count": None, "usage_source": "unknown", "logical_calls": 0,
            "streaming_capability": None, "structured_capability": None}


def fixture_probe(job: dict, record: dict) -> None:
    # Deliberately simulated; never invent provider latency, usage or model identity.
    mixed = job["profile"]["model"] == "fixture-mixed"
    if mixed and job["probe"] == "streaming":
        record.update(status="unsupported", failure_class="capability")
    elif mixed and job["probe"] == "structured":
        record.update(status="failed", failure_class="schema_validation")
    else:
        record.update(status="passed")


def safe_model(value: Any) -> str | None:
    if isinstance(value, str) and SAFE_MODEL.fullmatch(value) and not value.lower().startswith(("sk-", "sk_", "bearer", "api-key")):
        return value
    return None


def count(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def usage_from(provider: Any) -> tuple[int | None, int | None]:
    from psyche.llm.base import provider_usage
    usage = provider_usage(provider)
    def get(*names: str) -> int | None:
        for name in names:
            value = usage.get(name) if isinstance(usage, dict) else getattr(usage, name, None)
            if count(value) is not None:
                return value
        return None
    return get("prompt_tokens", "input_tokens"), get("completion_tokens", "output_tokens")


def record_usage_details(record, provider, response=None):
    """Preserve provider-reported subsets only; no inferred cache or reasoning usage."""
    from psyche.llm.base import provider_usage, usage_details, validate_usage_subsets

    totals = (record["input_tokens"], record["output_tokens"])
    if response is None:
        subsets = usage_details(provider_usage(provider), *totals)
    else:
        subsets = validate_usage_subsets(*totals, response.cached_input_tokens,
                                        response.uncached_input_tokens, response.reasoning_output_tokens)
    for key, value in zip(("cached_input_tokens", "uncached_input_tokens", "reasoning_output_tokens"), subsets):
        record[key] = value


def synthetic_prompt(probe, suite=None):
    if suite == TRIAGE_SUITE:
        return {
            "generation": "A customer was charged twice for one invoice. Classify the ticket. Reply with exactly one word: billing, technical, or account.",
            "streaming": "A customer forgot their password. Summarize the next action. Reply with exactly: reset password",
            "structured": 'A customer cannot access their account after a password reset. Return only JSON with category (billing, technical, or account) and priority (low, high). Format example: {"category":"billing","priority":"low"}',
        }[probe]
    return ('Return exactly this JSON object: {"ok": true}' if probe == "structured"
            else "Synthetic reliability test. Reply with exactly OK, without punctuation.")


def validate_probe_wire(plan, record, request):
    """Enforce the complete allowlisted paid request envelope at transport admission.

    A bounded text payload is not a provider-guaranteed billed token bound.
    Monetary admission still uses the model's full context ceiling.
    """
    require(record["provider"] == "deepseek"
            and record["requested_model"] in {"deepseek-flash", "deepseek-v4-pro"}
            and record["thinking"] is False, "paid_wire_provider_denied")
    url = request.url
    require(request.method == "POST" and url.scheme == "https"
            and url.host == "api.deepseek.com" and url.port in (None, 443)
            and not url.userinfo and url.raw_path == b"/chat/completions",
            "paid_wire_endpoint_denied")
    raw = request.content
    require(isinstance(raw, bytes) and 0 < len(raw) <= 4096, "paid_wire_size_denied")

    def unique(pairs):
        value = dict(pairs)
        require(len(value) == len(pairs), "paid_wire_duplicate_field")
        return value

    body = json.loads(raw, object_pairs_hook=unique)
    probe = record["probe"]
    require(probe in PROBES, "paid_wire_probe_denied")
    expected = {"model": record["requested_model"],
                "messages": [{"role": "user", "content": synthetic_prompt(probe, plan.get("suite"))}],
                "temperature": 0, "max_tokens": plan["max_output_tokens"],
                "thinking": {"type": "disabled"}}
    if probe == "streaming":
        expected["stream"] = True
        expected["stream_options"] = {"include_usage": True}
    if probe == "structured":
        expected["response_format"] = {"type": "json_object"}
    require(isinstance(body, dict) and body == expected
            and type(body["max_tokens"]) is int and type(body["temperature"]) in {float, int}
            and (probe != "streaming" or (body["stream"] is True
                 and body["stream_options"]["include_usage"] is True)), "paid_wire_payload_denied")


def probe_http_client(plan, record, checkpoint, *, transport=None):
    """Observe one HTTP admission and response headers; never record payloads."""
    import httpx

    admitted = None

    async def before_request(request):
        nonlocal admitted
        attempt = record["attempt"]
        require(attempt["transport_state"] == "not_observed", "additional_transport_attempt_denied")
        validate_probe_wire(plan, record, request)
        if transport is None:
            # The real transport cannot proceed using only a legacy reservation.
            # The slot is durable and consumed even if the later checkpoint fails.
            from psyche.llm.shared_admission import AdmissionDenied, claim_native_transport
            try:
                claim_native_transport(plan, record["index"])
            except AdmissionDenied:
                raise Blocked("shared_authority_denied") from None
        admitted = time.perf_counter()
        attempt.update(transport_state="admitted", admitted_at_ms=time.time_ns() // 1_000_000)
        # A failed durable checkpoint must prevent the transport from running.
        checkpoint()

    async def after_headers(response):
        attempt = record["attempt"]
        require(admitted is not None and attempt["transport_state"] == "admitted",
                "unexpected_transport_response")
        attempt.update(transport_state="headers_received", http_status=response.status_code,
                       headers_elapsed_ms=round((time.perf_counter() - admitted) * 1000, 3))
        checkpoint()

    return httpx.AsyncClient(
        transport=transport if transport is not None else httpx.AsyncHTTPTransport(retries=0, trust_env=False),
        trust_env=False, follow_redirects=False, timeout=plan["timeout_seconds"],
        event_hooks={"request": [before_request], "response": [after_headers]},
    )


async def live_probe(plan: dict, job: dict, record: dict, checkpoint=None) -> None:
    authorize_live()
    from dotenv import load_dotenv
    from pydantic import BaseModel, ConfigDict, StrictBool, StrictStr
    from psyche.config import OperationLLMConfig, load_config
    from psyche.llm.base import LLMMessage, build_request, preflight_provider_request, request_provider, stream_provider
    from psyche.llm.cloud import provider_for
    from psyche.llm.errors import failure_class_for

    # The environment gate is checked BEFORE dotenv loading. No app DB or user data is opened.
    load_dotenv(ROOT / ".env")
    config = load_config(ROOT / "config" / "default.yaml")
    require(config.privacy.cloud_processing_allowed, "cloud_processing_disabled")
    p = job["profile"]
    # Current TextGenHub adapter cannot enforce hard output limits. Do not initialize its browser worker.
    if p["provider"] == "textgenhub.chatgpt":
        record.update(status="unsupported", failure_class="hard_output_budget_unavailable",
                      streaming_capability="buffered", structured_capability="prompted_json")
        return
    llm = config.llm.model_copy(deep=True)
    require(p["provider"] not in llm.http_adapters, "builtin_provider_shadowed_by_custom_endpoint")
    llm.evaluation_telemetry.enabled = False
    llm.operations["conversation"] = OperationLLMConfig(
        provider=p["provider"], model=p["model"], deepseek_thinking=p["thinking"],
        max_output_tokens=plan["max_output_tokens"], temperature=0,
        request_timeout_seconds=plan["timeout_seconds"], max_retries=0, output_budget_policy="required",
    )
    provider = None
    http_client = None
    started = None
    checkpoint = checkpoint or (lambda: None)
    try:
        http_client = probe_http_client(plan, record, checkpoint)
        provider = provider_for(llm, operation="conversation", http_client=http_client)
        require(getattr(provider, "max_retries", None) == 0, "adapter_retry_limit_not_zero")
        caps = getattr(provider, "capabilities", None)
        record["streaming_capability"] = getattr(caps, "streaming", None)
        record["structured_capability"] = getattr(caps, "structured_output", None)
        if job["probe"] == "streaming" and record["streaming_capability"] != "incremental":
            record.update(status="unsupported", failure_class="incremental_streaming_unavailable")
            return
        if job["probe"] == "structured" and record["structured_capability"] == "unsupported":
            record.update(status="unsupported", failure_class="structured_output_unavailable")
            return
        require(getattr(caps, "output_control", None) == "enforced", "hard_output_budget_unavailable")

        class ProbeSchema(BaseModel):
            model_config = ConfigDict(extra="forbid")
            ok: StrictBool

        class TriageSchema(BaseModel):
            model_config = ConfigDict(extra="forbid")
            category: StrictStr
            priority: StrictStr

        structured = job["probe"] == "structured"
        triage = plan.get("suite") == TRIAGE_SUITE
        prompt = synthetic_prompt(job["probe"], plan.get("suite"))
        request = build_request(provider, [LLMMessage(role="user", content=prompt)],
                                response_model=(TriageSchema if triage else ProbeSchema) if structured else None, temperature=0,
                                max_output_tokens=plan["max_output_tokens"], timeout_seconds=plan["timeout_seconds"],
                                prompt_version=PROBE_VERSION, evaluation_run_id=plan["run_id"],
                                evaluation_case_id=str(job["index"]))
        preflight_provider_request(provider, request, streaming=job["probe"] == "streaming")
        record["attempt"] = {"request_id": request.request_id, "transport_state": "not_observed",
                             "admitted_at_ms": None, "http_status": None,
                             "headers_elapsed_ms": None, "duration_ms": None}
        record["logical_calls"] = 1  # attempted normalized invocation, not a billing count
        checkpoint()
        started = time.perf_counter()
        if job["probe"] == "streaming":
            parts = []
            served = set()
            async for event in stream_provider(provider, request):
                if event.delta:
                    if record["ttft_ms"] is None:
                        record["ttft_ms"] = round((time.perf_counter() - started) * 1000, 3)
                    parts.append(event.delta)
                if event.served_model:
                    served.add(event.served_model)
            record["served_model"] = safe_model(next(iter(served))) if len(served) == 1 and p["model"] is not None else None
            passed = "".join(parts).strip() == ("reset password" if triage else "OK")
            record["input_tokens"], record["output_tokens"] = usage_from(provider)
            record_usage_details(record, provider)
            record["usage_source"] = "reported" if all(record[k] is not None for k in ("input_tokens", "output_tokens")) else "partial_reported" if any(record[k] is not None for k in ("input_tokens", "output_tokens")) else "unknown"
            record["retry_count"] = count(getattr(provider, "last_retry_count", None))
        else:
            response = await request_provider(provider, request)
            record["served_model"] = safe_model(response.served_model) if p["model"] is not None else None
            record["input_tokens"] = count(response.input_tokens)
            record["output_tokens"] = count(response.output_tokens)
            record_usage_details(record, provider, response)
            record["usage_source"] = response.usage_source if response.usage_source in {"reported", "partial_reported", "estimated", "unknown"} else "unknown"
            record["retry_count"] = count(response.retry_count)
            if structured:
                passed = (response.structured.model_dump() == {"category": "account", "priority": "high"}
                          if triage else response.structured.ok is True)
            else:
                passed = (response.text or "").strip() == ("billing" if triage else "OK")
        if p["model"] is not None and record["served_model"] is not None:
            record["identity"] = "match" if p["model"].casefold() == record["served_model"].casefold() else "mismatch"
        record["status"] = "passed" if passed and record["identity"] != "mismatch" else "failed"
        if not passed:
            record["failure_class"] = "unexpected_synthetic_answer"
        elif record["identity"] == "mismatch":
            record["failure_class"] = "model_identity_mismatch"
    except Blocked as exc:
        record.update(status="blocked", failure_class=str(exc))
    except Exception as exc:
        failure = failure_class_for(exc)
        record.update(status="unsupported" if failure == "capability" and not record["logical_calls"] else "failed", failure_class=failure)
        if provider is not None and record["logical_calls"]:
            if p["model"] is not None:
                record["served_model"] = safe_model(getattr(provider, "last_served_model", None))
                if record["served_model"] is not None:
                    record["identity"] = "match" if p["model"].casefold() == record["served_model"].casefold() else "mismatch"
            record["input_tokens"], record["output_tokens"] = usage_from(provider)
            record_usage_details(record, provider)
            record["usage_source"] = "reported" if all(record[k] is not None for k in ("input_tokens", "output_tokens")) else "partial_reported" if any(record[k] is not None for k in ("input_tokens", "output_tokens")) else "unknown"
            record["retry_count"] = count(getattr(provider, "last_retry_count", None))
    finally:
        if record["logical_calls"] == 1 and provider is not None and getattr(provider, "max_retries", None) == 0 and getattr(getattr(provider, "client", None), "max_retries", None) == 0:
            # The SDK is configured to submit at most once; transport-level billing remains unknown.
            if record["retry_count"] is None:
                record["retry_count"] = 0
        if started is not None:
            record["latency_ms"] = round((time.perf_counter() - started) * 1000, 3)
            record["attempt"]["duration_ms"] = record["latency_ms"]
        if provider is not None:
            close = getattr(getattr(provider, "client", None), "close", None)
            if callable(close):
                try:
                    closing = close()
                    if inspect.isawaitable(closing):
                        await asyncio.wait_for(closing, timeout=5)
                except Exception:
                    pass
        if http_client is not None and not http_client.is_closed:
            await http_client.aclose()


def run_probe(run_id: str, index: int) -> dict:
    path = run_path(run_id)
    manifest = read_json(path / "manifest.json")
    plan = normalize_plan(manifest["plan"])
    require(plan["run_id"] == run_id and manifest["contract"] == contract(plan), "manifest_mismatch")
    require(manifest["runner_sha256"] == runner_hash(), "runner_changed")
    require(manifest["source"] == git_metadata(), "checkout_changed")
    jobs = jobs_for(plan)
    bounded_int(index, 0, len(jobs) - 1, "invalid_probe_index")
    job = jobs[index]
    result = result_record(plan, job)
    file = path / "probes" / f"{index:04}.json"
    # Durable claim before transport. Duplicate/retried indexes cannot issue another request.
    try:
        with file.open("x", encoding="utf-8") as handle:
            json.dump(result, handle)
            handle.flush()
            os.fsync(handle.fileno())
    except FileExistsError:
        return {"status": "blocked", "failure_class": "probe_already_claimed", "index": index, "run_id": run_id}
    try:
        if plan["mode"] == "fixture":
            authorize_fixture()
            fixture_probe(job, result)
        else:
            from integrations.n8n.connectors import monitoring_budget
            try:
                monitoring_budget.authorize_probe(plan, manifest)
            except (ValueError, OSError):
                raise Blocked("budget_reservation_invalid") from None
            def checkpoint():
                if result.get("attempt", {}).get("transport_state") == "admitted":
                    monitoring_budget.authorize_probe(plan, manifest)
                atomic_json(file, result, durable=True)

            asyncio.run(live_probe(plan, job, result, checkpoint))
            monitoring_budget.observe_probe(plan, job, result)
    except Blocked as exc:
        result.update(status="blocked", failure_class=str(exc))
    except Exception:
        # Never serialize raw exception messages or response content.
        result.update(status="executor_error", failure_class="probe_setup_or_execution_error")
    atomic_json(file, result, durable=True)
    return result


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(len(ordered) * p) - 1)]


def metric_total(rows: list[dict], key: str) -> dict:
    values = [row[key] for row in rows if row.get(key) is not None]
    return {"reported_sum": sum(values) if values else None, "observed_count": len(values), "attempted_count": sum(row.get("logical_calls", 0) for row in rows)}


def group_metrics(rows: list[dict]) -> list[dict]:
    groups = {}
    for row in rows:
        key = (row["profile_id"], row["probe"])
        groups.setdefault(key, []).append(row)
    summaries = []
    for (profile, probe), items in groups.items():
        statuses = Counter(x["status"] for x in items)
        measured = [x for x in items if x["status"] in {"passed", "failed"}]
        passed = [x for x in items if x["status"] == "passed"]
        latency = [x["latency_ms"] for x in passed if x.get("latency_ms") is not None]
        ttft = [x["ttft_ms"] for x in passed if x.get("ttft_ms") is not None]
        attempted = sum(x.get("logical_calls", 0) for x in items)
        reported_rows = [x for x in items if x.get("usage_source") in {"reported", "partial_reported"}]
        identities = Counter(x["identity"] for x in measured)
        summaries.append({"profile_id": profile, "provider": items[0]["provider"], "requested_model": items[0]["requested_model"],
                          "thinking": items[0]["thinking"], "probe": probe, "planned": len(items), "statuses": dict(statuses),
                          "eligible_observed": len(measured), "success_rate": len(passed) / len(measured) if measured else None,
                          "logical_calls_observed": attempted, "latency_samples": len(latency), "latency_p50_ms": percentile(latency, .5),
                          "latency_p95_ms": percentile(latency, .95), "ttft_samples": len(ttft), "ttft_p50_ms": percentile(ttft, .5),
                          "ttft_p95_ms": percentile(ttft, .95), "model_identity": dict(identities),
                          "failure_classes": dict(Counter(x["failure_class"] for x in items if x["failure_class"])),
                          "input_tokens": {**metric_total(reported_rows, "input_tokens"), "attempted_count": attempted},
                          "output_tokens": {**metric_total(reported_rows, "output_tokens"), "attempted_count": attempted},
                          "actual_cost_usd": None})
    return summaries


def compare_groups(current: list[dict], baseline: dict | None, plan: dict) -> dict:
    regressions, missing = [], []
    base_groups = {(x["profile_id"], x["probe"]): x for x in baseline["groups"]} if baseline else {}
    for row in current:
        key = (row["profile_id"], row["probe"])
        label = "/".join(key)
        if row["success_rate"] is None:
            missing.append(f"{label}:no_eligible_measurements")
        elif row["success_rate"] < plan["minimum_success_rate"]:
            regressions.append(f"{label}:below_minimum_success_rate")
        if row["statuses"].get("unsupported", 0) or row["statuses"].get("blocked", 0):
            missing.append(f"{label}:unsupported_or_blocked")
        if plan["mode"] == "live" and row["model_identity"].get("unknown", 0):
            missing.append(f"{label}:unverified_model_identity")
        if baseline:
            old = base_groups.get(key)
            if not old:
                missing.append(f"{label}:missing_baseline_group")
                continue
            if old["success_rate"] is None or row["success_rate"] is None:
                missing.append(f"{label}:success_rate_not_comparable")
            elif row["success_rate"] < old["success_rate"]:
                regressions.append(f"{label}:success_rate_decreased")
            before, after = old["latency_p95_ms"], row["latency_p95_ms"]
            if plan["mode"] == "live":
                if before is None or after is None or before <= 0 or min(old["latency_samples"], row["latency_samples"]) < 20:
                    missing.append(f"{label}:insufficient_p95_samples")
                elif (after / before - 1) * 100 > plan["max_p95_increase_percent"]:
                    regressions.append(f"{label}:p95_regressed")
    return {"baseline_run_id": plan["baseline_run_id"], "regressions": regressions, "missing_evidence": missing}


def portfolio_summary(rows: list[dict], plan: dict, finops: dict, comparison: dict) -> dict:
    """Summarize content-free triage evidence. Prices are estimates, never admission authority."""
    priced = {entry["index"]: entry.get("estimated_cost_usd") for entry in finops.get("entries", [])}
    profiles = []
    for profile in plan["profiles"]:
        items = [r for r in rows if r["profile_id"] == profile["id"]]
        returned = [r for r in items if r["status"] == "passed" or
                    r["status"] == "failed" and r.get("failure_class") == "unexpected_synthetic_answer"]
        passed = sum(r["status"] == "passed" for r in returned)
        quality = passed / len(returned) if returned else None
        reliability = len(returned) / len(items) if items else None
        latencies = [r["latency_ms"] for r in returned if r.get("latency_ms") is not None]
        costs = [priced.get(r["index"]) for r in items]
        cost = sum(costs) if costs and all(type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in costs) else None
        cost_per_pass = cost / passed if cost is not None and passed else None
        regressions = [v for v in comparison["regressions"] if v.startswith(profile["id"] + "/")]
        reasons = []
        if quality is None or quality < plan.get("minimum_quality", 0.9):
            reasons.append("quality_below_threshold")
        if reliability is None or reliability < plan["minimum_success_rate"]:
            reasons.append("reliability_below_threshold")
        if cost_per_pass is None:
            reasons.append("cost_evidence_incomplete")
        if not latencies:
            reasons.append("latency_evidence_missing")
        if not returned or any(r.get("identity") != "match" for r in returned):
            reasons.append("model_identity_unverified")
        if regressions:
            reasons.append("regression_detected")
        if not plan["baseline_run_id"] or any(v.startswith(profile["id"] + "/") for v in comparison["missing_evidence"]):
            reasons.append("comparison_evidence_incomplete")
        profiles.append({"profile_id": profile["id"], "provider": profile["provider"], "model": profile["model"],
                         "planned": len(items), "returned": len(returned), "passed": passed,
                         "quality": quality, "reliability": reliability, "latency_samples": len(latencies),
                         "p50_ms": percentile(latencies, .5), "p95_ms": percentile(latencies, .95),
                         "estimated_cost_usd": cost, "cost_per_pass_usd": cost_per_pass,
                         "eligible": not reasons, "exclusion_reasons": reasons, "regressions": regressions})
    eligible = sorted((p for p in profiles if p["eligible"]),
                      key=lambda p: (p["cost_per_pass_usd"], p["p95_ms"], p["profile_id"]))
    return {"schema_version": 1, "suite": TRIAGE_SUITE,
            "thresholds": {"quality": plan.get("minimum_quality", 0.9), "reliability": plan["minimum_success_rate"],
                           "max_p95_increase_percent": plan["max_p95_increase_percent"]},
            "baseline_run_id": plan["baseline_run_id"], "profiles": profiles,
            "recommended_profile": eligible[0]["profile_id"] if eligible else None}


def validate_portfolio_summary(summary: dict, contract_value: dict) -> dict:
    """Accept only the bounded, content-free projection of a triage report."""
    require(isinstance(summary, dict) and set(summary) == {
        "schema_version", "suite", "thresholds", "baseline_run_id", "profiles", "recommended_profile"
    } and summary["schema_version"] == 1 and summary["suite"] == TRIAGE_SUITE, "invalid_portfolio")
    def numeric(value, upper=None):
        return type(value) in (int, float) and math.isfinite(value) and value >= 0 and (upper is None or value <= upper)
    thresholds = summary["thresholds"]
    require(isinstance(thresholds, dict) and set(thresholds) == {"quality", "reliability", "max_p95_increase_percent"}
            and numeric(thresholds["quality"], 1) and numeric(thresholds["reliability"], 1)
            and numeric(thresholds["max_p95_increase_percent"], 1000), "invalid_portfolio_thresholds")
    baseline = summary["baseline_run_id"]
    require(baseline is None or valid_id(baseline) and baseline.startswith("n8n-"), "invalid_portfolio_baseline")
    expected = {p["id"]: p for p in contract_value["profiles"]}
    profiles = summary["profiles"]
    require(isinstance(profiles, list) and 1 <= len(profiles) <= 8 and len(profiles) == len(expected), "invalid_portfolio_profiles")
    seen = set()
    reasons = {"quality_below_threshold", "reliability_below_threshold", "cost_evidence_incomplete",
               "latency_evidence_missing", "model_identity_unverified", "regression_detected", "comparison_evidence_incomplete"}
    fields = {"profile_id", "provider", "model", "planned", "returned", "passed", "quality", "reliability",
              "latency_samples", "p50_ms", "p95_ms", "estimated_cost_usd", "cost_per_pass_usd",
              "eligible", "exclusion_reasons", "regressions"}
    for row in profiles:
        require(isinstance(row, dict) and set(row) == fields, "invalid_portfolio_profile")
        pid = row["profile_id"]
        require(valid_id(pid) and pid in expected and pid not in seen, "invalid_portfolio_identity")
        seen.add(pid)
        require(row["provider"] == expected[pid]["provider"] and row["model"] == expected[pid]["model"]
                and (row["model"] is None or safe_model(row["model"]) == row["model"]), "invalid_portfolio_identity")
        require(all(type(row[k]) is int and 0 <= row[k] <= MAX_JOBS for k in ("planned", "returned", "passed", "latency_samples"))
                and row["passed"] <= row["returned"] <= row["planned"] and row["latency_samples"] <= row["returned"],
                "invalid_portfolio_counts")
        require(all(row[k] is None or numeric(row[k], 1) for k in ("quality", "reliability"))
                and all(row[k] is None or numeric(row[k]) for k in ("p50_ms", "p95_ms", "estimated_cost_usd", "cost_per_pass_usd")),
                "invalid_portfolio_metrics")
        require(type(row["eligible"]) is bool and isinstance(row["exclusion_reasons"], list)
                and all(isinstance(v, str) and v in reasons for v in row["exclusion_reasons"])
                and row["eligible"] == (not row["exclusion_reasons"]), "invalid_portfolio_decision")
        allowed = {f"{pid}/{probe}:{reason}" for probe in PROBES for reason in (
            "below_minimum_success_rate", "success_rate_decreased", "p95_regressed")}
        require(isinstance(row["regressions"], list) and all(isinstance(v, str) and v in allowed for v in row["regressions"]),
                "invalid_portfolio_regressions")
    recommended = summary["recommended_profile"]
    require(recommended is None or any(p["profile_id"] == recommended and p["eligible"] for p in profiles),
            "invalid_portfolio_decision")
    return summary


def finalize(run_id: str) -> dict:
    path = run_path(run_id)
    manifest = read_json(path / "manifest.json")
    plan = normalize_plan(manifest["plan"])
    require(plan["run_id"] == run_id and manifest["contract"] == contract(plan), "manifest_mismatch")
    require(manifest["runner_sha256"] == runner_hash(), "runner_changed")
    rows = []
    for job in jobs_for(plan):
        file = path / "probes" / f"{job['index']:04}.json"
        expected = result_record(plan, job)
        if file.is_file():
            try:
                row = read_json(file)
                for key in ("run_id", "index", "profile_id", "probe", "repetition", "provider", "requested_model", "thinking", "mode"):
                    require(row.get(key) == expected[key], "probe_record_mismatch")
                if row["status"] == "running":
                    # Crash after claim: the call might have reached the provider.
                    row.update(status="indeterminate", failure_class="interrupted_after_claim", logical_calls=None)
            except (OSError, ValueError, KeyError):
                row = {**expected, "status": "indeterminate", "failure_class": "invalid_probe_record", "logical_calls": None}
        else:
            row = {**expected, "status": "missing", "failure_class": "probe_not_recorded"}
        rows.append(row)
    # Handle unknown spend separately; never count a claimed-but-interrupted job as zero.
    unknown_calls = sum(row["logical_calls"] is None for row in rows)
    normalized_rows = [{**row, "logical_calls": row["logical_calls"] or 0} for row in rows]
    groups = group_metrics(normalized_rows)
    statuses = Counter(row["status"] for row in rows)
    baseline = read_json(run_path(plan["baseline_run_id"]) / "report.json") if plan["baseline_run_id"] else None
    if baseline:
        require(baseline.get("contract") == contract(plan) and baseline.get("runner_sha256") == runner_hash() and baseline.get("execution_status") == "completed", "baseline_contract_mismatch")
    comparison = compare_groups(groups, baseline, plan)
    incomplete = any(statuses.get(key, 0) for key in ("missing", "indeterminate", "executor_error", "blocked"))
    execution_status = "incomplete" if incomplete else "completed"
    decision = "incomplete" if incomplete else "regression" if comparison["regressions"] else "inconclusive" if comparison["missing_evidence"] else "pass"
    report = {"schema_version": SCHEMA_VERSION, "run_id": run_id, "mode": plan["mode"], "contract": contract(plan),
              "source": manifest["source"], "runner_sha256": manifest["runner_sha256"],
              "execution_status": execution_status, "decision": decision, "planned_probes": len(rows),
              "status_counts": dict(statuses), "logical_calls_observed": sum(row["logical_calls"] for row in normalized_rows),
              "indeterminate_call_count": unknown_calls, "groups": groups, "comparison": comparison,
              "baseline_source": baseline.get("source") if baseline else None,
              "actual_cost_usd": None, "fixture_only": plan["mode"] == "fixture",
              "latency_method": "nearest_rank; successful probes only; process-per-probe (no warm connection reuse)",
              "report_path": f"evals/results/n8n-provider/{run_id}/report.json"}
    if plan["mode"] == "live":
        from integrations.n8n.connectors import monitoring_finops
        report["finops"] = monitoring_finops.summarize(rows, manifest.get("pricing_snapshot"))
        if plan.get("suite") == TRIAGE_SUITE:
            report["portfolio"] = portfolio_summary(rows, plan, report["finops"], comparison)
    atomic_json(path / "report.json", report)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--plan-hex", required=True)
    p = sub.add_parser("probe")
    p.add_argument("--run-id", required=True)
    p.add_argument("--index", required=True, type=int)
    p = sub.add_parser("finalize")
    p.add_argument("--run-id", required=True)
    args = parser.parse_args(argv)
    try:
        # Keep stdout machine-readable and suppress all adapter messages/SDK logs.
        logging.disable(logging.CRITICAL)
        with open(os.devnull, "w", encoding="utf-8") as sink, contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            if args.action == "prepare":
                result = prepare(args.plan_hex)
            elif args.action == "probe":
                result = run_probe(args.run_id, args.index)
            else:
                result = finalize(args.run_id)
        print(json.dumps(result, ensure_ascii=True, allow_nan=False, separators=(",", ":")))
        return 0
    except Blocked as exc:
        print(json.dumps({"status": "blocked", "failure_class": str(exc)}))
        return 2
    except FileExistsError:
        print(json.dumps({"status": "blocked", "failure_class": "run_already_exists"}))
        return 2
    except Exception:
        print(json.dumps({"status": "executor_error", "failure_class": "local_benchmark_error"}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
