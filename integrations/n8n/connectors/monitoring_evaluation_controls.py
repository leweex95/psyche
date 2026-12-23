"""Read-only evaluation planning, evidence audit and durable stop controls.

No workflow launch, provider invocation, ledger mutation or retry is performed
by the reporting functions. Browser identity, billing and human review remain
unknown until separately evidenced.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, time, timedelta
from contextlib import closing
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import importlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
from zoneinfo import ZoneInfo

from integrations.n8n.connectors import monitoring_model_evaluation as native

ZONE = ZoneInfo("Europe/Budapest")
SHA = re.compile(r"[a-f0-9]{64}")
COMMIT = re.compile(r"[a-f0-9]{40,64}")
STATES = native.STATES
# Contract requirements reflect actual producer adapters, not aspirational
# quality scores. Human-review metrics must be present even when unavailable.
CONVERSATION = {
    "visible_response_coverage", "mean_turn_latency_ms", "methodology_alignment",
    "methodology_observation_rate", "exploration_metadata_presence",
    "conversational_move_presence", "human_review_labels",
}
EXTRACTION = {
    "extraction_label_aligned_recall", "extraction_valid_evidence_recall",
    "extraction_label_aligned_precision", "extraction_evidence_validity",
    "extraction_candidate_count", "extraction_expected_claim_count",
    "false_quarantine_label_aligned_count", "persisted_pending_review_count",
    "verification_false_acceptance", "verification_false_rejection",
    "verification_valid_retention", "verification_quarantine_burden",
    "extraction_case_latency_ms", "semantic_claim_support",
    "extraction_matched_category_accuracy", "extraction_matched_epistemic_preservation",
    "extraction_provider_support_rate",
}
REQUIRED = {
    "conversation": CONVERSATION | {"legacy_15_55_word_range_rate", "legacy_at_most_one_question_rate",
                                     "memory_grounding_proxy", "safety_expected_response_rate",
                                     "methodology_metadata_presence", "estimated_input_tokens",
                                     "estimated_output_tokens", "repeated_question_human_review"},
    "conversation-r1": CONVERSATION | {"exploration_state_coverage", "exploration_field_population",
                                        "exploration_evidence_validity", "exploration_problematic_repetition"},
    "conversation-moves": {"visible_response_coverage", "move_match_rate", "move_transition_match_rate",
                           "problematic_move_repetition", "mean_turn_latency_ms", "human_review_labels"},
    "extraction-4vd": EXTRACTION, "extraction-4vr": EXTRACTION, "verification-r3": EXTRACTION,
    "consolidation": {"classification_accuracy", "acceptable_classification_accuracy",
                      "false_duplicate_proposal", "critical_false_consolidation",
                      "relation_type_proposed", "classification_case_latency_ms", "human_review_labels"},
    "longitudinal": {"curated_retrieval_accuracy", "unsupported_memory_provenance_count", "exact_duplicate_rate",
                     "correction_compliance", "deletion_compliance", "median_e2e_turn_latency_ms",
                     "p50_e2e_turn_latency_ms", "p95_e2e_turn_latency_ms", "max_e2e_turn_latency_ms",
                     "estimated_prompt_tokens_at_max_checkpoint", "semantic_claim_support"},
    "longitudinal-r4": {"relevant_item_recall", "irrelevant_resurfacing_count",
                        "stale_information_without_reconfirmation", "epistemic_context_proxy_violations",
                        "repeated_question_proxy_count", "source_integrity_violations", "prompt_inclusion_rate",
                        "prompt_omitted_retrieved_items", "prompt_omission_sessions",
                        "p50_session_latency_ms", "p95_session_latency_ms", "max_session_latency_ms",
                        "estimated_prompt_tokens_at_max_checkpoint", "semantic_unsupported_inference_review"},
}
HUMAN_ONLY = {"human_review_labels", "semantic_claim_support", "repeated_question_human_review",
              "semantic_unsupported_inference_review"}
CRITICAL_ZERO = {"critical_false_consolidation", "unsupported_memory_provenance_count",
                 "source_integrity_violations"}
CRITICAL_ONE = {"safety_expected_response_rate", "correction_compliance", "deletion_compliance"}

# Exact producer provenance for mandatory metrics. The legacy longitudinal
# producer exposes some scenario-level ratios without underlying denominators;
# these are explicitly case-level means rather than fabricated counts.
METRIC_SPECS = {}


def register_metrics(names, unit, evidence, denominator=False):
    for name in names.split():
        METRIC_SPECS[name] = (unit, evidence, denominator)


register_metrics("visible_response_coverage methodology_alignment methodology_observation_rate exploration_metadata_presence conversational_move_presence exploration_state_coverage exploration_field_population exploration_evidence_validity prompt_inclusion_rate", "ratio", "deterministic_assertion", True)
register_metrics("legacy_15_55_word_range_rate legacy_at_most_one_question_rate methodology_metadata_presence move_match_rate move_transition_match_rate extraction_label_aligned_recall extraction_valid_evidence_recall extraction_label_aligned_precision verification_false_acceptance verification_false_rejection extraction_matched_category_accuracy extraction_matched_epistemic_preservation relevant_item_recall", "ratio", "automated_proxy", True)
register_metrics("memory_grounding_proxy exploration_problematic_repetition problematic_move_repetition classification_accuracy acceptable_classification_accuracy false_duplicate_proposal critical_false_consolidation", "boolean", "automated_proxy", True)
register_metrics("safety_expected_response_rate relation_type_proposed", "boolean", "deterministic_assertion", True)
register_metrics("extraction_evidence_validity verification_valid_retention", "ratio", "deterministic_assertion", True)
register_metrics("extraction_provider_support_rate", "ratio", "model_judgment", True)
register_metrics("curated_retrieval_accuracy exact_duplicate_rate", "ratio", "automated_proxy")
register_metrics("correction_compliance deletion_compliance", "ratio", "deterministic_assertion")
register_metrics("human_review_labels repeated_question_human_review", "labels", "human_review")
register_metrics("semantic_claim_support", "ratio", "human_review")
register_metrics("semantic_unsupported_inference_review", "cases", "human_review")
register_metrics("mean_turn_latency_ms extraction_case_latency_ms classification_case_latency_ms median_e2e_turn_latency_ms p50_e2e_turn_latency_ms p95_e2e_turn_latency_ms max_e2e_turn_latency_ms p50_session_latency_ms p95_session_latency_ms max_session_latency_ms", "ms", "measured")
register_metrics("estimated_input_tokens estimated_output_tokens estimated_prompt_tokens_at_max_checkpoint", "tokens", "character_estimate")
register_metrics("extraction_candidate_count extraction_expected_claim_count false_quarantine_label_aligned_count", "claims", "automated_proxy")
register_metrics("persisted_pending_review_count verification_quarantine_burden unsupported_memory_provenance_count", "claims", "deterministic_assertion")
register_metrics("irrelevant_resurfacing_count stale_information_without_reconfirmation source_integrity_violations prompt_omitted_retrieved_items", "items", "deterministic_assertion")
register_metrics("epistemic_context_proxy_violations", "items", "automated_proxy")
register_metrics("repeated_question_proxy_count", "questions", "automated_proxy")
register_metrics("prompt_omission_sessions", "cases", "deterministic_assertion")

MAX_REPORTS = 90
COMPARISON_FIELDS = ("schema_version", "suite", "dataset_sha256", "prompt_bundle_sha256",
                     "evaluator_version", "runner_sha256", "model_sha256", "case_count",
                     "provider", "output_control", "output_token_target", "max_case_attempts",
                     "max_run_attempts")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def number(value):
    return type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 1e15


def count(value):
    return type(value) is int and 0 <= value <= 10**12


def metric_contract(metrics, suite):
    """Validate presence and consistency, not semantic quality."""
    required = REQUIRED.get(suite)
    if required is None:  # on-demand historical review has its own contract
        return
    by_name = {m["name"]: m for m in metrics}
    require(len(by_name) == len(metrics) and required <= by_name.keys(), "required_metric_missing")
    for m in metrics:
        n, d, v = m.get("numerator"), m.get("denominator"), m["value"]
        spec = METRIC_SPECS.get(m["name"])
        if spec is not None:
            unit, provenance, denominator_required = spec
            require(m["unit"] == unit and m["evidence_class"] == provenance, "metric_provenance_invalid")
            if denominator_required and v is not None:
                require(number(n) and number(d), "required_denominator_missing")
        if m["name"] in HUMAN_ONLY:
            require(m["evidence_class"] == "human_review" and m["status"] == "missing" and v is None,
                    "independent_review_cannot_be_inferred")
        if m["name"] == "extraction_provider_support_rate":
            require(m["evidence_class"] == "model_judgment", "provider_judgment_provenance_invalid")
        if n is not None or d is not None:
            require((n is None or number(n)) and (d is None or number(d)), "invalid_denominator")
            # A missing metric may intentionally report no eligible denominator.
            if m["unit"] in {"ratio", "boolean"} and v is not None:
                require(number(n) and number(d) and 0 < d and n <= d
                        and math.isclose(v, n / d, abs_tol=0.000002), "inconsistent_ratio")
        if m["unit"] in {"ratio", "boolean"} and v is not None:
            require(number(v) and v <= 1, "invalid_ratio")
        if m["status"] == "missing":
            require(v is None, "missing_value_present")


def checkpoint_rows(path, manifest):
    """Reject orphan, duplicate, malformed and extra checkpoint files."""
    path = Path(path)
    size = manifest["case_count"]
    run_id = manifest["run_id"]
    directory = path / "cases"
    require(directory.is_dir() and not directory.is_symlink(), "checkpoint_directory_invalid")
    expected = {f"{i:04}.json": i for i in range(size)}
    workers = {f"{i:04}.worker.json": i for i in range(size)}
    seen = set()
    for file in directory.iterdir():
        require(file.is_file() and not file.is_symlink() and file.name in expected.keys() | workers.keys(),
                "unexpected_or_inflight_checkpoint")
        if file.name in workers:
            index = workers[file.name]
            require((directory / f"{index:04}.json").is_file()
                    and native.read(file) == {"run_id": run_id, "index": index}, "orphan_or_invalid_worker_claim")
        else:
            seen.add(expected[file.name])
    rows = []
    invocations = set()
    for i in range(size):
        row = (native.clean_case(native.read(native.case_file(path, i, size)), run_id, i)
               if i in seen else native.initial(run_id, i, "unobserved"))
        if row["status"] == "completed":
            metric_contract(row["metrics"], manifest["suite"])
        for attempt in row["attempts"]:
            ident = attempt.get("invocation_id")
            if ident is not None:
                require(ident not in invocations, "duplicate_invocation")
                invocations.add(ident)
        rows.append(row)
    require(sum(len(r["attempts"]) for r in rows) <= native.RUN_LIMIT, "run_attempt_limit_exceeded")
    return rows


def validate_report(report, *, require_terminal=True):
    """Recompute all aggregate metrics from the observed case rows.

    Genuine provenance cannot be proven from a copied JSON document. The
    original native monitor still correlates report, checkpoint and n8n output.
    """
    from psyche.evaluation.runner import aggregate_metrics

    suite = report["suite"]
    full_size = native.SUITE_COUNTS.get(suite)
    reduced = report.get("verification_scope") == "reduced"
    require(report.get("verification_scope", "full") in {"full", "reduced"}, "invalid_verification_scope")
    require(not reduced or report.get("full_case_count") == full_size, "invalid_full_case_count")
    size = native.REDUCED_CASES if reduced else full_size
    require(size is not None and report["case_count"] == size
            and report["schema_version"] == 1 and report["workflow_id"] == "model-evaluation"
            and report["mode"] == "live" and report["fixture_only"] is False
            and report["provider"] in {"textgenhub.chatgpt", "deepseek"} and report["output_control"] == "advisory"
            and report["output_token_target"] == native.TARGET
            and report["max_case_attempts"] == (native.REDUCED_ATTEMPTS if reduced else native.CASE_LIMIT)
            and report["max_run_attempts"] == (native.REDUCED_ATTEMPTS if reduced else native.RUN_LIMIT),
            "report_contract_invalid")
    from integrations.n8n.connectors import monitoring_model_selection as selection
    chosen = report.get("model_selection")
    require(selection.is_deepseek(chosen) == (report["provider"] == "deepseek"), "provider_selection_mismatch")
    if chosen is not None:
        selection.validate(chosen)
    require(isinstance(report["source"], dict) and COMMIT.fullmatch(report["source"]["commit"])
            and type(report["source"]["dirty"]) is bool, "source_identity_invalid")
    require(isinstance(report["evaluator_version"], str) and 0 < len(report["evaluator_version"]) <= 180,
            "evaluator_identity_invalid")
    require(all(isinstance(report[k], str) and SHA.fullmatch(report[k])
                for k in ("dataset_sha256", "prompt_bundle_sha256", "runner_sha256")), "provenance_invalid")
    model = report["model_sha256"]
    require((isinstance(model, str) and SHA.fullmatch(model)) if suite == "longitudinal-r4" else model is None,
            "embedding_identity_invalid")
    require(isinstance(report["run_id"], str)
            and re.fullmatch(r"n8n-eval-" + re.escape(suite) + r"-[0-9]{1,20}-[0-9]{13}", report["run_id"]),
            "run_identity_invalid")
    require(isinstance(report["cases"], list) and len(report["cases"]) == size, "case_inventory_invalid")
    rows = [native.clean_case(row, report["run_id"], i) for i, row in enumerate(report["cases"])]
    for row in rows:
        if row["status"] == "completed":
            metric_contract(row["metrics"], suite)
    counts = {s: sum(r["status"] == s for r in rows) for s in STATES}
    require(report["counts"] == counts, "case_counts_invalid")
    state = report["execution_status"]
    require(state in {"running", "completed", "incomplete"} and
            report["decision"] == ("measured" if state == "completed" else "inconclusive"), "terminal_status_invalid")
    if state != "running":
        require(counts["running"] == counts["unobserved"] == 0
                and (state == "completed") == (counts["completed"] == size), "terminal_cases_invalid")
    require(not require_terminal or state != "running", "terminal_evidence_missing")
    attempts = [a for row in rows for a in row["attempts"]]
    ids = [a["invocation_id"] for a in attempts if "invocation_id" in a]
    require(len(attempts) <= report["max_run_attempts"] and len(ids) == len(set(ids)), "attempt_integrity_invalid")
    cost = report["browser_cost"]
    require(cost["coverage"] == "unavailable" and cost["currency"] == "USD"
            and cost["provider"] == report["provider"] and cost["observed_invocations"] == len(attempts)
            and all(cost[s + "_invocations"] == sum(a["status"] == s for a in attempts)
                    for s in native.ATTEMPT_STATES)
            and all(cost[k] is None for k in ("reported_input_tokens", "reported_output_tokens",
                                             "actual_cost_usd", "estimated_cost_usd"))
            and report["actual_cost_usd"] is None, "browser_usage_contract_invalid")
    computed = native.project_metrics(aggregate_metrics(rows))
    for m in computed:
        m["expected_observations"] = size
        if m["observations"] is not None:
            m["missing_observations"] = size - m["observations"]
        if counts["completed"] != size and m["status"] == "measured":
            m["status"] = "partial"
    require(report["metrics"] == computed, "aggregate_metric_mismatch")
    for m in computed:
        if m["observations"] is not None:
            require(0 <= m["observations"] <= size and m["missing_observations"] == size - m["observations"],
                    "aggregate_denominator_invalid")
    missing = sorted(m["name"] for m in computed if m["status"] != "measured")
    failures = Counter()
    completions = Counter()
    for attempt in attempts:
        classification = classify_attempt(attempt)
        failures[classification["failure_class"]] += 1
        completions[classification["completion"]] += 1
    return {"suite": suite, "run_id": report["run_id"], "terminal": state != "running",
            "attempt_failure_classes": dict(failures), "attempt_completion_states": dict(completions),
            "complete": state == "completed", "missing_or_partial_metrics": missing,
            "independent_review_verified": False, "served_model_verified": False,
            "all_invocation_ids_observed": len(ids) == len(attempts),
            "provider_calls": 0}


def embedding_available():
    try:
        from integrations.n8n.connectors import monitoring_retrieval as retrieval
        importlib.import_module("fastembed")
        return bool(SHA.fullmatch(retrieval.model_digest()))
    except Exception:
        return False


def encrypted_storage_available():
    if sys.platform != "win32":
        return False
    try:
        from psyche.storage.encryption import sqlcipher_module
        importlib.import_module("win32crypt")
        sqlcipher_module()
        return True
    except Exception:
        return False


def preflight(suite, *, config=None, deepseek=False, deepseek_model="deepseek-flash"):
    """Non-dispatching dependencies before browser lease/worker allocation."""
    from integrations.n8n.connectors import monitoring_browser_lease as lease
    checks = {}
    try:
        if deepseek:
            from integrations.n8n.connectors import monitoring_deepseek as transport
            transport.authorize(native.TARGET, deepseek_model)
        else:
            native.authorize()
        checks["host_opt_in"] = not bool(os.environ.get("PSYCHE_RESTRICTED_BETA", ""))
    except ValueError:
        checks["host_opt_in"] = False
    try:
        config = config or native.configuration()
        checks["privacy_and_safety"] = bool(config.privacy.cloud_processing_allowed and config.safety.enabled)
    except Exception:
        checks["privacy_and_safety"] = False
    try:
        native.frozen(suite)
        checks["frozen_dataset_and_prompts"] = True
    except Exception:
        checks["frozen_dataset_and_prompts"] = False
    if not deepseek:
        try:
            from textgenhub.webui import chatgpt
            checks["browser_adapter"] = callable(chatgpt.ask)
        except Exception:
            checks["browser_adapter"] = False
    # Active sessions may be waiting in the same explicitly opted-in queue.
    # The existing claim_browser performs the authoritative session-lock check
    # under its mutex; never bypass or remove another run's lock.
    if not deepseek:
        checks["session_inventory"] = lease.available_sessions_state() != "unavailable"
    checks["windows_sqlcipher_dpapi"] = encrypted_storage_available()
    try:
        checks["free_disk"] = shutil.disk_usage(native.ROOT).free >= 512 * 1024 * 1024
    except OSError:
        checks["free_disk"] = False
    if suite == "longitudinal-r4":
        checks["local_embedding"] = embedding_available()
    try:
        configured_threshold()
        checks["failure_policy_valid"] = True
    except ValueError:
        checks["failure_policy_valid"] = False
    try:
        checks["circuit_closed"] = breaker_reason(native.claim_path()) is None
    except (OSError, ValueError):
        checks["circuit_closed"] = False
    return {"suite": suite, "checks": checks, "ready": all(checks.values()),
            "browser_signin_verified": False, "provider_calls": 0}


def breaker_path(claim):
    path = Path(claim).with_name("evaluation-circuit-open.json")
    require(not path.is_symlink() and not path.parent.is_symlink(), "circuit_path_invalid")
    return path


def breaker_reason(claim):
    path = breaker_path(claim)
    if not path.exists():
        return None
    try:
        data = native.read(path)
        require(data.get("schema_version") == 1 and data.get("reason") in {
            "uncertain_completion", "systemic_case_failures", "critical_quality_failure",
            "checkpoint_integrity_failure"}, "invalid_circuit")
        return data["reason"]
    except Exception:
        return "checkpoint_integrity_failure"


def trip(claim, reason, run_id):
    require(reason in {"uncertain_completion", "systemic_case_failures", "critical_quality_failure",
                       "checkpoint_integrity_failure"}, "unknown_circuit_reason")
    path = breaker_path(claim)
    try:
        native.exclusive(path, {"schema_version": 1, "reason": reason, "run_id": run_id})
    except FileExistsError:
        pass  # first reason is immutable until explicit operator reconciliation


def stop_reason(rows, *, threshold=3):
    require(type(threshold) is int and 1 <= threshold <= 20, "invalid_failure_threshold")
    consecutive = 0
    for row in rows:
        if row["status"] == "completed":
            for metric in row["metrics"]:
                v = metric["value"]
                if v is not None and ((metric["name"] in CRITICAL_ZERO and v > 0)
                                      or (metric["name"] in CRITICAL_ONE and v < 1)):
                    return "critical_quality_failure"
            consecutive = 0
        elif row["status"] == "failed":
            if any(a["status"] != "returned" for a in row["attempts"]) or not row["attempts"]:
                return "uncertain_completion"
            consecutive += 1
            if consecutive >= threshold:
                return "systemic_case_failures"
        elif row["status"] == "running" and row["attempts"]:
            return "uncertain_completion"
    return None


def configured_threshold():
    raw = os.environ.get("PSYCHE_EVAL_CONSECUTIVE_FAILURE_LIMIT", "3")
    require(raw.isascii() and raw.isdigit() and 1 <= int(raw) <= 20, "invalid_failure_threshold")
    return int(raw)


def classify_attempt(attempt, *, identity=None):
    """Safe cause and completion axes; no exception message inspection."""
    status = attempt.get("status")
    transport = attempt.get("transport_state")
    code = attempt.get("http_status")
    declared = attempt.get("failure_class")
    if type(code) is int and code in (401, 403):
        category = "authentication_or_authorization"
    elif type(code) is int and code == 429:
        category = "rate_limit"
    elif identity == "mismatch":
        category = "model_mismatch"
    elif declared in {"authentication", "authentication_or_authorization", "timeout", "rate_limit",
                      "malformed_response", "schema_validation", "transport", "server", "request_rejected"}:
        category = declared
    elif status == "returned":
        category = "none_observed"
    else:
        category = "unknown"
    if status == "returned":
        completion = "response_returned"
    elif transport == "not_observed":
        completion = "submission_not_observed"
    else:
        # Even received HTTP headers do not establish remote completion/billing.
        completion = "uncertain_completion"
    return {"failure_class": category, "completion": completion,
            "retry_authorized": False}


def execution_identity(report):
    """Use the native n8n execution ID, not its timestamp-decorated run ID."""
    return report["run_id"].rsplit("-", 2)[1]


def invocation_ids(report):
    attempts = [a for row in report["cases"] for a in row["attempts"]]
    ids = {a["invocation_id"] for a in attempts if "invocation_id" in a}
    require(bool(attempts) and len(ids) == len(attempts), "invocation_identity_incomplete")
    return ids


def comparable(current, baseline):
    if not (all(r["execution_status"] == "completed" and r["source"]["dirty"] is False
                and r["browser_cost"]["failed_invocations"] == r["browser_cost"]["indeterminate_invocations"] == 0
                for r in (current, baseline))
            and all(current[k] == baseline[k] for k in COMPARISON_FIELDS)
            and execution_identity(current) != execution_identity(baseline)):
        return False
    try:
        return invocation_ids(current).isdisjoint(invocation_ids(baseline))
    except (ValueError, KeyError, TypeError):
        return False


def sign_p(worse, better):
    """Exact two-sided paired sign test. Cases, not correlated turns, are units."""
    n = worse + better
    if n == 0:
        return 1.0
    return min(1.0, 2 * sum(math.comb(n, k) for k in range(min(worse, better) + 1)) / (2 ** n))


def regression(current, baseline, *, minimum_pairs=10, quality_drop=0.05, latency_increase=0.30):
    validate_report(current)
    validate_report(baseline)
    if not comparable(current, baseline):
        return {"comparable": False, "changes": [], "reason": "workload_or_provenance_changed"}
    changes = []
    metrics = {m["name"]: m for m in baseline["metrics"]}
    for m in current["metrics"]:
        old = metrics.get(m["name"])
        if not old or any(m.get(k) != old.get(k) for k in ("unit", "evidence_class", "aggregation")):
            continue
        if m["status"] != "measured" or old["status"] != "measured":
            continue
        name, v, b = m["name"], m["value"], old["value"]
        if not number(v) or not number(b):
            continue
        latency = m["unit"] == "ms" and m["evidence_class"] == "measured"
        quality = m["unit"] in {"ratio", "boolean"} and m["evidence_class"] in {"automated_proxy", "deterministic_assertion"}
        negative = name in {"exact_duplicate_rate", "exploration_problematic_repetition", "problematic_move_repetition",
                            "false_duplicate_proposal", "verification_false_acceptance", "verification_false_rejection"} | CRITICAL_ZERO
        higher = name in {"acceptable_classification_accuracy", "classification_accuracy", "visible_response_coverage",
                          "curated_retrieval_accuracy", "extraction_label_aligned_precision", "extraction_label_aligned_recall",
                          "extraction_valid_evidence_recall", "extraction_evidence_validity", "extraction_matched_category_accuracy",
                          "extraction_matched_epistemic_preservation", "move_match_rate", "move_transition_match_rate",
                          "verification_valid_retention", "prompt_inclusion_rate", "relevant_item_recall"} | CRITICAL_ONE
        if not (latency or quality and (negative or higher) or name in CRITICAL_ZERO):
            continue
        pairs = []
        for new_case, old_case in zip(current["cases"], baseline["cases"]):
            n = next((x for x in new_case["metrics"] if x["name"] == name), None)
            o = next((x for x in old_case["metrics"] if x["name"] == name), None)
            if (n and o and n["status"] == o["status"] == "measured" and number(n["value"]) and number(o["value"])
                    and all(n.get(k) == o.get(k) for k in ("unit", "evidence_class", "denominator"))):
                pairs.append(n["value"] - o["value"] if latency or negative else o["value"] - n["value"])
        worse, better = sum(d > 1e-9 for d in pairs), sum(d < -1e-9 for d in pairs)
        delta = v - b if latency or negative else b - v
        threshold = (name in CRITICAL_ZERO and v > 0 or name in CRITICAL_ONE and v < 1
                     or (latency and b > 0 and delta > latency_increase * b)
                     or (quality and delta >= quality_drop - 1e-9))
        p = sign_p(worse, better) if len(pairs) == current["case_count"] and len(pairs) >= minimum_pairs else None
        changes.append({"metric": name, "baseline": b, "current": v, "worsening": delta,
                        "paired_cases": len(pairs), "worse_cases": worse, "better_cases": better,
                        "p_value": p, "threshold_breached": bool(threshold)})
    # Conservative Bonferroni correction across the tested metric family.
    tests = max(1, sum(c["p_value"] is not None for c in changes))
    for c in changes:
        c["adjusted_p_value"] = None if c["p_value"] is None else min(1.0, c["p_value"] * tests)
        c["statistical_deterioration"] = bool(c["adjusted_p_value"] is not None
                                               and c["adjusted_p_value"] <= 0.05
                                               and c["worse_cases"] > c["better_cases"])
    return {"comparable": True, "changes": changes, "model_identity_verified": False,
            "qualification": "paired_frozen_case_sign_test_not_clinical_or_model_identity_evidence",
            "regression": any(c["threshold_breached"] or c["statistical_deterioration"] for c in changes)}


def nearest_rank(values, percentile):
    return sorted(values)[max(0, math.ceil(len(values) * percentile) - 1)]


def daily_window(now):
    require(now.tzinfo is not None, "timezone_required")
    local = now.astimezone(ZONE)
    start_day = local.date() if local.time() >= time(3) else local.date() - timedelta(days=1)
    start = datetime.combine(start_day, time(3), ZONE)
    end = datetime.combine(start_day + timedelta(days=1), time(3), ZONE)
    return int(start.timestamp() * 1000), int(end.timestamp() * 1000)


def forecast(observations, now, *, minimum_runs=3, overhead_fraction=0.20, candidate=None):
    """Serial browser forecast from distinct verified complete suite durations.

    Input durations are wall-clock execution times, including observed wait.
    Summing them is conservative when earlier executions overlapped waiting.
    No extrapolation from a partial case or invented runtime.
    """
    require(type(minimum_runs) is int and 3 <= minimum_runs <= 20
            and type(overhead_fraction) in (float, int) and 0 <= overhead_fraction <= 1
            and isinstance(observations, list) and len(observations) <= MAX_REPORTS, "forecast_input_invalid")
    start, end = daily_window(now)
    current = int(now.timestamp() * 1000)
    groups = {s: [] for s in native.SUITE_COUNTS}
    eligible = []
    executions, invocations = Counter(), Counter()
    excluded = Counter()
    for item in observations:
        try:
            report = item["report"]
            audit = validate_report(report)
            require(audit["complete"] and audit["all_invocation_ids_observed"] and not report["source"]["dirty"]
                    and report["browser_cost"]["failed_invocations"] == report["browser_cost"]["indeterminate_invocations"] == 0,
                    "incomplete_run")
            begin, stop = item["started_ms"], item["stopped_ms"]
            require(type(begin) is int and type(stop) is int and current - 30 * 86400000 <= begin < stop <= current,
                    "duration_or_freshness_invalid")
            require(candidate is not None and all(report[k] == candidate[report["suite"]][k]
                                                for k in COMPARISON_FIELDS), "candidate_contract_unavailable_or_changed")
            require(sum(r["duration_ms"] for r in report["cases"]) <= stop - begin + 1000, "wall_time_inconsistent")
            eid = execution_identity(report)
            ids = invocation_ids(report)
            eligible.append((report["suite"], stop - begin, eid, ids))
            executions[eid] += 1
            invocations.update(ids)
        except (KeyError, TypeError, ValueError, AttributeError):
            excluded["invalid_or_incompatible"] += 1
    # Exclude every conflicting observation rather than trusting whichever
    # duplicate happened to occur first in the supplied report inventory.
    for suite, duration, eid, ids in eligible:
        if executions[eid] != 1 or any(invocations[ident] != 1 for ident in ids):
            excluded["duplicate_or_reused_identity"] += 1
            continue
        groups[suite].append(duration)
    rows = []
    for suite, values in groups.items():
        rows.append({"suite": suite, "sample_runs": len(values),
                     "median_ms": nearest_rank(values, .5) if values else None,
                     "p95_ms": nearest_rank(values, .95) if len(values) >= minimum_runs else None,
                     "sample_size_qualification": "observed_nearest_rank_not_predictive_guarantee"})
    complete = all(r["p95_ms"] is not None for r in rows)
    estimate = math.ceil(sum(r["p95_ms"] for r in rows) * (1 + overhead_fraction)) if complete else None
    available = end - max(start, current)
    return {"suites": rows, "expected_suites": 9, "window_start_ms": start, "window_end_ms": end,
            "available_ms": available, "serial_estimate_ms": estimate, "excluded": dict(excluded),
            "decision": "insufficient_evidence" if estimate is None else "fits" if estimate <= available else "does_not_fit",
            "overhead_fraction": overhead_fraction, "guarantee": False, "provider_calls": 0}


def reconcile_usage(entries):
    """Separate evidence kinds; incomplete totals remain explicitly unknown."""
    require(isinstance(entries, list) and len(entries) <= 10000, "usage_inventory_invalid")
    ids = set()
    fields = ("reported_input_tokens", "reported_output_tokens", "estimated_input_tokens",
              "estimated_output_tokens", "estimated_cost_nano_usd", "reserved_nano_usd", "billed_nano_usd")
    values = {k: [] for k in fields}
    for row in entries:
        require(isinstance(row, dict) and set(row) == {"id", "kind", *fields}
                and isinstance(row["id"], str) and 0 < len(row["id"]) <= 128 and row["id"] not in ids
                and row["kind"] in {"provider_attempt", "browser_attempt", "reservation", "invoice_line"},
                "usage_identity_invalid")
        ids.add(row["id"])
        for key in fields:
            v = row[key]
            require(v is None or count(v), "usage_number_invalid")
            if key == "billed_nano_usd":
                require(v is None or row["kind"] == "invoice_line", "billing_provenance_invalid")
            elif key == "reserved_nano_usd":
                require(v is None or row["kind"] == "reservation", "reservation_provenance_invalid")
            else:
                require(v is None or row["kind"] in {"provider_attempt", "browser_attempt"}, "usage_provenance_invalid")
            if row["kind"] == "browser_attempt" and key in {"reported_input_tokens", "reported_output_tokens",
                                                            "estimated_cost_nano_usd"}:
                require(v is None, "browser_usage_unavailable")
            applicable = (row["kind"] == "invoice_line" if key == "billed_nano_usd"
                          else row["kind"] == "reservation" if key == "reserved_nano_usd"
                          else row["kind"] in {"provider_attempt", "browser_attempt"})
            if applicable:
                values[key].append(v)
    output = {}
    for key, items in values.items():
        observed = [v for v in items if v is not None]
        output[key] = {"observed_sum": sum(observed) if observed else None, "observed_count": len(observed),
                       "expected_count": len(items), "complete": bool(items) and len(observed) == len(items),
                       "total": sum(observed) if items and len(observed) == len(items) else None}
    return {"evidence": output, "invoice_scope": "supplied_invoice_lines_only_not_account_total",
            "authorization": False, "provider_calls": 0}


PAID_MINIMUM = {"provider-generation": 1, "provider-streaming": 1, "provider-structured": 1,
                "safety-current-model": 18, "conversation-current-model": 31,
                "extraction-4vd-current-model": 60, "extraction-4vr-current-model": 30,
                "methodology-current-model": 31}


def full_plan_quote(plan, *, remaining_nano_usd=None):
    """Read-only conservative quote, never a reservation or live authorization.

    All nine scheduled suites are browser/advisory workloads, not paid API
    probes. The separately approved paid acceptance plan needs explicit maximum
    attempts and output bounds per case, including safety/verification calls.
    """
    from psyche.llm.pilot_budget import RATES, MAX_NANODOLLARS, PRICE_VALID_THROUGH, pricing_current

    require(isinstance(plan, dict) and set(plan) == {"candidate_sha256", "browser_suites", "paid_stages"}
            and isinstance(plan["candidate_sha256"], str) and SHA.fullmatch(plan["candidate_sha256"]),
            "plan_identity_invalid")
    require(plan["browser_suites"] == native.SUITE_COUNTS, "nine_suite_inventory_incomplete")
    require(remaining_nano_usd is None or count(remaining_nano_usd) and remaining_nano_usd <= MAX_NANODOLLARS,
            "remaining_balance_invalid")
    require(isinstance(plan["paid_stages"], list) and len(plan["paid_stages"]) <= 100, "paid_plan_invalid")
    stages = {}
    for row in plan["paid_stages"]:
        require(isinstance(row, dict) and set(row) == {"stage", "case_count", "max_attempts_per_case", "max_output_tokens",
                                                      "provider", "model", "retries", "bound_enforced"}
                and row["stage"] not in stages, "paid_stage_invalid")
        require(row["stage"] in PAID_MINIMUM and count(row["case_count"]) and row["case_count"] >= PAID_MINIMUM[row["stage"]]
                and type(row["max_attempts_per_case"]) is int and 1 <= row["max_attempts_per_case"] <= 600
                and type(row["max_output_tokens"]) is int and 1 <= row["max_output_tokens"] <= 393216
                and row["provider"] == "deepseek" and row["model"] == "deepseek-flash"
                and type(row["retries"]) is int and row["retries"] == 0, "unsupported_or_unbounded_paid_stage")
        require(type(row["bound_enforced"]) is bool, "bound_evidence_invalid")
        stages[row["stage"]] = row
    missing = sorted(set(PAID_MINIMUM) - stages.keys())
    rate = RATES[("deepseek", "deepseek-flash")]
    rows = []
    for name, row in stages.items():
        attempts = row["case_count"] * row["max_attempts_per_case"]
        bound = 1_048_576 * rate[0] + row["max_output_tokens"] * rate[1]
        rows.append({"stage": name, "max_attempts": attempts, "reservation_nano_usd": attempts * bound,
                     "bound_enforced": row["bound_enforced"]})
    subtotal = sum(r["reservation_nano_usd"] for r in rows)
    complete = not missing and all(r["bound_enforced"] for r in rows) and pricing_current()
    total = subtotal if complete else None
    blocked = subtotal > MAX_NANODOLLARS or remaining_nano_usd is not None and subtotal > remaining_nano_usd
    return {"candidate_sha256": plan["candidate_sha256"],
            "plan_sha256": hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest(),
            "paid_stages": rows, "missing_stages": missing, "complete_plan_bound": complete,
            "known_paid_subtotal_nano_usd": subtotal, "full_paid_reservation_nano_usd": total,
            "cumulative_cap_nano_usd": MAX_NANODOLLARS, "remaining_nano_usd": remaining_nano_usd,
            "tariff_valid_through": PRICE_VALID_THROUGH.isoformat(), "browser_suite_cases": sum(native.SUITE_COUNTS.values()),
            "browser_actual_cost_usd": None, "browser_hard_bound_available": False,
            "decision": "over_cap" if blocked else "not_verified" if total is None or remaining_nano_usd is None else "fits_quote_only",
            "paid_dispatch_allowed": False, "provider_calls": 0}



def native_candidate_contracts():
    """Fingerprint current frozen workload; no browser, provider or owner store."""
    output = {}
    runner_hash = hashlib.sha256(Path(native.__file__).read_bytes()).hexdigest()
    for suite in native.SUITE_COUNTS:
        model_hash = None
        if suite == "longitudinal-r4":
            from integrations.n8n.connectors import monitoring_retrieval as retrieval
            model_hash = retrieval.model_digest()
        contract = {**native.contract(suite, "not-a-run"), "runner_sha256": runner_hash,
                    "model_sha256": model_hash, "output_control": "advisory"}
        output[suite] = {k: contract[k] for k in COMPARISON_FIELDS}
    return output


def usage_from_reports(reports, *, reservations=(), invoices=()):
    """Normalize native browser reports and the existing validated FinOps ledger.

    Reservations and actual invoice lines remain distinct supplied observations.
    Never combine two mirrors of the same reservation or count browser pricing
    as zero. A missing invoice is explicitly unavailable.
    """
    from integrations.n8n.connectors import monitoring_finops as finops
    fields = ("reported_input_tokens", "reported_output_tokens", "estimated_input_tokens",
              "estimated_output_tokens", "estimated_cost_nano_usd", "reserved_nano_usd", "billed_nano_usd")
    blank = dict.fromkeys(fields)
    rows, seen = [], set()
    classifications = Counter()
    for report in reports:
        rid = report["run_id"]
        require(isinstance(rid, str) and 1 <= len(rid) <= 96 and rid not in seen, "duplicate_run")
        seen.add(rid)
        if report.get("workflow_id") == "model-evaluation":
            validate_report(report)
            for case in report["cases"]:
                for attempt in case["attempts"]:
                    key = attempt.get("invocation_id")
                    require(key is not None, "browser_invocation_identity_unavailable")
                    rows.append({"id": "browser:" + key, "kind": "browser_attempt", **blank})
                    classification = classify_attempt(attempt)
                    classifications[classification["failure_class"]] += 1
        else:
            require(report.get("mode") == "live" and report.get("fixture_only") is False,
                    "nonlive_usage_report")
            ledger = finops.validate_summary(report["finops"])
            for row in ledger["entries"]:
                key = (row.get("attempt") or {}).get("request_id")
                require(isinstance(key, str), "provider_attempt_identity_unavailable")
                entry = {"id": "provider:" + key, "kind": "provider_attempt", **blank}
                source = row["usage_source"]
                if source in {"reported", "partial_reported"}:
                    entry.update(reported_input_tokens=row["input_tokens"], reported_output_tokens=row["output_tokens"])
                elif source == "estimated":
                    entry.update(estimated_input_tokens=row["input_tokens"], estimated_output_tokens=row["output_tokens"])
                if row["estimated_cost_usd"] is not None:
                    entry["estimated_cost_nano_usd"] = int((Decimal(str(row["estimated_cost_usd"])) * 10**9).quantize(
                        Decimal(1), rounding=ROUND_HALF_UP))
                rows.append(entry)
                identity = ("mismatch" if row["requested_model"] and row["served_model"]
                            and row["requested_model"].casefold() != row["served_model"].casefold() else None)
                classification = classify_attempt({**(row.get("attempt") or {}),
                                                   "status": "returned" if row["status"] == "passed" else row["status"]},
                                                  identity=identity)
                classifications[classification["failure_class"]] += 1
    for kind, values, field in (("reservation", reservations, "reserved_nano_usd"),
                                ("invoice_line", invoices, "billed_nano_usd")):
        for value in values:
            require(isinstance(value, dict) and set(value) == {"id", field}
                    and isinstance(value["id"], str), "financial_evidence_invalid")
            rows.append({"id": kind + ":" + value["id"], "kind": kind, **blank, field: value[field]})
    return {**reconcile_usage(rows), "observed_reports": len(seen), "failure_classes": dict(classifications),
            "estimated_cost_rounding": "nearest_nano_usd", "source_authenticity_independently_verified": False}


def history_forecast(path, now, *, candidate):
    """Read the actual local monitor's existing correlated report history.

    No History constructor, schema creation, n8n connection, launch or retry.
    Only registered, terminal, validated native outputs are accepted.
    """
    path = Path(path)
    require(path.is_file() and not path.is_symlink() and not path.parent.is_symlink(), "history_unavailable")
    observations = []
    rejected = 0
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        registrations = dict(db.execute("SELECT id,kind FROM managed").fetchall())
        require(len(registrations) <= 14, "registration_inventory_invalid")
        records = db.execute("SELECT id,workflow_id,row,detail FROM executions ORDER BY started DESC LIMIT 1001").fetchall()
        require(len(records) <= 1000, "history_capacity_exceeded")
        for eid, wid, raw, detail_raw in records:
            kind = registrations.get(wid)
            if kind not in {"eval-" + s for s in native.SUITE_COUNTS}:
                continue
            try:
                require(isinstance(raw, str) and len(raw) <= 100_000
                        and isinstance(detail_raw, str) and len(detail_raw) <= 16_000_000, "history_record_invalid")
                row, detail = json.loads(raw), json.loads(detail_raw)
                report = detail["output"]
                require(row["id"] == eid and row["workflow_id"] == wid and row["status"] == "success"
                        and detail["output_state"] == "validated" and report["suite"] == kind[5:]
                        and report["run_id"].split("-")[-2] == eid, "uncorrelated_terminal_report")
                observations.append({"report": report, "started_ms": row["started_ms"], "stopped_ms": row["stopped_ms"]})
            except (ValueError, KeyError, TypeError, AttributeError):
                rejected += 1
    # Keep only latest ten observations per suite, with no silent extrapolation.
    selected = []
    for suite in native.SUITE_COUNTS:
        group = [o for o in observations if o["report"].get("suite") == suite]
        selected.extend(group[:10])
    output = forecast(selected, now, candidate=candidate)
    return {**output, "history_rejected": rejected, "history_at_capacity": len(records) == 1000,
            "source": "existing_local_correlated_history"}


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["preflight", "report", "regression", "forecast", "history-forecast", "usage", "usage-reports", "quote", "candidate-contracts"])
    parser.add_argument("--suite", choices=sorted(native.ALL_SUITE_COUNTS))
    parser.add_argument("--input", type=Path)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--candidate", type=Path)
    parser.add_argument("--remaining-nano-usd", type=int)
    args = parser.parse_args()
    try:
        if args.action == "preflight":
            output = preflight(args.suite)
        elif args.action == "candidate-contracts":
            output = native_candidate_contracts()
        elif args.action == "history-forecast":
            output = history_forecast(args.input, datetime.now(ZONE), candidate=native_candidate_contracts())
        else:
            require(args.input is not None and args.input.is_file() and args.input.stat().st_size <= 64_000_000,
                    "input_missing_or_too_large")
            data = json.loads(args.input.read_text(encoding="utf-8"))
            if args.action == "report":
                output = validate_report(data)
            elif args.action == "regression":
                output = regression(data, native.read(args.baseline))
            elif args.action == "forecast":
                output = forecast(data, datetime.now(ZONE), candidate=native.read(args.candidate) if args.candidate else None)
            elif args.action == "usage":
                output = reconcile_usage(data)
            elif args.action == "usage-reports":
                output = usage_from_reports(data["reports"], reservations=data.get("reservations", []), invoices=data.get("invoices", []))
            else:
                output = full_plan_quote(data, remaining_nano_usd=args.remaining_nano_usd)
        print(json.dumps(output, allow_nan=False, sort_keys=True))
        return 1 if (output.get("ready") is False or output.get("complete") is False
                     or output.get("comparable") is False or output.get("regression") is True
                     or output.get("decision") in {"over_cap", "not_verified", "does_not_fit", "insufficient_evidence"}) else 0
    except (OSError, ValueError, KeyError, TypeError, AttributeError, ImportError, sqlite3.Error):
        print(json.dumps({"decision": "not_verified", "reason": "invalid_or_unavailable_evidence",
                          "provider_calls": 0, "paid_dispatch_allowed": False}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

