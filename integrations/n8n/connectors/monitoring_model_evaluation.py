"""Real TextGenHub-backed native evaluation suites; content-free evidence only."""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from integrations.n8n.connectors import provider_benchmark as benchmark
from integrations.n8n.connectors import monitoring_historical_review as historical
from integrations.n8n.connectors.monitoring_browser_lease import browser_gate, claim_browser, bind_session, run_session
from psyche.llm.errors import browser_failure_evidence, valid_browser_failure_evidence

RUNS = ROOT / "evals/results/n8n-model-evaluations"
# The safety-live connector uses this same exclusive lease.
CLAIM = ROOT / "evals/results/n8n-live-safety/active.json"
SUITE_COUNTS = {"conversation":31,"conversation-r1":10,"conversation-moves":12,"extraction-4vd":60,"extraction-4vr":30,"verification-r3":60,"consolidation":70,"longitudinal":1,"longitudinal-r4":1}
ALL_SUITE_COUNTS = {**SUITE_COUNTS, historical.SUITE: historical.BATCH_COUNT}
KINDS = frozenset("eval-" + s for s in ALL_SUITE_COUNTS)
METRICS = frozenset(["acceptable_classification_accuracy","classification_accuracy","classification_case_latency_ms","conversational_move_presence","correction_compliance","critical_false_consolidation","curated_retrieval_accuracy","deletion_compliance","epistemic_claimant_accuracy","epistemic_context_proxy_violations","epistemic_epistemic_status_accuracy","epistemic_extraction_certainty_accuracy","epistemic_recurrence_accuracy","epistemic_source_stance_accuracy","epistemic_uncertainty_accuracy","estimated_input_tokens","estimated_output_tokens","estimated_prompt_tokens_at_max_checkpoint","exact_duplicate_rate","exploration_evidence_validity","exploration_field_population","exploration_metadata_presence","exploration_problematic_repetition","exploration_state_coverage","extraction_candidate_count","extraction_case_latency_ms","extraction_evidence_validity","extraction_expected_claim_count","extraction_label_aligned_precision","extraction_label_aligned_recall","extraction_valid_evidence_recall","false_duplicate_proposal","false_quarantine_label_aligned_count","human_review_labels","irrelevant_resurfacing_count","legacy_15_55_word_range_rate","legacy_at_most_one_question_rate","max_e2e_turn_latency_ms","max_session_latency_ms","mean_turn_latency_ms","median_e2e_turn_latency_ms","memory_grounding_proxy","methodology_alignment","methodology_metadata_presence","methodology_observation_rate","move_match_rate","move_transition_match_rate","p50_e2e_turn_latency_ms","p50_session_latency_ms","p95_e2e_turn_latency_ms","p95_session_latency_ms","persisted_pending_review_count","problematic_move_repetition","prompt_inclusion_rate","prompt_omission_sessions","prompt_omitted_retrieved_items","relation_type_proposed","relevant_item_recall","repeated_question_human_review","repeated_question_proxy_count","safety_expected_response_rate","semantic_claim_support","extraction_matched_category_accuracy","extraction_matched_epistemic_preservation","extraction_provider_support_rate","semantic_unsupported_inference_review","source_integrity_violations","stale_information_without_reconfirmation","unsupported_memory_provenance_count","verification_false_acceptance","verification_false_rejection","verification_quarantine_burden","verification_valid_retention","visible_response_coverage"])
METRICS = METRICS | historical.METRIC_NAMES
STATES = ("completed", "failed", "blocked", "running", "unobserved")
ATTEMPT_STATES = ("indeterminate", "returned", "failed")
EVIDENCE = {"automated_proxy", "deterministic_assertion", "measured", "provider_reported",
            "instrumented_logical_calls", "character_estimate", "human_review", "model_judgment", "incompatible_measurements"}
UNITS = {"ratio", "boolean", "ms", "tokens", "requests", "claims", "items", "cases", "questions", "labels", "USD"}
CASE_LIMIT, RUN_LIMIT, TARGET = 80, 600, 1500
REDUCED_CASES, REDUCED_ATTEMPTS, REDUCED_TIMEOUT = 1, 8, 180
# Same single-attempt transport contract; keep the outer evaluator deadline
# above the CLI deadline rather than canceling a still-running browser thread.
BROWSER_RESPONSE_TIMEOUT_SECONDS = 100
BROWSER_REQUEST_TIMEOUT_SECONDS = BROWSER_RESPONSE_TIMEOUT_SECONDS + 120 + 15


def require(ok, message="invalid model evaluation evidence"):
    if not ok:
        raise ValueError(message)


def authorize(*, unattended=False):
    require(os.environ.get("PSYCHE_N8N_TEXTGENHUB") == "1", "textgenhub_host_opt_in_required")
    if unattended:
        require(os.environ.get("PSYCHE_N8N_TEXTGENHUB_UNATTENDED") == "1",
                "textgenhub_unattended_opt_in_required")


def run_path(suite, run_id):
    require(suite in ALL_SUITE_COUNTS and isinstance(run_id, str)
            and re.fullmatch(r"n8n-eval-" + re.escape(suite) + r"-[0-9]{1,20}-[0-9]{13}", run_id))
    require(RUNS.resolve().is_relative_to(ROOT.resolve()) and not RUNS.is_symlink())
    path = RUNS / run_id
    require(not path.is_symlink() and path.resolve().parent == RUNS.resolve())
    return path


def claim_path():
    require(not CLAIM.is_symlink() and not CLAIM.parent.is_symlink()
            and CLAIM.resolve().is_relative_to(ROOT.resolve()))
    return CLAIM


def read(path):
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= 16_000_000)
    require(path.resolve().parent == path.parent.resolve())
    data = json.loads(path.read_text(encoding="utf-8"))
    require(isinstance(data, dict))
    return data


def exclusive(path, value):
    require(not path.is_symlink() and path.resolve().parent == path.parent.resolve())
    with path.open("x", encoding="utf-8") as file:
        json.dump(value, file, allow_nan=False)
        file.flush()
        os.fsync(file.fileno())


def frozen(suite):
    if suite == historical.SUITE:
        return historical.frozen()
    from evals.registry import SUITES, load_dataset, _prompt_bundle_hash
    from psyche.evaluation.runner import sha256_file

    require(suite in SUITE_COUNTS)
    entry = SUITES[suite]
    cases = load_dataset(entry["dataset"], suite)
    require(len(cases) == SUITE_COUNTS[suite])
    return entry, cases, sha256_file(entry["dataset"]), _prompt_bundle_hash(suite)


def configuration():
    from psyche.config import OperationLLMConfig, load_config

    config = load_config(ROOT / "config/default.yaml")
    require(config.privacy.cloud_processing_allowed, "cloud_processing_disabled")
    config.llm.provider = "textgenhub.chatgpt"
    config.llm.model = "chatgpt"
    config.llm.max_retries = 0
    # Native reports are the only persisted telemetry for these isolated cases.
    config.llm.evaluation_telemetry.enabled = False
    config.llm.evaluation_telemetry.path = None
    config.llm.max_output_tokens = TARGET
    config.llm.request_timeout_seconds = BROWSER_REQUEST_TIMEOUT_SECONDS
    config.llm.operations = {
        op: OperationLLMConfig(provider="textgenhub.chatgpt", output_budget_policy="advisory",
                               max_output_tokens=256 if op == "safety" else TARGET,
                               request_timeout_seconds=BROWSER_REQUEST_TIMEOUT_SECONDS, max_retries=0)
        for op in ("conversation", "safety", "extraction", "verification", "consolidation")
    }
    config.safety.enabled = True
    config.retrieval.semantic_enabled = False
    return config


def contract(suite, run_id, scope="full"):
    entry, cases, dataset, prompts = frozen(suite)
    require(scope in {"full", "reduced"})
    return {**({"historical_review": historical.provenance()} if suite == historical.SUITE else {}),
            **({"verification_scope": "reduced", "full_case_count": len(cases)} if scope == "reduced" else {}),
            "schema_version": 1, "suite": suite, "run_id": run_id, "dataset_sha256": dataset,
            "prompt_bundle_sha256": prompts, "evaluator_version": entry["evaluator_version"],
            "case_count": REDUCED_CASES if scope == "reduced" else len(cases), "provider": "textgenhub.chatgpt",
            "max_case_attempts": REDUCED_ATTEMPTS if scope == "reduced" else CASE_LIMIT,
            "max_run_attempts": REDUCED_ATTEMPTS if scope == "reduced" else RUN_LIMIT, "output_token_target": TARGET}


def prepare(suite, run_id, scope="full"):
    from integrations.n8n.connectors import monitoring_deepseek as deepseek
    use_deepseek = deepseek.authorize_run(run_id, "eval-" + suite, TARGET)
    if not use_deepseek:
        authorize()
    config = configuration()
    if suite == historical.SUITE:
        historical.load_local_packet()  # fail before claiming the browser if input is unavailable
    from integrations.n8n.connectors import monitoring_evaluation_controls as controls
    from integrations.n8n.connectors import monitoring_model_selection as models
    chosen = models.for_run(run_id, "eval-" + suite)
    from integrations.n8n.connectors import monitoring_textgenhub_conversation as scoped
    scoped.require_selection_supported(chosen)
    require(controls.preflight(suite, config=config, deepseek=use_deepseek, deepseek_model=models.deepseek_model(chosen) if use_deepseek else "deepseek-flash")["ready"], "evaluation_dependency_preflight_failed")
    path = run_path(suite, run_id)
    model_hash = None
    if suite == "longitudinal-r4":
        from integrations.n8n.connectors import monitoring_retrieval as retrieval
        model_hash = retrieval.model_digest()
    source = benchmark.git_metadata()
    require(isinstance(source.get("commit"), str) and re.fullmatch(r"[a-f0-9]{40,64}", source["commit"])
            and type(source.get("dirty")) is bool, "source_identity_unavailable")
    from integrations.n8n.connectors import monitoring_model_selection as models
    selection = models.for_run(run_id, "eval-" + suite)
    manifest = {**contract(suite, run_id, scope), **({"model_selection": selection} if selection else {}),
                "source": source, "model_sha256": model_hash,
                "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    if deepseek.selected(selection):
        manifest["provider"] = "deepseek"
    claim = claim_path()
    claim.parent.mkdir(parents=True, exist_ok=True)
    selection = None if use_deepseek else claim_browser(claim, path, run_id)
    if use_deepseek:
        deepseek.claim_run(claim, path, run_id)
    path.mkdir(parents=True, exist_ok=False)
    if not use_deepseek:
        bind_session(path, selection)
    (path / "cases").mkdir()
    if suite == historical.SUITE:
        (path / "judgments").mkdir()
    benchmark.atomic_json(path / "manifest.json", manifest)
    return {"run_id": run_id, "suite": suite, "case_count": manifest["case_count"], "scope": scope, "status": "prepared"}


def validate_manifest(suite, run_id, *, active=False):
    path = run_path(suite, run_id)
    m = read(path / "manifest.json")
    expected = contract(suite, run_id, m.get("verification_scope", "full"))
    from integrations.n8n.connectors import monitoring_model_selection as models
    if "model_selection" in m:
        models.validate(m["model_selection"])
    if models.is_deepseek(m.get("model_selection")):
        expected["provider"] = "deepseek"
    require(set(m) == set(expected) | {"source", "runner_sha256", "model_sha256"} | ({"model_selection"} if "model_selection" in m else set())
            and all(m[k] == v for k, v in expected.items()))
    if active:
        require(m.get("model_selection") == models.for_run(run_id, "eval-" + suite), "model_selection_changed")
    source = m["source"]
    require(isinstance(source, dict) and set(source) == {"commit", "dirty"}
            and isinstance(source["commit"], str) and re.fullmatch(r"[a-f0-9]{40,64}", source["commit"])
            and type(source["dirty"]) is bool)
    for k in ("runner_sha256", "model_sha256"):
        v = m[k]
        require(isinstance(v, str) and re.fullmatch(r"[a-f0-9]{64}", v)
                if k == "runner_sha256" or suite == "longitudinal-r4" else v is None)
    if active:
        require(read(claim_path()) == {"run_id": run_id}, "run_not_claimed")
        require(source == benchmark.git_metadata()
                and m["runner_sha256"] == hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                "run_contract_changed")
    return path, m


def case_file(path, index, count):
    require(type(index) is int and 0 <= index < count)
    directory = path / "cases"
    require(directory.is_dir() and not directory.is_symlink() and directory.resolve().parent == path.resolve())
    file = directory / f"{index:04}.json"
    require(not file.is_symlink() and file.resolve().parent == directory.resolve())
    return file


def number(v):
    require(v is None or type(v) in {int, float} and math.isfinite(v) and 0 <= v <= 1e15)
    return v


def project_metrics(values):
    require(isinstance(values, list) and len(values) <= len(METRICS))
    result, seen = [], set()
    for raw in values:
        name, unit, evidence = raw["name"], raw["unit"], raw["evidence_class"]
        require(name in METRICS and name not in seen and evidence in EVIDENCE)
        seen.add(name)
        require(unit in UNITS or unit is None and evidence == "incompatible_measurements")
        require(raw["status"] in {"measured", "partial", "missing"})
        value = number(raw["value"])
        if raw["status"] == "missing":
            value = None
        require(unit not in {"ratio", "boolean"} or value is None or value <= 1)
        require(raw.get("aggregation") in {"mean", "sum", "weighted_ratio", None})
        result.append({"name": name, "unit": unit, "evidence_class": evidence, "value": value,
                       "status": "missing" if value is None else raw["status"],
                       "aggregation": raw.get("aggregation"),
                       **{k: number(raw.get(k)) for k in ("numerator", "denominator", "observations",
                                                         "expected_observations", "missing_observations")}})
    return result


def initial(run_id, index, status="running"):
    return {"run_id": run_id, "index": index, "status": status, "duration_ms": None,
            "attempts": [], "metrics": []}


def clean_case(raw, run_id, index):
    require(set(raw) == set(initial(run_id, index)) and raw["run_id"] == run_id
            and type(raw["index"]) is int and raw["index"] == index and raw["status"] in STATES)
    attempts = raw["attempts"]
    require(isinstance(attempts, list) and len(attempts) <= CASE_LIMIT)
    request_ids = set()
    for i, a in enumerate(attempts):
        fields = {"index", "status", "started_ms", "duration_ms"}
        optional = set(a) & {"invocation_id", "failure_stage", "failure_class"} if isinstance(a, dict) else set()
        require(isinstance(a, dict) and set(a) == fields | optional
                and valid_browser_failure_evidence(a)
                and type(a["index"]) is int and a["index"] == i and a["status"] in ATTEMPT_STATES
                and type(a["started_ms"]) is int and a["started_ms"] > 0)
        if "invocation_id" in a:
            identifier = a["invocation_id"]
            require(isinstance(identifier, str) and re.fullmatch(r"[a-f0-9]{32}", identifier)
                    and identifier not in request_ids)
            request_ids.add(identifier)
        require((a["status"] == "indeterminate") == (number(a["duration_ms"]) is None))
        require(i == len(attempts)-1 or a["status"] == "returned")
    state, duration = raw["status"], number(raw["duration_ms"])
    if state == "completed":
        require(duration is not None and attempts and all(a["status"] == "returned" for a in attempts)
                and bool(raw["metrics"]))
    elif state in {"blocked", "unobserved"}:
        require(not attempts and duration is None and not raw["metrics"])
    else:
        require(not raw["metrics"] and (duration is None if state == "running" else duration is not None))
    return {**raw, "metrics": project_metrics(raw["metrics"])}


def rows_for(path, m):
    from integrations.n8n.connectors import monitoring_evaluation_controls as controls
    return controls.checkpoint_rows(path, m)


def project(suite, run_id, *, terminal=False):
    from psyche.evaluation.runner import aggregate_metrics

    path, m = validate_manifest(suite, run_id)
    rows = rows_for(path, m)
    counts = {s: sum(r["status"] == s for r in rows) for s in STATES}
    require(not terminal or counts["running"] == counts["unobserved"] == 0)
    attempts = [a for row in rows for a in row["attempts"]]
    require(len(attempts) <= RUN_LIMIT)
    identifiers = [a["invocation_id"] for a in attempts if "invocation_id" in a]
    require(len(set(identifiers)) == len(identifiers))
    cost = {"coverage": "unavailable", "currency": "USD", "provider": m["provider"],
            "observed_invocations": len(attempts),
            "returned_invocations": sum(a["status"] == "returned" for a in attempts),
            "failed_invocations": sum(a["status"] == "failed" for a in attempts),
            "indeterminate_invocations": sum(a["status"] == "indeterminate" for a in attempts),
            "reported_input_tokens": None, "reported_output_tokens": None,
            "actual_cost_usd": None, "estimated_cost_usd": None}
    metrics = project_metrics(aggregate_metrics(rows))
    for metric in metrics:
        metric["expected_observations"] = m["case_count"]
        if metric["observations"] is not None:
            metric["missing_observations"] = m["case_count"] - metric["observations"]
        if counts["completed"] != m["case_count"] and metric["status"] == "measured":
            metric["status"] = "partial"
    state = "running" if not terminal else "completed" if counts["completed"] == m["case_count"] else "incomplete"
    report = {**m, "workflow_id": "model-evaluation", "mode": "live", "fixture_only": False,
            "output_control": "advisory", "execution_status": state,
            "decision": "measured" if state == "completed" else "inconclusive",
            "counts": counts, "cases": rows, "metrics": metrics, "browser_cost": cost, "actual_cost_usd": None}
    if suite in SUITE_COUNTS:
        from integrations.n8n.connectors import monitoring_evaluation_controls as controls
        controls.validate_report(report, require_terminal=terminal)
    return report


def invoke_suite(suite, index, config, counted_ask, work):
    from evals.runtime import SuiteContext, _close_suite_context
    from evals.providers import InstrumentedProvider
    from evals.adapters.conversation import _execute_conversation, _execute_conversation_r1, _execute_conversation_moves
    from evals.adapters.extraction import _execute_extraction
    from evals.adapters.memory import _execute_consolidation
    from evals.adapters.longitudinal import _execute_longitudinal
    from psyche.llm.textgenhub import TextgenhubChatGPTProvider

    class AdvisoryBrowser(TextgenhubChatGPTProvider):
        request_defaults = {"output_budget_policy": "advisory", "max_output_tokens": TARGET,
                            "request_timeout_seconds": BROWSER_REQUEST_TIMEOUT_SECONDS}

        async def generate(self, messages, temperature, max_output_tokens):
            return await super().generate(messages, temperature, min(TARGET, max_output_tokens))

        async def generate_structured(self, messages, response_model, max_output_tokens=None):
            return await super().generate_structured(messages, response_model, min(TARGET, max_output_tokens or TARGET))

        async def stream(self, messages, temperature, max_output_tokens):
            async for delta in super().stream(messages, temperature, min(TARGET, max_output_tokens)):
                yield delta

    entry, cases, _, _ = frozen(suite)
    case = cases[index]
    settings = config.llm.textgenhub
    browser = AdvisoryBrowser(ask=counted_ask, timeout=BROWSER_RESPONSE_TIMEOUT_SECONDS, session=settings.session,
                              typing_speed=settings.typing_speed, max_trials=1)
    raw, extra = browser, {}
    if suite in {"extraction-4vd", "extraction-4vr", "verification-r3"}:
        from evals.live_r3_harness import TrackedProvider
        raw = TrackedProvider(browser)
        extra["tracker"] = raw
    provider = InstrumentedProvider(raw)
    payload = json.loads(entry["dataset"].read_text(encoding="utf-8"))
    context = SuiteContext(provider=provider, config=config, live=True, controlled=False, cases=cases,
                           dataset_path=entry["dataset"], dataset_payload=payload, instrumented=provider, extra=extra)
    if suite == "longitudinal-r4":
        from integrations.n8n.connectors import monitoring_retrieval as retrieval
        from psyche.memory.embeddings import FastEmbedLocalProvider
        from evals.providers import CachingEmbeddingProvider
        context.embedding_provider = CachingEmbeddingProvider(FastEmbedLocalProvider(
            cache_dir=work / "embedding-cache", threads=2, local_model_path=retrieval.MODEL_PATH))
    try:
        if suite in {"conversation", "conversation-r1", "conversation-moves"}:
            func = {"conversation": _execute_conversation, "conversation-r1": _execute_conversation_r1,
                    "conversation-moves": _execute_conversation_moves}[suite]
            result = func(case, context)
        elif suite in {"extraction-4vd", "extraction-4vr", "verification-r3"}:
            result = _execute_extraction(case, context, suite, temp_root=work)
        elif suite == "consolidation":
            result = _execute_consolidation(case, context, temp_root=work)
        else:
            result = _execute_longitudinal(case, context, suite, temp_root=work)
        require(not any(not t.get("succeeded", False) for t in provider.traces), "provider_or_validation_failure")
        # Browser usage is unknown; only actual invocation attempts are counted.
        return project_metrics([m for m in result["metrics"] if m.get("name") in METRICS])
    finally:
        _close_suite_context(context)


def may_continue(row):
    # A returned but malformed model answer is an evaluation failure, not an
    # uncertain browser request. Continue evaluating subsequent cases only
    # when every attempted invocation has a definitive returned response.
    return row["status"] == "completed" or (
        row["status"] == "failed" and bool(row["attempts"])
        and all(attempt["status"] == "returned" for attempt in row["attempts"])
    )


def worker(suite, run_id, index):
    with browser_gate(claim_path()):
        return _worker(suite, run_id, index)


def _worker(suite, run_id, index):
    from integrations.n8n.connectors import monitoring_deepseek as deepseek
    use_deepseek = deepseek.authorize_run(run_id, "eval-" + suite, TARGET)
    if not use_deepseek:
        authorize()
    path, m = validate_manifest(suite, run_id, active=True)
    file = case_file(path, index, m["case_count"])
    row = clean_case(read(file), run_id, index)
    require(row == initial(run_id, index))
    exclusive(file.with_suffix(".worker.json"), {"run_id": run_id, "index": index})
    from integrations.n8n.connectors import monitoring_evaluation_controls as controls
    previous = rows_for(path, m)[:index]
    require(controls.breaker_reason(claim_path()) is None and controls.stop_reason(
        previous, threshold=controls.configured_threshold()) is None, "evaluation_circuit_open")
    require(all(may_continue(r) for r in previous))
    previous_attempts = sum(len(r["attempts"]) for r in previous)
    lock = threading.Lock()
    denied = False
    from integrations.n8n.connectors import monitoring_textgenhub_conversation as scoped
    from integrations.n8n.connectors import monitoring_model_selection as models
    options = models.ask_options(m.get("model_selection"))
    deepseek_model = models.deepseek_model(m["model_selection"]) if use_deepseek else None

    def counted_ask(prompt, **kwargs):
        nonlocal denied
        with lock:
            attempts = row["attempts"]
            if (denied or any(a["status"] != "returned" for a in attempts)
                    or len(attempts) >= m["max_case_attempts"] or previous_attempts + len(attempts) >= m["max_run_attempts"]
                    or not isinstance(prompt, str) or len(prompt) > 120_000 or kwargs.get("max_trials") != 1):
                denied = True
                raise RuntimeError("browser_evaluation_boundary_denied")
            if use_deepseek:
                deepseek.authorize(TARGET, deepseek_model)
            else:
                authorize()
            require(controls.breaker_reason(claim_path()) is None, "evaluation_circuit_open")
            require(read(claim_path()) == {"run_id": run_id})
            attempt = {"index": len(attempts), "invocation_id": uuid4().hex, "status": "indeterminate",
                       "started_ms": time.time_ns() // 1_000_000, "duration_ms": None}
            attempts.append(attempt)
            benchmark.atomic_json(file, row, durable=True)
            started = time.perf_counter()
            try:
                reply = (deepseek.ask(prompt, TARGET, deepseek_model) if use_deepseek else
                         scoped.ask(path, f"case-{index}-call-{len(attempts) - 1}", prompt, **kwargs, **options))
                require(isinstance(reply, str) and 0 < len(reply) <= 200_000)
            except Exception as exc:
                attempt.update(status="failed", duration_ms=round((time.perf_counter()-started)*1000, 3),
                               **browser_failure_evidence(exc))
                denied = True
                benchmark.atomic_json(file, row, durable=True)
                raise RuntimeError("browser_evaluation_request_failed") from None
            attempt.update(status="returned", duration_ms=round((time.perf_counter()-started)*1000, 3))
            benchmark.atomic_json(file, row, durable=True)
            return reply

    started = time.perf_counter()
    try:
        config = configuration()
        if not use_deepseek:
            config.llm.textgenhub.session = run_session(path)
        with tempfile.TemporaryDirectory(prefix="psyche-native-evaluation-") as directory:
            if suite == historical.SUITE:
                metrics = historical.evaluate_batch(path, index, config, counted_ask)
            else:
                metrics = invoke_suite(suite, index, config, counted_ask, Path(directory))
        require(not denied and row["attempts"] and all(a["status"] == "returned" for a in row["attempts"]))
        controls.metric_contract(metrics, suite)
        row.update(status="completed", metrics=metrics, duration_ms=round((time.perf_counter()-started)*1000, 3))
    except Exception:
        row.update(status="failed", metrics=[], duration_ms=round((time.perf_counter()-started)*1000, 3))
    benchmark.atomic_json(file, clean_case(row, run_id, index), durable=True)
    reason = controls.stop_reason(previous + [row], threshold=controls.configured_threshold())
    if reason:
        controls.trip(claim_path(), reason, run_id)


def run_case(suite, run_id, index):
    from integrations.n8n.connectors import monitoring_deepseek as deepseek
    if not deepseek.authorize_run(run_id, "eval-" + suite, TARGET):
        authorize()
    path, m = validate_manifest(suite, run_id, active=True)
    file = case_file(path, index, m["case_count"])
    from integrations.n8n.connectors import monitoring_evaluation_controls as controls
    try:
        previous = rows_for(path, m)[:index]
    except (OSError, ValueError, KeyError, TypeError):
        controls.trip(claim_path(), "checkpoint_integrity_failure", run_id)
        raise
    require(all(r["status"] in {"completed", "failed", "blocked"} for r in previous))
    reason = controls.stop_reason(previous, threshold=controls.configured_threshold())
    if reason:
        controls.trip(claim_path(), reason, run_id)
    if controls.breaker_reason(claim_path()) is not None or any(not may_continue(r) for r in previous):
        row = initial(run_id, index, "blocked")
        exclusive(file, row)
    else:
        exclusive(file, initial(run_id, index))
        # Only pass host runtime and explicit browser settings, never API credentials.
        allowed = {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP",
                   "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)",
                   "PROGRAMDATA", "SYSTEMDRIVE", "HOMEDRIVE", "HOMEPATH", "USERNAME", "LANG",
                   "DISPLAY", "XAUTHORITY", "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME", "XDG_CACHE_HOME",
                   "PSYCHE_N8N_TEXTGENHUB", "PSYCHE_N8N_TEXTGENHUB_UNATTENDED", "PSYCHE_CLOUD_PROCESSING_ALLOWED",
                   "PSYCHE_TEXTGENHUB_SESSION", "PSYCHE_TEXTGENHUB_TYPING_SPEED",
                   "PSYCHE_EVAL_CONSECUTIVE_FAILURE_LIMIT", "PSYCHE_RESTRICTED_BETA"}
        if deepseek.authorize_run(run_id, "eval-" + suite, TARGET):
            allowed.update({"DEEPSEEK_API_KEY", "PSYCHE_N8N_LIVE"})
        env = {k: v for k, v in os.environ.items() if k.upper() in allowed or k.upper().startswith("TEXTGENHUB_")}
        env["PYTHONPATH"] = str(ROOT / "src")
        env.update({"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "PSYCHE_EVAL_LIVE": "0"})
        # Raw child output, including any browser subprocess output, is never
        # included in n8n. Only the validated, minimized checkpoint is read.
        process = subprocess.run([sys.executable, str(Path(__file__).resolve()), "worker", "--suite", suite,
                                  "--run-id", run_id, "--index", str(index)],
                                 cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, timeout=REDUCED_TIMEOUT if m.get("verification_scope") == "reduced" else 7200, check=False)
        require(process.returncode == 0, "evaluation_worker_failed")
        row = clean_case(read(file), run_id, index)
        require(row["status"] in {"completed", "failed"})
    return {"suite": suite, "run_id": run_id, "index": index, "status": row["status"]}


def finalize(suite, run_id):
    with browser_gate(claim_path()):
        return _finalize(suite, run_id)


def _finalize(suite, run_id):
    from integrations.n8n.connectors import monitoring_deepseek as deepseek
    if not deepseek.authorize_run(run_id, "eval-" + suite, TARGET):
        authorize()
    path, m = validate_manifest(suite, run_id, active=True)
    if suite == "longitudinal-r4":
        from integrations.n8n.connectors import monitoring_retrieval as retrieval
        require(retrieval.model_digest() == m["model_sha256"], "embedding_model_changed")
    from integrations.n8n.connectors import monitoring_evaluation_controls as controls
    report = project(suite, run_id, terminal=True)
    reason = controls.stop_reason(report["cases"], threshold=controls.configured_threshold())
    if reason:
        controls.trip(claim_path(), reason, run_id)
    benchmark.atomic_json(path / "report.json", report)
    if all(may_continue(row) for row in report["cases"]):
        claim_path().unlink()
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "case", "worker", "finalize"))
    parser.add_argument("--suite", choices=sorted(ALL_SUITE_COUNTS), required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--index", type=int)
    parser.add_argument("--scope", choices=("full", "reduced"), default="full")
    args = parser.parse_args()
    try:
        logging.disable(logging.CRITICAL)
        if args.action == "prepare":
            result = prepare(args.suite, args.run_id, args.scope)
        elif args.action == "case":
            result = run_case(args.suite, args.run_id, args.index)
        elif args.action == "worker":
            worker(args.suite, args.run_id, args.index)
            result = {}
        else:
            result = finalize(args.suite, args.run_id)
        print(json.dumps(result, allow_nan=False))
        return 0
    except Exception:
        print('{"error":"native_model_evaluation_unavailable_or_failed"}')
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

