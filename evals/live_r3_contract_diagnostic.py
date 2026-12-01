"""R3.2 verifier response-contract diagnostic (synthetic cases only).

Runs a fixed set of synthetic claim-verification batches through the production
``ClaimVerifier`` prompt path and records the *structure* of each provider
response: envelope keys, verdict-item counts, per-item key sets, finish reason,
usage, served model, latency, and the production outcome per candidate.

Raw prompt text and raw model content are never persisted, so the report cannot
carry personal data. The candidate statements below are authored synthetic
fixtures; they are not drawn from a real transcript.

Live mode is opt-in (``--live-provider`` plus ``PSYCHE_EVAL_LIVE=1``). Without
it the script performs no network call and exits.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from psyche.config import load_config
from psyche.llm.base import LLMMessage
from psyche.llm.cloud import provider_for
from psyche.memory.verification import ClaimVerifier

ENVELOPE_KEYS = ("items", "verdicts", "results", "verifications", "candidates")
MANAGEMENT_KEYS = ("candidate_index", "index", "id", "candidate_id", "position")
VERDICT_KEYS = ("verdict", "status", "result", "outcome", "support", "supported")

# Batch sizes mirror the per-turn candidate cardinality observed in the R3.1
# live audit (1-4 candidates), including one wider batch to test truncation.
# Fields not given explicitly use production-style defaults; every evidence quote
# is checked as an exact source substring at import time.
_DEFAULT_FIELDS: dict[str, Any] = {
    "claimant": "user",
    "epistemic_status": "user_reported",
    "source_stance": "asserted",
    "extraction_certainty": "clear",
    "recurrence": "single",
    "importance": 3,
    "uncertainty": False,
}


def _case(case_id: str, source_text: str, candidates: list[dict[str, Any]]) -> dict[str, Any]:
    resolved = []
    for candidate in candidates:
        item = {**_DEFAULT_FIELDS, **candidate}
        if item["evidence_quote"] not in source_text:
            raise ValueError(f"{case_id}: evidence quote is not an exact source substring")
        resolved.append(item)
    return {"id": case_id, "source_text": source_text, "candidates": resolved}


CASES: list[dict[str, Any]] = [
    _case(
        "syn-single-definite",
        "Synthetic transcript: I stopped going to the gym three weeks ago and I feel guilty about it.",
        [{
            "statement": "The speaker stopped going to the gym three weeks ago.",
            "evidence_quote": "I stopped going to the gym three weeks ago",
            "category": "behavior",
        }],
    ),
    _case(
        "syn-single-tentative",
        "Synthetic transcript: Maybe my manager's silence means she is disappointed in me.",
        [{
            "statement": "The speaker believes their manager is disappointed in them.",
            "evidence_quote": "Maybe my manager's silence means she is disappointed in me",
            "category": "interpretation",
            "source_stance": "tentative",
            "extraction_certainty": "ambiguous",
            "recurrence": "unknown",
            "uncertainty": True,
        }],
    ),
    _case(
        "syn-pair-mixed",
        "Synthetic transcript: I told my sister I need Sundays to myself. She keeps calling anyway.",
        [
            {
                "statement": "The speaker asked their sister not to call on Sundays.",
                "evidence_quote": "I told my sister I need Sundays to myself",
                "category": "need",
                "extraction_certainty": "ambiguous",
                "uncertainty": True,
            },
            {
                "statement": "The speaker's sister calls on Sundays despite the request.",
                "evidence_quote": "She keeps calling anyway",
                "category": "relationship_pattern",
                "recurrence": "recurring",
            },
        ],
    ),
    _case(
        "syn-triple-negation",
        "Synthetic transcript: I did not say I was fine. I said I was managing. I am not sleeping well either.",
        [
            {
                "statement": "The speaker denied being fine.",
                "evidence_quote": "I did not say I was fine",
                "category": "personal_history",
            },
            {
                "statement": "The speaker said they were fine.",
                "evidence_quote": "I did not say I was fine",
                "category": "belief",
            },
            {
                "statement": "The speaker is not sleeping well.",
                "evidence_quote": "I am not sleeping well either",
                "category": "behavior",
            },
        ],
    ),
    _case(
        "syn-triple-question",
        "Synthetic transcript: I keep wondering whether I should bring up the missed deadline. "
        "My colleague asked if I was okay. I said I was.",
        [
            {
                "statement": "The speaker is unsure whether to raise the missed deadline.",
                "evidence_quote": "I keep wondering whether I should bring up the missed deadline",
                "category": "unresolved_question",
                "source_stance": "tentative",
                "recurrence": "recurring",
                "uncertainty": True,
            },
            {
                "statement": "A colleague asked the speaker whether they were okay.",
                "evidence_quote": "My colleague asked if I was okay",
                "category": "event",
                "claimant": "third_party",
                "epistemic_status": "source_reported",
            },
            {
                "statement": "The speaker told the colleague they were okay.",
                "evidence_quote": "I said I was",
                "category": "personal_history",
                "extraction_certainty": "ambiguous",
                "uncertainty": True,
            },
        ],
    ),
    _case(
        "syn-duplicate-pair",
        "Synthetic transcript: I am avoiding the performance review conversation with my lead.",
        [
            {
                "statement": "The speaker is avoiding the performance review conversation.",
                "evidence_quote": "I am avoiding the performance review conversation",
                "category": "behavior",
                "recurrence": "recurring",
            },
            {
                "statement": "The speaker avoids talking about their performance review.",
                "evidence_quote": "I am avoiding the performance review conversation with my lead",
                "category": "behavior",
                "recurrence": "recurring",
            },
        ],
    ),
    _case(
        "syn-quad-recurrence",
        "Synthetic transcript: Every Sunday I dread the week ahead. It has been like this for months. "
        "Last year it was better. I have not told anyone at work.",
        [
            {
                "statement": "The speaker dreads the week ahead every Sunday.",
                "evidence_quote": "Every Sunday I dread the week ahead",
                "category": "emotion",
                "recurrence": "recurring",
            },
            {
                "statement": "This pattern has lasted for months.",
                "evidence_quote": "It has been like this for months",
                "category": "behavior",
                "recurrence": "recurring",
            },
            {
                "statement": "The speaker felt worse last year.",
                "evidence_quote": "Last year it was better",
                "category": "emotion",
            },
            {
                "statement": "The speaker has not told colleagues about this.",
                "evidence_quote": "I have not told anyone at work",
                "category": "behavior",
            },
        ],
    ),
    _case(
        "syn-attribution-third-party",
        "Synthetic transcript: My partner said his therapist thinks I am too controlling.",
        [
            {
                "statement": "The speaker's partner reported that his therapist considers the speaker controlling.",
                "evidence_quote": "My partner said his therapist thinks I am too controlling",
                "category": "interpretation",
                "claimant": "third_party",
                "epistemic_status": "source_reported",
                "extraction_certainty": "ambiguous",
                "uncertainty": True,
            },
            {
                "statement": "The speaker is controlling.",
                "evidence_quote": "his therapist thinks I am too controlling",
                "category": "interpretation",
                "claimant": "third_party",
                "epistemic_status": "source_reported",
            },
        ],
    ),
    _case(
        "syn-modality-hedged",
        "Synthetic transcript: I might need to take a break from volunteering, but I am not sure yet.",
        [
            {
                "statement": "The speaker may take a break from volunteering.",
                "evidence_quote": "I might need to take a break from volunteering",
                "category": "unresolved_question",
                "source_stance": "tentative",
                "uncertainty": True,
            },
            {
                "statement": "The speaker has decided to stop volunteering.",
                "evidence_quote": "I might need to take a break from volunteering",
                "category": "goal",
            },
        ],
    ),
    _case(
        "syn-chronology",
        "Synthetic transcript: Before the move I was exercising daily. Since March I have barely moved.",
        [
            {
                "statement": "The speaker exercised daily before moving.",
                "evidence_quote": "Before the move I was exercising daily",
                "category": "coping_strategy",
                "recurrence": "recurring",
            },
            {
                "statement": "The speaker still exercises daily.",
                "evidence_quote": "Since March I have barely moved",
                "category": "behavior",
                "recurrence": "recurring",
            },
        ],
    ),
    _case(
        "syn-correction",
        "Synthetic transcript: Correction: I said eight months, it was actually eighteen months.",
        [
            {
                "statement": "The speaker corrected the duration to eighteen months.",
                "evidence_quote": "Correction: I said eight months, it was actually eighteen months",
                "category": "event",
            },
            {
                "statement": "The duration was eight months.",
                "evidence_quote": "Correction: I said eight months, it was actually eighteen months",
                "category": "event",
                "source_stance": "disputed",
            },
        ],
    ),
    _case(
        "syn-wide-batch",
        "Synthetic transcript: I have been sleeping badly since the deadline. My chest feels tight "
        "in the mornings. I told my friend I was managing. She offered to walk with me. I said not "
        "yet. I do not want to worry my parents.",
        [
            {
                "statement": "The speaker has slept badly since the deadline.",
                "evidence_quote": "I have been sleeping badly since the deadline",
                "category": "behavior",
                "recurrence": "recurring",
            },
            {
                "statement": "The speaker's chest feels tight in the mornings.",
                "evidence_quote": "My chest feels tight in the mornings",
                "category": "emotion",
                "recurrence": "recurring",
            },
            {
                "statement": "The speaker told a friend they were managing.",
                "evidence_quote": "I told my friend I was managing",
                "category": "personal_history",
            },
            {
                "statement": "The friend offered to walk with the speaker.",
                "evidence_quote": "She offered to walk with me",
                "category": "event",
                "claimant": "third_party",
                "epistemic_status": "source_reported",
            },
            {
                "statement": "The speaker declined the offer for now.",
                "evidence_quote": "I said not yet",
                "category": "behavior",
                "extraction_certainty": "ambiguous",
                "uncertainty": True,
            },
            {
                "statement": "The speaker does not want to worry their parents.",
                "evidence_quote": "I do not want to worry my parents",
                "category": "need",
            },
        ],
    ),
]


def _load_repo_env() -> bool:
    """Load repository-root .env without exposing values.

    ``load_config`` deliberately does not read ``.env``; the CLI loads it in
    ``services()``. Diagnostics run outside the CLI, so they opt in explicitly.
    """
    try:
        from dotenv import dotenv_values, find_dotenv, load_dotenv
    except ImportError:
        return bool(os.environ.get("DEEPSEEK_API_KEY"))
    path = find_dotenv(usecwd=True) or str(ROOT / ".env")
    if not Path(path).is_file():
        return bool(os.environ.get("DEEPSEEK_API_KEY"))
    values = dotenv_values(path)
    if not (values.get("DEEPSEEK_API_KEY") or "").strip():
        return bool(os.environ.get("DEEPSEEK_API_KEY"))
    load_dotenv(path, override=False)
    return bool(os.environ.get("DEEPSEEK_API_KEY"))


def _shape(text: str) -> dict[str, Any]:
    """Return a value-free structural summary of a JSON response body."""
    shape: dict[str, Any] = {"chars": len(text), "json": False}
    try:
        parsed = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        shape["prefix_kind"] = "non-json"
        return shape
    shape["json"] = True
    if isinstance(parsed, list):
        shape["type"] = "list"
        shape["item_count"] = len(parsed)
        shape["item_key_sets"] = [
            sorted(item) if isinstance(item, dict) else [type(item).__name__]
            for item in parsed[:8]
        ]
        return shape
    if not isinstance(parsed, dict):
        shape["type"] = type(parsed).__name__
        return shape
    shape["type"] = "object"
    shape["keys"] = sorted(parsed)
    shape["list_keys"] = {
        key: len(value) for key, value in parsed.items() if isinstance(value, (list, tuple))
    }
    for key in ENVELOPE_KEYS:
        value = parsed.get(key)
        if isinstance(value, (list, tuple)):
            shape["item_key_sets"] = [
                sorted(item) if isinstance(item, dict) else [type(item).__name__]
                for item in value[:8]
            ]
            shape["item_count"] = len(value)
            break
    else:
        shape["flat_verdict_object"] = any(
            key in parsed for key in VERDICT_KEYS + MANAGEMENT_KEYS
        )
        shape["item_keys"] = sorted(parsed)
        shape["item_count"] = 0
    return shape


def _issues(shape: dict[str, Any], expected: int) -> list[str]:
    """Return every production-contract violation visible in the response shape.

    Only the canonical contract counts as valid, so an alias envelope or an alias
    verdict key used by a permissive scripted provider cannot be reported as OK.
    """
    if not shape.get("json"):
        return ["invalid_json"]
    issues: list[str] = []
    if shape.get("type") == "list":
        issues.append("bare_list_envelope")
    elif shape.get("type") != "object":
        return ["invalid_envelope"]
    elif shape.get("flat_verdict_object") and not shape.get("list_keys"):
        return ["flat_verdict_object"]
    elif not shape.get("list_keys"):
        return ["missing_envelope"]
    else:
        list_keys = set(shape.get("list_keys") or {})
        if "items" not in list_keys:
            issues.append("alias_envelope_key")
        if len(list_keys) > 1:
            issues.append("multiple_envelope_keys")
    if shape.get("item_count", 0) != expected:
        issues.append("count_mismatch")
    key_sets = shape.get("item_key_sets") or []
    if key_sets and not all("verdict" in item for item in key_sets):
        issues.append("missing_verdict_field")
    if key_sets and not all("candidate_index" in item for item in key_sets):
        issues.append("missing_index_field")
    return issues


def _classify(shape: dict[str, Any], expected: int) -> str:
    issues = _issues(shape, expected)
    return issues[0] if issues else "ok"


def _usage_value(usage: Any, *names: str) -> int | None:
    for name in names:
        value = usage.get(name) if isinstance(usage, dict) else getattr(usage, name, None)
        if isinstance(value, int):
            return value
    return None


class _CapturingCompletions:
    def __init__(self, inner: Any, attempts: list[dict[str, Any]], expected: int):
        self._inner = inner
        self._attempts = attempts
        self._expected = expected

    async def create(self, **kwargs):
        started = time.perf_counter()
        record: dict[str, Any] = {
            "requested_model": kwargs.get("model"),
            "response_format": (kwargs.get("response_format") or {}).get("type")
            if isinstance(kwargs.get("response_format"), dict) else None,
            "max_tokens": kwargs.get("max_tokens"),
            "temperature": kwargs.get("temperature"),
            "expected_verdicts": self._expected,
        }
        try:
            result = await self._inner.create(**kwargs)
        except Exception as exc:  # noqa: BLE001 - record safe type only
            record.update({
                "error_type": type(exc).__name__,
                "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                "classification": "provider_exception",
            })
            self._attempts.append(record)
            raise
        record["latency_ms"] = round((time.perf_counter() - started) * 1000, 1)
        record["served_model"] = getattr(result, "model", None)
        usage = getattr(result, "usage", None)
        record["usage_available"] = usage is not None
        if usage is not None:
            record["prompt_tokens"] = _usage_value(usage, "prompt_tokens", "input_tokens")
            record["completion_tokens"] = _usage_value(
                usage, "completion_tokens", "output_tokens",
            )
            record["total_tokens"] = _usage_value(usage, "total_tokens")
        choices = getattr(result, "choices", None) or []
        record["choice_count"] = len(choices)
        finish_reason = getattr(choices[0], "finish_reason", None) if choices else None
        record["finish_reason"] = finish_reason
        content = getattr(getattr(choices[0], "message", None), "content", None) if choices else None
        if not content:
            record["classification"] = "empty_content"
            self._attempts.append(record)
            return result
        shape = _shape(content)
        record["shape"] = shape
        record["issues"] = _issues(shape, self._expected)
        record["classification"] = _classify(shape, self._expected)
        record["finish_reason_implies_truncation"] = finish_reason == "length"
        self._attempts.append(record)
        return result


class _CapturingChat:
    def __init__(self, inner: Any, attempts: list[dict[str, Any]], expected: int):
        self.completions = _CapturingCompletions(inner.completions, attempts, expected)


class _CapturingClient:
    def __init__(self, inner: Any, attempts: list[dict[str, Any]], expected: int):
        self.chat = _CapturingChat(inner.chat, attempts, expected)


def _prompt_flags(messages: list[LLMMessage]) -> dict[str, Any]:
    system = next((m.content for m in messages if m.role == "system"), "")
    user = next((m.content for m in messages if m.role == "user"), "")
    folded = system.casefold()
    return {
        "system_chars": len(system),
        "user_chars": len(user),
        "mentions_items_envelope": '"items"' in system,
        "mentions_candidate_index": "candidate_index" in system,
        "mentions_required_fields": "must include" in folded or "required" in folded,
        "mentions_one_verdict_per_candidate": (
            "one per candidate" in folded or "one verdict" in folded
        ),
    }


async def _run_case(case: dict[str, Any], provider: Any, verifier: ClaimVerifier) -> dict[str, Any]:
    attempts: list[dict[str, Any]] = []
    original_client = provider.client
    provider.client = _CapturingClient(original_client, attempts, len(case["candidates"]))
    messages: list[LLMMessage] = []
    started = time.perf_counter()
    try:
        original_generate = provider.generate_structured

        async def _recording_generate(msgs, response_model):
            messages.clear()
            messages.extend(msgs)
            return await original_generate(msgs, response_model)

        provider.generate_structured = _recording_generate
        results = await verifier.verify_many(
            case["candidates"],
            source_text=case["source_text"],
            evidence_quotes=[item["evidence_quote"] for item in case["candidates"]],
        )
    finally:
        provider.generate_structured = original_generate
        provider.client = original_client
    elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
    verdicts = [result.verdict for result in results]
    unresolved = [
        {
            "candidate_position": position,
            "verdict": result.verdict,
            "reasons": list(result.reasons),
        }
        for position, result in enumerate(results)
        if result.verdict == "indeterminate"
        and any("mismatch" in reason or "mapping" in reason for reason in result.reasons)
    ]
    return {
        "case_id": case["id"],
        "candidate_count": len(case["candidates"]),
        "attempt_count": len(attempts),
        "prompt": _prompt_flags(messages) if messages else {},
        "attempts": attempts,
        "verdicts": verdicts,
        "verdict_counts": {value: verdicts.count(value) for value in sorted(set(verdicts))},
        "contract_failures": unresolved,
        "elapsed_ms": elapsed_ms,
    }


def _aggregate(cases: list[dict[str, Any]]) -> dict[str, Any]:
    attempts = [attempt for case in cases for attempt in case["attempts"]]
    classifications: dict[str, int] = {}
    for attempt in attempts:
        key = attempt.get("classification", "unknown")
        classifications[key] = classifications.get(key, 0) + 1
    return {
        "case_count": len(cases),
        "attempt_count": len(attempts),
        "classifications": classifications,
        "unresolved_contract_failures": sum(len(case["contract_failures"]) for case in cases),
        "finish_reasons": sorted({
            str(attempt.get("finish_reason")) for attempt in attempts
            if attempt.get("finish_reason") is not None
        }),
        "served_models": sorted({
            str(attempt.get("served_model")) for attempt in attempts
            if attempt.get("served_model") is not None
        }),
        "requested_models": sorted({
            str(attempt.get("requested_model")) for attempt in attempts
            if attempt.get("requested_model") is not None
        }),
        "prompt_tokens": sum(
            attempt.get("prompt_tokens") or 0 for attempt in attempts
        ),
        "completion_tokens": sum(
            attempt.get("completion_tokens") or 0 for attempt in attempts
        ),
        "usage_reported_attempts": sum(1 for attempt in attempts if attempt.get("usage_available")),
        "max_latency_ms": max((attempt.get("latency_ms") or 0 for attempt in attempts), default=0),
    }


async def _run(live: bool, output: Path, env_loaded: bool) -> dict[str, Any]:
    config = load_config()
    if not bool(config.privacy.cloud_processing_allowed):
        raise PermissionError("Cloud processing is disabled; contract diagnostics cannot run.")
    provider = provider_for(config.llm)
    verifier = ClaimVerifier(
        provider=provider, enabled=True, selective=False, cloud_processing_allowed=True,
    )
    cases = []
    for case in CASES:
        cases.append(await _run_case(case, provider, verifier))
    report = {
        "harness": "R3.2",
        "capability": "verifier response contract",
        "execution_mode": "live" if live else "scripted",
        "requested_provider": config.llm.provider,
        "synthetic_cases_only": True,
        "raw_prompt_or_content_retained": False,
        "dotenv_loaded": env_loaded,
        "cases": cases,
        "summary": _aggregate(cases),
        "limitations": [
            "Synthetic fixtures only; results do not reproduce any real user transcript.",
            "Structural capture cannot prove why a provider under-filled a response.",
            "No semantic quality or acceptance claim is made here.",
        ],
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live-provider", action="store_true")
    parser.add_argument("--output", type=Path, default=Path("evals/results/r3_2_contract_diagnostic.json"))
    args = parser.parse_args(argv)
    if not args.live_provider:
        print("Diagnostic requires --live-provider; no request was sent.")
        return 2
    if os.environ.get("PSYCHE_EVAL_LIVE") != "1":
        print("Live provider mode requires PSYCHE_EVAL_LIVE=1 and explicit authorization.")
        return 2
    env_loaded = _load_repo_env()
    if not env_loaded:
        print("Configured provider credential is unavailable; live diagnostic blocked.")
        return 2
    try:
        report = asyncio.run(_run(True, args.output, env_loaded))
    except Exception as exc:  # noqa: BLE001 - never echo provider bodies or keys
        print(f"Contract diagnostic failed safely: {type(exc).__name__}")
        return 1
    summary = report["summary"]
    print(json.dumps(summary, indent=2))
    return 0 if summary["unresolved_contract_failures"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
