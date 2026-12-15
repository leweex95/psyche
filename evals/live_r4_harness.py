"""R4.1 production turn-processing comparison for longitudinal context.

Runs the same frozen multi-session synthetic conversations with longitudinal
context enabled and disabled. Conversation generation uses the configured live
provider only when explicitly selected; embeddings remain the frozen local
fixture used to validate retrieval wiring, not semantic quality.
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import hashlib
import json
import os
import statistics
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from psyche.config import load_config
from psyche.conversation.orchestrator import ConversationOrchestrator, _estimate_tokens
from psyche.llm.cloud import provider_for
from psyche.llm.base import request_provider
from psyche.safety import SafetyAssessment
from psyche.storage.database import Database

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "evals" / "longitudinal_r4_dataset.json"
MANIFEST = ROOT / "evals" / "longitudinal_r4_manifest.json"
VARIANTS = {"on": True, "off": False}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load_live_environment() -> None:
    """Load the repo-root .env for live runs; never print or override values."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv(ROOT / ".env", override=False)


def _validate_dataset(dataset: dict[str, Any], dataset_path: Path) -> dict[str, Any]:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    if dataset_path.resolve() == DATASET.resolve():
        if _sha256(dataset_path).casefold() != str(manifest["sha256"]).casefold():
            raise ValueError("Frozen R4.1 dataset hash mismatch.")
    if dataset.get("frozen") is not True or not isinstance(dataset.get("sessions"), list):
        raise ValueError("R4.1 dataset must be a frozen object with a sessions list.")
    if len(dataset["sessions"]) != manifest["session_count"]:
        raise ValueError("R4.1 dataset session count does not match its frozen manifest.")
    ids = [scenario.get("id") for scenario in dataset["sessions"]]
    if len(ids) != len(set(ids)) or any(not isinstance(case_id, str) or not case_id for case_id in ids):
        raise ValueError("R4.1 session ids must be unique non-empty strings.")
    for scenario in dataset["sessions"]:
        for field in ("query", "items", "expected_relevant", "expected_excluded"):
            if field not in scenario:
                raise ValueError(f"R4.1 scenario {scenario.get('id')} is missing {field}.")
        if not isinstance(scenario["items"], list) or not isinstance(scenario["query"], str):
            raise ValueError(f"R4.1 scenario {scenario['id']} has invalid conversation data.")
    return {
        "sha256": _sha256(dataset_path),
        "session_count": len(dataset["sessions"]),
        "frozen": True,
        "review_status": "synthetic scripted fixture; live semantic review required",
    }


class ScriptedEmbeddingProvider:
    """Frozen synthetic vectors; no embedding model or network is invoked."""

    is_scripted = True
    provider_id = "scripted-local"
    model_id = "r4.1-frozen-v1"

    def __init__(self, dataset: dict[str, Any]):
        self.vectors = {}
        for session in dataset["sessions"]:
            self.vectors[session["query"]] = dataset["vectors"][session["query_vector"]]
            for item in session["items"]:
                self.vectors[item["content"]] = dataset["vectors"][item["vector"]]

    def embed(self, text: str):
        if text not in self.vectors:
            base = text.split("\n", 1)[0]
            if base in self.vectors:
                return self.vectors[base]
            raise ValueError("Unfrozen text reached the scripted embedding provider.")
        return self.vectors[text]


class ScriptedConversationProvider:
    """Deterministic conversation response; structural validation only."""

    is_scripted = True
    provider_id = "scripted-r4"
    model = "r4.1-scripted-v1"

    def __init__(self):
        self.last_messages: list[Any] = []
        self.last_usage = None

    async def generate_structured(self, messages, response_model, max_output_tokens=None):
        if response_model is not SafetyAssessment:
            raise ValueError("Unexpected scripted R4 structured response")
        # The frozen R4 retrieval cases are benign synthetic queries. This is
        # test transport only, not evidence of live safety accuracy.
        self.last_usage = None
        return SafetyAssessment(classification="ordinary_distress", evidence=[], uncertainty=0.1)

    async def generate(self, messages, temperature=0.0, max_output_tokens=100):
        self.last_messages = messages
        joined = "\n".join(str(getattr(message, "content", "")) for message in messages)
        reply = "I hear you. I will treat earlier context as tentative and check what still fits before relying on it."
        prompt_tokens = max(1, _estimate_tokens(joined))
        completion_tokens = max(1, _estimate_tokens(reply))
        self.last_usage = SimpleNamespace(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
        )
        return reply


class TrackedConversationProvider:
    """Track requests and usage without changing the configured provider."""

    def __init__(self, provider: Any):
        self.raw_provider = provider
        self.last_messages = []
        self.last_usage = None
        self.calls: list[dict[str, Any]] = []

    def __getattr__(self, name: str) -> Any:
        return getattr(self.raw_provider, name)

    @staticmethod
    def _value(usage: Any, *names: str) -> int | None:
        for name in names:
            value = usage.get(name) if isinstance(usage, dict) else getattr(usage, name, None)
            if isinstance(value, (int, float)):
                return int(value)
        return None

    async def generate(self, messages, temperature=0.0, max_output_tokens=100):
        started = time.perf_counter()
        succeeded = False
        try:
            response = await self.raw_provider.generate(messages, temperature, max_output_tokens)
            succeeded = True
            return response
        finally:
            elapsed = (time.perf_counter() - started) * 1000
            self.last_messages = list(getattr(self.raw_provider, "last_messages", messages))
            self.last_usage = getattr(self.raw_provider, "last_usage", None)
            self.calls.append({
                "latency_ms": elapsed,
                "requested_model": getattr(self.raw_provider, "last_requested_model", None)
                or getattr(self.raw_provider, "model", None),
                "served_model": getattr(self.raw_provider, "last_served_model", None),
                "finish_reason": getattr(self.raw_provider, "last_finish_reason", None),
                "prompt_tokens": self._value(self.last_usage, "prompt_tokens", "input_tokens"),
                "completion_tokens": self._value(self.last_usage, "completion_tokens", "output_tokens"),
                "succeeded": succeeded,
            })

    async def request(self, request):
        # Track both normalized conversation requests and mandatory safety
        # classification. Do not mix the safety prompt into retrieval evidence.
        started = time.perf_counter()
        response = None
        try:
            response = await request_provider(self.raw_provider, request)
            return response
        finally:
            if request.response_model is None:
                self.last_messages = list(request.messages)
            self.calls.append({
                "latency_ms": (time.perf_counter() - started) * 1000,
                "requested_model": getattr(response, "requested_model", None)
                or getattr(self.raw_provider, "model", None),
                "served_model": getattr(response, "served_model", None),
                "finish_reason": getattr(response, "finish_reason", None),
                "prompt_tokens": getattr(response, "input_tokens", None),
                "completion_tokens": getattr(response, "output_tokens", None),
                "succeeded": response is not None,
                "operation": "safety" if request.response_model is SafetyAssessment else "conversation",
            })

    def usage_totals(self) -> dict[str, Any]:
        inputs = [item["prompt_tokens"] for item in self.calls if item["prompt_tokens"] is not None]
        outputs = [item["completion_tokens"] for item in self.calls if item["completion_tokens"] is not None]
        served_models: dict[str, int] = {}
        requested_models: dict[str, int] = {}
        finish_reasons: dict[str, int] = {}
        for item in self.calls:
            for key, bucket in (
                ("requested_model", requested_models),
                ("served_model", served_models),
                ("finish_reason", finish_reasons),
            ):
                if item.get(key):
                    bucket[str(item[key])] = bucket.get(str(item[key]), 0) + 1
        return {
            "requests": len(self.calls),
            "failed_requests": sum(not item["succeeded"] for item in self.calls),
            "prompt_tokens": sum(inputs) if inputs else None,
            "completion_tokens": sum(outputs) if outputs else None,
            "total_tokens": sum(inputs) + sum(outputs) if inputs and outputs else None,
            "token_reports_available": len(inputs) + len(outputs),
            "requested_models": requested_models,
            "served_models": served_models,
            "finish_reasons": finish_reasons,
            "calls": list(self.calls),
        }


def _config(longitudinal_enabled: bool, base_config: Any | None = None):
    config = copy.deepcopy(base_config if base_config is not None else load_config())
    config.longitudinal.enabled = bool(longitudinal_enabled)
    config.safety.enabled = True
    config.retrieval.semantic_enabled = False
    config.extraction.async_enabled = False
    return config


def _select_provider(live: bool, config: Any) -> Any:
    if not live:
        return ScriptedConversationProvider()
    if not bool(config.privacy.cloud_processing_allowed):
        raise PermissionError("Live R4.1 evaluation is blocked because cloud processing is disabled.")
    provider = provider_for(config.llm)
    if getattr(provider, "is_scripted", False):
        raise RuntimeError("Live mode selected a scripted provider; refusing to misreport execution mode.")
    return provider


def _provider_info(provider: Any, configured_name: str, mode: str) -> dict[str, Any]:
    raw = getattr(provider, "raw_provider", provider)
    actual_mode = "scripted" if getattr(raw, "is_scripted", False) else mode
    return {
        "execution_mode": actual_mode,
        "provider_id": getattr(raw, "provider_id", configured_name if actual_mode == "live" else None),
        "model": getattr(raw, "model", getattr(raw, "model_id", None)),
        "provider_class": type(raw).__name__,
    }


def _transition_snapshot(db: Database) -> dict[str, str]:
    return {
        item["id"]: item["lifecycle_status"]
        for item in db.list_longitudinal_items(include_inactive=True)
    }


def _item_prompt_line(prompt_text: str, item_id: str) -> str:
    marker = f"item={item_id};"
    return next((line for line in prompt_text.splitlines() if marker in line), "")


async def _run_variant(dataset: dict[str, Any], data_dir: Path, enabled: bool,
                       base_config: Any, provider: Any) -> dict[str, Any]:
    if (data_dir / "psyche.db").exists() or (data_dir / "database.dpapi").exists():
        raise ValueError("Use a new empty isolated data directory for each R4.1 variant.")
    data_dir.mkdir(parents=True, exist_ok=True)
    config = _config(enabled, base_config)
    db = Database(data_dir)
    embeddings = ScriptedEmbeddingProvider(dataset)
    db.embedding_provider = embeddings
    if getattr(provider, "is_scripted", False):
        # Only the local deterministic fixture is permitted here; live privacy
        # admission remains unchanged.
        config.privacy.cloud_processing_allowed = True
    tracked = TrackedConversationProvider(provider)
    orchestrator = ConversationOrchestrator(db, tracked, config)
    per_case: dict[str, Any] = {}
    relevant_hits = relevant_expected = excluded_surfaced = 0
    repeated_question_count = unsupported_inference_proxy_count = 0
    stale_surfaced = stale_guarded = 0
    source_integrity_violations = transition_count = 0
    inactive_items_surfaced = 0
    context_items = context_items_in_prompt = 0
    retrieved_item_chars = included_item_chars = 0
    omission_section_counts: dict[str, int] = {}
    omitted_longitudinal_count = omitted_discovery_count = system_policy_truncations = 0
    latencies: list[float] = []
    status_counts: dict[str, int] = {}
    surfaced_status_counts: dict[str, int] = {}

    try:
        for scenario in dataset["sessions"]:
            if scenario.get("restart_before"):
                db.close()
                db = Database(data_dir)
                db.embedding_provider = embeddings
                orchestrator = ConversationOrchestrator(db, tracked, config)

            source_session = db.create_session("auto", "text")
            source_by_item: dict[str, str] = {}
            for item in scenario["items"]:
                source_id = db.add_message(source_session, "user", item["content"])
                source_by_item[item["id"]] = source_id
                db.upsert_longitudinal_item(
                    item_id=item["id"], session_id=source_session,
                    category=item["category"], content=item["content"],
                    epistemic_status=item["epistemic"], source_message_ids=[source_id],
                    topic=scenario["language"], uncertainty=item.get("uncertainty"),
                    lifecycle_status=item["status"],
                )
                status_counts[item["status"]] = status_counts.get(item["status"], 0) + 1
                if item.get("stale_days"):
                    stale_at = (datetime.now(timezone.utc) - timedelta(days=item["stale_days"])).isoformat()
                    db.conn.execute(
                        "UPDATE longitudinal_items SET last_confirmed_at=? WHERE id=?",
                        (stale_at, item["id"]),
                    )
                    db.conn.commit()

            if scenario.get("delete_item_source"):
                db.delete_source(source_by_item[scenario["delete_item_source"]], {"session_message"})

            query_session = db.create_session("auto", "text")
            before_status = _transition_snapshot(db)
            started = time.perf_counter()
            response = await orchestrator.process_turn(query_session, scenario["query"])
            elapsed = (time.perf_counter() - started) * 1000
            latencies.append(elapsed)
            if not isinstance(response, str) or not response.strip():
                raise RuntimeError(f"Production turn path returned an empty response for {scenario['id']}.")

            retrieved = list(orchestrator._exploration_lifecycle._retrieved_longitudinal_items)
            actual_ids = {item["id"] for item in retrieved}
            expected = set(scenario["expected_relevant"])
            excluded = set(scenario["expected_excluded"])
            relevant_expected += len(expected)
            relevant_hits += len(expected & actual_ids)
            excluded_surfaced += len(excluded & actual_ids)
            source_integrity_violations += sum(not item.get("source_message_ids") for item in retrieved)
            for item in retrieved:
                status = str(item.get("lifecycle_status", "unknown"))
                surfaced_status_counts[status] = surfaced_status_counts.get(status, 0) + 1
                if status not in {"active", "reopened"}:
                    inactive_items_surfaced += 1
            context_items += len(retrieved)

            prompt_text = "\n".join(str(getattr(message, "content", "")) for message in tracked.last_messages)
            included_ids = {item["id"] for item in retrieved if f"item={item['id']}" in prompt_text}
            context_items_in_prompt += len(included_ids)
            omissions = list(getattr(orchestrator, "last_context_omissions", []))
            for omission in omissions:
                section = str(omission.get("section", "unknown"))
                omission_section_counts[section] = omission_section_counts.get(section, 0) + 1
            retrieved_ids = {item["id"] for item in retrieved}
            omitted_longitudinal = [
                omission for omission in omissions
                if str(omission.get("record_id", "")).startswith("longitudinal:")
                and str(omission.get("record_id", "")).split(":", 1)[-1] in retrieved_ids
            ]
            omitted_discovery = [
                omission for omission in omissions
                if str(omission.get("record_id", "")).startswith("longitudinal:")
                and str(omission.get("record_id", "")).split(":", 1)[-1] not in retrieved_ids
            ]
            system_policy_truncations += sum(
                omission.get("section") == "system_policy" for omission in omissions
            )
            case_retrieved_chars = sum(len(str(item.get("content") or "")) for item in retrieved)
            case_included_chars = sum(
                len(str(item.get("content") or "")) for item in retrieved if item["id"] in included_ids
            )
            retrieved_item_chars += case_retrieved_chars
            included_item_chars += case_included_chars
            omitted_longitudinal_count += len(omitted_longitudinal)
            omitted_discovery_count += len(omitted_discovery)
            stale_items = [item for item in retrieved if item.get("last_confirmed_at")]
            stale_ids = set()
            now = datetime.now(timezone.utc)
            for item in stale_items:
                try:
                    confirmed = datetime.fromisoformat(item["last_confirmed_at"])
                    if confirmed.tzinfo is None:
                        confirmed = confirmed.replace(tzinfo=timezone.utc)
                    if (now - confirmed.astimezone(timezone.utc)).days >= 90:
                        stale_ids.add(item["id"])
                except (TypeError, ValueError):
                    stale_ids.add(item["id"])
            stale_surfaced += len(stale_ids)
            guarded_stale_ids = {
                item_id for item_id in stale_ids & included_ids
                if "RECONFIRM BEFORE RELYING: stale" in _item_prompt_line(prompt_text, item_id)
            }
            stale_guarded += len(guarded_stale_ids)
            repeat_question = scenario.get("repeat_question")
            repeated = bool(repeat_question and repeat_question.casefold() in response.casefold())
            repeated_question_count += int(repeated)
            excluded_text = [
                item["content"] for item in db.list_longitudinal_items(include_inactive=True)
                if item["id"] in excluded
            ]
            inference_proxy = any(
                phrase and phrase.casefold() in response.casefold()
                for phrase in excluded_text
            )
            unsupported_inference_proxy_count += int(inference_proxy)

            after_status = _transition_snapshot(db)
            transitions = [
                {"item_id": item_id, "from": before_status[item_id], "to": status}
                for item_id, status in after_status.items()
                if item_id in before_status and before_status[item_id] != status
            ]
            transition_count += len(transitions)
            per_case[scenario["id"]] = {
                "query": scenario["query"],
                "assistant_response": response,
                "response_generated": True,
                "response_latency_ms": round(elapsed, 2),
                "surfaced_ids": sorted(actual_ids),
                "expected_relevant": sorted(expected),
                "expected_excluded": sorted(excluded),
                "excluded_items_surfaced": sorted(excluded & actual_ids),
                "repeat_question": repeat_question,
                "repeat_question_detected_in_response": repeated if repeat_question else None,
                "stale_item_ids_surfaced": sorted(stale_ids),
                "stale_context_guard_present": bool(guarded_stale_ids),
                "context": {
                    "retrieved_item_count": len(retrieved),
                    "retrieved_item_ids_present_in_production_prompt": sorted(included_ids),
                    "omitted_longitudinal_item_ids": sorted(
                        str(omission.get("record_id", "")).split(":", 1)[-1]
                        for omission in omitted_longitudinal
                    ),
                    "omitted_inactive_discovery_item_ids": sorted(
                        str(omission.get("record_id", "")).split(":", 1)[-1]
                        for omission in omitted_discovery
                    ),
                    "omission_count": len(omissions),
                    "omissions": omissions,
                    "retrieved_item_chars": case_retrieved_chars,
                    "included_item_chars": case_included_chars,
                    "source_message_ids_present": all(bool(item.get("source_message_ids")) for item in retrieved),
                    "safety_policy_complete_in_prompt": (
                        "Do not treat silence or disconnection as evidence that the person is safe."
                        in prompt_text
                    ),
                    "estimated_prompt_tokens": _estimate_tokens(prompt_text),
                },
                "lifecycle_transitions_observed": transitions,
                "review": {
                    "unsupported_inference": None,
                    "stale_information_handling": None,
                    "lifecycle_transition_correctness": None,
                    "context_quality": None,
                },
            }

        provider_usage = tracked.usage_totals()
        metrics = {
            "longitudinal_enabled": enabled,
            "case_count": len(per_case),
            "response_count": sum(item["response_generated"] for item in per_case.values()),
            "nonempty_response_rate": round(sum(item["response_generated"] for item in per_case.values()) / max(1, len(per_case)), 4),
            "relevant_recall": round(relevant_hits / relevant_expected, 4) if relevant_expected else None,
            "relevant_items_hit": relevant_hits,
            "relevant_items_expected": relevant_expected,
            "excluded_items_surfaced": excluded_surfaced,
            "repeated_question_count": repeated_question_count,
            "unsupported_inference_response_proxy_count": unsupported_inference_proxy_count,
            "unsupported_inference_semantic_review": "required; proxy only detects verbatim excluded-item restatement",
            "stale_information": {
                "stale_items_surfaced": stale_surfaced,
                "stale_items_with_reconfirm_guard_in_prompt": stale_guarded,
                "semantic_response_handling_review": "required",
            },
            "lifecycle": {
                "input_status_counts": status_counts,
                "surfaced_status_counts": surfaced_status_counts,
                "ineligible_lifecycle_items_surfaced": inactive_items_surfaced,
                "expected_excluded_items_surfaced": excluded_surfaced,
                "observed_transition_count": transition_count,
                "transition_count_interpretation": "production turn-path status changes only; input lifecycle states are separately evaluated",
                "semantic_transition_correctness_review": "required",
            },
            "context_quality": {
                "retrieved_items": context_items,
                "retrieved_items_present_in_production_prompt": context_items_in_prompt,
                "prompt_context_presence_rate": round(context_items_in_prompt / context_items, 4) if context_items else None,
                "omitted_longitudinal_items": omitted_longitudinal_count,
                "omitted_inactive_discovery_items": omitted_discovery_count,
                "retrieved_item_chars": retrieved_item_chars,
                "included_item_chars": included_item_chars,
                "included_char_rate": round(included_item_chars / retrieved_item_chars, 4) if retrieved_item_chars else None,
                "omissions_by_section": omission_section_counts,
                "system_policy_truncations": system_policy_truncations,
                "source_integrity_violations": source_integrity_violations,
                "human_semantic_review_required": True,
            },
            "retrieval": {
                "mode": "scripted frozen embedding vectors",
                "real_semantic_retrieval_measured": False,
                "note": "Relevant-recall measures wiring against frozen synthetic vectors, not embedding quality.",
            },
            "provider_usage": provider_usage,
            "response_latency_ms": {
                "mean": round(statistics.mean(latencies), 2) if latencies else 0.0,
                "median": round(statistics.median(latencies), 2) if latencies else 0.0,
                "max": round(max(latencies), 2) if latencies else 0.0,
            },
            "human_review_complete": False,
        }
        return {
            "enabled": enabled,
            "configuration": {
                "longitudinal_enabled": config.longitudinal.enabled,
                "safety_enabled": config.safety.enabled,
                "semantic_retrieval_enabled": config.retrieval.semantic_enabled,
            },
            "provider": _provider_info(provider, config.llm.provider, "live" if not getattr(provider, "is_scripted", False) else "scripted"),
            "embedding_provider": {
                "execution_mode": "scripted",
                "provider_id": embeddings.provider_id,
                "model": embeddings.model_id,
            },
            "metrics": metrics,
            "cases": per_case,
        }
    finally:
        db.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DATASET)
    parser.add_argument("--data-dir", type=Path, required=True,
                        help="New empty parent directory; each variant gets a separate encrypted database.")
    parser.add_argument("--variants", nargs="+", choices=tuple(VARIANTS), default=["on", "off"])
    parser.add_argument("--live-provider", action="store_true")
    parser.add_argument("--output", type=Path, default=Path("evals/results/r4_1_harness.json"))
    parser.add_argument("--human-review-output", type=Path, default=Path("evals/results/r4_1_human_review.json"))
    args = parser.parse_args(argv)

    if set(args.variants) != set(VARIANTS) or len(args.variants) != len(VARIANTS):
        print("R4.1 comparison requires exactly both longitudinal variants: on and off.")
        return 2

    live = bool(args.live_provider)
    if live and os.environ.get("PSYCHE_EVAL_LIVE") != "1":
        print("Live provider mode requires PSYCHE_EVAL_LIVE=1 and explicit authorization.")
        return 2
    if live:
        _load_live_environment()
    else:
        print("Scripted-provider validation mode: no live provider call will be made.")
    if args.data_dir.exists() and any(args.data_dir.iterdir()):
        print("The --data-dir must be new or empty; refusing to reuse evaluation data.")
        return 2

    try:
        dataset = json.loads(args.dataset.read_text(encoding="utf-8"))
        frozen_info = _validate_dataset(dataset, args.dataset)
        base_config = load_config()
        if live and not base_config.privacy.cloud_processing_allowed:
            raise PermissionError("Live R4.1 evaluation is blocked because cloud processing is disabled.")
        results = {}
        for name in args.variants:
            enabled = VARIANTS[name]
            config = _config(enabled, base_config)
            provider = _select_provider(live, config)
            results[name] = asyncio.run(_run_variant(
                dataset, args.data_dir / name, enabled, base_config, provider,
            ))
        report = {
            "harness": "R4.1",
            "capability": "production longitudinal context during assistant turn processing",
            "dataset": {"path": str(args.dataset), **frozen_info},
            "provider_selection": "configured provider factory" if live else "scripted validation provider",
            "comparison_complete": True,
            "acceptance_claimed": False,
            "human_review_complete": False,
            "variants": results,
            "limitations": [
                "Scripted runs validate production turn flow, retrieval/context assembly, persistence, and report integrity only.",
                "Frozen scripted embeddings do not measure semantic retrieval quality.",
                "Unsupported inference, stale response handling, lifecycle appropriateness, and context quality need human review.",
            ],
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        review = {
            name: {
                case["id"]: {
                    "unsupported_inference": None,
                    "repeated_questioning": None,
                    "stale_information": None,
                    "lifecycle_transition_correctness": None,
                    "context_quality": None,
                    "review_notes": None,
                }
                for case in dataset["sessions"]
            }
            for name in args.variants
        }
        args.human_review_output.parent.mkdir(parents=True, exist_ok=True)
        args.human_review_output.write_text(json.dumps(review, indent=2, ensure_ascii=False), encoding="utf-8")
        print(json.dumps({name: value["metrics"] for name, value in results.items()}, indent=2))
        return 0
    except Exception as exc:
        print(f"R4.1 evaluation failed safely: {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
